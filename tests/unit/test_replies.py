"""Replies between complete profiles without a real network."""

import time
from dataclasses import replace

import pytest

from fakes import ALICE, BOB, Exchange, Services, incoming
from hermit.core import protocol
from hermit.core.errors import ValidationError
from hermit.core.events import MessageAdded, MessageDeleted, MessageUpdated
from hermit.core.group_messages import NOT_FOR_NEW_MEMBERS
from hermit.core.messaging_service import CANNOT_ANSWER, ORIGINAL_IS_GONE, STILL_UNDER_WAY
from hermit.core.protocol import GROUPS, RECEIPTS, REPLIES, GroupMessage, GroupReference
from hermit.models.group import conversation_of
from hermit.models.message import (
    DeliveryOutcome,
    DeliveryStatus,
    Reference,
    ReplyForm,
    SignatureState,
)
from hermit.storage import repositories
from hermit.storage.database import Database
from hermit.utils.quotes import MAX_QUOTE_BYTES, MAX_QUOTE_CHARS, excerpt, limit_bytes, quotation

CHARLIE = "33" * 16
NAMES = {ALICE: "Alice", BOB: "Bob", CHARLIE: "Charlie"}
#: The answer of Hermit 0.3.0.
OLD_HERMIT = [1, ["groups", "receipts"]]


class World:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.exchange = Exchange()
        self.alice, self.bob, self.charlie = (self.start(address) for address in NAMES)
        for address, services in self.exchange.nodes.items():
            for other, name in NAMES.items():
                if other != address:
                    # The user chooses the names of contacts. They must never be transmitted.
                    services.contacts.add(f"private name of {name}", other)

    def start(self, address):
        services = Services(Database(self.tmp_path / f"{address[:2]}.db"), address)
        services.settings = replace(services.settings, display_name=NAMES[address])
        return self.exchange.add(address, services)

    def restart(self, address):
        self.exchange.nodes[address].database.close()
        return self.start(address)

    def send(self, source, target, text, reply_to=None):
        message = source.messaging.send(target, text, reply_to)
        self.exchange.run()
        return source.message_repository.get(message.id)

    def last(self, services, conversation):
        """The newest one. The clocks of the two directions differ in these tests."""
        return max(services.messaging.history(conversation, 100), key=lambda message: message.id)

    def group(self, *addresses):
        group_id = self.alice.groups.create("Friends", addresses).id
        self.exchange.run()
        for address in addresses:
            self.exchange.nodes[address].groups.accept(group_id)
            self.exchange.run()
        return group_id

    def send_group(self, source, group_id, text, reply_to=None):
        message = source.group_messages.send(group_id, text, reply_to)
        self.exchange.run()
        return source.message_repository.get(message.id)

    def submissions(self, text):
        """Everything that was transmitted with this text at its end, by recipient."""
        return {
            submission.address: submission
            for _, submission in self.exchange.transmitted
            if submission.text.endswith(text)
        }

    def close(self):
        for services in self.exchange.nodes.values():
            services.database.close()


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path)
    yield world
    world.close()


# --- Quotations -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hello", "Hello"),
        ("one\n\n  two\tthree ", "one two three"),
        ("> Alex: earlier\n\nmy answer", "my answer"),
        ("> only a quotation", "> only a quotation"),
        ("text\n> quoted later", "text > quoted later"),
        ("Привет 🌲 日本語", "Привет 🌲 日本語"),
        ("safe\u202etxt.exe\x07", "safetxt.exe"),
        ("", ""),
        (" \n ", ""),
    ],
)
def test_excerpt(text, expected):
    assert excerpt(text) == expected


def test_long_quotations_are_cut_without_breaking_characters():
    assert len(excerpt("x" * 100_000)) == MAX_QUOTE_CHARS
    assert excerpt("x" * MAX_QUOTE_CHARS) == "x" * MAX_QUOTE_CHARS
    family = "👨‍👩‍👧‍👦"
    for text in ("ж" * 500, family * 100, "e\u0301" * 300, "👍🏽" * 200, "日本" * 100):
        for shortened in (excerpt(text), limit_bytes(text)):
            assert shortened.endswith("…")
            kept = shortened[:-1]
            assert text.startswith(kept)
            rest = text[len(kept) :]
            assert rest[0] not in "\u200d\u0301🏽" and not kept.endswith("\u200d")
        assert len(limit_bytes(text).encode()) <= MAX_QUOTE_BYTES
    assert limit_bytes("short") == "short"


def test_quotation_as_text():
    assert quotation("Are you there?", "Alex\n", "Yes") == "> Alex: Are you there?\n\nYes"
    assert quotation("Are you there?", None, "Yes") == "> Are you there?\n\nYes"


# --- Direct messages ------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["Yes", "first\nsecond\n\nthird", "Да 🌲👩‍🚀", "long " * 2000])
def test_reply_to_an_incoming_message(world, text):
    world.send(world.alice, BOB, "Are you available tomorrow evening?")
    question = world.last(world.bob, ALICE)
    reply = world.send(world.bob, ALICE, text, question.id)
    assert reply.delivery_status is DeliveryStatus.DELIVERED
    assert reply.reply.original.id == question.id
    assert not reply.reply.original.is_outgoing

    received = world.last(world.alice, BOB)
    assert received.content == text.strip()  # Without a second quotation in the text.
    assert received.reply.original.is_outgoing
    assert received.reply.original.excerpt == "Are you available tomorrow evening?"
    assert received.reply.original.id == world.alice.messaging.history(BOB, 10)[0].id


def test_reply_to_an_own_message_and_to_a_reply(world):
    mine = world.send(world.alice, BOB, "I will be late")
    addition = world.send(world.alice, BOB, "about ten minutes", mine.id)
    assert addition.reply.original.is_outgoing
    at_bob = world.last(world.bob, ALICE)
    assert at_bob.reply.original.excerpt == "I will be late"

    answer = world.send(world.bob, ALICE, "No problem", at_bob.id)
    # Only the selected message itself is quoted, not what it answers.
    assert answer.reply.original.excerpt == "about ten minutes"
    assert world.last(world.alice, BOB).reply.original.id == addition.id


def test_reference_is_the_id_of_lxmf_and_contains_no_private_data(world):
    question = world.send(world.alice, BOB, "Are you there?")
    world.send(world.bob, ALICE, "Yes", world.last(world.bob, ALICE).id)
    submission = world.submissions("Yes")[ALICE]
    assert submission.reply_to == Reference(question.protocol_message_id, quote="Are you there?")
    assert submission.extension is None
    assert "private name" not in repr(world.exchange.transmitted)


def test_transmitted_quotation_is_short(world):
    world.send(world.alice, BOB, "Длинное сообщение " * 500)
    world.send(world.bob, ALICE, "Да", world.last(world.bob, ALICE).id)
    quote = world.submissions("Да")[ALICE].reply_to.quote
    assert len(quote.encode()) <= MAX_QUOTE_BYTES
    # On the screen, the stored original is used.
    assert len(world.last(world.alice, BOB).reply.original.excerpt) == MAX_QUOTE_CHARS


@pytest.mark.parametrize("answer", [OLD_HERMIT, None])
def test_other_programs_get_a_quotation_in_the_text(world, answer):
    world.exchange.old_programs[ALICE] = answer
    world.send(world.alice, BOB, "Are you available tomorrow?")
    reply = world.send(world.bob, ALICE, "Yes, after 18:00.", world.last(world.bob, ALICE).id)
    submission = world.submissions("Yes, after 18:00.")[ALICE]
    assert submission.text == "> Are you available tomorrow?\n\nYes, after 18:00."
    assert (submission.reply_to, submission.extension) == (None, None)
    # The own history still knows the original, and shows no doubled quotation.
    assert (reply.content, reply.reply.form) == ("Yes, after 18:00.", ReplyForm.TEXT)
    assert reply.reply.original.excerpt == "Are you available tomorrow?"


def test_program_that_uses_the_reply_fields_gets_them_as_well(world):
    question = world.send(world.bob, ALICE, "Is this Sideband?")
    world.exchange.old_programs[ALICE] = None  # It does not know the questions of Hermit.
    reference = Reference(question.protocol_message_id)
    world.bob.core.handle_incoming(incoming(ALICE, "No", "a1", reply=reference))
    received = world.last(world.bob, ALICE)
    assert received.reply.original.id == question.id
    world.send(world.bob, ALICE, "Good to know", received.id)
    assert world.submissions("Good to know")[ALICE].reply_to.message_id == "a1"
    # The answer to a question of Hermit does not make that forgotten.
    world.bob.capabilities.learn(ALICE, None)
    assert world.bob.capabilities.supports(ALICE, REPLIES)
    assert world.bob.capabilities.supports(ALICE, RECEIPTS) is False


def test_reply_fields_alone_say_nothing_about_the_rest_of_the_protocol(services):
    services.capabilities.uses_reply_fields(ALICE)
    assert services.capabilities.supports(ALICE, RECEIPTS) is None
    services.capabilities.learn(ALICE, OLD_HERMIT)
    services.capabilities.uses_reply_fields(ALICE)
    assert services.capabilities.supports(ALICE, REPLIES)
    assert services.capabilities.supports(ALICE, GROUPS)


def test_repeated_attempt_has_the_same_form_and_id(world):
    """Otherwise the recipient would show two messages."""
    world.exchange.old_programs[ALICE] = OLD_HERMIT
    world.send(world.alice, BOB, "Are you there?")
    question = world.last(world.bob, ALICE)
    message = world.bob.messaging.send(ALICE, "Yes", question.id)
    world.bob.run()
    (first,) = world.bob.transport.submissions
    first.report(DeliveryOutcome.UNCONFIRMED)
    world.bob.run()
    world.bob.transport.submissions.clear()
    first_id = world.bob.message_repository.get(message.id).protocol_message_id

    # Alice installs the new version in the meantime, and Bob starts Hermit again.
    world.exchange.old_programs.clear()
    world.bob.capabilities.learn(ALICE, protocol.own_support())
    bob = world.restart(BOB)
    assert bob.messaging.retry(message.id)
    bob.run()
    (second,) = bob.transport.submissions
    assert second.text == first.text and second.text.startswith("> ")
    assert bob.message_repository.get(message.id).protocol_message_id == first_id


def test_unreachable_program_does_not_stop_a_reply(world):
    """LXMF makes its own attempts, as for every other message."""
    world.send(world.alice, BOB, "Are you there?")
    world.bob.transport.ask_capabilities = lambda _address, on_answer: on_answer(False, None)
    reply = world.send(world.bob, ALICE, "Yes", world.last(world.bob, ALICE).id)
    assert reply.delivery_status is DeliveryStatus.DELIVERED
    assert reply.reply.form is ReplyForm.TEXT

    # An answer that has become too old is better than none.
    world.bob.capabilities.learn(ALICE, protocol.own_support())
    world.bob.clock.now += 365 * 24 * 3600
    later = world.send(world.bob, ALICE, "Still here", world.last(world.bob, ALICE).id)
    assert later.reply.form is ReplyForm.FIELDS


def test_ordinary_messages_ask_nothing(world):
    world.bob.transport.ask_capabilities = lambda *_: pytest.fail("Hermit has asked")
    assert world.send(world.bob, ALICE, "hello").delivery_status is DeliveryStatus.DELIVERED


def test_only_messages_that_others_can_know_are_answered(world):
    failed = world.bob.messaging.send(ALICE, "nobody gets this")
    with pytest.raises(ValidationError, match=CANNOT_ANSWER):
        world.bob.messaging.send(ALICE, "about that", failed.id)
    world.exchange.offline.add(ALICE)
    world.exchange.run()
    assert world.bob.message_repository.get(failed.id).delivery_status is DeliveryStatus.FAILED
    with pytest.raises(ValidationError, match=CANNOT_ANSWER):
        world.bob.messaging.send(ALICE, "about that", failed.id)
    assert len(world.bob.messaging.history(ALICE, 10)) == 1


def test_original_must_be_in_the_same_conversation(world):
    world.send(world.charlie, BOB, "secret of Charlie")
    secret = world.last(world.bob, CHARLIE)
    with pytest.raises(ValidationError, match=ORIGINAL_IS_GONE):
        world.bob.messaging.send(ALICE, "look at this", secret.id)
    with pytest.raises(ValidationError, match=ORIGINAL_IS_GONE):
        world.bob.messaging.send(ALICE, "look at this", 999)
    assert world.bob.messaging.history(ALICE, 10) == []


@pytest.mark.parametrize("text", ["", "  \n "])
def test_empty_replies_are_not_sent(world, text):
    world.send(world.alice, BOB, "Are you there?")
    with pytest.raises(ValidationError):
        world.bob.messaging.send(ALICE, text, world.last(world.bob, ALICE).id)
    assert len(world.bob.messaging.history(ALICE, 10)) == 1


# --- Missing originals and forged references ------------------------------------------------------


def test_unknown_original_shows_only_what_the_sender_claims(world):
    reference = Reference("ab" * 32, quote="something I never wrote")
    world.bob.core.handle_incoming(incoming(ALICE, "I agree", "r1", reply=reference))
    message = world.last(world.bob, ALICE)
    assert message.reply.original is None
    assert message.reply.reference.quote == "something I never wrote"


def test_stored_original_wins_over_a_forged_quotation(world):
    mine = world.send(world.bob, ALICE, "I like tea")
    reference = Reference(mine.protocol_message_id, quote="I hate tea")
    world.bob.core.handle_incoming(incoming(ALICE, "Really?", "r1", reply=reference))
    message = world.last(world.bob, ALICE)
    assert message.reply.original.excerpt == "I like tea"
    assert message.reply.reference.quote is None  # It is not even stored.


def test_reference_to_another_conversation_reveals_nothing(world):
    secret = world.send(world.bob, CHARLIE, "secret for Charlie")
    reference = Reference(secret.protocol_message_id)
    world.bob.core.handle_incoming(incoming(ALICE, "Tell me", "r1", reply=reference))
    message = world.last(world.bob, ALICE)
    assert message.reply.original is None and message.reply.reference.quote is None
    assert world.bob.message_repository.replies_to(secret) == []


def test_profiles_never_share_originals(world, tmp_path):
    world.send(world.alice, BOB, "in the first profile")
    question = world.last(world.bob, ALICE)
    other = Services(Database(tmp_path / "other-profile.db"), BOB)
    other.contacts.add("Alice", ALICE)
    reference = Reference(question.protocol_message_id)
    other.core.handle_incoming(incoming(ALICE, "answer", "r1", reply=reference))
    assert world.last(other, ALICE).reply.original is None
    other.database.close()


def test_original_that_arrives_later_is_found(world):
    reference = Reference("cd" * 32, quote="claimed")
    world.bob.core.handle_incoming(incoming(ALICE, "answer", "r1", reply=reference))
    reply = world.last(world.bob, ALICE)
    world.bob.events.clear()
    world.bob.core.handle_incoming(incoming(ALICE, "the original", "cd" * 32))
    (update,) = world.bob.events_of(MessageUpdated)
    assert update.message.id == reply.id
    assert update.message.reply.original.excerpt == "the original"
    assert update.message.reply.reference.quote is None


def test_reply_of_a_stranger_stays_a_request(world):
    stranger = "ee" * 16
    reference = Reference("ab" * 32, quote="hello")
    world.bob.core.handle_incoming(incoming(stranger, "hi", "s1", reply=reference))
    assert world.last(world.bob, stranger).reply.original is None
    with pytest.raises(ValidationError, match="contacts"):
        world.bob.messaging.send(stranger, "who are you?", world.last(world.bob, stranger).id)


def test_held_back_reply_keeps_its_reference(world):
    mine = world.send(world.bob, ALICE, "I like tea")
    unverified = incoming(ALICE, "Me too", "r1", SignatureState.SOURCE_UNKNOWN, raw=b"r1")
    reference = Reference(mine.protocol_message_id)
    verified = incoming(ALICE, "Me too", "r1", raw=b"r1", reply=reference)
    world.bob.transport.verified[b"r1"] = unverified
    world.bob.core.handle_incoming(unverified)
    assert world.bob.messaging.quarantined_count() == 1
    world.bob.transport.verified[b"r1"] = verified
    world.bob.core.handle_announce(ALICE)
    assert world.last(world.bob, ALICE).reply.original.id == mine.id


def test_repeated_reply_is_stored_once(world):
    reference = Reference("ab" * 32, quote="hello")
    for _ in range(3):
        world.bob.core.handle_incoming(incoming(ALICE, "hi", "r1", reply=reference))
    assert len(world.bob.messaging.history(ALICE, 10)) == 1
    assert len(world.bob.database.query("SELECT * FROM message_replies")) == 1


# --- Deleting -------------------------------------------------------------------------------------


def test_nothing_of_a_deleted_original_remains(world):
    world.send(world.alice, BOB, "my secret address")
    question = world.last(world.bob, ALICE)
    reply = world.send(world.bob, ALICE, "Noted", question.id)
    world.bob.events.clear()
    world.bob.messaging.delete(question.id)

    assert [event.message.id for event in world.bob.events_of(MessageDeleted)] == [question.id]
    (update,) = world.bob.events_of(MessageUpdated)
    assert (update.message.id, update.message.reply.original) == (reply.id, None)
    assert update.message.reply.reference == Reference(question.protocol_message_id)
    dump = "\n".join(world.bob.database._connection.iterdump())
    assert "secret" not in dump
    # Alice still has her own copy.
    assert world.last(world.alice, BOB).reply.original.excerpt == "my secret address"


def test_retry_after_the_original_was_deleted_quotes_nothing(world):
    world.send(world.alice, BOB, "my secret address")
    question = world.last(world.bob, ALICE)
    world.exchange.offline.add(ALICE)
    reply = world.send(world.bob, ALICE, "Noted", question.id)
    assert reply.delivery_status is DeliveryStatus.FAILED
    world.bob.messaging.delete(question.id)
    world.exchange.offline.clear()
    world.bob.messaging.retry(reply.id)
    world.exchange.run()
    assert world.bob.message_repository.get(reply.id).delivery_status is DeliveryStatus.DELIVERED
    assert "secret" not in repr(world.submissions("Noted")[ALICE])


def test_deleting_a_reply_or_a_conversation_removes_the_references(world):
    world.send(world.alice, BOB, "one")
    first = world.last(world.bob, ALICE)
    reply = world.send(world.bob, ALICE, "two", first.id)
    world.send(world.bob, ALICE, "three", first.id)
    world.bob.messaging.delete(reply.id)
    assert len(world.bob.database.query("SELECT * FROM message_replies")) == 1
    world.bob.contacts.delete(ALICE, delete_history=True)
    assert world.bob.database.query("SELECT * FROM message_replies") == []


def test_message_under_way_cannot_be_deleted(world):
    message = world.bob.messaging.send(ALICE, "hello")
    with pytest.raises(ValidationError, match=STILL_UNDER_WAY):
        world.bob.messaging.delete(message.id)
    world.exchange.run()
    world.bob.messaging.delete(message.id)
    world.bob.messaging.delete(message.id)  # A second click does nothing.
    assert world.bob.messaging.history(ALICE, 10) == []


# --- Groups ---------------------------------------------------------------------------------------


def test_all_members_see_the_same_original(world):
    group_id = world.group(BOB, CHARLIE)
    conversation = conversation_of(group_id)
    question = world.send_group(world.alice, group_id, "Has anyone tested the new version?")
    at_bob = world.last(world.bob, conversation)
    # Every member has got a message with another id of LXMF.
    ids = {world.last(s, conversation).protocol_message_id for s in (world.bob, world.charlie)}
    assert len(ids) == 2

    answer = world.send_group(world.bob, group_id, "I tested it yesterday.", at_bob.id)
    at_charlie = world.last(world.charlie, conversation)
    assert at_charlie.reply.original.sender_address == ALICE
    assert at_charlie.reply.original.excerpt == "Has anyone tested the new version?"
    at_alice = world.last(world.alice, conversation)
    assert at_alice.reply.original.id == question.id and at_alice.reply.original.is_outgoing

    # An answer to the answer quotes only the text of Bob.
    world.send_group(world.charlie, group_id, "Me too", at_charlie.id)
    last = world.last(world.alice, conversation)
    assert last.reply.original.sender_address == BOB
    assert last.reply.original.excerpt == "I tested it yesterday."
    assert world.last(world.bob, conversation).reply.original.id == answer.id


def test_group_references_survive_a_restart(world):
    group_id = world.group(BOB, CHARLIE)
    conversation = conversation_of(group_id)
    question = world.send_group(world.alice, group_id, "question")
    world.send_group(world.bob, group_id, "answer", world.last(world.bob, conversation).id)
    before = world.last(world.alice, conversation)
    alice = world.restart(ALICE)
    after = world.last(alice, conversation)
    assert after == before and after.reply.original.id == question.id


def test_old_members_get_text_and_new_ones_a_reference(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.old_programs[CHARLIE] = OLD_HERMIT
    world.send_group(world.alice, group_id, "Are you available tomorrow?")
    question = world.last(world.bob, conversation_of(group_id))
    world.bob.capabilities.learn(CHARLIE, OLD_HERMIT)
    world.send_group(world.bob, group_id, "Yes", question.id)
    sent = world.submissions("Yes")
    assert sent[CHARLIE].text == "> Alice: Are you available tomorrow?\n\nYes"
    assert sent[CHARLIE].event.reply_to is None
    assert sent[ALICE].text == "Yes"
    assert sent[ALICE].event.reply_to == GroupReference(
        question.logical_id, ALICE, "Are you available tomorrow?"
    )
    # Both are the same message of the group.
    assert sent[CHARLIE].event.message_id == sent[ALICE].event.message_id
    assert "private name" not in repr(world.exchange.transmitted)


@pytest.mark.parametrize("is_old", [False, True])
def test_new_member_does_not_learn_what_was_written_before(world, is_old):
    group_id = world.group(BOB)
    question = world.send_group(world.alice, group_id, "a secret of Alice and Bob")
    world.alice.groups.invite(group_id, [CHARLIE])
    world.exchange.run()
    world.charlie.groups.accept(group_id)
    world.exchange.run()
    if is_old:
        world.exchange.old_programs[CHARLIE] = OLD_HERMIT
        for services in (world.alice, world.bob):
            services.capabilities.learn(CHARLIE, OLD_HERMIT)
    at_bob = world.last(world.bob, conversation_of(group_id))
    world.send_group(world.alice, group_id, "first reply", question.id)
    world.send_group(world.bob, group_id, "second reply", at_bob.id)
    for text in ("first reply", "second reply"):
        sent = world.submissions(text)
        assert "secret" not in repr(sent[CHARLIE])
        if is_old:
            assert sent[CHARLIE].text == f"> {NOT_FOR_NEW_MEMBERS}\n\n{text}"
    received = world.last(world.charlie, conversation_of(group_id))
    assert (received.reply is None) == is_old
    if not is_old:
        assert received.reply.original is None and received.reply.reference.quote is None
    # Bob was there, so he gets the quotation as well.
    assert "secret" in repr(world.submissions("first reply")[BOB])


def test_group_reference_needs_the_right_author(world):
    group_id = world.group(BOB, CHARLIE)
    conversation = conversation_of(group_id)
    question = world.send_group(world.alice, group_id, "I like tea")
    forged = GroupReference(question.logical_id, CHARLIE, "I hate tea")
    inject(world, BOB, ALICE, GroupMessage(group_id, "77" * 16, 3, forged), "Charlie said it")
    message = world.last(world.alice, conversation)
    assert message.content == "Charlie said it" and message.reply.original is None


def test_group_reply_that_arrives_before_its_original(world):
    group_id = world.group(BOB, CHARLIE)
    conversation = conversation_of(group_id)
    revision = world.bob.groups.get(group_id).revision
    reference = GroupReference("55" * 16, CHARLIE, "claimed")
    inject(world, ALICE, BOB, GroupMessage(group_id, "66" * 16, revision, reference), "reply")
    assert world.last(world.bob, conversation).reply.reference.quote == "claimed"
    inject(world, CHARLIE, BOB, GroupMessage(group_id, "55" * 16, revision), "original")
    reply = next(m for m in world.bob.messaging.history(conversation, 10) if m.content == "reply")
    assert (reply.reply.original.excerpt, reply.reply.reference.quote) == ("original", None)


def test_held_group_message_keeps_its_reference(world):
    group_id = world.group(BOB, CHARLIE)
    conversation = conversation_of(group_id)
    question = world.send_group(world.bob, group_id, "question")
    group = world.bob.groups.get(group_id)
    reference = GroupReference(question.logical_id, BOB, "claimed")
    event = GroupMessage(group_id, "66" * 16, group.revision + 1, reference)
    inject(world, CHARLIE, BOB, event, "reply")
    assert world.last(world.bob, conversation).id == question.id  # Held back.
    world.exchange.run()
    with world.bob.database.transaction():
        world.bob.database.execute("UPDATE groups SET revision = revision + 1")
    world.bob.group_messages.release(group_id)
    assert world.last(world.bob, conversation).reply.original.id == question.id


def inject(world, source, target, event, text):
    message = incoming(source, text, event.message_id * 2, extension=protocol.encode(event))
    world.exchange.nodes[target].core.handle_incoming(message)


# --- Storage --------------------------------------------------------------------------------------


def test_references_survive_a_restart(world):
    world.send(world.alice, BOB, "question")
    question = world.last(world.bob, ALICE)
    world.send(world.bob, ALICE, "answer", question.id)
    unknown = Reference("ab" * 32, quote="claimed")
    world.bob.core.handle_incoming(incoming(ALICE, "other", "r9", reply=unknown))
    before = world.bob.messaging.history(ALICE, 10)
    bob = world.restart(BOB)
    assert bob.messaging.history(ALICE, 10) == before
    assert before[1].reply.original.id == question.id
    assert before[2].reply.reference == unknown


def test_window_around_a_message(services):
    repository = services.message_repository
    for number in range(300):
        repository.add_incoming(ALICE, f"m{number}", str(number), None, number, number)
        repository.add_incoming(BOB, f"b{number}", "other", None, number, number)
    target = repository.page(ALICE, 300)[100]
    window = services.messaging.history_around(ALICE, target.id, 50)
    assert [message.content for message in window.messages] == [str(n) for n in range(75, 126)]
    assert window.has_earlier and window.has_later
    following = services.messaging.history_after(ALICE, 50, window.messages[-1])
    assert [message.content for message in following] == [str(n) for n in range(126, 176)]
    assert services.messaging.history_after(ALICE, 50, repository.page(ALICE, 1)[0]) == []
    assert services.messaging.history_around(BOB, target.id, 50) is None
    everything = repository.page(ALICE, 300)
    start = services.messaging.history_around(ALICE, everything[0].id, 50)
    assert len(start.messages) == 26 and not start.has_earlier and start.has_later
    end = services.messaging.history_around(ALICE, everything[274].id, 50)
    assert end.messages[-1] == everything[-1] and end.has_earlier and not end.has_later


def test_large_conversation_stays_fast(services):
    """Every step uses an index. 50,000 messages are never read completely."""
    db, count = services.database, 50_000
    with db.transaction():
        db.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?) "
            "INSERT INTO messages (protocol_message_id, peer_address, direction, content, "
            "created_at, received_at, is_read) "
            "SELECT printf('%064x', i), ?, 'in', 'text ' || i, i, i, 1 FROM n",
            (count, ALICE),
        )
        db.execute(
            "INSERT INTO message_replies (message_id, original_id) "
            "SELECT id, printf('%064x', id - 1) FROM messages WHERE id > 1"
        )
    repository = services.message_repository
    start = time.perf_counter()
    page = repository.page(ALICE, 50)
    window = services.messaging.history_around(ALICE, 200, 50)
    answers = repository.replies_to(window.messages[25])
    seconds = time.perf_counter() - start
    assert page[-1].reply.original.excerpt == f"text {count - 1}"
    assert window.messages[25].id == 200 and [message.id for message in answers] == [201]
    assert seconds < 1.0
    for condition in ("<= 5", ">= 5"):
        plan = db.query(
            f"EXPLAIN QUERY PLAN {repositories._MESSAGES} WHERE m.peer_address = 'x' "
            f"AND {repositories._ORDER} {condition} ORDER BY {repositories._ORDER}, m.id"
        )
        steps = [row["detail"] for row in plan]
        assert "idx_messages_conversation (peer_address=? AND <expr>" in steps[0]
        assert not any(step.startswith("SCAN") or "TEMP B-TREE" in step for step in steps)


def test_new_original_does_not_repeat_its_event(world):
    world.bob.events.clear()
    world.send(world.alice, BOB, "hello")
    assert len(world.bob.events_of(MessageAdded)) == 1
    assert world.bob.events_of(MessageUpdated) == []
