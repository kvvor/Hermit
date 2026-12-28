"""The command line of HermitUpdater.exe, and its parts that use real processes."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hermit.core.errors import UpdateError
from hermit.models.update import UpdateState
from hermit.updater import main as program
from hermit.updates import handover, package, processes
from hermit.updates.first_start import TOKEN
from hermit.updates.installation import Installation, Journal
from hermit.updates.source import UpdateSource
from update_tools import REPOSITORY, Developer, install, package_of, release_files

OLD, NEW = "0.4.0-alpha.1", "0.4.0-alpha.2"
WINDOWS = pytest.mark.skipif(sys.platform != "win32", reason="only for Windows")


@pytest.fixture
def directory(tmp_path):
    folder = tmp_path / "Hermit"
    folder.mkdir()
    install(folder, OLD)
    return folder


@pytest.fixture
def request_file(tmp_path, directory):
    values = {
        "directory": str(directory),
        "package": str(tmp_path / "update.zip"),
        "metadata": str(tmp_path / "metadata"),
        "version": NEW,
        "process_id": 1,
        "arguments": ["--data-dir", "D:\\Мои данные", "--debug"],
    }

    def write(**changes):
        file = tmp_path / "request.json"
        file.write_text(json.dumps(values | changes), "utf-8")
        return file

    return write


def source_with(root):
    return UpdateSource(REPOSITORY, "https://x", "https://x", frozenset(), root)


# --- The request ----------------------------------------------------------------------------------


def test_request_of_hermit_is_understood(request_file, directory):
    request = program.read_request(request_file())
    assert request.directory == directory and request.version == NEW
    assert request.arguments == ("--data-dir", "D:\\Мои данные", "--debug")


@pytest.mark.parametrize(
    "changes",
    [
        {"directory": "Hermit"},
        {"package": "..\\update.zip"},
        {"process_id": "a"},
        {"arguments": ["--run", "calc.exe"]},
        {"arguments": ["calc.exe"]},
        {"arguments": None},
    ],
)
def test_other_requests_are_refused(request_file, changes, capsys):
    with pytest.raises(UpdateError):
        program.read_request(request_file(**changes))
    assert program.main(["--install", str(request_file(**changes))]) == 2


def test_only_folders_with_hermit_are_changed(request_file, tmp_path):
    other = tmp_path / "Documents"
    other.mkdir()
    (other / "letter.txt").write_text("x")
    assert program.main(["--install", str(request_file(directory=str(other)))]) == 2
    assert [file.name for file in other.iterdir()] == ["letter.txt"]


def test_updater_without_a_trusted_key_does_nothing(request_file, directory, monkeypatch):
    monkeypatch.setattr(program.UpdateSource, "load", lambda: source_with(None))
    before = sorted(directory.rglob("*"))
    assert program.main(["--install", str(request_file())]) == 2
    assert sorted(directory.rglob("*")) == before


# --- Started by the user --------------------------------------------------------------------------


@pytest.fixture
def user(monkeypatch, directory):
    """Sees the messages, and answers them."""

    class User:
        messages, answer, started = [], True, []

    monkeypatch.setattr(User, "messages", [])
    monkeypatch.setattr(User, "started", [])
    monkeypatch.setattr(program, "tell", User.messages.append)
    monkeypatch.setattr(program, "ask", lambda text: User.messages.append(text) or User.answer)
    monkeypatch.setattr(program, "_message_box", lambda text, _style: User.messages.append(text))
    monkeypatch.setattr(program.processes, "running_from", lambda _directory: [])
    monkeypatch.setattr(
        program.WindowsSystem, "start", lambda *arguments: User.started.append(arguments)
    )
    monkeypatch.setattr(program.sys, "executable", str(directory / package.UPDATER))
    return User


def test_nothing_to_repair(user, directory):
    assert program.main([]) == 0
    assert user.messages == [program.NOTHING_TO_DO] and user.started == []


@pytest.mark.parametrize("state", [UpdateState.INSTALLING, UpdateState.HEALTH_CHECK])
def test_interrupted_update_is_undone(user, directory, state):
    installation = Installation(directory)
    before = {file: file.read_bytes() for file in directory.rglob("*") if file.is_file()}
    installation.write(Journal(state, OLD, NEW, time.time(), ("--debug",)))
    install(installation.staged, NEW)
    installation.activate(
        package.read_manifest(directory, OLD), package.read_manifest(installation.staged, NEW)
    )
    assert package.installed_version(directory) == NEW
    assert program.main([]) == 0
    assert {file: file.read_bytes() for file in before} == before
    assert package.present_versions(directory) == [OLD]
    assert installation.journal.state is UpdateState.FAILED
    assert user.started == [(directory / "Hermit.exe", ("--debug",), None)]
    assert len(user.messages) == (1 if state is UpdateState.HEALTH_CHECK else 0)


def test_user_can_keep_the_new_version(user, directory):
    user.answer = False
    installation = Installation(directory)
    installation.write(Journal(UpdateState.HEALTH_CHECK, OLD, NEW, time.time()))
    assert program.main([]) == 0
    assert installation.journal.state is UpdateState.HEALTH_CHECK and user.started == []


def test_hermit_has_to_be_closed_first(user, directory, monkeypatch):
    monkeypatch.setattr(program.processes, "running_from", lambda _directory: [4711])
    installation = Installation(directory)
    installation.write(Journal(UpdateState.INSTALLING, OLD, NEW, time.time()))
    assert program.main([]) == 2
    assert "Close all windows" in user.messages[0]
    assert installation.journal.state is UpdateState.INSTALLING


# --- Real processes -------------------------------------------------------------------------------


@WINDOWS
def test_programs_of_a_folder_are_found(tmp_path):
    folder, other = tmp_path / "Hermit", tmp_path / "Hermit-old"
    for place in (folder, other):
        place.mkdir()
        # A program of Windows that waits, under another name.
        (place / "Hermit.exe").write_bytes(
            (Path(os.environ["SYSTEMROOT"]) / "System32" / "waitfor.exe").read_bytes()
        )
    assert processes.running_from(folder) == []
    started = [
        subprocess.Popen(
            [place / "Hermit.exe", "/T", "30", f"HermitTest{os.getpid()}{number}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for number, place in enumerate((folder, other))
    ]
    try:
        assert processes.running_from(folder) == [started[0].pid]
        assert set(processes.children_of_this_process()) >= {process.pid for process in started}
    finally:
        for process in started:
            process.kill()
            process.wait()
    assert processes.running_from(folder) == []


@WINDOWS
def test_programs_are_started_with_a_clean_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("_PYI_ARCHIVE_FILE", "old")
    result = tmp_path / "result.json"
    script = tmp_path / "script.py"
    script.write_text(
        "import json, os, sys\n"
        "json.dump([dict(os.environ), sys.argv[1:], os.getcwd()], open(sys.argv[1], 'w'))\n"
    )
    process = program.WindowsSystem.start(Path(sys.executable), (str(script), str(result)), "token")
    assert process.wait(30) == 0
    environment, _, folder = json.loads(result.read_text())
    assert environment[TOKEN] == "token" and "_PYI_ARCHIVE_FILE" not in environment
    assert Path(folder) == Path(sys.executable).parent


@WINDOWS
def test_changed_helper_is_not_started(directory, tmp_path):
    (directory / package.UPDATER).write_bytes(b"something else")
    with pytest.raises(UpdateError, match="missing or was changed"):
        handover.start_helper(
            Installation(directory), OLD, NEW, tmp_path / "helper", tmp_path, tmp_path, []
        )


#: Starts the helper like HermitUpdater.exe, but from the source code and with another key.
_HELPER = """
import dataclasses, sys
from pathlib import Path
from hermit.updater import main as program
from hermit.updates.source import UpdateSource
official = UpdateSource.load()
root = Path(sys.argv[1]).read_bytes()
UpdateSource.load = lambda: dataclasses.replace(official, root=root)
sys.exit(program.main(sys.argv[2:]))
"""


@WINDOWS
@pytest.mark.parametrize("works", [True, False])
def test_helper_as_a_process(tmp_path, directory, request_file, works):
    """The whole installation in a real process. The programs of the versions are not Hermit:

    the old one is not running, and the new one ends at once, because it is no program. Windows
    refuses to start it, which has to lead back to the old version as well.
    """
    developer = Developer(tmp_path / "developer")
    files = release_files(NEW)
    data = package_of(NEW, files)
    (tmp_path / "update.zip").write_bytes(developer.publish(NEW, data))
    metadata = tmp_path / "metadata"
    from hermit.updates.metadata import SignedReleases

    known = developer.metadata()
    SignedReleases(metadata, developer.trusted_root).refresh(
        "https://localhost/", lambda url: _read(known, url)
    )
    root = tmp_path / "root.json"
    root.write_bytes(developer.trusted_root)
    if not works:
        (tmp_path / "update.zip").write_bytes(data + b"\0")
    before = package.digest_of(directory / "Hermit.exe")
    result = subprocess.run(
        [sys.executable, "-c", _HELPER, root, "--install", request_file()],
        timeout=60,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    installation = Installation(directory)
    assert package.digest_of(directory / "Hermit.exe") == before
    assert package.installed_version(directory) == OLD
    assert package.present_versions(directory) == [OLD]
    assert installation.journal.state is UpdateState.FAILED
    log = (installation.work / "updater.log").read_text("utf-8")
    assert ("health_check" in log) is works


def _read(files, url):
    name = url.rpartition("/")[2]
    if name not in files:
        raise FileNotFoundError(name)
    yield files[name]


def test_helper_has_no_part_of_the_messenger_and_no_network():
    script = (
        "import sys, hermit.updater.main\n"
        "from hermit.updates.metadata import SignedReleases\n"
        "print(*sorted(sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True, timeout=60
    )
    loaded = set(result.stdout.split())
    unwanted = {"PySide6", "RNS", "LXMF", "python_socks", "hermit.network", "hermit.ui"}
    assert not unwanted & loaded
    core = {name for name in loaded if name.startswith("hermit.core.")}
    assert core == {"hermit.core.errors", "hermit.core.release_version"}
