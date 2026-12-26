"""Real Tor, real onion services and separate Hermit processes. Run with: pytest -m tor

These tests use the public Tor network, so they need the Internet and take a while. They do not
contact any public Reticulum node.
"""

import time

import pytest
import tor_tools

from hermit.models.network_profile import AccessMode, ConnectionType

pytestmark = pytest.mark.tor

TOR_TIMEOUT = 150.0


def wait_onion(host) -> str:
    """Wait until the onion service of this host is published, and return its address."""
    status = host.until("network_status", lambda s: s["onion"]["state"] == "published", TOR_TIMEOUT)
    return status["onion"]["address"]


def host_onion(private, name="a"):
    private.host(name, access=AccessMode.MEMBERS, connection=ConnectionType.ONION_HOST)
    return private.start(name)


def invite(alice, **options) -> str:
    values = {"lifetime": 86400.0, "max_uses": 1, "needs_approval": False} | options
    return alice.call("create_invitation", **values)[1]


def test_two_people_in_an_onion_network(private):
    """Scenario A: host, invitation, messages, announcements and a restart of the host."""
    alice = host_onion(private)
    watch = tor_tools.Watch(alice.process_id)
    address = wait_onion(alice)
    assert address.endswith(".onion") and len(address) == 62

    link = invite(alice, needs_approval=True)
    private.join_invited("b", link)
    bob = private.start("b")
    watch_bob = tor_tools.Watch(bob.process_id)
    alice.wait_event("MembersChanged", lambda e: e["pending"] == 1, TOR_TIMEOUT)
    alice.call("access.approve", bob.address)
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)

    bob.add_contact("Alice", alice.address)
    alice.add_contact("Bob", bob.address)
    bob.wait_delivery(bob.send(alice.address, "hello through Tor"), timeout=90)
    alice.wait_message("hello through Tor")
    alice.wait_delivery(alice.send(bob.address, "hello back"), timeout=90)
    bob.wait_message("hello back")

    # Discovery only shows somebody who has announced the address.
    assert bob.call("discovery.peers") == []
    alice.call("announce")
    (peer,) = bob.until("discovery.peers", lambda peers: peers, 60)
    assert (peer["address"], peer["announce_count"], peer["interface"]) == (alice.address, 1, "Tor")
    alice.until("network_status", lambda s: s["onion"]["is_reachable"], 60)

    # The address survives a restart, and the member returns without doing anything.
    watch.look()
    watch_bob.look()
    alice.close()
    bob.wait_status(membership="unknown", timeout=60)
    message = bob.send(alice.address, "written while the host is away")
    alice = private.start("a")
    watch_again = tor_tools.Watch(alice.process_id)
    assert wait_onion(alice) == address
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)
    bob.wait_delivery(message, timeout=120)
    alice.wait_message("written while the host is away")

    for each in (watch, watch_bob, watch_again):
        each.look()
        assert each.seen == set(), "Hermit itself has opened a connection or a port"
    for agent in (alice, bob):
        assert agent.call("test.blocked_operations") == 0
        agent.close()
        log = agent.log()
        assert address not in log and link not in log and "Traceback" not in log


def test_kill_switch_when_tor_ends_unexpectedly(private):
    """Scenario D, first part: nothing leaves the computer while Tor is away."""
    alice = host_onion(private)
    wait_onion(alice)
    private.join_invited("b", invite(alice))
    bob = private.start("b")
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)
    bob.add_contact("Alice", alice.address)
    alice.add_contact("Bob", bob.address)

    (tor,) = tor_tools.children_of(bob.process_id, "tor.exe")
    others = tor_tools.children_of(alice.process_id, "tor.exe")
    watch = tor_tools.Watch(bob.process_id)
    tor_tools.end_process(tor)
    status = bob.until("network_status", lambda s: s["tor"]["state"] != "connected", 20)
    assert status["tcp"]["state"] != "connected" or status["tor"]["state"] != "connected"
    message = bob.send(alice.address, "sent without Tor")
    # What a forgotten piece of code would do is refused as well.
    assert bob.call("test.connect", "192.0.2.1", 80) == "BlockedError"
    assert bob.call("test.look_up", "leak-test.example.org") == "BlockedError"
    assert {entry["kind"] for entry in bob.call("test.interfaces")} == {"OutboundInterface"}
    watch.look(3.0)

    # Hermit starts its own Tor again, and the waiting message is delivered.
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)
    bob.wait_delivery(message, timeout=120)
    alice.wait_message("sent without Tor")
    watch.look()
    assert watch.seen == set()
    assert all(tor_tools.is_running(other) for other in others)  # Not our process, not touched.
    (tor,) = tor_tools.children_of(bob.process_id, "tor.exe")
    bob.close()
    time.sleep(1.0)
    assert not tor_tools.is_running(tor)


def test_tor_ends_when_hermit_crashes(private):
    alice = host_onion(private)
    alice.until("network_status", lambda s: s["tor"]["progress"] > 0, 60)
    (tor,) = tor_tools.children_of(alice.process_id, "tor.exe")
    alice.kill()
    deadline = time.monotonic() + 30
    while tor_tools.is_running(tor):
        assert time.monotonic() < deadline, "Tor is still running"
        time.sleep(0.5)
