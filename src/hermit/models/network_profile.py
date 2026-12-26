"""Network profiles: which network Hermit uses, and with which identity and data."""

from dataclasses import dataclass
from enum import StrEnum

#: The profile that every installation has. It keeps the data of Hermit 0.1.
PUBLIC_PROFILE_ID = "public"


class NetworkMode(StrEnum):
    #: The interfaces chosen by the user, without access control. Anybody may be connected.
    PUBLIC = "public"
    #: Exactly one interface, protected with an Interface Access Code. Never anything else.
    PRIVATE = "private"
    #: Local discovery without access control and without any TCP connection.
    LOCAL_ONLY = "local_only"


class Transport(StrEnum):
    """How connections to other computers are opened."""

    DIRECT = "direct"
    #: Everything goes through the Tor network, or nowhere.
    TOR = "tor"


class ConnectionType(StrEnum):
    """How a private network is connected."""

    LAN = "lan"
    TCP_HOST = "tcp_host"
    #: Connects to the host. Its endpoint can be an onion address.
    TCP_CLIENT = "tcp_client"
    #: Hosts the network as an onion service, without any open port on this computer.
    ONION_HOST = "onion_host"


class AccessMode(StrEnum):
    """What somebody needs to take part in a private network."""

    #: The network identifier and the password. Whoever has them cannot be excluded.
    PASSWORD = "password"
    #: The host only lets in members that it knows. Each one has joined with an invitation.
    MEMBERS = "members"


class ProfileState(StrEnum):
    READY = "ready"
    #: Created with an invitation that the host has not accepted yet.
    JOINING = "joining"
    #: The user has left the private network. The password is deleted, the data is kept.
    LEFT = "left"
    #: The data is deleted at the next start, because it was in use when the user asked for it.
    DELETING = "deleting"


@dataclass(frozen=True, slots=True)
class NetworkProfile:
    """One network with its own identity, contacts and history.

    The password of a private network is not part of this class, so that it cannot get into
    a log or a user interface by accident.
    """

    id: str
    display_name: str
    mode: NetworkMode
    state: ProfileState = ProfileState.READY
    #: The following values are only used by private networks.
    connection: ConnectionType | None = None
    #: Shared by all members. It is no secret, but it is needed together with the password.
    network_id: str | None = None
    #: Listen address of a host, or the address of the host for a client. The onion address of an
    #: onion host is empty until Tor has created it.
    host: str | None = None
    port: int | None = None
    transport: Transport = Transport.DIRECT
    access: AccessMode = AccessMode.PASSWORD
    #: Public key of the host, if only members are let in. It proves that the host is the one
    #: that has created the invitation.
    host_key: str | None = None
    #: A host only listens after the user has switched it on.
    hosting_enabled: bool = False
    #: This user has created the network.
    is_owner: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def is_private(self) -> bool:
        return self.mode is NetworkMode.PRIVATE

    @property
    def is_host(self) -> bool:
        return self.connection in (ConnectionType.TCP_HOST, ConnectionType.ONION_HOST)

    @property
    def is_onion(self) -> bool:
        """True for a private network whose host is an onion service."""
        return self.connection is ConnectionType.ONION_HOST or (
            self.is_private and is_onion_name(self.host or "")
        )

    @property
    def uses_tor(self) -> bool:
        return self.transport is Transport.TOR

    @property
    def is_original(self) -> bool:
        return self.id == PUBLIC_PROFILE_ID

    @property
    def endpoint(self) -> str | None:
        if self.host is None or self.port is None:
            return None
        return f"[{self.host}]:{self.port}" if ":" in self.host else f"{self.host}:{self.port}"


def is_onion_name(host: str) -> bool:
    """Whether a host only exists inside the Tor network."""
    return host.lower().endswith(".onion")
