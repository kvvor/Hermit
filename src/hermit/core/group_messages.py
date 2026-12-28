"""Messages in groups.

There is no group key and no server. A message is sent to every member separately, each time
encrypted for exactly that member. The effort therefore grows with the number of members. All
copies have the same random id, so every program shows one message.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import replace

from hermit.core import protocol
from hermit.core.contact_service import ContactService
from hermit.core.errors import ValidationError
from hermit.core.events import ConversationsChanged, Event, MessageAdded, MessageUpdated
from hermit.core.group_service import GroupService, new_id
from hermit.core.messaging_service import NO_TEXT, MessagingService
from hermit.core.outbound_worker import Alternative, OutboundWorker, Outgoing
from hermit.core.protocol import GROUPS, REPLIES, GroupMessage, GroupReference
from hermit.models.group import Group, GroupMember, GroupState, MemberState, group_id_of
from hermit.models.message import (
    DeliveryStatus,
    IncomingMessage,
    Message,
    MessageRecipient,
    Original,
    Reference,
)
from hermit.storage.database import Database
from hermit.storage.group_repository import (
    GroupRepository,
    HeldMessage,
    HeldMessageRepository,
    RecipientRepository,
)
from hermit.storage.repositories import MessageRepository
from hermit.utils.quotes import limit_bytes, quotation
from hermit.utils.validation import validate_message_text

log = logging.getLogger(__name__)

NOT_JOINED = "You are not a member of this group."
JOINING = "Waiting for the owner of the group to confirm that you have joined."
LEFT = "You have left this group."
REMOVED = "You are no longer a member of this group."
CLOSED = "The owner has closed this group."
NOBODY = "Nobody else has joined this group yet."
UNCERTAIN = (
    "The members of this group have changed. You can write again when the owner has confirmed "
    "who belongs to it."
)
NOT_A_MEMBER = "No longer a member of this group."
BLOCKED = "You have blocked this user."
#: Quoted for a member who has joined after the original was written.
NOT_FOR_NEW_MEMBERS = "[a message from before you joined]"

# Limits that stop others from filling the database with messages that cannot be shown yet.
MAX_HELD = 200
MAX_HELD_PER_SENDER = 50
HELD_SECONDS = 30 * 24 * 60 * 60

_OBSTACLES = {
    GroupState.INVITED: NOT_JOINED,
    GroupState.JOINING: JOINING,
    GroupState.LEFT: LEFT,
    GroupState.REMOVED: REMOVED,
    GroupState.CLOSED: CLOSED,
}


class GroupMessages:
    def __init__(
        self,
        database: Database,
        groups: GroupRepository,
        messages: MessageRepository,
        recipients: RecipientRepository,
        held: HeldMessageRepository,
        service: GroupService,
        contacts: ContactService,
        messaging: MessagingService,
        outbound: OutboundWorker,
        publish: Callable[[Event], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = database
        self._groups = groups
        self._messages = messages
        self._recipients = recipients
        self._held = held
        self._service = service
        self._contacts = contacts
        self._messaging = messaging
        self._outbound = outbound
        self._publish = publish
        self._clock = clock
        service.on_membership = self.release

    def start(self, not_sent_reason: str, unknown_reason: str) -> None:
        """Repair states left by the previous session."""
        self._recipients.resolve_interrupted(not_sent_reason, unknown_reason)
        self._held.remove_older_than(self._clock() - HELD_SECONDS)

    # --- Outgoing ---------------------------------------------------------------------------------

    def obstacle(self, group_id: str) -> str | None:
        """Why nothing can be sent to the group at the moment, or ``None``."""
        group = self._groups.get(group_id)
        if group is None:
            return NOT_JOINED
        if group.state is not GroupState.ACTIVE:
            return _OBSTACLES[group.state]
        if group.is_uncertain:
            return UNCERTAIN
        return None if self._others(group) else NOBODY

    def send(self, group_id: str, text: str, reply_to: int | None = None) -> Message:
        """Store one message and queue it for every member who belongs to the group now.

        ``reply_to`` is the number of a message of this group.
        """
        content = validate_message_text(text)
        with self._db.transaction():
            obstacle, group = self.obstacle(group_id), self._groups.get(group_id)
            if obstacle is not None or group is None:
                raise ValidationError(obstacle or NOT_JOINED)
            reference = None
            if reply_to is not None:
                shared_id = self._messaging.answerable(group.conversation, reply_to)
                original = self._messages.get(reply_to)
                assert original is not None
                reference = Reference(shared_id, original.sender_address)
            message = self._messages.add_outgoing(
                group.conversation, content, self._clock(), new_id(), group.revision, reference
            )
            names = self._service.names(group_id)
            for member in self._others(group):
                self._recipients.add(message.id, member.address, names[member.address])
            message = self._messages.get(message.id)
            assert message is not None
        self._publish(MessageAdded(message))
        self._publish(ConversationsChanged())
        for recipient in self._recipients.of_message(message.id):
            self._outbound.enqueue(self._delivery_of(message, recipient))
        return message

    def retry(self, message_id: int) -> bool:
        """Send a message again to those who did not get it, if they are still members."""
        message = self._messages.get(message_id)
        group_id = group_id_of(message.peer_address) if message is not None else None
        if message is None or group_id is None:
            return False
        restarted, refusal = [], None
        with self._db.transaction():
            for recipient in self._recipients.of_message(message_id):
                if recipient.delivery_status not in (DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN):
                    continue
                reason = self._refusal(group_id, recipient.address)
                if reason is not None:
                    refusal = refusal or reason
                elif self._recipients.restart(recipient.id):
                    restarted.append(recipient)
        if not restarted:
            if refusal is not None:
                raise ValidationError(refusal)
            return False
        self._publish_update(message_id)
        for recipient in restarted:
            self._outbound.enqueue(self._delivery_of(message, recipient))
        return True

    def recipients(self, message_id: int) -> list[MessageRecipient]:
        return self._recipients.of_message(message_id)

    def _others(self, group: Group) -> list[GroupMember]:
        """Everybody who gets a message. Blocked members are left out."""
        return [
            member
            for member in self._groups.members(group.id, MemberState.ACTIVE)
            if not self._service.is_own_address(member.address)
            and not self._contacts.is_blocked(member.address)
        ]

    def _refusal(self, group_id: str, address: str) -> str | None:
        """Checked again directly before each delivery, because members can change meanwhile."""
        group, member = self._groups.get(group_id), self._groups.member(group_id, address)
        if group is None:
            return NOT_JOINED
        if group.state is not GroupState.ACTIVE:
            return _OBSTACLES[group.state]
        if member is None or member.state is not MemberState.ACTIVE:
            return NOT_A_MEMBER
        if self._contacts.is_blocked(address):
            return BLOCKED
        return UNCERTAIN if group.is_uncertain else None

    def _delivery_of(self, message: Message, recipient: MessageRecipient) -> Outgoing:
        group_id = group_id_of(message.peer_address)
        assert group_id is not None and message.logical_id is not None
        assert message.membership_revision is not None

        def report(status: DeliveryStatus, error: str | None, protocol_id: str | None) -> None:
            now = self._clock()
            if self._recipients.set_status(recipient.id, status, error, protocol_id, now):
                self._publish_update(message.id)

        event = GroupMessage(group_id, message.logical_id, message.membership_revision)
        plain = Outgoing(
            key=("recipient", recipient.id),
            address=recipient.address,
            text=message.content,
            timestamp=message.created_at,
            report=report,
            extension=protocol.encode(event),
            requires=GROUPS,
            refusal=lambda: self._refusal(group_id, recipient.address),
        )
        if message.reply is None:
            return plain
        reference, original = message.reply.reference, message.reply.original
        author = reference.sender_address or self._service.own_address
        quote, name, as_text = None, None, message.content
        if original is not None and self._had_original(group_id, recipient.address, original):
            quote = original.excerpt or NO_TEXT
            # The name that the group knows. The own name for a contact is nobody's business.
            member = self._groups.member(group_id, author)
            name = member.display_name if member is not None else None
        if original is not None:
            as_text = quotation(quote or NOT_FOR_NEW_MEMBERS, name, message.content)
        shown = limit_bytes(quote) if quote is not None else None
        reply_to = GroupReference(reference.message_id, author, shown)
        return replace(
            plain,
            extension=protocol.encode(replace(event, reply_to=reply_to)),
            # The members get the same message, so its id and not its form tells them apart.
            alternative=Alternative(REPLIES, as_text, plain.extension),
        )

    def _had_original(self, group_id: str, address: str, original: Original) -> bool:
        """True if somebody belonged to the group when a message was written.

        Others get the reference without a quotation: the message was never meant for them.
        """
        if original.is_outgoing:
            recipients = self._recipients.of_message(original.id)
            if all(recipient.address != address for recipient in recipients):
                return False
        member = self._groups.member(group_id, address)
        return (
            member is not None
            and member.added_revision is not None
            and original.membership_revision is not None
            and member.added_revision <= original.membership_revision
        )

    def _publish_update(self, message_id: int) -> None:
        message = self._messages.get(message_id)
        if message is not None:
            self._publish(MessageUpdated(message))

    # --- Incoming (called on network threads) -----------------------------------------------------

    def handle(self, incoming: IncomingMessage, event: GroupMessage, received_at: float) -> None:
        """Show a message if its verified sender is a member of the group."""
        if not incoming.text and not incoming.note:
            return
        source = incoming.source_address
        candidate = HeldMessage(
            id=0,
            group_id=event.group_id,
            sender_address=source,
            protocol_message_id=incoming.protocol_message_id,
            logical_id=event.message_id,
            revision=event.revision,
            content=incoming.text,
            note=incoming.note,
            sent_at=incoming.sent_at if incoming.sent_at is not None else received_at,
            received_at=received_at,
            **self._reference_of(event),
        )
        with self._db.transaction():
            group = self._groups.get(event.group_id)
            if group is None or group.state not in (GroupState.JOINING, GroupState.ACTIVE):
                log.info("Ignored a message for a group in which this profile is not a member")
                return
            is_newer = event.revision > group.revision and not self._service.is_owner(group)
            if group.state is GroupState.ACTIVE and not is_newer:
                self._store(group, candidate)
                return
            # The author was perhaps added by a change that has not arrived here yet.
            self._hold(candidate)
            is_active = group.state is GroupState.ACTIVE
        # What an unknown sender says about the list must not stop this profile from writing.
        if is_active and self._is_member(event.group_id, source):
            self._service.heard_of(event.group_id, event.revision)
        self._service.request_state(event.group_id)

    def _reference_of(self, event: GroupMessage) -> dict[str, str | None]:
        """The own messages have no author in the database."""
        reference = event.reply_to
        if reference is None or reference.message_id == event.message_id:
            return {}
        is_own = self._service.is_own_address(reference.author_address)
        return {
            "reply_id": reference.message_id,
            "reply_sender": None if is_own else reference.author_address,
            "reply_quote": reference.quote,
        }

    def release(self, group_id: str) -> None:
        """The members were confirmed, or the group has ended. Look at the held messages."""
        with self._db.transaction():
            group = self._groups.get(group_id)
            if group is None:
                return
            if group.state not in (GroupState.JOINING, GroupState.ACTIVE):
                self._held.remove_group(group_id)
                return
            if group.state is GroupState.JOINING:
                return
            for held in self._held.of_group(group_id):
                if held.revision <= group.revision:
                    self._held.remove(held.id)
                    self._store(group, held)

    def _is_member(self, group_id: str, address: str) -> bool:
        member = self._groups.member(group_id, address)
        return member is not None and member.state is MemberState.ACTIVE

    def _hold(self, message: HeldMessage) -> None:
        if (
            self._held.count(message.group_id) >= MAX_HELD
            or self._held.count(message.group_id, message.sender_address) >= MAX_HELD_PER_SENDER
        ):
            log.warning("Discarded a group message of an unknown membership: limit reached")
        elif self._held.add(message):
            log.info("A group message is held back until the owner confirms the members")

    def _store(self, group: Group, received: HeldMessage) -> None:
        if not self._is_member(group.id, received.sender_address):
            log.info("Ignored a group message of somebody who is not a member")
            return
        message = self._messages.add_incoming(
            peer=group.conversation,
            protocol_id=received.protocol_message_id,
            content=received.content,
            note=received.note,
            sent_at=received.sent_at,
            received_at=received.received_at,
            sender=received.sender_address,
            logical_id=received.logical_id,
            revision=received.revision,
            reply_to=received.reply_to,
        )
        if message is None:
            log.info("Ignored a duplicate group message")
            return
        log.info("Group message %d received", message.id)
        self._messaging.publish_added(message)
