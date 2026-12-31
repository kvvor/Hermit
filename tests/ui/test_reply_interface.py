"""Replies in the complete window: choosing, writing, quoting and going to the original."""

from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAccessible, QGuiApplication, QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolTip

from fakes import ALICE, BOB, incoming, protocol_id
from hermit.core import protocol
from hermit.core.protocol import GroupMessage, GroupReference
from hermit.models.contact import ContactState
from hermit.models.message import DeliveryOutcome, Reference
from hermit.ui import strings
from hermit.ui.components import message_history

LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
CTRL = Qt.KeyboardModifier.ControlModifier
QUESTION = "Are you available tomorrow evening?"
MARKUP = "<b>bold</b> <img src=x>"


@pytest.fixture
def chat(window, app, qtbot):
    """A conversation with Alice and Bob each, whose programs know replies."""
    for name, address in (("Alex", ALICE), ("Bob", BOB)):
        app.contacts.add(name, address)
        app.transport.reach(address)
        app.transport.answers[address] = protocol.own_support()
    receive(app, ALICE, QUESTION, "a1")
    receive(app, BOB, "Hello from Bob", "b1")
    window.workspace.open_conversation(ALICE)
    view = window.workspace.chat
    qtbot.waitUntil(lambda: len(view.history.messages) == 1)
    return view


def receive(app, source, text, message_id, reply=None):
    app.messaging.handle_incoming(incoming(source, text, message_id, reply=reply))


def bubble_with(view, text):
    return next(b for b in view.history._bubbles.values() if b.message.content == text)


def write(view, qtbot, text):
    """Type and send. Returns the bubble of the new message."""
    count = len(view.history.messages)
    qtbot.keyClicks(view.composer.edit, text)
    qtbot.keyClick(view.composer.edit, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: len(view.history.messages) > count)
    return view.history.bubble(view.history.messages[-1].id)


def menu_entries(view):
    return {action.text(): action for action in view._menu.actions() if action.text()}


def open_menu(view, qtbot, bubble):
    view.history.menu_requested.emit(bubble.message, bubble.mapToGlobal(QPoint(5, 5)))
    qtbot.waitUntil(view._menu.isVisible)
    return menu_entries(view)


# --- Choosing a message ---------------------------------------------------------------------------


def test_reply_from_the_menu(chat, app, qtbot):
    entries = open_menu(chat, qtbot, chat.history.bubble(chat.history.messages[0].id))
    assert list(entries) == [
        strings.REPLY,
        strings.COPY_TEXT,
        strings.SELECT_ALL,
        strings.COPY_MESSAGE_ID,
        strings.MESSAGE_DETAILS,
        strings.DELETE_MESSAGE,
    ]
    entries[strings.REPLY].trigger()
    chat._menu.close()
    bar = chat.composer.reply_bar
    assert bar.isVisible()
    assert (bar.quote.content.title, bar.quote.content.text) == ("Replying to Alex", QUESTION)
    assert chat.composer.edit.hasFocus()

    bubble = write(chat, qtbot, "Yes, after 18:00.")
    assert not bar.isVisible() and chat.composer.text() == ""
    assert (bubble.quote.content.title, bubble.quote.content.text) == ("Alex", QUESTION)
    qtbot.waitUntil(lambda: bool(app.transport.submissions))
    submission = app.transport.submissions[-1]
    assert submission.reply_to == Reference("a1", quote=QUESTION)
    assert submission.text == "Yes, after 18:00."


def test_menu_of_the_text_belongs_to_the_message(chat, qtbot):
    """Qt has an own menu for text fields. It must not appear instead."""
    bubble = chat.history.bubble(chat.history.messages[0].id)
    asked = []
    chat.history.menu_requested.disconnect()
    chat.history.menu_requested.connect(lambda message, _: asked.append(message.id))
    from PySide6.QtGui import QContextMenuEvent
    from PySide6.QtWidgets import QApplication

    for target in (bubble.text.viewport(), bubble):
        point = QPoint(3, 3)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, target.mapToGlobal(point))
        QApplication.sendEvent(target, event)
    assert asked == [bubble.message.id] * 2


def test_double_click_beside_the_text(chat, qtbot):
    bubble = chat.history.bubble(chat.history.messages[0].id)
    text = bubble.text
    qtbot.mouseDClick(text.viewport(), LEFT, pos=QPoint(8, 8))
    assert chat.reply_target is None
    assert text.selection() == "Are"  # A word was selected, as always.
    qtbot.mouseDClick(bubble, LEFT, pos=QPoint(4, bubble.height() - 4))
    assert chat.reply_target.id == bubble.message.id


def test_one_button_appears_beside_the_message_under_the_pointer(chat, qtbot, monkeypatch):
    monkeypatch.setattr(message_history, "_HOVER_MS", 1)
    history = chat.history
    button = history.reply_button
    assert not button.isVisible()
    bubble = history.bubble(history.messages[0].id)
    bubble.hovered.emit(bubble, True)
    assert button.isVisible()
    assert button.x() >= bubble.geometry().right() and button.geometry().right() < history.width()
    bubble.hovered.emit(bubble, False)
    button.entered.emit()  # The pointer has moved on to the button.
    qtbot.wait(300)
    assert button.isVisible()
    qtbot.mouseClick(button, LEFT)
    assert chat.reply_target.id == bubble.message.id
    button.left.emit()
    qtbot.waitUntil(lambda: not button.isVisible())


def test_keyboard(chat, app, qtbot):
    receive(app, ALICE, "second", "a2")
    receive(app, ALICE, "third", "a3")
    qtbot.waitUntil(lambda: len(chat.history.messages) == 3)
    edit = chat.composer.edit
    edit.setFocus()
    qtbot.keyClicks(edit, "draft")
    qtbot.keyClick(edit, Qt.Key.Key_R, CTRL)
    assert chat.reply_target.content == "third"
    qtbot.keyClick(edit, Qt.Key.Key_Up, CTRL)
    qtbot.keyClick(edit, Qt.Key.Key_Up, CTRL)
    qtbot.keyClick(edit, Qt.Key.Key_Up, CTRL)  # There is no older one.
    assert chat.reply_target.content == QUESTION
    qtbot.keyClick(edit, Qt.Key.Key_Down, CTRL)
    assert chat.reply_target.content == "second"
    qtbot.keyClick(edit, Qt.Key.Key_Escape)
    assert chat.reply_target is None and not chat.composer.reply_bar.isVisible()
    assert chat.composer.text() == "draft"
    # A message that the user has clicked is the selected one.
    second = bubble_with(chat, "second")
    second.text.setFocus()
    QTest.keySequence(second.text, QKeySequence("Ctrl+R"))
    assert chat.reply_target.content == "second" and edit.hasFocus()


def test_target_can_be_replaced_and_cancelled_without_losing_the_text(chat, app, qtbot):
    receive(app, ALICE, "second", "a2")
    qtbot.waitUntil(lambda: len(chat.history.messages) == 2)
    chat.composer.set_text("half a sentence")
    chat.start_reply(chat.history.messages[0])
    chat.start_reply(chat.history.messages[1])
    assert chat.composer.reply_bar.quote.content.text == "second"
    qtbot.mouseClick(chat.composer.reply_bar.cancel, LEFT)
    assert chat.reply_target is None
    assert chat.composer.text() == "half a sentence"


def test_reply_to_an_own_message(chat, app, qtbot):
    first = write(chat, qtbot, "I will be late")
    qtbot.waitUntil(lambda: bool(app.transport.submissions))
    chat.start_reply(first.message)
    assert chat.reply_target is not None  # It has an id as soon as it was handed over.
    app.transport.submissions[-1].report(DeliveryOutcome.DELIVERED)
    qtbot.waitUntil(lambda: "Delivered" in first.meta.text())
    chat.start_reply(first.message)
    assert chat.composer.reply_bar.quote.content.title == "Replying to yourself"
    assert write(chat, qtbot, "ten minutes").quote.content.title == strings.QUOTE_OF_YOU


def test_message_that_nobody_has_cannot_be_answered(chat, app, qtbot):
    app.transport.online = False
    waiting = write(chat, qtbot, "nobody gets this")
    chat.start_reply(waiting.message)
    waiting.reply_requested.emit(waiting.message)
    assert chat.reply_target is None
    entries = open_menu(chat, qtbot, waiting)
    assert not entries[strings.REPLY].isEnabled()
    assert not entries[strings.DELETE_MESSAGE].isEnabled()  # It is still on its way.
    chat._menu.close()
    waiting.hovered.emit(waiting, True)
    assert not chat.history.reply_button.isVisible()


def test_empty_reply_is_not_sent(chat, app, qtbot):
    chat.start_reply(chat.history.messages[0])
    qtbot.keyClicks(chat.composer.edit, "   ")
    qtbot.keyClick(chat.composer.edit, Qt.Key.Key_Return)
    assert chat.reply_target is not None and len(chat.history.messages) == 1


def test_failed_submission_keeps_the_text_and_the_target(chat, app, qtbot, monkeypatch):
    chat.start_reply(chat.history.messages[0])
    target = chat.reply_target
    app.messaging.delete(target.id)  # The view does not know it yet.
    monkeypatch.setattr(chat, "message_deleted", lambda _message: None)
    qtbot.keyClicks(chat.composer.edit, "too late")
    qtbot.keyClick(chat.composer.edit, Qt.Key.Key_Return)
    assert chat.composer.error.isVisible()
    assert chat.composer.text() == "too late" and chat.reply_target == target


def test_request_of_a_stranger_can_be_read_but_not_answered(chat, window, app, qtbot):
    stranger = "ee" * 16
    receive(app, stranger, "hi", "s1", Reference("ab" * 32, quote="hello"))
    window.workspace.open_conversation(stranger)
    qtbot.waitUntil(lambda: len(chat.history.messages) == 1)
    assert app.contacts.get(stranger).state is ContactState.REQUEST
    bubble = chat.history.bubble(chat.history.messages[0].id)
    assert "hello" in bubble.quote.content.text
    bubble.reply_requested.emit(bubble.message)
    assert chat.reply_target is None
    assert not open_menu(chat, qtbot, bubble)[strings.REPLY].isEnabled()
    chat._menu.close()


# --- Drafts ---------------------------------------------------------------------------------------


def test_every_conversation_has_its_own_draft_and_target(chat, window, qtbot):
    chat.composer.set_text("draft for Alex")
    chat.start_reply(chat.history.messages[0])
    window.workspace.open_conversation(BOB)
    assert chat.composer.text() == "" and chat.reply_target is None
    assert not chat.composer.reply_bar.isVisible()
    chat.start_reply(chat.history.messages[0])
    assert chat.composer.reply_bar.quote.content.title == "Replying to Bob"
    window.workspace.open_conversation(ALICE)
    assert chat.composer.text() == "draft for Alex"
    assert chat.composer.reply_bar.quote.content.title == "Replying to Alex"
    window.workspace.open_conversation(BOB)  # A target without any text is kept as well.
    assert chat.composer.reply_bar.quote.content.text == "Hello from Bob"


def test_draft_forgets_a_target_that_was_deleted(chat, window, app, qtbot):
    target = chat.history.messages[0]
    chat.composer.set_text("draft")
    chat.start_reply(target)
    window.workspace.open_conversation(BOB)
    app.messaging.delete(target.id)
    qtbot.waitUntil(lambda: chat._drafts[ALICE].reply_to is None)
    window.workspace.open_conversation(ALICE)
    assert chat.composer.text() == "draft" and chat.reply_target is None


# --- Quotations -----------------------------------------------------------------------------------


def test_claims_of_the_sender_are_never_shown_as_the_original(chat, app, qtbot):
    receive(app, ALICE, "You said so", "a2", Reference("ab" * 32, quote="I owe you money"))
    receive(app, ALICE, "Remember?", "a3", Reference("cd" * 32))
    qtbot.waitUntil(lambda: len(chat.history.messages) == 3)
    claimed = bubble_with(chat, "You said so").quote
    assert claimed.content.title == "Quoted by Alex"
    assert not claimed.content.is_original and not claimed.isEnabled()
    assert "nobody can check it" in claimed.toolTip()
    missing = bubble_with(chat, "Remember?").quote
    assert missing.content.text == strings.ORIGINAL_UNAVAILABLE and not missing.isEnabled()

    # The original arrives after all.
    receive(app, ALICE, "the real text", "ab" * 32)
    qtbot.waitUntil(claimed.isEnabled)
    assert (claimed.content.title, claimed.content.text) == ("Alex", "the real text")


def test_names_in_quotations_follow_the_contact(chat, app, qtbot):
    chat.start_reply(chat.history.messages[0])
    bubble = write(chat, qtbot, "Yes")
    chat.start_reply(chat.history.messages[0])
    app.contacts.rename(ALICE, "Alexandra")
    qtbot.waitUntil(lambda: bubble.quote.content.title == "Alexandra")
    assert chat.composer.reply_bar.quote.content.title == "Replying to Alexandra"


@pytest.mark.parametrize(
    "text",
    [
        "word " * 200,
        "x" * 3000,
        "日本語のとても長い文章" * 40,
        "👩‍🚀🌲" * 100,
        "<b>bold</b> <img src=x>",
    ],
)
def test_long_and_unusual_quotations_fit(chat, window, app, qtbot, text):
    receive(app, ALICE, text, "a2")
    qtbot.waitUntil(lambda: len(chat.history.messages) == 2)
    chat.start_reply(chat.history.messages[1])
    bubble = write(chat, qtbot, "ok")
    for width in (760, 1400):
        window.resize(width, 640)
        qtbot.wait(30)
        quote = bubble.quote
        assert len(quote.lines) <= 2 and quote.height() < 70
        assert quote.width() <= bubble.width() - 20
        assert bubble.geometry().right() <= chat.history.widget().width()
    if text == MARKUP:
        assert bubble.quote.lines == [MARKUP]  # Never interpreted.


def test_short_text_stays_at_the_left_below_a_wide_quotation(chat, qtbot):
    chat.start_reply(chat.history.messages[0])
    bubble = write(chat, qtbot, "ok")
    qtbot.wait(20)
    assert bubble.text.x() == bubble.quote.x()
    assert bubble.quote.width() > bubble.text.width()


# --- Going to the original ------------------------------------------------------------------------


@pytest.fixture
def long_chat(chat, app, window, qtbot):
    """300 messages. The newest one answers the 11th."""
    for number in range(300):
        reply = Reference("n10") if number == 299 else None
        receive(app, ALICE, f"text {number}", f"n{number}", reply)
    window.workspace.open_conversation(BOB)
    window.workspace.open_conversation(ALICE)
    bar = chat.history.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())
    return chat


def test_visible_original_is_marked_for_a_moment(chat, qtbot, monkeypatch):
    chat.start_reply(chat.history.messages[0])
    bubble = write(chat, qtbot, "Yes")
    original = chat.history.bubble(chat.history.messages[0].id)
    qtbot.mouseClick(bubble.quote, LEFT)
    assert original.is_highlighted
    assert 800 <= message_history.HIGHLIGHT_MS <= 1500
    qtbot.waitUntil(lambda: not original.is_highlighted, timeout=4000)
    # The reply is still on the screen, so there is no need for a way back.
    qtbot.waitUntil(lambda: not chat.history.return_button.isVisible())


def accessible_names(widget):
    """The names that a screen reader can find inside a widget."""
    names, waiting = set(), [QAccessible.queryAccessibleInterface(widget)]
    while waiting:
        element = waiting.pop()
        if not element.state().invisible:
            names.add(element.text(QAccessible.Text.Name))
            waiting += [element.child(index) for index in range(element.childCount())]
    return names


def middle_of(history, bubble):
    return bubble.mapTo(history.viewport(), bubble.rect().center()).y()


def test_original_outside_the_loaded_pages(long_chat, app, qtbot, monkeypatch):
    view, history = long_chat, long_chat.history
    assert len(history.messages) == 50
    unread = app.messaging.conversations()
    qtbot.mouseClick(bubble_with(view, "text 299").quote, LEFT)
    original = bubble_with(view, "text 10")
    assert original.is_highlighted
    # Only the part around the original is loaded, not everything in between.
    assert [m.content for m in history.messages][:2] == [QUESTION, "text 0"]
    assert len(history.messages) <= 51 and history.has_later
    qtbot.waitUntil(
        lambda: abs(middle_of(history, original) - history.viewport().height() / 2) < 60
    )
    assert history.return_button.isVisible() and not history.jump_button.isVisible()
    assert strings.RETURN_TO_REPLY in accessible_names(view)
    assert view.address == ALICE
    assert app.messaging.conversations() == unread

    qtbot.mouseClick(history.return_button, LEFT)
    reply = bubble_with(view, "text 299")
    assert reply.is_highlighted and not history.has_later
    qtbot.waitUntil(lambda: history.shows(reply.message.id))
    qtbot.waitUntil(lambda: history.at_end)  # New messages are followed again.
    assert not history.return_button.isVisible()


def test_later_messages_are_loaded_in_pages(long_chat, qtbot):
    view, history = long_chat, long_chat.history
    qtbot.mouseClick(bubble_with(view, "text 299").quote, LEFT)
    original = bubble_with(view, "text 10")
    # On a busy computer the messages get their positions later than the click returns.
    qtbot.waitUntil(
        lambda: abs(middle_of(history, original) - history.viewport().height() / 2) <= 2
    )
    before = middle_of(history, original)
    last = int(history.messages[-1].content.removeprefix("text "))
    height = history.widget().height()
    history.later_requested.emit()
    assert history.messages[-1].content == f"text {last + 50}"
    assert history.widget().height() > height
    assert middle_of(history, original) == before  # Nothing has moved.
    qtbot.wait(50)
    assert middle_of(history, original) == before
    while history.has_later:
        history.later_requested.emit()
    assert [m.content for m in history.messages][1:] == [f"text {n}" for n in range(300)]


def test_new_message_does_not_disturb_an_older_part(long_chat, app, qtbot):
    view, history = long_chat, long_chat.history
    qtbot.mouseClick(bubble_with(view, "text 299").quote, LEFT)
    shown = [message.id for message in history.messages]
    receive(app, ALICE, "something new", "new")
    qtbot.waitUntil(history.jump_button.isVisible)
    assert history.jump_button.text() == strings.NEW_MESSAGES
    assert strings.NEW_MESSAGES in accessible_names(view)
    assert [message.id for message in history.messages] == shown
    assert not history.at_end
    qtbot.mouseClick(history.jump_button, LEFT)
    assert history.messages[-1].content == "something new" and history.at_end
    assert not history.jump_button.isVisible() and not history.return_button.isVisible()


def test_own_message_leads_back_to_the_end(long_chat, app, qtbot):
    view, history = long_chat, long_chat.history
    qtbot.mouseClick(bubble_with(view, "text 299").quote, LEFT)
    view.start_reply(bubble_with(view, "text 10").message)
    qtbot.keyClicks(view.composer.edit, "about that")
    qtbot.keyClick(view.composer.edit, Qt.Key.Key_Return)
    qtbot.waitUntil(lambda: history.messages[-1].content == "about that")
    assert history.at_end and history.messages[-1].reply.original.excerpt == "text 10"


def test_way_back_is_remembered_for_several_steps_but_not_forever(long_chat, app, qtbot):
    view, history = long_chat, long_chat.history
    first = history.messages[-1]
    for number in range(30):
        reply = Reference(f"n{number}")
        receive(app, ALICE, f"answer {number}", f"r{number}", reply)
    qtbot.waitUntil(lambda: history.messages[-1].content == "answer 29")
    for message in history.messages[-30:]:
        view._follow_quote(message)
    assert len(view._returns) == 20
    view._follow_quote(first)
    steps = 0
    while view._returns:
        view._go_back()
        steps += 1
    assert steps == 20 and not history.return_button.isVisible()


def test_clicking_the_preview_shows_the_message(long_chat, qtbot):
    view, history = long_chat, long_chat.history
    qtbot.mouseClick(bubble_with(view, "text 299").quote, LEFT)
    view.start_reply(bubble_with(view, "text 10").message)
    qtbot.mouseClick(history.return_button, LEFT)
    assert bubble_with(view, "text 299")
    qtbot.mouseClick(view.composer.reply_bar.quote, LEFT)
    assert bubble_with(view, "text 10").is_highlighted
    assert view.reply_target.content == "text 10"


# --- Deleting, copying and details ----------------------------------------------------------------


def test_delete_a_message(chat, window, app, qtbot):
    chat.start_reply(chat.history.messages[0])
    bubble = write(chat, qtbot, "Yes")
    original = chat.history.bubble(chat.history.messages[0].id)
    chat.start_reply(original.message)
    open_menu(chat, qtbot, original)[strings.DELETE_MESSAGE].trigger()
    chat._menu.close()
    from hermit.ui.dialogs import ConfirmDialog

    dialog = next(d for d in window.findChildren(ConfirmDialog) if d.isVisible())
    assert len(chat.history.messages) == 2  # Nothing happens without the confirmation.
    qtbot.mouseClick(dialog.confirm_button, LEFT)
    qtbot.waitUntil(lambda: len(chat.history.messages) == 1)
    bubble = chat.history.bubble(bubble.message.id)
    qtbot.waitUntil(lambda: bubble.quote.content.text == strings.ORIGINAL_UNAVAILABLE)
    assert chat.reply_target is None


def test_copy_from_the_menu(chat, qtbot):
    bubble = chat.history.bubble(chat.history.messages[0].id)
    clipboard = QGuiApplication.clipboard()
    before = clipboard.text()
    try:
        open_menu(chat, qtbot, bubble)[strings.COPY_TEXT].trigger()
        assert clipboard.text() == QUESTION
        menu_entries(chat)[strings.COPY_MESSAGE_ID].trigger()
        assert clipboard.text() == "a1"
        menu_entries(chat)[strings.SELECT_ALL].trigger()
        chat._menu.close()
        assert bubble.text.selection() == QUESTION
        entries = open_menu(chat, qtbot, bubble)
        clipboard.clear()
        entries[strings.COPY_SELECTION].trigger()
        assert clipboard.text() == QUESTION
        chat._menu.close()
    finally:
        clipboard.setText(before)


def test_details_of_direct_messages(chat, app, qtbot):
    chat.start_reply(chat.history.messages[0])
    bubble = write(chat, qtbot, "Yes")
    qtbot.waitUntil(lambda: bool(app.transport.submissions))
    submission = app.transport.submissions[-1]
    submission.report(DeliveryOutcome.UNCONFIRMED)
    qtbot.waitUntil(bubble.retry.isVisible)
    open_menu(chat, qtbot, bubble)[strings.MESSAGE_DETAILS].trigger()
    chat._menu.close()
    dialog = chat.message_dialog
    facts = dialog.summary.text()
    assert "From: You" in facts and f"Reply to: {QUESTION}" in facts
    expected = protocol_id(
        submission.address, submission.text, submission.timestamp, None, submission.reply_to
    )
    assert dialog.message_id.text().replace("\n", "") == expected
    assert dialog.retry_button.isVisible() and not dialog.recipients.isVisible()
    submission.report(DeliveryOutcome.DELIVERED)
    qtbot.waitUntil(lambda: "Status: Delivered" in dialog.summary.text())
    dialog.accept()
    assert chat.message_dialog is None
    received = chat.history.bubble(chat.history.messages[0].id)
    open_menu(chat, qtbot, received)[strings.MESSAGE_DETAILS].trigger()
    chat._menu.close()
    assert "From: Alex" in chat.message_dialog.summary.text()
    assert "Received: " in chat.message_dialog.summary.text()


# --- Accessibility --------------------------------------------------------------------------------


def test_quotation_works_with_the_keyboard_and_a_screen_reader(chat, qtbot):
    chat.start_reply(chat.history.messages[0])
    bubble = write(chat, qtbot, "Yes")
    assert bubble.quote.accessibleName() == f"Alex {QUESTION}"
    bubble.quote.setFocus()
    qtbot.keyClick(bubble.quote, Qt.Key.Key_Space)
    assert chat.history.bubble(chat.history.messages[0].id).is_highlighted
    assert not QToolTip.isVisible()


# --- Groups ---------------------------------------------------------------------------------------


def test_group_reply_shows_the_member(window, app, qtbot):
    group = "0a" * 16
    for name, address in (("Alex", ALICE), ("Viktor", BOB)):
        app.contacts.add(name, address)
        app.transport.reach(address)
        app.transport.answers[address] = protocol.own_support()
    group = app.groups.create("Friends", [ALICE, BOB]).id
    for address in (ALICE, BOB):
        invitation = app.groups._groups.member(group, address).invitation_id
        accept = protocol.GroupAccept(group, invitation, address[:2])
        app.messaging.handle_incoming(
            incoming(address, "", f"x{address}", extension=protocol.encode(accept))
        )
    revision = app.groups.get(group).revision
    question = GroupMessage(group, "01" * 16, revision)
    receive_group(app, ALICE, question, "Has anyone tested the new version?")
    answer = GroupMessage(group, "02" * 16, revision, GroupReference("01" * 16, ALICE, "x"))
    receive_group(app, BOB, answer, "I tested it yesterday.")
    window.workspace.open_conversation(app.groups.get(group).conversation)
    view = window.workspace.group_chat
    qtbot.waitUntil(lambda: len(view.history.messages) == 2)
    quote = view.history.bubble(view.history.messages[1].id).quote.content
    assert (quote.title, quote.text) == ("Alex", "Has anyone tested the new version?")
    view.start_reply(view.history.messages[1])
    assert view.composer.reply_bar.quote.content.title == "Replying to Viktor"
    bubble = write(view, qtbot, "Me too")
    # Only the text of Viktor, not what he has quoted himself.
    assert (bubble.quote.content.title, bubble.quote.content.text) == (
        "Viktor",
        "I tested it yesterday.",
    )
    assert bubble.message.reply.reference == Reference("02" * 16, BOB)
    assert replace(bubble.message).reply.original.sender_address == BOB


def receive_group(app, source, event, text):
    app.messaging.handle_incoming(
        incoming(source, text, event.message_id * 2, extension=protocol.encode(event))
    )


def test_events_about_pages_that_are_not_loaded_do_not_draw_everything_again(
    chat, app, window, qtbot, monkeypatch
):
    """A conversation is opened while hundreds of its messages are still being reported."""
    for number in range(80):
        receive(app, ALICE, f"text {number}", f"n{number}")
    drawn = []
    draw = chat.history.show_messages
    monkeypatch.setattr(
        chat.history, "show_messages", lambda *args, **options: drawn.append(draw(*args, **options))
    )
    window.workspace.open_conversation(ALICE)
    receive(app, ALICE, "the last one", "last")
    qtbot.waitUntil(lambda: chat.history.messages[-1].content == "the last one")
    assert len(drawn) == 1
