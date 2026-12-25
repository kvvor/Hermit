"""The conversation of a group."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from hermit.core.contact_service import ContactService
from hermit.core.group_messages import GroupMessages
from hermit.core.group_service import GroupService
from hermit.core.messaging_service import MessagingService
from hermit.core.receipts import ReceiptService
from hermit.models.group import Group, GroupState, group_id_of
from hermit.models.message import Message
from hermit.ui import strings
from hermit.ui.components.widgets import (
    Avatar,
    ElidedLabel,
    icon_button,
    label,
    line,
    push_button,
)
from hermit.ui.conversation_view import ConversationView
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.group_dialogs import GroupInfoDialog, MessageInfoDialog

_ENDED = (GroupState.LEFT, GroupState.REMOVED, GroupState.CLOSED)


class GroupView(ConversationView):
    def __init__(
        self,
        groups: GroupService,
        group_messages: GroupMessages,
        contacts: ContactService,
        messaging: MessagingService,
        receipts: ReceiptService,
    ) -> None:
        super().__init__(messaging, receipts)
        self._groups = groups
        self._group_messages = group_messages
        self._contacts = contacts
        self._group: Group | None = None
        self.info_dialog: GroupInfoDialog | None = None
        self.message_dialog: MessageInfoDialog | None = None
        self.history.info_requested.connect(self._show_message_info)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        layout.addWidget(line())
        layout.addWidget(self._build_invitation())
        layout.addWidget(self.history, 1)
        layout.addWidget(self._build_obstacle())
        layout.addWidget(self.composer)

    def _build_header(self) -> QWidget:
        self._avatar = Avatar(38, is_group=True)
        self.name_label = ElidedLabel(role="contact")
        self.details_label = ElidedLabel(role="small")
        self.info_button = icon_button("users", strings.GROUP_INFO)
        self.info_button.clicked.connect(self._show_info)
        self.delete_button = icon_button("trash", strings.DELETE_CONVERSATION)
        self.delete_button.clicked.connect(self._delete)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addStretch(1)
        texts.addWidget(self.name_label)
        texts.addWidget(self.details_label)
        texts.addStretch(1)
        header = QWidget()
        header.setFixedHeight(64)
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 0, 12, 0)
        row.setSpacing(12)
        row.addWidget(self._avatar)
        row.addLayout(texts, 1)
        row.addWidget(self.info_button)
        row.addWidget(self.delete_button)
        return header

    def _build_invitation(self) -> QWidget:
        """Shown until the user has answered."""
        self.invitation_text = label(wrap=True)
        self.invitation_address = label(role="mono", selectable=True)
        self.accept_button = push_button(strings.ACCEPT, "primary")
        self.accept_button.clicked.connect(self._accept)
        self.decline_button = push_button(strings.DECLINE)
        self.decline_button.clicked.connect(self._decline)
        card = QFrame(objectName="banner")
        body = QVBoxLayout(card)
        body.setContentsMargins(16, 14, 16, 14)
        body.setSpacing(6)
        body.addWidget(self.invitation_text)
        body.addWidget(self.invitation_address)
        body.addWidget(label(strings.JOINING_REVEALS, "secondary", wrap=True))
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        buttons.addWidget(self.decline_button)
        buttons.addWidget(self.accept_button)
        body.addSpacing(4)
        body.addLayout(buttons)
        self.invitation = QWidget()
        layout = QVBoxLayout(self.invitation)
        layout.setContentsMargins(20, 12, 20, 0)
        layout.addWidget(card)
        return self.invitation

    def _build_obstacle(self) -> QWidget:
        """Takes the place of the input while nothing can be sent."""
        self.obstacle_text = label(role="secondary", wrap=True)
        self.obstacle_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.obstacle = QWidget()
        layout = QVBoxLayout(self.obstacle)
        layout.setContentsMargins(40, 12, 40, 20)
        layout.addWidget(self.obstacle_text)
        return self.obstacle

    # --- Called by the main window ----------------------------------------------------------------

    def refresh(self) -> None:
        group_id = group_id_of(self._address) if self._address is not None else None
        if group_id is None:
            return
        previous = self._group
        self._group = group = self._groups.get(group_id)
        if group is None:
            self._close()
            return
        names = self._groups.names(group_id)
        is_owner = self._groups.is_owner(group)
        is_invited = group.state is GroupState.INVITED
        self._avatar.set_name(group.name)
        self.name_label.setText(group.name)
        self.details_label.setText(strings.group_summary(group, names, is_owner=is_owner))
        self.history.set_names(names)
        self.invitation.setVisible(is_invited)
        self.invitation_text.setText(
            strings.INVITED_YOU.format(name=names[group.owner_address], group=group.name)
        )
        self.invitation_address.setText(group.owner_address)
        self.invitation_address.setVisible(not self._contacts.is_accepted(group.owner_address))
        obstacle = self._group_messages.obstacle(group_id)
        self.obstacle_text.setText(obstacle or "")
        self.obstacle.setVisible(obstacle is not None and not is_invited)
        self.composer.setVisible(obstacle is None)
        self.info_button.setVisible(not is_invited)
        self.delete_button.setVisible(group.state in _ENDED)
        if self.info_dialog is not None:
            self.info_dialog.refresh()
        if previous is None or previous.state is not group.state:
            self.history.settle()

    def group_changed(self, group_id: str) -> None:
        if self._address is not None and group_id_of(self._address) == group_id:
            self.refresh()

    def message_updated(self, message: Message) -> None:
        super().message_updated(message)
        dialog = self.message_dialog
        if dialog is not None and dialog.message.id == message.id:
            dialog.update_message(message)

    # --- User actions -----------------------------------------------------------------------------

    def _submit(self, address: str, text: str) -> None:
        group_id = group_id_of(address)
        assert group_id is not None
        self._group_messages.send(group_id, text)

    def _retry(self, message: Message) -> None:
        """All Hermit programs recognise a repetition, so there is nothing to ask."""
        self._attempt(lambda: self._group_messages.retry(message.id))

    def _counts_as_seen(self) -> bool:
        return self._group is not None and self._group.state is GroupState.ACTIVE

    def _accept(self) -> None:
        group = self._group
        if group is not None:
            self._attempt(lambda: self._groups.accept(group.id))

    def _decline(self) -> None:
        group = self._group
        if group is not None:
            self._attempt(lambda: self._groups.decline(group.id))

    def _delete(self) -> None:
        group = self._group
        assert group is not None
        dialog = ConfirmDialog(
            self.window(),
            strings.DELETE_CONVERSATION_TITLE,
            strings.DELETE_CONVERSATION_TEXT,
            strings.DELETE,
        )
        dialog.confirmed.connect(lambda _: self._attempt(lambda: self._groups.forget(group.id)))
        dialog.open()

    def _show_info(self) -> None:
        assert self._group is not None
        self.info_dialog = GroupInfoDialog(
            self.window(), self._groups, self._contacts, self._group.id
        )
        self.info_dialog.finished.connect(self._on_info_closed)
        self.info_dialog.open()

    def _on_info_closed(self) -> None:
        self.info_dialog = None

    def _show_message_info(self, message: Message) -> None:
        self.message_dialog = MessageInfoDialog(self.window(), self._group_messages, message)
        self.message_dialog.retry_requested.connect(self._retry)
        self.message_dialog.finished.connect(self._on_message_info_closed)
        self.message_dialog.open()

    def _on_message_info_closed(self) -> None:
        self.message_dialog = None

    def _forget(self) -> None:
        super()._forget()
        self._group = None
