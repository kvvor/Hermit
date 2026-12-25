"""Composition of all services. Contains no user interface code."""

import logging
import platform
import time

import LXMF
import RNS

from hermit.config.paths import AppPaths, ProfileLock
from hermit.config.settings import Preferences, Settings, SettingsService
from hermit.core.contact_service import ContactService
from hermit.core.errors import (
    CredentialError,
    IdentityStoreError,
    NetworkError,
    StorageError,
    ValidationError,
)
from hermit.core.events import AddressAnnounced, EventBus, NetworkStatusChanged
from hermit.core.group_messages import GroupMessages
from hermit.core.group_service import GroupService
from hermit.core.identity_service import IdentityStore, delivery_address
from hermit.core.messaging_service import MessagingService
from hermit.core.outbound_worker import OutboundTimings
from hermit.core.profile_service import ProfileService
from hermit.core.receipts import ReceiptService
from hermit.core.services import Services
from hermit.models.network import ListenAddress, NetworkPhase, NetworkStatus
from hermit.models.network_profile import NetworkMode, NetworkProfile, ProfileState
from hermit.models.profile import Profile
from hermit.network.controller import NOBODY_CONNECTED, NetworkController
from hermit.network.host_addresses import listen_addresses
from hermit.network.lxmf_service import LxmfService
from hermit.network.network_config import NetworkConfig
from hermit.network.reticulum_manager import ReticulumManager
from hermit.storage.database import Database, remove_old_backups
from hermit.storage.repositories import SettingsRepository
from hermit.utils.logging_config import configure_logging
from hermit.utils.validation import validate_name

log = logging.getLogger(__name__)

NETWORK_LEFT = "You have left this network. Your messages are still here."


def component_versions() -> dict[str, str]:
    return {
        "Reticulum": RNS.__version__,
        "LXMF": LXMF.__version__,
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

    def __init__(
        self,
        paths: AppPaths,
        *,
        debug: bool = False,
        log_to_file: bool = False,
        timings: OutboundTimings | None = None,
    ) -> None:
        #: Locations of the open profile. Until it is known, those of the original one.
        self.paths = AppPaths(paths.home)
        self.events = EventBus()
        self._debug = debug
        self._log_to_file = log_to_file
        self._timings = timings
        self._lock = ProfileLock(paths.lock_file)
        self._identity: RNS.Identity | None = None
        self._database: Database | None = None
        self._lxmf: LxmfService | None = None
        self._network: NetworkController | None = None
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
            self._profiles = ProfileService(self.paths)
            self.profiles.finish_deletions()
            self._open_paths(self.profiles.selected)
            self._database = Database(self.paths.database_file)
            remove_old_backups(self.paths.database_file, time.time())
            self.settings = SettingsService(SettingsRepository(self._database))
            self._load_identity()
        except BaseException:
            self.close()
            raise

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
        self._start_services()
        config, problem = self._saved_network_config()
        if network is not None:
            config, problem = network, None
        self._active_network_config = config
        if problem is None:
            self._start_network(config)
        else:
            log.warning("The network is not started")
            has_left = self.network_profile.state is ProfileState.LEFT
            self._offline_status = NetworkStatus(
                NetworkPhase.STOPPED if has_left else NetworkPhase.ERROR,
                error=problem,
                mode=self.network_profile.mode,
            )

    def _saved_network_config(self) -> tuple[NetworkConfig, str | None]:
        """Return the stored settings of the open profile, and why they cannot be used."""
        profile = self.profiles.get(self.network_profile.id)
        password, problem = None, None
        if profile.state is ProfileState.LEFT:
            problem = NETWORK_LEFT
        elif profile.is_private:
            try:
                password = self.profiles.password(profile.id)
            except CredentialError as exc:
                problem = exc.user_message
        return NetworkConfig.for_profile(profile, self.settings.current, password), problem

    def _start_services(self) -> None:
        assert self._database is not None
        services = Services(
            self._database,
            self.profile.lxmf_address,
            lambda: self.settings.current,
            self.events.publish,
            self._timings,
        )
        self.contacts = services.contacts
        self.messaging = services.messaging
        self.receipts = services.receipts
        self.groups = services.groups
        self.group_messages = services.group_messages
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
        )
        self._network = NetworkController(
            manager=ReticulumManager(self.paths.reticulum_dir, config, debug=self._debug),
            lxmf=self._lxmf,
            mode=config.mode,
            ignored=self.contacts.blocked_addresses,
            auto_announce=lambda: self.settings.current.auto_announce,
            on_status=lambda status: publish(NetworkStatusChanged(status)),
            on_ready=self._connect_services,
            on_announced=self._on_announced,
        )
        self._network.start()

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
        if "display_name" in changes and self._lxmf is not None:
            self._lxmf.set_display_name(settings.display_name)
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

    def _on_announced(self) -> None:
        now = time.time()
        self.has_announced = True
        self.settings.update(last_announced_at=now)
        self.events.publish(AddressAnnounced(now))

    # --- Shutdown ---------------------------------------------------------------------------------

    def close(self) -> None:
        """Stop everything in reverse order. Safe to call more than once."""
        if self._network is not None:
            assert self._services is not None
            self._services.detach()
            self._network.stop()
            self._network = None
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
