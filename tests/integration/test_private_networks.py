"""Private networks with real Reticulum processes on the loopback interface."""

import contextlib
import time

import pytest
from nodes import AgentError, Relay, stored_messages

from conftest import NETWORK_ID, PASSWORD

pytestmark = pytest.mark.network


def test_members_reach_each_other_through_the_host(private):
    """Alice hosts, Bob and Charlie join, and Eve has the wrong password."""
    for name in ("b", "c"):
        private.join(name)
    private.join("d", password="another-password-of-eve")
    private.host("a")
    alice = private.start("a")
    status = alice.wait_status(membership="unknown")
    assert status["host"]["listening"] and status["mode"] == "private"
    bob, charlie, eve = (private.start(name) for name in "bcd")
    for member in (bob, charlie):
        member.wait_status(membership="verified")
        member.wait_status(address_ready=True)
    alice.until("network_status", lambda s: s["host"]["members"] == 2 and s["host"]["clients"] == 3)

    # Nobody has announced an address. The members find each other by asking.
    bob.add_contact("Charlie", charlie.address)
    alice.add_contact("Bob", bob.address)
    charlie.add_contact("Alice", alice.address)
    alice.wait_delivery(alice.send(bob.address, "Alice to Bob"))
    bob.wait_delivery(bob.send(charlie.address, "Bob to Charlie"))
    charlie.wait_delivery(charlie.send(alice.address, "Charlie to Alice"))
    assert bob.wait_message("Alice to Bob")["peer_address"] == alice.address
    assert charlie.wait_message("Bob to Charlie")["peer_address"] == bob.address
    assert alice.wait_message("Charlie to Alice")["peer_address"] == charlie.address

    # Eve is connected with TCP, but that is all.
    status = eve.wait_status(membership="not_verified")
    assert status["tcp"]["state"] == "connected"
    eve.add_contact("Alice", alice.address)
    message = eve.send(alice.address, "let me in")
    time.sleep(6)
    assert eve.call("messaging.history", alice.address, 5)[0]["delivery_status"] in (
        "PENDING",
        "DISCOVERING",
    )
    alice.add_contact("Eve", eve.address)
    alice.send(eve.address, "secret")
    time.sleep(3)
    assert eve.received() == [] and message
    assert "let me in" not in alice.received()
    assert not any(e["event"] == "AddressAnnounced" for a in (alice, bob) for e in a.events)

    for agent in (bob, charlie, eve, alice):
        agent.close()
        log = agent.log()
        assert PASSWORD not in log and "another-password" not in log
        assert "Traceback" not in log


def test_identity_and_history_of_a_private_profile_survive_a_restart(private):
    private.host("a")
    private.join("b")
    alice, bob = private.start("a"), private.start("b")
    bob.wait_status(membership="verified")
    bob.add_contact("Alice", alice.address)
    bob.wait_delivery(bob.send(alice.address, "before"))
    alice.wait_message("before")
    address = alice.address
    alice.close()
    bob.wait_status(membership="unknown")
    alice = private.start("a")  # The same port is free again.
    assert alice.address == address
    assert alice.wait_status(phase="running")["host"]["listening"]
    history = alice.call("messaging.history", bob.address, 5)
    assert [message["content"] for message in history] == ["before"]
    bob.wait_status(membership="verified", timeout=40)
    bob.wait_delivery(bob.send(alice.address, "after"))
    alice.wait_message("after")


def test_wrong_password_after_a_change_and_the_new_one(private):
    private.host("a", password=PASSWORD + "-new")
    private.join("b")
    alice, bob = private.start("a"), private.start("b")
    bob.wait_status(membership="not_verified")
    alice.until("network_status", lambda s: s["host"]["rejected"] == 1)
    assert not bob.call("restart_required")
    bob.call("profiles.set_password", bob.profile, PASSWORD + "-new")
    assert bob.call("restart_required")
    bob.close()
    private.start("b").wait_status(membership="verified")


def test_private_client_never_talks_to_a_public_node(private, hub, public):
    """The endpoint of the private network is a public transport node by mistake."""
    private.join("b", port=hub.port)
    stranger = public("a")
    bob = private.start("b")
    stranger.wait_status(address_ready=True)
    status = bob.wait_status(membership="not_verified")
    assert status["tcp"]["state"] == "connected"
    stranger.call("update_settings", auto_announce=True)
    stranger.wait_event("AddressAnnounced")
    stranger.add_contact("Bob", bob.address)
    stranger.send(bob.address, "from the public network")
    bob.add_contact("Stranger", stranger.address)
    bob.send(stranger.address, "from the private network")
    time.sleep(6)
    assert not bob.call("messaging.route_info", stranger.address)["identity_known"]
    assert not stranger.call("messaging.route_info", bob.address)["identity_known"]
    assert bob.received() == stranger.received() == []


def test_public_client_cannot_use_a_private_host(private, public, hub):
    private.host("a")
    alice = private.start("a")
    alice.wait_status(phase="running")
    hub.port, original = private.port, hub.port
    try:
        stranger = public("b")
    finally:
        hub.port = original
    stranger.wait_status(address_ready=True)
    stranger.until("network_status", lambda s: s["tcp"]["state"] == "connected")
    stranger.call("announce")
    stranger.add_contact("Alice", alice.address)
    stranger.send(alice.address, "hello")
    alice.until("network_status", lambda s: s["host"]["rejected"] == 1)
    time.sleep(3)
    status = alice.status()
    assert status["host"]["members"] == 0 and status["membership"] == "unknown"
    assert alice.received() == []
    assert not alice.call("messaging.route_info", stranger.address)["identity_known"]


def test_member_notices_a_host_that_disappears_without_a_word(private):
    """Nobody closes the connection, like after a power failure or sometimes with Tor."""
    private.host("a")
    alice = private.start("a")
    alice.wait_status(address_ready=True)
    with contextlib.closing(Relay(private.port)) as relay:
        private.join("b", port=relay.port)
        bob = private.start("b", "--quiet", 2)
        bob.wait_status(membership="verified", address_ready=True)
        time.sleep(10)  # A quiet host that answers is left alone.
        assert "does not answer any more" not in bob.log()
        assert bob.status()["tcp"]["state"] == "connected"

        relay.freeze()
        bob.until("network_status", lambda s: s["tcp"]["state"] != "connected", timeout=20)
        bob.wait_status(membership="verified", timeout=60)
        bob.add_contact("Alice", alice.address)
        bob.wait_delivery(bob.send(alice.address, "I am back"), timeout=60)
        assert alice.wait_message("I am back")["peer_address"] == bob.address
        assert bob.log().count("does not answer any more") == 1


def test_failure_of_the_host_never_leads_to_another_network(private, tmp_path):
    """The port is taken, so there is no interface at all until it is free again."""
    private.host("a")
    from hermit.config.paths import AppPaths

    other = private.start("a")
    assert other.wait_status(phase="running")["host"]["listening"]
    # A second owner of the same endpoint, in another data directory.
    data_dir = tmp_path / "second"
    private.directory, first = data_dir, private.directory
    private.host("a")
    second = private.start("a")
    status = second.wait_status(phase="running")
    assert not status["host"]["listening"]
    assert "already used" in status["host"]["problem"]
    assert not status["lan"]["enabled"] and status["tcp"]["state"] == "disabled"
    config = next(AppPaths(data_dir / "a").home.rglob("reticulum/config")).read_text("utf-8")
    assert "[[" not in config and NETWORK_ID not in config and PASSWORD not in config
    other.close()
    second.until("network_status", lambda s: s["host"]["listening"], timeout=30)
    private.directory = first


def test_switching_profiles_keeps_everything_apart(private, public, hub):
    """Test E: the same computer uses a public and a private network, one after the other."""
    alice = public("a")
    bob = public("b")
    for agent in (alice, bob):
        agent.wait_status(address_ready=True)
        agent.call("update_settings", auto_announce=True)
        agent.wait_event("AddressAnnounced")
    alice.add_contact("Bob", bob.address)
    alice.wait_delivery(alice.send(bob.address, "public"))
    alice.add_contact("Nobody", "ab" * 16)
    alice.send("ab" * 16, "waits in the public profile")
    public_address = alice.address
    alice.close()
    bob.close()

    # Both now use private profiles with other identities.
    private.host("c")
    private.prepared = private.prepared | {"a": private.prepared["d"]}
    private.join("a")
    host = private.start("c")
    alice = private.start("a")
    assert alice.address != public_address
    alice.wait_status(membership="verified")
    assert alice.call("messaging.conversations") == []
    alice.add_contact("Host", host.address)
    alice.wait_delivery(alice.send(host.address, "private"))
    assert host.wait_message("private")["peer_address"] == alice.address
    time.sleep(3)
    assert host.received() == ["private"]
    profile = alice.profile
    alice.call("profiles.select", "public")
    assert alice.call("restart_required")
    alice.close()

    alice = public("a")
    assert (alice.address, alice.profile) == (public_address, "public")
    names = {c["display_name"] for c in alice.call("messaging.conversations")}
    assert names == {"Bob", "Nobody"}
    assert "private" not in [entry[1] for entry in stored_messages(alice.data_dir)]
    alice.call("profiles.select", profile)


def test_leaving_a_network_disconnects_it(private):
    private.host("a")
    private.join("b")
    alice, bob = private.start("a"), private.start("b")
    bob.wait_status(membership="verified")
    alice.until("network_status", lambda s: s["host"]["members"] == 1)
    bob.call("profiles.leave", bob.profile)
    assert bob.call("restart_required")
    bob.close()
    alice.until("network_status", lambda s: s["host"]["clients"] == 0)
    bob = private.start("b")
    assert bob.first_status["phase"] == "stopped"
    time.sleep(3)
    assert alice.status()["host"]["clients"] == 0
    with pytest.raises(AgentError, match="NetworkError"):
        bob.call("announce")
