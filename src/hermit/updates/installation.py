"""The folder of an installed Hermit, and the journal of an update.

The journal is a small file in the folder itself. It is written before every step, so that Hermit
or the helper can continue or undo an update after the computer was switched off.
"""

import json
import logging
import os
import shutil
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from hermit.core.errors import UpdateError
from hermit.models.update import UpdateState
from hermit.updates import package
from hermit.updates.package import PROGRAM, UPDATER, ReleaseManifest, long_path
from hermit.utils.file_lock import lock
from hermit.utils.json_file import write_json

log = logging.getLogger(__name__)

#: Files of an update, inside of the folder of Hermit.
WORK = ".hermit-update"
SCHEMA_VERSION = 1
#: A virus scanner opens new programs for a moment.
_RETRY_SECONDS = 15.0

BUSY = "Another update of this copy of Hermit is running."
NOT_WRITABLE = (
    "Hermit is in a folder that it cannot change, so it cannot update itself. Download the new "
    "version from GitHub and unpack it, or move Hermit to another folder. Your messages are "
    "stored elsewhere and stay as they are."
)
REFUSED = "Windows has not allowed the files of Hermit to be replaced. Another program uses them."


@dataclass(frozen=True, slots=True)
class Journal:
    state: UpdateState
    old: str
    new: str
    started_at: float
    #: Options for the next start of Hermit.
    arguments: tuple[str, ...] = ()
    #: Written for the user.
    error: str | None = None
    #: The new version was active for a while, but did not start properly.
    was_started: bool = False
    #: The user has seen the result.
    is_acknowledged: bool = False

    @property
    def is_finished(self) -> bool:
        return self.state in (UpdateState.COMPLETED, UpdateState.FAILED)


class Installation:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.work = directory / WORK
        self.staged = self.work / "staged"
        self.confirmation = self.work / "confirmation.json"
        self._journal = self.work / "journal.json"

    @classmethod
    def current(cls) -> "Installation | None":
        """The folder of this program. ``None`` if it runs from its source code."""
        if not getattr(sys, "frozen", False):
            return None
        return cls(Path(sys.executable).resolve().parent)

    # --- Journal ----------------------------------------------------------------------------------

    @property
    def journal(self) -> Journal | None:
        try:
            values = json.loads(self._journal.read_text("utf-8"))
            if values.pop("schema_version") != SCHEMA_VERSION:
                return None
            values["state"] = UpdateState(values["state"])
            values["arguments"] = tuple(map(str, values["arguments"]))
            return Journal(**values)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.error("The journal of the last update is not readable: %s", type(exc).__name__)
            return None

    def write(self, journal: Journal) -> Journal:
        try:
            self.work.mkdir(exist_ok=True)
            write_json(self._journal, {"schema_version": SCHEMA_VERSION, **asdict(journal)})
        except OSError as exc:
            raise UpdateError(NOT_WRITABLE) from exc
        log.info("Update from %s to %s: %s", journal.old, journal.new, journal.state)
        return journal

    @contextmanager
    def locked(self) -> Iterator[None]:
        """Only one process may change the installation. Raises ``UpdateError``."""
        try:
            self.work.mkdir(exist_ok=True)
            file = (self.work / "lock").open("a+b")
        except OSError as exc:
            raise UpdateError(NOT_WRITABLE) from exc
        with file:
            try:
                lock(file)
            except OSError as exc:
                raise UpdateError(BUSY) from exc
            yield

    @property
    def is_locked(self) -> bool:
        if not self.work.is_dir():
            return False
        try:
            with self.locked():
                return False
        except UpdateError:
            return True

    # --- Checks -----------------------------------------------------------------------------------

    def check_writable(self) -> None:
        """Try what the update will do: create and rename files here."""
        probe = self.work / f"probe-{os.getpid()}"
        try:
            self.work.mkdir(exist_ok=True)
            probe.write_bytes(b"")
            moved = self.directory / f"{WORK}-{os.getpid()}"
            probe.replace(moved)
            moved.unlink()
        except OSError as exc:
            log.info("The folder of Hermit is not writable: %s", exc.strerror)
            raise UpdateError(NOT_WRITABLE) from exc

    def check_nothing_in_the_way(self, old: ReleaseManifest, new: ReleaseManifest) -> None:
        """Files that the user has put here are never replaced."""
        for name in new.top_level:
            if name not in old.files and (self.directory / name).exists():
                raise UpdateError(
                    f"The file “{name}” in the folder of Hermit does not belong to Hermit, but the "
                    "new version has a file with this name. Move it somewhere else and try again."
                )

    # --- Changing the version ---------------------------------------------------------------------

    def kept_files(self, version: str) -> Path:
        """The programs and documents of an old version. Its own folder stays where it is."""
        return self.work / "previous" / version

    def empty_staged(self) -> None:
        """Remove what an earlier attempt has unpacked. Nobody else uses this folder."""
        if self.staged.is_dir() and not self.staged.is_junction():
            shutil.rmtree(long_path(self.staged), ignore_errors=True)

    def activate(self, old: ReleaseManifest, new: ReleaseManifest) -> None:
        """Replace the version. Until the last step, the old one is complete and is started."""
        kept = self.kept_files(old.version)
        kept.mkdir(parents=True, exist_ok=True)
        for name in old.top_level:
            if (self.directory / name).is_file():
                _retry(lambda name=name: _copy(self.directory / name, kept / name))
        folder = self.directory / new.contents
        if folder.exists() and not package.remove_listed(self.directory, new):
            raise UpdateError(f"The folder “{new.contents}” already exists. Move it elsewhere.")
        _retry(lambda: os.rename(self.staged / new.contents, folder))
        for name in new.top_level:  # The program itself is the last one.
            _retry(lambda name=name: os.replace(self.staged / name, self.directory / name))
        for name in old.top_level:
            if name not in new.files:
                (self.directory / name).unlink(missing_ok=True)

    def restore(self, old: ReleaseManifest, new: ReleaseManifest | None) -> None:
        """Undo :meth:`activate`, wherever it was interrupted. The program comes first."""
        for name in reversed(old.top_level):
            kept = self.kept_files(old.version) / name
            if not kept.is_file() or _is_same(self.directory / name, old.files[name]):
                continue
            if name == UPDATER and _is_own_program(self.directory / name):
                # Windows does not replace a running program, but it can be moved.
                os.replace(self.directory / name, self.work / f"{time.time_ns()}.unused")
            _retry(lambda kept=kept, name=name: _copy(kept, self.directory / name))
        if not _is_same(self.directory / PROGRAM, old.files[PROGRAM]):
            raise UpdateError("The previous version could not be restored.")
        if new is None:
            return
        for name in new.top_level:
            if name not in old.files and _is_same(self.directory / name, new.files[name]):
                (self.directory / name).unlink(missing_ok=True)
        package.remove_listed(self.directory, new)

    def tidy(self, keep: set[str]) -> None:
        """Remove older versions. The last one before the current is always kept."""
        self.empty_staged()
        for file in self.work.glob("*.unused"):
            _unlink(file)
        for version in package.present_versions(self.directory):
            if version in keep:
                continue
            try:
                package.remove_listed(
                    self.directory, package.read_manifest(self.directory, version)
                )
            except UpdateError:
                log.info("An unknown folder of an old version was kept")
            for file in self.kept_files(version).glob("*"):
                _unlink(file)

    def undo(self, journal: Journal, error: str) -> Journal:
        """Go back to the old version and write that down."""
        self.write(replace(journal, state=UpdateState.ROLLING_BACK, error=error))
        try:
            new = package.read_manifest(self.directory, journal.new)
        except UpdateError:
            new = None
        self.restore(package.read_manifest(self.directory, journal.old), new)
        self.empty_staged()
        return self.write(replace(journal, state=UpdateState.FAILED, error=error))


def _copy(source: Path, target: Path) -> None:
    """Copy a file in a way that never leaves half of it at the target."""
    temporary = target.with_name(f"{target.name}.new")
    shutil.copy2(source, temporary)
    os.replace(temporary, target)


def _is_own_program(file: Path) -> bool:
    return os.path.normcase(sys.executable) == os.path.normcase(file)


def _unlink(file: Path) -> None:
    try:
        file.unlink(missing_ok=True)
    except OSError as exc:
        log.info("An old file was kept: %s", exc.strerror)


def _is_same(file: Path, entry: package.FileEntry) -> bool:
    try:
        return file.stat().st_size == entry.size and package.digest_of(file) == entry.sha256
    except OSError:
        return False


def _retry(action) -> None:
    deadline = time.monotonic() + _RETRY_SECONDS
    while True:
        try:
            action()
            return
        except PermissionError as exc:
            if time.monotonic() > deadline:
                log.error("A file could not be replaced: %s", exc.strerror)
                raise UpdateError(REFUSED) from exc
            time.sleep(0.2)
        except OSError as exc:
            log.error("A file could not be changed: %s", exc.strerror)
            raise UpdateError(package.NOT_UNPACKED) from exc
