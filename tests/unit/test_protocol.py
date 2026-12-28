"""The format of Hermit events. Everything that arrives is untrusted."""

import pytest
import RNS
from RNS.vendor import umsgpack

from hermit.core import protocol
from hermit.core.protocol import (
    RECEIPTS,
    Change,
    GroupAccept,
    GroupClosed,
    GroupDecline,
    GroupDismissal,
    GroupInvite,
    GroupLeave,
    GroupMessage,
    GroupReadReceipt,
    GroupReference,
    GroupSnapshot,
    GroupStateRequest,
    Member,
    ProtocolError,
    ReadReceipt,
)
from hermit.utils import validation
from hermit.utils.quotes import MAX_QUOTE_CHARS

ID = "ab" * 32
RECEIPT = {"v": 1, "t": "read_receipt", "ids": [b"\xab" * 32]}


GROUP, SHORT = "0a" * 16, "0b" * 16
MEMBERS = (Member("11" * 16, "Alice", 1), Member("22" * 16, "Bob 👋", 4))


@pytest.mark.parametrize(
    "event",
    [
        ReadReceipt((ID, "cd" * 32)),
        GroupInvite(GROUP, SHORT, "Friends", 3),
        GroupAccept(GROUP, SHORT, "Bob"),
        GroupDecline(GROUP, SHORT),
        *(GroupSnapshot(change, GROUP, 4, "Friends", MEMBERS) for change in Change),
        GroupDismissal(GROUP, 5, SHORT),
        GroupClosed(GROUP, 6),
        GroupMessage(GROUP, SHORT, 4),
        GroupMessage(GROUP, SHORT, 4, GroupReference("0c" * 16, "11" * 16)),
        GroupMessage(GROUP, SHORT, 4, GroupReference("0c" * 16, "11" * 16, "Привет 🌲")),
        GroupLeave(GROUP, 4),
        GroupStateRequest(GROUP, 0),
        GroupReadReceipt(GROUP, (SHORT, "0c" * 16)),
    ],
)
def test_event_survives_the_network_and_the_database(event):
    wire = umsgpack.unpackb(umsgpack.packb(protocol.encode(event)))
    assert protocol.parse(wire) == event
    assert protocol.load(protocol.dump(event)) == event


def test_repeated_ids_are_counted_once():
    raw = RECEIPT | {"ids": [b"\xab" * 32] * 3}
    assert protocol.parse(raw) == ReadReceipt((ID,))


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {},
        [],
        b"\x81",
        "read_receipt",
        RECEIPT | {"v": 2},
        RECEIPT | {"v": "1"},
        RECEIPT | {"v": True},
        RECEIPT | {"t": "unknown"},
        RECEIPT | {"t": b"read_receipt"},
        RECEIPT | {"t": ["read_receipt"]},
        {"v": 1, "t": "read_receipt"},
        RECEIPT | {"ids": []},
        RECEIPT | {"ids": ID},
        RECEIPT | {"ids": [ID]},
        RECEIPT | {"ids": [b"\xab" * 31]},
        RECEIPT | {"ids": [None]},
        RECEIPT | {"ids": {b"\xab" * 32: 1}},
        RECEIPT | {"ids": [bytes([i]) * 32 for i in range(65)]},
    ],
)
def test_malformed_events_are_rejected(raw):
    with pytest.raises(ProtocolError):
        protocol.parse(raw)


G, B = b"\x0a" * 16, b"\x0b" * 16
MESSAGE = {"v": 1, "t": "group_message", "g": G, "i": B, "r": 4}
INVITE = {"v": 1, "t": "group_invite", "g": G, "i": B, "name": "Friends", "n": 3}
ALICE_ROW, BOB_ROW = [b"\x11" * 16, "Alice", 1], [b"\x22" * 16, "Bob", 4]
UPDATE = {
    "v": 1,
    "t": "group_state_update",
    "g": G,
    "r": 4,
    "name": "Friends",
    "m": [ALICE_ROW, BOB_ROW],
}


@pytest.mark.parametrize(
    "raw",
    [
        MESSAGE | {"g": "0a" * 16},
        MESSAGE | {"g": G + b"1"},
        MESSAGE | {"i": None},
        MESSAGE | {"r": 0},
        MESSAGE | {"r": -1},
        MESSAGE | {"r": True},
        MESSAGE | {"r": 4.0},
        MESSAGE | {"r": 2**63},
        INVITE | {"name": ""},
        INVITE | {"name": " \n\u202e"},
        INVITE | {"name": b"Friends"},
        INVITE | {"name": "x" * 1000},
        INVITE | {"n": 0},
        INVITE | {"n": 129},
        INVITE | {"n": "3"},
        UPDATE | {"m": []},
        UPDATE | {"m": None},
        UPDATE | {"m": "members"},
        UPDATE | {"m": [ALICE_ROW, ALICE_ROW]},
        UPDATE | {"m": [ALICE_ROW, [b"\x22" * 16, "Bob", 5]]},
        UPDATE | {"m": [ALICE_ROW, [b"\x22" * 16, "Bob"]]},
        UPDATE | {"m": [ALICE_ROW, [b"\x22" * 15, "Bob", 4]]},
        UPDATE | {"m": [ALICE_ROW, [b"\x22" * 16, "", 4]]},
        UPDATE | {"m": [ALICE_ROW, 7]},
        UPDATE | {"m": [[i.to_bytes(16, "big"), "x", 1] for i in range(129)]},
        {"v": 1, "t": "group_read_receipt", "g": G, "ids": [b"\xab" * 32]},
        {"v": 1, "t": "group_member_removed", "g": G, "r": 4},
    ],
)
def test_malformed_group_events_are_rejected(raw):
    protocol.parse(MESSAGE), protocol.parse(INVITE), protocol.parse(UPDATE)
    with pytest.raises(ProtocolError):
        protocol.parse(raw)


@pytest.mark.parametrize(
    "reference",
    [
        None,
        "text",
        {},
        {"i": b"\x0c" * 16},
        {"a": b"\x11" * 16},
        {"i": b"\x0c" * 32, "a": b"\x11" * 16},
        {"i": "0c" * 16, "a": b"\x11" * 16},
        {"i": b"\x0c" * 16, "a": b"\x11" * 15},
        [b"\x0c" * 16, b"\x11" * 16],
    ],
)
def test_malformed_reference_does_not_hide_a_group_message(reference):
    assert protocol.parse(MESSAGE | {"re": reference}) == protocol.parse(MESSAGE)


@pytest.mark.parametrize(
    ("quote", "expected"),
    [(None, None), (b"bytes", None), ("", None), ("a\n\u202eb", "a b"), ("x" * 10**6, None)],
)
def test_quotations_are_reduced_to_one_harmless_line(quote, expected):
    raw = MESSAGE | {"re": {"i": b"\x0c" * 16, "a": b"\x11" * 16, "q": quote}}
    event = protocol.parse(raw)
    if expected is None and quote and isinstance(quote, str):
        assert len(event.reply_to.quote) == MAX_QUOTE_CHARS
    else:
        assert event.reply_to.quote == expected


def test_names_are_reduced_to_harmless_text():
    event = protocol.parse(INVITE | {"name": "  Fri\u202eends\n\tof   Bob " + "x" * 100})
    assert event.name.startswith("Friends of Bob x") and len(event.name) == 64


def test_sizes_are_those_of_the_installed_libraries():
    assert protocol.ADDRESS_BYTES == validation.ADDRESS_BYTES
    assert RNS.Identity.HASHLENGTH // 8 == protocol.LXMF_ID_BYTES


def test_own_capabilities_are_understood():
    answer = umsgpack.unpackb(umsgpack.packb(protocol.own_support()))
    support = protocol.parse_support(answer)
    assert support.version == 1
    assert support.features == protocol.FEATURES


def test_later_versions_are_supported_as_far_as_they_are_known():
    support = protocol.parse_support([3, ["receipts", "holograms", 7], "more"])
    assert (support.version, support.features) == (1, {RECEIPTS})


@pytest.mark.parametrize(
    "answer", [None, b"", "yes", 1, [], [1], [0, ["receipts"]], ["1", []], [1, "receipts"], {}]
)
def test_unexpected_answers_mean_no_support(answer):
    assert protocol.parse_support(answer) == protocol.NO_SUPPORT
