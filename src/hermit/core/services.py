"""The services of one open network profile, connected to each other but not to a network."""

import logging
import time
from collections.abc import Callable

from hermit.config.settings import Settings
from hermit.core import protocol
from hermit.core.capabilities import Capabilities
from hermit.core.contact_service import ContactService
from hermit.core.event_outbox import EventOutbox
from hermit.core.events import Event
from hermit.core.messaging_service import MessagingService
from hermit.core.outbound_worker import OutboundTimings, OutboundWorker
from hermit.core.protocol import ProtocolError, ReadReceipt
from hermit.core.receipts import ReceiptService
from hermit.core.transport import MessageTransport
from hermit.models.message import IncomingMessage
from hermit.storage.database import Database
from hermit.storage.repositories import (
    BlockedUserRepository,
    ContactRepository,
    MessageRepository,
    OutboxRepository,
    PeerCapabilityRepository,
    QuarantineRepository,
)

log = logging.getLogger(__name__)


class Services:
    """Usage: :meth:`start`, :meth:`attach` when the network is ready, :meth:`detach` before it
    stops, and :meth:`stop` after it has stopped."""

    def __init__(
        self,
        database: Database,
        own_address: str,
        settings: Callable[[], Settings],
        publish: Callable[[Event], None],
        timings: OutboundTimings | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """``clock`` replaces the clocks of the system in tests."""
        now = clock or time.time
        contacts = ContactRepository(database)
        messages = MessageRepository(database)
        blocked = BlockedUserRepository(database)
        self.capabilities = Capabilities(PeerCapabilityRepository(database), now)
        self.outbound = OutboundWorker(self.capabilities, timings, clock or time.monotonic)
        self.contacts = ContactService(database, contacts, messages, blocked, own_address, publish)
        self.outbox = EventOutbox(
            OutboxRepository(database),
            self.outbound.enqueue,
            self.capabilities,
            self.contacts.is_blocked,
            now,
        )
        self.receipts = ReceiptService(
            database,
            messages,
            self.contacts,
            self.outbox,
            self.capabilities,
            lambda: settings().send_read_receipts,
            publish,
            now,
        )
        self.messaging = MessagingService(
            database,
            contacts,
            messages,
            QuarantineRepository(database),
            blocked,
            lambda: settings().message_policy,
            self.outbound,
            self._handle_event,
            publish,
        )

    # --- Lifecycle --------------------------------------------------------------------------------

    def start(self) -> None:
        self.messaging.start()
        self.outbox.start()

    def attach(self, transport: MessageTransport) -> None:
        self.contacts.attach(transport)
        self.messaging.attach(transport)
        self.outbox.attach()

    def detach(self) -> None:
        self.outbox.detach()
        self.messaging.detach()

    def stop(self) -> None:
        self.outbox.stop()
        self.messaging.stop()

    # --- Called on network threads ----------------------------------------------------------------

    def handle_announce(self, address: str) -> None:
        """An identity became known or a route changed."""
        self.messaging.handle_announce(address)
        self.outbox.peer_seen(address)

    def capabilities_for(self, address: str) -> object | None:
        """Answer the question of a verified user. ``None`` means that there is no answer."""
        return protocol.own_support() if self.messaging.is_welcome(address) else None

    def _handle_event(self, incoming: IncomingMessage, received_at: float) -> None:
        """Handle a verified event of the Hermit protocol. Blocked users never get here."""
        try:
            event = protocol.parse(incoming.extension)
        except ProtocolError as exc:
            log.info("Ignored an event of the Hermit protocol: %s", exc)
            return
        match event:
            case ReadReceipt():
                self.receipts.handle(incoming.source_address, event)
