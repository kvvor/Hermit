"""Truthful description of the current network state.

Nothing here says anything about whether a *particular* contact is online. Reticulum has no
presence mechanism, and Hermit does not pretend that it has.
"""

from dataclasses import dataclass, field
from enum import StrEnum


class NetworkPhase(StrEnum):
    """Lifecycle of the network stack inside this process."""

    INITIALIZING = "initializing"
    RUNNING = "running"
    ERROR = "error"
    STOPPED = "stopped"


class TcpState(StrEnum):
    DISABLED = "disabled"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"


class NetworkState(StrEnum):
    """Single headline state for the status indicator."""

    INITIALIZING = "initializing"
    LOCAL_ACTIVE = "local_active"
    TCP_CONNECTING = "tcp_connecting"
    TCP_CONNECTED = "tcp_connected"
    TCP_DISCONNECTED = "tcp_disconnected"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class LanStatus:
    enabled: bool = False
    #: The interface is listening. This does not mean that anyone else is reachable.
    active: bool = False
    #: Other Reticulum nodes heard on the local network.
    peers: int = 0
    problem: str | None = None


@dataclass(frozen=True, slots=True)
class TcpStatus:
    state: TcpState = TcpState.DISABLED
    endpoint: str | None = None
    last_error: str | None = None


@dataclass(frozen=True, slots=True)
class NetworkStatus:
    phase: NetworkPhase = NetworkPhase.INITIALIZING
    lan: LanStatus = field(default_factory=LanStatus)
    tcp: TcpStatus = field(default_factory=TcpStatus)
    error: str | None = None
    #: False while the one-time proof of work for the local address is being computed. Other
    #: nodes cannot discover this address before it is finished.
    address_ready: bool = False

    @property
    def headline(self) -> NetworkState:
        if self.phase is NetworkPhase.INITIALIZING:
            return NetworkState.INITIALIZING
        if self.phase is NetworkPhase.ERROR:
            return NetworkState.ERROR
        if self.phase is NetworkPhase.STOPPED:
            return NetworkState.UNAVAILABLE
        if self.tcp.state is TcpState.CONNECTED:
            return NetworkState.TCP_CONNECTED
        if self.lan.active:
            return NetworkState.LOCAL_ACTIVE
        if self.tcp.state is TcpState.CONNECTING:
            return NetworkState.TCP_CONNECTING
        if self.tcp.state is TcpState.DISCONNECTED:
            return NetworkState.TCP_DISCONNECTED
        return NetworkState.UNAVAILABLE

    @property
    def has_interface(self) -> bool:
        """True if at least one interface can currently carry packets."""
        return self.phase is NetworkPhase.RUNNING and (
            self.lan.active or self.tcp.state is TcpState.CONNECTED
        )

    @property
    def has_evidence_of_peers(self) -> bool:
        """True only if another Reticulum node has actually been observed."""
        return self.phase is NetworkPhase.RUNNING and (
            self.lan.peers > 0 or self.tcp.state is TcpState.CONNECTED
        )
