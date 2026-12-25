"""The format of Hermit events. Everything that arrives is untrusted."""

import pytest
from RNS.vendor import umsgpack

from hermit.core import protocol
from hermit.core.protocol import RECEIPTS, ProtocolError, ReadReceipt

ID = "ab" * 32
RECEIPT = {"v": 1, "t": "read_receipt", "ids": [b"\xab" * 32]}


def test_event_survives_the_network_and_the_database():
    event = ReadReceipt((ID, "cd" * 32))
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
