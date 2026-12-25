"""Groups of real programs in a private network (test D of the specification)."""

import time

import pytest

pytestmark = pytest.mark.network


def start_all(private, *names, window=None):
    """The first one hosts the network. Nobody announces an address."""
    private.host(names[0])
    for name in names[1:]:
        private.join(name)
    agents = [private.start(name, *(["--window"] if name == window else [])) for name in names]
    for agent in agents[1:]:
        agent.wait_status(membership="verified")
    for agent in agents:
        agent.wait_status(address_ready=True)
    for agent in agents[1:]:
        agents[0].add_contact(agent.data_dir.name.upper(), agent.address)
    return agents


def wait_group(agent, group_id, **expected):
    return agent.until(
        "groups.get",
        lambda group: group and all(group[key] == value for key, value in expected.items()),
        timeout=45,
        arguments=(group_id,),
    )


def create_group(owner, *members):
    group_id = owner.call("groups.create", "Friends", [member.address for member in members])["id"]
    for member in members:
        wait_group(member, group_id, state="invited", owner_address=owner.address)
        assert member.call("groups.members", group_id) == []
        member.call("groups.accept", group_id)
    for agent in (owner, *members):
        wait_group(agent, group_id, state="active", member_count=len(members) + 1)
    return group_id


def send(agent, group_id, text):
    return agent.call("group_messages.send", group_id, text)["id"]


def wait_progress(agent, message_id, timeout=45, **expected):
    def fits(event):
        progress = event["message"]["progress"]
        return event["message"]["id"] == message_id and all(
            progress[key] == value for key, value in expected.items()
        )

    return agent.wait_event("MessageUpdated", fits, timeout)["message"]


def history(agent, group_id):
    messages = agent.call("messaging.history", f"group:{group_id}", 50)
    return [message["content"] for message in messages]


def latest(agent, group_id):
    return agent.call("messaging.history", f"group:{group_id}", 1)[0]


def test_group_of_three(private):
    """Bob and Charlie do not know each other. They only share the group of Alice."""
    alice, bob, charlie = start_all(private, "a", "b", "c")
    group_id = create_group(alice, bob, charlie)

    # Everybody reaches everybody.
    ids = {}
    for author, text in ((alice, "from Alice"), (bob, "from Bob"), (charlie, "Привет 👋\nCharlie")):
        ids[text] = send(author, group_id, text)
        message = wait_progress(author, ids[text], total=2, delivered=2)
        assert message["delivery_status"] == "DELIVERED"
    for agent in (alice, bob, charlie):
        assert history(agent, group_id) == ["from Alice", "from Bob", "Привет 👋\nCharlie"]
    received = charlie.wait_message("from Bob")
    assert received["sender_address"] == bob.address
    assert received["peer_address"] == f"group:{group_id}"

    # The group is still there after a restart.
    bob.close()
    bob = private.start("b")
    assert history(bob, group_id) == ["from Alice", "from Bob", "Привет 👋\nCharlie"]
    assert bob.call("groups.get", group_id)["member_count"] == 3
    bob.wait_status(membership="verified")

    # Charlie is removed. As soon as Bob knows it, nobody writes to Charlie any more.
    alice.call("groups.remove_member", group_id, charlie.address)
    wait_group(charlie, group_id, state="removed")
    wait_group(bob, group_id, member_count=2)
    for author in (alice, bob):
        message_id = send(author, group_id, "without Charlie")
        assert wait_progress(author, message_id, delivered=1)["progress"]["total"] == 1
    time.sleep(3)
    assert "without Charlie" not in history(charlie, group_id)
    assert history(charlie, group_id)[0] == "from Alice"
    for agent in (alice, bob, charlie):
        agent.close()
        log = agent.log()
        assert "Traceback" not in log and "from Alice" not in log


def test_member_who_is_offline_gets_the_message_later(private):
    alice, bob, charlie = start_all(private, "a", "b", "c")
    group_id = create_group(alice, bob, charlie)
    charlie.close()
    message_id = send(alice, group_id, "who is there?")
    message = wait_progress(alice, message_id, delivered=1)
    assert message["progress"]["total"] == 2 and message["delivery_status"] != "DELIVERED"
    states = {
        entry["address"]: entry["delivery_status"]
        for entry in alice.call("group_messages.recipients", message_id)
    }
    assert states[bob.address] == "DELIVERED" and states[charlie.address] != "DELIVERED"

    alice.call("groups.rename", group_id, "Old friends")
    charlie = private.start("c")
    charlie.wait_status(membership="verified")
    # A waiting delivery continues by itself. One that was given up has to be repeated.
    deadline = time.monotonic() + 100
    while (progress := latest(alice, group_id)["progress"])["delivered"] < 2:
        assert time.monotonic() < deadline
        if progress["pending"] == 0:
            alice.call("group_messages.retry", message_id)
        time.sleep(1)
    assert history(charlie, group_id) == ["who is there?"]
    assert bob.received().count("who is there?") == 1

    # What the owner has changed meanwhile arrives when Charlie writes.
    wait_group(bob, group_id, name="Old friends")
    send(charlie, group_id, "I am back")
    wait_group(charlie, group_id, name="Old friends")


def test_receipts_are_counted_for_every_member(private):
    """Bob has a real window and allows receipts. Charlie does not."""
    alice, bob, charlie = start_all(private, "a", "b", "c", window="b")
    group_id = create_group(alice, bob, charlie)
    bob.call("update_settings", send_read_receipts=True)
    message_id = send(alice, group_id, "who reads this?")
    wait_progress(alice, message_id, delivered=2)
    time.sleep(4)
    assert latest(alice, group_id)["progress"]["read"] == 0  # Bob has not opened the group.

    bob.call("window.workspace.open_conversation", f"group:{group_id}")
    message = wait_progress(alice, message_id, read=1)
    assert message["read_at"] is None
    read = {
        entry["address"]: entry["read_at"] is not None
        for entry in alice.call("group_messages.recipients", message_id)
    }
    assert read == {bob.address: True, charlie.address: False}
    # Charlie does not learn what Bob has read.
    charlie.close()
    assert "receipt confirmed" not in charlie.log()
