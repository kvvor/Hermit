"""Read receipts.

A receipt says that the message was visible on the screen of the recipient. It is sent only if
the user has allowed it, and never for a message that was seen while it was not allowed. Only
the author of a message gets it, also in a group.
"""

import logging
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence

from hermit.core.capabilities import Capabilities
from hermit.core.contact_service import ContactService
from hermit.core.event_outbox import EventOutbox
from hermit.core.events import Event, MessageUpdated
from hermit.core.group_service import GroupService
from hermit.core.protocol import MAX_RECEIPT_IDS, RECEIPTS, GroupReadReceipt, ReadReceipt
from hermit.models.group import conversation_of, group_id_of
from hermit.models.message import Message, ReceiptState
from hermit.storage.database import Database
from hermit.storage.group_repository import RecipientRepository
from hermit.storage.repositories import MessageRepository

log = logging.getLogger(__name__)

#: Messages that become visible within this time share one receipt.
BATCH_SECONDS = 1.5
#: Minimum time between two receipts for the same user.
MIN_INTERVAL_SECONDS = 5.0
LIFETIME_SECONDS = 7 * 24 * 60 * 60

#: The author of messages, and the group in which they were written.
type _Author = tuple[str, str | None]


class ReceiptService:
    def __init__(
        self,
        database: Database,
        messages: MessageRepository,
        recipients: RecipientRepository,
        contacts: ContactService,
        groups: GroupService,
        outbox: EventOutbox,
        capabilities: Capabilities,
        is_enabled: Callable[[], bool],
        publish: Callable[[Event], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = database
        self._messages = messages
        self._recipients = recipients
        self._contacts = contacts
        self._groups = groups
        self._outbox = outbox
        self._capabilities = capabilities
        self._is_enabled = is_enabled
        self._publish = publish
        self._clock = clock
        self._next_receipt: dict[_Author, float] = {}

    # --- Own receipts -----------------------------------------------------------------------------

    def messages_seen(self, message_ids: Iterable[int]) -> None:
        """The user can see these messages. The interface has checked that the window is active.

        The decision about a message is made once. If receipts are off now, the sender will not
        be told later either.
        """
        enabled = self._is_enabled()
        seen: dict[_Author, list[Message]] = defaultdict(list)
        with self._db.transaction():
            for message in self._messages.without_receipt(message_ids):
                if message.sender_address is not None:
                    group_id = group_id_of(message.peer_address)
                    seen[message.sender_address, group_id].append(message)
                # The messages of a request stay undecided until the user accepts the sender.
                elif self._contacts.is_accepted(message.peer_address):
                    seen[message.peer_address, None].append(message)
            for author, messages in seen.items():
                allowed = enabled and self._may_know(author)
                state = ReceiptState.QUEUED if allowed else ReceiptState.WITHHELD
                self._messages.set_receipt_state([message.id for message in messages], state)
                if allowed:
                    self._queue(author, [message for message in messages if _id_of(message)])
        if seen and enabled:
            self._outbox.wake()

    def _may_know(self, author: _Author) -> bool:
        """Former members of a group do not learn what is read there."""
        address, group_id = author
        return group_id is None or (
            self._groups.is_member(group_id, address) and not self._contacts.is_blocked(address)
        )

    def _queue(self, author: _Author, messages: Sequence[Message]) -> None:
        """Add the ids to the receipt that is waiting, or start a new one."""
        address, group_id = author
        topic = "receipts" if group_id is None else f"receipts:{group_id}"
        ids = [_id_of(message) for message in messages]

        def receipt(message_ids: Iterable[str]) -> ReadReceipt | GroupReadReceipt:
            if group_id is None:
                return ReadReceipt(tuple(message_ids))
            return GroupReadReceipt(group_id, tuple(message_ids))

        waiting = self._outbox.unsent(address, topic)
        if waiting is not None:
            entry_id, event = waiting
            combined = tuple(dict.fromkeys((*event.message_ids, *ids)))
            if len(combined) <= MAX_RECEIPT_IDS:
                self._outbox.change(entry_id, receipt(combined))
                return
            # The waiting one is full. It is sent as it is.
        now = self._clock()
        for start in range(0, len(ids), MAX_RECEIPT_IDS):
            due = max(now + BATCH_SECONDS, self._next_receipt.get(author, 0.0))
            self._next_receipt[author] = due + MIN_INTERVAL_SECONDS
            self._outbox.add(
                address,
                RECEIPTS,
                receipt(ids[start : start + MAX_RECEIPT_IDS]),
                lifetime=LIFETIME_SECONDS,
                delay=due - now,
                topic=topic,
            )

    def disabled(self) -> None:
        """The user has switched receipts off. Those that are still waiting are not sent."""
        self._outbox.discard(feature=RECEIPTS)

    # --- Receipts of others -----------------------------------------------------------------------

    def handle(self, source: str, receipt: ReadReceipt) -> None:
        """Apply a receipt. ``source`` is the verified sender of the LXMF message.

        Only messages that were sent to exactly this address are changed. Everything else, such
        as an id of somebody else's message or a repetition, has no effect.
        """
        self._capabilities.used_by(source, RECEIPTS)
        updated = self._messages.mark_read_by_peer(source, receipt.message_ids, self._clock())
        log.info("A receipt confirmed %d of %d messages", len(updated), len(receipt.message_ids))
        for message in updated:
            self._publish(MessageUpdated(message))

    def handle_group(self, source: str, receipt: GroupReadReceipt) -> None:
        """Apply the receipt of one member. It only counts for messages sent to that member."""
        changed = self._recipients.mark_read(
            conversation_of(receipt.group_id), source, receipt.message_ids, self._clock()
        )
        log.info("A receipt confirmed %d of %d messages", len(changed), len(receipt.message_ids))
        for message_id in changed:
            message = self._messages.get(message_id)
            if message is not None:
                self._publish(MessageUpdated(message))

    def are_unavailable(self, address: str) -> bool:
        """True if the program of this user is known not to send receipts at all."""
        return self._capabilities.supports(address, RECEIPTS) is False


def _id_of(message: Message) -> str | None:
    """The id by which the author knows the message."""
    return message.logical_id or message.protocol_message_id
