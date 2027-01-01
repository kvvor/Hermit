"""A complete Hermit node that a test controls. It runs as a separate process.

    python agent.py DATA_DIR [--tcp PORT] [--window]

The test writes one JSON object per line: {"id": 1, "call": "messaging.send", "args": [...]}.
``call`` is a path below the application, or below the window if it starts with "window.". The
agent prints the results and every application event, also as JSON lines.
"""

import argparse
import dataclasses
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import RNS

sys.path.insert(0, str(Path(__file__).parents[1]))

import protection
from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.core.errors import HermitError, UpdateError
from hermit.models.network_profile import NetworkMode, Transport
from hermit.network import guard, heartbeat
from hermit.network.network_config import NetworkConfig
from hermit.network.private_interfaces import is_protected
from hermit.network.update_transport import UpdateTransport
from hermit.updates.source import UpdateSource

_output_lock = threading.Lock()


def write(**values: object) -> None:
    with _output_lock:
        print(json.dumps(plain(values)), flush=True)


def plain(value: object) -> object:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        names = [field.name for field in dataclasses.fields(value)]
        return {name: plain(getattr(value, name)) for name in names}
    if isinstance(value, dict):
        return {str(key): plain(entry) for key, entry in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [plain(entry) for entry in value]
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return repr(value)


class Inspection:
    """What a test wants to know about Reticulum itself. Commands begin with "test."."""

    app: HermitApplication

    @staticmethod
    def blocked_operations() -> int:
        return guard.blocked_operations()

    @staticmethod
    def connect(host: str, port: int) -> str:
        """Try to open a direct connection, as a forgotten piece of code would do it."""
        try:
            socket.create_connection((host, port), timeout=3).close()
        except OSError as exc:
            return type(exc).__name__
        return "connected"

    @staticmethod
    def reach_through_tor(host: str, port: int) -> str:
        """The connection test of the settings, for a name that Tor has to look up."""
        deadline = time.monotonic() + 60
        connection = Inspection.app.open_test_connection(
            host, port, Transport.TOR, lambda: time.monotonic() > deadline
        )
        connection.close()
        return "connected"

    @staticmethod
    def ask_github() -> int | str:
        """A real request of the update service, over the connection that the policy allows."""
        source = UpdateSource.load()
        transport = UpdateTransport(source, Inspection.app._open_update_connection)
        address = f"{source.api}/repos/{source.repository}/releases?per_page=1"
        try:
            with transport.get(address) as answer:
                return answer.status
        except UpdateError as exc:
            return exc.user_message

    @staticmethod
    def look_up(name: str) -> str:
        try:
            socket.getaddrinfo(name, 80)
        except OSError as exc:
            return type(exc).__name__
        return "found"

    @staticmethod
    def interfaces() -> list[dict]:
        return [
            {"kind": type(entry).__name__, "protected": is_protected(entry)}
            for entry in list(RNS.Transport.interfaces)
        ]


def execute(root: object, request: dict) -> None:
    """Run one command and print its result."""
    try:
        target = root
        if request["call"].startswith("test."):
            request["call"], target = request["call"].removeprefix("test."), Inspection
        for name in request["call"].split("."):
            target = getattr(target, name)
        if callable(target):
            target = target(*request.get("args", ()), **request.get("kwargs", {}))
        write(reply=request["id"], result=target)
    except HermitError as exc:
        write(reply=request["id"], error=type(exc).__name__, message=exc.user_message)
    except Exception as exc:  # noqa: BLE001 - reported to the test
        write(reply=request["id"], error=type(exc).__name__, message=repr(exc))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("--tcp", type=int, help="connect the public profile to this local port")
    parser.add_argument("--window", action="store_true", help="open the real main window")
    parser.add_argument("--saved", action="store_true", help="use the saved network settings")
    parser.add_argument("--quiet", type=float, help="ask a host that is silent for so many seconds")
    arguments = parser.parse_args()

    if arguments.quiet is not None:
        heartbeat.QUIET_SECONDS = heartbeat.ANSWER_SECONDS = arguments.quiet
    protection.install()
    app = HermitApplication(AppPaths.resolve(arguments.data_dir), log_to_file=True, debug=True)
    Inspection.app = app
    app.open()
    app.events.subscribe(lambda event: write(event=type(event).__name__, **plain(event)))
    is_public = app.network_profile.mode is NetworkMode.PUBLIC
    network = None
    if is_public and not arguments.saved:
        port = arguments.tcp
        network = NetworkConfig(False, port is not None, "127.0.0.1" if port else "", port or 0)
    app.start(network)
    write(
        event="Started",
        process_id=os.getpid(),
        address=app.profile.lxmf_address,
        profile=app.network_profile.id,
        status=app.network_status,
    )
    try:
        if arguments.window:
            run_window(app)
        else:
            for line in sys.stdin:
                execute(app, json.loads(line))
    finally:
        started = time.monotonic()
        app.close()
        write(event="Closed", seconds=round(time.monotonic() - started, 2))
    return 0


def run_window(app: HermitApplication) -> None:
    """Run the commands on the Qt thread, like the actions of a user."""
    from PySide6.QtCore import QObject, Qt, QThread, Signal
    from PySide6.QtWidgets import QApplication

    from hermit.ui import theme
    from hermit.ui.appearance import Appearance
    from hermit.ui.main_window import MainWindow

    qt = QApplication([])
    theme.apply_theme(qt)
    window = MainWindow(app, Appearance())
    window.show()
    window.activateWindow()

    class Commands(QObject):
        def run(self, line: str) -> None:
            request = json.loads(line)
            if request["call"].startswith("window."):
                request["call"] = request["call"].removeprefix("window.")
                execute(window, request)
            else:
                execute(app, request)

    class Reader(QThread):
        received = Signal(str)

        def run(self) -> None:
            for line in sys.stdin:
                self.received.emit(line)

    commands, reader = Commands(), Reader()
    reader.received.connect(commands.run, Qt.ConnectionType.QueuedConnection)
    reader.finished.connect(qt.quit)
    reader.start()
    qt.exec()
    window.close()
    reader.wait()


if __name__ == "__main__":
    sys.exit(main())
