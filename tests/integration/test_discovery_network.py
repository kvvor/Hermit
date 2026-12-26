"""Scenario D of the specification: discovered users with real processes and a real window."""

import pytest

from hermit.models.network_profile import AccessMode

pytestmark = pytest.mark.network


def invited(private, alice, *names) -> list:
    _, link = alice.call("create_invitation", lifetime=None, max_uses=None, needs_approval=False)
    for name in names:
        private.join_invited(name, link)
    agents = [private.start(name, *(["--window"] if name == "c" else [])) for name in names]
    for agent in agents:
        agent.wait_status(membership="verified", address_ready=True)
    return agents


def discovered(agent, count: int = 1) -> list[dict]:
    return agent.until("discovery.peers", lambda peers: len(peers) == count, 30)


def test_discover_write_and_switch_the_network(private):
    private.host("a", access=AccessMode.MEMBERS)
    alice = private.start("a")
    bob, charlie = invited(private, alice, "b", "c")
    charlie.call("update_settings", discovery_history=True)
    assert charlie.call("discovery.peers") == []

    # Only Bob announces himself. Everybody else finds him, and nobody finds the others.
    bob.call("announce")
    for agent in (alice, charlie):
        (peer,) = discovered(agent)
        assert (peer["address"], peer["announce_count"]) == (bob.address, 1)
        assert peer["display_name"] == "b"  # The name in private networks is on by default.
    assert bob.call("discovery.peers") == []

    # Charlie writes to him from the window, without ever typing the address.
    charlie.call("window.workspace.write_to", bob.address)
    charlie.call("window.workspace.chat.composer.set_text", "found you")
    charlie.call("window.workspace.chat.composer.send.click")
    message = bob.wait_message("found you")
    assert message["peer_address"] == charlie.address
    assert bob.call("contacts.get", charlie.address)["state"] == "request"
    charlie.call("contacts.rename", bob.address, "Bob")
    bob.add_contact("Charlie", charlie.address)
    bob.wait_delivery(bob.send(charlie.address, "nice to meet you"))

    # A second announcement changes the entry and does not add another one.
    bob.until("announce_pause", lambda seconds: seconds == 0, 40)
    bob.call("announce")
    charlie.until("discovery.peers", lambda peers: peers[0]["announce_count"] == 2, 30)
    (peer,) = charlie.call("discovery.peers")
    assert peer["last_announced"] > peer["first_seen"]
    charlie.close()

    # Another network of the same person knows nothing about it, not even from the history.
    first = private.selected("c")
    private.host("c", network_id="other-network", port=private.new_port())
    charlie = private.start("c")
    charlie.wait_status(phase="running")
    assert charlie.profile != first and charlie.call("discovery.peers") == []
    charlie.close()

    private.select("c", first)
    charlie = private.start("c")
    (peer,) = charlie.call("discovery.peers")
    assert (peer["address"], peer["announce_count"]) == (bob.address, 2)


def test_discovery_can_be_switched_off_without_losing_messages(private):
    private.host("a", access=AccessMode.MEMBERS)
    alice = private.start("a")
    (bob,) = invited(private, alice, "b")
    alice.call("update_settings", discovery_enabled=False)
    bob.call("announce")
    bob.add_contact("Alice", alice.address)
    bob.wait_delivery(bob.send(alice.address, "still here"))
    alice.wait_message("still here")
    assert alice.call("discovery.peers") == []
