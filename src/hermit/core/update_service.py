"""Looks for new versions of Hermit, downloads them and hands them over to the helper.

All of it happens on one thread of its own. Hermit never needs the result: without GitHub, without
a connection or without a trusted key, everything else works as always.
"""

import logging
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import Enum, auto
from pathlib import Path

from semver import Version

from hermit.config.settings import Preferences
from hermit.core.errors import (
    HermitError,
    UntrustedUpdateError,
    UpdateCancelledError,
    UpdateConnectionError,
    UpdateError,
)
from hermit.core.events import UpdateStatusChanged
from hermit.core.network_policy import UpdatePolicy
from hermit.core.release_version import is_update, parse_version
from hermit.models.update import (
    CheckInterval,
    Obstacle,
    SignedRelease,
    UpdateCheck,
    UpdateState,
    UpdateStatus,
)
from hermit.network.update_transport import Opener, UpdateTransport
from hermit.updater import UPDATER_VERSION
from hermit.updates import processes
from hermit.updates.download import Download
from hermit.updates.github import RateLimitError, ReleaseList
from hermit.updates.handover import start_helper
from hermit.updates.installation import Installation
from hermit.updates.source import UpdateSource

log = logging.getLogger(__name__)

#: The start of the program and of the network come first.
_FIRST_CHECK_SECONDS = 20.0
#: Pauses after unsuccessful checks. The last one is repeated, but never exceeds the interval.
_CHECK_PAUSES = (300.0, 900.0, 3600.0, 3 * 3600.0, 6 * 3600.0)
#: Pauses while a download makes no progress. After the last one, the user has to decide.
DOWNLOAD_PAUSES = (2.0, 5.0, 10.0, 20.0, 40.0)
_HELPER_SECONDS = 300.0
_POSTPONE_SECONDS = 24 * 3600.0
_POLL_SECONDS = 0.1

FROM_SOURCE = "This copy of Hermit runs from its source code. Update it with Git."
OTHER_WINDOW = "Another window of this Hermit is open. Close it first, and try again."
NOT_PUBLISHED = "The new version is not completely published yet. Try again later."
NEEDS_NEW_UPDATER = (
    "This version cannot be installed automatically. Download it from GitHub and unpack it."
)
HELPER_FAILED = "The installation could not be prepared."
CLOSING = "Hermit is closing."


class _Command(Enum):
    CHECK = auto()
    DOWNLOAD = auto()
    INSTALL = auto()
    #: Choose again from the known versions.
    CHOOSE = auto()


@dataclass(frozen=True, slots=True)
class UpdateEnvironment:
    """Everything that the service needs from the application."""

    source: UpdateSource
    #: The version that is running.
    version: str
    #: Where the service stores its files. All profiles share it.
    directory: Path
    preferences: Callable[[], Preferences]
    update_preferences: Callable[..., object]
    permission: Callable[[], UpdatePolicy]
    open_connection: Opener
    #: False while the program waits for Tor.
    is_connected: Callable[[], bool]
    publish: Callable[[object], None]
    installation: Installation | None = None
    #: Options of the next start.
    arguments: Sequence[str] = ()


class UpdateService:
    def __init__(
        self,
        environment: UpdateEnvironment,
        *,
        clock: Callable[[], float] = time.time,
        first_check: float = _FIRST_CHECK_SECONDS,
        pauses: Sequence[float] = DOWNLOAD_PAUSES,
    ) -> None:
        self._env, self._clock, self._pauses = environment, clock, pauses
        self._installed: Version = parse_version(environment.version)
        self._transport = UpdateTransport(environment.source, self._connect)
        self._list = ReleaseList(
            environment.source, self._transport, environment.directory / "releases.json", clock
        )
        self._metadata = environment.directory / "metadata"
        self._signed = None  # Created on the thread, because the library loads slowly.
        self._changed = threading.Condition()
        self._commands: list[_Command] = []
        self._is_stopping = False
        self._first_check_at = clock() + first_check
        self._has_checked = False
        #: The state in which a failed or cancelled action leaves the update.
        self._status = UpdateStatus(
            last_success=self._preferences.update_last_success,
            last_attempt=self._preferences.update_last_attempt,
        )
        self._thread = threading.Thread(target=self._run, name="hermit-updates", daemon=True)

    # --- Used by the interface --------------------------------------------------------------------

    @property
    def status(self) -> UpdateStatus:
        permission = self._env.permission()
        obstacle = Obstacle.NOT_SET_UP if self._env.source.root is None else permission.obstacle
        return replace(self._status, obstacle=obstacle, transport=permission.transport)

    @property
    def can_install(self) -> bool:
        """False if this copy runs from its source code."""
        return self._env.installation is not None

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        with self._changed:
            self._is_stopping = True
            self._changed.notify_all()
        self._transport.cancel()
        if self._thread.ident is not None:
            self._thread.join(10)

    def check_now(self) -> None:
        """The user wants to know. Also shows a version that was skipped before."""
        self._submit(_Command.CHECK)

    def download(self) -> None:
        self._submit(_Command.DOWNLOAD)

    def install(self) -> None:
        """Prepare the installation. Hermit has to close when the state is ``WAITING``."""
        self._submit(_Command.INSTALL)

    def cancel(self) -> None:
        """Stop the current check or download. What was downloaded is kept."""
        with self._changed:
            self._commands.clear()
        self._transport.cancel()

    def postpone(self) -> None:
        """Do not draw attention to this version until tomorrow. It stays available."""
        release = self._status.release
        if release is not None:
            until = self._clock() + _POSTPONE_SECONDS
            self._env.update_preferences(
                update_postponed=release.version, update_postponed_until=until
            )
            self._publish(is_postponed=True)

    def skip(self) -> None:
        """Do not offer this version any more, only newer ones."""
        release = self._status.release
        if release is not None:
            self._env.update_preferences(update_skipped=release.version)
            self._publish(state=UpdateState.IDLE, release=None, progress=None, checks=())

    def settings_changed(self) -> None:
        """The channel, the interval or the permission of the network has changed."""
        if self.status.obstacle is not None:
            self.cancel()
        self._submit(_Command.CHOOSE)

    # --- The thread -------------------------------------------------------------------------------

    @property
    def _preferences(self) -> Preferences:
        return self._env.preferences()

    def _submit(self, command: _Command) -> None:
        with self._changed:
            if command not in self._commands:
                self._commands.append(command)
            self._changed.notify_all()

    def _run(self) -> None:
        self._load_known()
        while (command := self._next()) is not None:
            is_automatic = command is False
            self._transport.resume()
            try:
                if command is _Command.DOWNLOAD:
                    self._download()
                elif command is _Command.INSTALL:
                    self._install()
                elif command is _Command.CHOOSE:
                    self._offer(self._status.history)
                else:
                    self._check(is_automatic=is_automatic)
            except Exception:  # last resort of a thread
                log.exception("The update service has failed")
                self._publish(state=UpdateState.FAILED, error="Something unexpected happened.")

    def _next(self) -> _Command | bool | None:
        """Wait for something to do. ``False`` is an automatic check, ``None`` the end."""
        with self._changed:
            while not self._is_stopping:
                if self._commands:
                    return self._commands.pop(0)
                due = self._due_at()
                if due is not None and due <= self._clock():
                    return False
                # Not longer than a minute, because the clock of the computer can be changed.
                self._changed.wait(min(60.0, max(0.05, due - self._clock())) if due else 60.0)
        return None

    def _due_at(self) -> float | None:
        """When to look for a new version, without being asked."""
        preferences = self._preferences
        interval = CheckInterval(preferences.update_interval)
        if (
            not preferences.update_checks
            or not preferences.update_notice_seen
            or interval is CheckInterval.MANUAL
            or self.status.obstacle is not None
        ):
            return None
        if interval.seconds is None:
            return None if self._has_checked else self._first_check_at
        planned = preferences.update_next_check
        if planned > self._clock() + interval.seconds:
            planned = 0.0  # The clock was wrong, or the interval is shorter now.
        return max(planned, self._first_check_at)

    # --- Looking for a version --------------------------------------------------------------------

    def _load_known(self) -> None:
        """Verify what was found before the last end of the program, without a connection."""
        if self.status.obstacle is not None or not (self._metadata / "targets.json").exists():
            return
        try:
            self._offer(self._signatures().load())
        except HermitError as exc:
            log.info("The stored list of versions is not used: %s", type(exc).__name__)

    def _signatures(self):
        if self._signed is None:
            from hermit.updates.metadata import SignedReleases

            assert self._env.source.root is not None
            self._signed = SignedReleases(self._metadata, self._env.source.root)
        return self._signed

    def _check(self, *, is_automatic: bool) -> None:
        if self.status.obstacle is not None:
            return
        self._has_checked = True
        now, before = self._clock(), self._status
        self._env.update_preferences(update_last_attempt=now)
        self._publish(
            state=UpdateState.CHECKING,
            error=None,
            check_error=None,
            is_untrusted=False,
            last_attempt=now,
        )
        try:
            releases = self._signatures().refresh(self._env.source.metadata_url, self._fetch)
            if not is_automatic:
                self._env.update_preferences(update_skipped="")
            release = self._newest(releases)
            if release is not None:
                self._confirm_published(release)
        except UpdateCancelledError:
            self._publish(state=before.state)
            return
        except HermitError as exc:
            self._check_failed(exc, before.state)
            return
        interval = CheckInterval(self._preferences.update_interval).seconds or 0.0
        self._env.update_preferences(
            update_last_success=now, update_next_check=now + interval, update_failures=0
        )
        self._publish(last_success=now)
        self._offer(releases)
        if self._status.state is UpdateState.AVAILABLE and self._preferences.update_download:
            self._submit(_Command.DOWNLOAD)

    def _check_failed(self, problem: HermitError, before: UpdateState) -> None:
        now, failures = self._clock(), self._preferences.update_failures + 1
        interval = CheckInterval(self._preferences.update_interval).seconds
        pause = _CHECK_PAUSES[min(failures, len(_CHECK_PAUSES)) - 1]
        planned = now + (min(pause, interval) if interval else pause)
        if isinstance(problem, RateLimitError):
            planned = max(planned, problem.until)
        self._env.update_preferences(update_failures=failures, update_next_check=planned)
        log.info("The check for updates has failed: %s", type(problem).__name__)
        is_known = before in (UpdateState.AVAILABLE, UpdateState.READY)
        self._publish(
            state=before if is_known else UpdateState.FAILED,
            check_error=problem.user_message,
            is_untrusted=isinstance(problem, UntrustedUpdateError),
        )

    def _fetch(self, url: str) -> Iterator[bytes]:
        with self._transport.get(url) as response:
            if response.status == 404:
                raise FileNotFoundError
            if response.status in (403, 429):
                raise RateLimitError(self._clock() + 3600)
            if response.status != 200:
                log.info("GitHub has answered with status %d", response.status)
                raise UpdateConnectionError("GitHub does not work properly at the moment.")
            yield from response.chunks()

    def _newest(self, releases: Sequence[SignedRelease]) -> SignedRelease | None:
        """The version to offer. ``releases`` begins with the newest one."""
        channel, skipped = self._preferences.update_channel, self._preferences.update_skipped
        for release in releases:
            version = parse_version(release.version)
            if version is not None and is_update(version, self._installed, channel):
                return release if release.version != skipped else None
        return None

    def _confirm_published(self, release: SignedRelease) -> None:
        """Ask GitHub whether the archive can be downloaded already.

        The signed list decides which version it is. If GitHub does not want to answer, the
        address is known anyway.
        """
        try:
            listed = {entry.tag: entry for entry in self._list.read()}
        except RateLimitError:
            log.info("GitHub limits the questions, so the list of releases was not read")
            return
        entry = listed.get(f"v{release.version}")
        if entry is None or not entry.has(release.artifact, release.size):
            log.info("The new version is signed, but not completely published")
            raise UpdateError(NOT_PUBLISHED)

    def _offer(self, known: Sequence[SignedRelease] | None) -> None:
        releases = known or ()
        for entry in releases:
            if parse_version(entry.version) <= self._installed:
                with suppress(OSError):  # Another program reads it. There will be a next time.
                    Download(self._downloads, entry).discard()
        release = self._newest(releases)
        state = UpdateState.IDLE if release is None else UpdateState.AVAILABLE
        checks: tuple[UpdateCheck, ...] = ()
        if release is not None and Download(self._downloads, release).file.exists():
            try:
                checks = self._verify(release, Download(self._downloads, release).file)
                state = UpdateState.READY
            except HermitError:
                log.warning("A stored update was not usable any more")
                Download(self._downloads, release).discard()
        self._publish(
            state=state,
            release=release,
            history=None if known is None else tuple(known),
            progress=None,
            checks=checks,
            error=None,
            is_untrusted=False,
            is_postponed=release is not None and self._is_postponed(release.version),
        )

    def _is_postponed(self, version: str) -> bool:
        preferences = self._preferences
        return (
            version == preferences.update_postponed
            and self._clock() < preferences.update_postponed_until
        )

    # --- Downloading ------------------------------------------------------------------------------

    @property
    def _downloads(self) -> Path:
        return self._env.directory / "downloads"

    def _download(self) -> None:
        release = self._status.release
        if release is None or self.status.obstacle is not None:
            return
        if parse_version(release.minimum_updater_version) > parse_version(UPDATER_VERSION):
            self._fail(UpdateError(NEEDS_NEW_UPDATER))
            return
        download = Download(self._downloads, release)
        url = self._env.source.download_url(f"v{release.version}", release.artifact)
        self._publish(
            state=UpdateState.DOWNLOADING, progress=None, error=None, is_untrusted=False, checks=()
        )
        try:
            file = self._receive(download, url)
            self._publish(state=UpdateState.VERIFYING, progress=None)
            checks = self._verify(release, file)
        except UpdateCancelledError:
            self._publish(state=UpdateState.AVAILABLE, progress=None)
            return
        except UntrustedUpdateError as exc:
            download.discard()  # Otherwise the next attempt would find the same file.
            self._fail(exc)
            return
        except HermitError as exc:
            self._fail(exc)
            return
        self._remove_other_downloads(download)
        self._publish(state=UpdateState.READY, checks=checks)

    def _receive(self, download: Download, url: str) -> Path:
        """Continue after interruptions for as long as there is progress."""
        failures, reached = 0, download.received
        while True:
            try:
                return download.run(
                    self._transport, url, lambda progress: self._publish(progress=progress)
                )
            except UpdateConnectionError:
                received = download.received
                failures = failures + 1 if received <= reached else 1
                reached = received
                if failures > len(self._pauses):
                    raise
                log.info("The download was interrupted and will be continued")
                self._pause(self._pauses[failures - 1])

    def _pause(self, seconds: float) -> None:
        """Wait, unless the user cancels or Hermit ends."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self._transport.is_cancelled:
                raise UpdateCancelledError(CLOSING)
            time.sleep(0.05)

    def _verify(self, release: SignedRelease, file: Path) -> tuple[UpdateCheck, ...]:
        """Compare the file with the signed description. Returns what was checked."""
        self._signatures().verify(release, file)
        # The library has checked the signature of the list, and now size and hash of the file.
        # Descriptions for other systems were already left out when the list was read.
        return tuple(UpdateCheck)

    def _remove_other_downloads(self, current: Download) -> None:
        """Archives and unfinished parts of versions that nobody will install any more."""
        for pattern in ("*.zip", "*.part"):
            for file in self._downloads.glob(pattern):
                if file not in (current.file, current.partial):
                    file.unlink(missing_ok=True)

    # --- Installing -------------------------------------------------------------------------------

    def _install(self) -> None:
        release, installation = self._status.release, self._env.installation
        if release is None or self._status.state not in (UpdateState.READY, UpdateState.FAILED):
            return
        self._publish(state=UpdateState.PREPARING, error=None, is_untrusted=False)
        try:
            if installation is None:
                raise UpdateError(FROM_SOURCE)
            own = processes.children_of_this_process()
            if set(processes.running_from(installation.directory)) - own:
                raise UpdateError(OTHER_WINDOW)
            installation.check_writable()
            started = time.time()
            helper = start_helper(
                installation,
                str(self._installed),
                release.version,
                self._env.directory / "helper",
                Download(self._downloads, release).file.resolve(),
                self._metadata.resolve(),
                self._env.arguments,
            )
            self._wait_for_helper(installation, helper, started)
        except HermitError as exc:
            self._fail(exc)
            return
        self._publish(state=UpdateState.WAITING)

    def _wait_for_helper(self, installation: Installation, helper, started: float) -> None:
        """Return when the new version is unpacked. Until then, nothing was changed."""
        deadline = time.monotonic() + _HELPER_SECONDS
        while time.monotonic() < deadline and not self._is_stopping:
            has_ended = helper.poll() is not None
            journal = installation.journal
            if journal is not None and journal.started_at >= started:
                if journal.state is UpdateState.WAITING:
                    return
                if journal.state is UpdateState.FAILED:
                    # It is shown now, so the next start does not have to show it again.
                    installation.write(replace(journal, is_acknowledged=True))
                    raise UpdateError(journal.error or HELPER_FAILED)
            if has_ended:
                break
            time.sleep(_POLL_SECONDS)
        log.error("The helper has not prepared the update")
        raise UpdateError(HELPER_FAILED)

    # --- Internal ---------------------------------------------------------------------------------

    def _connect(self, host: str, port: int, is_cancelled: Callable[[], bool]):
        """Ask for the permission at the moment of every single connection."""
        if self.status.obstacle is not None:
            raise UpdateCancelledError(CLOSING)
        if self._env.is_connected():
            return self._env.open_connection(host, port, is_cancelled)
        self._publish(waits_for_tor=True)
        try:
            return self._env.open_connection(host, port, is_cancelled)
        finally:
            self._publish(waits_for_tor=False)

    def _fail(self, problem: HermitError) -> None:
        log.warning("Update: %s", type(problem).__name__)
        self._publish(
            state=UpdateState.FAILED,
            error=problem.user_message,
            is_untrusted=isinstance(problem, UntrustedUpdateError),
            progress=None,
        )

    def _publish(self, **changes: object) -> None:
        with self._changed:
            self._status = replace(self._status, **changes)
        self._env.publish(UpdateStatusChanged(self.status))
