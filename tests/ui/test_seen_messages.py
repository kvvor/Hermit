"""When a message counts as seen, and how the state of a message is shown."""

import time

import pytest
from PySide6.QtCore import Qt

from fakes import ALICE, BOB, incoming
from hermit.models.message import DeliveryStatus, Direction, Message
from hermit.ui import strings
from hermit.ui.message_status import status_of

SETTLED = 700  # Longer than the pause after which the view reports messages.


@pytest.fixture
def seen(window, app, monkeypatch):
    """The ids that the interface has reported as seen."""
    ids = []
    monkeypatch.setattr(app.receipts, "messages_seen", ids.extend)
    app.contacts.add("Alice", ALICE)
    app.contacts.add("Bob", BOB)
    window.workspace.refresh_conversations()
    return ids


def receive(app, text="hello", message_id="m1", source=ALICE):
    app.messaging.handle_incoming(incoming(source, text, message_id))
    return app.messaging.history(source, 1)[0].id


def test_visible_message_is_seen_once(window, app, qtbot, seen):
    window.workspace.open_conversation(ALICE)
    message_id = receive(app)
    qtbot.waitUntil(lambda: seen == [message_id])
    window.workspace.chat.history.settle()
    window.workspace.refresh_conversations()
    qtbot.wait(SETTLED)
    assert seen == [message_id]


def test_message_of_another_conversation_is_not_seen(window, app, qtbot, seen):
    window.workspace.open_conversation(BOB)
    receive(app)
    qtbot.wait(SETTLED)
    assert seen == []


def test_window_in_the_background_sees_nothing(window, app, qtbot, seen, monkeypatch):
    window.workspace.open_conversation(ALICE)
    qtbot.wait(SETTLED)
    active = False
    monkeypatch.setattr(window, "isActiveWindow", lambda: active)
    message_id = receive(app)
    qtbot.wait(SETTLED)
    assert seen == []
    active = True
    window.workspace.chat.window_activated()
    qtbot.waitUntil(lambda: seen == [message_id])


def test_minimized_window_sees_nothing(window, app, qtbot, seen, monkeypatch):
    window.workspace.open_conversation(ALICE)
    monkeypatch.setattr(window, "isMinimized", lambda: True)
    receive(app)
    qtbot.wait(SETTLED)
    assert seen == []


def test_open_dialog_covers_the_conversation(window, app, qtbot, seen):
    window.workspace.open_conversation(ALICE)
    window.open_settings()
    qtbot.waitUntil(window.settings_dialog.isActiveWindow)
    message_id = receive(app)
    qtbot.wait(SETTLED)
    assert seen == []
    window.settings_dialog.close()
    window.activateWindow()
    qtbot.waitUntil(lambda: seen == [message_id])


def test_message_request_is_seen_only_after_it_was_accepted(window, app, qtbot, seen):
    stranger = "33" * 16
    message_id = receive(app, source=stranger)
    window.workspace.refresh_conversations()
    window.workspace.open_conversation(stranger)
    qtbot.wait(SETTLED)
    assert seen == []
    app.contacts.add("Carol", stranger)
    qtbot.waitUntil(lambda: seen == [message_id])


def test_only_messages_inside_the_viewport_are_seen(window, app, qtbot, seen):
    ids = [receive(app, f"line {number}\n" * 4, f"m{number}") for number in range(30)]
    window.workspace.open_conversation(ALICE)
    qtbot.waitUntil(lambda: bool(seen))
    assert ids[-1] in seen and ids[0] not in seen
    assert len(seen) < 15
    history = window.workspace.chat.history
    receive(app, "the newest", "new")
    qtbot.waitUntil(lambda: app.messaging.history(ALICE, 1)[0].id in seen)
    history.verticalScrollBar().setValue(0)
    qtbot.waitUntil(lambda: ids[0] in seen)
    assert ids[15] not in seen


def test_messages_without_a_position_are_not_seen(window, app, qtbot, seen):
    """On a busy computer the time was over before the messages had been arranged. Then all of
    them were at the upper edge, and counted as visible."""
    ids = [receive(app, f"line {number}\n" * 4, f"m{number}") for number in range(30)]
    window.workspace.open_conversation(ALICE)
    history = window.workspace.chat.history
    history._layout.invalidate()  # Something has changed, and the new positions are not known.
    history._settle.timeout.emit()
    assert seen == []
    qtbot.waitUntil(lambda: bool(seen))
    assert ids[-1] in seen and ids[0] not in seen


def test_messages_have_their_positions_as_soon_as_a_conversation_is_open(window, app, seen):
    ids = [receive(app, f"line {number}\n" * 4, f"m{number}") for number in range(30)]
    window.workspace.open_conversation(ALICE)
    window.workspace.chat.history._settle.timeout.emit()  # However short the time was.
    assert ids[-1] in seen and ids[0] not in seen
    assert len(seen) < 15


def test_message_that_only_passes_by_is_not_seen(window, app, qtbot, seen):
    ids = [receive(app, f"line {number}\n" * 4, f"m{number}") for number in range(30)]
    window.workspace.open_conversation(ALICE)
    qtbot.waitUntil(lambda: bool(seen))
    bar = window.workspace.chat.history.verticalScrollBar()
    for value in (bar.maximum() // 2, 0, bar.maximum()):
        bar.setValue(value)
        qtbot.wait(50)
    qtbot.wait(SETTLED)
    assert ids[0] not in seen and ids[15] not in seen


# --- Appearance -----------------------------------------------------------------------------------


def message(status=DeliveryStatus.DELIVERED, **values) -> Message:
    return Message(
        id=1,
        protocol_message_id="p",
        peer_address=ALICE,
        direction=Direction.OUTGOING,
        content="hi",
        created_at=time.time(),
        received_at=None,
        delivery_status=status,
        error_message=None,
        is_read=True,
        **values,
    )


@pytest.mark.parametrize(
    ("status", "icon", "tooltip"),
    [
        (DeliveryStatus.PENDING, "clock", "Waiting"),
        (DeliveryStatus.DISCOVERING, "clock", "Searching"),
        (DeliveryStatus.SENDING, "clock", "Sending"),
        (DeliveryStatus.DELIVERED, "checks", "Delivered"),
        (DeliveryStatus.FAILED, "warning", "Delivery failed"),
        (DeliveryStatus.UNKNOWN, "question", "not known"),
    ],
)
def test_every_state_has_an_icon_a_word_and_an_explanation(status, icon, tooltip):
    shown = status_of(message(status))
    assert shown.icon == icon
    assert shown.text == strings.DELIVERY[status]
    assert tooltip in shown.tooltip


def test_read_differs_from_delivered_not_only_by_colour():
    delivered = status_of(message(delivered_at=time.time()))
    read = status_of(message(delivered_at=time.time(), read_at=time.time()))
    assert (delivered.text, read.text) == ("Delivered", "Read")
    assert delivered.tint != read.tint
    assert "Receipt received: Today" in read.tooltip
    assert "Confirmed: Today" in delivered.tooltip


def test_missing_support_is_explained_only_if_it_is_known():
    assert "unavailable" not in status_of(message()).tooltip
    assert "Read receipts unavailable" in status_of(message(), receipts_unavailable=True).tooltip


def test_receipt_updates_the_bubble(window, app, qtbot):
    app.contacts.add("Alice", ALICE)
    app.transport.reach(ALICE)
    window.workspace.open_conversation(ALICE)
    chat = window.workspace.chat
    chat.composer.set_text("hello")
    qtbot.keyClick(chat.composer.edit, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: bool(app.transport.submissions))
    (sent,) = app.messaging.history(ALICE, 1)
    bubble = chat.history.bubble(sent.id)
    qtbot.waitUntil(lambda: app.messaging.history(ALICE, 1)[0].protocol_message_id is not None)
    (sent,) = app.messaging.history(ALICE, 1)
    from hermit.core import protocol

    receipt = protocol.encode(protocol.ReadReceipt((sent.protocol_message_id,)))
    app.messaging.handle_incoming(incoming(ALICE, "", "r1", extension=receipt))
    qtbot.waitUntil(lambda: bubble.meta.text().endswith("Read"))
    assert not bubble.status_icon.pixmap().isNull()
    assert "Receipt received" in bubble.meta.toolTip()
    assert "Read" in bubble.accessibleName()
