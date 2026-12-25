"""Read receipts for direct messages.

A receipt says that the message was visible on the screen of the recipient. It is sent only if
the user has allowed it, and never for a message that was seen while it was not allowed.
"""

import logging
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence

from hermit.core.capabilities import Capabilities
from hermit.core.contact_service import ContactService
from hermit.core.event_outbox import EventOutbox
from hermit.core.events import Event, MessageUpdated
from hermit.core.protocol import MAX_RECEIPT_IDS, RECEIPTS, ReadReceipt
from hermit.models.message import Message, ReceiptState
from hermit.storage.database import Database
from hermit.storage.repositories import MessageRepository

log = logging.getLogger(__name__)

#: Messages that become visible within this time share one receipt.
BATCH_SECONDS = 1.5
#: Minimum time between two receipts for the same user.
MIN_INTERVAL_SECONDS = 5.0
LIFETIME_SECONDS = 7 * 24 * 60 * 60

_TOPIC = "receipts"


class ReceiptService:
    def __init__(
        self,
        database: Database,
        messages: MessageRepository,
        contacts: ContactService,
        outbox: EventOutbox,
        capabilities: Capabilities,
        is_enabled: Callable[[], bool],
        publish: Callable[[Event], None],
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._db = database
        self._messages = messages
        self._contacts = contacts
        self._outbox = outbox
        self._capabilities = capabilities
        self._is_enabled = is_enabled
        self._publish = publish
        self._clock = clock
        self._next_receipt: dict[str, float] = {}

    # --- Own receipts -----------------------------------------------------------------------------

    def messages_seen(self, message_ids: Iterable[int]) -> None:
        """The user can see these messages. The interface has checked that the window is active.

        The decision about a message is made once. If receipts are off now, the sender will not
        be told later either.
        """
        enabled = self._is_enabled()
        seen: dict[str, list[Message]] = defaultdict(list)
        with self._db.transaction():
            for message in self._messages.without_receipt(message_ids):
                # The messages of a request stay undecided until the user accepts the sender.
                if self._contacts.is_accepted(message.peer_address):
                    seen[message.peer_address].append(message)
            for address, messages in seen.items():
                state = ReceiptState.QUEUED if enabled else ReceiptState.WITHHELD
                self._messages.set_receipt_state([message.id for message in messages], state)
                if enabled:
                    ids = [m.protocol_message_id for m in messages if m.protocol_message_id]
                    self._queue(address, ids)
        if seen and enabled:
            self._outbox.wake()

    def _queue(self, address: str, ids: Sequence[str]) -> None:
        """Add the ids to the receipt that is waiting, or start a new one."""
        waiting = self._outbox.unsent(address, _TOPIC)
        if waiting is not None:
            entry_id, event = waiting
            combined = tuple(dict.fromkeys((*event.message_ids, *ids)))
            if len(combined) <= MAX_RECEIPT_IDS:
                self._outbox.change(entry_id, ReadReceipt(combined))
                return
            # The waiting one is full. It is sent as it is.
        now = self._clock()
        for start in range(0, len(ids), MAX_RECEIPT_IDS):
            due = max(now + BATCH_SECONDS, self._next_receipt.get(address, 0.0))
            self._next_receipt[address] = due + MIN_INTERVAL_SECONDS
            self._outbox.add(
                address,
                RECEIPTS,
                ReadReceipt(tuple(ids[start : start + MAX_RECEIPT_IDS])),
                lifetime=LIFETIME_SECONDS,
                delay=due - now,
                topic=_TOPIC,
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
        self._capabilities.confirm(source, RECEIPTS)
        updated = self._messages.mark_read_by_peer(source, receipt.message_ids, self._clock())
        log.info("A receipt confirmed %d of %d messages", len(updated), len(receipt.message_ids))
        for message in updated:
            self._publish(MessageUpdated(message))

    def are_unavailable(self, address: str) -> bool:
        """True if the program of this user is known not to send receipts at all."""
        return self._capabilities.supports(address, RECEIPTS) is False
