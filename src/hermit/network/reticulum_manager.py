"""Lifecycle and diagnostics of the Reticulum instance."""

import logging
import time
from pathlib import Path

import RNS
from RNS.Interfaces.AutoInterface import AutoInterface
from RNS.Interfaces.Interface import Interface
from RNS.Interfaces.TCPInterface import TCPClientInterface

from hermit.core.errors import HermitError, NetworkError
from hermit.models.network import HostStatus, LanStatus, Membership, TcpState, TcpStatus
from hermit.models.network_profile import ConnectionType, NetworkMode
from hermit.network import rns_compat
from hermit.network.lan_devices import find_lan_devices
from hermit.network.membership import MembershipCheck
from hermit.network.network_config import (
    LAN_INTERFACE,
    TCP_INTERFACE,
    NetworkConfig,
    render_reticulum_config,
    write_reticulum_config,
)
from hermit.network.private_interfaces import (
    NOT_PROTECTED,
    add_private_interface,
    everything_is_protected,
)

log = logging.getLogger(__name__)

PORT_IN_USE = (
    "Another Reticulum program on this computer already uses the local discovery port. "
    "Close it and restart Hermit to use the local network."
)
NO_ADAPTER = "No connected network adapter with an IPv6 link-local address was found."
NO_MULTICAST = (
    "No multicast traffic is received. A firewall or the network may block local discovery."
)
LAN_FAILED = "The local network interface could not be started."
SHARED_INSTANCE = (
    "Reticulum has joined another program on this computer although Hermit does not allow that. "
    "The network was stopped."
)

#: AutoInterface needs a few seconds before the absence of multicast echoes means anything.
_MULTICAST_GRACE_SECONDS = 15.0
#: The address of a VPN only exists while the VPN is connected.
_HOST_RETRY_SECONDS = 15.0


class ReticulumManager:
    """Starts Reticulum once per process and reports on its interfaces.

    RNS keeps its state in module globals and cannot be started a second time in the same
    process. Changed network settings therefore need an application restart.
    """

    def __init__(self, directory: Path, config: NetworkConfig, *, debug: bool = False) -> None:
        self._directory = directory
        self._config = config
        self._debug = debug
        self._lan_problem: str | None = None
        self._host_problem: str | None = None
        self._private_interface: Interface | None = None
        self._membership: MembershipCheck | None = None
        self._next_host_attempt = 0.0
        self._started_at = 0.0
        self._running = False

    def start(self) -> None:
        """Start Reticulum. Blocks for several seconds and must not run on the GUI thread."""
        rns_compat.install(on_panic=self._interface_failed)
        private = self._config.private
        uses_lan = private.connection is ConnectionType.LAN if private else self._config.lan_enabled
        devices = self._select_lan_devices() if uses_lan else None
        try:
            write_reticulum_config(self._directory, render_reticulum_config(self._config, devices))
            RNS.Reticulum(
                configdir=str(self._directory),
                loglevel=RNS.LOG_DEBUG if self._debug else RNS.LOG_WARNING,
                logdest=rns_compat.forward_log,
            )
        except HermitError:
            raise
        except Exception as exc:
            log.exception("Reticulum could not be started")
            raise NetworkError(
                "The Reticulum network stack could not be started. Details are in the log file."
            ) from exc
        self._started_at = time.monotonic()
        self._running = True
        instance = RNS.Reticulum.get_instance()
        if instance.is_connected_to_shared_instance or instance.is_shared_instance:
            raise NetworkError(SHARED_INSTANCE)
        if self._config.mode is NetworkMode.PRIVATE:
            self._start_private_network(devices or [])
        else:
            self._remove_failed_lan_interface()
        log.info(
            "Reticulum %s started (%s, local network: %s, TCP: %s)",
            RNS.__version__,
            self._config.mode,
            "on" if devices else "off",
            "on" if self._config.tcp_enabled or (private and private.endpoint) else "off",
        )

    # --- Private networks -----------------------------------------------------------------------

    def _start_private_network(self, devices: list[str]) -> None:
        """Add the protected interface, and nothing if that is not possible."""
        private = self._config.private
        self.check_isolation()
        if private is None:
            log.warning("The access data of the private network are missing")
        elif private.is_host:
            if private.hosting_enabled:
                self._try_to_host()
        elif private.connection is ConnectionType.TCP_CLIENT or devices:
            self._add_private(devices)

    def _add_private(self, devices: list[str]) -> None:
        private = self._config.private
        assert private is not None
        interface = add_private_interface(private, devices)
        self.check_isolation()
        self._private_interface = interface
        is_lan = private.connection is ConnectionType.LAN
        self._membership = MembershipCheck(
            interface, answers=is_lan or private.is_host, asks=not private.is_host
        )

    def _try_to_host(self) -> None:
        self._next_host_attempt = time.monotonic() + _HOST_RETRY_SECONDS
        try:
            self._add_private([])
            self._host_problem = None
        except NetworkError as exc:
            self._host_problem = exc.user_message

    def poll(self) -> None:
        """Do what has to be done repeatedly while the network runs."""
        if self._config.mode is not NetworkMode.PRIVATE:
            return
        self.check_isolation()
        private = self._config.private
        if (
            private is not None
            and private.is_host
            and private.hosting_enabled
            and self._private_interface is None
            and time.monotonic() >= self._next_host_attempt
        ):
            self._try_to_host()

    def check_isolation(self) -> None:
        """Raise ``NetworkError`` if a private network has an unprotected interface."""
        if self._config.mode is NetworkMode.PRIVATE and not everything_is_protected():
            log.critical("An unprotected interface was found in a private network")
            raise NetworkError(NOT_PROTECTED)

    def membership(self) -> Membership:
        if self._config.mode is not NetworkMode.PRIVATE:
            return Membership.NOT_USED
        if self._membership is None or self._config.private is None:
            return Membership.UNKNOWN
        if self._config.private.is_host:
            return Membership.VERIFIED if self.host_status().members else Membership.UNKNOWN
        connected = self.lan_status().peers > 0 or self.tcp_status().state is TcpState.CONNECTED
        return self._membership.poll(connected=connected)

    def host_status(self) -> HostStatus:
        private = self._config.private
        if private is None or not private.is_host:
            return HostStatus()
        interface = self._private_interface
        if interface is None or not interface.online:
            return HostStatus(
                enabled=private.hosting_enabled,
                endpoint=private.endpoint,
                problem=self._host_problem,
            )
        clients = [client for client in list(interface.spawned_interfaces) if client.online]
        # RNS 1.6 nodes introduce themselves on every new connection. The flag is only set if
        # the access code of that packet was valid.
        members = sum(1 for client in clients if client.synthesis_received)
        rejected = sum(
            1 for client in clients if client.ifac_violations and not client.synthesis_received
        )
        return HostStatus(True, True, private.endpoint, len(clients), members, rejected)

    # --- State ------------------------------------------------------------------------------------

    def lan_status(self) -> LanStatus:
        private = self._config.private
        if private is not None and private.connection is ConnectionType.LAN:
            interface = self._private_interface
        elif self._config.lan_enabled:
            interface = self._find(LAN_INTERFACE, AutoInterface)
        else:
            return LanStatus()
        if interface is None or not interface.online:
            return LanStatus(enabled=True, problem=self._lan_problem)
        peers = interface.peer_count
        # AutoInterface hears its own multicast announcements. Without that echo an adapter
        # is disconnected or filtered, whatever the "online" flag says.
        timed_out = dict(interface.timed_out_interfaces)
        silent = bool(timed_out) and all(
            timed_out.get(name, False) for name in list(interface.adopted_interfaces)
        )
        problem = None
        if peers == 0 and silent:
            if time.monotonic() - self._started_at > _MULTICAST_GRACE_SECONDS:
                problem = NO_MULTICAST
            return LanStatus(enabled=True, problem=problem)
        return LanStatus(enabled=True, active=True, peers=peers)

    def tcp_status(self) -> TcpStatus:
        private = self._config.private
        if private is not None and private.connection is ConnectionType.TCP_CLIENT:
            interface, endpoint = self._private_interface, private.endpoint
        elif self._config.tcp_enabled:
            interface = self._find(TCP_INTERFACE, TCPClientInterface)
            endpoint = self._config.endpoint
        else:
            return TcpStatus()
        if interface is None:
            return TcpStatus(TcpState.DISCONNECTED, endpoint)
        error = getattr(interface, "hermit_last_error", None)
        if interface.online:
            return TcpStatus(TcpState.CONNECTED, endpoint)
        if interface.never_connected and error is None:
            return TcpStatus(TcpState.CONNECTING, endpoint)
        return TcpStatus(TcpState.DISCONNECTED, endpoint, error or "The connection was lost.")

    def _select_lan_devices(self) -> list[str] | None:
        try:
            devices = find_lan_devices(self._config.lan_devices)
        except Exception:  # depends on OS network calls; TCP must still start
            log.exception("Network adapters could not be examined")
            self._lan_problem = LAN_FAILED
            return None
        if not devices.usable:
            self._lan_problem = PORT_IN_USE if devices.port_in_use else NO_ADAPTER
            log.warning("Local network is unavailable: %s", self._lan_problem)
            return None
        return devices.usable

    def _interface_failed(self) -> None:
        """Replacement for ``RNS.panic``: remember the failure and carry on."""
        log.error("Reticulum reported a fatal interface error")

    def _remove_failed_lan_interface(self) -> None:
        interface = self._find(LAN_INTERFACE, AutoInterface)
        if interface is not None and not interface.final_init_done:
            self._lan_problem = LAN_FAILED
            interface.detach()
            RNS.Transport.remove_interface(interface)

    def _find[T: Interface](self, name: str, kind: type[T]) -> T | None:
        if not self._running:
            return None
        for interface in list(RNS.Transport.interfaces):
            if type(interface) is kind and interface.name == name:
                return interface
        return None
