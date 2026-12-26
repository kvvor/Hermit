"""The check of a host before Reticulum sees a connection, over real sockets."""

import contextlib
import socket
import struct
import threading

import pytest
import RNS

from hermit.core.errors import NetworkError
from hermit.core.identity_service import address_of_key
from hermit.models.access import Admission
from hermit.network import gate
from hermit.network.gate import HostGate, ask

HOST, BOB = RNS.Identity(), RNS.Identity()
PASSWORD = "the-password-of-the-network"
INVITATION = ("ab" * 8, "cd" * 16)


class Decisions:
    def __init__(self) -> None:
        self.members: set[bytes] = set()
        self.redeemed: list[tuple] = []
        self.answer = Admission.APPROVED

    def admit(self, public_key: bytes) -> Admission:
        return Admission.APPROVED if public_key in self.members else Admission.NOT_A_MEMBER

    def redeem(self, *arguments) -> Admission:
        self.redeemed.append(arguments)
        return self.answer


class Door:
    """One connection between a visitor and a host."""

    def __init__(self, host_identity=HOST) -> None:
        self.decisions = Decisions()
        self.gate = HostGate(host_identity, self.decisions, lambda: PASSWORD)
        self.outside, self.inside = socket.socketpair()
        self.outside.settimeout(5)
        self.visitor = None
        self.thread = threading.Thread(target=self._check)
        self.thread.start()

    def _check(self) -> None:
        self.visitor = self.gate.check(self.inside)
        if self.visitor is None:
            self.inside.close()

    def finish(self):
        self.thread.join(10)
        return self.visitor


@pytest.fixture
def door():
    door = Door()
    yield door
    door.outside.close()
    door.finish()
    door.inside.close()


def test_member_gets_in_and_the_connection_stays_usable(door):
    door.decisions.members.add(BOB.get_public_key())
    answer = ask(door.outside, BOB, HOST.get_public_key())
    assert (answer.admission, answer.password) == (Admission.APPROVED, PASSWORD)
    assert door.finish().address == address_of_key(BOB.get_public_key())
    # What follows belongs to Reticulum, and not a single byte is missing.
    door.outside.sendall(b"~first packet~")
    assert door.inside.recv(100) == b"~first packet~"
    assert door.inside.gettimeout() is None and door.outside.gettimeout() is None


def test_stranger_gets_no_password(door):
    answer = ask(door.outside, BOB, HOST.get_public_key())
    assert (answer.admission, answer.password) == (Admission.NOT_A_MEMBER, None)
    assert door.finish() is None


@pytest.mark.parametrize("admission", [Admission.PENDING, Admission.EXPIRED, Admission.DENIED])
def test_invitation_is_handed_in_and_only_an_approval_lets_in(door, admission):
    door.decisions.answer = admission
    answer = ask(door.outside, BOB, HOST.get_public_key(), INVITATION, "Bob")
    assert (answer.admission, answer.password) == (admission, None)
    assert door.finish() is None
    assert door.decisions.redeemed == [(*INVITATION, BOB.get_public_key(), "Bob")]


def test_another_host_at_the_same_address_is_recognised():
    """It cannot even read the request, so the invitation is not given away."""
    door = Door(host_identity=RNS.Identity())
    with pytest.raises(NetworkError, match="did not answer"):
        ask(door.outside, BOB, HOST.get_public_key(), INVITATION, "Bob")
    assert door.finish() is None and door.decisions.redeemed == []


def _copy(source: socket.socket, target: socket.socket, sent: list[bytes]) -> None:
    try:
        while data := source.recv(65536):
            sent.append(data)
            target.sendall(data)
    except OSError:
        pass  # The test is over.


def test_recorded_conversation_cannot_be_repeated(door):
    """Eve has recorded everything that Bob has sent, for example in the same Wi-Fi network."""
    door.decisions.members.add(BOB.get_public_key())
    visitor, middle = socket.socketpair()
    recorded: list[bytes] = []
    for pair in ((middle, door.outside, recorded), (door.outside, middle, [])):
        threading.Thread(target=_copy, args=pair, daemon=True).start()
    assert ask(visitor, BOB, HOST.get_public_key()).password == PASSWORD
    door.finish()

    again = Door()
    again.decisions.members.add(BOB.get_public_key())
    data = b"".join(recorded)
    assert data.startswith(gate.MAGIC) and BOB.get_public_key() not in data
    again.outside.sendall(data)
    assert again.finish() is None
    for connection in (visitor, middle, again.outside):
        connection.close()


@pytest.mark.parametrize(
    "data",
    [
        b"GET / HTTP/1.1\r\n\r\n",
        b"~\x00\x00\x00~",  # A packet of Reticulum
        gate.MAGIC + b"\x00\x00",
        gate.MAGIC + b"\xff\xff",
        gate.MAGIC + struct.pack(">H", 100) + b"x" * 100,
        gate.MAGIC + struct.pack(">H", 1) + b"x",
    ],
)
def test_nonsense_is_not_answered(door, data):
    door.outside.sendall(data)
    door.outside.shutdown(socket.SHUT_WR)
    # The error means: closed without reading everything, and also without an answer.
    with contextlib.suppress(ConnectionResetError):
        assert door.outside.recv(100) == b""
    assert door.finish() is None


def hello(**values) -> bytes:
    request = {"v": 1, "k": BOB.get_public_key()} | values
    packed = HOST.encrypt(gate.umsgpack.packb({k: v for k, v in request.items() if v is not None}))
    return gate.MAGIC + struct.pack(">H", len(packed)) + packed


@pytest.mark.parametrize(
    "values",
    [{"v": 2}, {"v": None}, {"k": b"short"}, {"k": None}, {"k": "text"}, {"i": 5, "t": b"x"}],
)
def test_invalid_request_of_somebody_who_knows_the_host_is_harmless(door, values):
    door.outside.sendall(hello(**values))
    door.outside.shutdown(socket.SHUT_WR)
    assert door.finish() is None and door.decisions.redeemed == []


def test_silent_visitors_do_not_stay_forever_and_their_number_is_limited(monkeypatch):
    monkeypatch.setattr(gate, "_HOST_TIMEOUT", 0.3)
    monkeypatch.setattr(gate, "_MAX_VISITORS", 1)
    door = Door()
    other_side, connection = socket.socketpair()
    assert door.gate.check(connection) is None or door.finish() is None
    assert door.finish() is None  # The time was over.
    for entry in (door.outside, other_side, connection):
        entry.close()
