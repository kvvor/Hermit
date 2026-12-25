"""Dialogs for groups: create, invite, manage, and the deliveries of one message."""

from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QWidget,
)

from hermit.core.contact_service import ContactService
from hermit.core.errors import HermitError
from hermit.core.group_messages import GroupMessages
from hermit.core.group_service import GroupService
from hermit.models.contact import Contact
from hermit.models.group import GroupState, MemberRole, MemberState
from hermit.models.message import DeliveryStatus, Message
from hermit.ui import icons, strings
from hermit.ui.components.contact_picker import ContactPicker
from hermit.ui.components.forms import caption
from hermit.ui.components.two_line_delegate import DETAIL_ROLE, TwoLineDelegate
from hermit.ui.components.widgets import label, push_button, set_tooltip
from hermit.ui.dialogs import BaseDialog, ConfirmDialog, show_error
from hermit.ui.formatting import date_and_time
from hermit.ui.message_status import status_of_recipient
from hermit.utils.validation import MAX_NAME_LENGTH, short_address

_ADDRESS = Qt.ItemDataRole.UserRole
_ROW = 46
_VISIBLE_ROWS = 5


class GroupDialog(BaseDialog):
    """Creates a group, or invites more users to one if ``ask_name`` is false.

    ``save`` gets the name and the selected addresses. If it raises a :class:`HermitError`, the
    message is shown and the dialog stays open. ``saved`` carries the result of ``save``.
    """

    saved = Signal(object)

    def __init__(
        self,
        parent: QWidget | None,
        contacts: Sequence[Contact],
        limit: int,
        save: Callable[[str, list[str]], object],
        *,
        title: str = strings.NEW_GROUP,
        confirm: str = strings.CREATE_GROUP,
        ask_name: bool = True,
    ) -> None:
        super().__init__(parent, title, 440)
        self._save = save
        self.name_input = QLineEdit(placeholderText=strings.GROUP_NAME_HINT)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.name_input.setAccessibleName(strings.GROUP_NAME)
        self.name_input.textChanged.connect(self._on_edited)
        self._asks_name = ask_name
        if ask_name:
            self.body.addWidget(caption(strings.GROUP_NAME, self.name_input))
            self.body.addWidget(self.name_input)
            self.body.addSpacing(6)
        self.picker = ContactPicker(contacts, limit)
        self.body.addWidget(caption(strings.MEMBERS, self.picker.search))
        self.body.addWidget(self.picker)
        self.body.addSpacing(6)
        self.body.addWidget(label(strings.INVITATION_NOTE, "small", wrap=True))
        self.error = label(role="error", wrap=True)
        self.error.hide()
        self.body.addWidget(self.error)
        button = push_button(confirm, "primary")
        button.clicked.connect(self._submit)
        self.add_buttons(button)
        self.picker.changed.connect(self._on_edited)
        self._on_edited()
        (self.name_input if ask_name else self.picker.search).setFocus()

    def _on_edited(self) -> None:
        self.error.hide()
        has_name = bool(self.name_input.text().strip()) or not self._asks_name
        self.confirm_button.setEnabled(
            has_name and bool(self.picker.selected) and not self.picker.is_too_many
        )

    def _submit(self) -> None:
        try:
            result = self._save(self.name_input.text(), self.picker.selected)
        except HermitError as exc:
            self.error.setText(exc.user_message)
            self.error.show()
            return
        self.saved.emit(result)
        self.accept()


class NameDialog(BaseDialog):
    """Changes the name of a group."""

    def __init__(self, parent: QWidget | None, name: str, save: Callable[[str], object]) -> None:
        super().__init__(parent, strings.RENAME_GROUP)
        self._save = save
        self.name_input = QLineEdit(name)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.name_input.setAccessibleName(strings.GROUP_NAME)
        self.name_input.textChanged.connect(self._on_edited)
        self.name_input.returnPressed.connect(self._submit)
        self.error = label(role="error", wrap=True)
        self.error.hide()
        self.body.addWidget(caption(strings.GROUP_NAME, self.name_input))
        self.body.addWidget(self.name_input)
        self.body.addWidget(self.error)
        button = push_button(strings.SAVE, "primary")
        button.clicked.connect(self._submit)
        self.add_buttons(button)
        self.name_input.selectAll()
        self.name_input.setFocus()

    def _on_edited(self) -> None:
        self.error.hide()
        self.confirm_button.setEnabled(bool(self.name_input.text().strip()))

    def _submit(self) -> None:
        if not self.confirm_button.isEnabled():
            return
        try:
            self._save(self.name_input.text())
        except HermitError as exc:
            self.error.setText(exc.user_message)
            self.error.show()
            return
        self.accept()


class _People(QListWidget):
    """A list that is only as high as necessary."""

    def __init__(self, name: str, *, selectable: bool = True) -> None:
        super().__init__()
        self.setItemDelegate(TwoLineDelegate(self))
        self.setAccessibleName(name)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        if not selectable:
            self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)

    def add(self, name: str, detail: str, address: str) -> QListWidgetItem:
        item = QListWidgetItem(name)
        item.setData(DETAIL_ROLE, detail)
        item.setData(_ADDRESS, address)
        item.setToolTip("")
        self.addItem(item)
        return item

    def fit(self) -> None:
        self.setFixedHeight(max(1, min(self.count(), _VISIBLE_ROWS)) * _ROW + 2)

    @property
    def selected(self) -> str | None:
        items = self.selectedItems()
        return items[0].data(_ADDRESS) if items else None

    def select(self, address: str | None) -> None:
        for row in range(self.count()):
            if self.item(row).data(_ADDRESS) == address:
                self.setCurrentRow(row)


class GroupInfoDialog(BaseDialog):
    """Members and invitations. The owner can change them, a member can leave."""

    def __init__(
        self,
        parent: QWidget | None,
        groups: GroupService,
        contacts: ContactService,
        group_id: str,
    ) -> None:
        super().__init__(parent, strings.GROUP, 460)
        self._groups = groups
        self._contacts = contacts
        self._group_id = group_id
        self.summary = label(role="secondary", wrap=True)
        self.body.addWidget(self.summary)
        self.body.addSpacing(8)
        self.members_caption = label(role="field")
        self.members = _People(strings.MEMBERS)
        self.members.itemSelectionChanged.connect(self._on_selected)
        self.body.addWidget(self.members_caption)
        self.body.addWidget(self.members)
        self.invitations_caption = label(strings.INVITATIONS, "field")
        self.invitations = _People(strings.INVITATIONS)
        self.invitations.itemSelectionChanged.connect(self._on_selected)
        self.body.addWidget(self.invitations_caption)
        self.body.addWidget(self.invitations)

        self.invite_button = push_button(strings.INVITE, icon="plus")
        self.invite_button.clicked.connect(self._invite)
        self.rename_button = push_button(strings.RENAME)
        self.rename_button.clicked.connect(self._rename)
        self.remove_button = push_button(strings.REMOVE)
        self.remove_button.clicked.connect(self._remove)
        changes = QHBoxLayout()
        changes.setSpacing(8)
        for button in (self.invite_button, self.rename_button, self.remove_button):
            changes.addWidget(button)
        changes.addStretch(1)
        self.body.addSpacing(6)
        self.body.addLayout(changes)

        self.end_button = push_button("", "danger")
        self.end_button.clicked.connect(self._end)
        self.done_button = push_button(strings.DONE, "primary")
        self.done_button.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addWidget(self.end_button)
        bottom.addStretch(1)
        bottom.addWidget(self.done_button)
        self.body.addSpacing(12)
        self.body.addLayout(bottom)
        self.done_button.setFocus()
        self.refresh()

    def refresh(self) -> None:
        group = self._groups.get(self._group_id)
        if group is None:
            self.reject()
            return
        is_owner = self._groups.is_owner(group)
        is_open = group.state is GroupState.ACTIVE
        names = self._groups.names(group.id)
        self.setWindowTitle(group.name)
        self.heading.setText(group.name)
        self.summary.setText(strings.group_summary(group, names, is_owner=is_owner))

        self._selected = self.members.selected or self.invitations.selected
        members = self._groups.members(group.id)
        self.members_caption.setText(strings.MEMBERS_COUNT.format(count=len(members)))
        self.members.clear()
        for member in members:
            is_self = self._groups.is_own_address(member.address)
            role = strings.OWNER if member.role is MemberRole.OWNER else strings.MEMBER
            detail = f"{role} · {short_address(member.address)}"
            item = self.members.add(
                strings.THIS_IS_YOU.format(name=names[member.address]) if is_self
                else names[member.address], detail, member.address,
            )  # fmt: skip
            item.setToolTip(member.address)
        self.members.fit()
        self.members.setVisible(bool(members))
        self.members_caption.setVisible(bool(members))

        invited = self._groups.invitations(group.id) if is_owner and is_open else []
        self.invitations.clear()
        for member in invited:
            detail = strings.INVITATION_STATES[member.state]
            waits = member.state is MemberState.INVITED
            if waits and not self._groups.is_invitation_delivered(member):
                detail = strings.INVITATION_NOT_DELIVERED
            self.invitations.add(names[member.address], detail, member.address)
        self.invitations.fit()
        self.invitations.setVisible(bool(invited))
        self.invitations_caption.setVisible(bool(invited))
        self.members.select(self._selected)
        self.invitations.select(self._selected)

        for button in (self.invite_button, self.rename_button, self.remove_button):
            button.setVisible(is_owner and is_open)
        free = self._groups.free_places(group.id)
        self.invite_button.setEnabled(free > 0)
        set_tooltip(self.invite_button, "" if free else strings.GROUP_IS_FULL)
        self.end_button.setText(strings.CLOSE_GROUP if is_owner else strings.LEAVE_GROUP)
        self.end_button.setVisible(is_open or group.state is GroupState.JOINING)
        self._on_selected()
        if self.isVisible():
            self.fit_height()

    def _on_selected(self) -> None:
        """Only one of the two lists has a selection."""
        source = self.sender()
        if source is self.members and self.members.selected:
            self.invitations.clearSelection()
        elif source is self.invitations and self.invitations.selected:
            self.members.clearSelection()
        member = self.members.selected
        self.remove_button.setEnabled(
            bool(self.invitations.selected)
            or (member is not None and not self._groups.is_own_address(member))
        )

    # --- Actions ----------------------------------------------------------------------------------

    def _invite(self) -> None:
        possible = set(self._groups.can_be_invited(self._group_id))
        contacts = [c for c in self._contacts.accepted() if c.lxmf_address in possible]
        GroupDialog(
            self,
            contacts,
            self._groups.free_places(self._group_id),
            lambda _name, addresses: self._groups.invite(self._group_id, addresses),
            title=strings.INVITE_CONTACTS,
            confirm=strings.SEND_INVITATIONS,
            ask_name=False,
        ).open()

    def _rename(self) -> None:
        NameDialog(
            self, self.heading.text(), lambda name: self._groups.rename(self._group_id, name)
        ).open()

    def _remove(self) -> None:
        address = self.members.selected
        if address is None:
            invited = self.invitations.selected
            if invited is not None:
                self._attempt(lambda: self._groups.remove_member(self._group_id, invited))
            return
        name = self._groups.names(self._group_id)[address]
        self._confirm(
            strings.REMOVE_MEMBER_TITLE.format(name=name),
            strings.REMOVE_MEMBER_TEXT,
            strings.REMOVE,
            lambda: self._groups.remove_member(self._group_id, address),
        )

    def _end(self) -> None:
        group = self._groups.get(self._group_id)
        if group is None:
            return
        if self._groups.is_owner(group):
            title, text = strings.CLOSE_GROUP_TITLE, strings.CLOSE_GROUP_TEXT
            button, action = strings.CLOSE_GROUP, self._groups.close
        else:
            title, text = strings.LEAVE_GROUP_TITLE, strings.LEAVE_GROUP_TEXT
            button, action = strings.LEAVE_GROUP, self._groups.leave

        def end() -> None:
            # Not ``action(self._group_id)``: the dialog may already be gone then.
            action(group.id)

        self._confirm(title.format(name=group.name), text, button, end)

    def _confirm(self, title: str, text: str, button: str, action: Callable[[], object]) -> None:
        dialog = ConfirmDialog(self, title, text, button)
        dialog.confirmed.connect(lambda _: self._attempt(action))
        dialog.open()

    def _attempt(self, action: Callable[[], object]) -> None:
        try:
            action()
        except HermitError as exc:
            show_error(self, "Hermit", exc.user_message)


class MessageInfoDialog(BaseDialog):
    """The state of an own group message for every recipient."""

    retry_requested = Signal(object)

    def __init__(self, parent: QWidget | None, messages: GroupMessages, message: Message) -> None:
        super().__init__(parent, strings.MESSAGE_INFO, 440)
        self._messages = messages
        self.message = message
        self.summary = label(role="secondary", wrap=True)
        self.recipients = _People(strings.RECIPIENTS, selectable=False)
        self.retry_button = push_button(strings.RETRY_FAILED)
        self.retry_button.clicked.connect(lambda: self.retry_requested.emit(self.message))
        self.done_button = push_button(strings.DONE, "primary")
        self.done_button.clicked.connect(self.accept)
        self.body.addWidget(self.summary)
        self.body.addSpacing(6)
        self.body.addWidget(self.recipients)
        self.body.addSpacing(4)
        self.body.addWidget(label(strings.MISSING_RECEIPT_NOTE, "small", wrap=True))
        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        bottom.addStretch(1)
        bottom.addWidget(self.retry_button)
        bottom.addWidget(self.done_button)
        self.body.addSpacing(12)
        self.body.addLayout(bottom)
        self.done_button.setFocus()
        self.update_message(message)

    def update_message(self, message: Message) -> None:
        self.message = message
        progress = message.progress
        assert progress is not None
        self.summary.setText(
            strings.MESSAGE_SUMMARY.format(
                time=date_and_time(message.created_at), progress=strings.progress_text(progress)
            )
        )
        self.recipients.clear()
        for recipient in self._messages.recipients(message.id):
            status = status_of_recipient(recipient)
            item = self.recipients.add(recipient.display_name, status.text, recipient.address)
            item.setIcon(icons.icon(status.icon, 16, status.tint))
            item.setToolTip(status.tooltip)
        self.recipients.fit()
        status = message.delivery_status
        self.retry_button.setVisible(status in (DeliveryStatus.FAILED, DeliveryStatus.UNKNOWN))
        if self.isVisible():
            self.fit_height()
