"""Truthful description of the current network state.

Nothing here says anything about whether a *particular* contact is online. Reticulum has no
presence mechanism, and Hermit does not pretend that it has.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from hermit.models.access import JoinState, JoinStatus
from hermit.models.network_profile import NetworkMode, Transport
from hermit.models.tor import OnionStatus, TorState, TorStatus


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


class Membership(StrEnum):
    """What is known about the access data of a private network."""

    #: This is not a private network.
    NOT_USED = "not_used"
    #: Nobody has answered yet who could confirm them.
    UNKNOWN = "unknown"
    #: Somebody is connected, but a check was not answered. The access data may be wrong.
    NOT_VERIFIED = "not_verified"
    #: Another member has proven that it uses the same identifier and password.
    VERIFIED = "verified"


class NetworkState(StrEnum):
    """Single headline state for the status indicator."""

    INITIALIZING = "initializing"
    #: Tor is starting. Nothing is connected yet, and nothing is wrong.
    TOR_CONNECTING = "tor_connecting"
    #: Tor is not available. The kill switch keeps everything back.
    BLOCKED = "blocked"
    JOINING = "joining"
    JOIN_REFUSED = "join_refused"
    LOCAL_ACTIVE = "local_active"
    TCP_CONNECTING = "tcp_connecting"
    TCP_CONNECTED = "tcp_connected"
    TCP_DISCONNECTED = "tcp_disconnected"
    HOSTING = "hosting"
    PRIVATE_VERIFIED = "private_verified"
    PRIVATE_NOT_VERIFIED = "private_not_verified"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ListenAddress:
    """An address of this computer on which a private network can be hosted."""

    address: str
    adapter: str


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
class HostStatus:
    """The listener of a private network that is hosted by this computer."""

    enabled: bool = False
    listening: bool = False
    endpoint: str | None = None
    #: Open TCP connections, no matter whose.
    clients: int = 0
    #: Connections whose other side has proven that it is a member.
    members: int = 0
    #: Connections that only sent data with a wrong access code.
    rejected: int = 0
    problem: str | None = None


_TOR_IS_STARTING = (
    TorState.DISABLED,
    TorState.STARTING,
    TorState.BOOTSTRAPPING,
    TorState.CONNECTING,
    TorState.STOPPING,
)


@dataclass(frozen=True, slots=True)
class NetworkStatus:
    phase: NetworkPhase = NetworkPhase.INITIALIZING
    lan: LanStatus = field(default_factory=LanStatus)
    tcp: TcpStatus = field(default_factory=TcpStatus)
    error: str | None = None
    #: False while the one-time proof of work for the local address is being computed. Other
    #: nodes cannot discover this address before it is finished.
    address_ready: bool = False
    mode: NetworkMode = NetworkMode.PUBLIC
    host: HostStatus = field(default_factory=HostStatus)
    membership: Membership = Membership.NOT_USED
    transport: Transport = Transport.DIRECT
    tor: TorStatus = field(default_factory=TorStatus)
    onion: OnionStatus = field(default_factory=OnionStatus)
    joining: JoinStatus = field(default_factory=JoinStatus)
    #: The host has closed the door: this user was removed from the private network.
    is_removed: bool = False

    @property
    def uses_tor(self) -> bool:
        return self.transport is Transport.TOR

    @property
    def headline(self) -> NetworkState:
        if self.phase is NetworkPhase.INITIALIZING:
            return NetworkState.INITIALIZING
        if self.phase is NetworkPhase.ERROR:
            return NetworkState.ERROR
        if self.phase is NetworkPhase.STOPPED:
            return NetworkState.UNAVAILABLE
        if self.joining.state is JoinState.REFUSED or self.is_removed:
            return NetworkState.JOIN_REFUSED
        if self.uses_tor and not self.tor.is_connected:
            is_starting = self.tor.state in _TOR_IS_STARTING
            return NetworkState.TOR_CONNECTING if is_starting else NetworkState.BLOCKED
        if self.joining.state is not JoinState.NOT_USED:
            return NetworkState.JOINING
        if self.membership is Membership.VERIFIED:
            return NetworkState.PRIVATE_VERIFIED
        if self.host.listening:
            return NetworkState.HOSTING
        if self.membership is Membership.NOT_VERIFIED:
            return NetworkState.PRIVATE_NOT_VERIFIED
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
            self.lan.active or self.tcp.state is TcpState.CONNECTED or self.host.listening
        )

    @property
    def has_neighbours(self) -> bool:
        """True if somebody is connected who would receive a packet."""
        return self.phase is NetworkPhase.RUNNING and (
            self.lan.peers > 0 or self.tcp.state is TcpState.CONNECTED or self.host.clients > 0
        )

    @property
    def has_evidence_of_peers(self) -> bool:
        """True only if another Reticulum node of the same network has actually been observed.

        In a private network a connection alone proves nothing: the other side may use another
        password and ignore everything.
        """
        if self.membership is Membership.NOT_USED:
            return self.has_neighbours
        return self.phase is NetworkPhase.RUNNING and self.membership is Membership.VERIFIED
