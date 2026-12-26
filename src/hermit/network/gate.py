"""The check that a hosted network makes before it talks to somebody.

A network password cannot be taken back from one person. A host that only wants to let in members
therefore asks every connection for a proof, before Reticulum gets to see it. The exchange only
uses the encryption and the signatures of ``RNS.Identity``. It is described in
docs/INVITATIONS.md:

1. The visitor sends its public key and what it wants, encrypted for the key of the host.
   Somebody who does not know that key gets no answer, and learns nothing about the network.
2. The host answers with a random value and its signature.
3. The visitor signs that value. Only now the host knows who is there, and decides.
4. The host answers with its signed decision. If that is "approved", it contains the network
   password, encrypted for this visitor, and both sides continue with Reticulum.

Because the password is delivered every time, the host can also change it.
"""

import hashlib
import logging
import secrets
import socket
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import RNS
from RNS.vendor import umsgpack

from hermit.core.errors import NetworkError
from hermit.core.identity_service import address_of_key, identity_of_key
from hermit.models.access import Admission

log = logging.getLogger(__name__)

VERSION = 1
#: Differs from the first byte of every Reticulum connection.
MAGIC = b"HRMT"
_MAX_FRAME = 4096
_HOST_TIMEOUT = 60.0
#: Answers have to travel through Tor and back.
_VISITOR_TIMEOUT = 60.0
_MAX_VISITORS = 32

_HOST_PROOF = b"hermit-gate-v1-host:"
_VISITOR_PROOF = b"hermit-gate-v1-visitor:"
_DECISION = b"hermit-gate-v1-decision:"

NOT_THE_HOST = (
    "The computer at this address is not the host that has created the invitation. Hermit has "
    "closed the connection."
)
NO_ANSWER = (
    "The host did not answer the request. It may be starting, or it uses another version of Hermit."
)


class HostDecisions(Protocol):
    """Implemented by ``AccessService``."""

    def admit(self, public_key: bytes) -> Admission: ...

    def redeem(self, invitation_id: str, token: str, public_key: bytes, name: str) -> Admission: ...


@dataclass(frozen=True, slots=True)
class Visitor:
    """Somebody who has proven who they are, and who is a member."""

    address: str
    public_key: bytes


@dataclass(frozen=True, slots=True)
class Answer:
    admission: Admission
    password: str | None = None


class HostGate:
    """The side of the host. Every connection is checked on its own thread."""

    def __init__(
        self, identity: RNS.Identity, decisions: HostDecisions, password: Callable[[], str]
    ) -> None:
        self._identity, self._decisions = identity, decisions
        self._password = password
        self._visitors = threading.BoundedSemaphore(_MAX_VISITORS)

    def check(self, connection: socket.socket) -> Visitor | None:
        """Return the member, or ``None`` if the connection must be closed."""
        if not self._visitors.acquire(blocking=False):
            log.warning("Too many visitors at the same time")
            return None
        try:
            connection.settimeout(_HOST_TIMEOUT)
            visitor = self._check(_Channel(connection, _HOST_TIMEOUT))
            connection.settimeout(None)
        except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
            # Also the normal end of a connection test, and of everybody who tries doors.
            log.info("A visitor was not let in (%s)", type(exc).__name__)
            return None
        except Exception:  # remote data must never stop the listener
            log.exception("A visitor could not be checked")
            return None
        finally:
            self._visitors.release()
        return visitor

    def is_member(self, visitor: Visitor) -> bool:
        return self._decisions.admit(visitor.public_key) is Admission.APPROVED

    def _check(self, channel: "_Channel") -> Visitor | None:
        if channel.receive_exactly(len(MAGIC)) != MAGIC:
            raise ValueError("not a visitor of Hermit")
        hello = channel.receive()
        request = _unpack(self._identity.decrypt(hello))
        if request["v"] != VERSION:
            raise ValueError("unsupported version")
        public_key = _bytes(request["k"], RNS.Identity.KEYSIZE // 8)
        visitor = identity_of_key(public_key)
        challenge = secrets.token_bytes(32)
        transcript = _transcript(self._identity, hello, challenge)
        channel.send(
            visitor.encrypt(
                umsgpack.packb({"n": challenge, "s": self._identity.sign(_HOST_PROOF + transcript)})
            )
        )
        proof = self._identity.decrypt(channel.receive())
        if not proof or not visitor.validate(proof, _VISITOR_PROOF + transcript):
            raise ValueError("no valid proof")

        if "i" in request:
            admission = self._decisions.redeem(
                _bytes(request["i"], 8).hex(),
                _bytes(request["t"], 16).hex(),
                public_key,
                str(request.get("d", ""))[:256],
            )
        else:
            admission = self._decisions.admit(public_key)
        is_approved = admission is Admission.APPROVED
        password = self._password() if is_approved else ""
        decision = umsgpack.packb({"a": str(admission), "p": password})
        signature = self._identity.sign(_DECISION + transcript + decision)
        channel.send(visitor.encrypt(umsgpack.packb({"d": decision, "s": signature})))
        return Visitor(address_of_key(public_key), public_key) if is_approved else None


def ask(
    connection: socket.socket,
    identity: RNS.Identity,
    host_key: bytes,
    invitation: tuple[str, str] | None = None,
    name: str = "",
) -> Answer:
    """The side of the visitor. ``invitation`` is an id and a token, for the first time only.

    Raises ``NetworkError``. The caller closes the connection unless the answer is "approved".
    """
    host = identity_of_key(host_key)
    request: dict[str, object] = {"v": VERSION, "k": identity.get_public_key()}
    if invitation is not None:
        identifier, token = invitation
        request |= {"i": bytes.fromhex(identifier), "t": bytes.fromhex(token), "d": name}
    hello = host.encrypt(umsgpack.packb(request))
    try:
        channel = _Channel(connection, _VISITOR_TIMEOUT)
        connection.sendall(MAGIC)
        channel.send(hello)
        reply = _unpack(identity.decrypt(channel.receive()))
        transcript = _transcript(host, hello, _bytes(reply["n"], 32))
        if not host.validate(reply["s"], _HOST_PROOF + transcript):
            raise NetworkError(NOT_THE_HOST)
        channel.send(host.encrypt(identity.sign(_VISITOR_PROOF + transcript)))
        result = _unpack(identity.decrypt(channel.receive()))
        if not host.validate(result["s"], _DECISION + transcript + result["d"]):
            raise NetworkError(NOT_THE_HOST)
        decision = _unpack(result["d"])
        admission = Admission(decision["a"])
        connection.settimeout(None)
    except NetworkError:
        raise
    except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
        raise NetworkError(NO_ANSWER) from exc
    if admission is not Admission.APPROVED:
        return Answer(admission)
    password = decision.get("p")
    if not isinstance(password, str) or not password:
        raise NetworkError(NO_ANSWER)
    return Answer(admission, password)


class _Channel:
    """Frames with two bytes for their length. All of them together must arrive in time."""

    def __init__(self, connection: socket.socket, timeout: float) -> None:
        self._socket = connection
        self._deadline = time.monotonic() + timeout

    def send(self, data: bytes) -> None:
        self._socket.sendall(struct.pack(">H", len(data)) + data)

    def receive(self) -> bytes:
        (length,) = struct.unpack(">H", self.receive_exactly(2))
        if not 0 < length <= _MAX_FRAME:
            raise ValueError("invalid length")
        return self.receive_exactly(length)

    def receive_exactly(self, length: int) -> bytes:
        """Never read more: what follows the last frame belongs to Reticulum."""
        data = b""
        while len(data) < length:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("the other side is too slow")
            self._socket.settimeout(remaining)
            part = self._socket.recv(length - len(data))
            if not part:
                raise ConnectionError("the other side has closed the connection")
            data += part
        return data


def _transcript(host: RNS.Identity, hello: bytes, challenge: bytes) -> bytes:
    """Binds every signature to this host, this visitor and this connection."""
    return hashlib.sha256(
        host.get_public_key() + hashlib.sha256(hello).digest() + challenge
    ).digest()


def _unpack(data: bytes | None) -> dict:
    if not data:
        raise ValueError("cannot be decrypted")
    try:
        value = umsgpack.unpackb(data)
    except Exception as exc:  # the errors of umsgpack have no common class
        raise ValueError("invalid data") from exc
    if not isinstance(value, dict):
        raise TypeError("not a map")
    return value


def _bytes(value: object, length: int) -> bytes:
    if not isinstance(value, bytes) or len(value) != length:
        raise ValueError("invalid value")
    return value
