"""A connection test for one TCP endpoint, on request of the user.

It opens a TCP connection and closes it again. Nothing is sent, so it says nothing about whether
a Reticulum node is listening there.
"""

import errno
import socket
import threading
from collections.abc import Callable
from enum import StrEnum

from hermit.core.errors import HermitError

TIMEOUT_SECONDS = 8.0

_REFUSED = {errno.ECONNREFUSED, 10061}
_TIMED_OUT = {errno.ETIMEDOUT, 10060}


class EndpointResult(StrEnum):
    REACHABLE = "reachable"
    TIMED_OUT = "timed_out"
    REFUSED = "refused"
    UNRESOLVED = "unresolved"
    FAILED = "failed"


#: Opens a connection, and gives up as soon as the function that it gets returns ``True``.
Connect = Callable[[Callable[[], bool]], socket.socket]


def check_endpoint(host: str, port: int, timeout: float = TIMEOUT_SECONDS) -> EndpointResult:
    """Connect once. Blocks for the timeout, and longer if the name server does not answer."""
    return _attempt(lambda: socket.create_connection((host, port), timeout=timeout))


def _attempt(connect: Callable[[], socket.socket]) -> EndpointResult:
    try:
        connect().close()
    except TimeoutError:
        return EndpointResult.TIMED_OUT
    except (socket.gaierror, UnicodeError):
        return EndpointResult.UNRESOLVED
    except OSError as exc:
        if isinstance(exc, HermitError):  # Refused by the policy, which has its own text.
            raise
        if exc.errno in _REFUSED:
            return EndpointResult.REFUSED
        return EndpointResult.TIMED_OUT if exc.errno in _TIMED_OUT else EndpointResult.FAILED
    return EndpointResult.REACHABLE


class EndpointCheck:
    """Runs one check in the background and reports exactly one result in time."""

    def __init__(
        self,
        host: str,
        port: int,
        report: Callable[["EndpointCheck", EndpointResult], None],
        timeout: float = TIMEOUT_SECONDS,
        connect: Connect | None = None,
    ) -> None:
        #: What Hermit or Tor says about a failure, if that is more than the result.
        self.problem: str | None = None
        self._connect = connect
        self._target = (host, port)
        self._report = report
        self._timeout = timeout
        self._lock = threading.Lock()
        self._is_done = False
        # Looking up a name has no timeout of its own, so the limit needs a second thread.
        self._limit = threading.Timer(timeout + 1, self._finish, (EndpointResult.TIMED_OUT,))
        self._limit.daemon = True
        self._thread = threading.Thread(target=self._run, name="hermit-endpoint", daemon=True)

    def start(self) -> None:
        self._limit.start()
        self._thread.start()

    def cancel(self) -> None:
        """Nobody is interested in the result any more."""
        with self._lock:
            self._is_done = True
        self._limit.cancel()

    def _run(self) -> None:
        if self._connect is None:
            self._finish(check_endpoint(*self._target, self._timeout))
            return
        connect = self._connect
        try:
            result = _attempt(lambda: connect(lambda: self._is_done))
        except HermitError as exc:
            result, self.problem = EndpointResult.FAILED, exc.user_message
        self._finish(result)

    def _finish(self, result: EndpointResult) -> None:
        with self._lock:
            if self._is_done:
                return
            self._is_done = True
        self._limit.cancel()
        self._report(self, result)
