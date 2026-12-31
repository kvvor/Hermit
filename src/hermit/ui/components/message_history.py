"""Scrollable message history."""

import math
from collections.abc import Mapping, Sequence

from PySide6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QEvent,
    QPoint,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtCore import QVariantAnimation as Animation
from PySide6.QtGui import (
    QContextMenuEvent,
    QEnterEvent,
    QFocusEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QShowEvent,
    QTextOption,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from hermit.models.message import Message
from hermit.ui import icons, strings
from hermit.ui.components.quote import QuoteBlock, QuoteContent, content_of
from hermit.ui.components.widgets import label, push_button, set_tooltip
from hermit.ui.formatting import clock, day, same_day
from hermit.ui.message_status import status_of
from hermit.ui.theme import COLORS, MESSAGE_FONT_PX, SENDER_TINTS, color, sans
from hermit.utils.validation import short_address

_MAX_TEXT_WIDTH = 560
_BUBBLE_PADDING = 12
#: Distance from the end that still counts as "at the end".
_END_TOLERANCE = 24
#: How long a message must stay where it is before it counts as seen.
_SETTLE_MS = 400
_STATUS_ICON_PX = 14
#: How long a message is marked after the user has gone to it.
HIGHLIGHT_MS = 1400
#: The reply button stays for a moment, so that the pointer can get to it.
_HOVER_MS = 250


def _tint_of(address: str) -> str:
    return SENDER_TINTS[int(address[:8], 16) % len(SENDER_TINTS)]


class MessageText(QTextEdit):
    """Selectable plain text without scroll bars. Its size follows the content.

    A QLabel cannot be used because it does not break long words. Remote text is only ever
    set as plain text, so links and HTML are shown as they are and nothing is loaded.
    """

    def __init__(self, text: str) -> None:
        super().__init__()
        self.setObjectName("message")
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setFont(sans(MESSAGE_FONT_PX))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        self.document().setDocumentMargin(0)
        self.setPlainText(text)

    def fit(self, maximum: int) -> None:
        document = self.document()
        document.setTextWidth(maximum)
        width = min(maximum, math.ceil(document.idealWidth()) + 1)
        document.setTextWidth(width)
        self.setFixedSize(width, math.ceil(document.size().height()))

    def selection(self) -> str:
        # Qt separates the lines of a selection with a special character.
        return self.textCursor().selectedText().replace("\u2029", "\n")

    def select_all(self) -> None:
        self.setFocus()
        self.selectAll()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        event.ignore()  # The menu belongs to the whole message.

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()  # Scroll the history instead.

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        if event.reason() not in (
            Qt.FocusReason.PopupFocusReason,
            Qt.FocusReason.ActiveWindowFocusReason,
        ):
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)


class MessageBubble(QFrame):
    retry_requested = Signal(object)
    info_requested = Signal(object)
    reply_requested = Signal(object)
    #: The message that is quoted here.
    quote_clicked = Signal(object)
    #: With the position on the screen.
    menu_requested = Signal(object, QPoint)
    hovered = Signal(object, bool)

    def __init__(self, message: Message, sender: str = "") -> None:
        """``sender`` is the name above a group message."""
        super().__init__()
        self.setObjectName("bubble")
        self.setProperty("direction", message.direction.value)
        self.message = message
        self.sender = QLabel(objectName="sender", textFormat=Qt.TextFormat.PlainText)
        self.quote = None
        if message.reply is not None:
            self.quote = QuoteBlock(is_on_outgoing=message.is_outgoing)
            self.quote.clicked.connect(lambda: self.quote_clicked.emit(self.message))
        self.text = MessageText(message.content)
        self.receipts_unavailable = False
        self.status_icon = QLabel()
        self.status_icon.setFixedSize(_STATUS_ICON_PX, _STATUS_ICON_PX)
        self.meta = QLabel(objectName="meta", textFormat=Qt.TextFormat.PlainText)
        self.problem = QLabel(
            objectName="problem", textFormat=Qt.TextFormat.PlainText, wordWrap=True
        )
        self.retry = push_button(strings.RETRY, "link")
        self.retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry.clicked.connect(lambda: self.retry_requested.emit(self.message))
        self.info = push_button(strings.INFO, "link")
        self.info.setCursor(Qt.CursorShape.PointingHandCursor)
        self.info.clicked.connect(lambda: self.info_requested.emit(self.message))

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        if message.is_outgoing:
            footer.addStretch()
        details = QHBoxLayout()
        details.setSpacing(4)
        details.addWidget(self.status_icon)
        details.addWidget(self.meta)
        footer.addLayout(details)
        footer.addWidget(self.info)
        footer.addWidget(self.retry)
        if not message.is_outgoing:
            footer.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_BUBBLE_PADDING, 8, _BUBBLE_PADDING, 7)
        layout.setSpacing(4)
        layout.addWidget(self.sender)
        if self.quote is not None:
            layout.addWidget(self.quote)
        layout.addWidget(self.text, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.problem)
        layout.addLayout(footer)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        # Only now that it has a parent. Qt shows a widget without one as a separate window.
        self.text.setVisible(bool(message.content))
        self.info.setVisible(message.progress is not None)
        self._maximum = _MAX_TEXT_WIDTH
        self._glow = 0.0
        self._animation = Animation(self, duration=HIGHLIGHT_MS, startValue=1.0, endValue=0.0)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._animation.valueChanged.connect(self._set_glow)
        self.set_sender(sender)

    def set_sender(self, name: str) -> None:
        self._sender_name = name
        self.sender.setVisible(bool(name))
        if name and self.message.sender_address:
            self.sender.setStyleSheet(f"color: {_tint_of(self.message.sender_address)};")
        self.update_message(self.message)

    def set_quote(self, content: QuoteContent, *, has_original: bool) -> None:
        if self.quote is not None:
            self.quote.set_content(content)
            self.quote.set_target(has_original)
            self.fit(self._maximum)

    def highlight(self) -> None:
        """Show for a moment which message is meant."""
        self._animation.stop()
        self._animation.start()

    @property
    def is_highlighted(self) -> bool:
        return self._animation.state() is Animation.State.Running

    def update_message(self, message: Message) -> None:
        self.message = message
        status = status_of(message, receipts_unavailable=self.receipts_unavailable)
        parts = [clock(message.local_time)]
        self.status_icon.setVisible(status is not None)
        if status is not None:
            parts.append(status.text)
            size = _STATUS_ICON_PX
            self.status_icon.setPixmap(
                icons.icon(status.icon, size, status.tint).pixmap(size, size)
            )
            for widget in (self.status_icon, self.meta):
                set_tooltip(widget, status.tooltip)
        self.meta.setText(" · ".join(parts))
        self.problem.setText(message.error_message or "")
        self.problem.setVisible(bool(message.error_message))
        delivery = message.delivery_status
        self.retry.setVisible(delivery is not None and delivery.can_retry)
        author = "You" if message.is_outgoing else self._sender_name or "Received"
        self.setAccessibleName(f"{author}, {self.meta.text()}: {message.content}")
        self.fit(self._maximum)

    def fit(self, maximum: int) -> None:
        self._maximum = maximum
        self.text.fit(maximum)
        if self.quote is not None:
            text_width = self.text.width() if self.message.content else 0
            self.quote.fit(max(self.quote.natural_width(maximum), text_width))
        if self._sender_name:
            self.sender.ensurePolished()
            metrics = self.sender.fontMetrics()
            shown = metrics.elidedText(self._sender_name, Qt.TextElideMode.ElideRight, maximum)
            self.sender.setText(shown)
            self.sender.setFixedWidth(metrics.horizontalAdvance(shown) + 2)
        if self.problem.text():
            self.problem.ensurePolished()
            natural = self.problem.fontMetrics().horizontalAdvance(self.problem.text()) + 4
            width = min(maximum, natural)
            self.problem.setFixedSize(width, self.problem.heightForWidth(width))

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.menu_requested.emit(self.message, event.globalPos())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """Beside the text. A double click on the text itself selects a word."""
        if event.button() is Qt.MouseButton.LeftButton:
            self.reply_requested.emit(self.message)

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)
        self.hovered.emit(self, True)

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self.hovered.emit(self, False)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._glow <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(color(COLORS.accent, round(200 * self._glow)), 1))
        painter.setBrush(color(COLORS.accent, round(48 * self._glow)))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        painter.end()

    def _set_glow(self, value: float) -> None:
        self._glow = value
        self.update()


class _HoverButton(QToolButton):
    """The small reply button beside a message."""

    entered = Signal()
    left = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setIcon(icons.icon("reply", 16))
        self.setIconSize(QSize(16, 16))
        self.setAccessibleName(strings.REPLY)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # The keyboard has a shortcut and the menu.
        set_tooltip(self, strings.REPLY)
        self.hide()

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)
        self.entered.emit()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self.left.emit()


class _Content(QWidget):
    """Reports when all messages have their final positions."""

    laid_out = Signal()

    def event(self, event: QEvent) -> bool:
        result = super().event(event)
        if event.type() in (QEvent.Type.LayoutRequest, QEvent.Type.Resize):
            self.laid_out.emit()
        return result


class MessageHistory(QScrollArea):
    """Shows a part of a conversation from old to new.

    The view follows new messages only while the user is at the end. Otherwise it stays
    exactly where it is and offers a button.
    """

    retry_requested = Signal(object)
    #: The user wants to see the details of a message.
    info_requested = Signal(object)
    reply_requested = Signal(object)
    quote_clicked = Signal(object)
    menu_requested = Signal(object, QPoint)
    earlier_requested = Signal()
    later_requested = Signal()
    #: The newest messages are not loaded, but the user wants to see them.
    latest_requested = Signal()
    return_requested = Signal()
    reached_end = Signal()
    #: The content has stopped moving. Now :meth:`visible_messages` can be used.
    settled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.verticalScrollBar().setSingleStep(24)
        self.viewport().setAutoFillBackground(False)

        self._messages: list[Message] = []
        self._bubbles: dict[int, MessageBubble] = {}
        self._follow = True
        self._has_later = False
        self._has_new = False
        self._offers_return = False
        #: A message, and the distance from the upper edge that it keeps until the user scrolls.
        self._anchor: tuple[int, int] | None = None
        self._is_moving = False
        self._receipts_unavailable = False
        self._can_reply = True
        self._names: Mapping[str, str] = {}
        self._peer_name = ""
        self._settle = QTimer(self, singleShot=True, interval=_SETTLE_MS)
        self._settle.timeout.connect(self._on_settled)

        content = _Content(objectName="transparent")
        content.laid_out.connect(self._place)
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(20, 16, 20, 12)
        self._layout.setSpacing(6)
        self._earlier = push_button(strings.LOAD_EARLIER, "quiet")
        self._earlier.clicked.connect(self.earlier_requested)
        self._layout.addWidget(self._earlier, 0, Qt.AlignmentFlag.AlignHCenter)
        self._layout.addStretch(1)
        #: The messages are between these widgets and the button for later ones.
        self._first_item = self._layout.count()
        self._later = push_button(strings.LOAD_LATER, "quiet")
        self._later.clicked.connect(self.later_requested)
        self._layout.addWidget(self._later, 0, Qt.AlignmentFlag.AlignHCenter)
        self._later.hide()
        self.setWidget(content)

        self.jump_button = self._floating_button(strings.NEW_MESSAGES)
        self.jump_button.clicked.connect(self._jump)
        self.return_button = self._floating_button(strings.RETURN_TO_REPLY)
        self.return_button.clicked.connect(self.return_requested)

        # One button for all messages. It appears next to the one under the pointer.
        self._hovered: MessageBubble | None = None
        self._unhover = QTimer(self, singleShot=True, interval=_HOVER_MS)
        self._unhover.timeout.connect(self._hide_reply_button)
        self.reply_button = _HoverButton(content)
        self.reply_button.entered.connect(self._unhover.stop)
        self.reply_button.left.connect(self._unhover.start)
        self.reply_button.clicked.connect(self._reply_to_hovered)

        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._on_scrolled)
        bar.rangeChanged.connect(self._place)
        bar.valueChanged.connect(self.settle)
        bar.rangeChanged.connect(self.settle)

    def _floating_button(self, text: str) -> QToolButton:
        # Qt tells screen readers only about what is inside of the visible area of a scroll area.
        button = QToolButton(self.viewport())
        button.setProperty("variant", "floating")
        button.setText(text)
        button.setIcon(icons.icon("arrow-down", 16))
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.hide()
        return button

    @property
    def at_end(self) -> bool:
        return self._follow

    @property
    def has_earlier(self) -> bool:
        """Whether there are older messages that are not loaded."""
        return not self._earlier.isHidden()

    @property
    def has_later(self) -> bool:
        """There are newer messages that are not loaded."""
        return self._has_later

    @property
    def messages(self) -> Sequence[Message]:
        return self._messages

    def bubble(self, message_id: int) -> MessageBubble | None:
        return self._bubbles.get(message_id)

    def settle(self) -> None:
        """Emit ``settled`` as soon as nothing has moved for a moment."""
        self._settle.start()

    def visible_messages(self) -> list[Message]:
        """Incoming messages of which at least half is inside the visible area.

        A message that is larger than the area counts if it fills at least half of the area.
        """
        area = self.viewport().rect()
        result = []
        for message in self._messages:
            if message.is_outgoing:
                continue
            bubble = self._bubbles[message.id]
            top = bubble.mapTo(self.viewport(), QPoint(0, 0)).y()
            visible = min(top + bubble.height(), area.height()) - max(top, 0)
            if visible >= min(bubble.height(), area.height()) / 2:
                result.append(message)
        return result

    def set_receipts_unavailable(self, unavailable: bool) -> None:
        """The other program is known not to send read receipts. Explained in the tooltips."""
        if unavailable != self._receipts_unavailable:
            self._receipts_unavailable = unavailable
            for bubble in self._bubbles.values():
                bubble.receipts_unavailable = unavailable
                bubble.update_message(bubble.message)

    def set_names(self, names: Mapping[str, str]) -> None:
        """Names of the authors in a group, by address."""
        if names != self._names:
            self._names = names
            for bubble in self._bubbles.values():
                if bubble.message.sender_address is not None:
                    bubble.set_sender(self._name_of(bubble.message.sender_address))
                self._show_quote(bubble)

    def set_peer_name(self, name: str) -> None:
        """Name of the other user in a conversation of two."""
        if name != self._peer_name:
            self._peer_name = name
            for bubble in self._bubbles.values():
                self._show_quote(bubble)

    def set_can_reply(self, can_reply: bool) -> None:
        self._can_reply = can_reply
        if not can_reply:
            self._hide_reply_button()

    def author_of(self, message: Message) -> str:
        """The name of the author as the user knows it. Empty for the user."""
        if message.is_outgoing:
            return ""
        return self._name_of(message.sender_address) or self._peer_name

    def _name_of(self, address: str | None) -> str:
        return self._names.get(address) or short_address(address) if address else ""

    def show_messages(self, messages: Sequence[Message], *, has_earlier: bool) -> None:
        """Replace everything and go to the end."""
        self._anchor = None
        self._has_new = False
        self._rebuild(messages, has_earlier, False)
        self.scroll_to_end()

    def show_window(
        self, messages: Sequence[Message], target: int, *, has_earlier: bool, has_later: bool
    ) -> None:
        """Replace everything by an older part of the conversation and go to one message."""
        self._rebuild(messages, has_earlier, has_later)
        self.reveal(target)

    def add_earlier(self, messages: Sequence[Message], *, has_earlier: bool) -> None:
        """Insert older messages without moving the ones the user is looking at."""
        self._hold_position()
        self._rebuild([*messages, *self._messages], has_earlier, self._has_later)

    def add_later(self, messages: Sequence[Message], *, has_later: bool) -> None:
        self._hold_position()
        self._has_later = has_later
        self._later.setVisible(has_later)
        for message in messages:
            self._insert(message)
        self._arrange()
        if not has_later:
            self._has_new = False
        self._update_floating_buttons()

    def append(self, message: Message) -> None:
        """Add a new message. If later ones are missing, it is only announced."""
        if not self._has_later:
            self._insert(message)
            self._arrange()
        if message.is_outgoing and not self._has_later:
            self.scroll_to_end()
        elif not self._follow:
            self._has_new = True
            self._update_floating_buttons()

    def remove(self, message_id: int) -> None:
        if message_id not in self._bubbles:
            return
        self._hold_position(besides=message_id)
        remaining = [message for message in self._messages if message.id != message_id]
        self._rebuild(remaining, self._earlier.isVisibleTo(self), self._has_later)

    def reveal(self, message_id: int) -> bool:
        """Go to a loaded message, put it in the middle and mark it for a moment."""
        bubble = self._bubbles.get(message_id)
        if bubble is None:
            return False
        room = self.viewport().height() - bubble.sizeHint().height()
        self._follow = False
        self._anchor = (message_id, max(12, room // 2))
        self._place()
        bubble.highlight()
        self.settle()
        return True

    def shows(self, message_id: int) -> bool:
        """True if a message is inside the visible area completely, or fills it."""
        bubble = self._bubbles.get(message_id)
        if bubble is None:
            return False
        top = self._top_of(bubble)
        height = self.viewport().height()
        return (top >= 0 and top + bubble.height() <= height) or (
            top <= 0 and top + bubble.height() >= height
        )

    def set_return_visible(self, visible: bool) -> None:
        """Offer the way back to the message whose quotation was followed."""
        self._offers_return = visible
        self._update_floating_buttons()

    def focused_message(self) -> Message | None:
        """The message in whose text the user has clicked."""
        for bubble in self._bubbles.values():
            if bubble.text.hasFocus():
                return bubble.message
        return None

    def update_message(self, message: Message) -> None:
        bubble = self._bubbles.get(message.id)
        if bubble is not None:
            index = next(n for n, known in enumerate(self._messages) if known.id == message.id)
            self._messages[index] = message
            bubble.update_message(message)
            self._show_quote(bubble)

    def scroll_to_end(self) -> None:
        self._follow = True
        self._anchor = None
        self._has_new = False
        self._update_floating_buttons()
        self._move_to(self.verticalScrollBar().maximum())
        self.reached_end.emit()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.settle()

    def resizeEvent(self, event: QResizeEvent) -> None:
        if not self._follow:
            self._hold_position()
        super().resizeEvent(event)
        self.settle()
        maximum = self._maximum_text_width()
        for bubble in self._bubbles.values():
            bubble.fit(maximum)
        self._hide_reply_button()
        self._update_floating_buttons()

    # --- Internal ---------------------------------------------------------------------------------

    def _rebuild(self, messages: Sequence[Message], has_earlier: bool, has_later: bool) -> None:
        self._hide_reply_button()
        while self._layout.count() > self._first_item + 1:
            widget = self._layout.takeAt(self._first_item).widget()
            widget.hide()
            widget.deleteLater()
        self._messages, self._bubbles = [], {}
        self._earlier.setVisible(has_earlier)
        self._has_later = has_later
        self._later.setVisible(has_later)
        for message in messages:
            self._insert(message)
        self._arrange()
        self._update_floating_buttons()

    def _insert(self, message: Message) -> None:
        previous = self._messages[-1] if self._messages else None
        if previous is None or not same_day(previous.local_time, message.local_time):
            separator = label(day(message.local_time), "day")
            separator.setContentsMargins(0, 8, 0, 4)
            self._add(separator, Qt.AlignmentFlag.AlignHCenter)
        bubble = MessageBubble(message, self._name_of(message.sender_address))
        if self._receipts_unavailable:
            bubble.receipts_unavailable = True
            bubble.update_message(message)
        bubble.fit(self._maximum_text_width())
        bubble.retry_requested.connect(self.retry_requested)
        bubble.info_requested.connect(self.info_requested)
        bubble.reply_requested.connect(self.reply_requested)
        bubble.quote_clicked.connect(self.quote_clicked)
        bubble.menu_requested.connect(self.menu_requested)
        bubble.hovered.connect(self._on_hovered)
        self._show_quote(bubble)
        side = Qt.AlignmentFlag.AlignRight if message.is_outgoing else Qt.AlignmentFlag.AlignLeft
        self._add(bubble, side)
        self._messages.append(message)
        self._bubbles[message.id] = bubble
        self.settle()

    def _add(self, widget: QWidget, side: Qt.AlignmentFlag) -> None:
        self._layout.insertWidget(self._layout.count() - 1, widget, 0, side)
        widget.show()  # Qt would only do it later, and there is no place for a hidden widget.

    def _arrange(self) -> None:
        """Give everything its position before the window can be drawn again.

        Qt alone does it in several steps. The window was drawn between them, with older messages
        already above the ones that the user reads, but not yet scrolled to where these are now.
        """
        self._layout.activate()
        # The scroll area adapts the size of the content and the range of the scroll bar.
        QCoreApplication.sendEvent(self, QEvent(QEvent.Type.LayoutRequest))
        self._place()

    def _show_quote(self, bubble: MessageBubble) -> None:
        reply = bubble.message.reply
        if reply is None:
            return
        if reply.original is not None:
            original = reply.original
            address = original.sender_address
            name = strings.QUOTE_OF_YOU
            if not original.is_outgoing:
                name = self._name_of(address) or self._peer_name
            tint = _tint_of(address) if address else COLORS.accent_bright
            content = QuoteContent(name, content_of(original), strings.GO_TO_ORIGINAL, True, tint)
        elif reply.reference.quote:
            # Only the author of the reply says so. The name of anybody else would be misleading.
            author = self.author_of(bubble.message)
            title = strings.QUOTED_BY.format(name=author)
            note = strings.QUOTE_NOT_VERIFIED
            content = QuoteContent(title, reply.reference.quote, note, False, COLORS.text_secondary)
        else:
            note = strings.ORIGINAL_UNAVAILABLE_NOTE
            content = QuoteContent("", strings.ORIGINAL_UNAVAILABLE, note, False)
        bubble.set_quote(content, has_original=reply.original is not None)

    def _maximum_text_width(self) -> int:
        available = self.viewport().width() - 40  # Margins of the content
        return max(120, min(_MAX_TEXT_WIDTH, round(available * 0.76) - 2 * _BUBBLE_PADDING))

    def _on_scrolled(self, _value: int) -> None:
        if self._is_moving:
            return
        self._anchor = None  # The user has scrolled.
        was_at_end = self._follow
        self._follow = self._is_at_end()
        if self._follow and not was_at_end:
            self._has_new = False
            self._update_floating_buttons()
            self.reached_end.emit()

    def _is_at_end(self) -> bool:
        bar = self.verticalScrollBar()
        return not self._has_later and bar.value() >= bar.maximum() - _END_TOLERANCE

    def _place(self) -> None:
        """Everything has its position. Go to where the user is supposed to be."""
        if self._anchor is not None:
            message_id, top = self._anchor
            bubble = self._bubbles.get(message_id)
            if bubble is not None:
                self._move_to(bubble.y() - top)
        elif self._follow:
            self._move_to(self.verticalScrollBar().maximum())

    def _move_to(self, value: int) -> None:
        self._is_moving = True
        self.verticalScrollBar().setValue(value)
        self._is_moving = False

    def _top_of(self, bubble: MessageBubble) -> int:
        return bubble.y() - self.verticalScrollBar().value()

    def _hold_position(self, besides: int | None = None) -> None:
        """Keep the first visible message where it is, whatever happens above it."""
        if self._anchor is not None and self._anchor[0] != besides:
            return
        self._anchor = None
        for message in self._messages:
            bubble = self._bubbles[message.id]
            if message.id != besides and self._top_of(bubble) + bubble.height() > 0:
                self._anchor = (message.id, self._top_of(bubble))
                return

    def _on_settled(self) -> None:
        if self._layout.activate():
            # The program was busy, and the messages have only got their positions now. Until
            # then all of them were at the same place, and the user has seen none of them.
            self.settle()
            return
        # After a movement to a message near the end, new ones are followed again.
        if self._anchor is not None and not self._follow and self._is_at_end():
            self._anchor = None
            self._follow = True
            self._has_new = False
            self._update_floating_buttons()
            self.reached_end.emit()
        self.settled.emit()

    def _jump(self) -> None:
        if self._has_later:
            self.latest_requested.emit()
        else:
            self.scroll_to_end()

    def _update_floating_buttons(self) -> None:
        """At most two buttons at the lower edge, side by side."""
        self.return_button.setVisible(self._offers_return)
        self.jump_button.setVisible(self._has_new or (self._has_later and not self._offers_return))
        self.jump_button.setText(strings.NEW_MESSAGES if self._has_new else strings.LATEST_MESSAGES)
        shown = [b for b in (self.return_button, self.jump_button) if not b.isHidden()]
        for button in shown:
            button.adjustSize()
        area = self.viewport().size()
        left = (area.width() - sum(b.width() for b in shown) - 8 * max(0, len(shown) - 1)) // 2
        for button in shown:
            button.move(left, area.height() - button.height() - 12)
            button.raise_()
            left += button.width() + 8

    # --- The reply button -------------------------------------------------------------------------

    def _on_hovered(self, bubble: MessageBubble, is_inside: bool) -> None:
        if not is_inside:
            self._unhover.start()
            return
        self._unhover.stop()
        if not self._can_reply or not bubble.message.can_be_answered:
            self._hide_reply_button()
            return
        self._hovered = bubble
        button = self.reply_button
        button.adjustSize()
        left = bubble.x() - button.width() - 4 if bubble.message.is_outgoing else bubble.x()
        if not bubble.message.is_outgoing:
            left += bubble.width() + 4
        button.move(left, bubble.y() + min(4, max(0, (bubble.height() - button.height()) // 2)))
        button.show()
        button.raise_()

    def _hide_reply_button(self) -> None:
        self._hovered = None
        self.reply_button.hide()

    def _reply_to_hovered(self) -> None:
        if self._hovered is not None:
            self.reply_requested.emit(self._hovered.message)
