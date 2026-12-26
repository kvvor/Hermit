"""Start the built Hermit.exe and check that it really works.

    python tools/smoke_test.py dist/Hermit/Hermit.exe [--screenshots DIRECTORY]

The test uses temporary profiles without any network interface, so it neither sends anything
nor triggers a firewall question. The window is visible for a few seconds. The temporary
profiles are not deleted. Their folder is printed at the end.
"""

import argparse
import ctypes
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

from PySide6.QtGui import QGuiApplication

from hermit import APP_NAME
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.core.network_policy import NetworkPolicy
from hermit.ui.strings import STARTING

WM_CLOSE = 0x0010
CONTACT = "11" * 16
user32 = ctypes.windll.user32


def window_of(process_id: int, expected_title: str = APP_NAME) -> int | None:
    """Return a visible window of a process, by default the main window."""
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(handle: int, _parameter: int) -> bool:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == process_id and user32.IsWindowVisible(handle):
            title = ctypes.create_unicode_buffer(64)
            user32.GetWindowTextW(handle, title, 64)
            if title.value == expected_title:
                found.append(handle)
        return True

    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def wait_for(condition, seconds: float, what: str):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = condition()
        if result:
            return result
        time.sleep(0.1)
    raise SystemExit(f"FAILED: {what}")


def run(
    executable: Path,
    data: Path,
    expected_log: str | None,
    screenshot: Path | None,
    animated: bool = True,
) -> None:
    """Start the program, wait until it is ready, and close it like a user would."""
    started = time.monotonic()
    process = subprocess.Popen([str(executable), "--data-dir", str(data)])
    try:
        if animated:
            wait_for(lambda: window_of(process.pid, STARTING), 40, "the start animation is missing")
            print(f"  start animation after {time.monotonic() - started:.1f} s")
        window = wait_for(lambda: window_of(process.pid), 40, "the window did not open")
        print(f"  window after {time.monotonic() - started:.1f} s")
        log = AppPaths(data).log_file
        if expected_log:
            wait_for(
                lambda: log.exists() and expected_log in log.read_text("utf-8"),
                30,
                f"'{expected_log}' is missing in the log",
            )
        time.sleep(1.5)  # Let the fade or the start effect finish.
        if window_of(process.pid, STARTING):
            raise SystemExit("FAILED: the start animation did not close")
        if process.poll() is not None:
            raise SystemExit(f"FAILED: the program ended with code {process.returncode}")
        if screenshot:
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            QGuiApplication.primaryScreen().grabWindow(window).save(str(screenshot))
        user32.PostMessageW(window, WM_CLOSE, 0, 0)
        if process.wait(30) != 0:
            raise SystemExit(f"FAILED: exit code {process.returncode}")
    finally:
        if process.poll() is None:
            process.kill()
    if log.exists():
        text = log.read_text("utf-8")
        if "Traceback" in text or "CRITICAL" in text:
            raise SystemExit(f"FAILED: errors in the log\n{text}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("executable", type=Path)
    parser.add_argument("--screenshots", type=Path, help="save pictures of the windows here")
    arguments = parser.parse_args()
    executable = arguments.executable.resolve()
    pictures = arguments.screenshots
    application = QGuiApplication([])

    directory = tempfile.mkdtemp(prefix="hermit-smoke-")
    print("First launch")
    fresh = Path(directory) / "fresh"
    run(executable, fresh, None, pictures and pictures / "first_launch.png")
    if AppPaths(fresh).identity_file.exists():
        raise SystemExit("FAILED: an identity was created without the user")

    print("Existing profile")
    paths = AppPaths(Path(directory) / "profile")
    app = HermitApplication(paths)
    app.open()
    address = app.create_profile("Smoke test").lxmf_address
    app.update_settings(lan_enabled=False)
    app._start_services(NetworkPolicy.for_profile(app.network_profile))
    app.contacts.add("Алиса", CONTACT)
    app.messaging.send(CONTACT, "Привет 🌲")
    app.close()
    for number in (1, 2):
        picture = pictures and pictures / f"profile_{number}.png"
        run(executable, paths.root, "LXMF 1.3.2 started", picture, animated=number == 1)
        app = HermitApplication(paths)
        app.open()
        app.update_preferences(startup_animation=False)
        app.close()

    app = HermitApplication(paths)
    app.open()
    app._start_services(NetworkPolicy.for_profile(app.network_profile))
    try:
        stored = [message.content for message in app.messaging.history(CONTACT, 10)]
        if app.profile.lxmf_address != address or stored != ["Привет 🌲"]:
            raise SystemExit("FAILED: the profile has changed after the restart")
    finally:
        app.close()
    del application
    print(f"The temporary data of this test are in {directory}")
    print("OK: start, resources, network stack, shutdown and persistence work")


if __name__ == "__main__":
    sys.exit(main())
