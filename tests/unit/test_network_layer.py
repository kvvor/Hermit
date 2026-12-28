"""Tests of the network adapters that do not need a running Reticulum instance."""

import logging
import socket
from types import SimpleNamespace
from unittest.mock import MagicMock

import LXMF
import pytest
import RNS
from RNS.vendor.configobj import ConfigObj

from hermit.core.errors import ValidationError
from hermit.core.identity_service import delivery_address
from hermit.models.message import DeliveryOutcome, SignatureState
from hermit.models.network import LanStatus, NetworkPhase, NetworkState, NetworkStatus, TcpStatus
from hermit.models.network import TcpState as Tcp
from hermit.network import capability_query, lxmf_service, rns_compat
from hermit.network.controller import AnnouncePolicy
from hermit.network.network_config import LAN_INTERFACE, TCP_INTERFACE, NetworkConfig
from hermit.network.network_config import render_reticulum_config as render
from hermit.utils.logging_config import redact
from hermit.utils.quotes import MAX_QUOTE_CHARS
from hermit.utils.validation import validate_host, validate_port


def parse(text):
    return ConfigObj(text.splitlines())


def test_default_configuration_makes_no_external_connection():
    config = parse(render(NetworkConfig(), ["{ADAPTER-1}"]))
    assert list(config["interfaces"]) == [LAN_INTERFACE]
    assert config["interfaces"][LAN_INTERFACE].as_list("devices") == ["{ADAPTER-1}"]
    assert not config["reticulum"].as_bool("share_instance")
    assert not config["reticulum"].as_bool("enable_transport")
    assert not config["reticulum"].as_bool("discover_interfaces")


def test_tcp_configuration():
    config = NetworkConfig(tcp_enabled=True, tcp_host="node.example.org", tcp_port=4242)
    interface = parse(render(config, None))["interfaces"][TCP_INTERFACE]
    assert (interface["target_host"], interface["target_port"]) == ("node.example.org", "4242")
    assert config.endpoint == "node.example.org:4242"
    assert NetworkConfig(tcp_enabled=True, tcp_host="::1", tcp_port=1).endpoint == "[::1]:1"


def test_configuration_injection_is_impossible():
    config = NetworkConfig(tcp_enabled=True, tcp_host="a\n[[Evil]]", tcp_port=1)
    with pytest.raises(ValidationError):
        render(config, None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (" node.example.org ", "node.example.org"),
        ("192.168.1.10", "192.168.1.10"),
        ("[fe80::1]", "fe80::1"),
        ("пример.рф", "xn--e1afmkfd.xn--p1ai"),
        ("my_node", "my_node"),
    ],
)
def test_valid_hosts(text, expected):
    assert validate_host(text) == expected


@pytest.mark.parametrize(
    "text", ["", "a b", "http://x", "host:4242", "999.1.1.1", "-a", "a..b", "x" * 300, "a#b"]
)
def test_invalid_hosts(text):
    with pytest.raises(ValidationError):
        validate_host(text)


@pytest.mark.parametrize("value", ["", "abc", "0", "65536", "-1", "1.5"])
def test_invalid_ports(value):
    with pytest.raises(ValidationError):
        validate_port(value)


def status(*, peers=0, active=True, tcp=Tcp.DISABLED, ready=True):
    return NetworkStatus(
        phase=NetworkPhase.RUNNING,
        lan=LanStatus(enabled=True, active=active, peers=peers),
        tcp=TcpStatus(tcp),
        address_ready=ready,
    )


def test_headline_never_claims_more_than_is_known():
    assert NetworkStatus().headline is NetworkState.INITIALIZING
    listening = status()
    assert listening.headline is NetworkState.LOCAL_ACTIVE
    assert listening.has_interface and not listening.has_evidence_of_peers
    assert status(tcp=Tcp.CONNECTED).headline is NetworkState.TCP_CONNECTED
    assert status(active=False, tcp=Tcp.CONNECTING).headline is NetworkState.TCP_CONNECTING
    assert status(active=False, tcp=Tcp.DISCONNECTED).headline is NetworkState.TCP_DISCONNECTED
    assert status(active=False).headline is NetworkState.UNAVAILABLE
    assert NetworkStatus(phase=NetworkPhase.ERROR).headline is NetworkState.ERROR


def test_address_is_announced_only_if_it_is_ready_and_somebody_can_hear_it():
    policy = AnnouncePolicy()
    assert not policy.is_due(status(peers=1, ready=False), 0)
    assert not policy.is_due(status(peers=0), 1)
    assert policy.is_due(status(peers=1), 2)
    policy.announced(2)
    assert not policy.is_due(status(peers=1), 2 + policy.REFRESH_INTERVAL - 1)
    assert policy.is_due(status(peers=1), 2 + policy.REFRESH_INTERVAL)


def test_address_is_announced_soon_after_a_reconnection():
    """A restarted transport node does not know the address until it is announced again."""
    policy = AnnouncePolicy()
    up, down = status(active=False, tcp=Tcp.CONNECTED), status(active=False, tcp=Tcp.DISCONNECTED)
    assert policy.is_due(up, 0)
    policy.announced(0)
    assert not policy.is_due(down, 2)
    assert not policy.is_due(up, 5)
    assert policy.is_due(up, policy.MIN_PAUSE)


def test_unstable_connection_does_not_flood_the_network():
    policy, announcements = AnnouncePolicy(), 0
    for second in range(3600):
        state = Tcp.CONNECTED if second % 6 < 3 else Tcp.DISCONNECTED
        if policy.is_due(status(active=False, tcp=state), second):
            policy.announced(second)
            announcements += 1
    assert announcements <= 11
    # After a quiet period the first reconnection is announced quickly again.
    later = 3600 + 2 * policy.MAX_PAUSE
    policy.announced(later)
    policy.is_due(status(active=False, tcp=Tcp.DISCONNECTED), later + 1)
    assert policy.is_due(status(active=False, tcp=Tcp.CONNECTED), later + policy.MIN_PAUSE)


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (socket.gaierror(11001, "x"), "hostname could not be found"),
        (TimeoutError(), "did not answer"),
        (ConnectionRefusedError(), "refused"),
        (ValueError(), "could not be established"),
    ],
)
def test_connection_errors_are_understandable(error, text):
    assert text in rns_compat.describe_socket_error(error)


def test_rns_log_lines_are_forwarded_without_repetition(caplog):
    logging.getLogger("hermit").propagate = True
    with caplog.at_level(logging.DEBUG, logger="hermit.rns"):
        for _ in range(3):
            rns_compat.forward_log("[2026-12-24 22:00:00] [Error]    Something failed here")
        rns_compat.forward_log("[2026-12-24 22:00:00] [Notice]   A notice")
    assert [(r.levelname, r.message) for r in caplog.records] == [
        ("ERROR", "Something failed here"),
        ("INFO", "A notice"),
    ]


@pytest.mark.parametrize("sent", [True, False])
def test_proof_that_arrives_during_the_transmission_is_not_lost(monkeypatch, sent):
    transport, seen = RNS.Transport, []
    monkeypatch.setattr(transport, "receipts", [])
    link = SimpleNamespace(
        type=RNS.Destination.LINK, rtt=0.001, traffic_timeout_factor=6, validate=lambda *_: True
    )
    packet = SimpleNamespace(
        create_receipt=True,
        packet_type=RNS.Packet.DATA,
        context=RNS.Packet.NONE,
        destination=link,
        packet_hash=b"h" * 32,
        truncated_packet_hash=b"h" * 16,
        receipt=None,
    )

    def original(packet) -> bool:
        """What RNS does: transmit first, then create the receipt."""
        for receipt in transport.receipts:
            seen.append(receipt.validate_link_proof(packet.packet_hash + b"s" * 64, link))
        if sent:
            packet.receipt = RNS.PacketReceipt(packet)
            transport.receipts.append(packet.receipt)
        return sent

    monkeypatch.setattr(rns_compat, "_original_outbound", original)
    assert rns_compat._outbound_with_early_receipt(packet) is sent
    assert seen == [True]
    if sent:
        assert packet.receipt.status == RNS.PacketReceipt.DELIVERED
        assert transport.receipts == [packet.receipt]
    else:
        assert packet.receipt is None and transport.receipts == []


def test_logs_never_contain_complete_addresses():
    address = "b7d86cc793ee71882b894bcd7d41c653"
    delimited = ":".join(address[i : i + 2] for i in range(0, 32, 2))
    text = redact(f"to <{address}> via {delimited}, {address}{address} at 2026-12-24")
    assert address not in text and delimited not in text
    assert "b7d86c…" in text and "2026-12-24" in text


def test_logs_never_contain_onion_addresses_or_invitations():
    onion = "2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion"
    text = redact(f"TCPInterface[x/{onion}:4242] and hermit://join/AXsibiI6InRlc3QifQ_-x done")
    assert text == "TCPInterface[x/2gzyxa….onion:4242] and hermit://… done"


# --- Parsing of real LXMF messages --------------------------------------------------------


def lxmf_message(**overrides):
    values = {
        "source_hash": bytes(16),
        "hash": bytes(32),
        "title": b"",
        "content": b"text",
        "fields": {},
        "timestamp": 1_800_000_000.0,
        "signature_validated": True,
        "unverified_reason": None,
        "packed": b"raw",
    }
    return SimpleNamespace(**(values | overrides))


@pytest.mark.parametrize(
    ("validated", "reason", "expected"),
    [
        (True, None, SignatureState.VALID),
        (False, LXMF.LXMessage.SOURCE_UNKNOWN, SignatureState.SOURCE_UNKNOWN),
        (False, LXMF.LXMessage.SIGNATURE_INVALID, SignatureState.INVALID),
        (False, None, SignatureState.INVALID),
    ],
)
def test_signature_states_are_distinguished(validated, reason, expected):
    message = lxmf_message(signature_validated=validated, unverified_reason=reason)
    assert lxmf_service._to_incoming(message).signature is expected


@pytest.mark.parametrize("content", [None, 5, ["x"], b"\xff\xfe", "text", {}])
@pytest.mark.parametrize("timestamp", [None, "now", float("nan"), -1, 1e300, True, 2**70])
def test_malformed_remote_data_is_harmless(content, timestamp):
    message = lxmf_message(content=content, timestamp=timestamp, fields={5: [b"file"], b"x": 1})
    result = lxmf_service._to_incoming(message)
    assert result.text == ""
    assert result.sent_at is None
    assert lxmf_service.ATTACHMENT_NOTE in result.note


def test_title_is_kept_and_long_text_is_cut():
    assert lxmf_service._to_incoming(lxmf_message(title=b"T")).text == "T\n\ntext"
    result = lxmf_service._to_incoming(lxmf_message(content=b"x" * 100_000))
    assert len(result.text) == 64 * 1024
    assert result.note == lxmf_service.TRUNCATED_NOTE


@pytest.mark.parametrize(
    ("state", "link", "expected"),
    [
        (LXMF.LXMessage.DELIVERED, b"link", DeliveryOutcome.DELIVERED),
        (LXMF.LXMessage.FAILED, None, DeliveryOutcome.NOT_SENT),
        (LXMF.LXMessage.FAILED, b"link", DeliveryOutcome.UNCONFIRMED),
        (LXMF.LXMessage.REJECTED, b"link", DeliveryOutcome.REJECTED),
    ],
)
def test_outcome_mapping(state, link, expected):
    message = SimpleNamespace(state=state, ratchet_id=link)
    assert lxmf_service._outcome(message) is expected


def test_installed_libraries_still_have_the_expected_interfaces():
    """Fails after an incompatible upgrade, before users notice it."""
    import inspect
    import sys

    assert sys.modules["RNS.Reticulum"].__dict__["signal"]
    assert sys.modules["LXMF.LXMRouter"].__dict__["signal"]
    assert callable(RNS.panic)
    assert "initial" in inspect.signature(rns_compat._original_connect).parameters
    assert "send" in inspect.signature(RNS.Destination.announce).parameters
    assert {"storagepath", "autopeer", "delivery_limit"} <= set(
        inspect.signature(LXMF.LXMRouter.__init__).parameters
    )
    assert list(inspect.signature(LXMF.LXMRouter.delivery_remote_identified).parameters) == [
        "self",
        "link",
        "identity",
    ]
    # Private networks
    assert {"ifac_netname", "ifac_netkey"} <= set(
        inspect.signature(RNS.Reticulum._add_interface).parameters
    )
    # Questions about the capabilities of other programs
    assert {"response_callback", "failed_callback", "timeout", "max_response_size"} <= set(
        inspect.signature(RNS.Link.request).parameters
    )
    assert list(inspect.signature(RNS.Link.__init__).parameters)[1:4] == [
        "destination",
        "established_callback",
        "closed_callback",
    ]
    assert "allow" in inspect.signature(RNS.Destination.register_request_handler).parameters
    source = inspect.getsource(LXMF.LXMRouter)
    assert "self.direct_links[delivery_destination_hash]" in source
    assert "direct_link.backchannel_identified = True" in source
    assert (LXMF.FIELD_CUSTOM_TYPE, LXMF.FIELD_CUSTOM_DATA) == (0xFB, 0xFC)
    identity = RNS.Identity()
    expected = RNS.Destination.hash(identity, "lxmf", "delivery").hex()
    assert delivery_address(identity) == expected


def test_router_listens_on_its_links_before_it_identifies_itself(monkeypatch):
    """RNS drops packets on a link without a handler, so the order matters."""
    ready = []
    link = MagicMock()
    link.callbacks.packet = None
    link.set_packet_callback = lambda handler: setattr(link.callbacks, "packet", handler)
    router = object.__new__(lxmf_service._Router)
    router.direct_links = {b"peer": link}
    monkeypatch.setattr(
        LXMF.LXMRouter,
        "process_outbound",
        lambda self, sender=None: ready.append(link.callbacks.packet == self.delivery_packet),
    )
    router.process_outbound()
    assert ready == [True]


# --- Questions to other programs ------------------------------------------------------------------


class Question:
    """A question whose links never lead anywhere by themselves."""

    def __init__(self, monkeypatch, *, existing):
        self.opened, self.adopted, self.answers = [], [], []
        links = MagicMock(side_effect=self._open, ACTIVE=RNS.Link.ACTIVE)
        monkeypatch.setattr(capability_query, "RNS", SimpleNamespace(Link=links))
        self.existing = self._link() if existing else None
        capability_query.CapabilityQuery(
            MagicMock(),
            MagicMock(),
            self.existing,
            lambda link, silent: self.adopted.append((link, silent)),
            lambda reached, answer: self.answers.append((reached, answer)),
        )

    @staticmethod
    def _link():
        return MagicMock(status=RNS.Link.ACTIVE, rtt=0.1)

    def _open(self, _destination, established, closed):
        link = self._link()
        link.established, link.closed = lambda: established(link), lambda: closed(link)
        self.opened.append(link)
        return link

    @staticmethod
    def stay_silent(link):
        link.request.call_args.kwargs["failed_callback"](None)

    @staticmethod
    def answer(link, response):
        link.request.call_args.kwargs["response_callback"](SimpleNamespace(response=response))


def test_silence_on_an_old_link_is_no_answer(monkeypatch):
    """The connection below the link was replaced, and RNS does not know it yet."""
    question = Question(monkeypatch, existing=True)
    question.stay_silent(question.existing)
    assert question.answers == []
    (link,) = question.opened
    link.established()
    assert question.adopted == [(link, question.existing)]
    question.answer(link, b"features")
    assert question.answers == [(True, b"features")]


def test_nobody_is_reached_if_no_new_link_can_be_opened(monkeypatch):
    question = Question(monkeypatch, existing=True)
    question.stay_silent(question.existing)
    question.opened[0].closed()
    assert question.answers == [(False, None)]


def test_other_program_stays_silent_on_a_new_link(monkeypatch):
    question = Question(monkeypatch, existing=False)
    (link,) = question.opened
    link.established()
    question.stay_silent(link)
    assert question.answers == []  # One lost question is not enough.
    question.stay_silent(link)
    assert question.answers == [(True, None)] and question.opened == [link]


@pytest.mark.parametrize("is_own", [True, False])
def test_new_link_replaces_the_silent_one(is_own):
    silent, new = MagicMock(), MagicMock()
    router = object.__new__(lxmf_service._Router)
    router.direct_links = {b"peer": silent} if is_own else {}
    router.adopt(b"peer", new, silent)
    assert router.direct_links == {b"peer": new}
    new.set_packet_callback.assert_called_once()
    assert silent.teardown.called is is_own  # The other side closes the links that it has opened.


def test_working_link_is_not_replaced():
    present, new = MagicMock(), MagicMock()
    router = object.__new__(lxmf_service._Router)
    router.direct_links = {b"peer": present}
    router.adopt(b"peer", new, None)
    assert router.direct_links == {b"peer": present}
    present.teardown.assert_not_called()


# --- Reply fields ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({0x30: b"\x01" * 32, 0x31: "Привет 🌲".encode()}, ("01" * 32, "Привет 🌲")),
        ({0x30: b"\x01" * 32}, ("01" * 32, None)),
        ({0x30: b"\x01" * 32, 0x31: 17}, ("01" * 32, None)),
        ({0x30: b"\x01" * 32, 0x31: b"\xff\xfe"}, ("01" * 32, None)),
        ({0x30: b"\x01" * 32, 0x31: b"> older\n\nown\ntext"}, ("01" * 32, "own text")),
        ({0x30: b"\x01" * 16, 0x31: b"too short an id"}, None),
        ({0x30: "01" * 32}, None),
        ({0x30: None}, None),
        ({0x31: b"a quotation alone"}, None),
        ({0x99: b"something unknown"}, None),
    ],
)
def test_reply_fields_are_untrusted(fields, expected):
    """An unusable reference never hides the message."""
    result = lxmf_service._to_incoming(lxmf_message(fields=fields))
    assert result.text == "text" and result.extension is None
    found = (result.reply.message_id, result.reply.quote) if result.reply else None
    assert found == expected


def test_huge_quotation_is_shortened():
    fields = {0x30: b"\x01" * 32, 0x31: "ж".encode() * 1_000_000}
    result = lxmf_service._to_incoming(lxmf_message(fields=fields))
    assert len(result.reply.quote) == MAX_QUOTE_CHARS
