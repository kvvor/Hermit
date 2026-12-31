import hashlib
import statistics
import sys
import threading
import time
from itertools import pairwise

import pytest
from PySide6.QtCore import QEvent, QItemSelectionModel, QObject, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QListWidget, QMenu, QWidget

from fakes import ALICE, BOB, incoming
from hermit.core.events import ConversationsChanged, NetworkStatusChanged
from hermit.core.transport import RouteInfo
from hermit.main import keep_interface_responsive
from hermit.models.message import DeliveryOutcome, DeliveryStatus
from hermit.models.network import LanStatus, NetworkPhase, NetworkStatus, TcpState, TcpStatus
from hermit.ui import strings, theme
from hermit.ui.components.status_view import status_color
from hermit.ui.dialogs import ConfirmDialog, ContactDialog
from hermit.ui.main_window import Tab
from hermit.ui.settings_dialog import NETWORK, SettingsDialog
from hermit.ui.theme import COLORS

LEFT = Qt.MouseButton.LeftButton


def dialog(window, kind) -> QDialog:
    found = [d for d in window.findChildren(kind) if d.isVisible()]
    assert len(found) == 1
    return found[0]


def names(window) -> list[str]:
    model = window.workspace.sidebar.conversations.conversation_model
    return [model.index(row).data() for row in range(model.rowCount())]


def open_chat(window, app, qtbot, name="Alice", address=ALICE):
    if app.contacts.get(address) is None:
        app.contacts.add(name, address)
    qtbot.waitUntil(lambda: name in names(window))
    window.workspace.open_conversation(address)
    chat = window.workspace.chat
    qtbot.waitUntil(chat.composer.isVisible)
    return chat


def texts(chat) -> list[str]:
    return [message.content for message in chat.history.messages]


# --- First launch -----------------------------------------------------------------------------


def test_first_launch_creates_a_profile_and_opens_the_main_window(new_app, show, qtbot):
    window = show(new_app)
    view = window.onboarding
    assert window.workspace is None
    assert not view.create_button.isEnabled()
    assert not new_app.paths.identity_file.exists()

    qtbot.keyClicks(view.name_input, "   ")
    assert not view.create_button.isEnabled()
    view.name_input.setText("Алиса")
    qtbot.mouseClick(view.create_button, LEFT)

    address = new_app.profile.lxmf_address
    assert view.address_label.text() == address
    qtbot.mouseClick(view.copy_button, LEFT)
    assert QGuiApplication.clipboard().text() == address
    qtbot.mouseClick(view.continue_button, LEFT)
    assert window.workspace.sidebar.profile_name.text() == "Алиса"


def test_onboarding_pages_are_never_cut_off(new_app, show, qtbot):
    window = show(new_app)
    window.resize(window.minimumSize())
    view = window.onboarding
    for page in range(view.pages.count()):
        view.pages.setCurrentIndex(page)
        qtbot.wait(10)
        for child in view.pages.currentWidget().findChildren(QWidget):
            if child.isVisible() and child.parent() is view.pages.currentWidget():
                needed = child.minimumSizeHint().height()
                if child.hasHeightForWidth():
                    needed = child.heightForWidth(child.width())
                assert child.height() >= needed, child
                assert child.geometry().bottom() < child.parent().height()


def test_error_while_creating_the_identity_is_shown(new_app, show, qtbot):
    window = show(new_app)
    new_app.paths.identity_file.write_bytes(b"in the way")
    view = window.onboarding
    view.name_input.setText("Alice")
    qtbot.keyClick(view.name_input, Qt.Key.Key_Return)
    assert view.error.isVisible() and view.error.text()
    assert view.create_button.isEnabled()
    assert new_app.paths.identity_file.read_bytes() == b"in the way"


def test_main_window_opens_with_an_empty_state(window):
    assert window.onboarding is None
    assert window.workspace.empty_state.isVisible()
    assert window.workspace.sidebar.empty.text() == strings.NO_CONVERSATIONS
    assert (window.width(), window.height()) == (1100, 720)


# --- Contacts ---------------------------------------------------------------------------------


def test_adding_a_contact_opens_the_chat(window, app, qtbot):
    window.workspace.sidebar.new_contact.trigger()
    form = dialog(window, ContactDialog)
    assert not form.confirm_button.isEnabled()
    qtbot.keyClicks(form.name_input, "Alice")
    form.address_input.setText(f" <{ALICE.upper()}> ")
    qtbot.mouseClick(form.confirm_button, LEFT)

    assert app.contacts.get(ALICE).display_name == "Alice"
    assert window.workspace.chat.address == ALICE
    assert window.workspace.chat.name_label.text() == "Alice"
    # Not hasFocus(): the offscreen platform does not reactivate the window after a dialog.
    qtbot.waitUntil(lambda: window.focusWidget() is window.workspace.chat.composer.edit)


@pytest.mark.parametrize(
    ("address", "message"),
    [("1234", "32 hexadecimal"), ("z" * 32, "may only contain"), (ALICE, "already in your")],
)
def test_contact_dialog_explains_errors_and_stays_open(window, app, qtbot, address, message):
    app.contacts.add("Alice", ALICE)
    window.add_contact()
    form = dialog(window, ContactDialog)
    form.name_input.setText("Bob")
    form.address_input.setText(address)
    qtbot.keyClick(form.address_input, Qt.Key.Key_Return)
    assert form.isVisible()
    assert message in form.error.text()
    form.address_input.setText(BOB)
    assert not form.error.isVisible()


def test_rename_and_remove_contact(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    app.messaging.handle_incoming(incoming(ALICE))
    qtbot.mouseClick(chat.edit_button, LEFT)
    form = dialog(window, ContactDialog)
    assert form.address_input.isReadOnly()
    form.name_input.setText("Алиса")
    qtbot.mouseClick(form.confirm_button, LEFT)
    qtbot.waitUntil(lambda: chat.name_label.text() == "Алиса")

    qtbot.mouseClick(chat.delete_button, LEFT)
    question = dialog(window, ConfirmDialog)
    assert not question.option.isChecked()
    qtbot.mouseClick(question.confirm_button, LEFT)
    # The history is kept and visible, but there is no input without a contact.
    qtbot.waitUntil(chat.banner.isVisible)
    assert texts(chat) == ["hello"]
    assert not chat.composer.isVisible()

    # What is left can only be deleted completely.
    qtbot.mouseClick(chat.delete_button, LEFT)
    qtbot.mouseClick(dialog(window, ConfirmDialog).confirm_button, LEFT)
    qtbot.waitUntil(window.workspace.empty_state.isVisible)
    assert app.messaging.history(ALICE, 10) == []


def test_remove_contact_with_history_closes_the_chat(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    app.messaging.handle_incoming(incoming(ALICE))
    qtbot.mouseClick(chat.delete_button, LEFT)
    question = dialog(window, ConfirmDialog)
    question.option.setChecked(True)
    qtbot.mouseClick(question.confirm_button, LEFT)
    qtbot.waitUntil(window.workspace.empty_state.isVisible)
    assert app.messaging.history(ALICE, 10) == []
    assert names(window) == []


def test_search(window, app, qtbot):
    app.contacts.add("Алиса", ALICE)
    app.contacts.add("Bob", BOB)
    qtbot.waitUntil(lambda: len(names(window)) == 2)
    search = window.workspace.sidebar.search
    search.setText("али")
    assert names(window) == ["Алиса"]
    search.setText(BOB[:8])
    assert names(window) == ["Bob"]
    search.setText("nobody")
    assert window.workspace.sidebar.empty.text() == strings.NO_SEARCH_RESULTS
    search.clear()
    assert len(names(window)) == 2


# --- Message requests -------------------------------------------------------------------------


def test_message_request_can_be_accepted(window, app, qtbot):
    app.transport.routes[ALICE] = RouteInfo(True, 2, "<b>Your bank</b>")
    app.messaging.handle_incoming(incoming(ALICE, "let me in"))
    qtbot.waitUntil(lambda: len(names(window)) == 1)
    # The name chosen by the stranger is only shown as a claim.
    assert "bank" not in names(window)[0]
    window.workspace.open_conversation(ALICE)
    chat = window.workspace.chat
    assert chat.banner.isVisible() and not chat.composer.isVisible()
    assert "“<b>Your bank</b>”" in chat.banner_claim.text()
    assert chat.banner_claim.textFormat() is Qt.TextFormat.PlainText

    qtbot.mouseClick(chat.accept_button, LEFT)
    form = dialog(window, ContactDialog)
    assert form.name_input.text() == ""
    form.name_input.setText("Alice")
    qtbot.mouseClick(form.confirm_button, LEFT)
    qtbot.waitUntil(chat.composer.isVisible)
    assert names(window) == ["Alice"]


def test_message_request_can_be_ignored(window, app, qtbot):
    app.messaging.handle_incoming(incoming(ALICE))
    qtbot.waitUntil(lambda: len(names(window)) == 1)
    window.workspace.open_conversation(ALICE)
    qtbot.mouseClick(window.workspace.chat.ignore_button, LEFT)
    qtbot.mouseClick(dialog(window, ConfirmDialog).confirm_button, LEFT)
    qtbot.waitUntil(window.workspace.empty_state.isVisible)
    assert names(window) == []
    assert app.transport.ignored == {ALICE}


# --- Chat -------------------------------------------------------------------------------------


def test_selecting_a_contact_with_mouse_and_keyboard(window, app, qtbot):
    app.contacts.add("Alice", ALICE)
    app.contacts.add("Bob", BOB)
    qtbot.waitUntil(lambda: names(window) == ["Alice", "Bob"])
    view = window.workspace.sidebar.conversations
    row = view.visualRect(view.model().index(0)).center()
    qtbot.mouseClick(view.viewport(), LEFT, pos=row)
    assert window.workspace.chat.address == ALICE
    view.setFocus()
    qtbot.keyClick(view, Qt.Key.Key_Down)
    assert window.workspace.chat.address == BOB
    assert view.hasFocus()
    qtbot.keyClick(view, Qt.Key.Key_Return)
    assert window.workspace.chat.composer.edit.hasFocus()


def test_selection_by_a_screen_reader_opens_the_page(window, app, qtbot):
    """Accessibility tools change the selection, but not the current item."""
    app.contacts.add("Alice", ALICE)
    app.contacts.add("Bob", BOB)
    qtbot.waitUntil(lambda: names(window) == ["Alice", "Bob"])
    select = QItemSelectionModel.SelectionFlag.ClearAndSelect
    for row, address in ((1, BOB), (0, ALICE)):
        view = window.workspace.sidebar.conversations
        view.selectionModel().select(view.model().index(row, 0), select)
        assert window.workspace.chat.address == address
    window.open_settings()
    settings = dialog(window, SettingsDialog)
    sections = settings.sections
    sections.selectionModel().select(sections.model().index(NETWORK, 0), select)
    assert settings.network.tcp_checkbox.isVisible()


def test_everything_can_be_reached_with_the_tab_key(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    app.messaging.handle_incoming(incoming(ALICE))
    chat.composer.set_text("text")
    sidebar = window.workspace.sidebar
    sidebar.search.setFocus()
    order = [
        sidebar.search, sidebar.new_conversation, sidebar.conversations, sidebar.status,
        sidebar.settings_button, chat.copy_button, chat.edit_button, chat.block_button,
        chat.delete_button, chat.history, chat.composer.edit, chat.composer.send,
        sidebar.tabs[Tab.MESSAGES], sidebar.search,
    ]  # fmt: skip
    for current, following in pairwise(order):
        assert window.focusWidget() is current
        qtbot.keyClick(current, Qt.Key.Key_Tab)
        assert window.focusWidget() is following


def test_enter_sends_and_shift_enter_starts_a_new_line(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    edit = chat.composer.edit
    app.transport.reach(ALICE)
    qtbot.keyClicks(edit, "one")
    qtbot.keyClick(edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    qtbot.keyClicks(edit, "two")
    assert app.messaging.history(ALICE, 10) == []
    qtbot.keyClick(edit, Qt.Key.Key_Return)
    assert [m.content for m in app.messaging.history(ALICE, 10)] == ["one\ntwo"]
    assert chat.composer.text() == ""
    qtbot.waitUntil(lambda: texts(chat) == ["one\ntwo"])


def test_send_button_and_empty_messages(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    assert not chat.composer.send.isEnabled()
    chat.composer.set_text("  \n ")
    assert not chat.composer.send.isEnabled()
    qtbot.keyClick(chat.composer.edit, Qt.Key.Key_Return)
    chat.composer.set_text("Привет 🌲")
    qtbot.mouseClick(chat.composer.send, LEFT)
    assert [m.content for m in app.messaging.history(ALICE, 10)] == ["Привет 🌲"]


def test_too_long_message_stays_in_the_input(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    chat.composer.set_text("x" * 40_000)
    qtbot.mouseClick(chat.composer.send, LEFT)
    assert "too long" in chat.composer.error.text()
    assert len(chat.composer.text()) == 40_000


@pytest.mark.parametrize(
    ("outcome", "text"),
    [
        (DeliveryOutcome.DELIVERED, "Delivered"),
        (DeliveryOutcome.NOT_SENT, "Delivery failed"),
        (DeliveryOutcome.UNCONFIRMED, "Delivery status unknown"),
    ],
)
def test_delivery_status_is_updated(window, app, qtbot, outcome, text):
    chat = open_chat(window, app, qtbot)
    app.transport.reach(ALICE)
    message = app.messaging.send(ALICE, "hello")
    qtbot.waitUntil(lambda: bool(app.transport.submissions))
    qtbot.waitUntil(lambda: "Sending" in chat.history.bubble(message.id).meta.text())
    app.transport.submissions[0].report(outcome)
    bubble = chat.history.bubble(message.id)
    qtbot.waitUntil(lambda: bubble.meta.text().endswith(text))
    assert bubble.retry.isVisible() == (outcome is not DeliveryOutcome.DELIVERED)


def test_retry_of_an_uncertain_message_asks_first(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    app.transport.reach(ALICE)
    message = app.messaging.send(ALICE, "hello")
    qtbot.waitUntil(lambda: bool(app.transport.submissions))
    app.transport.submissions[0].report(DeliveryOutcome.UNCONFIRMED)
    qtbot.waitUntil(lambda: chat.history.bubble(message.id) is not None)
    bubble = chat.history.bubble(message.id)
    qtbot.waitUntil(lambda: bubble.message.delivery_status is DeliveryStatus.UNKNOWN)
    qtbot.mouseClick(bubble.retry, LEFT)
    question = dialog(window, ConfirmDialog)
    assert len(app.transport.submissions) == 1
    qtbot.mouseClick(question.confirm_button, LEFT)
    qtbot.waitUntil(lambda: len(app.transport.submissions) == 2)


def test_history_is_loaded_in_pages(window, app, qtbot):
    app.contacts.add("Alice", ALICE)
    for number in range(120):
        app.messaging.handle_incoming(incoming(ALICE, f"text {number}", message_id=str(number)))
    chat = open_chat(window, app, qtbot)
    assert texts(chat) == [f"text {n}" for n in range(70, 120)]
    bar = chat.history.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())

    bar.setValue(0)
    first = chat.history.bubble(chat.history.messages[0].id)
    before = first.mapTo(chat.history, first.rect().topLeft()).y()
    message_id = first.message.id
    chat.history.earlier_requested.emit()
    assert len(texts(chat)) == 100

    def moved():
        same = chat.history.bubble(message_id)
        return abs(same.mapTo(chat.history, same.rect().topLeft()).y() - before)

    # Only the "earlier" button above has moved. There is no moment in which it is different.
    assert moved() <= 40
    qtbot.wait(120)
    assert moved() <= 40
    chat.history.earlier_requested.emit()
    assert texts(chat)[0] == "text 0" and len(texts(chat)) == 120


class Frames(QObject):
    """Remembers where a message was each time the history was drawn."""

    def __init__(self, history, message_id: int) -> None:
        super().__init__(history)
        self._history, self._message_id = history, message_id
        self.tops: list[int] = []
        history.viewport().installEventFilter(self)

    def top(self) -> int:
        bubble = self._history.bubble(self._message_id)
        return bubble.mapTo(self._history.viewport(), bubble.rect().topLeft()).y()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Paint and self._history.bubble(self._message_id):
            self.tops.append(self.top())
        return False


@pytest.fixture
def old_part(window, app, qtbot):
    """A page from the middle of a long conversation, and the id of the message in its centre."""
    app.contacts.add("Alice", ALICE)
    for number in range(200):
        app.messaging.handle_incoming(incoming(ALICE, f"text {number}", message_id=str(number)))
    chat = open_chat(window, app, qtbot)
    bar = chat.history.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())
    everything = app.messaging.history(ALICE, 200)
    return chat, next(message.id for message in everything if message.content == "text 90")


def test_opened_conversation_is_drawn_at_its_end(window, app, qtbot):
    app.contacts.add("Alice", ALICE)
    for number in range(60):
        app.messaging.handle_incoming(incoming(ALICE, f"text {number}", message_id=str(number)))
    history = window.workspace.chat.history
    frames = Frames(history, app.messaging.history(ALICE, 1)[0].id)
    open_chat(window, app, qtbot)
    qtbot.waitUntil(lambda: bool(frames.tops))
    qtbot.wait(120)
    assert history.at_end and set(frames.tops) == {frames.top()}


def test_way_to_an_old_message_is_not_drawn(old_part, qtbot):
    chat, message_id = old_part
    frames = Frames(chat.history, message_id)
    assert chat.history.bubble(message_id) is None
    chat._go_to(message_id)
    qtbot.waitUntil(lambda: bool(frames.tops))
    qtbot.wait(120)
    assert set(frames.tops) == {frames.top()}
    assert chat.history.shows(message_id)


@pytest.mark.parametrize("change", ["earlier", "later", "removed", "new"])
def test_history_never_jumps_while_somebody_reads(old_part, app, qtbot, change):
    """The list was drawn between two steps of its layout, and showed other messages for a moment.

    A slow computer shows such a picture for longer, so this looks at every single one of them.
    """
    chat, message_id = old_part
    chat._go_to(message_id)
    qtbot.wait(120)
    history = chat.history
    frames = Frames(history, message_id)
    before, count = frames.top(), len(history.messages)
    if change == "earlier":
        history.earlier_requested.emit()
        assert len(history.messages) == count + 50
    elif change == "later":
        history.later_requested.emit()
        assert len(history.messages) == count + 50
    elif change == "removed":
        history.remove(history.messages[1].id)
        assert len(history.messages) == count - 1
    else:
        app.messaging.handle_incoming(incoming(ALICE, "new", message_id="new"))
        qtbot.waitUntil(history.jump_button.isVisible)
    assert frames.top() == before
    qtbot.waitUntil(lambda: bool(frames.tops))
    qtbot.wait(120)
    assert set(frames.tops) == {before}


def test_new_message_does_not_move_a_user_who_reads_old_ones(window, app, qtbot):
    app.contacts.add("Alice", ALICE)
    for number in range(40):
        app.messaging.handle_incoming(incoming(ALICE, f"text {number}", message_id=str(number)))
    chat = open_chat(window, app, qtbot)
    bar = chat.history.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0 and bar.value() == bar.maximum())
    qtbot.waitUntil(lambda: app.messaging.conversations()[0].unread_count == 0)

    bar.setValue(bar.maximum() // 2)
    position = bar.value()
    app.messaging.handle_incoming(incoming(ALICE, "new", message_id="new"))
    qtbot.waitUntil(lambda: texts(chat)[-1] == "new")
    qtbot.wait(50)
    assert bar.value() == position
    assert chat.history.jump_button.isVisible()
    assert app.messaging.conversations()[0].unread_count == 1

    qtbot.mouseClick(chat.history.jump_button, LEFT)
    qtbot.waitUntil(lambda: bar.value() == bar.maximum())
    assert not chat.history.jump_button.isVisible()
    assert app.messaging.conversations()[0].unread_count == 0


def test_unread_messages_of_other_conversations_are_counted(window, app, qtbot):
    open_chat(window, app, qtbot)
    app.contacts.add("Bob", BOB)
    app.messaging.handle_incoming(incoming(BOB, message_id="b"))
    qtbot.waitUntil(lambda: names(window)[0] == "Bob")
    counts = {c.peer_address: c.unread_count for c in app.messaging.conversations()}
    assert counts == {ALICE: 0, BOB: 1}
    assert window.workspace.chat.address == ALICE


def test_drafts_are_kept_per_conversation(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    chat.composer.set_text("for Alice")
    open_chat(window, app, qtbot, "Bob", BOB)
    assert chat.composer.text() == ""
    window.workspace.open_conversation(ALICE)
    assert chat.composer.text() == "for Alice"


def test_long_text_wraps_and_markup_is_not_interpreted(window, app, qtbot):
    chat = open_chat(window, app, qtbot)
    for number, text in enumerate(("Ж" * 3000, "word " * 600, "<img src='http://x/y.png'><b>")):
        app.messaging.handle_incoming(incoming(ALICE, text, message_id=str(number)))
    qtbot.waitUntil(lambda: len(texts(chat)) == 3)
    window.resize(window.minimumSize())
    qtbot.wait(50)
    viewport = chat.history.viewport().width()
    for message in chat.history.messages:
        bubble = chat.history.bubble(message.id)
        assert bubble.width() < viewport
        assert bubble.text.verticalScrollBar().maximum() == 0
        assert bubble.text.toPlainText() == message.content
    assert chat.history.horizontalScrollBar().maximum() == 0


# --- Network status and settings --------------------------------------------------------------


def running(**values) -> NetworkStatus:
    return NetworkStatus(phase=NetworkPhase.RUNNING, address_ready=True, **values)


def test_status_is_shown_and_green_needs_evidence(window, app, qtbot):
    view = window.workspace.sidebar.status
    alone = running(lan=LanStatus(enabled=True, active=True))
    app.events.publish(NetworkStatusChanged(alone))
    qtbot.waitUntil(lambda: view.headline.text() == "Local network active")
    assert view.detail.text() == "No other nodes found yet"
    assert status_color(alone) != COLORS.connected
    assert status_color(running(lan=LanStatus(True, True, 1))) == COLORS.connected
    assert status_color(running(tcp=TcpStatus(TcpState.CONNECTED))) == COLORS.connected
    assert status_color(NetworkStatus(phase=NetworkPhase.ERROR)) == COLORS.error

    refused = TcpStatus(TcpState.DISCONNECTED, "x:1", "The endpoint refused the connection.")
    app.events.publish(NetworkStatusChanged(running(tcp=refused)))
    qtbot.waitUntil(lambda: view.headline.text() == "Disconnected")
    assert view.detail.text() == "The endpoint refused the connection."


def test_network_error_does_not_block_the_window(window, app, qtbot):
    app.transport.online = False
    app.events.publish(
        NetworkStatusChanged(NetworkStatus(phase=NetworkPhase.ERROR, error="Something failed."))
    )
    started = time.monotonic()
    chat = open_chat(window, app, qtbot)
    chat.composer.set_text("offline")
    qtbot.mouseClick(chat.composer.send, LEFT)
    qtbot.waitUntil(lambda: texts(chat) == ["offline"])
    assert time.monotonic() - started < 2
    assert window.workspace.sidebar.status.headline.text() == "Network error"


def test_settings_are_saved_and_a_restart_is_announced(window, app, qtbot):
    window.open_settings()
    settings = dialog(window, SettingsDialog)
    settings.name_input.setText("New name")
    qtbot.mouseClick(settings.save_name_button, LEFT)
    assert app.profile.display_name == "New name"

    settings.sections.setCurrentRow(NETWORK)
    network = settings.network
    assert not network.host_input.isEnabled()
    assert network.restart_notice.isHidden()
    network.tcp_checkbox.setChecked(True)
    network.host_input.setText("not a host")
    network.port_input.setText("4242")
    network.apply_button.click()
    assert "hostname" in network.network_note.text()
    assert not app.settings.current.tcp_enabled

    network.host_input.setText("node.example.org")
    network.apply_button.click()
    assert app.settings.current.tcp_enabled
    assert app.settings.current.tcp_port == 4242
    assert not network.restart_notice.isHidden()

    settings.grain_checkbox.setChecked(False)
    assert not app.preferences.grain_enabled
    settings.close()
    qtbot.waitUntil(lambda: window.workspace.sidebar.profile_name.text() == "New name")


def test_announce_is_only_offered_when_it_can_work(window, app, qtbot):
    window.open_settings()
    settings = dialog(window, SettingsDialog)
    network = settings.network
    assert not network.announce_button.isEnabled()
    connected = TcpStatus(TcpState.CONNECTED, "x:1")
    settings.set_status(NetworkStatus(phase=NetworkPhase.RUNNING, tcp=connected))
    assert not network.announce_button.isEnabled()
    assert network.announce_note.text() == strings.PREPARING_ADDRESS
    settings.set_status(running(tcp=connected))
    assert network.announce_button.isEnabled()
    assert network.announce_note.text() == ""


def test_held_back_messages_are_mentioned(window, app, qtbot):
    from hermit.models.message import SignatureState

    held = incoming(ALICE, signature=SignatureState.SOURCE_UNKNOWN)
    app.transport.verified[b"raw"] = held
    app.messaging.handle_incoming(held)
    notice = window.workspace.sidebar.notice
    qtbot.waitUntil(notice.isVisible)
    assert "1 message is held back" in notice.text()
    app.transport.verified[b"raw"] = incoming(ALICE)
    app.messaging.handle_announce(ALICE)
    qtbot.waitUntil(lambda: not notice.isVisible())
    qtbot.waitUntil(lambda: len(names(window)) == 1)


# --- Appearance -------------------------------------------------------------------------------


def test_grain_is_deterministic_cached_and_subtle(qapp):
    from hermit.ui.components.atmosphere import grain_texture

    texture = grain_texture(1.0)
    assert grain_texture(1.0) is texture
    image = texture.toImage()
    grain_texture.cache_clear()
    assert grain_texture(1.0).toImage() == image
    values = [image.pixelColor(x, y).alpha() for x in range(0, 256, 3) for y in range(0, 256, 3)]
    assert 0.01 <= sum(values) / len(values) / 255 <= 0.03


def test_start_effect_ends_by_itself(window, qtbot):
    surface = window.workspace.empty_state
    assert not surface.effect_running
    surface.play_effect()
    assert surface.effect_running
    qtbot.waitUntil(lambda: not surface.effect_running, timeout=3000)


@pytest.mark.parametrize(
    ("foreground", "background"),
    [
        (COLORS.text, COLORS.bubble_out),
        (COLORS.text, COLORS.bubble_in),
        (COLORS.text_secondary, COLORS.sidebar),
        (COLORS.text_secondary, COLORS.selected),
        (COLORS.text_secondary, COLORS.bubble_in),
        (COLORS.text_muted, COLORS.surface),
        (COLORS.text_on_bubble_out, COLORS.bubble_out),
        (COLORS.error_on_bubble_out, COLORS.bubble_out),
        (COLORS.accent_bright, COLORS.bubble_out),
        (COLORS.text_on_accent, COLORS.accent),
        (COLORS.error, COLORS.app),
        (COLORS.connecting, COLORS.surface),
    ],
)
def test_text_contrast_meets_wcag_aa(foreground, background):
    def luminance(value: str) -> float:
        channels = [int(value[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    bright, dark = sorted((luminance(foreground), luminance(background)), reverse=True)
    assert (bright + 0.05) / (dark + 0.05) >= 4.5


def test_list_is_updated_while_events_keep_arriving(window, app, qtbot):
    app.contacts.add("Alice", ALICE)
    end = time.monotonic() + 0.4
    while time.monotonic() < end:
        app.events.publish(ConversationsChanged())
        qtbot.wait(5)
        if names(window) == ["Alice"]:
            return
    pytest.fail("The list was not updated")


def test_lists_and_menus_use_the_font_of_the_application(window, qtbot):
    for widget in (QListWidget(window), QMenu(window)):
        widget.ensurePolished()
        assert widget.font().families()[0] == theme.SANS_FAMILIES[0]
        assert widget.font().pixelSize() == 13


def test_dialogs_open_quickly_during_the_proof_of_work(window, app, qtbot):
    """The time depends on the computer, so it is compared with other times on the same one."""
    stop = threading.Event()

    def calculate():
        # Many short hashes, as in RNS. On Windows, RNS calculates them inside of this process, and
        # other threads only get the interpreter if they insist. No os.urandom() in here: on Linux
        # it lets them in by itself, and then nobody ever has to wait.
        data = bytes(200)
        while not stop.is_set():
            data = hashlib.sha256(data).digest()

    def seconds_to_open() -> float:
        start = time.perf_counter()
        window.open_settings()
        window.settings_dialog.grab()
        duration = time.perf_counter() - start
        window.settings_dialog.close()
        return duration

    seconds_to_open()  # The first time takes longer, whatever else is going on.
    undisturbed = statistics.median([seconds_to_open() for _ in range(5)])
    interval = sys.getswitchinterval()
    thread = threading.Thread(target=calculate)
    thread.start()
    try:
        # The calculation must not step aside by itself, or this test would prove nothing.
        sys.setswitchinterval(0.3)
        start = time.perf_counter()
        time.sleep(0.05)
        assert time.perf_counter() - start > 0.2

        sys.setswitchinterval(interval)
        unprepared = seconds_to_open()
        keep_interface_responsive()
        durations = [seconds_to_open() for _ in range(5)]
    finally:
        stop.set()
        thread.join()
        sys.setswitchinterval(interval)
    # With Python's own setting, it takes 20 to 60 times as long as on an undisturbed computer. If
    # other programs keep the processors busy, the calculation hardly gets in the way, and there is
    # nothing to improve. Then it must not take much longer than without the calculation.
    assert statistics.median(durations) < min(1.5, max(unprepared / 3, 8 * undisturbed))
