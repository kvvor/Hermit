"""Lifecycle and diagnostics of the Reticulum instance."""

import logging
import time
from pathlib import Path

import RNS
from RNS.Interfaces.AutoInterface import AutoInterface
from RNS.Interfaces.Interface import Interface
from RNS.Interfaces.TCPInterface import TCPClientInterface

from hermit.core.errors import HermitError, NetworkError
from hermit.models.network import LanStatus, TcpState, TcpStatus
from hermit.network import rns_compat
from hermit.network.lan_devices import find_lan_devices
from hermit.network.network_config import (
    LAN_INTERFACE,
    TCP_INTERFACE,
    NetworkConfig,
    render_reticulum_config,
    write_reticulum_config,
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

#: AutoInterface needs a few seconds before the absence of multicast echoes means anything.
_MULTICAST_GRACE_SECONDS = 15.0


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
        self._started_at = 0.0
        self._running = False

    def start(self) -> None:
        """Start Reticulum. Blocks for several seconds and must not run on the GUI thread."""
        rns_compat.install(on_panic=self._interface_failed)
        devices = self._select_lan_devices()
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
        self._remove_failed_lan_interface()
        log.info(
            "Reticulum %s started (local network: %s, TCP: %s)",
            RNS.__version__,
            "on" if devices else "off",
            "on" if self._config.tcp_enabled else "off",
        )

    def lan_status(self) -> LanStatus:
        if not self._config.lan_enabled:
            return LanStatus()
        interface = self._find(LAN_INTERFACE, AutoInterface)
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
        if not self._config.tcp_enabled:
            return TcpStatus()
        interface = self._find(TCP_INTERFACE, TCPClientInterface)
        endpoint = self._config.endpoint
        if interface is None:
            return TcpStatus(TcpState.DISCONNECTED, endpoint)
        error = getattr(interface, "hermit_last_error", None)
        if interface.online:
            return TcpStatus(TcpState.CONNECTED, endpoint)
        if interface.never_connected and error is None:
            return TcpStatus(TcpState.CONNECTING, endpoint)
        return TcpStatus(TcpState.DISCONNECTED, endpoint, error or "The connection was lost.")

    def _select_lan_devices(self) -> list[str] | None:
        if not self._config.lan_enabled:
            return None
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
