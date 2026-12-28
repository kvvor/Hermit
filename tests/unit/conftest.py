"""Fixtures for tests of single modules."""

import subprocess
import sys
from pathlib import Path

import pytest

import fake_tor
from hermit.network.tor import manager as manager_module
from hermit.network.tor.bundle import TorBundle, load_manifest
from hermit.network.tor.configuration import TorDirectories
from hermit.network.tor.manager import TorManager

SCRIPT = Path(fake_tor.__file__)


class Process(subprocess.Popen):
    """Runs the script in this process id, without the launcher of the virtual environment."""

    def __init__(self, command, **options) -> None:
        super().__init__([sys._base_executable, str(SCRIPT), *command[1:]], **options)


class Bundle(TorBundle):
    def verify(self) -> None: ...


@pytest.fixture
def tor(tmp_path, monkeypatch):
    monkeypatch.setattr(manager_module.subprocess, "Popen", Process)
    monkeypatch.setattr(manager_module, "RESTART_PAUSES", (0.05,))
    directories = TorDirectories(tmp_path / "tor")
    directories.create()
    (directories.runtime / "targets.json").write_text("{}", "utf-8")
    manager = TorManager(Bundle(tmp_path, load_manifest()), directories)
    manager.runtime = directories.runtime
    yield manager
    (directories.runtime / "hang").unlink(missing_ok=True)
    manager.stop()
    assert manager.process_id is None
