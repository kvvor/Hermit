"""Composition of all services. Contains no user interface code."""

import logging
import platform
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import LXMF
import RNS

from hermit import __version__
from hermit.config.paths import AppPaths, ProfileLock
from hermit.config.settings import Preferences, Settings, SettingsService
from hermit.core import invitations
from hermit.core.access_service import AccessService
from hermit.core.contact_service import ContactService
from hermit.core.credentials import generate_password
from hermit.core.discovery_service import DiscoveryService
from hermit.core.errors import (
    CredentialError,
    IdentityStoreError,
    NetworkError,
    StorageError,
    ValidationError,
)
from hermit.core.events import AddressAnnounced, EventBus, NetworkJoined, NetworkStatusChanged
from hermit.core.group_messages import GroupMessages
from hermit.core.group_service import GroupService
from hermit.core.identity_service import IdentityStore, delivery_address
from hermit.core.messaging_service import MessagingService
from hermit.core.network_policy import NetworkPolicy, UpdatePolicy, check_endpoint
from hermit.core.outbound_worker import OutboundTimings
from hermit.core.profile_service import ProfileService
from hermit.core.receipts import ReceiptService
from hermit.core.services import Services
from hermit.core.update_service import UpdateEnvironment, UpdateService
from hermit.models.access import HostedInvitation, Invitation
from hermit.models.network import ListenAddress, NetworkPhase, NetworkStatus
from hermit.models.network_profile import (
    AccessMode,
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
    Transport,
)
from hermit.models.profile import Profile
from hermit.network import guard
from hermit.network.connector import Connector
from hermit.network.controller import NOBODY_CONNECTED, NetworkController
from hermit.network.host_addresses import listen_addresses
from hermit.network.lxmf_service import LxmfService
from hermit.network.network_config import NetworkConfig
from hermit.network.reticulum_manager import LocalMember, ReticulumManager
from hermit.network.tor.bundle import TorBundle
from hermit.network.tor.configuration import TorDirectories
from hermit.network.tor.manager import TorManager
from hermit.storage import migrations
from hermit.storage.database import Database, restore_copy
from hermit.storage.repositories import SettingsRepository
from hermit.updates.installation import Installation
from hermit.updates.source import UpdateSource
from hermit.utils.logging_config import configure_logging
from hermit.utils.validation import validate_host, validate_name, validate_port

log = logging.getLogger(__name__)

NETWORK_LEFT = "You have left this network. Your messages are still here."
NO_ADDRESS_YET = (
    "This network has no address yet. Wait until its onion service is published, then create the "
    "invitation."
)
NO_REACHABLE_ADDRESS = "Enter the address under which the others reach this computer."


def component_versions() -> dict[str, str]:
    return {
        "Reticulum": RNS.__version__,
        "LXMF": LXMF.__version__,
        "Tor": TorBundle.find().version,
        "Python": platform.python_version(),
    }


class HermitApplication:
    """One open network profile.

    Usage: :meth:`open`, then :meth:`create_profile` on first launch, then :meth:`start`, and
    finally :meth:`close`. Both the desktop interface and ``tools/network_probe.py`` use it.

    Another profile can only be used after a restart, because Reticulum runs once per process.
    """

    #: All profiles, and the preferences that do not depend on the network.
    _profiles: ProfileService | None = None
    #: The profile that is open. It keeps its values from the start of the program.
    network_profile: NetworkProfile
    settings: SettingsService
    contacts: ContactService
    messaging: MessagingService
    receipts: ReceiptService
    groups: GroupService
    group_messages: GroupMessages
    discovery: DiscoveryService
    access: AccessService
    #: Exists while the services run.
    updates: UpdateService | None = None

    def __init__(
        self,
        paths: AppPaths,
        *,
        debug: bool = False,
        log_to_file: bool = False,
        timings: OutboundTimings | None = None,
        went_back_at: float | None = None,
        update_source: UpdateSource | None = None,
    ) -> None:
        """``went_back_at`` is the time of an update that was undone afterwards."""
        #: Locations of the open profile. Until it is known, those of the original one.
        self.paths = AppPaths(paths.home)
        self.events = EventBus()
        self._debug = debug
        self._log_to_file = log_to_file
        self._timings = timings
        self._went_back_at = went_back_at
        self._update_source = update_source
        #: Databases that were converted by a version that did not work. They are kept.
        self.set_aside: list[Path] = []
        self._lock = ProfileLock(paths.lock_file)
        self._identity: RNS.Identity | None = None
        self._database: Database | None = None
        self._lxmf: LxmfService | None = None
        self._network: NetworkController | None = None
        #: The Tor process of this instance. It only exists if something needs it.
        self._tor: TorManager | None = None
        self._tor_lock = threading.Lock()
        self._active_network_config: NetworkConfig | None = None
        #: Shown instead of the state of the network if the network is not started at all.
        self._offline_status: NetworkStatus | None = None
        self._services: Services | None = None
        #: The address was announced since the start of the program.
        self.has_announced = False

    # --- Startup ----------------------------------------------------------------------------------

    def open(self) -> None:
        """Lock the data directory, and open the selected profile and its identity."""
        self.paths.create_directories()
        self._lock.acquire()
        try:
            if self._log_to_file:
                # Only now: the log file must not be written or rotated by two processes.
                configure_logging(self.paths.log_file, debug=self._debug)
            self._restore_copy(self.paths.registry_file, migrations.REGISTRY_MIGRATIONS)
            self._profiles = ProfileService(self.paths)
            self.profiles.finish_deletions()
            self._open_paths(self.profiles.selected)
            self._restore_copy(self.paths.database_file, migrations.MIGRATIONS)
            self._database = Database(self.paths.database_file)
            self.settings = SettingsService(SettingsRepository(self._database))
            self._load_identity()
        except BaseException:
            self.close()
            raise

    def _restore_copy(self, file: Path, schema: tuple[tuple[str, ...], ...]) -> None:
        if self._went_back_at is not None:
            kept = restore_copy(file, schema, self._went_back_at)
            if kept is not None:
                self.set_aside.append(kept)

    def _open_paths(self, profile: NetworkProfile) -> None:
        self.network_profile = profile
        self.paths = self.profiles.paths_of(profile)
        # Every profile is complete from the beginning, except for the original one.
        if not profile.is_original and not self.paths.database_file.exists():
            raise StorageError(
                f"The data of the network profile “{profile.display_name}” are missing:\n"
                f"{self.paths.root}\n\nHermit has not connected to any other network."
            )
        self.paths.create_directories()
        log.info("Opening a profile (%s)", profile.mode)

    @property
    def needs_profile(self) -> bool:
        """True on a genuine first launch, or if the first launch was interrupted."""
        return self._identity is None or not self.settings.current.display_name

    def create_profile(self, display_name: str) -> Profile:
        """Finish the first launch. An identity that already exists is always kept."""
        name = validate_name(display_name)
        if self._identity is None:
            self._identity = IdentityStore(self.paths.identity_file).create()
        self.settings.update(display_name=name, lxmf_address=delivery_address(self._identity))
        return self.profile

    @property
    def profile(self) -> Profile:
        assert self._identity is not None
        return Profile(
            display_name=self.settings.current.display_name,
            lxmf_address=delivery_address(self._identity),
            identity_hash=self._identity.hash.hex(),
        )

    @property
    def is_started(self) -> bool:
        return self._services is not None

    def start(self, network: NetworkConfig | None = None) -> None:
        """Start all services. The network comes up in the background.

        ``network`` replaces the saved network settings for this session only. That is not
        possible for a private network, because it must not get another interface.
        """
        if network is not None and self.network_profile.mode is not NetworkMode.PUBLIC:
            raise ValidationError("Only the public profile can use other network settings.")
        config, problem = self._saved_network_config()
        if network is not None:
            config, problem = network, None
        # Before anything else, and also if the network is not started at all.
        guard.activate(config.policy)
        self._start_services(config.policy)
        self._active_network_config = config
        self._create_update_service(config.policy)
        if problem is None:
            self._start_network(config)
        else:
            log.warning("The network is not started")
            has_left = self.network_profile.state is ProfileState.LEFT
            self._offline_status = NetworkStatus(
                NetworkPhase.STOPPED if has_left else NetworkPhase.ERROR,
                error=problem,
                mode=self.network_profile.mode,
                transport=config.policy.transport,
            )
        self.updates.start()

    def _saved_network_config(self) -> tuple[NetworkConfig, str | None]:
        """Return the stored settings of the open profile, and why they cannot be used."""
        profile = self.profiles.get(self.network_profile.id)
        password, invitation, problem = None, None, None
        try:
            if profile.state is ProfileState.LEFT:
                problem = NETWORK_LEFT
            elif profile.state is ProfileState.JOINING:
                invitation = self.profiles.pending_invitation(profile.id)
            elif profile.is_private:
                password = self.profiles.password(profile.id)
        except CredentialError as exc:
            problem = exc.user_message
        config = NetworkConfig.for_profile(profile, self.settings.current, password, invitation)
        return config, problem

    def _start_services(self, policy: NetworkPolicy) -> None:
        assert self._database is not None
        timings = self._timings or OutboundTimings()
        if policy.kill_switch:
            # Nothing is given up only because Tor is away for a while.
            timings = replace(timings, network_timeout=None)
        services = Services(
            self._database,
            self.profile.lxmf_address,
            lambda: self.settings.current,
            self.events.publish,
            timings,
        )
        self.contacts = services.contacts
        self.messaging = services.messaging
        self.receipts = services.receipts
        self.groups = services.groups
        self.group_messages = services.group_messages
        self.discovery = services.discovery
        self.access = services.access
        services.start()
        self._services = services

    def _start_network(self, config: NetworkConfig) -> None:
        assert self._identity is not None and self._services is not None
        publish = self.events.publish
        self._lxmf = LxmfService(
            storage_parent=self.paths.lxmf_parent_dir,
            identity=self._identity,
            display_name=self.settings.current.display_name,
            on_message=self._services.handle_incoming,
            on_announce=self._services.handle_announce,
            network_available=lambda: self.network_status.has_interface,
            capabilities_for=self._services.capabilities_for,
            announce_name=lambda: self.settings.current.announce_name,
            on_peer=self._services.discovery.heard,
        )
        tor = self._start_tor() if config.policy.transport is Transport.TOR else None
        manager = ReticulumManager(
            self.paths.reticulum_dir, config, self._local_member(), tor, debug=self._debug
        )
        self.access.on_removed = lambda address: self._change_network(
            lambda network: network.disconnect_member(address)
        )
        self._network = NetworkController(
            manager=manager,
            lxmf=self._lxmf,
            mode=config.mode,
            ignored=self.contacts.blocked_addresses,
            auto_announce=lambda: self.settings.current.auto_announce,
            on_status=lambda status: publish(NetworkStatusChanged(status)),
            on_ready=self._connect_services,
            on_announced=self._on_announced,
            transport=config.policy.transport,
        )
        self._network.start()

    def _create_update_service(self, policy: NetworkPolicy) -> None:
        self.updates = UpdateService(
            UpdateEnvironment(
                source=self._update_source or UpdateSource.load(),
                version=__version__,
                directory=self.paths.updates_dir,
                preferences=lambda: self.preferences,
                update_preferences=self.update_preferences,
                permission=self._update_permission,
                open_connection=self._open_update_connection,
                is_connected=lambda: (
                    not policy.kill_switch or (self._tor is not None and self._tor.is_ready)
                ),
                publish=self.events.publish,
                installation=Installation.current(),
                arguments=self._start_arguments,
            )
        )

    @property
    def _start_arguments(self) -> tuple[str, ...]:
        """Options with which the next version opens the same data."""
        is_default = self.paths.home == AppPaths.resolve().root
        directory = () if is_default else ("--data-dir", str(self.paths.home))
        return (*directory, *(("--debug",) if self._debug else ()))

    def _update_permission(self) -> UpdatePolicy:
        consent = self.settings.current.updates_allowed
        return UpdatePolicy.for_profile(self.network_profile, consent=consent)

    def _open_update_connection(
        self, host: str, port: int, is_cancelled: Callable[[], bool]
    ) -> socket.socket:
        """The policy of the running network decides, and not the one that was saved since."""
        assert self._active_network_config is not None
        policy = self._active_network_config.policy
        tor = self._start_tor() if policy.transport is Transport.TOR else None
        permission = self._update_permission()
        return Connector(policy, tor).open_for_updates(host, port, permission, is_cancelled)

    def _start_tor(self) -> TorManager:
        """Return the Tor process of this instance. The first caller starts it."""
        with self._tor_lock:
            if self._tor is None:
                self._tor = TorManager(TorBundle.find(), TorDirectories(self.paths.tor_dir))
                self._tor.start()
            return self._tor

    def _local_member(self) -> LocalMember:
        assert self._identity is not None and self._services is not None
        profile_id = self.network_profile.id
        return LocalMember(
            identity=self._identity,
            name=lambda: self.settings.current.display_name,
            decisions=self._services.access,
            onion_key=lambda: self.profiles.onion_key(profile_id),
            save_onion_key=self._save_onion_key,
            save_password=self._save_received_password,
        )

    def _save_onion_key(self, key: str, address: str) -> None:
        """Called on a network thread as soon as Tor has created an address."""
        self.profiles.save_onion_key(self.network_profile.id, key, address)
        self._accept_saved_config()

    def _save_received_password(self, password: str) -> None:
        """Called on a network thread after the host has let this user in."""
        profile_id = self.network_profile.id
        was_joining = self.profiles.get(profile_id).state is ProfileState.JOINING
        self.profiles.save_received_password(profile_id, password)
        self._accept_saved_config()
        if was_joining:
            self.events.publish(NetworkJoined())

    def _accept_saved_config(self) -> None:
        """The running network already uses what was just saved, so it needs no restart."""
        self._active_network_config = self._saved_network_config()[0]

    def _change_network(self, action: Callable[[ReticulumManager], None]) -> None:
        if self._network is not None:
            self._network.submit(action)

    # --- While running ----------------------------------------------------------------------------

    @property
    def network_status(self) -> NetworkStatus:
        if self._network is not None:
            return self._network.status
        return self._offline_status or NetworkStatus(mode=self.network_profile.mode)

    @property
    def restart_required(self) -> bool:
        """True if another profile is selected, or its network settings have been changed."""
        if self._active_network_config is None:
            return False
        if self.profiles.preferences.current.active_profile != self.network_profile.id:
            return True
        return self._saved_network_config()[0] != self._active_network_config

    def update_settings(self, **changes: object) -> Settings:
        settings = self.settings.update(**changes)
        if self._lxmf is not None:
            if "display_name" in changes:
                self._lxmf.set_display_name(settings.display_name)
            if "announce_name" in changes:
                self._lxmf.update_announced_name()
        if self._services is not None and any(name.startswith("discovery_") for name in changes):
            self.discovery.settings_changed()
        if changes.get("send_read_receipts") is False and self._services is not None:
            self.receipts.disabled()
        return settings

    @property
    def profiles(self) -> ProfileService:
        assert self._profiles is not None
        return self._profiles

    @property
    def preferences(self) -> Preferences:
        return self.profiles.preferences.current

    def update_preferences(self, **changes: object) -> Preferences:
        return self.profiles.preferences.update(**changes)

    @staticmethod
    def listen_addresses() -> list[ListenAddress]:
        """Addresses of this computer on which a private network can be hosted."""
        return listen_addresses()

    def announce(self) -> None:
        """Announce the local address once. Raises ``NetworkError`` if that is not possible."""
        if self._network is None:
            raise NetworkError(NOBODY_CONNECTED)
        self._network.announce_now()

    @property
    def announce_pause(self) -> int:
        """Seconds until the user can announce the address again."""
        return self._network.announce_pause if self._network is not None else 0

    # --- Connections ------------------------------------------------------------------------------

    def update_public_connection(
        self,
        *,
        transport: Transport,
        lan_enabled: bool,
        tcp_enabled: bool,
        host: str,
        port: int | str,
    ) -> None:
        """Save the connection of the public network. It is used after a restart."""
        if transport is Transport.TOR and not tcp_enabled:
            raise ValidationError("With Tor, choose the public node that Hermit connects to.")
        changes: dict[str, object] = {"tcp_enabled": tcp_enabled}
        if transport is Transport.DIRECT:
            changes["lan_enabled"] = lan_enabled  # Otherwise the choice of the user is kept.
        if tcp_enabled:
            host, port = validate_host(host), validate_port(port)
            check_endpoint(transport, host)
            changes |= {"tcp_host": host, "tcp_port": port}
        self.settings.update(**changes)
        self.profiles.set_transport(self.network_profile.id, transport)

    def open_test_connection(
        self, host: str, port: int, transport: Transport, is_cancelled: Callable[[], bool]
    ) -> socket.socket:
        """Open a connection for a test. Blocks, and starts Tor if the test needs it.

        While the kill switch is active, a direct test is refused like every direct connection.
        """
        check_endpoint(transport, host)
        if transport is Transport.TOR:
            connector = Connector(NetworkPolicy(Transport.TOR), self._start_tor())
        else:
            active = self._active_network_config
            is_protected = active is not None and active.policy.kill_switch
            connector = Connector(NetworkPolicy(allows_direct=not is_protected))
        return connector.open(host, port, is_cancelled)

    def retry_connection(self) -> None:
        """Do not wait for the next automatic attempt."""
        self._change_network(ReticulumManager.retry)

    # --- Hosting a private network ----------------------------------------------------------------

    def set_hosting(self, enabled: bool) -> None:
        """Start or stop to host the open network, without a restart."""
        self.network_profile = self.profiles.set_hosting(self.network_profile.id, enabled)
        self._accept_saved_config()
        self._change_network(lambda network: network.set_hosting(enabled))

    def replace_onion_address(self) -> None:
        """Give up the onion address of the open network, and create another one."""
        self.profiles.forget_onion_address(self.network_profile.id)
        self._accept_saved_config()
        if self.network_status.onion.address is not None:
            self._change_network(ReticulumManager.replace_onion_address)

    def change_network_password(self) -> None:
        """Replace the password of the open network. Its members get the new one by themselves."""
        password = generate_password()
        self.profiles.set_password(self.network_profile.id, password)
        self._accept_saved_config()
        self._change_network(lambda network: network.change_host_password(password))

    def _invitation_template(self, endpoint_host: str | None = None) -> Invitation:
        """Everything in an invitation that does not depend on the person who gets it."""
        assert self._identity is not None
        profile = self.profiles.get(self.network_profile.id)
        assert profile.network_id is not None and profile.connection is not None
        host, transport = "", Transport.DIRECT
        if profile.connection is not ConnectionType.LAN:
            host = endpoint_host or profile.host or ""
            if not host:
                raise ValidationError(NO_ADDRESS_YET)
            host = validate_host(host)
            if host in ("0.0.0.0", "::"):
                raise ValidationError(NO_REACHABLE_ADDRESS)
            transport = Transport.TOR if profile.is_onion else profile.transport
        members_only = profile.access is AccessMode.MEMBERS
        return Invitation(
            network_id=profile.network_id,
            network_name=profile.display_name,
            access=profile.access,
            transport=transport,
            host_key=self._identity.get_public_key().hex(),
            created_at=time.time(),
            host=host,
            port=profile.port or 0 if host else 0,
            password="" if members_only else self.profiles.password(profile.id),
        )

    def create_invitation(
        self,
        *,
        lifetime: float | None,
        max_uses: int | None,
        needs_approval: bool,
        endpoint_host: str | None = None,
    ) -> tuple[HostedInvitation, str]:
        """Create an individual invitation to the open network. Only its host can do that."""
        assert self._identity is not None
        if (
            self.network_profile.access is not AccessMode.MEMBERS
            or not self.network_profile.is_host
        ):
            raise ValidationError("This network does not have individual invitations.")
        return self.access.create(
            self._invitation_template(endpoint_host),
            self._identity.sign,
            lifetime=lifetime,
            max_uses=max_uses,
            needs_approval=needs_approval,
        )

    def shared_invitation(self, endpoint_host: str | None = None) -> str:
        """Return a link with the password of the open network. It cannot be revoked."""
        assert self._identity is not None
        if self.network_profile.access is not AccessMode.PASSWORD:
            raise ValidationError("The password alone is not enough to join this network.")
        return invitations.encode(self._invitation_template(endpoint_host), self._identity.sign)

    def _on_announced(self) -> None:
        now = time.time()
        self.has_announced = True
        self.settings.update(last_announced_at=now)
        self.events.publish(AddressAnnounced(now))

    # --- Shutdown ---------------------------------------------------------------------------------

    def close(self) -> None:
        """Stop everything in reverse order. Safe to call more than once."""
        if self.updates is not None:
            self.updates.stop()
            self.updates = None
        if self._network is not None:
            assert self._services is not None
            self._services.detach()
            if self._lxmf is not None:
                self._lxmf.stop_listening()
            self._network.stop()
            self._network = None
        # Only now, so that the last messages can still leave.
        if self._tor is not None:
            self._tor.stop()
            self._tor = None
        # After the network: its last delivery results are still stored.
        if self._services is not None:
            self._services.stop()
            self._services = None
        self._lxmf = None
        if self._database is not None:
            self._database.close()
            self._database = None
            log.info("Profile closed")
        if self._profiles is not None:
            self._profiles.close()
            self._profiles = None
        self._lock.release()

    # --- Internal ---------------------------------------------------------------------------------

    def _load_identity(self) -> None:
        known_address = self.settings.current.lxmf_address
        store = IdentityStore(self.paths.identity_file)
        if store.exists:
            self._identity = store.load()
            if known_address and delivery_address(self._identity) != known_address:
                raise IdentityStoreError(
                    "The identity file does not belong to this Hermit profile.\n\n"
                    f"File: {self.paths.identity_file}\n\nHermit has not changed anything. "
                    "Restore the original identity file from a backup."
                )
        elif known_address:
            raise IdentityStoreError(
                "The identity file of this Hermit profile is missing.\n\n"
                f"Expected file: {self.paths.identity_file}\n\n"
                "Hermit has not created a new identity, because your contacts could not reach "
                "you under a new address. Restore the file from a backup."
            )

    def _connect_services(self) -> None:
        assert self._lxmf is not None and self._services is not None
        self._services.attach(self._lxmf)
