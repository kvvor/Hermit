"""Tests with real Reticulum and LXMF processes that are connected over loopback TCP.

Every node is a separate process, because Reticulum can only run once per process. Nothing
leaves this computer, and nothing is mocked. These tests do not replace the tests with two
computers in docs/TESTING.md.

The first run creates four test profiles, including the proof of work that Reticulum requires
for each address. That takes a few minutes. The profiles are then kept in the pytest cache.
"""

import time

import pytest
from nodes import HERE, Program, free_port

pytestmark = pytest.mark.network


def statuses(lines: list[dict]) -> list[str]:
    return [line["status"] for line in lines if line["event"] == "status"]


def test_messages_in_both_directions_and_after_a_restart(nodes):
    address = nodes.address("a")
    text = "Привет, лес 🌲\nвторая строка"
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 40)
    lines = nodes.probe("b", "send", address, text, "--timeout", 40, "--wait-reply", 15).finish()
    received = listener.finish()

    assert statuses(lines)[-1] == "DELIVERED"
    assert [line["text"] for line in lines if line["event"] == "received"] == [f"echo: {text}"]
    assert [line["text"] for line in received if line["event"] == "received"] == [text]

    # Both programs have ended. The same profiles must still have address and history.
    assert nodes.address("a") == address
    assert nodes.messages("b") == [("out", text, "DELIVERED"), ("in", f"echo: {text}", None)]
    listener = nodes.probe("a", "listen", "--count", 1, "--duration", 40)
    time.sleep(3)  # Until the restarted node is announced. Before that, LXMF needs a retry.
    lines = nodes.probe("b", "send", address, "after the restart", "--timeout", 40).finish()
    listener.finish()
    assert statuses(lines)[-1] == "DELIVERED"
    assert nodes.messages("a")[-1][:2] == ("in", "after the restart")


def test_long_message_is_transferred_completely(nodes):
    address, text = nodes.address("a"), "Длинное сообщение. " * 800
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 40)
    lines = nodes.probe("b", "send", address, text, "--timeout", 40, "--wait-reply", 15).finish()
    listener.finish()
    assert statuses(lines)[-1] == "DELIVERED"
    assert nodes.messages("a")[0] == ("in", text.strip(), None)
    assert nodes.messages("b")[1] == ("in", f"echo: {text.strip()}", None)


def test_first_message_does_not_wait_for_the_proof_of_work(nodes):
    """A sender that was installed a moment ago cannot be announced yet."""
    address = nodes.address("a")
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 40)
    lines = nodes.probe(
        "new", "send", address, "first contact", "--timeout", 40, "--wait-reply", 15
    ).finish()
    received = listener.finish()
    assert statuses(lines)[-1] == "DELIVERED"
    reply = [line["event"] for line in lines].index("received")
    if any(line.get("address_ready") for line in lines[:reply]):
        pytest.skip("The proof of work was finished by chance before the message was verified")
    # The message was held back first and then verified, although there was no announcement.
    assert [line["count"] for line in received if line["event"] == "quarantine"] == [1, 0]
    assert [line["text"] for line in received if line["event"] == "received"] == ["first contact"]
    assert [line["text"] for line in lines if line["event"] == "received"] == [
        "echo: first contact"
    ]


def test_unknown_recipient_is_never_reported_as_delivered(nodes):
    process = nodes.probe("b", "send", "00112233445566778899aabbccddeeff", "x", "--timeout", 8)
    lines = process.finish()
    assert process.returncode == 1
    assert statuses(lines) == ["DISCOVERING"]
    # The program ended before the search did, and the next start must say so.
    nodes.probe("b", "listen", "--duration", 1).finish()
    assert nodes.messages("b") == [("out", "x", "FAILED")]


def test_unreachable_endpoint_is_reported(nodes):
    process = nodes.probe("b", "listen", "--duration", 6, port=free_port())
    states = [line for line in process.finish() if line["event"] == "network"]
    assert process.returncode == 0
    assert states[-1]["tcp"] == "disconnected"
    assert states[-1]["tcp_error"]
    assert not any(line["tcp"] == "connected" for line in states)


def test_connection_is_restored_after_an_interruption(nodes):
    address = nodes.address("a")
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 50)
    time.sleep(4)
    nodes.hub.stop()
    time.sleep(3)
    nodes.hub.start()
    time.sleep(8)  # RNS tries to reconnect every five seconds.
    text = "after the interruption"
    lines = nodes.probe("b", "send", address, text, "--timeout", 40, "--wait-reply", 15).finish()
    received = listener.finish()
    states = [line["tcp"] for line in received if line["event"] == "network"]
    assert "disconnected" in states[states.index("connected") :]
    assert states[-1] == "connected"
    assert statuses(lines)[-1] == "DELIVERED"
    assert nodes.messages("a")[0] == ("in", text, None)
    assert nodes.messages("b")[1] == ("in", f"echo: {text}", None)


def test_main_window_over_the_real_network(nodes):
    address = nodes.address("a")
    listener = nodes.probe("a", "listen", "--echo", "--count", 1, "--duration", 50)
    session = Program(HERE / "gui_session.py", nodes.directory / "b", nodes.hub.port, address)
    (result,) = session.finish()
    listener.finish()
    text = "Привет из окна 🌲\nвторая строка"
    assert result["connected"]
    assert result["status"] == "Delivered"
    assert result["texts"] == [text, f"echo: {text}"]
    assert "oute known" in result["route"]
    assert result["longest_delay"] < 0.5
    assert result["shutdown_seconds"] < 10
