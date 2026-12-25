"""Composition of all services. Contains no user interface code."""

import logging
import platform

import LXMF
import RNS

from hermit.config.paths import AppPaths, ProfileLock
from hermit.config.settings import Settings, SettingsService
from hermit.core.contact_service import ContactService
from hermit.core.errors import IdentityStoreError
from hermit.core.events import EventBus, NetworkStatusChanged
from hermit.core.identity_service import IdentityStore, delivery_address
from hermit.core.messaging_service import MessagingService
from hermit.core.outbound_worker import OutboundTimings
from hermit.models.network import NetworkStatus
from hermit.models.profile import Profile
from hermit.network.controller import NetworkController
from hermit.network.lxmf_service import LxmfService
from hermit.network.network_config import NetworkConfig
from hermit.network.reticulum_manager import ReticulumManager
from hermit.storage.database import Database
from hermit.storage.repositories import (
    ContactRepository,
    MessageRepository,
    QuarantineRepository,
    SettingsRepository,
)
from hermit.utils.logging_config import configure_logging
from hermit.utils.validation import validate_name

log = logging.getLogger(__name__)


def component_versions() -> dict[str, str]:
    return {
        "Reticulum": RNS.__version__,
        "LXMF": LXMF.__version__,
        "Python": platform.python_version(),
    }


class HermitApplication:
    """One open profile.

    Usage: :meth:`open`, then :meth:`create_profile` on first launch, then :meth:`start`, and
    finally :meth:`close`. Both the desktop interface and ``tools/network_probe.py`` use it.
    """

    settings: SettingsService
    contacts: ContactService
    messaging: MessagingService

    def __init__(
        self,
        paths: AppPaths,
        *,
        debug: bool = False,
        log_to_file: bool = False,
        timings: OutboundTimings | None = None,
    ) -> None:
        self.paths = paths
        self.events = EventBus()
        self._debug = debug
        self._log_to_file = log_to_file
        self._timings = timings
        self._lock = ProfileLock(paths.lock_file)
        self._identity_store = IdentityStore(paths.identity_file)
        self._identity: RNS.Identity | None = None
        self._database: Database | None = None
        self._lxmf: LxmfService | None = None
        self._network: NetworkController | None = None
        self._active_network_config: NetworkConfig | None = None
        self._services_running = False

    # --- Startup ----------------------------------------------------------------------------------

    def open(self) -> None:
        """Lock the profile, open the database and load an existing identity."""
        self.paths.create_directories()
        self._lock.acquire()
        try:
            if self._log_to_file:
                # Only now: the log file must not be written or rotated by two processes.
                configure_logging(self.paths.log_file, debug=self._debug)
            self._database = Database(self.paths.database_file)
            self.settings = SettingsService(SettingsRepository(self._database))
            self._load_identity()
        except BaseException:
            self.close()
            raise

    @property
    def needs_profile(self) -> bool:
        """True on a genuine first launch, or if the first launch was interrupted."""
        return self._identity is None or not self.settings.current.display_name

    def create_profile(self, display_name: str) -> Profile:
        """Finish the first launch. An identity that already exists is always kept."""
        name = validate_name(display_name)
        if self._identity is None:
            self._identity = self._identity_store.create()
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
        return self._services_running

    def start(self, network: NetworkConfig | None = None) -> None:
        """Start all services. The network comes up in the background.

        ``network`` replaces the saved network settings for this session only.
        """
        self._start_services()
        config = network or NetworkConfig.from_settings(self.settings.current)
        self._active_network_config = config
        self._start_network(config)

    def _start_services(self) -> None:
        assert self._database is not None
        database, publish = self._database, self.events.publish
        contacts = ContactRepository(database)
        messages = MessageRepository(database)
        self.contacts = ContactService(
            database, contacts, messages, self.profile.lxmf_address, publish
        )
        self.messaging = MessagingService(
            database, contacts, messages, QuarantineRepository(database), publish, self._timings
        )
        self.messaging.start()
        self._services_running = True

    def _start_network(self, config: NetworkConfig) -> None:
        assert self._identity is not None
        publish = self.events.publish
        self._lxmf = LxmfService(
            storage_parent=self.paths.lxmf_parent_dir,
            identity=self._identity,
            display_name=self.settings.current.display_name,
            on_message=self.messaging.handle_incoming,
            on_announce=self.messaging.handle_announce,
            network_available=lambda: self.network_status.has_interface,
        )
        self._network = NetworkController(
            manager=ReticulumManager(self.paths.reticulum_dir, config, debug=self._debug),
            lxmf=self._lxmf,
            ignored=self.contacts.ignored_addresses,
            on_status=lambda status: publish(NetworkStatusChanged(status)),
            on_ready=self._connect_services,
        )
        self._network.start()

    # --- While running ----------------------------------------------------------------------------

    @property
    def network_status(self) -> NetworkStatus:
        return self._network.status if self._network else NetworkStatus()

    @property
    def restart_required(self) -> bool:
        """True if saved network settings differ from the ones in use."""
        return self._active_network_config is not None and (
            NetworkConfig.from_settings(self.settings.current) != self._active_network_config
        )

    def update_settings(self, **changes: object) -> Settings:
        settings = self.settings.update(**changes)
        if "display_name" in changes and self._lxmf is not None:
            self._lxmf.set_display_name(settings.display_name)
        return settings

    def announce(self) -> None:
        """Announce the local address now. Raises ``NetworkError`` if that is not possible."""
        if self._network is not None:
            self._network.announce_now()

    # --- Shutdown ---------------------------------------------------------------------------------

    def close(self) -> None:
        """Stop everything in reverse order. Safe to call more than once."""
        if self._network is not None:
            self.messaging.detach()
            self._network.stop()
            self._network = None
        # After the network: its last delivery results are still stored.
        if self._services_running:
            self.messaging.stop()
            self._services_running = False
        self._lxmf = None
        if self._database is not None:
            self._database.close()
            self._database = None
            log.info("Profile closed")
        self._lock.release()

    # --- Internal ---------------------------------------------------------------------------------

    def _load_identity(self) -> None:
        known_address = self.settings.current.lxmf_address
        if self._identity_store.exists:
            self._identity = self._identity_store.load()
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
        assert self._lxmf is not None
        self.contacts.attach(self._lxmf)
        self.messaging.attach(self._lxmf)
