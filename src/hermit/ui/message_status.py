"""How the state of an outgoing message is shown: an icon, a word and an explanation.

There is no state "sent". For a direct message LXMF reports either a confirmed delivery or that
it is still trying, so a single check would claim something that nobody knows.
"""

from dataclasses import dataclass

from hermit.models.message import DeliveryStatus, Message, MessageRecipient
from hermit.ui import strings
from hermit.ui.formatting import date_and_time
from hermit.ui.theme import COLORS


@dataclass(frozen=True, slots=True)
class MessageStatus:
    icon: str
    tint: str
    text: str
    tooltip: str


_MUTED = COLORS.text_on_bubble_out
_ICONS = {
    DeliveryStatus.PENDING: ("clock", _MUTED),
    DeliveryStatus.DISCOVERING: ("clock", _MUTED),
    DeliveryStatus.SENDING: ("clock", _MUTED),
    DeliveryStatus.DELIVERED: ("checks", _MUTED),
    DeliveryStatus.FAILED: ("warning", COLORS.error_on_bubble_out),
    DeliveryStatus.UNKNOWN: ("question", COLORS.connecting),
}


def status_of(message: Message, *, receipts_unavailable: bool = False) -> MessageStatus | None:
    """Return ``None`` for an incoming message."""
    status = message.delivery_status
    if status is None:
        return None
    if message.progress is not None:
        # One tick must not suggest that everybody has got the message, so there are numbers.
        icon, tint = _ICONS[status]
        if message.progress.read == message.progress.total:
            tint = COLORS.accent_bright
        tooltip = strings.GROUP_PROGRESS_TOOLTIP.format(hint=strings.GROUP_PROGRESS_HINT)
        return MessageStatus(icon, tint, strings.progress_text(message.progress), tooltip)
    if message.read_at is not None:
        received = strings.RECEIPT_RECEIVED.format(time=date_and_time(message.read_at))
        return MessageStatus("checks", COLORS.accent_bright, strings.READ, received)
    lines = [strings.DELIVERY_TOOLTIPS[status]]
    if status is DeliveryStatus.DELIVERED:
        if message.delivered_at is not None:
            time = date_and_time(message.delivered_at)
            lines = [strings.DELIVERY_CONFIRMED.format(time=time)]
        if receipts_unavailable:
            lines.append(strings.RECEIPTS_UNAVAILABLE)
    return MessageStatus(*_ICONS[status], strings.DELIVERY[status], " ".join(lines))


def status_of_recipient(recipient: MessageRecipient) -> MessageStatus:
    """The state of a group message for one member, for a dark background."""
    status = recipient.delivery_status
    if recipient.read_at is not None:
        time = date_and_time(recipient.read_at)
        text = f"{strings.READ} · {time}"
        tooltip = strings.RECEIPT_RECEIVED.format(time=time)
        return MessageStatus("checks", COLORS.accent_bright, text, tooltip)
    icon, tint = _ICONS[status]
    if status is DeliveryStatus.FAILED:
        tint = COLORS.error
    text = tooltip = strings.DELIVERY[status]
    if status is DeliveryStatus.DELIVERED and recipient.delivered_at is not None:
        time = date_and_time(recipient.delivered_at)
        text, tooltip = f"{text} · {time}", strings.DELIVERY_CONFIRMED.format(time=time)
    elif recipient.error_message:
        text = tooltip = recipient.error_message
    return MessageStatus(icon, tint, text, tooltip)
