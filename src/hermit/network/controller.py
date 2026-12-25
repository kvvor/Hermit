"""Runs the network stack on its own thread."""

import logging
import threading
import time
from collections.abc import Callable, Iterable

from hermit.core.errors import HermitError, NetworkError
from hermit.models.network import NetworkPhase, NetworkStatus, TcpState
from hermit.models.network_profile import NetworkMode
from hermit.network import rns_compat
from hermit.network.lxmf_service import LxmfService
from hermit.network.reticulum_manager import ReticulumManager

log = logging.getLogger(__name__)

_POLL_SECONDS = 1.0
NOBODY_CONNECTED = (
    "Nobody is connected right now, so nobody would receive the announcement. Try again when "
    "the network is connected."
)


class AnnouncePolicy:
    """Decides when the local address is announced, if the user has switched that on.

    The address is announced after start, when a new connection makes new nodes reachable, and
    otherwise every few hours. The announcement after a new connection matters: a transport
    node that has just been restarted does not know this address, and by default it drops
    path requests for addresses it does not know.

    Every announcement is relayed through the whole reachable network. The pause between them
    therefore doubles for as long as a connection keeps failing and returning.
    """

    MIN_PAUSE = 10.0
    MAX_PAUSE = 15 * 60.0
    REFRESH_INTERVAL = 6 * 60 * 60.0

    def __init__(self) -> None:
        self._last: float | None = None
        self._pause = self.MIN_PAUSE
        self._pending = False
        self._had_tcp = False
        self._had_peers = False
        self._members = 0

    def announced(self, now: float) -> None:
        # Longer than the longest pause, or the pause itself would count as a quiet period.
        if self._last is not None and now - self._last < 2 * self.MAX_PAUSE:
            self._pause = min(self._pause * 2, self.MAX_PAUSE)
        else:
            self._pause = self.MIN_PAUSE
        self._last = now
        self._pending = False

    def is_due(self, status: NetworkStatus, now: float) -> bool:
        has_tcp = status.tcp.state is TcpState.CONNECTED
        has_peers = status.lan.peers > 0
        members = status.host.members
        if (
            (has_tcp and not self._had_tcp)
            or (has_peers and not self._had_peers)
            or members > self._members
        ):
            self._pending = True
        self._had_tcp, self._had_peers, self._members = has_tcp, has_peers, members

        if not (status.address_ready and status.has_evidence_of_peers):
            return False
        if self._last is None:
            return True
        elapsed = now - self._last
        return (self._pending and elapsed >= self._pause) or elapsed >= self.REFRESH_INTERVAL


class NetworkController:
    """Starts, observes and stops Reticulum and LXMF.

    All blocking work happens on one dedicated thread. The status is polled, because RNS
    offers no notification when an interface goes up or down.
    """

    def __init__(
        self,
        manager: ReticulumManager,
        lxmf: LxmfService,
        mode: NetworkMode,
        ignored: Callable[[], Iterable[str]],
        auto_announce: Callable[[], bool],
        on_status: Callable[[NetworkStatus], None],
        on_ready: Callable[[], None],
        on_announced: Callable[[], None],
    ) -> None:
        self._manager = manager
        self._lxmf = lxmf
        self._mode = mode
        self._ignored = ignored
        self._auto_announce = auto_announce
        self._on_status = on_status
        self._on_ready = on_ready
        self._on_announced = on_announced
        self._status = NetworkStatus(mode=mode)
        self._policy = AnnouncePolicy()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="hermit-network", daemon=True)

    @property
    def status(self) -> NetworkStatus:
        return self._status

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        """Stop the network and wait until its state is saved."""
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.error("The network thread did not stop in time")

    def announce_now(self) -> None:
        """Announce once because the user asked for it. Raises ``NetworkError`` on failure."""
        if not self._status.has_neighbours:
            raise NetworkError(NOBODY_CONNECTED)
        self._announce()

    def _announce(self) -> None:
        self._lxmf.announce()
        self._policy.announced(time.monotonic())
        self._on_announced()

    def _run(self) -> None:
        self._on_status(self._status)
        try:
            self._manager.start()
            self._lxmf.start(self._ignored())
            self._set_status(self._read_status())
            self._on_ready()
            while not self._stop.wait(_POLL_SECONDS):
                self._poll()
        except HermitError as exc:
            log.error("Network error: %s", exc)
            self._fail(exc.user_message)
        except Exception:  # last resort of a thread; reported to the user
            log.exception("The network thread failed")
            self._fail("The network stopped because of an unexpected error. See the log file.")
        finally:
            # Also after an error: nothing may stay connected that Hermit does not control.
            rns_compat.shut_down(self._lxmf.router)
            log.info("Network stopped")

    def _poll(self) -> None:
        self._manager.poll()
        self._set_status(self._read_status())
        if self._auto_announce() and self._policy.is_due(self._status, time.monotonic()):
            try:
                self._announce()
            except NetworkError as exc:  # The connection was lost a moment ago.
                log.info("Not announced: %s", exc)

    def _read_status(self) -> NetworkStatus:
        return NetworkStatus(
            phase=NetworkPhase.RUNNING,
            lan=self._manager.lan_status(),
            tcp=self._manager.tcp_status(),
            address_ready=self._lxmf.address_ready,
            mode=self._mode,
            host=self._manager.host_status(),
            membership=self._manager.membership(),
        )

    def _set_status(self, status: NetworkStatus) -> None:
        if status != self._status:
            self._status = status
            self._on_status(status)

    def _fail(self, message: str) -> None:
        self._set_status(NetworkStatus(NetworkPhase.ERROR, error=message, mode=self._mode))
