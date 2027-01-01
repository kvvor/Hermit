"""A TCP interface of Reticulum whose connection is opened by Hermit.

RNS 1.6 cannot use a SOCKS proxy. Its ``TCPClientInterface`` opens the connection in a single
method, and everything after that only works with an open socket. This class replaces that one
method, so the framing, the encryption and the behaviour after a lost connection are those of
Reticulum. There is no local port in between that another program could use.
"""

import logging
import random
import socket
import threading
import time
from collections.abc import Callable

import RNS
from RNS.Interfaces.TCPInterface import TCPClientInterface

from hermit.core.errors import HermitError, NetworkError
from hermit.network.connector import CANCELLED
from hermit.network.rns_compat import describe_socket_error

log = logging.getLogger(__name__)

#: Returns an open connection. The argument tells whether the attempt was cancelled.
type OpenConnection = Callable[[Callable[[], bool]], socket.socket]

#: Pauses in addition to the five seconds that Reticulum waits. The last one is repeated.
RETRY_PAUSES = (0.0, 0.0, 5.0, 15.0, 30.0, 55.0)


class OutboundInterface(TCPClientInterface):
    def __init__(
        self,
        owner: object,
        name: str,
        host: str,
        port: int,
        opener: OpenConnection,
        *,
        uses_tor: bool,
    ) -> None:
        # RNS only uses the target for its own log lines and for the hash of the interface.
        super().__init__(owner, {"name": name, "target_host": host, "target_port": port})
        self._opener = opener
        self.uses_tor = uses_tor
        self._failures = 0
        self._hurry = threading.Event()
        self.hermit_last_error: str | None = None
        #: When anything was received for the last time, or when the connection was opened.
        self.heard_at = 0.0

    def retry_now(self) -> None:
        """End the pause before the next attempt."""
        self._failures = 0
        self._hurry.set()

    def drop_connection(self) -> None:
        """Close a connection that is probably dead. Reticulum then opens a new one."""
        connection = self.socket
        if connection is not None and self.online:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError as exc:
                log.debug("The connection was already closed: %s", exc.strerror)

    def connect(self, initial: bool = False) -> bool:
        """Called by RNS on a thread of its own, for the first and for every later attempt."""
        connection = None
        try:
            self._pause()
            connection = self._opener(lambda: self.detached)
            if self.detached:
                raise NetworkError(CANCELLED)
            self.socket = connection
            # The same steps as in TCPClientInterface.connect after the socket is open.
            self.wants_tunnel = True
            self.remote_transport = None
            self.synthesis_received = False
            RNS.Transport.synthesize_tunnel(self)
        except Exception as exc:  # RNS handles every connection error the same way
            if connection is not None:
                connection.close()
            self.socket = None
            self._failures += 1
            is_known = isinstance(exc, HermitError)
            self.hermit_last_error = exc.user_message if is_known else describe_socket_error(exc)
            if not self.detached:
                log.info("Connection failed: %s", self.hermit_last_error)
            if initial:
                return False
            raise
        self._failures = 0
        self.hermit_last_error = None
        self.heard_at = time.monotonic()
        self.online, self.writing, self.never_connected = True, False, False
        log.info("Connection established")
        return True

    def process_incoming(self, data: bytes) -> None:
        self.heard_at = time.monotonic()
        super().process_incoming(data)

    def _pause(self) -> None:
        seconds = RETRY_PAUSES[min(self._failures, len(RETRY_PAUSES) - 1)]
        self._hurry.clear()
        if seconds:
            # Members of one network must not all return at the same moment.
            self._hurry.wait(seconds * random.uniform(0.8, 1.2))

    def detach(self) -> None:
        super().detach()
        self._hurry.set()
