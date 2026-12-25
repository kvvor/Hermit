"""Creation, selection and removal of network profiles.

Every profile has its own identity, contacts, history and directories for Reticulum and LXMF.
Only one is open at a time. A change of the profile takes effect at the next start, because
Reticulum can only be started once per process.
"""

import logging
import shutil
import uuid
from dataclasses import replace
from time import time

from hermit.config.paths import AppPaths
from hermit.config.settings import PreferencesService, SettingsService
from hermit.config.start_preferences import read_preferences
from hermit.core.credentials import CredentialStore
from hermit.core.errors import StorageError, ValidationError
from hermit.core.identity_service import IdentityStore, delivery_address
from hermit.models.network_profile import (
    PUBLIC_PROFILE_ID,
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
)
from hermit.storage.database import Database
from hermit.storage.migrations import REGISTRY_MIGRATIONS
from hermit.storage.profile_registry import CredentialRepository, ProfileRepository
from hermit.storage.repositories import SettingsRepository
from hermit.utils.validation import (
    validate_host,
    validate_listen_address,
    validate_name,
    validate_network_id,
    validate_network_password,
    validate_port,
)

log = logging.getLogger(__name__)

PUBLIC_NAME = "Public Reticulum"
LOCAL_ONLY_NAME = "Local Only"


class ProfileService:
    """The list of profiles of one data directory."""

    def __init__(self, paths: AppPaths) -> None:
        self._paths = AppPaths(paths.home)
        is_new = not self._paths.registry_file.exists()
        # Read before the database of the original profile is converted, which removes them there.
        old_preferences = read_preferences(self._paths)
        self._database = Database(self._paths.registry_file, REGISTRY_MIGRATIONS)
        self._profiles = ProfileRepository(self._database)
        self._credentials = CredentialStore(CredentialRepository(self._database))
        self.preferences = PreferencesService(SettingsRepository(self._database))
        if self._profiles.get(PUBLIC_PROFILE_ID) is None:
            public = NetworkProfile(PUBLIC_PROFILE_ID, PUBLIC_NAME, NetworkMode.PUBLIC)
            with self._database.transaction():
                self._profiles.add(public, time())
                if is_new:
                    self.preferences.update(
                        grain_enabled=old_preferences.grain_enabled,
                        startup_animation=old_preferences.startup_animation,
                    )

    def close(self) -> None:
        self._database.close()

    # --- Reading ----------------------------------------------------------------------------------

    def all(self) -> list[NetworkProfile]:
        """Every profile that is not about to be deleted."""
        return [p for p in self._profiles.all() if p.state is not ProfileState.DELETING]

    def get(self, profile_id: str) -> NetworkProfile:
        profile = self._profiles.get(profile_id)
        if profile is None or profile.state is ProfileState.DELETING:
            raise ValidationError("This network profile no longer exists.")
        return profile

    @property
    def selected(self) -> NetworkProfile:
        """The profile that is used at the next start.

        A missing profile is an error. Hermit must not go to the public network instead.
        """
        profile = self._profiles.get(self.preferences.current.active_profile)
        if profile is None or profile.state is ProfileState.DELETING:
            raise StorageError(
                "The network profile that was used last no longer exists. "
                "Hermit has not connected to any other network."
            )
        return profile

    @property
    def local_only(self) -> NetworkProfile | None:
        return next((p for p in self.all() if p.mode is NetworkMode.LOCAL_ONLY), None)

    def paths_of(self, profile: NetworkProfile) -> AppPaths:
        return self._paths.for_profile(profile.id)

    def password(self, profile_id: str) -> str:
        """Return the password of a private network, or raise ``CredentialError``."""
        return self._credentials.load(profile_id)

    def has_password(self, profile_id: str) -> bool:
        return self._credentials.exists(profile_id)

    # --- New profiles -----------------------------------------------------------------------------

    def create_private(
        self,
        *,
        name: str,
        network_id: str,
        password: str,
        connection: ConnectionType,
        user_name: str,
        host: str = "",
        port: int | str = 0,
        hosting_enabled: bool = False,
    ) -> NetworkProfile:
        """Create a new private network that belongs to this user."""
        if connection is ConnectionType.TCP_CLIENT:
            raise ValidationError("Join the network of another user instead.")
        name, network_id = validate_name(name), validate_network_id(network_id)
        password = validate_network_password(
            password, is_new=True, known_words=(name, network_id, user_name)
        )
        return self._add_private(
            NetworkProfile(
                uuid.uuid4().hex,
                name,
                NetworkMode.PRIVATE,
                connection=connection,
                network_id=network_id,
                hosting_enabled=hosting_enabled and connection is ConnectionType.TCP_HOST,
                is_owner=True,
            ),
            password,
            user_name,
            host,
            port,
        )

    def join_private(
        self,
        *,
        name: str,
        network_id: str,
        password: str,
        connection: ConnectionType,
        user_name: str,
        host: str = "",
        port: int | str = 0,
    ) -> NetworkProfile:
        """Save the access data of a private network that somebody else has created.

        Nobody can say yet whether they are correct. That is checked after the connection.
        """
        if connection is ConnectionType.TCP_HOST:
            raise ValidationError("Only the owner of a private network can host it.")
        return self._add_private(
            NetworkProfile(
                uuid.uuid4().hex,
                validate_name(name),
                NetworkMode.PRIVATE,
                connection=connection,
                network_id=validate_network_id(network_id),
            ),
            validate_network_password(password, is_new=False),
            user_name,
            host,
            port,
        )

    def create_local_only(self, user_name: str) -> NetworkProfile:
        if self.local_only is not None:
            raise ValidationError("There is already a Local Only profile.")
        profile = NetworkProfile(uuid.uuid4().hex, LOCAL_ONLY_NAME, NetworkMode.LOCAL_ONLY)
        return self._create(profile, user_name, password=None)

    def _add_private(
        self, profile: NetworkProfile, password: str, user_name: str, host: str, port: int | str
    ) -> NetworkProfile:
        if profile.connection is not ConnectionType.LAN:
            profile = _with_endpoint(profile, host, port)
        return self._create(profile, user_name, password)

    def _create(
        self, profile: NetworkProfile, user_name: str, password: str | None
    ) -> NetworkProfile:
        """Create all files first. The profile only exists once it is complete."""
        user_name = validate_name(user_name)
        paths = self._paths.for_profile(profile.id)
        if paths.root.exists():
            raise StorageError(f"The directory of the new profile already exists:\n{paths.root}")
        try:
            paths.create_directories()
            identity = IdentityStore(paths.identity_file).create()
            database = Database(paths.database_file)
            try:
                SettingsService(SettingsRepository(database)).update(
                    display_name=user_name, lxmf_address=delivery_address(identity)
                )
            finally:
                database.close()
            with self._database.transaction():
                profile = self._profiles.add(profile, time())
                if password is not None:
                    self._credentials.save(profile.id, password)
        except BaseException:
            # Nothing has used these files yet, and nothing refers to them.
            shutil.rmtree(paths.root, ignore_errors=True)
            raise
        log.info("Network profile created (%s)", profile.mode)
        return profile

    # --- Changes ----------------------------------------------------------------------------------

    def select(self, profile_id: str) -> NetworkProfile:
        """Use this profile from the next start on."""
        profile = self.get(profile_id)
        self.preferences.update(active_profile=profile.id)
        return profile

    def rename(self, profile_id: str, name: str) -> NetworkProfile:
        return self._save(replace(self.get(profile_id), display_name=validate_name(name)))

    def update_connection(
        self,
        profile_id: str,
        *,
        host: str,
        port: int | str,
        hosting_enabled: bool | None = None,
    ) -> NetworkProfile:
        """Change the TCP endpoint of a private network."""
        profile = self.get(profile_id)
        if profile.connection not in (ConnectionType.TCP_HOST, ConnectionType.TCP_CLIENT):
            raise ValidationError("This network has no TCP connection.")
        profile = _with_endpoint(profile, host, port)
        if hosting_enabled is not None and profile.connection is ConnectionType.TCP_HOST:
            profile = replace(profile, hosting_enabled=hosting_enabled)
        return self._save(profile)

    def set_password(self, profile_id: str, password: str) -> NetworkProfile:
        """Store another password, and use a network again that the user has left."""
        profile = self.get(profile_id)
        if not profile.is_private:
            raise ValidationError("Only private networks have a password.")
        password = validate_network_password(
            password,
            is_new=profile.is_owner,
            known_words=(profile.display_name, profile.network_id or ""),
        )
        with self._database.transaction():
            self._credentials.save(profile.id, password)
            return self._save(replace(profile, state=ProfileState.READY))

    def leave(self, profile_id: str) -> NetworkProfile:
        """Forget the password. Identity, contacts and history of the network are kept."""
        profile = self.get(profile_id)
        if not profile.is_private:
            raise ValidationError("Only a private network can be left.")
        with self._database.transaction():
            self._credentials.delete(profile.id)
            return self._save(replace(profile, state=ProfileState.LEFT))

    def delete(self, profile_id: str, *, in_use: bool) -> None:
        """Delete a profile with its identity, contacts and history.

        The files of the profile that is in use are deleted at the next start.
        """
        profile = self.get(profile_id)
        if profile.is_original:
            raise ValidationError("The original profile cannot be deleted.")
        with self._database.transaction():
            self._credentials.delete(profile.id)
            self._save(replace(profile, state=ProfileState.DELETING))
            if self.preferences.current.active_profile == profile.id:
                self.preferences.update(active_profile=PUBLIC_PROFILE_ID)
        if not in_use:
            self.finish_deletions()

    def finish_deletions(self) -> None:
        """Delete the files of all profiles that the user has deleted."""
        for profile in self._profiles.all():
            if profile.state is not ProfileState.DELETING:
                continue
            directory = self._paths.for_profile(profile.id).root
            try:
                if directory.exists():
                    shutil.rmtree(directory)
            except OSError as exc:  # Tried again at the next start.
                log.error("A deleted profile could not be removed: %s", type(exc).__name__)
                continue
            self._profiles.remove(profile.id)
            log.info("Network profile deleted")

    def _save(self, profile: NetworkProfile) -> NetworkProfile:
        return self._profiles.save(profile, time())


def _with_endpoint(profile: NetworkProfile, host: str, port: int | str) -> NetworkProfile:
    is_host = profile.connection is ConnectionType.TCP_HOST
    host = validate_listen_address(host) if is_host else validate_host(host)
    return replace(profile, host=host, port=validate_port(port))
