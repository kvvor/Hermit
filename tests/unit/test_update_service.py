"""When Hermit looks for updates, which way it takes, and what the user gets to know."""

import json
import socket
import time
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest

from fakes import Clock, OfflineApplication, Restarts
from hermit.config.paths import AppPaths
from hermit.config.settings import Preferences
from hermit.core import update_service
from hermit.core.credentials import generate_password
from hermit.core.errors import BlockedError, UpdateError
from hermit.core.events import UpdateStatusChanged
from hermit.core.network_policy import NetworkPolicy, UpdatePolicy
from hermit.core.update_service import (
    FROM_SOURCE,
    NEEDS_NEW_UPDATER,
    NOT_PUBLISHED,
    OTHER_WINDOW,
    UpdateEnvironment,
    UpdateService,
)
from hermit.models.network_profile import (
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    Transport,
)
from hermit.models.update import (
    Channel,
    CheckInterval,
    Obstacle,
    UpdateCheck,
    UpdateState,
)
from hermit.network import guard
from hermit.network.connector import Connector
from hermit.updates import package
from hermit.updates.installation import Installation, Journal
from update_tools import Developer, GitHub, connect, install, package_of

INSTALLED, NEW, NEWER = "0.4.0-alpha.1", "0.4.0-alpha.2", "0.4.0-alpha.3"
NOW = time.time()


class Desk:
    """One running Hermit, without everything that has nothing to do with updates."""

    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.github = GitHub(tmp_path / "server")
        self.developer = Developer(tmp_path / "developer")
        self.github.upload(self.developer)
        self.preferences = Preferences(update_notice_seen=True)
        self.clock = Clock(NOW)
        self.permission = UpdatePolicy(Transport.DIRECT)
        self.events = []
        self.connections = []
        self.root = self.developer.trusted_root
        self.installation = None
        self.connect = connect
        self.service = None

    def start(self, first_check=10**9):
        """``first_check`` begins far away, so that nothing happens by itself."""
        self.stop()
        environment = UpdateEnvironment(
            source=self.github.source(self.root),
            version=INSTALLED,
            directory=self.tmp_path / "updates",
            preferences=lambda: self.preferences,
            update_preferences=self.change,
            permission=lambda: self.permission,
            open_connection=self.open,
            is_connected=lambda: True,
            publish=self.events.append,
            installation=self.installation,
            arguments=("--debug",),
        )
        self.service = UpdateService(
            environment, clock=self.clock, first_check=first_check, pauses=(0.01, 0.02)
        )
        self.service.start()
        return self.service

    def stop(self):
        if self.service is not None:
            self.service.stop()

    def close(self):
        self.stop()
        self.github.close()

    def change(self, **changes):
        self.preferences = replace(self.preferences, **changes)

    def open(self, host, port, is_cancelled):
        self.connections.append((host, port))
        return self.connect(host, port, is_cancelled)

    def publish(self, *versions, **options):
        for version in versions:
            self.developer.publish(version, package_of(version) + b"\0" * 200_000, **options)
        self.github.upload(self.developer, *versions)

    @property
    def status(self):
        return self.service.status

    def wait_for(self, *states, timeout=15.0):
        wait(lambda: self.status.state in states, timeout, lambda: self.status)
        return self.status

    def check(self):
        """The user looks for a new version."""
        attempts = self.status.last_attempt
        self.clock.now += 1
        self.service.check_now()
        wait(lambda: self.status.last_attempt != attempts and not self.status.is_busy)
        wait(lambda: self.states[-1] is self.status.state)
        return self.status

    @property
    def states(self):
        """Without repetitions."""
        states = [event.status.state for event in self.events]
        return [s for i, s in enumerate(states) if i == 0 or states[i - 1] is not s]


def wait(condition, timeout=15.0, describe=lambda: ""):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, describe()
        time.sleep(0.01)


@pytest.fixture
def desk(tmp_path):
    desk = Desk(tmp_path)
    yield desk
    desk.close()


# --- Checks ---------------------------------------------------------------------------------------


def test_new_version_is_found(desk):
    desk.publish(NEW, notes="# Better")
    desk.start()
    status = desk.check()
    assert (status.state, status.release.version) == (UpdateState.AVAILABLE, NEW)
    assert status.release.notes == "# Better"
    assert [release.version for release in status.history] == [NEW]
    assert status.last_success == desk.clock.now == desk.preferences.update_last_success
    assert desk.preferences.update_next_check == desk.clock.now + 12 * 3600
    assert desk.states == [UpdateState.CHECKING, UpdateState.IDLE, UpdateState.AVAILABLE] or (
        desk.states == [UpdateState.CHECKING, UpdateState.AVAILABLE]
    )


def test_no_new_version(desk):
    desk.publish("0.3.9", INSTALLED)
    desk.start()
    status = desk.check()
    assert (status.state, status.release, status.error) == (UpdateState.IDLE, None, None)
    assert len(status.history) == 2


def test_empty_list_is_an_answer(desk):
    """Before the first signed version, and if all of them were withdrawn."""
    desk.start()
    desk.service.settings_changed()
    time.sleep(0.1)
    assert desk.status.history is None
    status = desk.check()
    assert (status.state, status.check_error) == (UpdateState.IDLE, None)
    assert status.history == () and status.last_success == desk.clock.now
    # Without a version, the API is not asked for anything.
    assert not any(path.startswith("/repos") for path in desk.github.paths())
    desk.start()
    wait(lambda: desk.status.history == ())  # The stored copy says the same.


def test_channels_of_the_user(desk):
    desk.publish("0.4.0-beta.1", "0.4.1", "0.5.0-alpha.1")
    desk.start()
    desk.check()
    for channel, version in (
        (Channel.STABLE, "0.4.1"),
        (Channel.BETA, "0.4.1"),
        (Channel.ALPHA, "0.5.0-alpha.1"),
    ):
        desk.change(update_channel=channel)
        requests = len(desk.github.requests)
        desk.service.settings_changed()
        wait(lambda version=version: desk.status.release.version == version)
        assert len(desk.github.requests) == requests  # The list is known already.


def test_version_that_is_not_on_github_yet(desk):
    desk.publish(NEW)
    del desk.github.files[f"v{NEW}"]
    desk.start()
    assert desk.check().check_error == NOT_PUBLISHED
    desk.github.files[f"v{NEW}"] = {}
    assert desk.check().check_error == NOT_PUBLISHED
    desk.publish(NEWER)
    assert desk.check().release.version == NEWER


def test_unsigned_release_is_never_offered(desk):
    desk.github.files["v9.0.0"] = {"Hermit-v9.0.0-Windows-x64.zip": package_of("9.0.0")}
    desk.start()
    assert desk.check().state is UpdateState.IDLE


def test_limit_of_github_does_not_hide_a_version(desk):
    """The addresses of the exits of Tor are used by many, so that is normal there."""
    desk.publish(NEW)
    desk.github.answers["/repos"] = (403, {"X-RateLimit-Remaining": "0"}, b"{}")
    desk.start()
    assert desk.check().release.version == NEW


def test_missing_connection_and_pauses(desk):
    def refuse(*_):
        raise ConnectionRefusedError

    desk.connect = refuse
    desk.start()
    pauses = []
    for _ in range(7):
        status = desk.check()
        assert (status.state, status.is_untrusted) == (UpdateState.FAILED, False)
        assert "could not be reached" in status.check_error
        pauses.append(desk.preferences.update_next_check - desk.clock.now)
    assert pauses == [300, 900, 3600, 10800, 21600, 21600, 21600]
    assert desk.preferences.update_last_success == 0
    desk.connect = connect
    assert desk.check().state is UpdateState.IDLE
    assert desk.preferences.update_failures == 0


def test_failed_check_does_not_hide_a_known_version(desk):
    desk.publish(NEW)
    desk.start()
    desk.check()
    desk.connect = lambda *_: (_ for _ in ()).throw(ConnectionRefusedError)
    status = desk.check()
    assert (status.state, status.release.version) == (UpdateState.AVAILABLE, NEW)
    assert status.check_error and status.error is None
    desk.connect = connect
    assert desk.check().check_error is None


def test_attack_is_named(desk):
    desk.publish(NEW)
    metadata = desk.github.files["update-metadata"]
    metadata["2.targets.json"] = metadata["2.targets.json"].replace(b"alpha.2", b"alpha.9")
    desk.start()
    status = desk.check()
    assert (status.state, status.is_untrusted) == (UpdateState.FAILED, True)


def test_expired_list_is_not_called_up_to_date(desk):
    desk.developer.time -= timedelta(days=100)
    desk.developer.repository.refresh(desk.developer.timestamp)
    desk.github.upload(desk.developer)
    desk.start()
    status = desk.check()
    assert status.state is UpdateState.FAILED and "expired" in status.check_error
    assert status.last_success == 0


def test_cancelled_check(desk):
    desk.publish(NEW)

    def slow(host, port, is_cancelled):
        wait(is_cancelled)
        raise OSError

    desk.start()
    desk.connect = slow
    desk.service.check_now()
    desk.wait_for(UpdateState.CHECKING)
    desk.service.cancel()
    assert desk.wait_for(UpdateState.IDLE).error is None
    desk.connect = connect
    assert desk.check().state is UpdateState.AVAILABLE


# --- Automatic checks -----------------------------------------------------------------------------


def test_automatic_checks(desk):
    desk.start(first_check=0)
    wait(lambda: desk.preferences.update_last_success == NOW)
    requests = len(desk.github.requests)
    time.sleep(0.2)
    assert len(desk.github.requests) == requests
    # After the next start, the pause continues.
    desk.clock.now += 11 * 3600
    desk.start(first_check=0)
    time.sleep(0.2)
    assert len(desk.github.requests) == requests
    desk.clock.now += 3601
    desk.service.settings_changed()
    wait(lambda: len(desk.github.requests) > requests)


@pytest.mark.parametrize(
    "changes",
    [
        {"update_checks": False},
        {"update_notice_seen": False},
        {"update_interval": CheckInterval.MANUAL},
    ],
)
def test_no_automatic_checks(desk, changes):
    desk.change(**changes)
    desk.start(first_check=0)
    time.sleep(0.3)
    assert desk.connections == [] and desk.events == []
    assert desk.check().state is UpdateState.IDLE  # The user can always look.


def test_check_at_every_start_only(desk):
    desk.change(update_interval=CheckInterval.START, update_next_check=NOW + 10**6)
    desk.start(first_check=0)
    wait(lambda: desk.preferences.update_last_success == NOW)
    requests = len(desk.github.requests)
    desk.clock.now += 10**7
    desk.service.settings_changed()
    time.sleep(0.2)
    assert len(desk.github.requests) == requests


def test_wrong_clock_does_not_stop_the_checks(desk):
    desk.change(update_next_check=NOW + 10**9)
    desk.start(first_check=0)
    wait(lambda: desk.preferences.update_last_success == NOW)


def test_limit_of_github_is_waited_for(desk):
    desk.github.answers["/kvvor"] = (429, {}, b"")
    desk.start()
    desk.check()
    assert desk.preferences.update_next_check == desk.clock.now + 3600


# --- What the user does not want ------------------------------------------------------------------


def test_postponed_and_skipped_versions(desk):
    desk.publish(NEW)
    desk.start()
    assert not desk.check().is_postponed
    desk.service.postpone()
    assert desk.status.is_postponed and desk.status.release.version == NEW
    assert desk.check().is_postponed
    desk.clock.now += 24 * 3600
    assert not desk.check().is_postponed

    desk.service.skip()
    assert desk.status.release is None
    desk.stop()
    desk.start(first_check=0)
    wait(lambda: desk.status.history)
    time.sleep(0.1)
    assert desk.status.release is None  # Not after the next start either.

    desk.publish(NEWER)
    desk.clock.now += 13 * 3600
    desk.service.settings_changed()
    status = desk.wait_for(UpdateState.AVAILABLE)
    assert (status.release.version, status.is_postponed) == (NEWER, False)


def test_looking_again_shows_a_skipped_version(desk):
    desk.publish(NEW)
    desk.start()
    desk.check()
    desk.service.skip()
    assert desk.check().release.version == NEW


# --- Download -------------------------------------------------------------------------------------


def test_download(desk):
    desk.publish(NEW)
    desk.start()
    release = desk.check().release
    desk.service.download()
    status = desk.wait_for(UpdateState.READY)
    assert status.checks == tuple(UpdateCheck)
    seen = [event.status.progress for event in desk.events if event.status.progress is not None]
    assert seen[-1].done == release.size
    assert UpdateState.VERIFYING in desk.states
    # It is verified again after the next start, without a connection.
    desk.connections.clear()
    desk.start()
    assert desk.wait_for(UpdateState.READY).release == release
    assert desk.connections == []


def test_damaged_file_is_not_offered_after_the_next_start(desk):
    desk.publish(NEW)
    desk.start()
    desk.check()
    desk.service.download()
    desk.wait_for(UpdateState.READY)
    (file,) = (desk.tmp_path / "updates" / "downloads").iterdir()
    file.write_bytes(file.read_bytes()[:-1] + b"x")
    desk.start()
    assert desk.wait_for(UpdateState.AVAILABLE).checks == ()
    assert not file.exists()


def test_interrupted_download_continues_by_itself(desk):
    desk.publish(NEW)
    desk.github.cuts = [70_000, 0, 40_000, 0]
    desk.start()
    desk.check()
    desk.service.download()
    desk.wait_for(UpdateState.READY)
    ranges = [headers.get("Range") for path, headers in desk.github.requests if "zip" in path]
    assert len([r for r in ranges if r]) >= 4


def test_download_gives_up_and_can_be_continued(desk):
    desk.publish(NEW)
    desk.github.cuts = [70_000, 0, 0]
    desk.start()
    desk.check()
    desk.service.download()
    status = desk.wait_for(UpdateState.FAILED)
    assert "interrupted" in status.error and status.release.version == NEW
    requests = len(desk.github.requests)
    desk.service.download()
    desk.wait_for(UpdateState.READY)
    assert "Range" in desk.github.requests[requests][1]


def test_archive_of_the_installed_version_is_removed(desk, monkeypatch):
    desk.publish(NEW)
    desk.start()
    desk.check()
    desk.service.download()
    desk.wait_for(UpdateState.READY)
    desk.stop()
    downloads = desk.tmp_path / "updates" / "downloads"
    assert len(list(downloads.iterdir())) == 1
    # The old version keeps it, also after another start.
    desk.start()
    desk.wait_for(UpdateState.READY)
    desk.stop()
    monkeypatch.setitem(globals(), "INSTALLED", NEW)
    desk.start()
    wait(lambda: not list(downloads.iterdir()))
    assert desk.status.state is UpdateState.IDLE


def test_cancelled_download(desk):
    desk.publish(NEW)
    desk.github.delay = 0.05
    desk.start()
    desk.check()
    desk.service.download()
    wait(lambda: desk.status.progress is not None and desk.status.progress.done > 20_000)
    desk.service.cancel()
    status = desk.wait_for(UpdateState.AVAILABLE)
    assert status.error is None and status.progress is None
    (part,) = (desk.tmp_path / "updates" / "downloads").iterdir()
    assert part.suffix == ".part" and part.stat().st_size > 0


def test_closing_during_a_download_is_quick(desk):
    desk.publish(NEW)
    desk.github.delay = 0.5
    desk.start()
    desk.check()
    desk.service.download()
    desk.wait_for(UpdateState.DOWNLOADING)
    started = time.monotonic()
    desk.service.stop()
    assert time.monotonic() - started < 2


def test_exchanged_archive_is_removed(desk):
    desk.publish(NEW)
    files = desk.github.files[f"v{NEW}"]
    (name,) = files
    files[name] = files[name][:-5] + b"evil!"
    desk.start()
    desk.check()
    desk.service.download()
    status = desk.wait_for(UpdateState.FAILED)
    assert status.is_untrusted and "authenticity" in status.error and status.checks == ()
    assert list((desk.tmp_path / "updates" / "downloads").iterdir()) == []


def test_automatic_download_never_installs(desk):
    desk.publish(NEW)
    desk.change(update_download=True)
    desk.start(first_check=0)
    desk.wait_for(UpdateState.READY)
    time.sleep(0.2)
    assert desk.status.state is UpdateState.READY
    # Older archives are not needed any more.
    desk.publish(NEWER)
    desk.check()
    status = desk.wait_for(UpdateState.READY)
    assert status.release.version == NEWER
    assert len(list((desk.tmp_path / "updates" / "downloads").iterdir())) == 1


def test_version_that_needs_another_updater(desk):
    desk.publish(NEW, updater="9.0.0")
    desk.start()
    desk.check()
    desk.service.download()
    assert desk.wait_for(UpdateState.FAILED).error == NEEDS_NEW_UPDATER


# --- Installing -----------------------------------------------------------------------------------


@pytest.fixture
def installed(desk, monkeypatch):
    """A folder with an old version, and a helper that only writes the journal."""
    directory = desk.tmp_path / "Hermit"
    install(directory, INSTALLED)
    desk.installation = Installation(directory)
    desk.publish(NEW)
    desk.helper = SimpleNamespace(states=[UpdateState.WAITING], error=None, calls=[], code=None)

    def start(installation, old, version, folder, archive, metadata, arguments):
        desk.helper.calls.append((old, version, archive, metadata, arguments))
        for state in desk.helper.states:
            installation.write(Journal(state, old, version, time.time(), error=desk.helper.error))
        return SimpleNamespace(poll=lambda: desk.helper.code)

    monkeypatch.setattr(update_service, "start_helper", start)
    monkeypatch.setattr(update_service.processes, "running_from", lambda _: [])
    desk.start()
    desk.check()
    desk.service.download()
    desk.wait_for(UpdateState.READY)
    return desk


def test_installation_is_handed_over(installed):
    installed.service.install()
    installed.wait_for(UpdateState.WAITING)
    ((old, version, archive, metadata, arguments),) = installed.helper.calls
    assert (old, version, arguments) == (INSTALLED, NEW, ("--debug",))
    assert archive.is_absolute() and archive.is_file()
    assert (metadata / "targets.json").is_file()


def test_problem_of_the_helper_is_shown_once(installed):
    installed.helper.states, installed.helper.error = [UpdateState.FAILED], "No space."
    installed.service.install()
    assert installed.wait_for(UpdateState.FAILED).error == "No space."
    assert installed.installation.journal.is_acknowledged
    installed.helper.states = [UpdateState.WAITING]
    installed.service.install()
    installed.wait_for(UpdateState.WAITING)


def test_helper_that_ends_without_a_result(installed):
    installed.helper.states, installed.helper.code = [], 1
    installed.service.install()
    assert "could not be prepared" in installed.wait_for(UpdateState.FAILED).error


def test_other_windows_of_the_same_copy(installed, monkeypatch):
    monkeypatch.setattr(update_service.processes, "running_from", lambda _: [5])
    installed.service.install()
    assert installed.wait_for(UpdateState.FAILED).error == OTHER_WINDOW
    # Its own Tor process is not one of them.
    monkeypatch.setattr(update_service.processes, "children_of_this_process", lambda: {5})
    installed.service.install()
    installed.wait_for(UpdateState.WAITING)


def test_helper_was_changed_or_removed(desk):
    directory = desk.tmp_path / "Hermit"
    install(directory, INSTALLED)
    updater = directory / package.UPDATER
    from hermit.updates.handover import start_helper

    folder = desk.tmp_path / "helper"
    for damage in (lambda: updater.write_bytes(b"other"), updater.unlink):
        damage()
        with pytest.raises(UpdateError, match="missing or was changed"):
            start_helper(
                Installation(directory), INSTALLED, NEW, folder, folder / "a", folder / "b", ()
            )


def test_source_code_is_not_replaced(desk):
    desk.publish(NEW)
    desk.start()
    assert not desk.service.can_install
    desk.check()
    desk.service.download()
    desk.wait_for(UpdateState.READY)
    desk.service.install()
    assert desk.wait_for(UpdateState.FAILED).error == FROM_SOURCE


# --- Which way is allowed -------------------------------------------------------------------------


def profile_of(mode, transport=Transport.DIRECT, connection=None):
    return NetworkProfile(
        id="1" * 32, display_name="N", mode=mode, transport=transport, connection=connection
    )


PUBLIC, PRIVATE, LOCAL = NetworkMode.PUBLIC, NetworkMode.PRIVATE, NetworkMode.LOCAL_ONLY


@pytest.mark.parametrize(
    ("mode", "transport", "consent", "obstacle"),
    [
        (PUBLIC, Transport.DIRECT, False, None),
        (PUBLIC, Transport.TOR, False, None),
        (PRIVATE, Transport.DIRECT, False, Obstacle.NEEDS_CONSENT),
        (PRIVATE, Transport.TOR, False, Obstacle.NEEDS_CONSENT),
        (PRIVATE, Transport.DIRECT, True, None),
        (PRIVATE, Transport.TOR, True, None),
        (LOCAL, Transport.DIRECT, False, Obstacle.LOCAL_ONLY),
        (LOCAL, Transport.DIRECT, True, Obstacle.LOCAL_ONLY),
    ],
)
def test_policy_matrix(mode, transport, consent, obstacle):
    policy = UpdatePolicy.for_profile(profile_of(mode, transport), consent=consent)
    assert (policy.transport, policy.obstacle) == (transport, obstacle)
    if obstacle is not None:
        with pytest.raises(BlockedError):
            policy.authorize()


@pytest.mark.parametrize("obstacle", [Obstacle.LOCAL_ONLY, Obstacle.NEEDS_CONSENT])
def test_nothing_leaves_a_network_without_permission(desk, obstacle):
    desk.publish(NEW)
    desk.permission = UpdatePolicy(Transport.DIRECT, obstacle)
    desk.start(first_check=0)
    desk.service.check_now()
    desk.service.download()
    time.sleep(0.3)
    assert desk.connections == [] and desk.github.requests == []
    assert desk.status.obstacle is obstacle


def test_withdrawn_permission_ends_a_download(desk):
    desk.publish(NEW)
    desk.github.delay = 0.05
    desk.start()
    desk.check()
    desk.service.download()
    wait(lambda: desk.status.progress is not None)
    desk.permission = UpdatePolicy(Transport.DIRECT, Obstacle.NEEDS_CONSENT)
    desk.service.settings_changed()
    wait(lambda: not desk.status.is_busy)
    requests = len(desk.github.requests)
    desk.service.download()
    time.sleep(0.2)
    assert len(desk.github.requests) == requests


def test_build_without_a_key_does_nothing(desk):
    desk.root = None
    desk.start(first_check=0)
    desk.service.check_now()
    time.sleep(0.2)
    assert desk.status.obstacle is Obstacle.NOT_SET_UP
    assert desk.connections == []


def test_direct_connector_checks_the_permission():
    connector = Connector(NetworkPolicy(allows_lan=True))
    for permission in (
        UpdatePolicy(Transport.DIRECT, Obstacle.NEEDS_CONSENT),
        UpdatePolicy(Transport.TOR),
    ):
        with pytest.raises(BlockedError):
            connector.open_for_updates("github.com", 443, permission, lambda: False)


# --- Tor ------------------------------------------------------------------------------------------


def test_everything_goes_through_tor(desk, tor):
    """The real chain: service, transport, connector, manager, SOCKS, TLS, server."""
    desk.publish(NEW)
    guard.activate(NetworkPolicy(Transport.TOR))  # Refuses every lookup of a name.
    connector = Connector(NetworkPolicy(Transport.TOR), tor)
    desk.permission = UpdatePolicy(Transport.TOR)
    desk.connect = lambda host, port, cancelled: connector.open_for_updates(
        host, port, desk.permission, cancelled
    )
    targets = json.dumps({f"localhost:{desk.github.port}": desk.github.port})
    (tor.runtime / "targets.json").write_text(targets, "utf-8")
    blocked = guard.blocked_operations()
    desk.start()
    desk.service.check_now()  # Tor does not run yet, so this waits.
    time.sleep(0.3)
    assert desk.github.requests == []
    tor.start()
    desk.wait_for(UpdateState.AVAILABLE, timeout=20)
    desk.service.download()
    desk.wait_for(UpdateState.READY)
    lines = (tor.runtime / "requests.txt").read_text("utf-8").splitlines()
    seen = [line.split() for line in lines]
    # The name went to Tor and not to the name server, on circuits that nobody else uses.
    assert {host for host, _ in seen} == {f"localhost:{desk.github.port}"}
    assert {user.partition(":")[0] for _, user in seen} == {"updates"}
    assert guard.blocked_operations() == blocked


def test_missing_tor_never_leads_to_a_direct_connection(desk, tor, monkeypatch):
    desk.publish(NEW)
    guard.activate(NetworkPolicy(Transport.TOR))  # Refuses every lookup of a name.
    connector = Connector(NetworkPolicy(Transport.TOR), tor)
    desk.permission = UpdatePolicy(Transport.TOR)
    direct = []
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: direct.append(a))
    desk.connect = lambda host, port, cancelled: connector.open_for_updates(
        host, port, desk.permission, cancelled
    )
    desk.start()
    desk.service.check_now()
    time.sleep(0.8)
    assert desk.status.state is UpdateState.CHECKING
    desk.service.cancel()
    desk.wait_for(UpdateState.IDLE)
    assert direct == [] and desk.github.requests == []


# --- The application ------------------------------------------------------------------------------


@pytest.fixture
def open_app(tmp_path):
    opened = []

    def open_app(source=None, prepare=lambda _: None):
        app = OfflineApplication(AppPaths.resolve(tmp_path / "profile"), source)
        opened.append(app)
        app.open()
        if app.needs_profile:
            app.create_profile("Secret name")
        prepare(app)
        app.start()
        return app

    yield open_app
    for app in opened:
        app.close()


def test_application_finds_a_version(desk, open_app, monkeypatch):
    desk.developer.publish("99.0.0", package_of("99.0.0"))
    desk.github.upload(desk.developer, "99.0.0")
    monkeypatch.setattr(
        "hermit.network.connector.socket.create_connection",
        lambda address, timeout: connect(*address, None),
    )
    events = []
    app = open_app(desk.github.source(desk.root), lambda app: app.events.subscribe(events.append))
    app.updates.check_now()
    wait(lambda: app.updates.status.state is UpdateState.AVAILABLE)
    assert any(isinstance(event, UpdateStatusChanged) for event in events)
    # Nothing in the requests belongs to the user.
    text = json.dumps(desk.github.requests).lower()
    address = app.profile.lxmf_address
    for secret in ("secret name", address, app.profile.identity_hash, "0.3.", "windows"):
        assert secret not in text.replace("windows-x64.zip", "")
    # The state is shared by all profiles and survives the end of the program.
    app.close()
    assert app.updates is None
    app = open_app(desk.github.source(desk.root))
    wait(lambda: app.updates.status.state is UpdateState.AVAILABLE)
    assert app.preferences.update_last_success > 0


def test_application_without_a_key_opens_no_connection(open_app, monkeypatch):
    opened = []
    monkeypatch.setattr("hermit.network.connector.socket.create_connection", opened.append)
    app = open_app()
    app.updates.check_now()
    time.sleep(0.2)
    assert app.updates.status.obstacle is Obstacle.NOT_SET_UP and opened == []


def test_private_network_needs_the_permission_of_the_user(desk, tmp_path, monkeypatch):
    opened = []

    def remember(address, timeout):
        opened.append(address)
        return connect(*address, None)

    monkeypatch.setattr("hermit.network.connector.socket.create_connection", remember)
    source = desk.github.source(desk.root)
    restarts = Restarts(AppPaths.resolve(tmp_path / "profile"), source)
    try:
        profiles = restarts.open().profiles
        team = profiles.create_private(
            name="Team",
            network_id="team-1",
            password=generate_password(),
            connection=ConnectionType.LAN,
            user_name="Me",
        )
        alone = profiles.create_local_only("Me")
        for profile, obstacle in ((team, Obstacle.NEEDS_CONSENT), (alone, Obstacle.LOCAL_ONLY)):
            restarts.open().profiles.select(profile.id)
            app = restarts.open()
            app.start()
            app.updates.check_now()
            time.sleep(0.2)
            assert app.updates.status.obstacle is obstacle and opened == []
            app.update_settings(updates_allowed=True)
            app.updates.settings_changed()
            app.updates.check_now()
            if profile is team:
                wait(lambda app=app: app.updates.status.last_success)
                assert opened
                opened.clear()
        time.sleep(0.2)
        assert opened == []  # Even with that value, a local network has no Internet.
    finally:
        restarts.close()
