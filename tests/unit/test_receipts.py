"""Read receipts between two complete profiles without a real network."""

import pytest

from fakes import ALICE, BOB, Exchange, Services, incoming
from hermit.config.settings import MessagePolicy
from hermit.core import protocol
from hermit.core.events import MessageAdded, MessageUpdated
from hermit.core.protocol import RECEIPTS, ReadReceipt
from hermit.core.receipts import LIFETIME_SECONDS
from hermit.models.message import DeliveryOutcome, DeliveryStatus, SignatureState
from hermit.storage.database import Database

EVE = "ee" * 16


class Pair:
    """Alice and Bob know each other. Bob has switched on read receipts."""

    def __init__(self, tmp_path):
        self.exchange = Exchange()
        self.alice = self._node(tmp_path, ALICE)
        self.bob = self._node(tmp_path, BOB)
        self.alice.contacts.add("Bob", BOB)
        self.bob.contacts.add("Alice", ALICE)
        self.bob.send_receipts = True

    def _node(self, tmp_path, address):
        database = Database(tmp_path / f"{address[:2]}.db")
        return self.exchange.add(address, Services(database, address))

    def send(self, text="hello"):
        message = self.alice.messaging.send(BOB, text)
        self.exchange.run()
        return message.id

    def sent(self, message_id):
        return self.alice.message_repository.get(message_id)

    def look(self):
        """Bob opens the conversation and sees everything."""
        self.bob.receipts.messages_seen(
            [m.id for m in self.bob.messaging.history(ALICE, 200) if not m.is_outgoing]
        )

    def receipts(self):
        return [event for event in self.exchange.events() if isinstance(event, ReadReceipt)]

    def close(self):
        for services in self.exchange.nodes.values():
            services.database.close()


@pytest.fixture
def pair(tmp_path):
    pair = Pair(tmp_path)
    yield pair
    pair.close()


def receive_receipt(services, source, *ids, message_id="r1", **values):
    event = protocol.encode(ReadReceipt(ids))
    services.messaging.handle_incoming(incoming(source, "", message_id, extension=event, **values))


# --- The way of a receipt -------------------------------------------------------------------------


def test_delivered_is_not_read(pair):
    message = pair.sent(pair.send())
    assert message.delivery_status is DeliveryStatus.DELIVERED
    assert message.delivered_at is not None
    pair.exchange.run(3600)
    assert pair.sent(message.id).read_at is None
    assert pair.receipts() == []


def test_seen_message_becomes_read(pair):
    message_id = pair.send()
    pair.look()
    pair.exchange.run()
    assert pair.receipts() == []  # Collected for a moment.
    pair.exchange.run(2)
    message = pair.sent(message_id)
    assert message.read_at == pair.alice.clock.now
    assert message.delivery_status is DeliveryStatus.DELIVERED
    assert pair.alice.events_of(MessageUpdated)[-1].message == message


def test_receipts_are_batched_limited_and_never_repeated(pair):
    ids = [pair.send(str(number)) for number in range(3)]
    pair.look()
    pair.look()
    pair.exchange.run(2)
    assert [len(event.message_ids) for event in pair.receipts()] == [3]
    assert all(pair.sent(message_id).read_at for message_id in ids)
    pair.look()
    pair.exchange.run(60)
    assert len(pair.receipts()) == 1

    for number in range(4):  # One new message every second.
        pair.send(f"later {number}")
        pair.look()
        pair.exchange.run(1)
    pair.exchange.run(10)
    assert len(pair.receipts()) <= 3
    assert sum(len(event.message_ids) for event in pair.receipts()) == 7


def test_many_messages_are_divided(pair):
    for number in range(150):
        pair.alice.messaging.send(BOB, str(number))
    pair.exchange.run()
    pair.look()
    pair.exchange.run(60)
    assert sorted(len(event.message_ids) for event in pair.receipts()) == [22, 64, 64]
    history = pair.alice.messaging.history(BOB, 200)
    assert len(history) == 150 and all(message.read_at for message in history)


def test_receipts_create_no_messages_and_no_further_receipts(pair):
    pair.alice.send_receipts = True
    pair.send()
    pair.look()
    pair.exchange.run(2)
    transmitted = len(pair.exchange.transmitted)
    assert pair.alice.events_of(MessageAdded)[0].message.is_outgoing
    assert len(pair.alice.messaging.history(BOB, 10)) == 1
    assert pair.alice.messaging.conversations()[0].unread_count == 0
    pair.exchange.run(3600)
    assert len(pair.exchange.transmitted) == transmitted


# --- When none is sent ----------------------------------------------------------------------------


def test_disabled_receipts_are_not_sent_later_either(pair):
    pair.bob.send_receipts = False
    pair.send()
    pair.look()
    pair.bob.send_receipts = True
    pair.look()
    pair.exchange.run(60)
    assert pair.exchange.events() == []
    assert pair.bob.transport.questions == []


def test_switching_off_stops_waiting_receipts(pair):
    pair.send()
    pair.look()
    pair.bob.send_receipts = False
    pair.bob.receipts.disabled()
    pair.exchange.run(60)
    assert pair.receipts() == []


def test_request_gets_a_receipt_only_after_it_was_accepted(pair):
    pair.bob.contacts.delete(ALICE)
    message_id = pair.send()
    pair.look()
    pair.exchange.run(60)
    assert pair.receipts() == []
    pair.bob.contacts.add("Alice", ALICE)
    pair.look()
    pair.exchange.run(60)
    assert pair.sent(message_id).read_at


def test_blocked_user_gets_none(pair):
    pair.send()
    pair.bob.contacts.block(ALICE)
    pair.look()
    pair.exchange.run(60)
    assert pair.receipts() == []


def test_user_who_is_blocked_in_the_meantime_gets_none(pair):
    pair.send()
    pair.look()
    pair.bob.contacts.block(ALICE)
    pair.exchange.run(60)
    assert pair.receipts() == []
    pair.bob.contacts.unblock(ALICE)
    pair.exchange.run(3600)
    assert pair.receipts() == []


def test_other_programs_never_get_events(pair):
    """For example Sideband, which does not answer the question."""
    pair.alice.core.capabilities_for = lambda _address: None
    message_id = pair.send()
    pair.look()
    pair.exchange.run(2)
    pair.exchange.run(3600)
    assert pair.exchange.events() == []
    assert pair.bob.receipts.are_unavailable(ALICE)
    assert pair.sent(message_id).delivery_status is DeliveryStatus.DELIVERED
    assert not pair.alice.receipts.are_unavailable(BOB)  # Alice has never asked.


# --- Untrusted receipts ---------------------------------------------------------------------------


def test_only_the_recipient_can_confirm(pair):
    message = pair.sent(pair.send())
    pair.alice.contacts.add("Eve", EVE)
    pair.alice.transport.verified[b"raw"] = incoming(BOB, signature=SignatureState.SOURCE_UNKNOWN)
    receive_receipt(pair.alice, EVE, message.protocol_message_id)
    receive_receipt(pair.alice, BOB, message.protocol_message_id, signature=SignatureState.INVALID)
    receive_receipt(
        pair.alice, BOB, message.protocol_message_id, signature=SignatureState.SOURCE_UNKNOWN
    )
    assert pair.sent(message.id).read_at is None
    receive_receipt(pair.alice, BOB, message.protocol_message_id, message_id="r2")
    assert pair.sent(message.id).read_at


def test_unknown_and_own_incoming_ids_have_no_effect(pair):
    pair.bob.messaging.send(ALICE, "from Bob")
    pair.exchange.run()
    (received,) = pair.alice.messaging.history(BOB, 10)
    pair.alice.events.clear()
    receive_receipt(pair.alice, BOB, "00" * 32, received.protocol_message_id)
    assert pair.alice.events == []
    assert pair.alice.messaging.history(BOB, 10) == [received]


def test_repeated_receipt_changes_nothing(pair):
    message = pair.sent(pair.send())
    receive_receipt(pair.alice, BOB, message.protocol_message_id)
    first = pair.sent(message.id)
    pair.alice.clock.now += 100
    pair.alice.events.clear()
    receive_receipt(pair.alice, BOB, message.protocol_message_id, message_id="r2")
    assert pair.sent(message.id) == first and pair.alice.events == []


@pytest.mark.parametrize("extension", [{}, {"v": 1}, {"v": 9, "t": "read_receipt"}, 5, "x"])
def test_malformed_event_is_never_shown(pair, extension):
    pair.alice.events.clear()
    pair.alice.messaging.handle_incoming(
        incoming(BOB, "looks like a message", "x1", extension=extension)
    )
    assert pair.alice.events == []
    assert pair.alice.messaging.history(BOB, 10) == []


def test_receipt_of_a_blocked_user_is_ignored(pair):
    message = pair.sent(pair.send())
    pair.alice.contacts.block(BOB)
    receive_receipt(pair.alice, BOB, message.protocol_message_id)
    assert pair.sent(message.id).read_at is None


# --- Order and interruptions ----------------------------------------------------------------------


@pytest.mark.parametrize("late", [DeliveryOutcome.UNCONFIRMED, DeliveryOutcome.DELIVERED])
def test_read_is_never_downgraded(pair, late):
    services = pair.alice
    message = services.messaging.send(BOB, "hello")
    services.run()
    (submission,) = services.transport.submissions
    receive_receipt(services, BOB, pair.sent(message.id).protocol_message_id)
    read = pair.sent(message.id)
    assert read.read_at and read.delivery_status is DeliveryStatus.DELIVERED
    services.clock.now += 5
    submission.report(late)
    services.run()
    assert pair.sent(message.id) == read
    assert not services.messaging.retry(message.id)


def test_read_status_survives_a_restart(pair):
    message_id = pair.send()
    pair.look()
    pair.exchange.run(2)
    before = pair.sent(message_id)
    messaging = pair.alice.new_messaging(pair.alice.database)
    messaging.start()
    messaging.stop()
    assert messaging.history(BOB, 1) == [before] and before.read_at


def test_receipt_waits_for_the_sender_to_come_back(pair):
    message_id = pair.send()
    pair.exchange.offline.add(ALICE)
    pair.look()
    pair.exchange.run(2)
    assert pair.sent(message_id).read_at is None
    pair.exchange.offline.clear()
    pair.exchange.run(10)
    pair.bob.core.handle_announce(ALICE)  # Too early after the failure. Announcements repeat.
    pair.exchange.run(1)
    assert pair.receipts() == []
    pair.exchange.run(60)
    assert pair.sent(message_id).read_at


def test_waiting_receipt_expires(pair):
    pair.send()
    pair.exchange.offline.add(ALICE)
    pair.look()
    pair.exchange.run(2)
    pair.exchange.run(LIFETIME_SECONDS + 1)
    pair.exchange.offline.clear()
    pair.exchange.run(24 * 3600)
    assert pair.receipts() == []


def test_receipt_that_was_not_confirmed_is_repeated_as_the_same_message(pair):
    services = pair.bob
    services.transport.ask_capabilities = lambda _a, done: done(True, protocol.own_support())
    pair.send()
    pair.look()
    services.run(2)
    (first,) = services.transport.submissions
    first.report(DeliveryOutcome.UNCONFIRMED)
    services.run()
    services.run(61)
    _, second = services.transport.submissions
    assert (second.timestamp, second.extension) == (first.timestamp, first.extension)


# --- Capabilities ---------------------------------------------------------------------------------


def test_unanswered_question_is_repeated_after_a_day(pair):
    services = pair.bob
    services.capabilities.learn(ALICE, None)
    assert services.capabilities.supports(ALICE, RECEIPTS) is False
    services.clock.now += 24 * 3600
    assert services.capabilities.supports(ALICE, RECEIPTS) is None


def test_event_ends_an_earlier_denial(pair):
    """Bob has installed Hermit after another program. He is asked again, nothing is assumed."""
    pair.alice.capabilities.learn(BOB, None)
    assert pair.alice.receipts.are_unavailable(BOB)
    receive_receipt(pair.alice, BOB, "00" * 32)
    assert not pair.alice.receipts.are_unavailable(BOB)
    assert pair.alice.capabilities.supports(BOB, RECEIPTS) is None
    assert not pair.alice.receipts.are_unavailable(BOB)


def test_capabilities_are_only_shown_to_welcome_users(pair):
    services = pair.bob
    assert services.core.capabilities_for(EVE) == protocol.own_support()
    services.policy = MessagePolicy.CONTACTS
    assert services.core.capabilities_for(EVE) is None
    assert services.core.capabilities_for(ALICE) == protocol.own_support()
    services.contacts.block(ALICE)
    assert services.core.capabilities_for(ALICE) is None
