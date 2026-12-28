"""Replies between real programs (scenarios C and D of the specification of 0.3.1)."""

import contextlib
import time

import groups
import pytest
from nodes import Relay
from test_group_network import start_all

pytestmark = pytest.mark.network


def connect(*agents):
    for agent in agents:
        agent.wait_status(address_ready=True)
        agent.until("network_status", lambda s: s["tcp"]["state"] == "connected")
        agent.call("announce")


def test_direct_replies_in_both_directions(public):
    alice, bob = public("a"), public("b")
    connect(alice, bob)
    alice.add_contact("Bob", bob.address)
    bob.add_contact("Alice", alice.address)
    question = alice.send(bob.address, "Are you available tomorrow evening?")
    alice.wait_delivery(question)
    received = bob.wait_message("Are you available tomorrow evening?")

    answer = bob.send(alice.address, "Yes, after 18:00.", received["id"])
    bob.wait_delivery(answer)
    at_alice = alice.wait_message("Yes, after 18:00.")
    # Both programs have the same id for the original, although their database rows differ.
    sent = alice.call("messaging.message", question)
    assert at_alice["reply"]["reference"]["message_id"] == sent["protocol_message_id"]
    assert received["protocol_message_id"] == sent["protocol_message_id"]
    original = at_alice["reply"]["original"]
    assert original["id"] == question and original["is_outgoing"]
    assert bob.call("messaging.message", answer)["reply"]["form"] == "fields"

    # A reply to a reply quotes only the text of that message.
    alice.wait_delivery(alice.send(bob.address, "Good", at_alice["id"]))
    assert bob.wait_message("Good")["reply"]["original"]["excerpt"] == "Yes, after 18:00."

    # Alice has deleted the original. She still sees what Bob has quoted, as his words.
    alice.call("messaging.delete", question)
    bob.wait_delivery(bob.send(alice.address, "And you?", received["id"]))
    reply = alice.wait_message("And you?")["reply"]
    assert reply["original"] is None
    assert reply["reference"]["quote"] == "Are you available tomorrow evening?"

    # Everything is the same after a restart.
    bob.close()
    bob = public("b")
    messages = bob.call("messaging.history", alice.address, 50)
    quoted = [m["reply"] and m["reply"]["original"]["excerpt"] for m in messages]
    question = "Are you available tomorrow evening?"
    assert quoted == [None, question, "Yes, after 18:00.", question]


def test_reply_after_the_connection_was_replaced(private):
    """RNS believes for minutes that the old link is open. Bob asks on it what Alice's program is
    able to read, and must not take the silence for an answer."""
    private.host("a")
    alice = private.start("a")
    alice.wait_status(address_ready=True)
    with contextlib.closing(Relay(private.port)) as relay:
        private.join("b", port=relay.port)
        bob = private.start("b")
        bob.wait_status(membership="verified", address_ready=True)
        bob.add_contact("Alice", alice.address)
        alice.add_contact("Bob", bob.address)
        question = alice.send(bob.address, "a question")
        received = bob.wait_message("a question")["id"]
        alice.wait_delivery(question)
        # From now on, Bob would use the link that Alice has opened.
        log = private.directory / "b" / "logs" / "hermit.log"
        deadline = time.monotonic() + 30
        while "Backchannel became available" not in log.read_text("utf-8"):
            assert time.monotonic() < deadline
            time.sleep(0.2)

        relay.cut()
        bob.until("network_status", lambda s: s["tcp"]["state"] != "connected")
        bob.wait_status(membership="verified", timeout=60)
        answer = bob.send(alice.address, "an answer", received)
        bob.wait_delivery(answer, timeout=90)
        assert alice.wait_message("an answer")["reply"]["original"]["id"] == question
        assert bob.call("messaging.message", answer)["reply"]["form"] == "fields"


def test_program_that_does_not_know_hermit(public, plain_lxmf_node):
    bob = public("b")
    connect(bob)
    other = plain_lxmf_node(bob.address)
    bob.add_contact("Other", other.address)
    first = bob.wait_message("hello from another program")
    # Nobody has said that this program knows replies, so it gets a text that everybody can read.
    bob.wait_delivery(bob.send(other.address, "Who are you?", first["id"]))
    answer = bob.wait_message("an answer")
    # Its answer uses the standard fields of LXMF. Its quotation is wrong, and is not shown.
    assert answer["reply"]["original"]["excerpt"] == "Who are you?"
    bob.wait_delivery(bob.send(other.address, "Thank you", answer["id"]))
    assert other.finish() == [
        {"text": "> hello from another program\n\nWho are you?", "fields": []},
        {"text": "Thank you", "fields": ["48", "49"]},
    ]


def test_replies_in_a_group(private):
    """Bob and Charlie only know each other through the group. Dora joins later."""
    alice, bob, charlie, dora = start_all(private, "a", "b", "c", "d")
    group_id = groups.create_group(alice, bob, charlie)
    question = groups.send(alice, group_id, "Has anyone tested the new version?")
    groups.wait_progress(alice, question, delivered=2)
    at_bob = bob.wait_message("Has anyone tested the new version?")

    answer = groups.send(bob, group_id, "I tested it yesterday.", at_bob["id"])
    groups.wait_progress(bob, answer, delivered=2)
    at_charlie = charlie.wait_message("I tested it yesterday.")
    original = at_charlie["reply"]["original"]
    assert original["sender_address"] == alice.address
    assert original["excerpt"] == "Has anyone tested the new version?"
    assert alice.wait_message("I tested it yesterday.")["reply"]["original"]["id"] == question

    more = groups.send(charlie, group_id, "Any problems?", at_charlie["id"])
    groups.wait_progress(charlie, more, delivered=2)
    original = alice.wait_message("Any problems?")["reply"]["original"]
    assert (original["sender_address"], original["excerpt"]) == (
        bob.address,
        "I tested it yesterday.",
    )

    # Dora was not a member when the first message was written, and does not learn its text.
    alice.call("groups.invite", group_id, [dora.address])
    groups.wait_group(dora, group_id, state="invited")
    dora.call("groups.accept", group_id)
    for agent in (alice, bob, charlie, dora):
        groups.wait_group(agent, group_id, state="active", member_count=4)
    late = groups.send(bob, group_id, "Nobody else?", at_bob["id"])
    groups.wait_progress(bob, late, total=3, delivered=3)
    reply = dora.wait_message("Nobody else?")["reply"]
    assert reply["original"] is None and reply["reference"]["quote"] is None
    assert charlie.wait_message("Nobody else?")["reply"]["original"] is not None
