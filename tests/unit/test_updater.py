"""The helper that replaces the version, and the start of Hermit after it.

The programs are small files, and ``FakeSystem`` pretends to start them. ``test_updater_process``
and the tests of the packaged application use real processes.
"""

import json
import os
import shutil
from dataclasses import replace

import pytest

from hermit.core.errors import UntrustedUpdateError, UpdateError
from hermit.models.update import UpdateState
from hermit.updater import installer as installer_module
from hermit.updater.installer import NOT_STARTED, STILL_RUNNING, Installer, Request
from hermit.updates import first_start, package
from hermit.updates.first_start import FirstStart, UpdateInProgressError
from hermit.updates.installation import Installation, Journal
from hermit.updates.metadata import SignedReleases
from hermit.utils.json_file import write_json
from update_tools import Developer, install, manifest_of, package_of, release_files

OLD, NEW, NEWER = "0.4.0-alpha.1", "0.4.0-alpha.2", "0.4.0"
ARGUMENTS = ("--data-dir", "D:\\data")


class FakeProcess:
    def __init__(self):
        self.code = None
        self.was_killed = False

    def poll(self):
        return self.code

    def kill(self):
        self.was_killed = True
        self.code = -1

    def wait(self, timeout=None):
        if self.code is None:
            self.kill()
        return self.code


class FakeSystem:
    """Windows, and the behaviour of the version that is started."""

    def __init__(self, directory, on_start=None):
        self.directory, self.on_start = directory, on_start or answer(None)
        self.running, self.polls_until_end = [4711], 3
        self.starts = []

    def running_from(self, directory):
        assert directory == self.directory
        if self.polls_until_end == 0:
            self.running = []
        self.polls_until_end -= 1
        return self.running

    def start(self, program, arguments, token):
        version = package.installed_version(self.directory)
        self.starts.append((program.name, version, arguments, token is not None))
        process = FakeProcess()
        if token is not None:
            self.on_start(Installation(self.directory), version, token, process)
        return process


def answer(error, *, token=None, version=None, ends=False):
    def on_start(installation, started, given, process):
        values = {"token": token or given, "version": version or started, "error": error}
        installation.confirmation.write_text(json.dumps(values), "utf-8")
        process.code = 1 if ends else None

    return on_start


def silent(code):
    def on_start(_installation, _version, _token, process):
        process.code = code

    return on_start


class Setup:
    def __init__(self, tmp_path):
        self.directory = tmp_path / "Мой Hermit (test)"
        self.directory.mkdir()
        self.tmp_path = tmp_path
        self.installation = Installation(self.directory)
        self.developer = Developer(tmp_path / "developer")
        self.metadata = tmp_path / "metadata"
        self.system = FakeSystem(self.directory)
        self.now = 0.0

    def publish(self, version, data=None, **options):
        self.developer.publish(version, data, **options)
        return self.developer.archives / f"Hermit-v{version}-Windows-x64.zip"

    @property
    def releases(self):
        return SignedReleases(self.metadata, self.developer.trusted_root)

    def run(self, version=NEW, archive=None):
        def fetch(url):
            file = self.developer.repository.directory / url.rpartition("/")[2]
            yield file.read_bytes()

        self.releases.refresh("https://localhost/", fetch)
        archive = archive or self.developer.archives / f"Hermit-v{version}-Windows-x64.zip"
        request = Request(self.directory, archive, self.metadata, version, 4711, ARGUMENTS)

        def pause(seconds):
            self.now += seconds

        installer = Installer(
            request, self.releases, self.system, clock=lambda: self.now, pause=pause
        )
        return installer.run()

    def version_is(self, version):
        """Everything of this version is there, and it is the one that starts."""
        manifest = package.read_manifest(self.directory, version)
        return (
            package.installed_version(self.directory) == version
            and package.differences(self.directory, manifest) == []
        )

    def names(self):
        return {entry.name for entry in self.directory.iterdir()}


@pytest.fixture
def setup(tmp_path):
    setup = Setup(tmp_path)
    install(setup.directory, OLD)
    return setup


# --- A normal update ------------------------------------------------------------------------------


def test_update(setup):
    (setup.directory / "my file.txt").write_text("mine")
    setup.publish(NEW)
    journal = setup.run()
    assert (journal.state, journal.old, journal.new) == (UpdateState.COMPLETED, OLD, NEW)
    assert setup.version_is(NEW)
    assert setup.system.starts == [("Hermit.exe", NEW, ARGUMENTS, True)]
    assert setup.installation.journal == journal
    # The previous version and all other files are still there.
    old = package.read_manifest(setup.directory, OLD)
    assert package.differences(setup.directory, old, f"app-{OLD}/") == []
    assert (setup.directory / "my file.txt").read_text() == "mine"
    assert not setup.installation.staged.exists()


def test_only_one_previous_version_is_kept(setup):
    setup.publish(NEW)
    setup.publish(NEWER)
    assert setup.run(NEW).state is UpdateState.COMPLETED
    setup.system.polls_until_end = 0
    assert setup.run(NEWER).state is UpdateState.COMPLETED
    assert setup.version_is(NEWER)
    assert sorted(package.present_versions(setup.directory)) == [NEWER, NEW]
    assert (setup.installation.kept_files(NEW) / "Hermit.exe").is_file()
    assert not list(setup.installation.kept_files(OLD).glob("*"))


def test_new_and_removed_documents(setup):
    files = release_files(NEW, extra={"LICENSE.txt": b"new"})
    del files["CHANGELOG.md"]
    setup.publish(NEW, package_of(NEW, files))
    assert setup.run().state is UpdateState.COMPLETED
    assert "LICENSE.txt" in setup.names()
    assert "CHANGELOG.md" not in setup.names()


def test_everything_is_prepared_while_hermit_is_open(setup):
    """Until Hermit closes, nothing outside of the working folder changes."""
    before = {name: (setup.directory / name).stat().st_mtime_ns for name in setup.names()}
    setup.publish(NEW)
    seen = []
    running_from = setup.system.running_from

    def look(directory):
        journal = setup.installation.journal
        staged = package.read_manifest(setup.installation.staged, NEW)
        seen.append((journal.state, package.differences(setup.installation.staged, staged)))
        assert {n: (setup.directory / n).stat().st_mtime_ns for n in before} == before
        return running_from(directory)

    setup.system.running_from = look
    setup.run()
    assert seen == [(UpdateState.WAITING, [])] * 4


# --- What is refused ------------------------------------------------------------------------------


def refused(setup, journal, text):
    assert journal.state is UpdateState.FAILED and text in journal.error
    assert not journal.was_started
    assert setup.version_is(OLD)
    assert setup.names() == {f"app-{OLD}", ".hermit-update", *manifest_names(OLD)}
    assert not setup.installation.staged.exists()
    assert setup.system.starts == []  # Hermit is still open and shows the problem.
    return True


def manifest_names(version):
    return manifest_of(version, release_files(version)).top_level


def test_exchanged_archive(setup):
    archive = setup.publish(NEW)
    archive.write_bytes(package_of(NEW, release_files(NEW, extra={"evil.exe": b"x"})))
    assert refused(setup, setup.run(), "could not verify the authenticity")


def test_unsigned_version(setup):
    setup.publish(NEW)
    archive = setup.tmp_path / "other.zip"
    archive.write_bytes(package_of("9.0.0"))
    assert refused(setup, setup.run("9.0.0", archive), "not signed")


def test_changed_metadata(setup, monkeypatch):
    setup.publish(NEW)
    load = SignedReleases.load

    def change_and_load(releases):
        file = setup.metadata / "targets.json"
        file.write_bytes(file.read_bytes().replace(b"installed_size", b"installed_Size"))
        return load(releases)

    monkeypatch.setattr(SignedReleases, "load", change_and_load)
    assert refused(setup, setup.run(), "could not verify")


@pytest.mark.parametrize("version", ["0.3.0", OLD])
def test_older_or_same_version(setup, version):
    setup.publish(version)
    journal = setup.run(version)
    assert refused(setup, journal, "not newer")


def test_version_that_needs_a_newer_updater(setup):
    setup.publish(NEW, updater="2.0.0")
    assert refused(setup, setup.run(), "cannot be installed automatically")


def test_full_disk(setup):
    setup.publish(NEW, installed_size=10**15)
    assert refused(setup, setup.run(), "not enough free space")


def test_signed_but_incomplete_archive(setup):
    files = release_files(NEW)
    del files["HermitUpdater.exe"]
    setup.publish(NEW, package_of(NEW, files))
    assert refused(setup, setup.run(), "structure")


def test_file_of_the_user_is_not_replaced(setup):
    setup.publish(NEW, package_of(NEW, release_files(NEW, extra={"notes.txt": b"theirs"})))
    (setup.directory / "notes.txt").write_text("mine")
    journal = setup.run()
    assert "notes.txt" in journal.error
    assert (setup.directory / "notes.txt").read_text() == "mine"
    assert setup.version_is(OLD)


def test_hermit_that_does_not_close(setup):
    setup.publish(NEW)
    setup.system.polls_until_end = -1
    assert refused(setup, setup.run(), STILL_RUNNING)


def test_hermit_starts_again_if_only_another_window_stays_open(setup):
    """The one that has asked is closed already, so nobody would tell the user."""
    setup.publish(NEW)
    setup.system.polls_until_end, setup.system.running = -1, [9]
    journal = setup.run()
    assert journal.error == STILL_RUNNING
    assert setup.system.starts == [("Hermit.exe", OLD, ARGUMENTS, False)]
    assert setup.version_is(OLD)


def test_two_helpers(setup):
    setup.publish(NEW)
    with setup.installation.locked(), pytest.raises(UpdateError, match="Another update"):
        setup.run()
    assert setup.version_is(OLD)


def test_folder_without_hermit(setup):
    setup.publish(NEW)
    (setup.directory / "Hermit.exe").unlink()
    before = setup.names()
    with pytest.raises(UpdateError, match="not complete"):
        setup.run()
    assert setup.names() - before <= {".hermit-update"}


# --- Back to the previous version -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("on_start", "text"),
    [
        (answer("The database could not be opened.", ends=True), "could not be opened"),
        (answer("A problem, but the program does not end."), "A problem"),
        (silent(3), NOT_STARTED),
        (silent(0), NOT_STARTED),
        (silent(None), NOT_STARTED),
        (answer(None, token="guessed", ends=True), NOT_STARTED),
        (answer(None, version=OLD, ends=True), NOT_STARTED),
    ],
)
def test_new_version_that_does_not_work(setup, on_start, text):
    files = release_files(NEW, extra={"NEW.txt": b"new"})
    setup.publish(NEW, package_of(NEW, files))
    setup.system.on_start = on_start
    journal = setup.run()
    assert (journal.state, journal.was_started) == (UpdateState.FAILED, True)
    assert text in journal.error
    assert setup.version_is(OLD)
    assert "NEW.txt" not in setup.names() and f"app-{NEW}" not in setup.names()
    assert setup.system.starts == [
        ("Hermit.exe", NEW, ARGUMENTS, True),
        ("Hermit.exe", OLD, ARGUMENTS, False),
    ]
    # The same version can be tried again.
    setup.system.on_start, setup.system.polls_until_end = answer(None), 0
    assert setup.run().state is UpdateState.COMPLETED
    assert setup.version_is(NEW)


@pytest.mark.parametrize("number", range(1, 6))
def test_every_step_can_fail(setup, monkeypatch, number):
    """Each replacement of a file or folder is refused once."""
    setup.publish(NEW)
    monkeypatch.setattr("hermit.updates.installation._RETRY_SECONDS", -1.0)
    real, calls = os.replace, []

    def refuse(source, target):
        # Only the new files. The way back has to work.
        if "staged" in str(source):
            calls.append(target)
            if len(calls) == number:
                raise PermissionError(13, "in use")
        real(source, target)

    monkeypatch.setattr("hermit.updates.installation.os.replace", refuse)
    monkeypatch.setattr("hermit.updates.installation.os.rename", refuse)
    journal = setup.run()
    assert len(calls) == number
    assert journal.state is UpdateState.FAILED and "Another program uses them" in journal.error
    assert setup.version_is(OLD)
    assert f"app-{NEW}" not in setup.names()


def test_file_in_use_for_a_moment(setup, monkeypatch):
    setup.publish(NEW)
    real, calls = os.replace, []

    def refuse(source, target):
        if "staged" in str(source):
            calls.append(target)
            if len(calls) in (2, 3):
                raise PermissionError(13, "in use")
        real(source, target)

    monkeypatch.setattr("hermit.updates.installation.os.replace", refuse)
    assert setup.run().state is UpdateState.COMPLETED


# --- Interruptions --------------------------------------------------------------------------------


class PowerCut(BaseException):
    """Nothing after this runs, not even the handling of errors."""


def interrupt(setup, monkeypatch, number):
    """Switch the computer off at one of the operations that change something."""
    calls = []

    def cut(function):
        def run(*arguments, **options):
            calls.append(function.__name__)
            if len(calls) == number:
                raise PowerCut
            return function(*arguments, **options)

        return run

    with monkeypatch.context() as patch:
        patch.setattr("hermit.updates.installation.os.replace", cut(os.replace))
        patch.setattr("hermit.updates.installation.os.rename", cut(os.rename))
        patch.setattr("hermit.updates.installation.shutil.copy2", cut(shutil.copy2))
        patch.setattr("hermit.updates.installation.write_json", cut(write_json))
        try:
            setup.run()
        except PowerCut:
            return True
    return False


def test_interruption_at_every_step(tmp_path, monkeypatch):
    """After a power cut, some version always starts, and it repairs the rest."""
    number, results = 0, []
    while True:
        number += 1
        folder = tmp_path / str(number)
        folder.mkdir()
        setup = Setup(folder)
        install(setup.directory, OLD)
        setup.publish(NEW)
        if not interrupt(setup, monkeypatch, number):
            break
        version = package.installed_version(setup.directory)
        manifest = package.read_manifest(setup.directory, version)
        assert package.differences(setup.directory, manifest, f"{manifest.contents}/") == []

        monkeypatch.setattr(first_start, "__version__", version)
        start = FirstStart.begin(setup.installation)
        start.succeeded()
        journal = setup.installation.journal
        if journal is not None:
            assert journal.is_finished
            assert (journal.state is UpdateState.COMPLETED) == (version == NEW)
        assert setup.version_is(version)
        results.append(version)
        # And the next update works as always.
        if version == OLD:
            setup.system.polls_until_end = 0
            assert setup.run().state is UpdateState.COMPLETED
            assert setup.version_is(NEW)
    assert {OLD, NEW} == set(results) and results == sorted(results)
    assert len(results) > 12


# --- The start of Hermit --------------------------------------------------------------------------


@pytest.fixture
def journal():
    return Journal(UpdateState.HEALTH_CHECK, OLD, NEW, 1000.0, ARGUMENTS, was_started=True)


def test_start_without_update(setup):
    start = FirstStart.begin(setup.installation)
    assert not start.is_watched and start.journal is None and start.went_back_at is None
    start.succeeded()
    start.failed("x")
    assert setup.names() == {f"app-{OLD}", *manifest_names(OLD)}


def test_answer_to_the_helper(setup, journal, monkeypatch):
    setup.installation.write(journal)
    monkeypatch.setattr(first_start, "__version__", NEW)
    for error in (None, "It does not work."):
        monkeypatch.setenv(first_start.TOKEN, "secret")
        start = FirstStart.begin(setup.installation)
        assert start.is_watched
        assert first_start.TOKEN not in os.environ  # Tor and others do not get it.
        start.failed(error) if error else start.succeeded()
        assert not start.is_watched
        file = setup.installation.confirmation
        assert installer_module.read_confirmation(file, "secret", NEW) == (error or "")
        assert installer_module.read_confirmation(file, "other", NEW) is None
        assert installer_module.read_confirmation(file, "secret", OLD) is None


def test_start_while_the_helper_works(setup, journal):
    setup.installation.write(replace(journal, state=UpdateState.INSTALLING))
    with setup.installation.locked(), pytest.raises(UpdateInProgressError):
        FirstStart.begin(setup.installation)


def test_old_version_knows_that_it_was_restored(setup, journal):
    setup.installation.write(replace(journal, state=UpdateState.FAILED, error="x"))
    start = FirstStart.begin(setup.installation)
    assert start.went_back_at == 1000.0
    assert not start.journal.is_acknowledged
    start.acknowledge()
    assert FirstStart.begin(setup.installation).journal.is_acknowledged


@pytest.mark.parametrize("content", ["", "{", "[]", '{"schema_version": 7}', '{"state": "x"}'])
def test_unreadable_journal_does_not_prevent_the_start(setup, content):
    setup.installation.work.mkdir()
    (setup.installation.work / "journal.json").write_text(content, "utf-8")
    assert FirstStart.begin(setup.installation).journal is None


def test_folder_that_cannot_be_changed(setup, monkeypatch):
    def refuse(*_):
        raise PermissionError(13, "Access is denied")

    setup.installation.check_writable()
    assert not list(setup.installation.work.iterdir())
    monkeypatch.setattr("pathlib.Path.write_bytes", refuse)
    with pytest.raises(UpdateError, match="cannot change") as caught:
        setup.installation.check_writable()
    assert not isinstance(caught.value, UntrustedUpdateError)
