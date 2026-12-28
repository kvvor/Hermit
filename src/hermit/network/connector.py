"""Opens connections to other computers, in the only way that the policy of the profile allows."""

import logging
import socket
from collections.abc import Callable

from hermit.core.errors import BlockedError, NetworkError
from hermit.core.network_policy import NO_DIRECT, NetworkPolicy, UpdatePolicy
from hermit.models.network_profile import Transport, is_onion_name
from hermit.network.tor.manager import TorManager

log = logging.getLogger(__name__)

_DIRECT_TIMEOUT = 10.0
CANCELLED = "The connection attempt was cancelled."


class Connector:
    """There is exactly one for a profile, and it cannot be changed while the program runs.

    With Tor there is no code path that leads to a direct connection: if Tor is not available, the
    caller waits or gets an error.
    """

    def __init__(self, policy: NetworkPolicy, tor: TorManager | None = None) -> None:
        if policy.transport is Transport.TOR and tor is None:
            raise ValueError("this policy needs Tor")
        self._policy = policy
        self._tor = tor if policy.transport is Transport.TOR else None

    @property
    def policy(self) -> NetworkPolicy:
        return self._policy

    @property
    def tor(self) -> TorManager | None:
        return self._tor

    def open(self, host: str, port: int, is_cancelled: Callable[[], bool]) -> socket.socket:
        """Return an open connection. Waits for Tor for as long as that takes.

        Raises ``NetworkError`` or another ``OSError``.
        """
        if self._tor is not None:
            if not self._tor.wait_until_ready(is_cancelled):
                raise NetworkError(CANCELLED)
            connection = self._tor.connect(host, port)
        else:
            if is_onion_name(host):
                raise BlockedError(NO_DIRECT)
            self._policy.authorize_connection(host)
            connection = socket.create_connection((host, port), timeout=_DIRECT_TIMEOUT)
        return _prepared(connection)

    def open_for_updates(
        self, host: str, port: int, permission: UpdatePolicy, is_cancelled: Callable[[], bool]
    ) -> socket.socket:
        """Return an open connection to GitHub. Only the update service uses this.

        A private network has no other connection to the Internet, so the permission of the user
        is what counts there. With Tor, these connections use circuits of their own: nobody
        should see that the visitor of GitHub also takes part in a Reticulum network.
        """
        permission.authorize()
        if permission.transport is not self._policy.transport:
            raise BlockedError(NO_DIRECT)
        if self._tor is not None:
            if not self._tor.wait_until_ready(is_cancelled):
                raise NetworkError(CANCELLED)
            return _prepared(self._tor.connect(host, port, purpose="updates"))
        return _prepared(socket.create_connection((host, port), timeout=_DIRECT_TIMEOUT))


def _prepared(connection: socket.socket) -> socket.socket:
    connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    connection.settimeout(None)
    return connection
