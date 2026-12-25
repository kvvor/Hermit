"""Runs the complete program and switches the network in its window.

Started as a separate process by test_restart.py. The new process is not started, only the
command for it is printed, together with whether the profile was unlocked before.
"""

import json
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from hermit import main as program
from hermit.config.paths import AppPaths, ProfileLock
from hermit.core.errors import ProfileInUseError


def switch_network(profile_id: str) -> None:
    """Use the settings like a user as soon as the window is there."""
    for window in QApplication.topLevelWidgets():
        if getattr(window, "workspace", None) is not None and window.isVisible():
            window.open_settings()
            page = window.settings_dialog.network
            if profile_id == "public":
                page.choose(next(p for p in window._app.profiles.all() if p.is_original))
            else:
                page.choose(window._app.profiles.get(profile_id))
            page.switch_button.click()
            return
    QTimer.singleShot(50, lambda: switch_network(profile_id))


def main() -> int:
    data_dir, profile_id = sys.argv[1:]

    def start_again(arguments) -> None:
        lock = ProfileLock(AppPaths.resolve(data_dir).lock_file)
        try:
            lock.acquire()
            lock.release()
            unlocked = True
        except ProfileInUseError:
            unlocked = False
        print(json.dumps({"arguments": list(arguments), "unlocked": unlocked}), flush=True)

    program.start_again = start_again
    start = program.Startup.begin

    def begin(self) -> None:
        start(self)
        switch_network(profile_id)

    program.Startup.begin = begin
    return program.main(["--data-dir", data_dir])


if __name__ == "__main__":
    sys.exit(main())
