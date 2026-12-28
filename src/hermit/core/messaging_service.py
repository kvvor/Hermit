"""Sending, receiving and reading messages."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from hermit.config.settings import MessagePolicy
from hermit.core.errors import ValidationError
from hermit.core.events import (
    ConversationsChanged,
    Event,
    InvalidMessageRejected,
    MessageAdded,
    MessageDeleted,
    MessageUpdated,
    QuarantineChanged,
)
from hermit.core.outbound_worker import Alternative, OutboundWorker, Outgoing
from hermit.core.protocol import REPLIES
from hermit.core.transport import MessageTransport, RouteInfo
from hermit.models.contact import ContactState
from hermit.models.message import (
    Conversation,
    DeliveryStatus,
    IncomingMessage,
    Message,
    Reference,
    ReplyForm,
    SignatureState,
)
from hermit.storage.database import Database
from hermit.storage.repositories import (
    BlockedUserRepository,
    ContactRepository,
    MessageRepository,
    QuarantineRepository,
)
from hermit.utils.quotes import limit_bytes, quotation
from hermit.utils.validation import short_address, validate_message_text

log = logging.getLogger(__name__)

NOT_SENT_BEFORE_EXIT = "Hermit was closed before this message was sent."
UNKNOWN_AFTER_EXIT = "Hermit was closed before the delivery was confirmed."
CANNOT_ANSWER = "You cannot reply to this message, because nobody else has it."
ORIGINAL_IS_GONE = "The message that you want to answer no longer exists."
STILL_UNDER_WAY = "This message is still being sent. Wait until that has ended."
#: Quoted instead of a message without text.
NO_TEXT = "[no text]"

# Limits that stop strangers from filling the database.
MAX_REQUESTS = 200
MAX_QUARANTINED = 200
MAX_QUARANTINED_PER_SOURCE = 20
QUARANTINE_SECONDS = 30 * 24 * 60 * 60


@dataclass(frozen=True, slots=True)
class HistoryWindow:
    """A part of a conversation, oldest first."""

    messages: list[Message]
    has_earlier: bool
    has_later: bool


class MessagingService:
    def __init__(
        self,
        database: Database,
        contacts: ContactRepository,
        messages: MessageRepository,
        quarantine: QuarantineRepository,
        blocked: BlockedUserRepository,
        policy: Callable[[], MessagePolicy],
        shares_group_with: Callable[[str], bool],
        outbound: OutboundWorker,
        on_protocol_event: Callable[[IncomingMessage, float], None],
        publish: Callable[[Event], None],
        uses_reply_fields: Callable[[str], None] = lambda _address: None,
    ) -> None:
        self._db = database
        self._contacts = contacts
        self._messages = messages
        self._quarantine = quarantine
        self._blocked = blocked
        self._policy = policy
        self._shares_group_with = shares_group_with
        self._publish = publish
        self._transport: MessageTransport | None = None
        self._incoming_lock = threading.Lock()
        self._outbound = outbound
        #: Gets verified messages with the Hermit extension, and the time of their arrival.
        self._on_protocol_event = on_protocol_event
        #: Gets the author of every message with the reply fields of LXMF.
        self._uses_reply_fields = uses_reply_fields

    # --- Lifecycle ----------------------------------------------------------------------------

    def start(self) -> None:
        """Repair states left by the previous session and start the outbound worker."""
        repaired = self._messages.resolve_interrupted(NOT_SENT_BEFORE_EXIT, UNKNOWN_AFTER_EXIT)
        if repaired:
            log.info("%d unfinished messages of the previous session were updated", repaired)
        self._quarantine.remove_older_than(time.time() - QUARANTINE_SECONDS)
        self._outbound.start()

    def attach(self, transport: MessageTransport) -> None:
        """Connect the running network. Waiting messages continue from here."""
        self._transport = transport
        self._outbound.attach(transport)
        for source in self._quarantine.sources():
            self._recheck_quarantine(source)
            if self._quarantine.count(source):
                transport.request_path(source)

    def detach(self) -> None:
        """Called before the network stops."""
        self._outbound.detach()

    def stop(self) -> None:
        self._outbound.stop()

    # --- Outgoing -------------------------------------------------------------------------------

    def send(self, peer_address: str, text: str, reply_to: int | None = None) -> Message:
        """Store a message and queue it. Returns at once; progress arrives as events.

        ``reply_to`` is the number of a message in the same conversation.
        """
        content = validate_message_text(text)
        self._require_contact(peer_address)
        with self._db.transaction():
            reference = None
            if reply_to is not None:
                reference = Reference(self.answerable(peer_address, reply_to))
            message = self._messages.add_outgoing(
                peer_address, content, time.time(), reply_to=reference
            )
        self._publish(MessageAdded(message))
        self._publish(ConversationsChanged())
        self._outbound.enqueue(self.delivery_of(message))
        return message

    def answerable(self, conversation: str, message_id: int) -> str:
        """Return the shared id of a message in this conversation, or explain what is wrong."""
        original = self._messages.get(message_id)
        if original is None or original.peer_address != conversation:
            raise ValidationError(ORIGINAL_IS_GONE)
        if not original.can_be_answered or original.shared_id is None:
            raise ValidationError(CANNOT_ANSWER)
        return original.shared_id

    def send_first(self, peer_address: str, text: str) -> Message:
        """Write to somebody who is not a contact yet, for example from the list of discoveries.

        The address becomes a contact under its short form, or the answer would be held back like
        the message of a stranger. A name from the network is not used: anybody can choose any.
        """
        validate_message_text(text)
        if not self._blocked.contains(peer_address):
            with self._db.transaction():
                if self._contacts.by_address(peer_address) is None:
                    name = short_address(peer_address)
                    self._contacts.save(peer_address, name, ContactState.ACCEPTED, time.time())
        return self.send(peer_address, text)

    def retry(self, message_id: int) -> bool:
        """Send a failed or uncertain message again with the same protocol id."""
        message = self._messages.get(message_id)
        if message is None:
            return False
        self._require_contact(message.peer_address)
        message = self._messages.restart(message_id)
        if message is None:
            return False
        self._publish(MessageUpdated(message))
        self._outbound.enqueue(self.delivery_of(message))
        return True

    def delivery_of(self, message: Message) -> Outgoing:
        """What the outbound worker needs to send a direct message."""

        def report(status: DeliveryStatus, error: str | None, protocol_id: str | None) -> None:
            updated = self._messages.set_status(message.id, status, error, protocol_id, time.time())
            if updated is not None:
                self._publish(MessageUpdated(updated))

        plain = Outgoing(
            key=("message", message.id),
            address=message.peer_address,
            text=message.content,
            timestamp=message.created_at,
            report=report,
        )
        return plain if message.reply is None else self._as_reply(message, plain)

    def _as_reply(self, message: Message, plain: Outgoing) -> Outgoing:
        """Add what the message answers.

        The names of contacts are private, so the text for other programs does not contain the
        name of the author. With only two people it is clear enough.
        """
        assert message.reply is not None
        reference, original = message.reply.reference, message.reply.original
        # The user may have deleted the original before another attempt. Then it is not quoted.
        quote, as_text = None, message.content
        if original is not None:
            quote = limit_bytes(original.excerpt) or None
            as_text = quotation(original.excerpt or NO_TEXT, None, message.content)
        with_fields = replace(plain, reply_to=Reference(reference.message_id, quote=quote))
        match message.reply.form:
            case ReplyForm.FIELDS:
                return with_fields
            case ReplyForm.TEXT:
                return replace(plain, text=as_text)

        def decided(is_simple: bool) -> None:
            form = ReplyForm.TEXT if is_simple else ReplyForm.FIELDS
            self._messages.set_reply_form(message.id, form)

        return replace(with_fields, alternative=Alternative(REPLIES, as_text), on_form=decided)

    def _require_contact(self, address: str) -> None:
        contact = self._contacts.by_address(address)
        if contact is None or contact.state is not ContactState.ACCEPTED:
            raise ValidationError("Add this address to your contacts before you reply.")
        if self._blocked.contains(address):
            raise ValidationError("You have blocked this user. Unblock them before you write.")

    # --- Incoming (called on network threads) ------------------------------------------------

    def handle_incoming(self, incoming: IncomingMessage) -> None:
        """Store an incoming message before returning.

        LXMF has already confirmed the delivery to the sender at this point, so the message
        is written synchronously instead of being queued in memory.
        """
        if incoming.signature is SignatureState.INVALID:
            log.warning("Discarded a message with an invalid signature")
            self._publish(InvalidMessageRejected())
        elif incoming.signature is SignatureState.SOURCE_UNKNOWN:
            self._hold_back(incoming)
        else:
            with self._incoming_lock:
                self._store(incoming, time.time())

    def handle_announce(self, address: str) -> None:
        """An identity became known or a route changed."""
        self._outbound.wake()
        self._recheck_quarantine(address)

    def _store(self, incoming: IncomingMessage, received_at: float) -> None:
        if incoming.extension is not None:
            # Never shown as a message, even if this version does not understand it.
            if not self._blocked.contains(incoming.source_address):
                self._on_protocol_event(incoming, received_at)
            return
        if not incoming.text and not incoming.note:
            log.info("Ignored an LXMF message without text")
            return
        address = incoming.source_address
        if not self.is_welcome(address):
            return
        if incoming.reply is not None:
            self._uses_reply_fields(address)
        with self._db.transaction():
            if self._contacts.by_address(address) is None:
                if self._contacts.count_strangers() >= MAX_REQUESTS:
                    log.warning("Discarded a message of a stranger: there are too many")
                    return
                everyone = self._policy() is MessagePolicy.EVERYONE
                self._contacts.save(
                    address,
                    short_address(address),
                    ContactState.ACCEPTED if everyone else ContactState.REQUEST,
                    received_at,
                    is_automatic=everyone,
                )
            message = self._messages.add_incoming(
                peer=address,
                protocol_id=incoming.protocol_message_id,
                content=incoming.text,
                note=incoming.note,
                sent_at=incoming.sent_at if incoming.sent_at is not None else received_at,
                received_at=received_at,
                reply_to=incoming.reply,
            )
        if message is None:
            log.info("Ignored a duplicate message")
            return
        log.info("Message %d received", message.id)
        self.publish_added(message)

    def publish_added(self, message: Message) -> None:
        """Announce an incoming message, and that earlier answers to it can now show it."""
        self._publish(MessageAdded(message))
        for reply in self._messages.replies_to(message):
            self._publish(MessageUpdated(reply))
        self._publish(ConversationsChanged())

    def is_welcome(self, address: str) -> bool:
        """Apply the privacy settings to the sender of a direct message or an invitation.

        The message has already reached this computer, and LXMF has confirmed that to the
        sender. All that Hermit can do is to discard it.
        """
        if self._blocked.contains(address):
            return False
        if self._policy() is not MessagePolicy.CONTACTS:
            return True
        contact = self._contacts.by_address(address)
        return contact is not None and contact.state is ContactState.ACCEPTED

    def may_reach(self, address: str) -> bool:
        """True if something from this address can be of interest, at least for a group."""
        return self.is_welcome(address) or (
            self._shares_group_with(address) and not self._blocked.contains(address)
        )

    # --- Quarantine ---------------------------------------------------------------------------

    def _hold_back(self, incoming: IncomingMessage) -> None:
        source = incoming.source_address
        if not self.may_reach(source):
            return
        if (
            self._quarantine.count() >= MAX_QUARANTINED
            or self._quarantine.count(source) >= MAX_QUARANTINED_PER_SOURCE
        ):
            log.warning("Discarded an unverified message: the limit is reached")
            return
        if self._quarantine.add(incoming.protocol_message_id, source, incoming.raw, time.time()):
            log.info("A message is held back until its sender can be verified")
            self._publish(QuarantineChanged(self._quarantine.count()))
        if self._transport is not None:
            self._transport.request_path(source)
        # The identity may have arrived between the signature check and this point.
        self._recheck_quarantine(source)

    def _recheck_quarantine(self, source: str) -> None:
        transport = self._transport
        if transport is None:
            return
        with self._incoming_lock:
            entries = self._quarantine.from_source(source)
            changed = False
            for entry_id, raw, received_at in entries:
                incoming = transport.verify(raw)
                if incoming.signature is SignatureState.SOURCE_UNKNOWN:
                    continue
                changed = True
                with self._db.transaction():
                    self._quarantine.remove(entry_id)
                    if incoming.signature is SignatureState.VALID:
                        self._store(incoming, received_at)
                if incoming.signature is SignatureState.INVALID:
                    log.warning("Discarded a held back message with an invalid signature")
                    self._publish(InvalidMessageRejected())
        if changed:
            self._publish(QuarantineChanged(self._quarantine.count()))

    def quarantined_count(self) -> int:
        return self._quarantine.count()

    # --- Reading ----------------------------------------------------------------------------------

    def unfinished_count(self) -> int:
        """Messages to people and groups that are still waiting or on their way."""
        return self._messages.count_unfinished()

    def conversations(self) -> list[Conversation]:
        return self._messages.conversations()

    def history(self, peer: str, limit: int, before: Message | None = None) -> list[Message]:
        return self._messages.page(peer, limit, before)

    def history_after(self, peer: str, limit: int, after: Message) -> list[Message]:
        return self._messages.page_after(peer, limit, after)

    def message(self, message_id: int) -> Message | None:
        return self._messages.get(message_id)

    def history_around(self, peer: str, message_id: int, limit: int) -> HistoryWindow | None:
        """A part of the conversation with this message about in the middle, oldest first.

        ``None`` if the message is not in this conversation.
        """
        message = self._messages.get(message_id)
        if message is None or message.peer_address != peer:
            return None
        half = limit // 2
        # One more than needed shows whether there are others.
        before = self._messages.page(peer, half + 1, message)
        after = self._messages.page_after(peer, half + 1, message)
        return HistoryWindow(
            [*before[-half:], message, *after[:half]],
            has_earlier=len(before) > half,
            has_later=len(after) > half,
        )

    def delete(self, message_id: int) -> None:
        """Delete one message on this device. Nobody else is told, and their copies stay."""
        with self._db.transaction():
            message = self._messages.get(message_id)
            if message is None:
                return
            if message.is_under_way:
                raise ValidationError(STILL_UNDER_WAY)
            replies = self._messages.replies_to(message)
            self._messages.delete(message_id)
        self._publish(MessageDeleted(message))
        for reply in replies:
            updated = self._messages.get(reply.id)
            if updated is not None:
                self._publish(MessageUpdated(updated))
        self._publish(ConversationsChanged())

    def mark_read(self, peer: str) -> None:
        if self._messages.mark_read(peer):
            self._publish(ConversationsChanged())

    def route_info(self, address: str) -> RouteInfo:
        """Current knowledge about an address. This is not an online indicator."""
        return self._transport.route_info(address) if self._transport else RouteInfo()
