"""The conversation with one other user."""

from PySide6.QtCore import QTimer
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from hermit.core.contact_service import ContactService
from hermit.core.messaging_service import MessagingService
from hermit.core.receipts import ReceiptService
from hermit.models.contact import Contact, ContactState
from hermit.models.message import DeliveryStatus, Message
from hermit.ui import strings
from hermit.ui.components.widgets import (
    Avatar,
    CopyAddressButton,
    ElidedLabel,
    icon_button,
    label,
    line,
    push_button,
    set_tooltip,
)
from hermit.ui.conversation_view import ConversationView
from hermit.ui.dialogs import ConfirmDialog, ContactDialog
from hermit.utils.validation import short_address

_ROUTE_REFRESH_MS = 3000


class ChatView(ConversationView):
    def __init__(
        self, contacts: ContactService, messaging: MessagingService, receipts: ReceiptService
    ) -> None:
        super().__init__(messaging, receipts)
        self._contacts = contacts
        self._contact: Contact | None = None
        #: Somebody without a contact or messages to whom the user wants to write.
        self._new_address: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        layout.addWidget(line())
        layout.addWidget(self._build_banner())
        layout.addWidget(self.history, 1)
        layout.addWidget(self.composer)

        self._route_timer = QTimer(self, interval=_ROUTE_REFRESH_MS)
        self._route_timer.timeout.connect(self.refresh_route)

    def _build_header(self) -> QWidget:
        self._avatar = Avatar(38)
        self.name_label = ElidedLabel(role="contact")
        self.address_label = label(role="mono", selectable=True)
        self.route_label = ElidedLabel(role="small")
        self.copy_button = CopyAddressButton(variant="quiet")
        self.edit_button = icon_button("edit", strings.EDIT_CONTACT)
        self.edit_button.clicked.connect(self._edit)
        self.block_button = icon_button("block", strings.BLOCK)
        self.block_button.clicked.connect(self._block)
        self.delete_button = icon_button("trash", strings.DELETE_CONTACT)
        self.delete_button.clicked.connect(self._delete)

        details = QHBoxLayout()
        details.setSpacing(8)
        details.addWidget(self.address_label)
        details.addWidget(self.route_label, 1)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addStretch(1)
        texts.addWidget(self.name_label)
        texts.addLayout(details)
        texts.addStretch(1)
        header = QWidget()
        header.setFixedHeight(64)
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 0, 12, 0)
        row.setSpacing(12)
        row.addWidget(self._avatar)
        row.addLayout(texts, 1)
        row.addWidget(self.copy_button)
        row.addWidget(self.edit_button)
        row.addWidget(self.block_button)
        row.addWidget(self.delete_button)
        return header

    def _build_banner(self) -> QWidget:
        """Shown for senders that are not contacts. Replaces the message input."""
        self.banner_text = label(wrap=True)
        self.banner_claim = label(role="small", wrap=True)
        self.banner_address = label(role="mono", selectable=True)
        self.accept_button = push_button(strings.ACCEPT, "primary")
        self.accept_button.clicked.connect(self._accept)
        self.ignore_button = push_button(strings.IGNORE)
        self.ignore_button.clicked.connect(self._ignore)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(self.banner_text)
        texts.addWidget(self.banner_claim)
        texts.addWidget(self.banner_address)
        card = QFrame(objectName="banner")
        row = QHBoxLayout(card)
        row.setContentsMargins(16, 12, 12, 12)
        row.setSpacing(8)
        row.addLayout(texts, 1)
        row.addWidget(self.ignore_button)
        row.addWidget(self.accept_button)
        self.banner = QWidget()
        layout = QVBoxLayout(self.banner)
        layout.setContentsMargins(20, 12, 20, 0)
        layout.addWidget(card)
        return self.banner

    # --- Called by the main window ------------------------------------------------------------

    def open_new(self, address: str) -> None:
        """Open a conversation, even if there was none. Nothing is saved before it is used."""
        self._new_address = address
        super().open(address)

    def open(self, address: str) -> None:
        self._new_address = None
        super().open(address)

    def refresh(self) -> None:
        address = self._address
        if address is None:
            return
        previous = self._contact
        self._contact = self._contacts.get(address)
        state = self._contact.state if self._contact else None
        is_new = self._contact is None and not self._messaging.history(address, 1)
        if self._contacts.is_blocked(address) or (is_new and address != self._new_address):
            self._close()
            return
        name = self._contact.display_name if self._contact else short_address(address)
        accepted = state is ContactState.ACCEPTED
        self._avatar.set_name(name)
        self.name_label.setText(name)
        self.address_label.setText(short_address(address))
        set_tooltip(self.address_label, address)
        self.banner_address.setText(address)
        self.copy_button.address = address
        action = strings.DELETE_CONTACT if accepted else strings.DELETE_CONVERSATION
        self.delete_button.setAccessibleName(action)
        set_tooltip(self.delete_button, action)
        self.edit_button.setVisible(accepted)
        self.delete_button.setVisible(not is_new)
        self.composer.setVisible(accepted or is_new)
        self.history.set_peer_name(name)
        self._names_changed()
        self.banner.setVisible(not accepted)
        is_request = state is ContactState.REQUEST
        note = strings.NEW_CONVERSATION_NOTE if is_new else strings.NOT_A_CONTACT
        self.banner_text.setText(strings.REQUEST_INTRO if is_request else note)
        self.accept_button.setText(strings.ACCEPT if is_request else strings.ADD_TO_CONTACTS)
        self.ignore_button.setVisible(is_request)
        self.refresh_route()
        if previous is None or previous.state is not state:
            self.history.settle()  # The messages of an accepted request can now count as seen.

    def refresh_route(self) -> None:
        if self._address is None:
            return
        self.history.set_receipts_unavailable(self._receipts.are_unavailable(self._address))
        route = self._messaging.route_info(self._address)
        self.route_label.setText(strings.route_text(route.identity_known, route.hops))
        is_accepted = self._contact is not None and self._contact.state is ContactState.ACCEPTED
        claim = None if is_accepted else route.claimed_name
        self.banner_claim.setText(strings.REQUEST_CLAIM.format(name=claim) if claim else "")
        self.banner_claim.setVisible(bool(claim))

    def message_updated(self, message: Message) -> None:
        super().message_updated(message)
        if message.peer_address == self._address:
            self.refresh_route()  # Sending often discovers the route.

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._route_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._route_timer.stop()

    # --- User actions ---------------------------------------------------------------------------

    def _submit(self, address: str, text: str, reply_to: int | None) -> None:
        if self._contact is None and address == self._new_address:
            self._messaging.send_first(address, text)
        else:
            self._messaging.send(address, text, reply_to)

    def _counts_as_seen(self) -> bool:
        """The messages of a request do not."""
        return self._contact is not None and self._contact.state is ContactState.ACCEPTED

    def _retry(self, message: Message) -> None:
        if message.delivery_status is not DeliveryStatus.UNKNOWN:
            self._attempt(lambda: self._messaging.retry(message.id))
            return
        dialog = ConfirmDialog(
            self.window(),
            strings.RETRY_UNKNOWN_TITLE,
            strings.RETRY_UNKNOWN_TEXT,
            strings.SEND_AGAIN,
            dangerous=False,
        )
        dialog.confirmed.connect(lambda _: self._attempt(lambda: self._messaging.retry(message.id)))
        dialog.open()

    def _edit(self) -> None:
        contact = self._contact
        if contact is None:
            return
        ContactDialog(
            self.window(),
            lambda name, _: self._contacts.rename(contact.lxmf_address, name),
            title=strings.EDIT_CONTACT,
            confirm=strings.SAVE,
            name=contact.display_name,
            address=contact.lxmf_address,
        ).open()

    def _accept(self) -> None:
        # The name field stays empty on purpose. A name suggested by a stranger could
        # imitate somebody the user knows.
        ContactDialog(
            self.window(),
            self._contacts.add,
            title=strings.ADD_TO_CONTACTS,
            address=self._address or "",
        ).open()

    def _ignore(self) -> None:
        self._ask_to_block(strings.IGNORE_TITLE, strings.IGNORE_TEXT, strings.IGNORE)

    def _block(self) -> None:
        title = strings.BLOCK_TITLE.format(name=self.name_label.text())
        self._ask_to_block(title, strings.BLOCK_TEXT, strings.BLOCK)

    def _ask_to_block(self, title: str, text: str, confirm: str) -> None:
        address = self._address
        assert address is not None
        dialog = ConfirmDialog(self.window(), title, text, confirm)
        dialog.confirmed.connect(lambda _: self._attempt(lambda: self._contacts.block(address)))
        dialog.open()

    def _delete(self) -> None:
        address, contact = self._address, self._contact
        assert address is not None
        is_contact = contact is not None and contact.state is ContactState.ACCEPTED
        if is_contact:
            dialog = ConfirmDialog(
                self.window(),
                strings.DELETE_TITLE.format(name=contact.display_name),
                strings.DELETE_TEXT,
                strings.REMOVE,
                option=strings.DELETE_HISTORY,
            )
        else:
            dialog = ConfirmDialog(
                self.window(),
                strings.DELETE_CONVERSATION_TITLE,
                strings.DELETE_CONVERSATION_TEXT,
                strings.DELETE,
            )
        dialog.confirmed.connect(
            lambda with_history: self._attempt(
                lambda: self._contacts.delete(
                    address, delete_history=with_history or not is_contact
                )
            )
        )
        dialog.open()

    def _forget(self) -> None:
        super()._forget()
        self._contact = None
        self._new_address = None
