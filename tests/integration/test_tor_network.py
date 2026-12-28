"""Real Tor, real onion services and separate Hermit processes. Run with: pytest -m tor

These tests use the public Tor network, so they need the Internet and take a while. They do not
contact any public Reticulum node.
"""

import time
from pathlib import Path

import groups
import pytest
import tor_tools
from nodes import Agent, check_logs, copy_profile

from hermit.application import HermitApplication
from hermit.config.paths import AppPaths
from hermit.core import invitations
from hermit.models.network_profile import AccessMode, ConnectionType, Transport
from hermit.models.tor import OnionState
from hermit.network.tor.bundle import TorBundle
from hermit.network.tor.configuration import TorDirectories
from hermit.network.tor.manager import TorManager
from hermit.network.tor.onion_service import OnionService

pytestmark = pytest.mark.tor

TOR_TIMEOUT = 150.0


@pytest.fixture
def relays(pytestconfig):
    return tor_tools.RelayList(Path(pytestconfig.cache.mkdir("hermit-test-tor")))


@pytest.fixture
def private(private, relays):
    """The same as for other networks, but Tor does not begin without any knowledge."""
    start, names = private.start, set()

    def start_with_relays(name, *options):
        names.add(name)
        relays.give(private.directory / name / "tor")
        return start(name, *options)

    private.start = start_with_relays
    yield private
    private.stop_all()
    for name in names:
        relays.keep(private.directory / name / "tor")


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
    """Nothing leaves the computer while Tor is away. A reply that waits for it still arrives, and
    names the same message."""
    alice = host_onion(private)
    wait_onion(alice)
    private.join_invited("b", invite(alice))
    bob = private.start("b")
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)
    bob.add_contact("Alice", alice.address)
    alice.add_contact("Bob", bob.address)

    question = alice.send(bob.address, "a question")
    received = bob.wait_message("a question")["id"]
    alice.wait_delivery(question, timeout=90)

    (tor,) = tor_tools.children_of(bob.process_id, "tor.exe")
    others = tor_tools.children_of(alice.process_id, "tor.exe")
    watch = tor_tools.Watch(bob.process_id)
    tor_tools.end_process(tor)
    status = bob.until("network_status", lambda s: s["tor"]["state"] != "connected", 20)
    assert status["tcp"]["state"] != "connected" or status["tor"]["state"] != "connected"
    message = bob.send(alice.address, "sent without Tor", received)
    # What a forgotten piece of code would do is refused as well.
    assert bob.call("test.connect", "192.0.2.1", 80) == "BlockedError"
    assert bob.call("test.look_up", "leak-test.example.org") == "BlockedError"
    assert {entry["kind"] for entry in bob.call("test.interfaces")} == {"OutboundInterface"}
    watch.look(3.0)

    # Hermit starts its own Tor again, and the waiting message is delivered.
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)
    bob.wait_delivery(message, timeout=120)
    assert alice.wait_message("sent without Tor")["reply"]["original"]["id"] == question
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


def test_group_of_three_in_an_onion_network(private):
    """Scenario B: the two members only reach each other through the host."""
    alice = host_onion(private)
    wait_onion(alice)
    link = invite(alice, max_uses=2)
    for name in ("b", "c"):
        private.join_invited(name, link)
    bob, charlie = private.start("b", "--window"), private.start("c")
    for member in (bob, charlie):
        member.wait_status(membership="verified", address_ready=True, timeout=TOR_TIMEOUT)
    charlie.call("announce")
    (peer,) = bob.until("discovery.peers", lambda peers: peers, 60)
    assert peer["address"] == charlie.address
    charlie.add_contact("Bob", bob.address)
    bob.add_contact("Charlie", charlie.address)
    bob.wait_delivery(bob.send(charlie.address, "directly to you"), timeout=90)
    charlie.wait_message("directly to you")

    # Bob has a real window and lets others know what he has read.
    bob.call("update_settings", send_read_receipts=True)
    bob.call("window.workspace.open_conversation", charlie.address)
    message = charlie.send(bob.address, "please confirm")
    charlie.wait_event(
        "MessageUpdated",
        lambda e: e["message"]["id"] == message and e["message"]["read_at"],
        timeout=90,
    )

    for agent in (bob, charlie):
        alice.add_contact(agent.data_dir.name.upper(), agent.address)
    group_id = groups.create_group(alice, bob, charlie, timeout=120)
    sent = groups.send(alice, group_id, "from Alice")
    groups.wait_progress(alice, sent, timeout=120, total=2, delivered=2)
    # Replies in the group and in a direct conversation (scenario E of 0.3.1).
    original = groups.latest(charlie, group_id)
    sent = groups.send(charlie, group_id, "from Charlie", original["id"])
    groups.wait_progress(charlie, sent, timeout=120, total=2, delivered=2)
    quoted = bob.wait_message("from Charlie")["reply"]["original"]
    assert (quoted["excerpt"], quoted["sender_address"]) == ("from Alice", alice.address)
    question = charlie.wait_message("directly to you")
    charlie.wait_delivery(charlie.send(bob.address, "to me", question["id"]), timeout=90)
    assert bob.wait_message("to me")["reply"]["original"]["excerpt"] == "directly to you"
    charlie.close()
    sent = groups.send(bob, group_id, "while Charlie is away")
    groups.wait_progress(bob, sent, timeout=120, delivered=1)
    charlie = private.start("c")
    charlie.wait_status(membership="verified", timeout=TOR_TIMEOUT)
    groups.wait_progress(bob, sent, timeout=150, delivered=2)
    texts = ["from Alice", "from Charlie", "while Charlie is away"]
    assert groups.history(charlie, group_id) == texts
    assert alice.status()["host"]["members"] == 2


def test_new_onion_address_needs_a_new_invitation(private):
    alice = host_onion(private)
    old = wait_onion(alice)
    private.join_invited("b", invite(alice))
    bob = private.start("b")
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)

    alice.call("replace_onion_address")
    status = alice.until(
        "network_status",
        lambda s: s["onion"]["state"] == "published" and s["onion"]["address"] != old,
        TOR_TIMEOUT,
    )
    new = status["onion"]["address"]
    bob.wait_status(membership="unknown", timeout=60)
    bob_address = bob.address
    bob.close()
    link = invite(alice)
    assert invitations.decode(link).host == new
    private.join_invited("b", link)
    bob = private.start("b")
    bob.wait_status(membership="verified", timeout=TOR_TIMEOUT)
    assert bob.address == bob_address  # The same member, with the same history.
    alice.close()
    alice = private.start("a")
    assert wait_onion(alice) == new


def test_public_network_through_tor(prepared, tmp_path, hub, relays):
    """The public mode with a node of our own. It contains no Hermit code, and is reached through
    an onion address. A name on the Internet is resolved by Tor and not by this computer."""
    relays.give(tmp_path / "node-tor")
    tor = TorManager(TorBundle.find(), TorDirectories(tmp_path / "node-tor"))
    service = OnionService(hub.port, 4242, None, lambda _key, _address: None)
    tor.set_service(service)
    tor.start()
    agents = []
    try:
        deadline = time.monotonic() + TOR_TIMEOUT
        while service.status.state is not OnionState.PUBLISHED:
            assert time.monotonic() < deadline, tor.status
            time.sleep(0.5)
        for name in ("a", "b"):
            copy_profile(prepared[name], tmp_path / name)
            app = HermitApplication(AppPaths(tmp_path / name))
            app.open()
            app.update_public_connection(
                transport=Transport.TOR,
                lan_enabled=True,
                tcp_enabled=True,
                host=service.status.address,
                port=4242,
            )
            app.close()
            relays.give(tmp_path / name / "tor")
            agents.append(Agent(tmp_path / name, "--saved"))
        alice, bob = agents
        watch = tor_tools.Watch(alice.process_id, bob.process_id)
        for agent in agents:
            agent.until("network_status", lambda s: s["tcp"]["state"] == "connected", TOR_TIMEOUT)
            agent.wait_status(address_ready=True, transport="tor")
            assert [entry["kind"] for entry in agent.call("test.interfaces")] == [
                "OutboundInterface"
            ]  # The local discovery is saved as wanted, but it does not run with Tor.
        bob.call("announce")
        (peer,) = alice.until("discovery.peers", lambda peers: peers, 60)
        alice.call("messaging.send_first", peer["address"], "over the public mode")
        bob.wait_message("over the public mode", timeout=90)
        assert alice.call("test.reach_through_tor", "www.torproject.org", 443) == "connected"
        # GitHub really answers: with releases, without any for strangers, or with its limit for
        # the address of the exit. All of that has arrived through Tor.
        assert alice.call("test.ask_github") in (200, 403, 404, 429)
        watch.look()
        assert watch.seen == set()
        for agent in agents:
            assert agent.call("test.blocked_operations") == 0
    finally:
        for agent in agents:
            agent.kill()
        tor.stop()
    check_logs(agents)
