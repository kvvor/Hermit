"""Start of the desktop application."""

import argparse
import multiprocessing
import signal
import sys
import threading
from collections.abc import Sequence
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from hermit import APP_NAME, DISPLAY_VERSION, resources
from hermit.config.paths import AppPaths, ProfileLock
from hermit.config.start_preferences import read_preferences
from hermit.core.errors import HermitError
from hermit.models.network_profile import PUBLIC_PROFILE_ID
from hermit.restart import start_again
from hermit.ui import strings, theme
from hermit.ui.startup import Startup
from hermit.utils.logging_config import install_exception_hooks

# Do not import anything here that loads Reticulum. The start animation has to appear first.
if TYPE_CHECKING:
    from hermit.ui.main_window import MainWindow


#: Exit code of the event loop if the user has chosen the public profile after an error.
_OPEN_PUBLIC_PROFILE = 3
_UPDATE_MESSAGE_MS = 5000


def parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="hermit", description="Decentralized messenger")
    parser.add_argument(
        "--data-dir", metavar="PATH", help="use another data directory (a separate profile)"
    )
    parser.add_argument("--debug", action="store_true", help="write detailed log files")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {DISPLAY_VERSION}")
    return parser.parse_args(argv)


def keep_interface_responsive() -> None:
    """Let the Qt thread run promptly while the proof of work of a new address is computed.

    That calculation runs in Python on another thread. By default a waiting thread gets the
    interpreter only after 5 ms, and building a dialog waits for it hundreds of times. Opening
    the settings took up to 3 seconds. The calculation is not measurably slower with 0.5 ms.
    """
    sys.setswitchinterval(0.0005)


def main(argv: Sequence[str] | None = None) -> int:
    multiprocessing.freeze_support()
    arguments = parse_arguments(argv)
    keep_interface_responsive()
    qt = QApplication(sys.argv[:1])
    qt.setApplicationName(APP_NAME)
    qt.setApplicationVersion(DISPLAY_VERSION)
    _set_windows_app_id()
    qt.setWindowIcon(QIcon(str(resources.APP_ICON)))
    theme.apply_theme(qt)
    install_exception_hooks()

    paths = AppPaths.resolve(arguments.data_dir)
    startup = Startup(paths, read_preferences(paths), debug=arguments.debug)
    startup.window_created.connect(_report_unexpected_errors)
    startup.failed.connect(_show_start_error)
    startup.is_updating.connect(_show_running_update)
    _allow_ctrl_c(qt)
    try:
        startup.begin()
        exit_code = qt.exec()
    finally:
        startup.close()
    # Now the profile is closed and unlocked.
    if exit_code == _OPEN_PUBLIC_PROFILE:
        _select_public_profile(paths)
    elif not startup.restart_requested:
        return exit_code
    start_again(sys.argv[1:] if argv is None else argv)
    return 0


def _show_start_error(message: str, has_choice: bool) -> None:
    """Explain why Hermit cannot start, then end with exit code 1.

    The user may open the public profile if another one failed. This is never automatic, because
    somebody who chose a private network does not expect to be connected to the public one.
    """
    from hermit.ui.dialogs import ask_after_error, show_error

    QApplication.setQuitOnLastWindowClosed(False)  # It would end with exit code 0.
    if not has_choice:
        show_error(None, strings.CANNOT_START, message)
    elif ask_after_error(
        strings.CANNOT_START, message, strings.OPEN_PUBLIC_QUESTION, strings.OPEN_PUBLIC_PROFILE
    ):
        QApplication.exit(_OPEN_PUBLIC_PROFILE)
        return
    QApplication.exit(1)


def _show_running_update(message: str) -> None:
    """Say that Hermit starts by itself, then end.

    The helper waits for the end of this process, so the message disappears without a click.
    """
    from hermit.ui.dialogs import show_for_a_moment

    QApplication.setQuitOnLastWindowClosed(False)
    show_for_a_moment(strings.UPDATE_RUNNING_TITLE, message, _UPDATE_MESSAGE_MS)
    QApplication.exit(0)


def _select_public_profile(paths: AppPaths) -> None:
    from hermit.core.profile_service import ProfileService

    lock = ProfileLock(paths.lock_file)
    lock.acquire()
    try:
        profiles = ProfileService(paths)
        try:
            profiles.select(PUBLIC_PROFILE_ID)
        finally:
            profiles.close()
    finally:
        lock.release()


def _report_unexpected_errors(window: "MainWindow") -> None:
    """Tell the user about exceptions in event handlers. The details go to the log."""
    previous = sys.excepthook

    def hook(exc_type, exc, traceback) -> None:
        previous(exc_type, exc, traceback)
        if threading.current_thread() is threading.main_thread():
            known = isinstance(exc, HermitError)
            window.show_problem(exc.user_message if known else strings.UNEXPECTED_ERROR)

    sys.excepthook = hook


def _allow_ctrl_c(qt: QApplication) -> None:
    """Close cleanly on Ctrl+C when started from a console."""
    if sys.stdin is None or not sys.stdin.isatty():
        return
    signal.signal(signal.SIGINT, lambda *_: qt.quit())
    # Python only handles signals while Python code runs.
    QTimer(qt, interval=500, timeout=lambda: None).start()


def _set_windows_app_id() -> None:
    """Show the Hermit icon in the taskbar instead of the one of python.exe."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Hermit.Messenger")


if __name__ == "__main__":
    sys.exit(main())
