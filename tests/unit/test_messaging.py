import time

import pytest

from fakes import ALICE, BOB, Services, incoming
from hermit.core import messaging_service, outbound_worker
from hermit.core.errors import NetworkError, ValidationError
from hermit.core.events import (
    InvalidMessageRejected,
    MessageAdded,
    MessageUpdated,
    QuarantineChanged,
)
from hermit.core.messaging_service import MessagingService
from hermit.core.outbound_worker import OutboundTimings, OutboundWorker
from hermit.core.transport import RouteInfo
from hermit.models.contact import ContactState
from hermit.models.message import DeliveryOutcome, DeliveryStatus, SignatureState

FAST = OutboundTimings(
    network_timeout=30, discovery_timeout=60, path_request_interval=20, poll_interval=0.01
)


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Outbound:
    """Drives the outbound state machine step by step, without a thread."""

    def __init__(self, services: Services) -> None:
        self.services = services
        self.clock = Clock()
        self.worker = OutboundWorker(
            services.message_repository, services.events.append, FAST, self.clock
        )
        self.worker.attach(services.transport)

    def send(self, text="hello", peer=ALICE):
        message = self.services.message_repository.add_outgoing(peer, text, time.time())
        self.worker.process(message)
        return message.id

    def retry(self, message_id):
        self.worker.process(self.services.message_repository.restart(message_id))

    def step(self, seconds=0.0):
        self.clock.now += seconds
        while not self.worker._inbox.empty():
            self.worker.process(self.worker._inbox.get())
        self.worker.process()

    def status(self, message_id):
        return self.services.message_repository.get(message_id).delivery_status

    def error(self, message_id):
        return self.services.message_repository.get(message_id).error_message


@pytest.fixture
def outbound(services):
    return Outbound(services)


# --- Outgoing -------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["plain", "Привет, мир", "日本語 🌲👩‍🚀", "line one\nline two"])
def test_text_is_submitted_unchanged(outbound, services, text):
    services.transport.reach(ALICE)
    message_id = outbound.send(text)
    (submission,) = services.transport.submissions
    assert (submission.address, submission.text) == (ALICE, text)
    assert outbound.status(message_id) is DeliveryStatus.SENDING
    assert services.message_repository.get(message_id).protocol_message_id


@pytest.mark.parametrize("text", ["", "   ", "\n\t \r\n", "\x00"])
def test_empty_message_is_rejected(services, text):
    services.contacts.add("Alice", ALICE)
    with pytest.raises(ValidationError):
        services.messaging.send(ALICE, text)
    assert services.messaging.history(ALICE, 10) == []


def test_too_long_message_is_rejected(services):
    services.contacts.add("Alice", ALICE)
    with pytest.raises(ValidationError, match="too long"):
        services.messaging.send(ALICE, "ы" * 20_000)


def test_message_appears_at_once_as_pending(services):
    services.contacts.add("Alice", ALICE)
    message = services.messaging.send(ALICE, "hello")
    assert message.delivery_status is DeliveryStatus.PENDING
    assert services.events_of(MessageAdded)[0].message == message


def test_reply_needs_an_accepted_contact(services):
    services.messaging.handle_incoming(incoming(ALICE))
    with pytest.raises(ValidationError):
        services.messaging.send(ALICE, "hello")


def test_submission_alone_is_not_reported_as_delivered(outbound, services):
    services.transport.reach(ALICE)
    message_id = outbound.send()
    outbound.step(500)
    assert outbound.status(message_id) is DeliveryStatus.SENDING
    services.transport.submissions[0].report(DeliveryOutcome.DELIVERED)
    outbound.step()
    assert outbound.status(message_id) is DeliveryStatus.DELIVERED


def test_discovery_continues_when_the_route_arrives(outbound, services):
    message_id = outbound.send()
    assert outbound.status(message_id) is DeliveryStatus.DISCOVERING
    assert services.transport.path_requests == [ALICE]
    services.transport.reach(ALICE)
    outbound.step(1)
    assert outbound.status(message_id) is DeliveryStatus.SENDING


def test_path_requests_are_rate_limited(outbound, services):
    for _ in range(3):
        outbound.send()
    for _ in range(19):
        outbound.step(1)
    assert services.transport.path_requests == [ALICE]
    outbound.step(1)
    assert services.transport.path_requests == [ALICE, ALICE]


@pytest.mark.parametrize(
    ("route", "reason"),
    [
        (RouteInfo(), outbound_worker.NO_IDENTITY),
        (RouteInfo(identity_known=True), outbound_worker.NO_ROUTE),
    ],
)
def test_discovery_ends_with_a_truthful_failure(outbound, services, route, reason):
    services.transport.routes[ALICE] = route
    message_id = outbound.send()
    outbound.step(59)
    assert outbound.status(message_id) is DeliveryStatus.DISCOVERING
    outbound.step(1)
    assert outbound.status(message_id) is DeliveryStatus.FAILED
    assert outbound.error(message_id) == reason
    assert services.transport.submissions == []


def test_missing_network_ends_with_a_failure(outbound, services):
    services.transport.online = False
    message_id = outbound.send()
    outbound.step(29)
    assert outbound.status(message_id) is DeliveryStatus.PENDING
    outbound.step(1)
    assert outbound.status(message_id) is DeliveryStatus.FAILED
    assert outbound.error(message_id) == outbound_worker.NO_NETWORK


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (DeliveryOutcome.NOT_SENT, DeliveryStatus.FAILED),
        (DeliveryOutcome.REJECTED, DeliveryStatus.FAILED),
        (DeliveryOutcome.UNCONFIRMED, DeliveryStatus.UNKNOWN),
    ],
)
def test_unsuccessful_outcomes(outbound, services, outcome, status):
    services.transport.reach(ALICE)
    message_id = outbound.send()
    services.transport.submissions[0].report(outcome)
    outbound.step()
    assert outbound.status(message_id) is status
    assert outbound.error(message_id)


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (NetworkError("The network is not ready yet."), "The network is not ready yet."),
        (RuntimeError("internal detail"), outbound_worker.INTERNAL_ERROR),
    ],
)
def test_submission_errors_are_understandable(outbound, services, error, text):
    services.transport.reach(ALICE)
    services.transport.submit_error = error
    message_id = outbound.send()
    assert outbound.status(message_id) is DeliveryStatus.FAILED
    assert outbound.error(message_id) == text


def test_retry_repeats_the_same_protocol_message(outbound, services):
    services.transport.reach(ALICE)
    message_id = outbound.send()
    first = services.message_repository.get(message_id).protocol_message_id
    services.transport.submissions[0].report(DeliveryOutcome.UNCONFIRMED)
    outbound.step()
    outbound.retry(message_id)
    one, two = services.transport.submissions
    assert (one.text, one.timestamp) == (two.text, two.timestamp)
    assert services.message_repository.get(message_id).protocol_message_id == first


def test_late_failure_of_an_old_attempt_is_ignored(outbound, services):
    services.transport.reach(ALICE)
    message_id = outbound.send()
    old = services.transport.submissions[0]
    old.report(DeliveryOutcome.NOT_SENT)
    outbound.step()
    outbound.retry(message_id)
    old.report(DeliveryOutcome.NOT_SENT)
    outbound.step()
    assert outbound.status(message_id) is DeliveryStatus.SENDING


def test_late_confirmation_wins_and_stays(outbound, services):
    services.transport.reach(ALICE)
    message_id = outbound.send()
    report = services.transport.submissions[0].report
    report(DeliveryOutcome.UNCONFIRMED)
    outbound.step()
    report(DeliveryOutcome.DELIVERED)
    outbound.step()
    updates = len(services.events_of(MessageUpdated))
    report(DeliveryOutcome.DELIVERED)
    report(DeliveryOutcome.NOT_SENT)
    outbound.step()
    assert outbound.status(message_id) is DeliveryStatus.DELIVERED
    assert len(services.events_of(MessageUpdated)) == updates


def test_retry_is_refused_unless_the_message_failed(services):
    services.contacts.add("Alice", ALICE)
    message = services.messaging.send(ALICE, "hello")
    assert not services.messaging.retry(message.id)
    services.message_repository.set_status(message.id, DeliveryStatus.FAILED)
    assert services.messaging.retry(message.id)
    assert not services.messaging.retry(message.id)


def test_interrupted_messages_get_truthful_states_after_restart(services):
    repository = services.message_repository
    states = {}
    for status in DeliveryStatus:
        message = repository.add_outgoing(ALICE, status, 1.0)
        if status is not DeliveryStatus.PENDING:
            repository.set_status(message.id, status)
        states[status] = message.id
    services.messaging.start()
    services.messaging.stop()

    def now(status):
        return repository.get(states[status]).delivery_status

    assert now(DeliveryStatus.PENDING) is DeliveryStatus.FAILED
    assert now(DeliveryStatus.DISCOVERING) is DeliveryStatus.FAILED
    assert now(DeliveryStatus.SENDING) is DeliveryStatus.UNKNOWN
    assert now(DeliveryStatus.DELIVERED) is DeliveryStatus.DELIVERED
    # Nothing is sent again without the user.
    assert services.transport.submissions == []


def test_worker_thread_delivers_and_stops(database, services):
    messaging = MessagingService(
        database,
        services.contact_repository,
        services.message_repository,
        services.quarantine_repository,
        services.events.append,
        FAST,
    )
    services.contacts.add("Alice", ALICE)
    messaging.start()
    message = messaging.send(ALICE, "waits for the network")
    services.transport.reach(ALICE)
    messaging.attach(services.transport)
    deadline = time.monotonic() + 5
    while not services.transport.submissions and time.monotonic() < deadline:
        time.sleep(0.01)
    services.transport.submissions[0].report(DeliveryOutcome.DELIVERED)
    messaging.stop()
    assert messaging.history(ALICE, 1)[0].delivery_status is DeliveryStatus.DELIVERED
    assert message.id == messaging.history(ALICE, 1)[0].id


# --- Incoming -------------------------------------------------------------------------------


def test_message_of_a_contact_is_stored_unread(services):
    services.contacts.add("Alice", ALICE)
    services.messaging.handle_incoming(incoming(ALICE, "Привет\n🌲"))
    (conversation,) = services.messaging.conversations()
    assert (conversation.display_name, conversation.unread_count) == ("Alice", 1)
    assert conversation.last_message == "Привет\n🌲"
    services.messaging.mark_read(ALICE)
    assert services.messaging.conversations()[0].unread_count == 0


def test_unknown_sender_becomes_a_message_request(services):
    services.messaging.handle_incoming(incoming(ALICE))
    contact = services.contacts.get(ALICE)
    assert contact.state is ContactState.REQUEST
    assert contact.display_name.startswith(ALICE[:6])
    services.contacts.add("Alice", ALICE)
    assert services.contacts.get(ALICE).state is ContactState.ACCEPTED
    assert len(services.messaging.history(ALICE, 10)) == 1


def test_duplicate_message_is_shown_once(services):
    for _ in range(2):
        services.messaging.handle_incoming(incoming(ALICE))
    assert len(services.messaging.history(ALICE, 10)) == 1
    assert len(services.events_of(MessageAdded)) == 1


def test_invalid_signature_is_never_stored(services):
    services.contacts.add("Alice", ALICE)
    services.messaging.handle_incoming(incoming(ALICE, signature=SignatureState.INVALID))
    assert services.messaging.history(ALICE, 10) == []
    assert len(services.events_of(InvalidMessageRejected)) == 1


def test_unverified_message_waits_for_the_identity(services):
    services.connect()
    services.contacts.add("Alice", ALICE)
    held = incoming(ALICE, signature=SignatureState.SOURCE_UNKNOWN)
    services.transport.verified[b"raw"] = held
    services.messaging.handle_incoming(held)
    assert services.messaging.history(ALICE, 10) == []
    assert services.messaging.quarantined_count() == 1
    assert services.transport.path_requests == [ALICE]

    services.messaging.handle_announce(BOB)
    assert services.messaging.quarantined_count() == 1

    services.transport.verified[b"raw"] = incoming(ALICE)
    services.messaging.handle_announce(ALICE)
    assert [m.content for m in services.messaging.history(ALICE, 10)] == ["hello"]
    assert services.messaging.quarantined_count() == 0
    assert [e.count for e in services.events_of(QuarantineChanged)] == [1, 0]


def test_held_back_message_with_a_wrong_signature_is_discarded(services):
    services.connect()
    held = incoming(ALICE, signature=SignatureState.SOURCE_UNKNOWN)
    services.transport.verified[b"raw"] = held
    services.messaging.handle_incoming(held)
    services.transport.verified[b"raw"] = incoming(ALICE, signature=SignatureState.INVALID)
    services.messaging.handle_announce(ALICE)
    assert services.messaging.history(ALICE, 10) == []
    assert services.messaging.quarantined_count() == 0
    assert len(services.events_of(InvalidMessageRejected)) == 1


def test_strangers_cannot_fill_the_database(services, monkeypatch):
    monkeypatch.setattr(messaging_service, "MAX_REQUESTS", 3)
    monkeypatch.setattr(messaging_service, "MAX_QUARANTINED_PER_SOURCE", 2)
    for number in range(6):
        services.messaging.handle_incoming(
            incoming(f"{number:032x}", message_id=f"request {number}")
        )
        services.messaging.handle_incoming(
            incoming(BOB, message_id=str(number), signature=SignatureState.SOURCE_UNKNOWN)
        )
    assert len(services.messaging.conversations()) == 3
    assert services.messaging.quarantined_count() == 2
    # A contact is never affected by the limit for strangers.
    services.contacts.add("Alice", ALICE)
    services.messaging.handle_incoming(incoming(ALICE))
    assert len(services.messaging.history(ALICE, 10)) == 1


def test_message_without_text(services):
    services.messaging.handle_incoming(incoming(ALICE, text=""))
    assert services.messaging.conversations() == []
    services.messaging.handle_incoming(incoming(ALICE, text="", note="attachment"))
    assert services.messaging.conversations()[0].last_message == "attachment"
