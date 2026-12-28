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
from enum import StrEnum

from hermit.utils.quotes import excerpt
from hermit.utils.text import MAX_NAME_LENGTH, clean_single_line

NAMESPACE = "hermit"
VERSION = 1

#: Parts of the protocol that a program can support.
RECEIPTS = "receipts"
GROUPS = "groups"
#: The reply fields of LXMF, and references in group messages.
REPLIES = "replies"
FEATURES = frozenset({RECEIPTS, GROUPS, REPLIES})

#: Length of the id that LXMF gives to a message.
LXMF_ID_BYTES = 32
#: Length of the random ids of groups, invitations and group messages.
RANDOM_ID_BYTES = 16
ADDRESS_BYTES = 16
MAX_RECEIPT_IDS = 64
#: Larger lists of members are not read at all.
MAX_MEMBERS = 128
MAX_REVISION = 2**31
#: Longer quotations are not read completely. They are shortened anyway before they are stored.
MAX_QUOTE_CHARS_READ = 4096

type Wire = dict[str, object]


class ProtocolError(ValueError):
    """The data are not a valid event of a supported version."""


@dataclass(frozen=True, slots=True)
class ReadReceipt:
    """The recipient has seen these direct messages. Contains the LXMF ids of the messages."""

    message_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GroupInvite:
    """From the owner to somebody who is not a member. It does not reveal the members."""

    group_id: str
    invitation_id: str
    name: str
    member_count: int


@dataclass(frozen=True, slots=True)
class GroupAccept:
    group_id: str
    invitation_id: str
    display_name: str


@dataclass(frozen=True, slots=True)
class GroupDecline:
    group_id: str
    invitation_id: str


class Change(StrEnum):
    """Why the owner sends the membership. The effect is always the same."""

    ADDED = "group_member_added"
    REMOVED = "group_member_removed"
    RENAMED = "group_rename"
    UPDATE = "group_state_update"


@dataclass(frozen=True, slots=True)
class Member:
    address: str
    display_name: str
    added_revision: int


@dataclass(frozen=True, slots=True)
class GroupSnapshot:
    """The complete membership, from the owner to a member. The first member is the owner.

    Because every change contains everything, it does not matter which of them arrive, or in
    which order. The highest revision counts.
    """

    change: Change
    group_id: str
    revision: int
    name: str
    members: tuple[Member, ...]


@dataclass(frozen=True, slots=True)
class GroupDismissal:
    """From the owner to somebody who is no longer a member, or whose invitation has ended."""

    group_id: str
    revision: int
    #: The invitation with which this membership began. A later one is not affected.
    invitation_id: str


@dataclass(frozen=True, slots=True)
class GroupClosed:
    group_id: str
    revision: int


@dataclass(frozen=True, slots=True)
class GroupReference:
    """The group message that another one answers. Only its author and the id together name it."""

    message_id: str
    author_address: str
    #: The beginning of the original. Nobody but the author of the reply vouches for it.
    quote: str | None = None


@dataclass(frozen=True, slots=True)
class GroupMessage:
    """The text is the normal content of the LXMF message."""

    group_id: str
    message_id: str
    revision: int
    reply_to: GroupReference | None = None


@dataclass(frozen=True, slots=True)
class GroupLeave:
    """From a member to all others."""

    group_id: str
    revision: int


@dataclass(frozen=True, slots=True)
class GroupStateRequest:
    """From a member to the owner."""

    group_id: str
    revision: int


@dataclass(frozen=True, slots=True)
class GroupReadReceipt:
    """Only to the author of the messages. Contains the ids of the group messages."""

    group_id: str
    message_ids: tuple[str, ...]


type GroupEvent = (
    GroupInvite
    | GroupAccept
    | GroupDecline
    | GroupSnapshot
    | GroupDismissal
    | GroupClosed
    | GroupMessage
    | GroupLeave
    | GroupStateRequest
    | GroupReadReceipt
)
type Event = ReadReceipt | GroupEvent


def encode(event: Event) -> Wire:
    """Return the dictionary that is transmitted. Ids are bytes, which halves their size."""
    match event:
        case ReadReceipt(ids):
            kind, values = "read_receipt", {"ids": _pack(ids)}
        case GroupInvite(group, invitation, name, count):
            kind = "group_invite"
            values = {"g": _hex(group), "i": _hex(invitation), "name": name, "n": count}
        case GroupAccept(group, invitation, name):
            kind = "group_accept"
            values = {"g": _hex(group), "i": _hex(invitation), "name": name}
        case GroupDecline(group, invitation):
            kind, values = "group_decline", {"g": _hex(group), "i": _hex(invitation)}
        case GroupSnapshot(change, group, revision, name, members):
            rows = [[_hex(m.address), m.display_name, m.added_revision] for m in members]
            kind = change.value
            values = {"g": _hex(group), "r": revision, "name": name, "m": rows}
        case GroupDismissal(group, revision, invitation):
            kind = Change.REMOVED.value
            values = {"g": _hex(group), "r": revision, "i": _hex(invitation)}
        case GroupClosed(group, revision):
            kind, values = "group_closed", {"g": _hex(group), "r": revision}
        case GroupMessage(group, message, revision, reply_to):
            kind = "group_message"
            values = {"g": _hex(group), "i": _hex(message), "r": revision}
            if reply_to is not None:
                values["re"] = _encode_reference(reply_to)
        case GroupLeave(group, revision):
            kind, values = "group_leave", {"g": _hex(group), "r": revision}
        case GroupStateRequest(group, revision):
            kind, values = "group_state_request", {"g": _hex(group), "r": revision}
        case GroupReadReceipt(group, ids):
            kind, values = "group_read_receipt", {"g": _hex(group), "ids": _pack(ids)}
        case _:
            raise TypeError(type(event).__name__)
    return {"v": VERSION, "t": kind, **values}


def _encode_reference(reference: GroupReference) -> Wire:
    wire: Wire = {"i": _hex(reference.message_id), "a": _hex(reference.author_address)}
    if reference.quote:
        wire["q"] = reference.quote
    return wire


def _hex(value: str) -> bytes:
    return bytes.fromhex(value)


def _pack(ids: tuple[str, ...]) -> list[bytes]:
    return [bytes.fromhex(entry) for entry in ids]


def parse(raw: object) -> Event:
    """Check received data. Raises :class:`ProtocolError` unless they are a valid event."""
    if not isinstance(raw, Mapping):
        raise ProtocolError("not a dictionary")
    if type(raw.get("v")) is not int or raw["v"] != VERSION:
        raise ProtocolError("unsupported version")
    match raw.get("t"):
        case "read_receipt":
            return ReadReceipt(_ids(raw, LXMF_ID_BYTES))
        case "group_invite":
            return GroupInvite(_group(raw), _random_id(raw), _name(raw.get("name")), _count(raw))
        case "group_accept":
            return GroupAccept(_group(raw), _random_id(raw), _name(raw.get("name")))
        case "group_decline":
            return GroupDecline(_group(raw), _random_id(raw))
        case Change.REMOVED.value if "m" not in raw:
            return GroupDismissal(_group(raw), _revision(raw.get("r")), _random_id(raw))
        case "group_closed":
            return GroupClosed(_group(raw), _revision(raw.get("r")))
        case "group_message":
            revision = _revision(raw.get("r"))
            return GroupMessage(_group(raw), _random_id(raw), revision, _reference(raw.get("re")))
        case "group_leave":
            return GroupLeave(_group(raw), _revision(raw.get("r")))
        case "group_state_request":
            return GroupStateRequest(_group(raw), _revision(raw.get("r"), lowest=0))
        case "group_read_receipt":
            return GroupReadReceipt(_group(raw), _ids(raw, RANDOM_ID_BYTES))
        case str(kind) if kind in _CHANGES:
            return _snapshot(raw, Change(kind))
    raise ProtocolError("unknown type")


_CHANGES = frozenset(change.value for change in Change)


def _snapshot(raw: Mapping, change: Change) -> GroupSnapshot:
    revision, rows = _revision(raw.get("r")), raw.get("m")
    if not isinstance(rows, list | tuple) or not 0 < len(rows) <= MAX_MEMBERS:
        raise ProtocolError("invalid list of members")
    members = []
    for row in rows:
        if not isinstance(row, list | tuple) or len(row) < 3:
            raise ProtocolError("invalid member")
        added = _revision(row[2])
        if added > revision:
            raise ProtocolError("member from the future")
        members.append(Member(_id(row[0], ADDRESS_BYTES), _name(row[1]), added))
    if len({member.address for member in members}) != len(members):
        raise ProtocolError("repeated member")
    return GroupSnapshot(change, _group(raw), revision, _name(raw.get("name")), tuple(members))


def _reference(value: object) -> GroupReference | None:
    """An unusable reference is left out. The message itself is still worth reading."""
    if not isinstance(value, Mapping):
        return None
    try:
        author = _id(value.get("a"), ADDRESS_BYTES)
        return GroupReference(_random_id(value), author, read_quote(value.get("q")))
    except ProtocolError:
        return None


def read_quote(value: object) -> str | None:
    """A quotation in one short line, or ``None`` if there is nothing to show."""
    if not isinstance(value, str):
        return None
    return excerpt(value[:MAX_QUOTE_CHARS_READ]) or None


def _group(raw: Mapping) -> str:
    return _id(raw.get("g"), RANDOM_ID_BYTES)


def _random_id(raw: Mapping) -> str:
    return _id(raw.get("i"), RANDOM_ID_BYTES)


def _id(value: object, length: int) -> str:
    if not isinstance(value, bytes) or len(value) != length:
        raise ProtocolError("invalid id")
    return value.hex()


def _revision(value: object, lowest: int = 1) -> int:
    if type(value) is not int or not lowest <= value <= MAX_REVISION:
        raise ProtocolError("invalid revision")
    return value


def _count(raw: Mapping) -> int:
    value = raw.get("n")
    if type(value) is not int or not 1 <= value <= MAX_MEMBERS:
        raise ProtocolError("invalid number of members")
    return value


def _name(value: object) -> str:
    """A name that can be shown in one line. An unusable one is not replaced here."""
    if not isinstance(value, str) or len(value) > 4 * MAX_NAME_LENGTH:
        raise ProtocolError("invalid name")
    name = clean_single_line(value, MAX_NAME_LENGTH)
    if not name:
        raise ProtocolError("empty name")
    return name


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
