"""Test doubles. They are only used in unit and UI tests, never by production code."""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from RNS.vendor import umsgpack

from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.config.settings import MessagePolicy, Settings
from hermit.core import protocol
from hermit.core import services as core_services
from hermit.core.messaging_service import MessagingService
from hermit.core.outbound_worker import OutboundTimings
from hermit.core.transport import RouteInfo
from hermit.models.message import DeliveryOutcome, IncomingMessage, Reference, SignatureState
from hermit.network.network_config import NetworkConfig
from hermit.storage.database import Database
from hermit.storage.repositories import (
    BlockedUserRepository,
    ContactRepository,
    MessageRepository,
    OutboxRepository,
    QuarantineRepository,
)
from hermit.updates.source import UpdateSource

OWN = "aa" * 16
ALICE = "11" * 16
BOB = "22" * 16


@dataclass
class Submission:
    address: str
    text: str
    timestamp: float
    report: Callable[[DeliveryOutcome], None]
    extension: dict | None = None
    reply_to: Reference | None = None

    @property
    def event(self) -> protocol.Event:
        return protocol.parse(self.extension)


def protocol_id(
    address: str,
    text: str,
    timestamp: float,
    extension: object = None,
    reply_to: Reference | None = None,
) -> str:
    """Like LXMF: the same content and fields at the same time have the same id."""
    content = (address, text, timestamp, extension, reply_to)
    return hashlib.sha256(repr(content).encode()).hexdigest()


@dataclass
class FakeTransport:
    """Records calls instead of using a network."""

    online: bool = True
    routes: dict[str, RouteInfo] = field(default_factory=dict)
    submissions: list[Submission] = field(default_factory=list)
    path_requests: list[str] = field(default_factory=list)
    ignored: set[str] = field(default_factory=set)
    submit_error: Exception | None = None
    #: Signature results returned by :meth:`verify`, by raw message bytes.
    verified: dict[bytes, IncomingMessage] = field(default_factory=dict)
    #: Capabilities of other programs. Without an entry, nobody can be reached.
    answers: dict[str, object] = field(default_factory=dict)
    answers_at_once: bool = True
    questions: list[str] = field(default_factory=list)

    def network_available(self) -> bool:
        return self.online

    def route_info(self, address: str) -> RouteInfo:
        return self.routes.get(address, RouteInfo())

    def request_path(self, address: str) -> None:
        self.path_requests.append(address)

    def submit(self, address, text, timestamp, on_outcome, extension=None, reply_to=None) -> str:
        if self.submit_error is not None:
            raise self.submit_error
        self.submissions.append(
            Submission(address, text, timestamp, on_outcome, extension, reply_to)
        )
        return protocol_id(address, text, timestamp, extension, reply_to)

    def ask_capabilities(self, address, on_answer) -> None:
        self.questions.append(address)
        if address in self.answers:
            on_answer(True, self.answers[address])
        elif self.answers_at_once:
            on_answer(False, None)

    def verify(self, raw: bytes) -> IncomingMessage:
        return self.verified[raw]

    def set_ignored(self, address: str, ignored: bool) -> None:
        (self.ignored.add if ignored else self.ignored.discard)(address)

    def reach(self, address: str) -> None:
        self.routes[address] = RouteInfo(identity_known=True, hops=1)


def incoming(
    source: str,
    text: str = "hello",
    message_id: str = "m1",
    signature: SignatureState = SignatureState.VALID,
    note: str | None = None,
    raw: bytes = b"raw",
    extension: object = None,
    reply: Reference | None = None,
) -> IncomingMessage:
    return IncomingMessage(
        source_address=source,
        protocol_message_id=message_id,
        text=text,
        note=note,
        sent_at=1_800_000_000.0,
        signature=signature,
        raw=raw,
        extension=extension,
        reply=reply,
    )


class Clock:
    """A time that only passes when a test wants it."""

    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class Services:
    """Real services on a real database, connected to a fake network.

    No thread is started. :meth:`run` does the work of the background threads.
    """

    def __init__(self, database: Database, own_address: str = OWN) -> None:
        self.database = database
        self.events = []
        self.contact_repository = ContactRepository(database)
        self.message_repository = MessageRepository(database)
        self.quarantine_repository = QuarantineRepository(database)
        self.blocked_repository = BlockedUserRepository(database)
        self.outbox_repository = OutboxRepository(database)
        self.settings = Settings()
        self.clock = Clock()
        self.core = core_services.Services(
            database, own_address, lambda: self.settings, self.events.append, FAST, self.clock
        )
        self.contacts = self.core.contacts
        self.messaging = self.core.messaging
        self.receipts = self.core.receipts
        self.groups = self.core.groups
        self.group_messages = self.core.group_messages
        self.outbox = self.core.outbox
        self.capabilities = self.core.capabilities
        self.transport = FakeTransport()

    @property
    def policy(self) -> MessagePolicy:
        return self.settings.message_policy

    @policy.setter
    def policy(self, value: MessagePolicy) -> None:
        self.settings = replace(self.settings, message_policy=value)

    @property
    def send_receipts(self) -> bool:
        return self.settings.send_read_receipts

    @send_receipts.setter
    def send_receipts(self, value: bool) -> None:
        self.settings = replace(self.settings, send_read_receipts=value)

    def new_messaging(
        self, database: Database, timings: OutboundTimings | None = None
    ) -> MessagingService:
        """The same service with a real clock, as it is after the next start."""
        return core_services.Services(
            database, OWN, lambda: self.settings, self.events.append, timings
        ).messaging

    def connect(self) -> None:
        self.core.attach(self.transport)

    def run(self, seconds: float = 0.0) -> None:
        """Let time pass, and do everything that is due then."""
        self.clock.now += seconds
        outbound = self.core.outbound
        for _ in range(5):  # Results can make further events due.
            self.outbox.process()
            while not outbound._inbox.empty():
                outbound.process(outbound._inbox.get())
            outbound.process()

    def events_of(self, kind: type) -> list:
        return [event for event in self.events if isinstance(event, kind)]


class Exchange:
    """Passes messages between several :class:`Services`, in the format of the real network.

    It has no routes, links or keys. Whether real programs understand each other is tested in
    tests/integration.
    """

    def __init__(self) -> None:
        self.nodes: dict[str, Services] = {}
        self.offline: set[str] = set()
        #: Answers of programs that are older than this version, by address.
        self.old_programs: dict[str, object] = {}
        #: Everything that was transmitted, as (source, submission).
        self.transmitted: list[tuple[str, Submission]] = []

    def add(self, address: str, services: Services) -> Services:
        self.nodes[address] = services
        services.connect()
        services.transport.route_info = lambda _address: RouteInfo(identity_known=True, hops=1)
        services.transport.ask_capabilities = lambda target, on_answer: self._ask(
            address, target, on_answer
        )
        return services

    def _ask(self, source: str, target: str, on_answer) -> None:
        if target in self.offline or target not in self.nodes:
            on_answer(False, None)
        else:
            answer = self.nodes[target].core.capabilities_for(source)
            on_answer(True, self.old_programs.get(target, answer))

    def run(self, seconds: float = 0.0) -> None:
        """Let time pass on all nodes, and transmit until nothing is left to do."""
        for services in self.nodes.values():
            services.clock.now += seconds
        for _ in range(20):
            for services in self.nodes.values():
                services.run()
            if not self._transmit():
                return
        raise AssertionError("The nodes do not stop answering each other")

    def _transmit(self) -> bool:
        waiting = []
        for source, services in self.nodes.items():
            waiting += [(source, submission) for submission in services.transport.submissions]
            services.transport.submissions.clear()
        for source, submission in waiting:
            if source in self.offline or submission.address in self.offline:
                submission.report(DeliveryOutcome.NOT_SENT)
                continue
            self.transmitted.append((source, submission))
            if submission.address in self.nodes:
                self.deliver(source, submission)
            submission.report(DeliveryOutcome.DELIVERED)
        return bool(waiting)

    def deliver(self, source: str, submission: Submission) -> None:
        extension = submission.extension
        if extension is not None:
            extension = umsgpack.unpackb(umsgpack.packb(extension))
        message = incoming(
            source,
            submission.text,
            protocol_id(
                submission.address,
                submission.text,
                submission.timestamp,
                extension,
                submission.reply_to,
            ),
            extension=extension,
            reply=submission.reply_to,
        )
        self.nodes[submission.address].core.handle_incoming(message)

    def events(self, source: str | None = None) -> list[protocol.Event]:
        """All events of the Hermit protocol that were transmitted."""
        return [
            submission.event
            for sender, submission in self.transmitted
            if submission.extension is not None and source in (None, sender)
        ]


FAST = OutboundTimings(
    network_timeout=30, discovery_timeout=30, path_request_interval=20, poll_interval=0.02
)


class OfflineApplication(HermitApplication):
    """Everything is real except for Reticulum, which can only run once per process.

    Without another source, it cannot look for updates, so no test ever asks GitHub.
    """

    def __init__(self, paths: AppPaths, source: UpdateSource | None = None, **options) -> None:
        source = source or replace(UpdateSource.load(), root=None)
        super().__init__(paths, timings=FAST, update_source=source, **options)
        self.transport = FakeTransport()
        #: What the real application would have started the network with.
        self.network_configs: list[NetworkConfig] = []

    def _start_network(self, config: NetworkConfig) -> None:
        self.network_configs.append(config)
        self._services.attach(self.transport)


class Restarts:
    """Opens the selected profile again and again, as every start of Hermit does."""

    def __init__(self, paths: AppPaths, source: UpdateSource | None = None) -> None:
        self._paths, self._source = paths, source
        self._running: OfflineApplication | None = None

    def open(self) -> OfflineApplication:
        self.close()
        self._running = app = OfflineApplication(self._paths, self._source)
        app.open()
        if app.needs_profile:
            app.create_profile("Me")
        return app

    def close(self) -> None:
        if self._running is not None:
            self._running.close()
