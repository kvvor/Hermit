"""A small client for the control protocol of Tor (https://spec.torproject.org/control-spec/).

It only knows what Hermit needs. The library *stem* was considered: its last release is from
2023, and it covers far more than these few commands.
"""

import hashlib
import hmac
import logging
import queue
import re
import secrets
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

#: Tor does not answer while it reads its stored network data, and this can take longer than
#: fifteen seconds on a slow computer. Whoever gives up too early only makes Tor start again.
_TIMEOUT = 120.0
#: After this time without an answer nobody should believe any more that Tor works.
_SILENT_SECONDS = 15.0
_CHECK_SECONDS = 0.25
_NONCE_BYTES = 32
_SERVER_KEY = b"Tor safe cookie authentication server-to-controller hash"
_CLIENT_KEY = b"Tor safe cookie authentication controller-to-server hash"
_PAIR = re.compile(r'([A-Za-z0-9_]+)=("(?:[^"\\]|\\.)*"|\S*)')


class ControlError(Exception):
    """The control connection failed, or Tor has refused a command."""


def parse_pairs(text: str) -> dict[str, str]:
    """Return all ``KEY=value`` and ``KEY="quoted value"`` parts of a line."""
    pairs = {}
    for key, value in _PAIR.findall(text):
        is_quoted = len(value) > 1 and value.startswith('"')
        pairs[key] = re.sub(r"\\(.)", r"\1", value[1:-1]) if is_quoted else value
    return pairs


class ControlConnection:
    """One authenticated connection. It is closed for good after any error.

    ``on_event`` gets the text of every asynchronous event and ``on_closed`` nothing. Both are
    called on the thread of this connection and must return quickly. ``on_silence`` is called once
    by a request that waits for a long time, and ``is_cancelled`` ends such a request.
    """

    def __init__(
        self,
        port: int,
        cookie_file: Path,
        on_event: Callable[[str], None],
        on_closed: Callable[[], None],
        on_silence: Callable[[], None] = lambda: None,
        is_cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        self._on_event, self._on_closed = on_event, on_closed
        self._on_silence, self._is_cancelled = on_silence, is_cancelled
        self._replies: queue.SimpleQueue[list[str] | None] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._is_closed = False
        self._socket = socket.create_connection(("127.0.0.1", port), timeout=_TIMEOUT)
        self._socket.settimeout(None)
        self._stream = self._socket.makefile("rb")
        self._thread = threading.Thread(target=self._read, name="hermit-tor-control", daemon=True)
        self._thread.start()
        try:
            self._authenticate(cookie_file)
        except BaseException:
            self.close()
            raise

    @property
    def is_closed(self) -> bool:
        return self._is_closed

    def request(self, command: str) -> list[str]:
        """Send one command and return the lines of its answer without their numbers."""
        if any(ch in command for ch in "\r\n\0"):
            raise ControlError("A command must be one line.")
        with self._lock:
            if self._is_closed:
                raise ControlError("The control connection is closed.")
            try:
                self._socket.sendall(command.encode("ascii") + b"\r\n")
                reply = self._wait_for_reply()
            except (OSError, queue.Empty) as exc:
                self.close()  # A late answer would otherwise belong to the next command.
                raise ControlError("Tor does not answer.") from exc
        if reply is None:
            raise ControlError("The control connection was closed.")
        code, lines = reply[0], reply[1:]
        if not code.startswith("2"):
            raise ControlError(f"{command.split()[0]}: {code} {lines[0] if lines else ''}")
        return lines

    def info(self, key: str) -> str:
        """Return one value of GETINFO."""
        for line in self.request(f"GETINFO {key}"):
            if line.startswith(f"{key}="):
                return line.removeprefix(f"{key}=")
        raise ControlError(f"Tor does not know {key}.")

    def close(self) -> None:
        self._is_closed = True
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            log.debug("The control connection was already closed")
        self._socket.close()

    # --- Internal ---------------------------------------------------------------------------------

    def _wait_for_reply(self) -> list[str] | None:
        started, is_reported = time.monotonic(), False
        while True:
            try:
                return self._replies.get(timeout=_CHECK_SECONDS)
            except queue.Empty:
                waited = time.monotonic() - started
                if waited > _TIMEOUT or self._is_cancelled():
                    raise
            if waited > _SILENT_SECONDS and not is_reported:
                is_reported = True
                self._on_silence()

    def _authenticate(self, cookie_file: Path) -> None:
        """Prove that this program can read the cookie, and check that Tor can do it too.

        The second part matters: another program could listen on the port of a dead process.
        """
        cookie, nonce = cookie_file.read_bytes(), secrets.token_bytes(_NONCE_BYTES)
        answer = parse_pairs(self.request(f"AUTHCHALLENGE SAFECOOKIE {nonce.hex()}")[0])
        try:
            server_nonce = bytes.fromhex(answer["SERVERNONCE"])
            server_hash = bytes.fromhex(answer["SERVERHASH"])
        except (KeyError, ValueError) as exc:
            raise ControlError("Tor has sent an invalid challenge.") from exc
        message = cookie + nonce + server_nonce
        expected = hmac.new(_SERVER_KEY, message, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, server_hash):
            raise ControlError("The program on the control port is not the Tor of Hermit.")
        own = hmac.new(_CLIENT_KEY, message, hashlib.sha256).hexdigest()
        self.request(f"AUTHENTICATE {own}")

    def _read(self) -> None:
        try:
            while (reply := self._read_reply()) is not None:
                if reply[0].startswith("6"):
                    self._on_event("\n".join(reply[1:]))
                else:
                    self._replies.put(reply)
        except (OSError, ValueError) as exc:  # ValueError: the stream was closed by close().
            log.debug("The control connection ended: %s", type(exc).__name__)
        except Exception:  # last resort of a thread
            log.exception("The control connection failed")
        self._is_closed = True
        self._replies.put(None)
        self._on_closed()

    def _read_reply(self) -> list[str] | None:
        """Return the code and all lines of one reply, or ``None`` at the end."""
        lines: list[str] = []
        while raw := self._stream.readline():
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            code, separator, text = line[:3], line[3:4], line[4:]
            lines.append(text)
            if separator == "+":
                while (data := self._stream.readline()) and data.rstrip(b"\r\n") != b".":
                    lines.append(data.decode("utf-8", "replace").rstrip("\r\n"))
            elif separator != "-":
                return [code, *lines]
        return None
