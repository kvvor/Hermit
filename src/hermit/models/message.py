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


class ReplyForm(StrEnum):
    """How a direct reply was transmitted. It is part of the LXMF id, so it is never changed."""

    #: The reply fields of LXMF.
    FIELDS = "fields"
    #: A quotation in front of the text, for programs that do not know these fields.
    TEXT = "text"


@dataclass(frozen=True, slots=True)
class Reference:
    """Names the message that another one answers. It is only valid within one conversation."""

    #: LXMF id of a direct message, or the random id of a group message.
    message_id: str
    #: Author of a group message. ``None`` for this profile, and always for direct messages.
    sender_address: str | None = None
    #: What the author of the reply claims that the original says. Nobody has checked it.
    quote: str | None = None


@dataclass(frozen=True, slots=True)
class Original:
    """A message that was answered, as it is stored on this device."""

    id: int
    is_outgoing: bool
    sender_address: str | None
    #: The beginning of the content.
    excerpt: str
    #: Remark of Hermit about a message without readable text.
    note: str | None
    membership_revision: int | None


@dataclass(frozen=True, slots=True)
class Reply:
    """What a message answers."""

    reference: Reference
    #: ``None`` if the original is not in the same conversation on this device.
    original: Original | None
    form: ReplyForm | None = None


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
    reply: Reply | None = None

    @property
    def is_outgoing(self) -> bool:
        return self.direction is Direction.OUTGOING

    @property
    def shared_id(self) -> str | None:
        """The id by which all participants know this message, if it has one already."""
        return self.logical_id or self.protocol_message_id

    @property
    def is_under_way(self) -> bool:
        """Hermit is still trying to deliver it."""
        if self.progress is not None:
            return self.progress.pending > 0
        return self.delivery_status in (
            DeliveryStatus.PENDING,
            DeliveryStatus.DISCOVERING,
            DeliveryStatus.SENDING,
        )

    @property
    def can_be_answered(self) -> bool:
        """An answer only makes sense if others can have the message."""
        if self.shared_id is None:
            return False
        if self.progress is not None:
            return self.progress.failed < self.progress.total
        return self.delivery_status not in (
            DeliveryStatus.PENDING,
            DeliveryStatus.DISCOVERING,
            DeliveryStatus.FAILED,
        )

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
    #: From the reply fields of LXMF. Only the form was checked.
    reply: Reference | None = None


class DeliveryOutcome(StrEnum):
    """Final result reported by the network layer for one send attempt."""

    DELIVERED = "delivered"
    #: Nothing left this device over an established link.
    NOT_SENT = "not_sent"
    #: Data was transmitted, but no proof of delivery came back.
    UNCONFIRMED = "unconfirmed"
    REJECTED = "rejected"
