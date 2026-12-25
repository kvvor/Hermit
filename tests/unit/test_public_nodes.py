"""The bundled list of public nodes and the connection test. Nothing here uses the Internet."""

import json
import socket
import threading

import pytest

from hermit import resources
from hermit.config.public_nodes import load_public_nodes
from hermit.core import endpoint_check
from hermit.core.endpoint_check import EndpointCheck, EndpointResult, check_endpoint

NODE = {
    "id": "one",
    "name": "Node One",
    "host": "one.example.org",
    "port": 4242,
    "interface": "TCPClientInterface",
    "operator": "Somebody",
    "source": "https://example.org/nodes",
}


@pytest.fixture
def load(tmp_path):
    def load(*nodes, version=1):
        file = tmp_path / "nodes.json"
        file.write_text(json.dumps({"version": version, "nodes": nodes}), "utf-8")
        return load_public_nodes(file)

    return load


def test_bundled_list_is_completely_valid():
    document = json.loads(resources.PUBLIC_NODES.read_text("utf-8"))
    nodes = load_public_nodes()
    assert len(nodes) == len(document["nodes"]) == 5
    endpoints = {(node.host, node.port) for node in nodes}
    assert {("rmap.world", 4242), ("rmap.world", 4343)} <= endpoints
    assert len({node.operator for node in nodes}) >= 4


def test_valid_node_is_loaded(load):
    (node,) = load(NODE)
    assert (node.name, node.host, node.port, node.operator) == (
        "Node One",
        "one.example.org",
        4242,
        "Somebody",
    )


@pytest.mark.parametrize(
    "change",
    [
        {"host": "not a host"},
        {"host": "https://one.example.org"},
        {"host": "one.example.org\nenable_transport = Yes"},
        {"host": 5},
        {"port": 0},
        {"port": 70000},
        {"port": "4242"},
        {"port": True},
        {"name": " "},
        {"operator": None},
        {"interface": "UDPInterface"},
        {"source": "file:///etc/passwd"},
    ],
)
def test_invalid_node_is_left_out(load, change):
    assert [node.id for node in load(NODE | change, NODE | {"id": "two"})] == ["two"]


@pytest.mark.parametrize("name", list(NODE))
def test_missing_field_is_noticed(load, name):
    assert load({key: value for key, value in NODE.items() if key != name}) == []


def test_endpoint_is_only_listed_once_but_ports_are_different(load):
    same = NODE | {"id": "two", "host": "ONE.example.org"}
    other_port = NODE | {"id": "three", "port": 4343}
    assert [node.id for node in load(NODE, same, other_port)] == ["one", "three"]


def test_missing_or_damaged_list_is_empty(tmp_path, load):
    assert load_public_nodes(tmp_path / "missing.json") == []
    file = tmp_path / "damaged.json"
    for content in (b"{", b"\xff\xfe\x00", b"[]", b'{"version": 1}', b'{"version": 1, "nodes": 3}'):
        file.write_bytes(content)
        assert load_public_nodes(file) == []
    assert load(NODE, version=2) == []
    assert load("text", 3, None) == []


# --- Connection test ------------------------------------------------------------------------------


def test_reachable_and_refused_endpoint():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        assert check_endpoint("127.0.0.1", port, 3) is EndpointResult.REACHABLE
        connection, _ = server.accept()
        connection.settimeout(3)
        assert connection.recv(10) == b""  # Nothing was sent before it was closed.
        connection.close()
    assert check_endpoint("127.0.0.1", port, 4) is EndpointResult.REFUSED


@pytest.mark.parametrize(
    ("error", "result"),
    [
        (TimeoutError(), EndpointResult.TIMED_OUT),
        (OSError(10060, "timed out"), EndpointResult.TIMED_OUT),
        (ConnectionRefusedError(10061, "refused"), EndpointResult.REFUSED),
        (socket.gaierror(11001, "unknown"), EndpointResult.UNRESOLVED),
        (OSError(10051, "unreachable"), EndpointResult.FAILED),
    ],
)
def test_errors_are_named(monkeypatch, error, result):
    def fail(*_arguments, **_options):
        raise error

    monkeypatch.setattr(endpoint_check.socket, "create_connection", fail)
    assert check_endpoint("x", 1) is result


def test_slow_name_server_does_not_delay_the_result(monkeypatch):
    release = threading.Event()
    results = []
    reported = threading.Event()

    def report(_check, result):
        results.append(result)
        reported.set()

    monkeypatch.setattr(endpoint_check, "check_endpoint", lambda *_: release.wait(5))
    EndpointCheck("x", 1, report, timeout=-0.9).start()
    assert reported.wait(2)
    release.set()
    assert results == [EndpointResult.TIMED_OUT]


def test_cancelled_check_reports_nothing(monkeypatch):
    results = []
    release = threading.Event()
    monkeypatch.setattr(endpoint_check, "check_endpoint", lambda *_: release.wait(5))
    check = EndpointCheck("x", 1, lambda *result: results.append(result))
    check.start()
    check.cancel()
    release.set()
    check._thread.join(2)
    assert results == []
