"""The steps of an installation, and the way back."""

import hmac
import json
import logging
import secrets
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from hermit.core.errors import HermitError, UntrustedUpdateError, UpdateError
from hermit.core.release_version import parse_version
from hermit.models.update import SignedRelease, UpdateState
from hermit.updater import UPDATER_VERSION
from hermit.updates import package
from hermit.updates.installation import Installation, Journal
from hermit.updates.metadata import SignedReleases
from hermit.updates.package import PROGRAM

log = logging.getLogger(__name__)

#: Seconds until Hermit must have ended after everything is unpacked.
CLOSE_SECONDS = 120.0
#: Seconds until the new version must have opened the data of the user and its window. Converting
#: a large database takes time. A missing network connection does not matter.
HEALTH_SECONDS = 240.0
_POLL_SECONDS = 0.1
_RESERVE = 50_000_000

NOT_NEWER = "The downloaded version is not newer than the installed one."
OLD_UPDATER = (
    "This version cannot be installed automatically. Download it from GitHub and unpack it. Your "
    "messages are stored elsewhere and stay as they are."
)
NO_SPACE = "There is not enough free space on the disk of Hermit for this update."
STILL_RUNNING = (
    "The update was not installed, because Hermit is still open. Close all of its windows and try "
    "again."
)
NOT_STARTED = "The new version did not start properly. Hermit has gone back to the previous one."
UNEXPECTED = "The update could not be installed. Details are in the file updater.log."


class Process(Protocol):
    def poll(self) -> int | None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


class System(Protocol):
    """What the installer needs from Windows."""

    def running_from(self, directory: Path) -> list[int]: ...
    def start(self, program: Path, arguments: tuple[str, ...], token: str | None) -> Process: ...


@dataclass(frozen=True, slots=True)
class Request:
    """What Hermit asks for. Every part of it is checked."""

    directory: Path
    package: Path
    metadata: Path
    version: str
    #: The Hermit that has asked for the update.
    process_id: int = 0
    arguments: tuple[str, ...] = ()


class Installer:
    def __init__(
        self,
        request: Request,
        releases: SignedReleases,
        system: System,
        *,
        clock: Callable[[], float] = time.monotonic,
        pause: Callable[[float], None] = time.sleep,
    ) -> None:
        self._request, self._releases, self._system = request, releases, system
        self._clock, self._pause = clock, pause
        self._installation = Installation(request.directory)

    def run(self) -> Journal:
        """Install the update, or leave everything as it was. Returns the result."""
        with self._installation.locked():
            old = package.installed_version(self._request.directory)
            journal = self._installation.write(
                Journal(
                    UpdateState.PREPARING,
                    old,
                    self._request.version,
                    time.time(),
                    self._request.arguments,
                )
            )
            try:
                self._prepare(old)
                journal = self._installation.write(replace(journal, state=UpdateState.WAITING))
                self._wait_for_end(CLOSE_SECONDS)
            except Exception as exc:  # noqa: BLE001 - every problem has to end in the journal
                return self._give_up(journal, _text_of(exc))
            return self._replace(journal)

    def _give_up(self, journal: Journal, error: str) -> Journal:
        """Nothing was changed yet."""
        self._installation.empty_staged()
        has_closed = journal.state is UpdateState.WAITING and (
            self._request.process_id not in self._system.running_from(self._request.directory)
        )
        journal = self._installation.write(replace(journal, state=UpdateState.FAILED, error=error))
        if has_closed:
            self._system.start(self._request.directory / PROGRAM, journal.arguments, None)
        return journal

    # --- While Hermit is still running ------------------------------------------------------------

    def _prepare(self, old: str) -> None:
        request, installation = self._request, self._installation
        release = self._authenticate(old)
        old_files = package.read_manifest(request.directory, old)
        installation.empty_staged()
        if shutil.disk_usage(request.directory).free < release.installed_size + _RESERVE:
            raise UpdateError(NO_SPACE)
        new_files = package.unpack(
            request.package, installation.staged, release.version, lambda _done, _total: None
        )
        installation.check_nothing_in_the_way(old_files, new_files)

    def _authenticate(self, old: str) -> SignedRelease:
        """Trust neither the request nor the file: only what is signed with the known key."""
        known = {release.version: release for release in self._releases.load()}
        release = known.get(self._request.version)
        if release is None:
            raise UntrustedUpdateError("This version is not signed by the developer of Hermit.")
        self._releases.verify(release, self._request.package)
        if parse_version(release.version) <= parse_version(old):
            raise UntrustedUpdateError(NOT_NEWER)
        if parse_version(release.minimum_updater_version) > parse_version(UPDATER_VERSION):
            raise UpdateError(OLD_UPDATER)
        return release

    def _wait_for_end(self, seconds: float) -> None:
        """Wait until no program uses the old files any more. That includes Tor."""
        deadline = self._clock() + seconds
        while self._system.running_from(self._request.directory):
            if self._clock() > deadline:
                raise UpdateError(STILL_RUNNING)
            self._pause(_POLL_SECONDS)

    # --- After Hermit has ended -------------------------------------------------------------------

    def _replace(self, journal: Journal) -> Journal:
        installation, directory = self._installation, self._request.directory
        journal = installation.write(replace(journal, state=UpdateState.INSTALLING))
        try:
            old = package.read_manifest(directory, journal.old)
            new = package.read_manifest(installation.staged, journal.new)
            installation.activate(old, new)
            journal = installation.write(
                replace(journal, state=UpdateState.HEALTH_CHECK, was_started=True)
            )
            error = self._start_and_watch(journal)
        except Exception as exc:  # noqa: BLE001 - every problem has to lead back
            error = _text_of(exc)
        if error is None:
            journal = installation.write(replace(journal, state=UpdateState.COMPLETED))
            installation.tidy({journal.old, journal.new})
            return journal
        journal = installation.undo(journal, error)
        self._system.start(directory / PROGRAM, journal.arguments, None)
        return journal

    def _start_and_watch(self, journal: Journal) -> str | None:
        """Start the new version. Returns why it does not work, or ``None`` if it does."""
        token = secrets.token_hex(32)
        file = self._installation.confirmation
        file.unlink(missing_ok=True)
        process = self._system.start(self._request.directory / PROGRAM, journal.arguments, token)
        deadline = self._clock() + HEALTH_SECONDS
        while self._clock() < deadline:
            # In this order: the program may confirm its start and then end at once.
            has_ended = process.poll() is not None
            answer = read_confirmation(file, token, journal.new)
            if answer is not None:
                if answer == "":
                    return None
                log.error("The new version has reported a problem")
                self._end(process)
                return f"{NOT_STARTED}\n\n{answer}"
            if has_ended:
                log.error("The new version has ended with code %s", process.poll())
                return NOT_STARTED
            self._pause(_POLL_SECONDS)
        log.error("The new version has not confirmed its start")
        self._end(process)
        return NOT_STARTED

    def _end(self, process: Process) -> None:
        """End the program that this helper has started, and nothing else."""
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(10)
        self._wait_for_end(30)


def read_confirmation(file: Path, token: str, version: str) -> str | None:
    """The answer of the new version: ``None`` if there is none yet, and "" if all is well."""
    try:
        values = json.loads(file.read_text("utf-8"))
        if not hmac.compare_digest(values["token"], token) or values["version"] != version:
            return None
        return str(values.get("error") or "")
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _text_of(error: Exception) -> str:
    if isinstance(error, HermitError):
        log.error("The update has failed: %s", type(error).__name__)
        return error.user_message
    log.error("The update has failed", exc_info=error)
    return UNEXPECTED
