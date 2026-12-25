"""Groups between several complete profiles without a real network."""

from dataclasses import replace

import pytest

from fakes import ALICE, BOB, Exchange, Services, Submission, incoming
from hermit.config.settings import MessagePolicy
from hermit.core import group_messages, protocol
from hermit.core.errors import ValidationError
from hermit.core.events import MessageAdded
from hermit.core.group_messages import MAX_HELD_PER_SENDER
from hermit.core.group_service import CONFIRMATION_SECONDS, EVENT_LIFETIME_SECONDS
from hermit.core.protocol import (
    Change,
    GroupAccept,
    GroupClosed,
    GroupDismissal,
    GroupInvite,
    GroupLeave,
    GroupMessage,
    GroupReadReceipt,
    GroupSnapshot,
    GroupStateRequest,
    Member,
)
from hermit.models.group import GroupState, MemberState, conversation_of
from hermit.models.message import DeliveryOutcome, DeliveryStatus, SignatureState
from hermit.storage.database import Database

CHARLIE = "33" * 16
EVE = "ee" * 16
NAMES = {ALICE: "Alice", BOB: "Bob", CHARLIE: "Charlie", EVE: "Eve"}


class World:
    """Alice knows everybody. Bob and Charlie only know Alice, and nobody knows Eve."""

    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.exchange = Exchange()
        self.alice, self.bob, self.charlie, self.eve = (self.start(address) for address in NAMES)
        for address in (BOB, CHARLIE):
            self.alice.contacts.add(NAMES[address], address)
            self.exchange.nodes[address].contacts.add("Alice", ALICE)

    def start(self, address, now=None):
        services = Services(Database(self.tmp_path / f"{address[:2]}.db"), address)
        services.clock.now = now or services.clock.now
        services.settings = replace(services.settings, display_name=NAMES[address])
        return self.exchange.add(address, services)

    def restart(self, address):
        """End the program in the middle of what it is doing, and start it again."""
        old = self.exchange.nodes[address]
        old.database.close()
        new = self.start(address, old.clock.now)
        new.settings = old.settings
        new.core.group_messages.start("not sent", "unknown")
        return new

    def group(self, *addresses, name="Friends"):
        """A group of Alice that all the others have joined."""
        group_id = self.alice.groups.create(name, addresses).id
        self.exchange.run()
        for address in addresses:
            self.exchange.nodes[address].groups.accept(group_id)
            self.exchange.run()
        return group_id

    def inject(self, source, target, event, text="", signature=SignatureState.VALID):
        """An event as somebody could send it with a modified program."""
        submission = Submission(target, text, 1.0, lambda _: None, protocol.encode(event))
        if signature is SignatureState.VALID:
            self.exchange.deliver(source, submission)
        else:
            self.exchange.nodes[target].messaging.handle_incoming(
                incoming(source, text, "x", signature, extension=submission.extension)
            )

    def close(self):
        for services in self.exchange.nodes.values():
            services.database.close()


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path)
    yield world
    world.close()


def member_addresses(services, group_id):
    return {member.address for member in services.groups.members(group_id)}


def texts(services, group_id):
    return [m.content for m in services.messaging.history(conversation_of(group_id), 100)]


def state_of(services, group_id):
    group = services.groups.get(group_id)
    return group.state if group else None


# --- Invitations ----------------------------------------------------------------------------------


def test_nobody_is_a_member_without_consent(world):
    group_id = world.alice.groups.create("Friends", [BOB, CHARLIE]).id
    world.exchange.run()
    assert member_addresses(world.alice, group_id) == {ALICE}
    group = world.bob.groups.get(group_id)
    assert (group.name, group.state, group.owner_address) == ("Friends", GroupState.INVITED, ALICE)
    # Neither the list of members nor the other invitations are revealed.
    assert world.bob.groups.members(group_id) == []
    assert group.member_count == 1
    with pytest.raises(ValidationError):
        world.bob.group_messages.send(group_id, "hello")


def test_accepting_an_invitation_makes_a_member(world):
    group_id = world.group(BOB, CHARLIE)
    for services in (world.alice, world.bob, world.charlie):
        assert member_addresses(services, group_id) == {ALICE, BOB, CHARLIE}
        group = services.groups.get(group_id)
        assert (group.state, group.revision, group.member_count) == (GroupState.ACTIVE, 3, 3)
        assert not group.is_uncertain


def test_declined_invitation_leaves_nothing_behind(world):
    group_id = world.alice.groups.create("Friends", [BOB]).id
    world.exchange.run()
    world.bob.groups.decline(group_id)
    world.exchange.run()
    assert world.bob.groups.get(group_id) is None
    assert [m.state for m in world.alice.groups.invitations(group_id)] == [MemberState.DECLINED]
    assert member_addresses(world.alice, group_id) == {ALICE}


def test_withdrawn_invitation_disappears(world):
    group_id = world.alice.groups.create("Friends", [BOB]).id
    world.exchange.run()
    world.alice.groups.remove_member(group_id, BOB)
    world.exchange.run()
    assert world.bob.groups.get(group_id) is None
    assert world.alice.groups.invitations(group_id) == []
    # Whoever answers an old invitation does not become a member.
    invitation = next(e for e in world.exchange.events() if isinstance(e, GroupInvite))
    world.inject(BOB, ALICE, GroupAccept(group_id, invitation.invitation_id, "Bob"))
    assert member_addresses(world.alice, group_id) == {ALICE}


def test_only_the_invited_user_can_accept(world):
    group_id = world.alice.groups.create("Friends", [BOB]).id
    world.exchange.run()
    invitation = next(e for e in world.exchange.events() if isinstance(e, GroupInvite))
    world.inject(EVE, ALICE, GroupAccept(group_id, invitation.invitation_id, "Bob"))
    world.inject(BOB, ALICE, GroupAccept(group_id, "00" * 16, "Bob"))
    assert member_addresses(world.alice, group_id) == {ALICE}


@pytest.mark.parametrize(
    ("policy", "arrives"),
    [
        (MessagePolicy.EVERYONE, True),
        (MessagePolicy.REQUESTS, True),
        (MessagePolicy.CONTACTS, False),
    ],
)
def test_invitation_of_a_stranger_follows_the_privacy_settings(world, policy, arrives):
    world.bob.policy = policy
    world.eve.contacts.add("Bob", BOB)
    group_id = world.eve.groups.create("Club", [BOB]).id
    world.exchange.run()
    assert (world.bob.groups.get(group_id) is not None) is arrives
    if not arrives:  # Eve learns that it did not work, but not why.
        assert world.eve.groups.invitations(group_id)[0].state is MemberState.UNSUPPORTED


def test_contacts_can_invite_in_every_mode_and_blocked_ones_in_none(world):
    world.bob.policy = MessagePolicy.CONTACTS
    first = world.alice.groups.create("First", [BOB]).id
    world.exchange.run()
    assert state_of(world.bob, first) is GroupState.INVITED
    world.bob.policy = MessagePolicy.EVERYONE
    world.bob.contacts.block(ALICE)
    second = world.alice.groups.create("Second", [BOB]).id
    world.exchange.run()
    assert world.bob.groups.get(second) is None


def test_strangers_cannot_flood_the_list_with_invitations(world):
    for number in range(60):
        world.inject(EVE, BOB, GroupInvite(f"{number:032x}", "00" * 16, "Spam", 1))
    assert len(world.bob.messaging.conversations()) == 50 + 1  # And the contact Alice.


def test_unreachable_user_gets_the_invitation_later(world):
    world.exchange.offline.add(BOB)
    group_id = world.alice.groups.create("Friends", [BOB]).id
    world.exchange.run()
    invited = world.alice.groups.invitations(group_id)[0]
    assert not world.alice.groups.is_invitation_delivered(invited)
    world.exchange.offline.clear()
    world.exchange.run(3600)
    assert world.alice.groups.is_invitation_delivered(invited)
    assert state_of(world.bob, group_id) is GroupState.INVITED


def test_invitation_that_never_arrives_expires(world):
    world.exchange.offline.add(BOB)
    group_id = world.alice.groups.create("Friends", [BOB]).id
    world.exchange.run(EVENT_LIFETIME_SECONDS + 1)
    assert world.alice.groups.invitations(group_id)[0].state is MemberState.EXPIRED
    assert world.alice.groups.can_be_invited(group_id) == [BOB, CHARLIE]


def test_program_without_groups_is_named_as_the_reason(world):
    world.bob.core.capabilities_for = lambda _address: [1, ["receipts"]]
    group_id = world.alice.groups.create("Friends", [BOB]).id
    world.exchange.run()
    assert world.alice.groups.invitations(group_id)[0].state is MemberState.UNSUPPORTED
    assert world.exchange.events() == []


def test_only_contacts_of_the_profile_can_be_invited(world):
    world.alice.messaging.handle_incoming(incoming(EVE, "let me in"))  # A request.
    world.alice.contacts.block(CHARLIE)
    for address in (EVE, CHARLIE, ALICE, "44" * 16):
        with pytest.raises(ValidationError):
            world.alice.groups.create("Friends", [BOB, address])
    with pytest.raises(ValidationError):
        world.alice.groups.create("Friends", [])
    with pytest.raises(ValidationError):
        world.alice.groups.create("  ", [BOB])
    assert all(c.group_state is None for c in world.alice.messaging.conversations())


def test_size_of_a_group_is_limited(world):
    world.alice.settings = replace(world.alice.settings, max_group_members=2)
    with pytest.raises(ValidationError, match="up to 2 members"):
        world.alice.groups.create("Friends", [BOB, CHARLIE])
    group_id = world.alice.groups.create("Friends", [BOB]).id
    assert world.alice.groups.free_places(group_id) == 0  # An invitation takes a place.
    with pytest.raises(ValidationError):
        world.alice.groups.invite(group_id, [CHARLIE])
    world.alice.groups.remove_member(group_id, BOB)
    world.alice.groups.invite(group_id, [CHARLIE])


def test_default_limit_is_32_members_including_the_owner(world):
    assert world.alice.groups.free_places() == 31


# --- Messages -------------------------------------------------------------------------------------


def test_one_message_reaches_every_member(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.transmitted.clear()
    message = world.alice.group_messages.send(group_id, "Hello\nпривет 👋")
    world.exchange.run()
    sent = [submission for _, submission in world.exchange.transmitted]
    assert sorted(s.address for s in sent) == [BOB, CHARLIE]
    assert {s.event.message_id for s in sent} == {message.logical_id}
    for services in (world.alice, world.bob, world.charlie):
        assert texts(services, group_id) == ["Hello\nпривет 👋"]
    received = world.bob.messaging.history(conversation_of(group_id), 10)[0]
    assert (received.sender_address, received.logical_id) == (ALICE, message.logical_id)
    # The other conversations of the members are not touched.
    assert world.bob.messaging.history(ALICE, 10) == []


def test_all_members_can_talk_to_each_other(world):
    """Bob and Charlie are not contacts, and both only accept messages from contacts."""
    world.bob.policy = world.charlie.policy = MessagePolicy.CONTACTS
    group_id = world.group(BOB, CHARLIE)
    for services, text in ((world.alice, "a"), (world.bob, "b"), (world.charlie, "c")):
        services.group_messages.send(group_id, text)
        world.exchange.run(1)
    for services in (world.alice, world.bob, world.charlie):
        assert sorted(texts(services, group_id)) == ["a", "b", "c"]
    # The common group does not make Charlie a contact of Bob.
    world.bob.messaging.handle_incoming(incoming(CHARLIE, "psst", "direct"))
    assert world.bob.messaging.history(CHARLIE, 10) == []


def test_history_and_members_survive_a_restart(world):
    group_id = world.group(BOB, CHARLIE)
    world.bob.group_messages.send(group_id, "before")
    world.exchange.run()
    bob = world.restart(BOB)
    assert texts(bob, group_id) == ["before"]
    assert member_addresses(bob, group_id) == {ALICE, BOB, CHARLIE}
    bob.group_messages.send(group_id, "after")
    world.exchange.run()
    assert texts(world.charlie, group_id) == ["before", "after"]


def test_message_with_known_id_is_not_shown_again(world):
    group_id = world.group(BOB)
    revision = world.bob.groups.get(group_id).revision
    event = GroupMessage(group_id, "ab" * 16, revision)
    world.inject(ALICE, BOB, event, "hello")
    world.inject(ALICE, BOB, event, "hello")
    # Even if it is a different LXMF message.
    world.inject(ALICE, BOB, event, "hello again")
    assert texts(world.bob, group_id) == ["hello"]


def test_same_id_of_another_member_is_another_message(world):
    group_id = world.group(BOB, CHARLIE)
    event = GroupMessage(group_id, "ab" * 16, 3)
    world.inject(ALICE, BOB, event, "from Alice")
    world.inject(CHARLIE, BOB, event, "from Charlie")
    assert texts(world.bob, group_id) == ["from Alice", "from Charlie"]


def test_messages_of_strangers_are_ignored(world):
    group_id = world.group(BOB)
    revision = world.bob.groups.get(group_id).revision
    world.inject(EVE, BOB, GroupMessage(group_id, "ab" * 16, revision), "I am Alice")
    world.inject(ALICE, BOB, GroupMessage("99" * 16, "ab" * 16, revision), "unknown group")
    world.inject(
        ALICE,
        BOB,
        GroupMessage(group_id, "cd" * 16, revision),
        "forged",
        signature=SignatureState.INVALID,
    )
    assert texts(world.bob, group_id) == []
    assert [c.peer_address for c in world.bob.messaging.conversations()] == [
        conversation_of(group_id),
        ALICE,
    ]


def test_unverified_group_message_waits_for_the_identity(world):
    group_id = world.group(BOB, CHARLIE)
    world.bob.policy = MessagePolicy.CONTACTS
    extension = protocol.encode(GroupMessage(group_id, "ab" * 16, 3))
    unknown = incoming(CHARLIE, "hi", "q", SignatureState.SOURCE_UNKNOWN, extension=extension)
    world.bob.transport.verified[unknown.raw] = unknown
    world.bob.messaging.handle_incoming(unknown)
    assert texts(world.bob, group_id) == []
    world.bob.transport.verified[unknown.raw] = replace(unknown, signature=SignatureState.VALID)
    world.bob.core.handle_announce(CHARLIE)
    assert texts(world.bob, group_id) == ["hi"]


def test_blocked_member_is_neither_heard_nor_addressed(world):
    group_id = world.group(BOB, CHARLIE)
    world.bob.contacts.block(CHARLIE)
    world.charlie.group_messages.send(group_id, "can you hear me?")
    message = world.bob.group_messages.send(group_id, "only for Alice")
    world.exchange.run()
    assert texts(world.bob, group_id) == ["only for Alice"]
    assert [r.address for r in world.bob.group_messages.recipients(message.id)] == [ALICE]
    assert "only for Alice" not in texts(world.charlie, group_id)


def test_names_are_never_mixed_up(world):
    """Eve calls herself Alice. Her address is shown because she is not a contact."""
    world.alice.contacts.add("Eve", EVE)
    world.eve.settings = replace(world.eve.settings, display_name="Alice")
    group_id = world.group(BOB, EVE)
    names = world.bob.groups.names(group_id)
    assert names[ALICE] == "Alice"
    assert names[EVE].startswith("Alice (eeee")


def test_empty_group_has_nobody_to_write_to(world):
    group_id = world.alice.groups.create("Friends", [BOB]).id
    assert world.alice.group_messages.obstacle(group_id) == group_messages.NOBODY
    with pytest.raises(ValidationError):
        world.alice.group_messages.send(group_id, "hello?")


# --- Delivery to each member ----------------------------------------------------------------------


def test_message_is_only_delivered_when_everybody_has_it(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.offline.add(CHARLIE)
    message_id = world.alice.group_messages.send(group_id, "hello").id
    world.exchange.run()
    message = world.alice.message_repository.get(message_id)
    assert (message.progress.delivered, message.progress.total) == (1, 2)
    assert (message.progress.failed, message.progress.pending) == (1, 0)
    assert message.delivery_status is DeliveryStatus.FAILED
    states = {r.address: r.delivery_status for r in recipients(world.alice, message_id)}
    assert states == {BOB: DeliveryStatus.DELIVERED, CHARLIE: DeliveryStatus.FAILED}

    # Only the missing one gets it again, and it is the same message.
    world.exchange.offline.clear()
    world.exchange.transmitted.clear()
    assert world.alice.group_messages.retry(message_id)
    world.exchange.run()
    assert [s.address for _, s in world.exchange.transmitted] == [CHARLIE]
    message = world.alice.message_repository.get(message_id)
    assert message.delivery_status is DeliveryStatus.DELIVERED
    assert message.progress.delivered == message.progress.total == 2
    assert texts(world.charlie, group_id) == ["hello"]
    assert not world.alice.group_messages.retry(message_id)


def recipients(services, message_id):
    return services.group_messages.recipients(message_id)


def test_partial_delivery_is_still_known_after_a_restart(world):
    group_id = world.group(BOB, CHARLIE)
    message_id = world.alice.group_messages.send(group_id, "hello").id
    world.alice.run()
    for submission in world.alice.transport.submissions:
        if submission.address == BOB:
            submission.report(DeliveryOutcome.DELIVERED)
    world.alice.run()
    alice = world.restart(ALICE)
    message = alice.message_repository.get(message_id)
    assert message.delivery_status is DeliveryStatus.UNKNOWN
    assert (message.progress.delivered, message.progress.pending) == (1, 0)
    states = {r.address: r.delivery_status for r in recipients(alice, message_id)}
    assert states == {BOB: DeliveryStatus.DELIVERED, CHARLIE: DeliveryStatus.UNKNOWN}


def test_recipients_are_fixed_when_the_message_is_written(world):
    group_id = world.group(BOB)
    world.exchange.offline.add(BOB)
    message_id = world.alice.group_messages.send(group_id, "early").id
    world.exchange.run()
    world.exchange.offline.clear()
    world.alice.groups.invite(group_id, [CHARLIE])
    world.exchange.run()
    world.charlie.groups.accept(group_id)
    world.exchange.run(3600)
    world.alice.group_messages.retry(message_id)
    world.exchange.run()
    assert [r.address for r in recipients(world.alice, message_id)] == [BOB]
    assert texts(world.charlie, group_id) == []


# --- Read receipts --------------------------------------------------------------------------------


def look(services, group_id):
    history = services.messaging.history(conversation_of(group_id), 100)
    services.receipts.messages_seen([m.id for m in history if not m.is_outgoing])


def test_receipts_are_counted_for_each_member(world):
    group_id = world.group(BOB, CHARLIE)
    world.bob.send_receipts = True  # Charlie has not allowed them.
    message_id = world.alice.group_messages.send(group_id, "hello").id
    world.exchange.run()
    look(world.bob, group_id)
    look(world.charlie, group_id)
    world.exchange.run(10)
    message = world.alice.message_repository.get(message_id)
    assert (message.progress.read, message.progress.delivered) == (1, 2)
    assert message.read_at is None  # Not everybody has read it.
    read = {r.address: r.read_at is not None for r in recipients(world.alice, message_id)}
    assert read == {BOB: True, CHARLIE: False}


def test_receipts_only_go_to_the_author(world):
    group_id = world.group(BOB, CHARLIE)
    world.bob.send_receipts = True
    for text in ("one", "two"):
        world.alice.group_messages.send(group_id, text)
    world.exchange.run()
    world.exchange.transmitted.clear()
    look(world.bob, group_id)
    world.exchange.run(10)
    receipts = [(source, s.address, s.event) for source, s in world.exchange.transmitted]
    assert [(source, target) for source, target, _ in receipts] == [(BOB, ALICE)]
    assert isinstance(receipts[0][2], GroupReadReceipt)
    assert len(receipts[0][2].message_ids) == 2


def test_receipt_of_a_stranger_or_for_a_strange_message_has_no_effect(world):
    group_id = world.group(BOB)
    message = world.alice.group_messages.send(group_id, "hello")
    world.exchange.run()
    for source, group, logical in (
        (CHARLIE, group_id, message.logical_id),
        (BOB, "99" * 16, message.logical_id),
        (BOB, group_id, "ff" * 16),
    ):
        world.inject(source, ALICE, GroupReadReceipt(group, (logical,)))
    assert world.alice.message_repository.get(message.id).progress.read == 0


def test_former_member_gets_no_receipt(world):
    group_id = world.group(BOB, CHARLIE)
    world.bob.send_receipts = True
    world.charlie.group_messages.send(group_id, "bye")
    world.exchange.run()
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.exchange.run()
    look(world.bob, group_id)
    world.exchange.run(10)
    assert not any(isinstance(event, GroupReadReceipt) for event in world.exchange.events())


# --- Changes by the owner -------------------------------------------------------------------------


def test_everybody_learns_the_new_name(world):
    group_id = world.group(BOB, CHARLIE)
    world.alice.groups.rename(group_id, "Best friends")
    world.exchange.run()
    for services in (world.alice, world.bob, world.charlie):
        assert services.groups.get(group_id).name == "Best friends"


def test_removed_member_gets_nothing_more(world):
    group_id = world.group(BOB, CHARLIE)
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.exchange.run()
    assert state_of(world.charlie, group_id) is GroupState.REMOVED
    world.exchange.transmitted.clear()
    world.alice.group_messages.send(group_id, "from Alice")
    world.bob.group_messages.send(group_id, "from Bob")
    world.exchange.run()
    assert {s.address for _, s in world.exchange.transmitted} == {ALICE, BOB}
    assert texts(world.charlie, group_id) == []
    with pytest.raises(ValidationError, match="no longer a member"):
        world.charlie.group_messages.send(group_id, "hello?")
    # A modified program could still send. The others do not show it.
    world.inject(CHARLIE, BOB, GroupMessage(group_id, "ab" * 16, 3), "I am still here")
    assert "I am still here" not in texts(world.bob, group_id)


def test_waiting_message_is_not_sent_to_a_removed_member(world):
    group_id = world.group(BOB, CHARLIE)
    world.alice.transport.online = False
    message_id = world.alice.group_messages.send(group_id, "secret").id
    world.alice.run()
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.alice.transport.online = True
    world.exchange.run()
    states = {r.address: r for r in recipients(world.alice, message_id)}
    assert states[BOB].delivery_status is DeliveryStatus.DELIVERED
    assert states[CHARLIE].delivery_status is DeliveryStatus.FAILED
    assert states[CHARLIE].error_message == group_messages.NOT_A_MEMBER
    assert texts(world.charlie, group_id) == []
    with pytest.raises(ValidationError):
        world.alice.group_messages.retry(message_id)


def test_removed_member_can_be_invited_again(world):
    group_id = world.group(BOB, CHARLIE)
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.exchange.run()
    world.alice.groups.invite(group_id, [CHARLIE])
    world.exchange.run()
    assert state_of(world.charlie, group_id) is GroupState.INVITED
    world.charlie.groups.accept(group_id)
    world.exchange.run()
    world.charlie.group_messages.send(group_id, "back again")
    world.exchange.run()
    assert texts(world.bob, group_id) == ["back again"]


def test_closed_group_is_closed_for_everybody(world):
    group_id = world.group(BOB, CHARLIE)
    world.bob.group_messages.send(group_id, "history")
    world.exchange.run()
    world.alice.groups.close(group_id)
    world.exchange.run()
    for services in (world.alice, world.bob, world.charlie):
        assert state_of(services, group_id) is GroupState.CLOSED
        assert texts(services, group_id) == ["history"]
        with pytest.raises(ValidationError):
            services.group_messages.send(group_id, "anybody?")
    world.bob.groups.forget(group_id)
    assert world.bob.groups.get(group_id) is None
    assert texts(world.bob, group_id) == []


def test_only_the_owner_can_change_a_group(world):
    group_id = world.group(BOB, CHARLIE)
    before = world.bob.groups.get(group_id)
    for action in (
        lambda: world.charlie.groups.rename(group_id, "Mine"),
        lambda: world.charlie.groups.remove_member(group_id, BOB),
        lambda: world.charlie.groups.close(group_id),
        lambda: world.charlie.groups.invite(group_id, [ALICE]),
    ):
        with pytest.raises(ValidationError):
            action()
    # The same with a modified program.
    members = (Member(CHARLIE, "Charlie", 1), Member(BOB, "Bob", 2))
    invitation = before.invitation_id
    for source in (CHARLIE, EVE):
        for event in (
            GroupSnapshot(Change.RENAMED, group_id, 99, "Mine", members),
            GroupSnapshot(Change.UPDATE, group_id, 99, "Mine", members),
            GroupDismissal(group_id, 99, invitation),
            GroupClosed(group_id, 99),
        ):
            world.inject(source, BOB, event)
    assert world.bob.groups.get(group_id) == before
    assert member_addresses(world.bob, group_id) == {ALICE, BOB, CHARLIE}


def test_owner_cannot_be_replaced_by_a_list(world):
    group_id = world.group(BOB)
    members = (Member(CHARLIE, "Charlie", 1), Member(BOB, "Bob", 2))
    world.inject(ALICE, BOB, GroupSnapshot(Change.UPDATE, group_id, 99, "Mine", members))
    assert member_addresses(world.bob, group_id) == {ALICE, BOB}


# --- Leaving --------------------------------------------------------------------------------------


def test_member_can_leave(world):
    group_id = world.group(BOB, CHARLIE)
    world.charlie.groups.leave(group_id)
    world.exchange.run()
    assert state_of(world.charlie, group_id) is GroupState.LEFT
    for services in (world.alice, world.bob):
        assert member_addresses(services, group_id) == {ALICE, BOB}
        assert not services.groups.get(group_id).is_uncertain
    world.alice.group_messages.send(group_id, "without Charlie")
    world.exchange.run()
    assert texts(world.charlie, group_id) == []


def test_others_stop_sending_even_if_the_owner_is_away(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.offline.add(ALICE)
    world.charlie.groups.leave(group_id)
    world.exchange.run()
    assert member_addresses(world.bob, group_id) == {ALICE, BOB}


def test_older_list_of_the_owner_does_not_bring_a_former_member_back(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.offline.add(ALICE)
    world.charlie.groups.leave(group_id)
    world.exchange.run()
    # Alice changes the name before she hears that Charlie has left.
    members = tuple(
        Member(address, NAMES[address], revision)
        for address, revision in ((ALICE, 1), (BOB, 2), (CHARLIE, 3))
    )
    world.inject(ALICE, BOB, GroupSnapshot(Change.RENAMED, group_id, 4, "New", members))
    assert world.bob.groups.get(group_id).name == "New"
    assert member_addresses(world.bob, group_id) == {ALICE, BOB}


def test_owner_has_to_close_instead_of_leaving(world):
    group_id = world.group(BOB)
    with pytest.raises(ValidationError):
        world.alice.groups.leave(group_id)
    with pytest.raises(ValidationError):
        world.alice.groups.forget(group_id)


def test_changing_the_mind_before_the_confirmation(world):
    group_id = world.alice.groups.create("Friends", [BOB]).id
    world.exchange.run()
    world.bob.groups.accept(group_id)
    world.bob.run()  # The answer is on its way.
    world.bob.groups.leave(group_id)
    world.exchange.run()
    world.exchange.run(60)
    assert member_addresses(world.alice, group_id) == {ALICE}
    assert state_of(world.bob, group_id) is GroupState.LEFT


def test_late_goodbye_does_not_end_a_new_membership(world):
    group_id = world.group(BOB)
    old = world.bob.groups.get(group_id).revision
    world.bob.groups.leave(group_id)
    world.exchange.run()
    world.alice.groups.invite(group_id, [BOB])
    world.exchange.run()
    world.bob.groups.accept(group_id)
    world.exchange.run()
    world.inject(BOB, ALICE, GroupLeave(group_id, old))
    assert member_addresses(world.alice, group_id) == {ALICE, BOB}


# --- Events in the wrong order --------------------------------------------------------------------


def snapshots_for(world, address):
    return [
        s.event
        for _, s in world.exchange.transmitted
        if s.address == address and isinstance(s.event, GroupSnapshot)
    ]


def test_outdated_list_does_not_restore_a_removed_member(world):
    group_id = world.group(BOB, CHARLIE)
    with_charlie = snapshots_for(world, BOB)[-1]
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.exchange.run()
    for change in Change:
        world.inject(ALICE, BOB, replace(with_charlie, change=change))
    assert member_addresses(world.bob, group_id) == {ALICE, BOB}
    # Not even after a restart.
    bob = world.restart(BOB)
    world.inject(ALICE, BOB, with_charlie)
    assert member_addresses(bob, group_id) == {ALICE, BOB}


def test_message_of_a_new_member_waits_for_the_list(world):
    group_id = world.group(BOB)
    world.exchange.offline.add(BOB)
    world.alice.groups.invite(group_id, [CHARLIE])
    world.exchange.run()
    world.charlie.groups.accept(group_id)
    world.exchange.run()
    world.exchange.offline.clear()
    world.exchange.offline.add(ALICE)
    world.charlie.group_messages.send(group_id, "hello Bob")
    world.exchange.run()
    assert texts(world.bob, group_id) == []  # Bob has never heard of Charlie.
    # A stranger cannot stop Bob from writing.
    assert world.bob.group_messages.obstacle(group_id) is None
    world.exchange.offline.clear()
    world.exchange.run(3600)
    assert texts(world.bob, group_id) == ["hello Bob"]
    assert member_addresses(world.bob, group_id) == {ALICE, BOB, CHARLIE}


def test_nothing_is_sent_while_the_members_are_uncertain(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.offline.add(BOB)
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.exchange.run()
    world.exchange.offline.clear()
    # Bob gets a newer message, but not the list. The owner is not reachable any more.
    world.inject(ALICE, BOB, GroupMessage(group_id, "ab" * 16, 4), "Charlie is gone")
    world.exchange.offline.add(ALICE)
    assert world.bob.group_messages.obstacle(group_id) == group_messages.UNCERTAIN
    with pytest.raises(ValidationError):
        world.bob.group_messages.send(group_id, "does Charlie get this?")
    world.exchange.offline.clear()
    world.exchange.run(3600)
    assert texts(world.bob, group_id) == ["Charlie is gone"]
    assert member_addresses(world.bob, group_id) == {ALICE, BOB}
    world.bob.group_messages.send(group_id, "now I know")


def test_false_claim_about_a_newer_list_is_corrected_by_the_owner(world):
    group_id = world.group(BOB, CHARLIE)
    world.inject(CHARLIE, BOB, GroupMessage(group_id, "ab" * 16, 2**31), "chaos")
    assert world.bob.groups.get(group_id).is_uncertain
    world.exchange.run()
    assert any(isinstance(event, GroupStateRequest) for event in world.exchange.events(BOB))
    assert not world.bob.groups.get(group_id).is_uncertain
    assert world.bob.group_messages.obstacle(group_id) is None
    assert texts(world.bob, group_id) == []


def test_messages_that_cannot_be_checked_are_limited(world):
    group_id = world.group(BOB)
    for number in range(MAX_HELD_PER_SENDER + 10):
        world.inject(EVE, BOB, GroupMessage(group_id, f"{number:032x}", 50), f"spam {number}")
    rows = world.bob.database.query("SELECT COUNT(*) AS n FROM held_group_messages")
    assert rows[0]["n"] == MAX_HELD_PER_SENDER


def test_list_of_the_time_before_does_not_count_after_joining_again(world):
    group_id = world.group(BOB, CHARLIE)
    old = snapshots_for(world, CHARLIE)[-1]
    world.charlie.groups.leave(group_id)
    world.exchange.run()
    world.alice.groups.invite(group_id, [CHARLIE])
    world.exchange.run()
    world.charlie.groups.accept(group_id)
    world.inject(ALICE, CHARLIE, replace(old, revision=9))
    assert state_of(world.charlie, group_id) is GroupState.JOINING
    world.exchange.run()
    assert state_of(world.charlie, group_id) is GroupState.ACTIVE


def test_member_who_was_away_for_long_asks_the_owner(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.offline.add(BOB)
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.exchange.run()
    world.exchange.run(EVENT_LIFETIME_SECONDS + 1)  # Alice no longer tries to tell it to Bob.
    assert member_addresses(world.bob, group_id) == {ALICE, BOB, CHARLIE}
    world.exchange.offline.clear()
    world.restart(BOB)
    world.exchange.run(1)
    bob = world.exchange.nodes[BOB]
    assert bob.clock.now - bob.groups.get(group_id).updated_at < CONFIRMATION_SECONDS
    assert member_addresses(bob, group_id) == {ALICE, BOB}


def test_waiting_change_is_sent_as_soon_as_the_member_writes(world):
    """In a private network nobody announces that they are online again."""
    group_id = world.group(BOB, CHARLIE)
    world.exchange.offline.add(BOB)
    world.alice.groups.rename(group_id, "Old friends")
    world.exchange.run()
    for _ in range(4):
        world.exchange.run(1800)  # The attempts become rare.
    world.exchange.offline.clear()
    world.exchange.run(60)
    assert world.bob.groups.get(group_id).name == "Friends"
    world.bob.group_messages.send(group_id, "I am back")
    world.exchange.run()
    world.exchange.run(1)
    assert world.bob.groups.get(group_id).name == "Old friends"


def test_owner_tells_a_former_member_and_ignores_strangers(world):
    group_id = world.group(BOB, CHARLIE)
    world.exchange.offline.add(CHARLIE)
    world.alice.groups.remove_member(group_id, CHARLIE)
    world.exchange.run(EVENT_LIFETIME_SECONDS + 1)
    world.exchange.offline.clear()
    world.exchange.transmitted.clear()
    world.inject(EVE, ALICE, GroupStateRequest(group_id, 1))
    world.inject(CHARLIE, ALICE, GroupStateRequest(group_id, 3))
    world.exchange.run(60)
    assert {s.address for _, s in world.exchange.transmitted} == {CHARLIE}
    assert state_of(world.charlie, group_id) is GroupState.REMOVED


# --- Isolation ------------------------------------------------------------------------------------


def test_group_of_another_profile_is_unknown(world, tmp_path):
    """Bob has a second network profile with its own database, but the same person uses it."""
    group_id = world.group(BOB)
    world.bob.group_messages.send(group_id, "private")
    world.exchange.run()
    other = Services(Database(tmp_path / "other-profile.db"), "b2" * 16)
    other.connect()
    other.contacts.add("Alice", ALICE)
    extension = protocol.encode(GroupMessage(group_id, "ab" * 16, 2))
    other.messaging.handle_incoming(incoming(ALICE, "wrong profile", extension=extension))
    assert other.groups.get(group_id) is None
    assert [c.peer_address for c in other.messaging.conversations()] == [ALICE]
    assert other.messaging.history(conversation_of(group_id), 10) == []
    assert other.events_of(MessageAdded) == []
    with pytest.raises(ValidationError):
        other.group_messages.send(group_id, "hello")
    other.run(3600)
    assert other.transport.submissions == []
    other.database.close()
