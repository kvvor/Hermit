"""Announcements in a real Reticulum network."""

import time

import pytest

pytestmark = pytest.mark.network


def known(agent, address) -> bool:
    return agent.call("messaging.route_info", address)["identity_known"]


def test_nothing_is_announced_unless_the_user_wants_it(public, hub):
    """Alice listens. Bob connects, reconnects and restarts without being announced."""
    alice, bob = public("a"), public("b")
    for agent in (alice, bob):
        agent.wait_status(address_ready=True)
        agent.until("network_status", lambda s: s["tcp"]["state"] == "connected")
    assert not bob.call("settings.current")["auto_announce"]
    hub.stop()
    bob.until("network_status", lambda s: s["tcp"]["state"] == "disconnected")
    hub.start()
    bob.until("network_status", lambda s: s["tcp"]["state"] == "connected")
    alice.until("network_status", lambda s: s["tcp"]["state"] == "connected")
    time.sleep(4)
    assert bob.find("AddressAnnounced") is None
    assert not known(alice, bob.address)

    # One intentional announcement reaches Alice and changes no setting.
    bob.call("announce")
    bob.wait_event("AddressAnnounced")
    deadline = time.monotonic() + 15
    while not known(alice, bob.address) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert known(alice, bob.address)
    settings = bob.call("settings.current")
    assert not settings["auto_announce"] and settings["last_announced_at"] > 0

    # The preference and the time survive a restart, which announces nothing.
    bob.close()
    bob = public("b")
    assert bob.call("settings.current") == settings
    bob.wait_status(address_ready=True)
    bob.until("network_status", lambda s: s["tcp"]["state"] == "connected")
    time.sleep(3)
    assert bob.find("AddressAnnounced") is None and not bob.call("has_announced")

    # The hub has forgotten the way to Bob. After an announcement he can be found again.
    bob.call("announce")
    alice.add_contact("Bob", bob.address)
    alice.wait_delivery(alice.send(bob.address, "found you"))


def test_whoever_is_not_announced_can_still_write_first(public):
    """Answers and read receipts use the connection that Alice has opened."""
    alice, bob = public("a"), public("b", "--window")
    for agent in (alice, bob):
        agent.wait_status(address_ready=True)
        agent.until("network_status", lambda s: s["tcp"]["state"] == "connected")
    bob.call("announce")
    bob.call("update_settings", send_read_receipts=True)
    alice.add_contact("Bob", bob.address)
    bob.add_contact("Alice", alice.address)
    bob.call("window.workspace.open_conversation", alice.address)
    question = alice.send(bob.address, "question")
    alice.wait_delivery(question)
    bob.wait_message("question")
    bob.wait_delivery(bob.send(alice.address, "answer"))
    alice.wait_event(
        "MessageUpdated",
        lambda e: e["message"]["id"] == question and e["message"]["read_at"],
        timeout=40,
    )
    assert not alice.call("has_announced")


def test_automatic_announcements_survive_a_restart(public):
    alice, bob = public("a"), public("b")
    bob.call("update_settings", auto_announce=True)
    bob.close()
    alice.until("network_status", lambda s: s["tcp"]["state"] == "connected")
    bob = public("b")
    bob.wait_event("AddressAnnounced", timeout=30)
    deadline = time.monotonic() + 15
    while not known(alice, bob.address) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert known(alice, bob.address)


def test_messages_of_a_blocked_user_do_not_appear(public):
    """The sender still gets the confirmation of LXMF. That is said in the settings."""
    alice, bob = public("a"), public("b")
    for agent in (alice, bob):
        agent.wait_status(address_ready=True)
        agent.until("network_status", lambda s: s["tcp"]["state"] == "connected")
        agent.call("announce")
    bob.call("contacts.block", alice.address)
    alice.add_contact("Bob", bob.address)
    alice.wait_delivery(alice.send(bob.address, "hello?"))
    time.sleep(1)
    assert bob.received() == [] and bob.call("messaging.conversations") == []
    bob.call("contacts.unblock", alice.address)
    alice.wait_delivery(alice.send(bob.address, "and now?"))
    assert bob.wait_message("and now?")["peer_address"] == alice.address
