"""One open conversation."""

from collections.abc import Callable

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from hermit.core.contact_service import ContactService
from hermit.core.errors import HermitError
from hermit.core.messaging_service import MessagingService
from hermit.core.receipts import ReceiptService
from hermit.models.contact import Contact, ContactState
from hermit.models.message import DeliveryStatus, Message
from hermit.ui import strings
from hermit.ui.components.composer import Composer
from hermit.ui.components.message_history import MessageHistory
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
from hermit.ui.dialogs import ConfirmDialog, ContactDialog, show_error
from hermit.utils.validation import short_address

PAGE_SIZE = 50
_ROUTE_REFRESH_MS = 3000


class ChatView(QWidget):
    """Header, history and input of the current conversation.

    The view only talks to the services. It learns about changes through the methods that the
    main window calls for each event.
    """

    #: The conversation no longer exists for the user (deleted or ignored).
    closed = Signal()

    def __init__(
        self, contacts: ContactService, messaging: MessagingService, receipts: ReceiptService
    ) -> None:
        super().__init__()
        self._contacts = contacts
        self._messaging = messaging
        self._receipts = receipts
        #: Messages of this conversation that were already reported as seen.
        self._seen: set[int] = set()
        self._address: str | None = None
        self._contact: Contact | None = None
        self._drafts: dict[str, str] = {}

        self.history = MessageHistory()
        self.history.setAccessibleName("Messages")
        self.history.retry_requested.connect(self._retry)
        self.history.earlier_requested.connect(self._load_earlier)
        self.history.reached_end.connect(self.mark_read)
        self.history.settled.connect(self._report_seen)
        self.composer = Composer()
        self.composer.submitted.connect(self._send)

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

    @property
    def address(self) -> str | None:
        return self._address

    def open(self, address: str) -> None:
        self._store_draft()
        self._address = address
        self._seen.clear()
        self.composer.set_text(self._drafts.pop(address, ""))
        self.refresh_contact()
        self._reload()

    def refresh_contact(self) -> None:
        """Update everything that depends on the contact, and close if nothing is left."""
        address = self._address
        if address is None:
            return
        previous = self._contact
        self._contact = self._contacts.get(address)
        state = self._contact.state if self._contact else None
        if self._contacts.is_blocked(address) or (
            self._contact is None and not self._messaging.history(address, 1)
        ):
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
        self.composer.setVisible(accepted)
        self.banner.setVisible(not accepted)
        is_request = state is ContactState.REQUEST
        self.banner_text.setText(strings.REQUEST_INTRO if is_request else strings.NOT_A_CONTACT)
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
        claim = route.claimed_name if not self.composer.isVisibleTo(self) else None
        self.banner_claim.setText(strings.REQUEST_CLAIM.format(name=claim) if claim else "")
        self.banner_claim.setVisible(bool(claim))

    def message_added(self, message: Message) -> None:
        if message.peer_address != self._address or self.history.bubble(message.id):
            return
        shown = self.history.messages
        if shown and message.local_time < shown[-1].local_time:
            # A message that was held back belongs further up.
            self._reload()
            return
        self.history.append(message)
        if self.history.at_end:
            self.mark_read()

    def message_updated(self, message: Message) -> None:
        if message.peer_address == self._address:
            self.history.update_message(message)
            self.refresh_route()  # Sending often discovers the route.

    def mark_read(self) -> None:
        """Mark as read only what the user can actually see."""
        if self._address is not None and self._user_is_looking():
            self._messaging.mark_read(self._address)

    def window_activated(self) -> None:
        if self.history.at_end:
            self.mark_read()
        self.history.settle()

    def _user_is_looking(self) -> bool:
        """The conversation is on the screen, and the user works with this window.

        While a dialog is open, the dialog is the active window.
        """
        window = self.window()
        return self.isVisible() and window.isActiveWindow() and not window.isMinimized()

    def _report_seen(self) -> None:
        """Allow read receipts for the messages that are visible now.

        The service decides whether a receipt is sent. It never is for a message request.
        """
        accepted = self._contact is not None and self._contact.state is ContactState.ACCEPTED
        if not accepted or not self._user_is_looking():
            return
        visible = {message.id for message in self.history.visible_messages()} - self._seen
        if visible:
            self._seen |= visible
            self._receipts.messages_seen(sorted(visible))

    def focus_input(self) -> None:
        if self.composer.isVisible():
            self.composer.edit.setFocus()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._route_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._route_timer.stop()

    # --- User actions ---------------------------------------------------------------------------

    def _send(self, text: str) -> None:
        assert self._address is not None
        try:
            self._messaging.send(self._address, text)
        except HermitError as exc:
            self.composer.show_error(exc.user_message)
            return
        self.composer.set_text("")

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

    def _attempt(self, action: Callable[[], object]) -> None:
        try:
            action()
        except HermitError as exc:
            show_error(self.window(), "Hermit", exc.user_message)

    # --- Internal ---------------------------------------------------------------------------------

    def _reload(self) -> None:
        assert self._address is not None
        messages = self._messaging.history(self._address, PAGE_SIZE)
        self.history.show_messages(messages, has_earlier=len(messages) == PAGE_SIZE)

    def _load_earlier(self) -> None:
        shown = self.history.messages
        if self._address is None or not shown:
            return
        messages = self._messaging.history(self._address, PAGE_SIZE, before=shown[0])
        self.history.add_earlier(messages, has_earlier=len(messages) == PAGE_SIZE)

    def _store_draft(self) -> None:
        if self._address is not None and self.composer.text().strip():
            self._drafts[self._address] = self.composer.text()

    def _close(self) -> None:
        self._address = self._contact = None
        self.composer.set_text("")
        self.closed.emit()
