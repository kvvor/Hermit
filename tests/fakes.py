"""Test doubles. They are only used in unit and UI tests, never by production code."""

from collections.abc import Callable
from dataclasses import dataclass, field

from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.config.settings import MessagePolicy
from hermit.core.contact_service import ContactService
from hermit.core.messaging_service import MessagingService
from hermit.core.outbound_worker import OutboundTimings
from hermit.core.transport import RouteInfo
from hermit.models.message import DeliveryOutcome, IncomingMessage, SignatureState
from hermit.network.network_config import NetworkConfig
from hermit.storage.database import Database
from hermit.storage.repositories import (
    BlockedUserRepository,
    ContactRepository,
    MessageRepository,
    QuarantineRepository,
)

OWN = "aa" * 16
ALICE = "11" * 16
BOB = "22" * 16


@dataclass
class Submission:
    address: str
    text: str
    timestamp: float
    report: Callable[[DeliveryOutcome], None]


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

    def network_available(self) -> bool:
        return self.online

    def route_info(self, address: str) -> RouteInfo:
        return self.routes.get(address, RouteInfo())

    def request_path(self, address: str) -> None:
        self.path_requests.append(address)

    def submit(self, address, text, timestamp, on_outcome) -> str:
        if self.submit_error is not None:
            raise self.submit_error
        self.submissions.append(Submission(address, text, timestamp, on_outcome))
        return f"{address[:4]}-{timestamp}-{text}"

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
) -> IncomingMessage:
    return IncomingMessage(
        source_address=source,
        protocol_message_id=message_id,
        text=text,
        note=note,
        sent_at=1_800_000_000.0,
        signature=signature,
        raw=raw,
    )


class Services:
    """Real services on a real database, connected to a fake network."""

    def __init__(self, database: Database) -> None:
        self.events = []
        self.contact_repository = ContactRepository(database)
        self.message_repository = MessageRepository(database)
        self.quarantine_repository = QuarantineRepository(database)
        self.blocked_repository = BlockedUserRepository(database)
        self.policy = MessagePolicy.REQUESTS
        self.contacts = ContactService(
            database,
            self.contact_repository,
            self.message_repository,
            self.blocked_repository,
            OWN,
            self.events.append,
        )
        self.messaging = self.new_messaging(database)
        self.transport = FakeTransport()

    def new_messaging(
        self, database: Database, timings: OutboundTimings | None = None
    ) -> MessagingService:
        return MessagingService(
            database,
            self.contact_repository,
            self.message_repository,
            self.quarantine_repository,
            self.blocked_repository,
            lambda: self.policy,
            self.events.append,
            timings,
        )

    def connect(self) -> None:
        self.contacts.attach(self.transport)
        self.messaging.attach(self.transport)

    def events_of(self, kind: type) -> list:
        return [event for event in self.events if isinstance(event, kind)]


FAST = OutboundTimings(
    network_timeout=30, discovery_timeout=30, path_request_interval=20, poll_interval=0.02
)


class OfflineApplication(HermitApplication):
    """Everything is real except for Reticulum, which can only run once per process."""

    def __init__(self, paths: AppPaths) -> None:
        super().__init__(paths, timings=FAST)
        self.transport = FakeTransport()
        #: What the real application would have started the network with.
        self.network_configs: list[NetworkConfig] = []

    def _start_network(self, config: NetworkConfig) -> None:
        self.network_configs.append(config)
        self.contacts.attach(self.transport)
        self.messaging.attach(self.transport)


class Restarts:
    """Opens the selected profile again and again, as every start of Hermit does."""

    def __init__(self, paths: AppPaths) -> None:
        self._paths = paths
        self._running: OfflineApplication | None = None

    def open(self) -> OfflineApplication:
        self.close()
        self._running = app = OfflineApplication(self._paths)
        app.open()
        if app.needs_profile:
            app.create_profile("Me")
        return app

    def close(self) -> None:
        if self._running is not None:
            self._running.close()
