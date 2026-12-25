"""Tests with real Reticulum and LXMF processes that are connected over loopback TCP.

Every node is a separate process, because Reticulum can only run once per process. Nothing
leaves this computer, and nothing is mocked. These tests do not replace the tests with two
computers in docs/TESTING.md.

The first run creates two test profiles, including the proof of work that Reticulum requires
for each address. That takes a few minutes. The profiles are then kept in the pytest cache.
"""

import contextlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from hermit.config.paths import AppPaths, ProfileLock
from hermit.core.errors import ProfileInUseError

pytestmark = pytest.mark.network

ROOT = Path(__file__).resolve().parents[2]
PROBE = ROOT / "tools" / "network_probe.py"
HERE = Path(__file__).parent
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


@pytest.fixture(scope="session")
def prepared(pytestconfig) -> dict[str, Path]:
    cache = Path(pytestconfig.cache.mkdir("hermit-test-profiles"))
    lock = ProfileLock(cache / "lock")
    deadline = time.monotonic() + 1200
    while True:  # Another pytest worker may be preparing the same profiles.
        try:
            lock.acquire()
            break
        except ProfileInUseError:
            assert time.monotonic() < deadline
            time.sleep(0.5)
    try:
        missing = [name for name in ("a", "b") if not (cache / name / "ready").exists()]
        processes = []
        for name in missing:
            shutil.rmtree(cache / name, ignore_errors=True)
            processes.append(
                Program(
                    PROBE,
                    "--data-dir",
                    cache / name,
                    "--name",
                    f"Test {name}",
                    "--no-lan",
                    "--json",
                    "prepare",
                    "--timeout",
                    1100,
                )
            )
        for name, process in zip(missing, processes, strict=True):
            process.finish(timeout=1150)
            assert process.returncode == 0
            (cache / name / "ready").touch()
    finally:
        lock.release()
    return {name: cache / name for name in ("a", "b")}


@pytest.fixture
def nodes(prepared, tmp_path):
    """Two fresh copies of the prepared profiles and a hub."""
    for name, source in prepared.items():
        shutil.copytree(source, tmp_path / name)
    hub = Hub(tmp_path / "hub")
    yield Nodes(tmp_path, hub)
    hub.stop()


class Nodes:
    def __init__(self, directory: Path, hub: Hub) -> None:
        self.directory, self.hub = directory, hub

    def probe(self, name: str, *command: object, port: int | None = None) -> Program:
        return Program(
            PROBE, "--data-dir", self.directory / name, "--json", "--no-lan",
            "--tcp", f"127.0.0.1:{port or self.hub.port}", *command,
        )  # fmt: skip

    def address(self, name: str) -> str:
        lines = Program(PROBE, "--data-dir", self.directory / name, "--json", "address").finish()
        return lines[0]["address"]

    def messages(self, name: str) -> list[tuple]:
        database = sqlite3.connect(AppPaths(self.directory / name).database_file)
        try:
            return database.execute(
                "SELECT direction, content, delivery_status FROM messages ORDER BY id"
            ).fetchall()
        finally:
            database.close()


def statuses(lines: list[dict]) -> list[str]:
    return [line["status"] for line in lines if line["event"] == "status"]


def test_messages_in_both_directions_and_after_a_restart(nodes):
    address = nodes.address("a")
    text = "Привет, лес 🌲\nвторая строка"
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 40)
    lines = nodes.probe("b", "send", address, text, "--timeout", 40, "--wait-reply", 15).finish()
    received = listener.finish()

    assert statuses(lines)[-1] == "DELIVERED"
    assert [line["text"] for line in lines if line["event"] == "received"] == [f"echo: {text}"]
    assert [line["text"] for line in received if line["event"] == "received"] == [text]

    # Both programs have ended. The same profiles must still have address and history.
    assert nodes.address("a") == address
    assert nodes.messages("b") == [("out", text, "DELIVERED"), ("in", f"echo: {text}", None)]
    listener = nodes.probe("a", "listen", "--count", 1, "--duration", 40)
    time.sleep(3)  # Until the restarted node is announced. Before that, LXMF needs a retry.
    lines = nodes.probe("b", "send", address, "after the restart", "--timeout", 40).finish()
    listener.finish()
    assert statuses(lines)[-1] == "DELIVERED"
    assert nodes.messages("a")[-1][:2] == ("in", "after the restart")


def test_long_message_is_transferred_completely(nodes):
    address, text = nodes.address("a"), "Длинное сообщение. " * 800
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 40)
    lines = nodes.probe("b", "send", address, text, "--timeout", 40, "--wait-reply", 15).finish()
    listener.finish()
    assert statuses(lines)[-1] == "DELIVERED"
    assert nodes.messages("a")[0] == ("in", text.strip(), None)
    assert nodes.messages("b")[1] == ("in", f"echo: {text.strip()}", None)


def test_first_message_does_not_wait_for_the_proof_of_work(nodes):
    """A sender that was installed a moment ago cannot be announced yet."""
    address = nodes.address("a")
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 40)
    lines = nodes.probe(
        "new", "send", address, "first contact", "--timeout", 40, "--wait-reply", 15
    ).finish()
    received = listener.finish()
    assert statuses(lines)[-1] == "DELIVERED"
    reply = [line["event"] for line in lines].index("received")
    if any(line.get("address_ready") for line in lines[:reply]):
        pytest.skip("The proof of work was finished by chance before the message was verified")
    # The message was held back first and then verified, although there was no announcement.
    assert [line["count"] for line in received if line["event"] == "quarantine"] == [1, 0]
    assert [line["text"] for line in received if line["event"] == "received"] == ["first contact"]
    assert [line["text"] for line in lines if line["event"] == "received"] == [
        "echo: first contact"
    ]


def test_unknown_recipient_is_never_reported_as_delivered(nodes):
    process = nodes.probe("b", "send", "00112233445566778899aabbccddeeff", "x", "--timeout", 8)
    lines = process.finish()
    assert process.returncode == 1
    assert statuses(lines) == ["DISCOVERING"]
    # The program ended before the search did, and the next start must say so.
    nodes.probe("b", "listen", "--duration", 1).finish()
    assert nodes.messages("b") == [("out", "x", "FAILED")]


def test_unreachable_endpoint_is_reported(nodes):
    process = nodes.probe("b", "listen", "--duration", 6, port=free_port())
    states = [line for line in process.finish() if line["event"] == "network"]
    assert process.returncode == 0
    assert states[-1]["tcp"] == "disconnected"
    assert states[-1]["tcp_error"]
    assert not any(line["tcp"] == "connected" for line in states)


def test_connection_is_restored_after_an_interruption(nodes):
    address = nodes.address("a")
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 50)
    time.sleep(4)
    nodes.hub.stop()
    time.sleep(3)
    nodes.hub.start()
    time.sleep(8)  # RNS tries to reconnect every five seconds.
    text = "after the interruption"
    lines = nodes.probe("b", "send", address, text, "--timeout", 40, "--wait-reply", 15).finish()
    received = listener.finish()
    states = [line["tcp"] for line in received if line["event"] == "network"]
    assert "disconnected" in states[states.index("connected") :]
    assert states[-1] == "connected"
    assert statuses(lines)[-1] == "DELIVERED"
    assert nodes.messages("a")[0] == ("in", text, None)
    assert nodes.messages("b")[1] == ("in", f"echo: {text}", None)


def test_main_window_over_the_real_network(nodes):
    address = nodes.address("a")
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 50)
    session = Program(HERE / "gui_session.py", nodes.directory / "b", nodes.hub.port, address)
    (result,) = session.finish()
    listener.finish()
    text = "Привет из окна 🌲\nвторая строка"
    assert result["connected"]
    assert result["status"] == "Delivered"
    assert result["texts"] == [text, f"echo: {text}"]
    assert "oute known" in result["route"]
    assert result["longest_delay"] < 0.5
    assert result["shutdown_seconds"] < 10
