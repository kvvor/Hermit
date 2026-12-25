"""What conversations with one user and with a group have in common."""

from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from hermit.core.errors import HermitError
from hermit.core.messaging_service import MessagingService
from hermit.core.receipts import ReceiptService
from hermit.models.message import Message
from hermit.ui.components.composer import Composer
from hermit.ui.components.message_history import MessageHistory
from hermit.ui.dialogs import show_error

PAGE_SIZE = 50


class ConversationView(QWidget):
    """History and input of the current conversation. Subclasses add the rest.

    The view only talks to the services. It learns about changes through the methods that the
    main window calls for each event.
    """

    #: The conversation no longer exists for the user (deleted or ignored).
    closed = Signal()

    def __init__(self, messaging: MessagingService, receipts: ReceiptService) -> None:
        super().__init__()
        self._messaging = messaging
        self._receipts = receipts
        #: Messages of this conversation that were already reported as seen.
        self._seen: set[int] = set()
        self._address: str | None = None
        self._drafts: dict[str, str] = {}

        self.history = MessageHistory()
        self.history.setAccessibleName("Messages")
        self.history.retry_requested.connect(self._retry)
        self.history.earlier_requested.connect(self._load_earlier)
        self.history.reached_end.connect(self.mark_read)
        self.history.settled.connect(self._report_seen)
        self.composer = Composer()
        self.composer.submitted.connect(self._send)

    # --- Different for users and groups -----------------------------------------------------------

    def refresh(self) -> None:
        """Update everything around the messages, and close if nothing is left."""
        raise NotImplementedError

    def _submit(self, address: str, text: str) -> None:
        """Hand a new message to the services."""
        raise NotImplementedError

    def _retry(self, message: Message) -> None:
        raise NotImplementedError

    def _counts_as_seen(self) -> bool:
        """Whether the user has accepted this conversation."""
        raise NotImplementedError

    # --- Called by the main window ----------------------------------------------------------------

    @property
    def address(self) -> str | None:
        """The address of the user, or the name of the group conversation."""
        return self._address

    def open(self, address: str) -> None:
        self._store_draft()
        self._address = address
        self._seen.clear()
        self.composer.set_text(self._drafts.pop(address, ""))
        self.refresh()
        self._reload()

    def leave(self) -> None:
        """The user has opened a conversation of the other kind."""
        self._store_draft()
        self._forget()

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

    def mark_read(self) -> None:
        """Mark as read only what the user can actually see."""
        if self._address is not None and self._user_is_looking():
            self._messaging.mark_read(self._address)

    def window_activated(self) -> None:
        if self.history.at_end:
            self.mark_read()
        self.history.settle()

    def focus_input(self) -> None:
        if self.composer.isVisible():
            self.composer.edit.setFocus()

    # --- Internal ---------------------------------------------------------------------------------

    def _user_is_looking(self) -> bool:
        """The conversation is on the screen, and the user works with this window.

        While a dialog is open, the dialog is the active window.
        """
        window = self.window()
        return self.isVisible() and window.isActiveWindow() and not window.isMinimized()

    def _report_seen(self) -> None:
        """Allow read receipts for the messages that are visible now.

        The service decides whether a receipt is sent.
        """
        if self._address is None or not self._counts_as_seen() or not self._user_is_looking():
            return
        visible = {message.id for message in self.history.visible_messages()} - self._seen
        if visible:
            self._seen |= visible
            self._receipts.messages_seen(sorted(visible))

    def _send(self, text: str) -> None:
        assert self._address is not None
        try:
            self._submit(self._address, text)
        except HermitError as exc:
            self.composer.show_error(exc.user_message)
            return
        self.composer.set_text("")

    def _attempt(self, action: Callable[[], object]) -> None:
        try:
            action()
        except HermitError as exc:
            show_error(self.window(), "Hermit", exc.user_message)

    def _reload(self) -> None:
        if self._address is None:
            return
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

    def _forget(self) -> None:
        self._address = None
        self.composer.set_text("")
        self.history.show_messages([], has_earlier=False)

    def _close(self) -> None:
        self._forget()
        self.closed.emit()
