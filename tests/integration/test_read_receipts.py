"""Read receipts between real programs with real windows (test C of the specification)."""

import time

import pytest

pytestmark = pytest.mark.network


def connect(*agents):
    """Wait until everybody can be found."""
    for agent in agents:
        agent.wait_status(address_ready=True)
        agent.until("network_status", lambda s: s["tcp"]["state"] == "connected")
        agent.call("announce")


def read_at(agent, peer: str, text: str) -> float | None:
    (message,) = [m for m in agent.call("messaging.history", peer, 50) if m["content"] == text]
    return message["read_at"]


def wait_read(agent, message_id: int) -> dict:
    return agent.wait_event(
        "MessageUpdated",
        lambda e: e["message"]["id"] == message_id and e["message"]["read_at"],
        timeout=30,
    )["message"]


def test_receipt_is_sent_when_the_message_is_on_the_screen(public):
    """Bob has a real window. Alice learns only what Bob can really see."""
    alice, bob = public("a"), public("b", "--window")
    connect(alice, bob)
    alice.add_contact("Bob", bob.address)
    bob.add_contact("Alice", alice.address)
    bob.call("update_settings", send_read_receipts=True)

    # The conversation is closed: delivered, but not read.
    first = alice.send(bob.address, "first")
    alice.wait_delivery(first)
    bob.wait_message("first")
    time.sleep(4)
    assert read_at(alice, bob.address, "first") is None

    # Bob opens the conversation.
    bob.call("window.workspace.open_conversation", alice.address)
    message = wait_read(alice, first)
    assert message["delivery_status"] == "DELIVERED"
    # A new message is visible at once.
    second = alice.send(bob.address, "second")
    wait_read(alice, second)

    # The minimized window shows nothing.
    bob.call("window.showMinimized")
    third = alice.send(bob.address, "third")
    alice.wait_delivery(third)
    time.sleep(5)
    assert read_at(alice, bob.address, "third") is None
    bob.call("window.showNormal")
    bob.call("window.activateWindow")
    wait_read(alice, third)

    # Bob changes his mind.
    bob.call("update_settings", send_read_receipts=False)
    fourth = alice.send(bob.address, "fourth")
    alice.wait_delivery(fourth)
    bob.wait_message("fourth")
    time.sleep(5)
    assert read_at(alice, bob.address, "fourth") is None

    # The receipts are no messages, and the state survives a restart.
    assert alice.received() == []
    alice.close()
    alice = public("a")
    states = [m["read_at"] is not None for m in alice.call("messaging.history", bob.address, 9)]
    assert states == [True, True, True, False]


def test_other_programs_get_no_events(public, plain_lxmf_node):
    """A program that only knows LXMF. It must not get messages that it cannot show."""
    bob = public("b", "--window")
    connect(bob)
    other = plain_lxmf_node(bob.address)
    bob.call("update_settings", send_read_receipts=True)
    bob.add_contact("Other", other.address)
    bob.call("window.workspace.open_conversation", other.address)
    bob.wait_message("hello from another program")
    bob.wait_delivery(bob.send(other.address, "answer"))
    # Bob has seen the message. His program asks once and gets no answer.
    bob.until("receipts.are_unavailable", bool, 40, arguments=(other.address,))
    time.sleep(2)
    assert other.finish() == [{"text": "answer", "fields": []}]
