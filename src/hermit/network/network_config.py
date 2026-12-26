"""Network settings and the Reticulum configuration file generated from them."""

from dataclasses import dataclass, field
from pathlib import Path

from hermit.config.settings import Settings
from hermit.core.network_policy import NetworkPolicy
from hermit.models.network_profile import (
    AccessMode,
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
)
from hermit.utils.validation import validate_host, validate_port

PUBLIC_POLICY = NetworkPolicy(allows_lan=True, allows_direct=True)
LAN_INTERFACE = "Hermit Local Network"
TCP_INTERFACE = "Hermit TCP Connection"
PRIVATE_INTERFACE = "Hermit Private Network"


@dataclass(frozen=True, slots=True)
class PrivateNetwork:
    """Everything that is needed to take part in a private network."""

    network_id: str
    #: Must not get into a log or an error report. Empty until the host has accepted this user.
    password: str = field(repr=False)
    connection: ConnectionType
    host: str = ""
    port: int = 0
    hosting_enabled: bool = False
    access: AccessMode = AccessMode.PASSWORD
    #: Public key of the host, for a network that only lets in members.
    host_key: str = ""
    #: Id and token of an invitation that the host has not accepted yet.
    invitation: tuple[str, str] | None = field(default=None, repr=False)

    @property
    def is_host(self) -> bool:
        return self.connection in (ConnectionType.TCP_HOST, ConnectionType.ONION_HOST)

    @property
    def endpoint(self) -> str | None:
        return _endpoint(self.host, self.port) if self.host else None


@dataclass(frozen=True, slots=True)
class NetworkConfig:
    """The network of one profile. A change needs a restart to take effect."""

    lan_enabled: bool = True
    tcp_enabled: bool = False
    tcp_host: str = ""
    tcp_port: int = 0
    #: Restrict local discovery to these adapters. Only used by developer tools.
    lan_devices: tuple[str, ...] = ()
    mode: NetworkMode = NetworkMode.PUBLIC
    #: Set for a private network. The values above are not used then.
    private: PrivateNetwork | None = None
    #: What the profile may do. Everything above already respects it.
    policy: NetworkPolicy = PUBLIC_POLICY

    @classmethod
    def for_profile(
        cls,
        profile: NetworkProfile,
        settings: Settings,
        password: str | None,
        invitation: tuple[str, str] | None = None,
    ) -> "NetworkConfig":
        """Return only what the mode and the transport of the profile allow.

        A private network never contains anything from the public settings, not even if its own
        access data are incomplete. It then has no interface at all.
        """
        policy = NetworkPolicy.for_profile(profile)
        if profile.mode is NetworkMode.PRIVATE:
            private = None
            if (password or invitation) and profile.network_id and profile.connection is not None:
                private = PrivateNetwork(
                    network_id=profile.network_id,
                    password=password or "",
                    connection=profile.connection,
                    host=profile.host or "",
                    port=profile.port or 0,
                    hosting_enabled=profile.hosting_enabled,
                    access=profile.access,
                    host_key=profile.host_key or "",
                    invitation=invitation,
                )
            if profile.state is ProfileState.LEFT:
                private = None
            return cls(lan_enabled=False, mode=profile.mode, private=private, policy=policy)
        if profile.mode is NetworkMode.LOCAL_ONLY:
            return cls(lan_enabled=settings.lan_enabled, mode=profile.mode, policy=policy)
        return cls(
            lan_enabled=settings.lan_enabled and policy.allows_lan,
            tcp_enabled=settings.tcp_enabled,
            tcp_host=settings.tcp_host if settings.tcp_enabled else "",
            tcp_port=settings.tcp_port if settings.tcp_enabled else 0,
            policy=policy,
        )

    @property
    def endpoint(self) -> str | None:
        return _endpoint(self.tcp_host, self.tcp_port) if self.tcp_enabled else None


def _endpoint(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def render_reticulum_config(config: NetworkConfig, lan_devices: list[str] | None) -> str:
    """Return the text of the Reticulum configuration file.

    ``lan_devices`` lists the adapters that local discovery may use. ``None`` leaves local
    discovery out of the configuration.

    The file of a private network contains no interface. Hermit adds the protected one after
    the start, see :mod:`hermit.network.private_interfaces`. The password would otherwise have to
    be written into this file. The same applies to a connection through Tor, which Reticulum
    cannot open itself.
    """
    private = config.private
    # Only the host of a private network passes packets on, so that its members can reach each
    # other. It has no other interface, so nothing can leave the network that way.
    transport = private is not None and private.is_host
    lines = [
        "# Generated by Hermit at every start. Manual changes are overwritten.",
        "",
        "[reticulum]",
        f"  enable_transport = {'Yes' if transport else 'No'}",
        # A shared instance would replace the interfaces configured here with those of
        # whichever Reticulum program started first. See docs/NETWORKING.md.
        "  share_instance = No",
        "  respond_to_probes = No",
        "  discover_interfaces = No",
        "  panic_on_interface_error = No",
        "",
        "[interfaces]",
    ]
    if config.mode is NetworkMode.PRIVATE or config.policy.kill_switch:
        return "\n".join(lines) + "\n"
    if lan_devices:
        lines += [
            f"  [[{LAN_INTERFACE}]]",
            "    type = AutoInterface",
            "    enabled = Yes",
            # The trailing comma makes ConfigObj read a single entry as a list.
            "    devices = " + ", ".join(f'"{name}"' for name in lan_devices) + ",",
        ]
    if config.tcp_enabled and config.mode is NetworkMode.PUBLIC:
        # Validated again here, because these values end up in a configuration file.
        host, port = validate_host(config.tcp_host), validate_port(config.tcp_port)
        lines += [
            f"  [[{TCP_INTERFACE}]]",
            "    type = TCPClientInterface",
            "    enabled = Yes",
            f"    target_host = {host}",
            f"    target_port = {port}",
        ]
    return "\n".join(lines) + "\n"


def write_reticulum_config(directory: Path, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / "config.tmp"
    temporary.write_text(text, encoding="utf-8", newline="\n")
    temporary.replace(directory / "config")
