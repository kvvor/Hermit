"""Individual invitations with real processes. The host checks everybody before Reticulum does."""

import socket
import time

import pytest
from nodes import AgentError

from hermit.models.network_profile import AccessMode

pytestmark = pytest.mark.network

DAY = 86400.0


@pytest.fixture
def alice(private):
    """The host of a network that only lets in members."""
    private.host("a", access=AccessMode.MEMBERS)
    alice = private.start("a")
    alice.wait_status(phase="running")
    return alice


def invite(alice, *, lifetime=DAY, max_uses=1, needs_approval=False) -> tuple[str, str]:
    """Return the id and the link of a new invitation."""
    invitation, link = alice.call(
        "create_invitation", lifetime=lifetime, max_uses=max_uses, needs_approval=needs_approval
    )
    return invitation["id"], link


def joining(agent, **expected) -> dict:
    return agent.until(
        "network_status", lambda s: all(s["joining"][k] == v for k, v in expected.items())
    )


def test_invited_member_can_write_and_everybody_else_stays_outside(private, alice):
    _, link = invite(alice)
    private.join_invited("b", link)
    private.join_invited("c", link)  # The same link a second time.
    private.join("d")  # Knows the network identifier and the password, but has no invitation.
    bob = private.start("b")
    bob.wait_event("NetworkJoined")
    bob.wait_status(membership="verified")
    assert not bob.call("restart_required")

    charlie, eve = private.start("c"), private.start("d")
    joining(charlie, state="refused", refusal="used")
    assert charlie.call("test.interfaces") == []
    bob.add_contact("Alice", alice.address)
    bob.wait_delivery(bob.send(alice.address, "I am in"))
    assert alice.wait_message("I am in")["peer_address"] == bob.address

    alice.until("network_status", lambda s: s["host"]["rejected"] >= 2)
    assert eve.status()["membership"] != "verified"
    members = alice.call("access.members")
    assert [(m["address"], m["state"]) for m in members] == [(bob.address, "active")]


def test_host_decides_and_a_restart_changes_nothing(private, alice):
    identifier, link = invite(alice, needs_approval=True)
    private.join_invited("b", link)
    bob = private.start("b")
    alice.wait_event("MembersChanged", lambda e: e["pending"] == 1)
    joining(bob, state="waiting_for_approval")
    alice.close()
    bob.close()

    alice, bob = private.start("a"), private.start("b")
    joining(bob, state="waiting_for_approval")
    (member,) = alice.call("access.members")
    assert (member["state"], member["display_name"]) == ("pending", "b")
    assert alice.call("access.invitations")[0]["uses"] == 1
    alice.call("access.approve", bob.address)
    bob.wait_status(membership="verified", timeout=60)

    # Revoking an invitation does not remove somebody who has already joined.
    alice.call("access.revoke", identifier)
    bob.close()
    bob = private.start("b")
    bob.wait_status(membership="verified")


def test_removed_member_is_disconnected_and_stays_outside(private, alice):
    _, link = invite(alice, max_uses=None)
    for name in ("b", "c"):
        private.join_invited(name, link)
    bob, charlie = private.start("b"), private.start("c")
    for member in (bob, charlie):
        member.wait_status(membership="verified")
    alice.call("access.remove", bob.address)
    bob.until("network_status", lambda s: s["is_removed"], timeout=40)
    assert bob.status()["tcp"]["state"] == "disconnected"
    assert charlie.status()["membership"] == "verified"
    bob.close()

    # The old password does not help either, and the others get the new one by themselves.
    alice.call("change_network_password")
    charlie.wait_status(membership="unknown")
    charlie.wait_status(membership="verified", timeout=40)
    bob = private.start("b")
    bob.until("network_status", lambda s: s["is_removed"], timeout=40)

    # Only another invitation opens the door again, for the same identity and history.
    _, link = invite(alice)
    address = bob.address
    bob.close()
    private.join_invited("b", link)
    bob = private.start("b")
    bob.wait_status(membership="verified")
    assert bob.address == address
    charlie.add_contact("Bob", bob.address)
    charlie.wait_delivery(charlie.send(bob.address, "welcome back"))


def test_expired_and_revoked_invitations_are_refused_by_the_host(private, alice):
    expired_link = invite(alice, lifetime=4.0)[1]
    identifier, revoked_link = invite(alice)
    # The clock of the visitor does not matter: the profiles exist before the time is over.
    private.join_invited("b", expired_link)
    private.join_invited("c", revoked_link)
    alice.call("access.revoke", identifier)
    time.sleep(4.0)
    bob, charlie = private.start("b"), private.start("c")
    joining(bob, state="refused", refusal="expired")
    joining(charlie, state="refused", refusal="revoked")
    assert alice.call("access.members") == []


def test_strangers_on_the_port_neither_get_in_nor_block_it(private, alice):
    """Connections that say nothing or nonsense, while an invited member joins."""
    silent = [socket.create_connection(("127.0.0.1", private.port)) for _ in range(8)]
    for data in (b"GET / HTTP/1.1\r\n\r\n", b"HRMT\x00\x05hello", b"HRMT\xff\xff" + b"x" * 5000):
        with socket.create_connection(("127.0.0.1", private.port), timeout=10) as stranger:
            stranger.sendall(data)
            assert stranger.recv(100) == b""  # Closed without any answer.
    private.join_invited("b", invite(alice)[1])
    private.start("b").wait_status(membership="verified")
    for connection in silent:
        connection.close()


def test_network_with_a_password_has_no_individual_invitations(private):
    private.host("a")
    alice = private.start("a")
    with pytest.raises(AgentError, match="individual invitations"):
        invite(alice)
    link = alice.call("shared_invitation")
    private.join_invited("b", link)
    private.start("b").wait_status(membership="verified")
