"""The services of one open network profile, connected to each other but not to a network."""

import logging
import time
from collections.abc import Callable

from hermit.config.settings import Settings
from hermit.core import protocol
from hermit.core.access_service import AccessService
from hermit.core.capabilities import Capabilities
from hermit.core.contact_service import ContactService
from hermit.core.discovery_service import DiscoveryService
from hermit.core.event_outbox import EventOutbox
from hermit.core.events import Event
from hermit.core.group_messages import GroupMessages
from hermit.core.group_service import GroupService
from hermit.core.messaging_service import (
    NOT_SENT_BEFORE_EXIT,
    UNKNOWN_AFTER_EXIT,
    MessagingService,
)
from hermit.core.outbound_worker import OutboundTimings, OutboundWorker
from hermit.core.protocol import (
    GROUPS,
    REPLIES,
    GroupAccept,
    GroupClosed,
    GroupDecline,
    GroupDismissal,
    GroupInvite,
    GroupLeave,
    GroupMessage,
    GroupReadReceipt,
    GroupSnapshot,
    GroupStateRequest,
    ProtocolError,
    ReadReceipt,
)
from hermit.core.receipts import ReceiptService
from hermit.core.transport import MessageTransport
from hermit.models.message import IncomingMessage, SignatureState
from hermit.storage.database import Database
from hermit.storage.group_repository import (
    GroupRepository,
    HeldMessageRepository,
    RecipientRepository,
)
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
        self.discovery = DiscoveryService(database, own_address, settings, publish, now)
        #: Only used if this profile hosts a private network.
        self.access = AccessService(database, self.contacts.is_blocked, publish, now)
        self.outbox = EventOutbox(
            OutboxRepository(database),
            self.outbound.enqueue,
            self.capabilities,
            self.contacts.is_blocked,
            now,
        )
        groups, recipients = GroupRepository(database), RecipientRepository(database)
        self.groups = GroupService(
            database,
            groups,
            messages,
            self.contacts,
            self.outbox,
            own_address,
            lambda: settings().display_name,
            lambda: settings().max_group_members,
            lambda address: self.messaging.is_welcome(address),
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
            self.groups.shares_group_with,
            self.outbound,
            self._handle_event,
            publish,
            self.capabilities.uses_reply_fields,
        )
        self.group_messages = GroupMessages(
            database,
            groups,
            messages,
            recipients,
            HeldMessageRepository(database),
            self.groups,
            self.contacts,
            self.messaging,
            self.outbound,
            publish,
            now,
        )
        self.receipts = ReceiptService(
            database,
            messages,
            recipients,
            self.contacts,
            self.groups,
            self.outbox,
            self.capabilities,
            lambda: settings().send_read_receipts,
            publish,
            now,
        )

    # --- Lifecycle --------------------------------------------------------------------------------

    def start(self) -> None:
        self.group_messages.start(NOT_SENT_BEFORE_EXIT, UNKNOWN_AFTER_EXIT)
        self.messaging.start()
        self.outbox.start()
        self.discovery.start()

    def attach(self, transport: MessageTransport) -> None:
        self.contacts.attach(transport)
        self.messaging.attach(transport)
        self.groups.attach()
        self.outbox.attach()

    def detach(self) -> None:
        self.outbox.detach()
        self.messaging.detach()

    def stop(self) -> None:
        self.discovery.stop()
        self.outbox.stop()
        self.messaging.stop()

    # --- Called on network threads ----------------------------------------------------------------

    def handle_incoming(self, incoming: IncomingMessage) -> None:
        self.messaging.handle_incoming(incoming)
        if incoming.signature is SignatureState.VALID:
            # In a private network this may be the only sign that the sender is online again.
            self.outbox.peer_seen(incoming.source_address)

    def handle_announce(self, address: str) -> None:
        """An identity became known or a route changed."""
        self.messaging.handle_announce(address)
        self.outbox.peer_seen(address)

    def capabilities_for(self, address: str) -> object | None:
        """Answer the question of a verified user. ``None`` means that there is no answer."""
        return protocol.own_support() if self.messaging.may_reach(address) else None

    def _handle_event(self, incoming: IncomingMessage, received_at: float) -> None:
        """Handle a verified event of the Hermit protocol. Blocked users never get here."""
        try:
            event = protocol.parse(incoming.extension)
        except ProtocolError as exc:
            log.info("Ignored an event of the Hermit protocol: %s", exc)
            return
        source = incoming.source_address
        match event:
            case ReadReceipt():
                self.receipts.handle(source, event)
                return
            case GroupMessage():
                if event.reply_to is not None:
                    self.capabilities.used_by(source, REPLIES)
                self.group_messages.handle(incoming, event, received_at)
            case GroupReadReceipt():
                self.receipts.handle_group(source, event)
            case GroupInvite():
                self.groups.handle_invite(source, event)
            case GroupAccept():
                self.groups.handle_accept(source, event)
            case GroupDecline():
                self.groups.handle_decline(source, event)
            case GroupSnapshot():
                self.groups.handle_snapshot(source, event)
            case GroupDismissal():
                self.groups.handle_dismissal(source, event)
            case GroupClosed():
                self.groups.handle_closed(source, event)
            case GroupLeave():
                self.groups.handle_leave(source, event)
            case GroupStateRequest():
                self.groups.handle_state_request(source, event)
        if self.groups.has_to_do_with(event.group_id, source):
            self.capabilities.used_by(source, GROUPS)
