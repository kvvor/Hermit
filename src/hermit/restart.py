"""Starting Hermit again. Another network can only be used by a new process."""

import logging
import os
import subprocess
import sys
from collections.abc import Sequence

log = logging.getLogger(__name__)


def restart_command(arguments: Sequence[str]) -> list[str]:
    """Return the command that starts this installation of Hermit with the same options."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *arguments]
    return [sys.executable, "-m", "hermit", *arguments]


def start_again(arguments: Sequence[str]) -> None:
    """Start a new process. Call this only after the profile has been closed and unlocked."""
    environment = os.environ.copy()
    # Otherwise the new process would use the temporary files and settings of this one.
    environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    # The arguments never contain secrets. Passwords are only stored in the profile registry.
    subprocess.Popen(restart_command(arguments), env=environment, close_fds=True)
    log.info("Hermit starts again")
