"""Processes for tests with real Reticulum and LXMF. Nothing here is a test double."""

import contextlib
import itertools
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from hermit.config.paths import AppPaths
from hermit.core.identity_service import IdentityStore
from hermit.storage.database import Database
from hermit.storage.repositories import SettingsRepository

HERE = Path(__file__).parent
PROBE = HERE.parents[1] / "tools" / "network_probe.py"
ENVIRONMENT = os.environ | {"PYTHONIOENCODING": "utf-8", "QT_QPA_PLATFORM": "offscreen"}


class Program:
    """A running process. Its output goes to a file, because a full pipe would block it."""

    def __init__(self, *arguments: object) -> None:
        self._output = tempfile.TemporaryFile()  # noqa: SIM115 - closed in finish()
        self._process = subprocess.Popen(
            [sys.executable, *map(str, arguments)],
            stdout=self._output,
            stderr=subprocess.STDOUT,
            env=ENVIRONMENT,
        )

    @property
    def returncode(self) -> int | None:
        return self._process.returncode

    def stop(self) -> None:
        self._process.kill()
        self._process.wait()
        self._output.close()

    def finish(self, timeout: float = 60) -> list[dict]:
        """Wait for the end of the process and return the JSON lines it has printed."""
        try:
            self._process.wait(timeout)
            self._output.seek(0)
            output = self._output.read().decode("utf-8")
        finally:
            self.stop()
        try:
            return [json.loads(line) for line in output.splitlines()]
        except json.JSONDecodeError:
            pytest.fail(f"Unexpected output:\n{output}")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Hub:
    """A Reticulum transport node that the test can stop and start again."""

    def __init__(self, directory: Path) -> None:
        self.directory, self.port = directory, free_port()
        self.start()

    def start(self) -> None:
        self._program = Program(HERE / "reticulum_hub.py", self.directory, self.port)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
                return
            time.sleep(0.05)
        pytest.fail("The hub did not start")

    def stop(self) -> None:
        self._program.stop()


class Relay:
    """Passes a TCP connection on. The test can end it, as a restarted router or Tor does, or let
    it die without a word, as a computer that was switched off."""

    def __init__(self, target: int) -> None:
        self._target = target
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        self._sockets: list[socket.socket] = []
        self._dead: set[socket.socket] = set()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):  # until it is closed
            while True:
                visitor = self._server.accept()[0]
                try:
                    host = socket.create_connection(("127.0.0.1", self._target), timeout=5)
                except OSError:
                    visitor.close()
                    continue
                host.settimeout(None)
                self._sockets += [visitor, host]
                for ends in ((visitor, host), (host, visitor)):
                    threading.Thread(target=self._pass_on, args=ends, daemon=True).start()

    def _pass_on(self, source: socket.socket, target: socket.socket) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                if source not in self._dead:
                    target.sendall(data)
        for end in (source, target):
            with contextlib.suppress(OSError):
                end.shutdown(socket.SHUT_RDWR)

    def freeze(self) -> None:
        """The present connections stay open, but nothing arrives any more. New ones work."""
        self._dead |= set(self._sockets)

    def cut(self) -> None:
        """End the present connections. New ones are accepted."""
        connections, self._sockets = self._sockets, []
        for end in connections:
            with contextlib.suppress(OSError):
                end.shutdown(socket.SHUT_RDWR)

    def close(self) -> None:
        self._server.close()
        self.cut()


class Nodes:
    """The prepared profiles, connected to one hub."""

    def __init__(self, directory: Path, hub: Hub) -> None:
        self.directory, self.hub = directory, hub

    def probe(self, name: str, *command: object, port: int | None = None) -> Program:
        return Program(
            PROBE, "--data-dir", self.directory / name, "--json", "--no-lan", "--auto-announce",
            "--tcp", f"127.0.0.1:{port or self.hub.port}", *command,
        )  # fmt: skip

    def address(self, name: str) -> str:
        lines = Program(PROBE, "--data-dir", self.directory / name, "--json", "address").finish()
        return lines[0]["address"]

    def messages(self, name: str) -> list[tuple]:
        return stored_messages(self.directory / name)


def stored_messages(data_dir: Path) -> list[tuple]:
    database = sqlite3.connect(AppPaths(data_dir).database_file)
    try:
        return database.execute(
            "SELECT direction, content, delivery_status FROM messages ORDER BY id"
        ).fetchall()
    finally:
        database.close()


class PlainNode:
    """A running ``plain_lxmf.py``: another LXMF program with a prepared identity."""

    def __init__(self, source: Path, directory: Path, port: int, recipient: str) -> None:
        prepared = AppPaths(source)
        stamps = Path("storage", "stamps")
        shutil.copytree(prepared.reticulum_dir / stamps, directory / stamps)
        (stamp,) = (directory / stamps).iterdir()
        self.address = stamp.stem
        # Hermit protects its identity files, so other programs cannot read them.
        identity_file = directory / "identity"
        IdentityStore(prepared.identity_file).load().to_file(str(identity_file))
        self._stop_file = directory / "stop"
        self._program = Program(
            HERE / "plain_lxmf.py", directory, identity_file, port, recipient,
            "hello from another program", self._stop_file,
        )  # fmt: skip

    def finish(self) -> list[dict]:
        """End the program and return the text and fields of all received messages."""
        self._stop_file.touch()
        return self._program.finish()

    def kill(self) -> None:
        if self._program.returncode is None:
            self._program.stop()


class AgentError(Exception):
    """A command was refused by Hermit."""


class Agent:
    """A running ``agent.py``. Every method is one action of the user of this node."""

    def __init__(self, data_dir: Path, *options: object) -> None:
        self.data_dir = data_dir
        self._ids = itertools.count(1)
        self._changed = threading.Condition()
        self.events: list[dict] = []
        self._replies: dict[int, dict] = {}
        self._noise: list[str] = []
        self._written: set[str] = set()
        self._process = subprocess.Popen(
            [sys.executable, str(HERE / "agent.py"), str(data_dir), *map(str, options)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=ENVIRONMENT,
            encoding="utf-8",
        )
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        started = self.wait_event("Started", timeout=40)
        self.address: str = started["address"]
        self.profile: str = started["profile"]
        self.first_status: dict = started["status"]
        # Not the id of self._process: python.exe of a virtual environment only starts another one.
        self.process_id: int = started["process_id"]

    def _read(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            with self._changed:
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    self._noise.append(line)
                else:
                    if "reply" in entry:
                        self._replies[entry["reply"]] = entry
                    else:
                        self.events.append(entry)
                self._changed.notify_all()
        with self._changed:
            self._changed.notify_all()

    def call(self, path: str, *arguments: object, **options: object) -> object:
        if path.endswith("messages.send") or path == "messaging.send":
            self._written.add(str(arguments[1]))
        number = next(self._ids)
        request = {"id": number, "call": path, "args": arguments, "kwargs": options}
        assert self._process.stdin is not None
        self._process.stdin.write(json.dumps(request) + "\n")
        self._process.stdin.flush()
        self.wait(lambda: number in self._replies, 30, f"no answer to {path}")
        reply = self._replies.pop(number)
        if "error" in reply:
            raise AgentError(f"{reply['error']}: {reply['message']}")
        return reply["result"]

    def wait(self, condition: Callable[[], object], timeout: float, what: str) -> None:
        deadline = time.monotonic() + timeout
        with self._changed:
            while not condition():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._process.poll() is not None:
                    pytest.fail(
                        f"{self.data_dir.name}: {what}\nLast events: "
                        + "\n".join(map(str, self.events[-12:]))
                        + "".join(self._noise[-60:])
                    )
                self._changed.wait(min(remaining, 0.5))

    def find(self, kind: str, matches: Callable[[dict], object] = lambda _: True) -> dict | None:
        """The newest event of this kind."""
        for event in reversed(self.events):
            if event["event"] == kind and matches(event):
                return event
        return None

    def wait_event(
        self,
        kind: str,
        matches: Callable[[dict], object] = lambda _: True,
        timeout: float = 30,
    ) -> dict:
        self.wait(lambda: self.find(kind, matches), timeout, f"no {kind}")
        event = self.find(kind, matches)
        assert event is not None
        return event

    def until(
        self,
        path: str,
        expected: Callable[[object], object],
        timeout: float = 30,
        arguments: tuple = (),
    ) -> object:
        """Repeat a query until its result is as expected."""
        deadline = time.monotonic() + timeout
        while True:
            result = self.call(path, *arguments)
            if expected(result):
                return result
            if time.monotonic() > deadline:
                pytest.fail(f"{self.data_dir.name}: {path} is still {result}")
            time.sleep(0.2)

    # --- Shortcuts --------------------------------------------------------------------------------

    def status(self) -> dict:
        return self.call("network_status")

    def wait_status(self, timeout: float = 30, **expected: object) -> dict:
        """Wait until the network status has these values, such as ``membership="verified"``."""

        def fits(status: dict) -> bool:
            return all(status[name] == value for name, value in expected.items())

        return self.until("network_status", fits, timeout)

    def add_contact(self, name: str, address: str) -> None:
        self.call("contacts.add", name, address)

    def send(self, address: str, text: str, reply_to: int | None = None) -> int:
        return self.call("messaging.send", address, text, reply_to)["id"]

    def wait_delivery(self, message_id: int, status: str = "DELIVERED", timeout: float = 45):
        return self.wait_event(
            "MessageUpdated",
            lambda e: (
                e["message"]["id"] == message_id and e["message"]["delivery_status"] == status
            ),
            timeout,
        )["message"]

    def wait_message(self, text: str, timeout: float = 45) -> dict:
        """Wait until a message with this text has arrived."""
        return self.wait_event(
            "MessageAdded",
            lambda e: e["message"]["content"] == text and e["message"]["direction"] == "in",
            timeout,
        )["message"]

    def received(self) -> list[str]:
        return [
            e["message"]["content"]
            for e in self.events
            if e["event"] == "MessageAdded" and e["message"]["direction"] == "in"
        ]

    def log(self) -> str:
        return AppPaths(self.data_dir).log_file.read_text("utf-8")

    def close(self) -> None:
        """Close the program like a user, and check that this works."""
        if self._process.poll() is None:
            assert self._process.stdin is not None
            self._process.stdin.close()
            try:
                assert self._process.wait(30) == 0, "".join(self._noise)
            finally:
                self.kill()
        self._reader.join(5)

    def kill(self) -> None:
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait()


def check_logs(agents: list[Agent], *secrets: str) -> None:
    """No log of these programs may contain a password or the text of a message."""
    texts = {text for agent in agents for text in agent._written if " " in text}
    for directory in {agent.data_dir for agent in agents}:
        logs = [file for file in directory.rglob("*.log*") if file.is_file()]
        assert logs, f"{directory.name} has not written a log"
        for file in logs:
            content = file.read_text("utf-8")
            # The assertion must not print the log or the secret again.
            leaked = [value for value in (*secrets, *texts) if value in content]
            assert not leaked, f"{file.name} of {directory.name} contains {leaked}"


def copy_profile(source: Path, target: Path) -> None:
    """Copy a prepared profile and give it the settings of a new one.

    The prepared profile may come from an older version, which announced the address by itself.
    """
    shutil.copytree(source, target)
    database = Database(AppPaths(target).database_file)
    SettingsRepository(database).set_many({"auto_announce": "0", "announce_notice": "0"})
    database.close()


def use_prepared_identity(source: Path, paths: AppPaths) -> None:
    """Give a new, unused network profile an identity whose proof of work already exists."""
    prepared = AppPaths(source)
    shutil.copyfile(prepared.identity_file, paths.identity_file)
    stamps = Path("storage", "stamps")
    shutil.copytree(prepared.reticulum_dir / stamps, paths.reticulum_dir / stamps)
    (stamp,) = (paths.reticulum_dir / stamps).iterdir()
    database = sqlite3.connect(paths.database_file)
    database.execute("UPDATE settings SET value = ? WHERE key = 'lxmf_address'", (stamp.stem,))
    database.commit()
    database.close()
