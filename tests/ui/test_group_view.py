"""Groups in the real window, with a fake network."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from fakes import ALICE, BOB, incoming
from hermit.core import group_messages, protocol
from hermit.core.protocol import (
    Change,
    GroupAccept,
    GroupInvite,
    GroupMessage,
    GroupReadReceipt,
    GroupSnapshot,
    Member,
)
from hermit.models.group import GroupState, conversation_of
from hermit.models.message import DeliveryOutcome
from hermit.ui import strings
from hermit.ui.dialogs import ConfirmDialog, ContactDialog
from hermit.ui.group_dialogs import GroupDialog, NameDialog

EVE = "ee" * 16
GROUP, INVITATION = "0a" * 16, "0b" * 16
LEFT = Qt.MouseButton.LeftButton
AccessibleText = Qt.ItemDataRole.AccessibleTextRole


@pytest.fixture
def contacts(window, app):
    app.contacts.add("Alice", ALICE)
    app.contacts.add("Bob", BOB)
    for address in (ALICE, BOB):
        app.transport.reach(address)
        app.transport.answers[address] = protocol.own_support()
    window.workspace.refresh_conversations()


def receive(app, source, event, text="", message_id=None):
    app._services.handle_incoming(
        incoming(source, text, message_id or repr(event), extension=protocol.encode(event))
    )


def dialog_of(window, kind):
    """The newest open dialog of this kind."""
    return [d for d in window.findChildren(kind) if d.isVisible()][-1]


@pytest.fixture
def own_group(window, app, contacts):
    """A group of the user that Alice and Bob have joined."""
    group = app.groups.create("Friends", [ALICE, BOB])
    for member in app.groups.invitations(group.id):
        receive(app, member.address, GroupAccept(group.id, member.invitation_id, "X"))
    window.workspace.open_conversation(group.conversation)
    return group.id


@pytest.fixture
def foreign_group(window, app, contacts):
    """A group of Alice, with the user and somebody who is not a contact."""
    receive(app, ALICE, GroupInvite(GROUP, INVITATION, "Hiking", 2))
    app.groups.accept(GROUP)
    own = app.profile.lxmf_address
    members = (Member(ALICE, "Al", 1), Member(own, "Me", 2), Member(EVE, "Alice", 2))
    receive(app, ALICE, GroupSnapshot(Change.ADDED, GROUP, 2, "Hiking", members))
    window.workspace.open_conversation(conversation_of(GROUP))
    return GROUP


# --- Create ---------------------------------------------------------------------------------------


def test_menu_offers_a_contact_or_a_group(window, qtbot):
    actions = window.workspace.sidebar.new_menu.actions()
    assert [action.text() for action in actions] == ["New contact", "New group"]
    for key, kind in ((Qt.Key.Key_N, ContactDialog), (Qt.Key.Key_G, GroupDialog)):
        window.activateWindow()  # A window without a screen does not get the focus back.
        qtbot.waitUntil(window.isActiveWindow)
        qtbot.keyClick(window, key, Qt.KeyboardModifier.ControlModifier)
        dialog = dialog_of(window, kind)
        dialog.reject()
        qtbot.waitUntil(lambda kind=kind: not window.findChildren(kind))


def test_group_is_created_with_the_selected_contacts(window, app, qtbot, contacts):
    app.messaging.handle_incoming(incoming(EVE, "let me in"))  # Only a request.
    window.workspace.sidebar.new_group.trigger()
    dialog = dialog_of(window, GroupDialog)
    picker = dialog.picker
    assert [picker.list.item(i).text() for i in range(picker.list.count())] == ["Alice", "Bob"]
    assert not dialog.confirm_button.isEnabled()
    qtbot.keyClicks(dialog.name_input, "Friends")
    assert not dialog.confirm_button.isEnabled()  # Nobody is selected.

    row = picker.list.visualItemRect(picker.list.item(1)).center()
    qtbot.mouseClick(picker.list.viewport(), LEFT, pos=row)
    assert picker.selected == [BOB]
    assert picker.counter.text() == "1 of up to 31 selected"
    qtbot.keyClicks(picker.search, "ali")
    assert [picker.list.item(i).isHidden() for i in range(2)] == [False, True]
    picker.list.setCurrentRow(0)
    qtbot.keyClick(picker.list, Qt.Key.Key_Space)
    assert picker.selected == [ALICE, BOB]  # The hidden contact is still selected.

    qtbot.mouseClick(dialog.confirm_button, LEFT)
    view = window.workspace.group_chat
    assert view.name_label.text() == "Friends"
    assert view.details_label.text() == "1 member · You are the owner"
    assert view.obstacle_text.text() == group_messages.NOBODY
    assert not view.composer.isVisible()
    group_id = view.address.removeprefix("group:")
    assert {m.address for m in app.groups.invitations(group_id)} == {ALICE, BOB}


def test_too_many_members_cannot_be_selected(window, app, contacts):
    app.settings.update(max_group_members=2)
    window.add_group()
    dialog = dialog_of(window, GroupDialog)
    dialog.name_input.setText("Friends")
    dialog.picker.list.toggle(dialog.picker.list.item(0))
    assert dialog.confirm_button.isEnabled()
    dialog.picker.list.toggle(dialog.picker.list.item(1))
    assert not dialog.confirm_button.isEnabled()
    assert "Only 1" in dialog.picker.counter.text()


def test_without_contacts_the_dialog_explains_what_to_do(window):
    window.add_group()
    dialog = dialog_of(window, GroupDialog)
    assert dialog.picker.empty.text() == strings.NOBODY_TO_INVITE
    assert not dialog.picker.list.isVisible()


# --- Invitation -----------------------------------------------------------------------------------


def test_invitation_explains_what_joining_reveals(window, app, qtbot, contacts):
    receive(app, ALICE, GroupInvite(GROUP, INVITATION, "Hiking", 2))
    model = window.workspace.sidebar.conversations.conversation_model
    qtbot.waitUntil(lambda: model.row_of(conversation_of(GROUP)) == 0)
    text = model.data(model.index(0), Qt.ItemDataRole.AccessibleTextRole)
    assert text.startswith("Hiking. Invitation.")
    window.workspace.open_conversation(conversation_of(GROUP))
    view = window.workspace.group_chat
    assert view.invitation_text.text() == "Alice invited you to Hiking"
    assert not view.invitation_address.isVisible()
    assert "messaging address" in strings.JOINING_REVEALS
    assert not view.composer.isVisible() and not view.info_button.isVisible()

    qtbot.mouseClick(view.accept_button, LEFT)
    qtbot.waitUntil(lambda: not view.invitation.isVisible())
    assert app.groups.get(GROUP).state is GroupState.JOINING
    assert view.obstacle_text.text() == group_messages.JOINING


def test_declined_invitation_closes_the_conversation(window, app, qtbot, contacts):
    receive(app, EVE, GroupInvite(GROUP, INVITATION, "<b>Club</b>", 2))
    window.workspace.open_conversation(conversation_of(GROUP))
    view = window.workspace.group_chat
    # The address of somebody who is not a contact is shown completely, and nothing is HTML.
    assert view.invitation_address.isVisible() and view.invitation_address.text() == EVE
    assert "<b>Club</b>" in view.invitation_text.text()
    assert view.invitation_text.textFormat() is Qt.TextFormat.PlainText
    qtbot.mouseClick(view.decline_button, LEFT)
    qtbot.waitUntil(lambda: window.workspace.stack.currentIndex() == 0)
    assert app.groups.get(GROUP) is None


# --- Conversation ---------------------------------------------------------------------------------


def test_authors_are_named_and_cannot_pretend(window, app, qtbot, foreign_group):
    receive(app, ALICE, GroupMessage(GROUP, "01" * 16, 2), "one\ntwo", "m1")
    receive(app, EVE, GroupMessage(GROUP, "02" * 16, 2), "I am Alice", "m2")
    view = window.workspace.group_chat
    qtbot.waitUntil(lambda: len(view.history.messages) == 2)
    first, second = (view.history.bubble(m.id) for m in view.history.messages)
    assert first.sender.text() == "Alice"  # The name in the contacts, not "Al".
    assert second.sender.text() == "Alice (eeeeee…eeee)"
    assert first.text.toPlainText() == "one\ntwo"
    assert not first.info.isVisible()
    assert view.details_label.text() == "3 members · Owner: Alice"
    model = window.workspace.sidebar.conversations.conversation_model
    qtbot.waitUntil(lambda: "I am Alice" in model.data(model.index(0), AccessibleText))
    assert "3 members" in model.data(model.index(0), AccessibleText)


def test_renamed_contact_is_renamed_in_the_group(window, app, qtbot, foreign_group):
    receive(app, ALICE, GroupMessage(GROUP, "01" * 16, 2), "hello", "m1")
    view = window.workspace.group_chat
    qtbot.waitUntil(lambda: len(view.history.messages) == 1)
    app.contacts.rename(ALICE, "Alice Example")
    bubble = view.history.bubble(view.history.messages[0].id)
    qtbot.waitUntil(lambda: bubble.sender.text() == "Alice Example")


def test_drafts_of_groups_and_contacts_stay_apart(window, own_group):
    workspace = window.workspace
    workspace.group_chat.composer.set_text("for the group")
    workspace.open_conversation(ALICE)
    assert workspace.view is workspace.chat and workspace.chat.composer.text() == ""
    workspace.chat.composer.set_text("for Alice")
    workspace.open_conversation(conversation_of(own_group))
    assert workspace.group_chat.composer.text() == "for the group"
    workspace.open_conversation(ALICE)
    assert workspace.chat.composer.text() == "for Alice"


def send(window, app, qtbot, text="hello"):
    view = window.workspace.group_chat
    view.composer.submitted.emit(text)
    qtbot.waitUntil(lambda: len(app.transport.submissions) >= 2)
    qtbot.waitUntil(lambda: bool(view.history.messages))
    return view.history.bubble(view.history.messages[-1].id)


def group_submissions(app):
    return {
        s.address: s
        for s in app.transport.submissions
        if s.extension and isinstance(s.event, GroupMessage)
    }


def test_state_of_every_recipient_is_shown(window, app, qtbot, own_group):
    bubble = send(window, app, qtbot)
    assert "Delivered 0/2" in bubble.meta.text()
    qtbot.waitUntil(lambda: set(group_submissions(app)) == {ALICE, BOB})
    sent = group_submissions(app)
    sent[ALICE].report(DeliveryOutcome.DELIVERED)
    qtbot.waitUntil(lambda: "Delivered 1/2" in bubble.meta.text())
    assert not bubble.retry.isVisible()  # Bob's copy is still on its way.

    qtbot.mouseClick(bubble.info, LEFT)
    dialog = window.workspace.group_chat.message_dialog
    people = dialog.recipients
    assert [people.item(i).text() for i in range(2)] == ["Alice", "Bob"]
    sent[BOB].report(DeliveryOutcome.NOT_SENT)
    qtbot.waitUntil(dialog.retry_button.isVisible)  # The open dialog follows the changes.
    app.transport.submissions.clear()
    qtbot.mouseClick(dialog.retry_button, LEFT)
    qtbot.waitUntil(lambda: list(group_submissions(app)) == [BOB])
    group_submissions(app)[BOB].report(DeliveryOutcome.DELIVERED)
    qtbot.waitUntil(lambda: "Delivered 2/2" in bubble.meta.text())
    assert "Read" not in bubble.meta.text()

    logical = bubble.message.logical_id
    receive(app, ALICE, GroupReadReceipt(own_group, (logical,)))
    qtbot.waitUntil(lambda: "Delivered 2/2 · Read 1/2" in bubble.meta.text())
    assert "Read" in people.item(0).data(Qt.ItemDataRole.UserRole + 20)
    assert "Delivered" in people.item(1).data(Qt.ItemDataRole.UserRole + 20)


def test_visible_group_message_is_reported_as_seen(window, app, qtbot, foreign_group, monkeypatch):
    seen = []
    monkeypatch.setattr(app.receipts, "messages_seen", seen.extend)
    receive(app, ALICE, GroupMessage(GROUP, "01" * 16, 2), "hello", "m1")
    qtbot.waitUntil(lambda: len(seen) == 1)
    window.workspace.open_conversation(BOB)
    receive(app, ALICE, GroupMessage(GROUP, "02" * 16, 2), "not visible", "m2")
    qtbot.wait(700)
    assert len(seen) == 1
    unread = {c.peer_address: c.unread_count for c in app.messaging.conversations()}
    assert unread[conversation_of(GROUP)] == 1


def test_input_is_replaced_while_the_members_are_uncertain(window, app, qtbot, foreign_group):
    view = window.workspace.group_chat
    assert view.composer.isVisible() and not view.obstacle.isVisible()
    receive(app, ALICE, GroupMessage(GROUP, "01" * 16, 3), "somebody was removed", "m1")
    qtbot.waitUntil(view.obstacle.isVisible)
    assert not view.composer.isVisible()
    assert view.obstacle_text.text() == group_messages.UNCERTAIN


# --- Management -----------------------------------------------------------------------------------


def rows(people):
    return [people.item(i).text() for i in range(people.count())]


def test_owner_manages_the_group(window, app, qtbot, own_group):
    app.contacts.add("Eve", EVE)
    view = window.workspace.group_chat
    qtbot.mouseClick(view.info_button, LEFT)
    dialog = view.info_dialog
    assert rows(dialog.members) == ["Me (you)", "Alice", "Bob"]
    assert not dialog.invitations.isVisible() and not dialog.remove_button.isEnabled()

    qtbot.mouseClick(dialog.rename_button, LEFT)
    rename = dialog_of(window, NameDialog)
    rename.name_input.setText("Best friends")
    qtbot.mouseClick(rename.confirm_button, LEFT)
    qtbot.waitUntil(lambda: dialog.heading.text() == "Best friends")
    assert view.name_label.text() == "Best friends"

    qtbot.mouseClick(dialog.invite_button, LEFT)
    invite = dialog_of(window, GroupDialog)
    assert rows(invite.picker.list) == ["Eve"]  # The others are members already.
    invite.picker.list.toggle(invite.picker.list.item(0))
    qtbot.mouseClick(invite.confirm_button, LEFT)
    qtbot.waitUntil(lambda: rows(dialog.invitations) == ["Eve"])

    dialog.members.setCurrentRow(0)
    assert not dialog.remove_button.isEnabled()  # The owner cannot be removed.
    dialog.members.setCurrentRow(2)
    qtbot.mouseClick(dialog.remove_button, LEFT)
    qtbot.mouseClick(dialog_of(window, ConfirmDialog).confirm_button, LEFT)
    qtbot.waitUntil(lambda: rows(dialog.members) == ["Me (you)", "Alice"])

    qtbot.mouseClick(dialog.end_button, LEFT)
    qtbot.mouseClick(dialog_of(window, ConfirmDialog).confirm_button, LEFT)
    qtbot.waitUntil(lambda: view.obstacle_text.text() == group_messages.CLOSED)
    assert not dialog.end_button.isVisible() and not dialog.invite_button.isVisible()
    dialog.accept()


def test_long_names_do_not_make_the_dialog_too_low(window, app, qtbot, own_group):
    app.contacts.add("Eve", EVE)
    app.groups.invite(own_group, [EVE])
    app.groups.rename(own_group, "A name that needs two lines in this dialog, up to 64 characters")
    view = window.workspace.group_chat
    qtbot.mouseClick(view.info_button, LEFT)
    dialog = view.info_dialog
    assert dialog.heading.height() > 40
    assert dialog.members.geometry().bottom() < dialog.invitations_caption.geometry().top()
    assert dialog.members.height() >= 3 * 46


def test_member_can_only_leave(window, app, qtbot, foreign_group):
    view = window.workspace.group_chat
    qtbot.mouseClick(view.info_button, LEFT)
    dialog = view.info_dialog
    for button in (dialog.invite_button, dialog.rename_button, dialog.remove_button):
        assert not button.isVisible()
    assert dialog.end_button.text() == strings.LEAVE_GROUP
    qtbot.mouseClick(dialog.end_button, LEFT)
    qtbot.mouseClick(dialog_of(window, ConfirmDialog).confirm_button, LEFT)
    qtbot.waitUntil(lambda: view.obstacle_text.text() == group_messages.LEFT)
    dialog.accept()

    qtbot.waitUntil(view.delete_button.isVisible)
    qtbot.mouseClick(view.delete_button, LEFT)
    qtbot.mouseClick(dialog_of(window, ConfirmDialog).confirm_button, LEFT)
    qtbot.waitUntil(lambda: window.workspace.stack.currentIndex() == 0)
    assert app.groups.get(GROUP) is None


def test_invitation_calls_the_user_only_from_the_background(window, app, qtbot, monkeypatch):
    calls = []
    monkeypatch.setattr(QApplication, "alert", lambda *_: calls.append(1))
    app.contacts.add("Alice", ALICE)
    receive(app, ALICE, GroupInvite(GROUP, INVITATION, "Hiking", 2))
    qtbot.wait(100)
    assert calls == []
    monkeypatch.setattr(window, "isActiveWindow", lambda: False)
    receive(app, ALICE, GroupInvite("0c" * 16, INVITATION, "Second", 2))
    qtbot.waitUntil(lambda: calls == [1])
    # A blocked user cannot do that.
    app.contacts.block(EVE)
    receive(app, EVE, GroupInvite("0d" * 16, INVITATION, "Third", 2))
    qtbot.wait(100)
    assert calls == [1]
