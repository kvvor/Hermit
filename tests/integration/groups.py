"""What the tests of groups have in common."""


def wait_group(agent, group_id, *, timeout=45, **expected):
    return agent.until(
        "groups.get",
        lambda group: group and all(group[key] == value for key, value in expected.items()),
        timeout=timeout,
        arguments=(group_id,),
    )


def create_group(owner, *members, timeout=45):
    group_id = owner.call("groups.create", "Friends", [member.address for member in members])["id"]
    for member in members:
        wait_group(member, group_id, state="invited", owner_address=owner.address, timeout=timeout)
        assert member.call("groups.members", group_id) == []
        member.call("groups.accept", group_id)
    for agent in (owner, *members):
        wait_group(agent, group_id, state="active", member_count=len(members) + 1, timeout=timeout)
    return group_id


def send(agent, group_id, text, reply_to=None):
    return agent.call("group_messages.send", group_id, text, reply_to)["id"]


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
