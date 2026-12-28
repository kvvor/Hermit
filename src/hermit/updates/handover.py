"""Starts the helper. It works on a copy, because it will also replace itself."""

import json
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from hermit.core.errors import UpdateError
from hermit.updates import package
from hermit.updates.installation import Installation
from hermit.updates.package import UPDATER

log = logging.getLogger(__name__)

NO_HELPER = (
    "The program that installs updates is missing or was changed. A virus scanner may have "
    "removed it. Download the new version from GitHub and unpack it."
)


def start_helper(
    installation: Installation,
    installed: str,
    version: str,
    directory: Path,
    archive: Path,
    metadata: Path,
    arguments: Sequence[str],
) -> subprocess.Popen[bytes]:
    """Let the helper prepare the installation of ``archive``. Hermit continues to run.

    ``directory`` belongs to Hermit and is not inside of the installation.
    """
    files = package.read_manifest(installation.directory, installed).files
    source, copy = installation.directory / UPDATER, directory / UPDATER
    try:
        directory.mkdir(parents=True, exist_ok=True)
        if package.digest_of(source) != files[UPDATER].sha256:
            raise UpdateError(NO_HELPER)
        shutil.copyfile(source, copy)
        request = directory / "request.json"
        values = {
            "directory": str(installation.directory),
            "package": str(archive),
            "metadata": str(metadata),
            "version": version,
            "process_id": os.getpid(),
            "arguments": list(arguments),
        }
        request.write_text(json.dumps(values), "utf-8")
        return subprocess.Popen(
            [copy, "--install", request],
            cwd=directory,
            env=clean_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=subprocess.DETACHED_PROCESS if sys.platform == "win32" else 0,
        )
    except OSError as exc:
        log.error("The helper could not be started: %s", exc.strerror)
        raise UpdateError(NO_HELPER) from exc


def clean_environment() -> dict[str, str]:
    """The environment for another program made with PyInstaller."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("_PYI")}
    environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return environment
