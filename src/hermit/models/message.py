"""Message data types."""

from dataclasses import dataclass
from enum import StrEnum

from hermit.models.contact import ContactState
from hermit.models.group import GroupState


class Direction(StrEnum):
    INCOMING = "in"
    OUTGOING = "out"


class DeliveryStatus(StrEnum):
    """Application-level state of an outgoing message."""

    PENDING = "PENDING"
    DISCOVERING = "DISCOVERING"
    SENDING = "SENDING"
    DELIVERED = "DELIVERED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"

    @property
    def can_retry(self) -> bool:
        return self in (DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN)


class ReceiptState(StrEnum):
    """What was decided about the read receipt when an incoming message was seen."""

    WITHHELD = "withheld"
    QUEUED = "queued"


@dataclass(frozen=True, slots=True)
class Message:
    """A stored message. All timestamps are UTC epoch seconds."""

    id: int
    protocol_message_id: str | None
    peer_address: str
    direction: Direction
    content: str
    created_at: float
    received_at: float | None
    delivery_status: DeliveryStatus | None
    error_message: str | None
    is_read: bool
    #: Local time at which the delivery of an outgoing message was confirmed.
    delivered_at: float | None = None
    #: Local time at which the read receipt arrived. It is not the time of reading.
    read_at: float | None = None
    #: Author of an incoming group message.
    sender_address: str | None = None
    #: Id of a group message. It is the same for all recipients.
    logical_id: str | None = None
    #: Membership of the group for which the message was written.
    membership_revision: int | None = None
    #: How many members have got an outgoing group message.
    progress: "GroupProgress | None" = None

    @property
    def is_outgoing(self) -> bool:
        return self.direction is Direction.OUTGOING

    @property
    def local_time(self) -> float:
        """Time at which this device sent or received the message."""
        return self.received_at if self.received_at is not None else self.created_at


@dataclass(frozen=True, slots=True)
class GroupProgress:
    """Numbers of recipients of one group message, without its author."""

    total: int
    delivered: int
    read: int
    #: Still on the way.
    pending: int

    @property
    def failed(self) -> int:
        return self.total - self.delivered - self.pending


@dataclass(frozen=True, slots=True)
class MessageRecipient:
    """The state of a group message for one member."""

    id: int
    message_id: int
    address: str
    #: Name at the time of sending.
    display_name: str
    delivery_status: DeliveryStatus
    error_message: str | None
    delivered_at: float | None
    read_at: float | None


@dataclass(frozen=True, slots=True)
class Conversation:
    """Summary of one conversation for the sidebar."""

    peer_address: str
    display_name: str | None
    contact_state: ContactState | None
    last_message: str | None
    last_direction: Direction | None
    last_time: float | None
    unread_count: int
    group_state: GroupState | None = None
    member_count: int | None = None
    #: Name of the author of the last message in a group.
    last_sender: str | None = None


class SignatureState(StrEnum):
    """Result of checking the signature of an incoming LXMF message."""

    VALID = "valid"
    INVALID = "invalid"
    SOURCE_UNKNOWN = "source_unknown"


@dataclass(frozen=True, slots=True)
class IncomingMessage:
    """An incoming protocol message reduced to validated, plain values."""

    source_address: str
    protocol_message_id: str
    text: str
    note: str | None
    sent_at: float | None
    signature: SignatureState
    #: Original LXMF bytes. Needed to verify the signature again later.
    raw: bytes
    #: Data of the Hermit extension, not checked. ``None`` for an ordinary message.
    extension: object | None = None


class DeliveryOutcome(StrEnum):
    """Final result reported by the network layer for one send attempt."""

    DELIVERED = "delivered"
    #: Nothing left this device over an established link.
    NOT_SENT = "not_sent"
    #: Data was transmitted, but no proof of delivery came back.
    UNCONFIRMED = "unconfirmed"
    REJECTED = "rejected"
