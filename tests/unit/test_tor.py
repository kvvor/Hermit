"""The Tor process, its configuration and its failures. Uses ``fake_tor.py`` instead of Tor."""

import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

import fake_tor
from hermit.core.errors import BlockedError, NetworkError
from hermit.core.network_policy import NetworkPolicy
from hermit.models.network_profile import Transport
from hermit.models.tor import OnionState, TorState
from hermit.network.connector import Connector
from hermit.network.tor.bundle import MISSING, NOT_SUPPORTED, TorBundle, load_manifest
from hermit.network.tor.configuration import TorDirectories, render_torrc
from hermit.network.tor.control import ControlConnection, ControlError, parse_pairs
from hermit.network.tor.manager import CONFIGURATION_REFUSED, ENDED_EARLY, TorManager
from hermit.network.tor.onion_service import OnionService
from hermit.utils.onion import is_onion_address

SCRIPT = Path(fake_tor.__file__)
ONION = f"{fake_tor.ONION}.onion"


def wait(condition, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "too slow"
        time.sleep(0.02)


def echo_server() -> socket.socket:
    server = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            with client:
                client.sendall(client.recv(100))

    threading.Thread(target=serve, daemon=True).start()
    return server


def reach(manager: TorManager, **targets: object) -> None:
    text = json.dumps({name.replace("__", "."): target for name, target in targets.items()})
    (manager.runtime / "targets.json").write_text(text, "utf-8")


# --- Files ----------------------------------------------------------------------------------------


def test_configuration_opens_nothing_to_other_computers(tmp_path):
    directories = TorDirectories(tmp_path / "with space")
    text = render_torrc(TorBundle(tmp_path, load_manifest()), directories)
    lines = text.splitlines()
    ports = [line for line in lines if "Port 1" in line or "Port 0" in line]
    assert ports == ["SocksPort 127.0.0.1:auto ExtendedErrors", "ControlPort 127.0.0.1:auto"]
    assert "CookieAuthentication 1" in lines and "ClientOnly 1" in lines
    assert "SafeLogging 1" in lines
    assert not any("HiddenService" in line or "SingleHop" in line for line in lines)


@pytest.mark.skipif(not TorBundle.find().is_present, reason="run tools/fetch_tor.py first")
def test_bundle_is_the_pinned_one_and_a_changed_file_is_refused(tmp_path):
    bundle = TorBundle.find()
    bundle.verify()
    for name in bundle.manifest["files"]:
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes((bundle.directory / name).read_bytes())
    copy = TorBundle(tmp_path, bundle.manifest)
    copy.verify()
    with open(copy.executable, "r+b") as file:
        file.seek(5000)
        file.write(b"\x00\x01\x02")
    with pytest.raises(NetworkError, match="differs"):
        copy.verify()
    copy.executable.unlink()
    with pytest.raises(NetworkError, match="missing"):
        copy.verify()


def test_missing_program_is_an_error_without_endless_attempts(tmp_path):
    manager = TorManager(TorBundle(tmp_path, load_manifest()), TorDirectories(tmp_path / "tor"))
    manager.start()
    wait(lambda: manager.status.state is TorState.ERROR)
    assert manager.status.problem == (MISSING if sys.platform == "win32" else NOT_SUPPORTED)
    assert not manager.wait_until_ready(lambda: True)
    with pytest.raises(NetworkError):
        manager.connect("example.org", 80)
    manager.stop()


def test_onion_addresses_are_checked_completely():
    assert is_onion_address(ONION)
    assert not is_onion_address("a" + ONION[1:])  # The checksum is wrong.
    assert not is_onion_address(ONION.upper())
    assert not is_onion_address("expyuzz4wqqyqhjn.onion")  # Version 2 no longer exists.
    assert not is_onion_address("example.org")


# --- Control protocol -----------------------------------------------------------------------------


def test_control_connection_only_trusts_the_owner_of_the_cookie(tmp_path):
    """Another program on the port of a dead process must not get any command."""
    cookie = tmp_path / "cookie"
    cookie.write_bytes(b"c" * 32)
    server = socket.create_server(("127.0.0.1", 0))
    commands = []

    def impostor() -> None:
        client, _ = server.accept()
        for line in client.makefile("rb"):
            commands.append(line.split()[0])
            client.sendall(
                b"250 AUTHCHALLENGE SERVERHASH=" + b"00" * 32 + b" SERVERNONCE=" + b"00" * 32
                + b"\r\n"
            )  # fmt: skip

    threading.Thread(target=impostor, daemon=True).start()
    with pytest.raises(ControlError, match="not the Tor of Hermit"):
        ControlConnection(server.getsockname()[1], cookie, lambda _: None, lambda: None)
    assert commands == [b"AUTHCHALLENGE"]
    server.close()


def test_quoted_values_of_events_are_read():
    text = 'STATUS_CLIENT NOTICE BOOTSTRAP PROGRESS=45 TAG=x SUMMARY="Say \\"hi\\" now"'
    assert parse_pairs(text) == {"PROGRESS": "45", "TAG": "x", "SUMMARY": 'Say "hi" now'}


# --- Process --------------------------------------------------------------------------------------


def test_connection_goes_through_tor_and_the_name_is_not_resolved_here(tor, monkeypatch):
    lookups = []
    original = socket.getaddrinfo

    def getaddrinfo(host, *arguments, **options):
        lookups.append(host)
        return original(host, *arguments, **options)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    server = echo_server()
    tor.start()
    assert tor.wait_until_ready(lambda: False)
    reach(tor, **{"node.example.org:4242": server.getsockname()[1]})
    with tor.connect("node.example.org", 4242) as connection:
        connection.sendall(b"ping")
        assert connection.recv(10) == b"ping"
    requested, credentials = (tor.runtime / "requests.txt").read_text("utf-8").split()
    assert requested == "node.example.org:4242"
    assert credentials.startswith("hermit:") and len(credentials) > 30
    assert "node.example.org" not in lookups
    server.close()


@pytest.mark.parametrize(
    ("code", "text"),
    [
        (5, "may not accept Tor"),
        (0xF0, "not published"),
        (4, "could not be found"),
        (99, "could not"),
    ],
)
def test_refused_connections_are_explained(tor, code, text):
    tor.start()
    assert tor.wait_until_ready(lambda: False)
    reach(tor, **{"x.example.org:1": {"error": code}})
    with pytest.raises(NetworkError, match=text):
        tor.connect("x.example.org", 1)


def test_crashed_process_is_replaced_and_the_service_returns_with_its_address(tor):
    keys = []
    service = OnionService(1, 4242, None, lambda key, address: keys.append((key, address)))
    tor.set_service(service)
    tor.start()
    wait(lambda: service.status.state is OnionState.PUBLISHED)
    assert keys == [("A" * 86 + "==", ONION)]
    first = tor.process_id
    os.kill(first, signal.SIGTERM)  # Windows ends the process at once.
    wait(lambda: tor.process_id not in (None, first) and tor.is_ready)
    wait(lambda: service.status.state is OnionState.PUBLISHED)
    assert service.status.address == ONION
    assert len(keys) == 1  # The stored key was used, not a new one.


def test_process_that_ends_while_it_starts_is_started_again(tor, monkeypatch):
    """A virus scanner or a crash is no wrong configuration. Without this, Tor never came back."""
    problems = []
    original = tor._set

    def remember(state, progress=0, step="", problem=None):
        problems.append((state, problem))
        original(state, progress, step, problem)

    monkeypatch.setattr(tor, "_set", remember)
    (tor.runtime / "ends.txt").write_text("Jan 01 [notice] Opening\n" * 3, "utf-8")
    tor.start()
    wait(lambda: tor.status.is_connected)
    assert problems.count((TorState.RECONNECTING, ENDED_EARLY)) == 3
    assert TorState.ERROR not in [state for state, _ in problems]


def test_refused_configuration_is_not_tried_again_and_again(tor):
    (tor.runtime / "ends.txt").write_text(
        "Jan 01 13:17:01.218 [err] Reading config failed--see warnings above.\n", "utf-8"
    )
    tor.start()
    wait(lambda: tor.status.state is TorState.ERROR)
    assert tor.status.problem == CONFIGURATION_REFUSED
    time.sleep(0.5)  # The pause between two attempts is much shorter in these tests.
    assert tor.status.state is TorState.ERROR
    tor.retry()  # The button for another attempt still works.
    wait(lambda: tor.status.is_connected)


def test_process_that_stops_to_answer_is_noticed(tor, monkeypatch):
    monkeypatch.setattr("hermit.network.tor.control._TIMEOUT", 0.5)
    tor.start()
    wait(lambda: tor.status.is_connected)  # Ready is not enough: it comes a moment earlier.
    first = tor.process_id
    (tor.runtime / "hang").touch()
    wait(lambda: not tor.status.is_connected)
    (tor.runtime / "hang").unlink()
    wait(lambda: tor.process_id not in (None, first) and tor.is_ready)


def test_slow_process_is_not_replaced_but_not_shown_as_connected(tor, monkeypatch):
    monkeypatch.setattr("hermit.network.tor.control._SILENT_SECONDS", 0.5)
    tor.start()
    wait(lambda: tor.status.is_connected)
    first = tor.process_id
    (tor.runtime / "hang").touch()
    wait(lambda: not tor.status.is_connected)
    assert tor.status.state is TorState.DISCONNECTED and "waits" in tor.status.problem
    (tor.runtime / "hang").unlink()
    wait(lambda: tor.status.is_connected)
    assert tor.process_id == first


def test_hermit_can_be_closed_while_tor_does_not_answer(tor):
    tor.start()
    wait(lambda: tor.status.is_connected)
    (tor.runtime / "hang").touch()
    time.sleep(1.5)  # Longer than the pause between two questions.
    tor.stop()
    assert tor.process_id is None and not tor._thread.is_alive()


def test_published_is_only_said_after_a_confirmation(tor):
    (tor.runtime / "unpublished").touch()
    service = OnionService(1, 4242, None, lambda _key, _address: None)
    tor.set_service(service)
    tor.start()
    wait(lambda: service.status.state is OnionState.PUBLISHING)
    time.sleep(0.3)
    assert service.status.state is OnionState.PUBLISHING and not service.status.is_reachable
    service.confirmed_reachable()
    assert not service.status.is_reachable


class Control:
    """A control connection that only writes down the commands."""

    is_closed = False

    def __init__(self) -> None:
        self.commands: list[str] = []
        self.while_creating = lambda: None

    def request(self, command: str) -> list[str]:
        self.commands.append(command)
        if command.startswith("ADD_ONION"):
            self.while_creating()
        return [f"ServiceID={fake_tor.ONION}", "PrivateKey=ED25519-V3:key"]


def test_replaced_service_is_removed_even_if_it_was_just_being_created(tor):
    control, old = Control(), OnionService(1, 4242, None, lambda _key, _address: None)
    tor.set_service(old)
    control.while_creating = lambda: tor.set_service(None)  # As another thread would do it.
    tor._create_service(old, control)
    assert control.commands[-1] == f"DEL_ONION {fake_tor.ONION}"
    assert old.status.state is OnionState.DISABLED


def test_two_instances_do_not_share_anything(tor, tmp_path):
    other = TorManager(tor._bundle, TorDirectories(tmp_path / "other"))
    tor.start()
    other.start()
    assert tor.wait_until_ready(lambda: False) and other.wait_until_ready(lambda: False)
    assert tor.process_id != other.process_id and tor._socks_port != other._socks_port
    other.stop()
    assert tor.is_ready and tor.process_id is not None


# --- No way around Tor ----------------------------------------------------------------------------


def test_connector_waits_for_tor_and_never_connects_directly(tor, monkeypatch):
    def direct(*_arguments, **_options):
        raise AssertionError("a direct connection")

    connector = Connector(NetworkPolicy(Transport.TOR), tor)
    started = time.monotonic()
    with monkeypatch.context() as patch:
        patch.setattr(socket, "create_connection", direct)
        with pytest.raises(NetworkError, match="cancelled"):  # Tor was not even started.
            connector.open("127.0.0.1", 1, lambda: time.monotonic() - started > 0.3)


def test_connector_needs_tor_for_a_tor_policy_and_refuses_onions_without_it():
    with pytest.raises(ValueError, match="needs Tor"):
        Connector(NetworkPolicy(Transport.TOR), None)
    direct = Connector(NetworkPolicy(allows_direct=True))
    with pytest.raises(BlockedError):
        direct.open(ONION, 4242, lambda: False)
    with pytest.raises(BlockedError):
        Connector(NetworkPolicy(allows_lan=True)).open("192.0.2.1", 80, lambda: False)


def test_event_that_overtakes_the_answer_with_the_address_is_not_lost():
    """Both come from the same connection, but are handled on different threads."""
    service = OnionService(1, 4242, None, lambda *_: None)

    class Control:
        is_closed = False

        def request(self, _command: str) -> list[str]:
            assert not service.handle_event(["HS_DESC", "UPLOADED", "somebody-else"])
            assert not service.handle_event(["HS_DESC", "UPLOADED", ONION.removesuffix(".onion")])
            return [f"ServiceID={ONION.removesuffix('.onion')}", "PrivateKey=ED25519-V3:x"]

    service.create(Control())
    assert (service.status.state, service.status.address) == (OnionState.PUBLISHED, ONION)
    service.interrupted()
    assert service.status.state is OnionState.INTERRUPTED
