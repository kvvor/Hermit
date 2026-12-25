"""The Hermit extension of LXMF, version 1. The format is described in docs/HERMIT_PROTOCOL.md.

An event travels inside a normal, signed LXMF message. Two fields that LXMF reserves for
applications carry it: the type field contains :data:`NAMESPACE`, the data field a dictionary
with the version ``v``, the type ``t`` and the values of the event.

Everything that arrives is untrusted. :func:`parse` returns only complete and plausible events.
Who may send an event is not decided here, but by the service that handles it.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass

NAMESPACE = "hermit"
VERSION = 1

#: Parts of the protocol that a program can support.
RECEIPTS = "receipts"
FEATURES = frozenset({RECEIPTS})

#: Length of the id that LXMF gives to a message.
LXMF_ID_BYTES = 32
MAX_RECEIPT_IDS = 64

type Wire = dict[str, object]


class ProtocolError(ValueError):
    """The data are not a valid event of a supported version."""


@dataclass(frozen=True, slots=True)
class ReadReceipt:
    """The recipient has seen these direct messages. Contains the LXMF ids of the messages."""

    message_ids: tuple[str, ...]


Event = ReadReceipt

READ_RECEIPT = "read_receipt"


def encode(event: Event) -> Wire:
    """Return the dictionary that is transmitted. Ids are bytes, which halves their size."""
    match event:
        case ReadReceipt():
            values: Wire = {"ids": [bytes.fromhex(entry) for entry in event.message_ids]}
            return _wire(READ_RECEIPT, values)
    raise TypeError(type(event).__name__)


def _wire(kind: str, values: Wire) -> Wire:
    return {"v": VERSION, "t": kind, **values}


def parse(raw: object) -> Event:
    """Check received data. Raises :class:`ProtocolError` unless they are a valid event."""
    if not isinstance(raw, Mapping):
        raise ProtocolError("not a dictionary")
    if type(raw.get("v")) is not int or raw["v"] != VERSION:
        raise ProtocolError("unsupported version")
    match raw.get("t"):
        case "read_receipt":
            return ReadReceipt(_ids(raw, LXMF_ID_BYTES))
    raise ProtocolError("unknown type")


def _id(value: object, length: int) -> str:
    if not isinstance(value, bytes) or len(value) != length:
        raise ProtocolError("invalid id")
    return value.hex()


def _ids(raw: Mapping, length: int) -> tuple[str, ...]:
    values = raw.get("ids")
    if not isinstance(values, list | tuple) or not 0 < len(values) <= MAX_RECEIPT_IDS:
        raise ProtocolError("invalid list of ids")
    # Without repetitions, in the original order.
    return tuple(dict.fromkeys(_id(value, length) for value in values))


# --- Capabilities ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Support:
    """What the program of another user understands. Version 0 means that it is not Hermit."""

    version: int
    features: frozenset[str]


NO_SUPPORT = Support(0, frozenset())


def own_support() -> list[object]:
    """The answer to a request for the capabilities of this program."""
    return [VERSION, sorted(FEATURES)]


def parse_support(answer: object) -> Support:
    """Read the answer of another program. Anything unexpected counts as no support."""
    match answer:
        case [int(version), list(features), *_] if version >= VERSION and len(features) <= 32:
            known = {name for name in features if isinstance(name, str) and name in FEATURES}
            return Support(VERSION, frozenset(known))
    return NO_SUPPORT


# --- Storage --------------------------------------------------------------------------------------


def dump(event: Event) -> bytes:
    """Convert an event for the database."""
    return json.dumps(encode(event), default=lambda value: {"hex": value.hex()}).encode()


def load(data: bytes) -> Event:
    return parse(json.loads(data, object_hook=_restore_bytes))


def _restore_bytes(value: dict) -> object:
    return bytes.fromhex(value["hex"]) if value.keys() == {"hex"} else value
