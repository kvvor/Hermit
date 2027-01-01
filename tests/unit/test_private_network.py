"""Private networks, as far as they can be tested without a second Reticulum process."""

import socket
from types import SimpleNamespace
from typing import ClassVar

import pytest
from RNS.vendor.configobj import ConfigObj

from hermit.core.errors import NetworkError
from hermit.core.network_policy import NetworkPolicy
from hermit.models.network import (
    HostStatus,
    LanStatus,
    Membership,
    NetworkPhase,
    NetworkState,
    NetworkStatus,
    TcpState,
    TcpStatus,
)
from hermit.models.network_profile import ConnectionType, NetworkMode
from hermit.network import heartbeat, membership, private_interfaces
from hermit.network.connector import Connector
from hermit.network.controller import AnnouncePolicy
from hermit.network.heartbeat import ANSWER_SECONDS, ATTEMPTS, QUIET_SECONDS, Heartbeat
from hermit.network.membership import CHECK_TIMEOUT, REFRESH_INTERVAL, MembershipCheck
from hermit.network.network_config import NetworkConfig, PrivateNetwork
from hermit.network.network_config import render_reticulum_config as render

PASSWORD = "correct-horse-battery-staple"


def private(connection, **values) -> NetworkConfig:
    network = PrivateNetwork("friends", PASSWORD, connection, **values)
    return NetworkConfig(lan_enabled=False, mode=NetworkMode.PRIVATE, private=network)


# --- Configuration file ---------------------------------------------------------------------------


@pytest.mark.parametrize("connection", list(ConnectionType))
def test_file_of_a_private_network_has_neither_interface_nor_secret(connection):
    config = private(connection, host="127.0.0.1", port=4242, hosting_enabled=True)
    # Not even if something else asks for a local network.
    text = render(config, ["{ADAPTER}"])
    parsed = ConfigObj(text.splitlines())
    assert dict(parsed["interfaces"]) == {}
    assert not parsed["reticulum"].as_bool("share_instance")
    assert not parsed["reticulum"].as_bool("discover_interfaces")
    assert parsed["reticulum"].as_bool("enable_transport") == config.private.is_host
    assert PASSWORD not in text and "friends" not in text


def test_public_settings_never_reach_a_private_file():
    config = NetworkConfig(
        lan_enabled=True,
        tcp_enabled=True,
        tcp_host="node.example.org",
        tcp_port=4242,
        mode=NetworkMode.PRIVATE,
    )
    text = render(config, ["{ADAPTER}"])
    assert "node.example.org" not in text and "[[" not in text


def test_only_a_host_forwards_packets_and_never_from_another_interface():
    """Hosting can be switched on while Hermit runs, but Reticulum reads this option only once."""
    host = private(ConnectionType.TCP_HOST, host="127.0.0.1", port=1)
    member = private(ConnectionType.TCP_CLIENT, host="127.0.0.1", port=1)
    assert "enable_transport = Yes" in render(host, None)
    assert "enable_transport = No" in render(member, None)
    assert "[[" not in render(host, ["{ADAPTER}"])


def test_local_only_file_has_no_tcp_interface():
    config = NetworkConfig(
        tcp_enabled=True, tcp_host="node.example.org", tcp_port=1, mode=NetworkMode.LOCAL_ONLY
    )
    text = render(config, ["{ADAPTER}"])
    assert "AutoInterface" in text and "TCP" not in text and "example" not in text


# --- Interface ------------------------------------------------------------------------------------


def test_listener_refuses_connections_before_it_is_protected(monkeypatch):
    accepted = []
    monkeypatch.setattr(
        private_interfaces.TCPServerInterface,
        "incoming_connection",
        lambda self, handler: accepted.append(handler),
    )
    server = object.__new__(private_interfaces.ProtectedServerInterface)
    server._gate = None
    server.ifac_identity = None
    server.incoming_connection("early")
    server.ifac_identity = object()
    server.incoming_connection("later")
    assert accepted == ["later"]


def test_network_without_a_password_is_refused():
    with pytest.raises(NetworkError, match="not protected"):
        private_interfaces.add_private_interface(
            PrivateNetwork("friends", "", ConnectionType.LAN), [], Connector(NetworkPolicy())
        )


def test_unprotected_interface_is_noticed(monkeypatch):
    protected = SimpleNamespace(ifac_identity=object(), ifac_key=b"key")
    unprotected = SimpleNamespace(ifac_identity=None, ifac_key=None)
    monkeypatch.setattr(private_interfaces.RNS.Transport, "interfaces", [protected])
    assert private_interfaces.everything_is_protected()
    monkeypatch.setattr(private_interfaces.RNS.Transport, "interfaces", [protected, unprotected])
    assert not private_interfaces.everything_is_protected()


def test_used_port_and_unknown_address_are_explained():
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        with pytest.raises(NetworkError, match="already used"):
            private_interfaces.check_listen_address("127.0.0.1", other.getsockname()[1])
        port = other.getsockname()[1]
    private_interfaces.check_listen_address("127.0.0.1", port)
    with pytest.raises(NetworkError, match="does not belong to this computer"):
        private_interfaces.check_listen_address("203.0.113.7", port)


def test_host_can_use_its_port_again_directly_after_a_restart():
    with socket.create_server(("127.0.0.1", 0)) as server:  # With the same options as in RNS.
        port = server.getsockname()[1]
        with pytest.raises(NetworkError, match="already used"):
            private_interfaces.check_listen_address("127.0.0.1", port)
        with socket.create_connection(("127.0.0.1", port)) as member:
            connection, _ = server.accept()
            connection.close()  # The host closes first, so the system remembers the connection.
            assert member.recv(1) == b""
    private_interfaces.check_listen_address("127.0.0.1", port)


# --- Membership check -----------------------------------------------------------------------------


class FakeLink:
    links: ClassVar[list["FakeLink"]] = []

    def __init__(self, destination) -> None:
        self.closed = False
        self.links.append(self)

    def set_link_established_callback(self, callback) -> None:
        self.established = callback

    def request(self, path, data, response_callback, timeout) -> None:
        assert path == membership.REQUEST_PATH
        self.answer = lambda response: response_callback(SimpleNamespace(response=response))

    def teardown(self) -> None:
        self.closed = True


@pytest.fixture
def check(monkeypatch):
    FakeLink.links = []
    monkeypatch.setattr(membership.RNS, "Link", FakeLink)
    monkeypatch.setattr(membership.RNS, "Destination", _FakeDestination)
    interface = SimpleNamespace(ifac_identity=object(), synthesis_received=False)
    check = MembershipCheck(interface, answers=False, asks=True)
    check.interface = interface
    monkeypatch.setattr(membership.time, "monotonic", lambda: 0.0)
    return check


class _FakeDestination:
    OUT = IN = SINGLE = 0

    def __init__(self, *_arguments) -> None:
        pass


def answer(link, response) -> None:
    link.established(link)
    link.answer(response)


def test_connection_alone_is_no_proof(check):
    assert check.poll(connected=False, now=0) is Membership.UNKNOWN
    assert check.poll(connected=True, now=1) is Membership.UNKNOWN
    (link,) = FakeLink.links
    assert check.poll(connected=True, now=1 + CHECK_TIMEOUT) is Membership.NOT_VERIFIED
    assert link.closed
    # It is tried again with growing pauses.
    for second in range(12, 300):
        assert check.poll(connected=True, now=second) is Membership.NOT_VERIFIED
    assert 4 <= len(FakeLink.links) <= 8


def test_answer_verifies_the_network(check):
    check.poll(connected=True, now=1)
    (link,) = FakeLink.links
    answer(link, {"v": 1})
    assert check.poll(connected=True, now=2) is Membership.VERIFIED
    assert link.closed
    assert check.poll(connected=True, now=REFRESH_INTERVAL - 1) is Membership.VERIFIED
    assert len(FakeLink.links) == 1
    # A later check that is not answered withdraws the statement.
    check.poll(connected=True, now=REFRESH_INTERVAL + 1)
    assert len(FakeLink.links) == 2
    now = REFRESH_INTERVAL + 2 + CHECK_TIMEOUT
    assert check.poll(connected=True, now=now) is Membership.NOT_VERIFIED


@pytest.fixture
def host(monkeypatch):
    """The end of a connection that a member sees."""
    FakeLink.links = []
    monkeypatch.setattr(heartbeat.RNS, "Link", FakeLink)
    monkeypatch.setattr(heartbeat.RNS, "Destination", _FakeDestination)
    return SimpleNamespace(ifac_identity=object(), online=True, heard_at=0.0)


def lost_after(beat: Heartbeat, seconds: range) -> int | None:
    return next((now for now in seconds if beat.is_lost(now)), None)


def test_silent_host_is_asked_twice_before_the_connection_is_replaced(host):
    beat = Heartbeat(host, must_answer=True)
    assert lost_after(beat, range(int(QUIET_SECONDS))) is None and not FakeLink.links
    lost = lost_after(beat, range(int(QUIET_SECONDS), 1000))
    assert lost == QUIET_SECONDS + ATTEMPTS * ANSWER_SECONDS
    assert len(FakeLink.links) == ATTEMPTS and all(link.closed for link in FakeLink.links)
    # The new connection begins from the start, and is not blamed for the old one.
    host.online = False
    assert not beat.is_lost(lost + 1)
    host.online, host.heard_at = True, lost + 10.0
    assert lost_after(beat, range(lost + 10, lost + 10 + int(QUIET_SECONDS))) is None


def test_host_that_answers_or_sends_anything_is_left_alone(host):
    beat = Heartbeat(host, must_answer=True)
    for now in range(2000):
        assert not beat.is_lost(now)
        if FakeLink.links and not FakeLink.links[-1].closed:
            host.heard_at = now + 0.5
            FakeLink.links[-1].established(FakeLink.links[-1])
    assert 20 <= len(FakeLink.links) <= 2000 / QUIET_SECONDS  # Never more than necessary.
    for now in range(2000, 4000):  # Traffic is enough, and then nobody has to be asked.
        host.heard_at = now - now % 30
        asked = len(FakeLink.links)
        assert not beat.is_lost(now)
    assert len(FakeLink.links) <= asked + 1


def test_one_late_answer_does_not_count_together_with_a_later_silence(host):
    beat = Heartbeat(host, must_answer=True)
    first = int(QUIET_SECONDS + ANSWER_SECONDS)
    assert lost_after(beat, range(first + 2)) is None and len(FakeLink.links) == 2
    host.heard_at = first + 1.0
    end = int(first + QUIET_SECONDS + ATTEMPTS * ANSWER_SECONDS)
    assert lost_after(beat, range(first + 2, end)) is None


def test_host_of_another_program_is_only_expected_to_answer_if_it_did_before(host):
    beat = Heartbeat(host, must_answer=False)
    assert lost_after(beat, range(1000)) is None
    assert len(FakeLink.links) <= 1000 / ANSWER_SECONDS / 2
    beat = Heartbeat(host, must_answer=False)
    host.heard_at = 1000.0
    assert not beat.is_lost(1000)  # It is asked at once, so that Hermit learns it early.
    FakeLink.links[-1].established(FakeLink.links[-1])
    assert lost_after(beat, range(1001, 2000)) is not None


@pytest.mark.parametrize("response", [None, "yes", {}, {"v": 2}, [1]])
def test_unexpected_answer_is_no_proof(check, response):
    check.poll(connected=True, now=1)
    answer(FakeLink.links[0], response)
    assert check.poll(connected=True, now=2) is Membership.UNKNOWN


def test_answer_of_an_earlier_connection_does_not_count(check):
    check.poll(connected=True, now=1)
    (link,) = FakeLink.links
    link.established(link)
    assert check.poll(connected=False, now=2) is Membership.UNKNOWN
    check.poll(connected=True, now=3)
    link.answer({"v": 1})
    assert check.poll(connected=True, now=4) is Membership.UNKNOWN


def test_verification_ends_with_the_connection(check):
    check.poll(connected=True, now=1)
    answer(FakeLink.links[0], {"v": 1})
    assert check.poll(connected=True, now=2) is Membership.VERIFIED
    assert check.poll(connected=False, now=3) is Membership.UNKNOWN
    assert check.poll(connected=True, now=4) is Membership.UNKNOWN


def test_first_packet_of_another_node_is_a_proof_too(check):
    """RNS only accepts it with a valid access code. Hosts without Hermit also send it."""
    check.interface.synthesis_received = True
    assert check.poll(connected=True, now=1) is Membership.VERIFIED
    assert FakeLink.links == []


# --- Status ---------------------------------------------------------------------------------------


def status(**values) -> NetworkStatus:
    values = {"mode": NetworkMode.PRIVATE, "address_ready": True} | values
    return NetworkStatus(phase=NetworkPhase.RUNNING, **values)


def test_headline_of_a_private_network():
    connected = TcpStatus(TcpState.CONNECTED, "10.0.0.1:4242")
    unknown = status(tcp=connected, membership=Membership.UNKNOWN)
    assert unknown.headline is NetworkState.TCP_CONNECTED
    assert unknown.has_interface and not unknown.has_evidence_of_peers
    wrong = status(tcp=connected, membership=Membership.NOT_VERIFIED)
    assert wrong.headline is NetworkState.PRIVATE_NOT_VERIFIED
    assert not wrong.has_evidence_of_peers
    right = status(tcp=connected, membership=Membership.VERIFIED)
    assert right.headline is NetworkState.PRIVATE_VERIFIED
    assert right.has_evidence_of_peers
    lan = status(lan=LanStatus(True, True, 2), membership=Membership.UNKNOWN)
    assert lan.has_neighbours and not lan.has_evidence_of_peers


def test_hosting_alone_is_no_evidence_of_members():
    alone = status(host=HostStatus(True, True, "x:1"), membership=Membership.UNKNOWN)
    assert alone.headline is NetworkState.HOSTING
    assert alone.has_interface
    assert not alone.has_neighbours and not alone.has_evidence_of_peers


def test_new_members_of_a_hosted_network_hear_the_address():
    policy = AnnouncePolicy()

    def hosting(members):
        verified = Membership.VERIFIED if members else Membership.UNKNOWN
        host = HostStatus(True, True, "x:1", members, members)
        return status(host=host, membership=verified)

    assert not policy.is_due(hosting(0), 0)
    assert policy.is_due(hosting(1), 1)
    policy.announced(1)
    assert not policy.is_due(hosting(1), 60)
    assert policy.is_due(hosting(2), 61)
