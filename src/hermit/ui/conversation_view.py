"""What conversations with one user and with a group have in common."""

from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget

from hermit.core.errors import HermitError
from hermit.core.messaging_service import MessagingService
from hermit.core.receipts import ReceiptService
from hermit.models.message import Message, MessageRecipient
from hermit.ui import strings
from hermit.ui.components.composer import Composer
from hermit.ui.components.menu import Menu
from hermit.ui.components.message_history import MessageHistory
from hermit.ui.components.quote import QuoteContent
from hermit.ui.dialogs import ConfirmDialog, show_error
from hermit.ui.message_dialog import MessageDialog
from hermit.utils.quotes import excerpt

PAGE_SIZE = 50
#: How many followed quotations can be taken back.
_MAX_RETURNS = 20


@dataclass(frozen=True, slots=True)
class Draft:
    """What was written in a conversation and not sent. It is only kept in memory."""

    text: str
    reply_to: int | None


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
        self._drafts: dict[str, Draft] = {}
        #: The message that the next one answers.
        self._reply_to: Message | None = None
        #: Messages whose quotations were followed, the last one at the end.
        self._returns: deque[int] = deque(maxlen=_MAX_RETURNS)
        self._menu: Menu | None = None
        self.message_dialog: MessageDialog | None = None

        self.history = MessageHistory()
        self.history.setAccessibleName("Messages")
        self.history.retry_requested.connect(self._retry)
        self.history.info_requested.connect(self._show_details)
        self.history.earlier_requested.connect(self._load_earlier)
        self.history.later_requested.connect(self._load_later)
        self.history.latest_requested.connect(self._reload)
        self.history.reached_end.connect(self.mark_read)
        self.history.settled.connect(self._report_seen)
        self.history.reply_requested.connect(self.start_reply)
        self.history.quote_clicked.connect(self._follow_quote)
        self.history.return_requested.connect(self._go_back)
        self.history.menu_requested.connect(self._show_menu)
        self.composer = Composer()
        self.composer.submitted.connect(self._send)
        self.composer.reply_cancelled.connect(self.cancel_reply)
        self.composer.reply_clicked.connect(self._show_target)
        self.composer.edit.target_moved.connect(self._move_target)
        scope = Qt.ShortcutContext.WidgetWithChildrenShortcut
        self._reply_shortcut = QShortcut(
            QKeySequence("Ctrl+R"), self, activated=self._reply_to_selected, context=scope
        )
        self._cancel_shortcut = QShortcut(
            QKeySequence(Qt.Key.Key_Escape), self, activated=self.cancel_reply, context=scope
        )
        self._cancel_shortcut.setEnabled(False)

    # --- Different for users and groups -----------------------------------------------------------

    def refresh(self) -> None:
        """Update everything around the messages, and close if nothing is left."""
        raise NotImplementedError

    def _submit(self, address: str, text: str, reply_to: int | None) -> None:
        """Hand a new message to the services."""
        raise NotImplementedError

    def _recipients_of(self, message_id: int) -> Sequence[MessageRecipient]:
        """The members of a group that a message was sent to."""
        return ()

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
        self._returns.clear()
        draft = self._drafts.pop(address, Draft("", None))
        self.composer.set_text(draft.text)
        self._set_target(self._find(draft.reply_to))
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
        if self.history.has_later:
            # An older part of the conversation is open. It stays, unless the user has written.
            if message.is_outgoing:
                self._reload()
            else:
                self.history.append(message)
            return
        if shown and message.local_time < shown[-1].local_time:
            # A message that was held back belongs further up, perhaps to a page that is not loaded.
            if message.local_time >= shown[0].local_time or not self.history.has_earlier:
                self._reload()
            return
        self.history.append(message)
        if self.history.at_end:
            self.mark_read()

    def message_updated(self, message: Message) -> None:
        if message.peer_address == self._address:
            self.history.update_message(message)
            if self._reply_to is not None and self._reply_to.id == message.id:
                self._set_target(message)
        dialog = self.message_dialog
        if dialog is not None and dialog.message.id == message.id:
            dialog.update_message(message)

    def message_deleted(self, message: Message) -> None:
        draft = self._drafts.get(message.peer_address)
        if draft is not None and draft.reply_to == message.id:
            self._drafts[message.peer_address] = Draft(draft.text, None)
        if message.peer_address != self._address:
            return
        if self._reply_to is not None and self._reply_to.id == message.id:
            self.cancel_reply()
        self._forget_return(message.id)
        self.history.remove(message.id)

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

    # --- Replies ----------------------------------------------------------------------------------

    @property
    def reply_target(self) -> Message | None:
        return self._reply_to

    def start_reply(self, message: Message) -> None:
        """Answer this message with the next one. The text that was already written stays."""
        if not self._can_write():
            return
        # The state may have changed since the message was drawn.
        current = self._find(message.id)
        if current is None or not current.can_be_answered:
            return
        self._set_target(current)
        self.composer.edit.setFocus()

    def cancel_reply(self) -> None:
        self._set_target(None)

    def _can_write(self) -> bool:
        return self._address is not None and self.composer.isVisibleTo(self)

    def _find(self, message_id: int | None) -> Message | None:
        """A message of the open conversation."""
        message = self._messaging.message(message_id) if message_id is not None else None
        return message if message and message.peer_address == self._address else None

    def _set_target(self, message: Message | None) -> None:
        self._reply_to = message
        self._cancel_shortcut.setEnabled(message is not None)
        if message is None:
            self.composer.set_reply(None)
            return
        name = self.history.author_of(message)
        title = strings.REPLYING_TO.format(name=name) if name else strings.REPLYING_TO_YOURSELF
        text = excerpt(message.content) or message.error_message or strings.NO_TEXT
        self.composer.set_reply(QuoteContent(title, text, strings.GO_TO_ORIGINAL))

    def _names_changed(self) -> None:
        """Called by subclasses after they have told the history the names."""
        self.history.set_can_reply(self._can_write())
        if self._reply_to is not None:
            self._set_target(self._reply_to)

    def _reply_to_selected(self) -> None:
        """Answer the message in whose text the user has clicked, otherwise the newest one."""
        message = self.history.focused_message()
        if message is not None:
            self.start_reply(message)
        elif self._reply_to is None:
            self._move_target(-1)

    def _move_target(self, step: int) -> None:
        """Choose the next older or newer message that can be answered."""
        possible = [message for message in self.history.messages if message.can_be_answered]
        current = self._reply_to.id if self._reply_to is not None else None
        index = next((n for n, m in enumerate(possible) if m.id == current), len(possible))
        index += step
        if index >= len(possible):
            self.cancel_reply()
        elif index >= 0:
            self.start_reply(possible[index])
            if self._reply_to is not None and not self.history.shows(possible[index].id):
                self.history.reveal(possible[index].id)

    def _show_target(self) -> None:
        if self._reply_to is not None:
            self._go_to(self._reply_to.id)

    def _follow_quote(self, message: Message) -> None:
        """Go to the original of a quotation, and remember the way back."""
        reply = message.reply
        if reply is None or reply.original is None or not self._go_to(reply.original.id):
            return
        if message.id in self._returns:
            self._returns.remove(message.id)
        self._returns.append(message.id)
        self._update_return()

    def _go_back(self) -> None:
        while self._returns:
            if self._go_to(self._returns.pop()):
                break
        self._update_return()

    def _go_to(self, message_id: int) -> bool:
        """Show a message of this conversation. Only the part around it is loaded for that."""
        if self._address is None:
            return False
        if self.history.reveal(message_id):
            return True
        window = self._messaging.history_around(self._address, message_id, PAGE_SIZE)
        if window is None:
            return False
        self.history.show_window(
            window.messages, message_id, has_earlier=window.has_earlier, has_later=window.has_later
        )
        return True

    def _forget_return(self, message_id: int) -> None:
        if message_id in self._returns:
            self._returns.remove(message_id)
            self._update_return()

    def _update_return(self) -> None:
        self.history.set_return_visible(bool(self._returns))

    # --- The menu of a message --------------------------------------------------------------------

    def _show_menu(self, message: Message, position: QPoint) -> None:
        bubble = self.history.bubble(message.id)
        if bubble is None:
            return
        copy = QGuiApplication.clipboard().setText
        menu = self._menu = Menu(self)
        reply = menu.add(strings.REPLY, lambda: self.start_reply(message), "reply")
        reply.setShortcut(self._reply_shortcut.key())
        reply.setEnabled(self._can_write() and message.can_be_answered)
        if not message.can_be_answered:
            reply.setToolTip(strings.CANNOT_REPLY)
        menu.addSeparator()
        selection = bubble.text.selection()
        if selection:
            menu.add(strings.COPY_SELECTION, lambda: copy(selection), "copy")
        menu.add(strings.COPY_TEXT, lambda: copy(message.content), "copy").setEnabled(
            bool(message.content)
        )
        select = menu.add(strings.SELECT_ALL, bubble.text.select_all)
        select.setEnabled(bool(message.content))
        copy_id = menu.add(strings.COPY_MESSAGE_ID, lambda: copy(message.shared_id or ""))
        copy_id.setEnabled(message.shared_id is not None)
        menu.add(strings.MESSAGE_DETAILS, lambda: self._show_details(message), "info")
        menu.addSeparator()
        delete = menu.add(strings.DELETE_MESSAGE, lambda: self._delete_message(message), "trash")
        delete.setEnabled(not message.is_under_way)
        menu.popup(position)

    def _show_details(self, message: Message) -> None:
        current = self._find(message.id)
        if current is None:
            return
        dialog = MessageDialog(
            self.window(), current, self.history.author_of(current), self._recipients_of
        )
        self.message_dialog = dialog
        dialog.retry_requested.connect(self._retry)
        dialog.finished.connect(self._on_details_closed)
        dialog.open()

    def _on_details_closed(self) -> None:
        self.message_dialog = None

    def _delete_message(self, message: Message) -> None:
        dialog = ConfirmDialog(
            self.window(),
            strings.DELETE_MESSAGE_TITLE,
            strings.DELETE_MESSAGE_TEXT,
            strings.DELETE,
        )
        dialog.confirmed.connect(
            lambda _: self._attempt(lambda: self._messaging.delete(message.id))
        )
        dialog.open()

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
        if self._returns and self.history.shows(self._returns[-1]):
            self._forget_return(self._returns[-1])  # The user is there already.
        visible = {message.id for message in self.history.visible_messages()} - self._seen
        if visible:
            self._seen |= visible
            self._receipts.messages_seen(sorted(visible))

    def _send(self, text: str) -> None:
        assert self._address is not None
        reply_to = self._reply_to.id if self._reply_to is not None else None
        try:
            self._submit(self._address, text, reply_to)
        except HermitError as exc:
            self.composer.show_error(exc.user_message)
            return
        self.composer.set_text("")
        self.cancel_reply()

    def _attempt(self, action: Callable[[], object]) -> None:
        try:
            action()
        except HermitError as exc:
            show_error(self.window(), "Hermit", exc.user_message)

    def _reload(self) -> None:
        if self._address is None:
            return
        self._returns.clear()
        self._update_return()
        messages = self._messaging.history(self._address, PAGE_SIZE)
        self.history.show_messages(messages, has_earlier=len(messages) == PAGE_SIZE)

    def _load_earlier(self) -> None:
        shown = self.history.messages
        if self._address is None or not shown:
            return
        messages = self._messaging.history(self._address, PAGE_SIZE, before=shown[0])
        self.history.add_earlier(messages, has_earlier=len(messages) == PAGE_SIZE)

    def _load_later(self) -> None:
        shown = self.history.messages
        if self._address is None or not shown:
            return
        messages = self._messaging.history_after(self._address, PAGE_SIZE, shown[-1])
        self.history.add_later(messages, has_later=len(messages) == PAGE_SIZE)

    def _store_draft(self) -> None:
        if self._address is None:
            return
        text = self.composer.text()
        reply_to = self._reply_to.id if self._reply_to is not None else None
        if text.strip() or reply_to is not None:
            self._drafts[self._address] = Draft(text, reply_to)

    def _forget(self) -> None:
        self._address = None
        self._returns.clear()
        self._update_return()
        self.composer.set_text("")
        self.cancel_reply()
        self.history.show_messages([], has_earlier=False)

    def _close(self) -> None:
        self._forget()
        self.closed.emit()
