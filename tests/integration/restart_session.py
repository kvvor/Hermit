"""Runs the complete program and switches the network in its window.

Started as a separate process by test_restart.py. The new process is not started, only the
command for it is printed, together with whether the profile was unlocked before.
"""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, qInstallMessageHandler
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).parents[1]))

import protection
from hermit import main as program
from hermit.config.paths import AppPaths, ProfileLock
from hermit.core.errors import ProfileInUseError


def report_qt_message(_kind, _context, text: str) -> None:
    """The platform without a screen says what it cannot do. Anything else is unexpected in the
    output of the program, and lets the test fail."""
    if not text.startswith("This plugin does not support"):
        print(text, file=sys.stderr)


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
    protection.install()
    if sys.platform != "win32":  # Windows gets the messages of Qt in another way.
        qInstallMessageHandler(report_qt_message)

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
