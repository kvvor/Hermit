"""HTTPS requests to GitHub over the connection that the network policy allows.

``http.client`` neither knows proxies of the system nor follows redirects by itself, so nothing
can take another way than the connection it is given.
"""

import http.client
import logging
import socket
import ssl
import threading
from collections.abc import Callable, Iterator, Mapping
from urllib.parse import urljoin, urlsplit

import certifi

from hermit.core.errors import (
    BlockedError,
    NetworkError,
    UntrustedUpdateError,
    UpdateCancelledError,
    UpdateConnectionError,
    UpdateError,
)
from hermit.updates.source import UpdateSource

log = logging.getLogger(__name__)

#: Seconds without any data. Tor can be slow.
_TIMEOUT = 45.0
_MAX_REDIRECTS = 5
_REDIRECTS = {301, 302, 303, 307, 308}
CHUNK = 64 * 1024

CANCELLED = "The request was cancelled."
NOT_REACHED = "GitHub could not be reached."
INTERRUPTED = "The connection to GitHub was interrupted."
CERTIFICATE = (
    "The identity of the update server could not be verified. A program or a device in this "
    "network may intercept encrypted connections. Nothing was downloaded."
)
OTHER_SERVER = "GitHub has referred to an unknown server. Nothing was downloaded."

#: Everything that GitHub learns about the program. The version is nobody's business.
_HEADERS = {"User-Agent": "Hermit", "Accept-Encoding": "identity"}

#: Opens a connection to a host and a port, or raises ``OSError`` or ``NetworkError``.
Opener = Callable[[str, int, Callable[[], bool]], socket.socket]


class _Connection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, context: ssl.SSLContext, open_: Opener) -> None:
        super().__init__(host, port, context=context)
        self._tls, self._open = context, open_
        self.is_cancelled: Callable[[], bool] = lambda: False

    def connect(self) -> None:
        # From here on, ``cancel`` finds the socket and can end everything that waits for it.
        self.sock = plain = self._open(self.host, self.port, self.is_cancelled)
        try:
            plain.settimeout(_TIMEOUT)
            self.sock = self._tls.wrap_socket(plain, server_hostname=self.host)
            if self.is_cancelled():
                raise ConnectionAbortedError
        except BaseException:
            plain.close()
            self.close()
            raise


class Response:
    """The answer of a server. Read it completely, or use it as a context manager."""

    def __init__(self, response: http.client.HTTPResponse, connection: _Connection) -> None:
        self._response, self._connection = response, connection
        self.status = response.status
        self.headers: Mapping[str, str] = response.headers

    def chunks(self) -> Iterator[bytes]:
        try:
            while chunk := self._response.read(CHUNK):
                yield chunk
            # ``read`` does not complain if the connection has ended too early.
            if self._response.length:
                raise self._interrupted()
        except (OSError, http.client.HTTPException) as exc:
            raise self._interrupted() from exc

    def _interrupted(self) -> UpdateError:
        if self._connection.is_cancelled():
            return UpdateCancelledError(CANCELLED)
        return UpdateConnectionError(INTERRUPTED)

    def read(self, limit: int) -> bytes:
        """The whole answer. A longer one is refused."""
        data = bytearray()
        for chunk in self.chunks():
            data += chunk
            if len(data) > limit:
                raise UpdateError("The answer of GitHub is too long.")
        return bytes(data)

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class UpdateTransport:
    """Sends requests, one after the other. :meth:`cancel` can be called on any thread."""

    def __init__(self, source: UpdateSource, open_connection: Opener) -> None:
        self._hosts, self._open = source.hosts, open_connection
        self._context = ssl.create_default_context(cafile=certifi.where())
        self._context.minimum_version = ssl.TLSVersion.TLSv1_2
        if source.authority is not None:
            self._context.load_verify_locations(source.authority)
        self._lock = threading.Lock()
        self._current: _Connection | None = None
        self._is_cancelled = False

    def cancel(self) -> None:
        """End the current request, and refuse the next ones until :meth:`resume`."""
        with self._lock:
            self._is_cancelled = True
            sock = self._current.sock if self._current is not None else None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                log.debug("The connection was already closed")

    def resume(self) -> None:
        self._is_cancelled = False

    @property
    def is_cancelled(self) -> bool:
        return self._is_cancelled

    def get(self, url: str, headers: Mapping[str, str] | None = None) -> Response:
        """Return the answer, whatever its status is. Raises ``UpdateError``."""
        wanted = dict(headers or {})
        for _ in range(_MAX_REDIRECTS + 1):
            response = self._request(url, wanted)
            if response.status not in _REDIRECTS:
                return response
            response.close()
            url = urljoin(url, response.headers.get("Location") or "")
        raise UpdateError("GitHub has redirected the request too often.")

    def _request(self, url: str, headers: Mapping[str, str]) -> Response:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in self._hosts or parts.username:
            log.error("A request to an unknown server was refused")
            raise UntrustedUpdateError(OTHER_SERVER)
        connection = _Connection(parts.hostname, parts.port or 443, self._context, self._open)
        connection.is_cancelled = lambda: self._is_cancelled
        with self._lock:
            if self._is_cancelled:
                raise UpdateCancelledError(CANCELLED)
            self._current = connection
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        try:
            connection.request("GET", target or "/", headers=_HEADERS | dict(headers))
            return Response(connection.getresponse(), connection)
        except ssl.SSLCertVerificationError as exc:
            connection.close()
            log.error("The certificate of the update server is not valid: %s", exc.verify_message)
            raise UntrustedUpdateError(CERTIFICATE) from exc
        except BlockedError as exc:
            raise UpdateError(exc.user_message) from exc
        except (OSError, NetworkError, http.client.HTTPException) as exc:
            connection.close()
            log.info("A request to GitHub failed: %s", type(exc).__name__)
            if self._is_cancelled:
                raise UpdateCancelledError(CANCELLED) from exc
            reason = f" {exc.user_message}" if isinstance(exc, NetworkError) else ""
            raise UpdateConnectionError(NOT_REACHED + reason) from exc
