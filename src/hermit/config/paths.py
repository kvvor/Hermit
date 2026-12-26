"""Location and exclusive use of the local application data directory."""

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import platformdirs

from hermit import APP_NAME
from hermit.core.errors import ProfileInUseError, StorageError
from hermit.models.network_profile import PUBLIC_PROFILE_ID

_PROFILE_ID = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class AppPaths:
    """All locations used by one network profile.

    The data directory itself belongs to the original public profile, exactly as in Hermit 0.1.
    Every other profile has a directory of its own below ``profiles``. The lock, the log and the
    list of profiles exist once, in the data directory.
    """

    root: Path
    #: The data directory, if this is not the original profile.
    data_dir: Path | None = None

    @classmethod
    def resolve(cls, override: str | os.PathLike[str] | None = None) -> "AppPaths":
        """Use ``override`` if given, otherwise the per-user default directory."""
        if override is not None:
            return cls(Path(override).expanduser().resolve())
        return cls(Path(platformdirs.user_data_dir(APP_NAME, appauthor=False)))

    def for_profile(self, profile_id: str) -> "AppPaths":
        if profile_id == PUBLIC_PROFILE_ID:
            return AppPaths(self.home)
        # The id becomes part of a path that may be deleted, so nothing else is accepted.
        if not _PROFILE_ID.fullmatch(profile_id):
            raise StorageError("The list of network profiles is damaged.")
        return AppPaths(self.home / "profiles" / profile_id, self.home)

    @property
    def home(self) -> Path:
        return self.data_dir or self.root

    @property
    def registry_file(self) -> Path:
        """The list of network profiles."""
        return self.home / "database" / "profiles.db"

    @property
    def identity_file(self) -> Path:
        return self.root / "identity" / "identity"

    @property
    def database_file(self) -> Path:
        return self.root / "database" / "hermit.db"

    @property
    def reticulum_dir(self) -> Path:
        return self.root / "reticulum"

    @property
    def lxmf_parent_dir(self) -> Path:
        """LXMF appends its own ``lxmf`` directory to the storage path it is given."""
        return self.root

    @property
    def tor_dir(self) -> Path:
        """Files of the Tor process. Only one profile is open at a time, so they can share it."""
        return self.home / "tor"

    @property
    def log_file(self) -> Path:
        return self.home / "logs" / "hermit.log"

    @property
    def lock_file(self) -> Path:
        return self.home / "profile.lock"

    def create_directories(self) -> None:
        directories = (
            self.root,
            self.identity_file.parent,
            self.database_file.parent,
            self.reticulum_dir,
            self.root / "lxmf",
            self.log_file.parent,
        )
        try:
            for directory in directories:
                # The mode is honoured on POSIX. On Windows the default location inherits the
                # access rules of %LOCALAPPDATA%, which already exclude other normal users.
                directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"Hermit could not create its data directory:\n{self.root}") from exc


class ProfileLock:
    """Operating system file lock that allows one process per data directory.

    The operating system drops the lock when the process ends, so a crash never leaves a
    stale lock behind.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._file: IO[bytes] | None = None

    def acquire(self) -> None:
        # The file stays open for as long as the lock is held.
        file = open(self._path, "a+b")  # noqa: SIM115
        try:
            _lock(file)
        except OSError as exc:
            file.close()
            raise ProfileInUseError(
                "This Hermit profile is already in use by another running Hermit window. "
                "Close it first, or start Hermit with a different --data-dir."
            ) from exc
        self._file = file

    def release(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


if sys.platform == "win32":
    import msvcrt

    def _lock(file: IO[bytes]) -> None:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

else:
    import fcntl

    def _lock(file: IO[bytes]) -> None:
        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
