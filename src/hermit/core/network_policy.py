"""The one place that decides what the open network profile may do.

The policy is made once, from the profile alone, before any connection exists. It is applied three
times, and each time is sufficient on its own:

1. ``NetworkConfig.for_profile`` only contains what the policy allows, so nothing else is created.
2. Every interface asks for permission at the moment of its creation.
3. While Tor is used, ``hermit.network.guard`` refuses every other connection and every name lookup
   of this process, whoever asks for it. This is the kill switch.

There is no function that relaxes a policy. The user has to choose another transport and restart.
"""

import ipaddress
from dataclasses import dataclass

from hermit.core.errors import BlockedError, ValidationError
from hermit.models.network_profile import (
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    Transport,
    is_onion_name,
)
from hermit.models.update import Obstacle

NO_DIRECT = "Hermit has blocked a direct connection, because this network only uses Tor."
NO_LOOKUP = "Hermit has blocked a name lookup outside of Tor."
NO_LISTENING = "Hermit has refused to listen for connections from other computers."
NO_LAN = "Local discovery is not allowed in this network."
ONION_NEEDS_TOR = (
    "An onion address can only be reached through Tor. Choose “Tor” as the connection transport."
)
NO_UPDATES = "Hermit does not look for updates in this network."
TOR_NEEDS_PUBLIC_ADDRESS = (
    "This address only exists on a local network or a VPN, so Tor cannot reach it. Choose "
    "“Direct TCP”, or ask the host for an address on the Internet."
)


@dataclass(frozen=True, slots=True)
class NetworkPolicy:
    transport: Transport = Transport.DIRECT
    #: Look for others on the local network, which uses multicast.
    allows_lan: bool = False
    #: Connect to other computers without Tor.
    allows_direct: bool = False
    #: Accept connections from other computers. A listener on this computer is always allowed.
    allows_listening: bool = False

    @classmethod
    def for_profile(cls, profile: NetworkProfile) -> "NetworkPolicy":
        if profile.transport is Transport.TOR:
            return cls(Transport.TOR)
        match profile.mode, profile.connection:
            case NetworkMode.PUBLIC, _:
                return cls(allows_lan=True, allows_direct=True)
            case NetworkMode.LOCAL_ONLY, _:
                return cls(allows_lan=True)
            case NetworkMode.PRIVATE, ConnectionType.LAN:
                return cls(allows_lan=True)
            case NetworkMode.PRIVATE, ConnectionType.TCP_CLIENT:
                return cls(allows_direct=True)
            case NetworkMode.PRIVATE, ConnectionType.TCP_HOST:
                return cls(allows_listening=True)
        return cls()

    @property
    def kill_switch(self) -> bool:
        """True if nothing may leave this process except through Tor."""
        return self.transport is Transport.TOR

    # --- Permissions. All of them raise ``BlockedError``. -----------------------------------------

    def authorize_lan(self) -> None:
        if not self.allows_lan:
            raise BlockedError(NO_LAN)

    def authorize_connection(self, host: str) -> None:
        if not (self.allows_direct or is_this_computer(host)):
            raise BlockedError(NO_DIRECT)

    def authorize_lookup(self, name: str) -> None:
        """Allow a question to the name servers of the system."""
        if not (self.allows_direct or is_this_computer(name) or _is_address(name)):
            raise BlockedError(NO_LOOKUP)

    def authorize_listening(self, address: str) -> None:
        if not (self.allows_listening or is_this_computer(address)):
            raise BlockedError(NO_LISTENING)


@dataclass(frozen=True, slots=True)
class UpdatePolicy:
    """Whether Hermit may ask GitHub for a new version, and which way it has to take.

    ``transport`` is always the one of the network. There is no other way if that one fails.
    """

    transport: Transport
    obstacle: Obstacle | None = None

    @classmethod
    def for_profile(cls, profile: NetworkProfile, *, consent: bool) -> "UpdatePolicy":
        """``consent`` is the permission of the user for this one private network."""
        obstacle = None
        if profile.mode is NetworkMode.LOCAL_ONLY:
            obstacle = Obstacle.LOCAL_ONLY
        elif profile.mode is NetworkMode.PRIVATE and not consent:
            obstacle = Obstacle.NEEDS_CONSENT
        return cls(profile.transport, obstacle)

    def authorize(self) -> None:
        if self.obstacle is not None:
            raise BlockedError(NO_UPDATES)


def check_endpoint(transport: Transport, host: str) -> None:
    """Raise ``ValidationError`` if this transport can never reach this host."""
    if transport is Transport.DIRECT:
        if is_onion_name(host):
            raise ValidationError(ONION_NEEDS_TOR)
        return
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        is_local = host.lower() == "localhost" or host.lower().endswith((".local", ".lan"))
    else:
        is_local = not address.is_global
    if is_local:
        raise ValidationError(TOR_NEEDS_PUBLIC_ADDRESS)


def is_this_computer(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.partition("%")[0]).is_loopback
    except ValueError:
        return False


def _is_address(text: str) -> bool:
    """A number is not looked up anywhere."""
    try:
        ipaddress.ip_address(text.partition("%")[0])
    except ValueError:
        return False
    return True
