"""Scrollable message history."""

import math
from collections.abc import Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFocusEvent, QResizeEvent, QTextOption, QWheelEvent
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
from hermit.ui.components.widgets import label, push_button
from hermit.ui.formatting import clock, day, same_day
from hermit.ui.theme import MESSAGE_FONT_PX, sans

_MAX_TEXT_WIDTH = 560
_BUBBLE_PADDING = 12
#: Distance from the end that still counts as "at the end".
_END_TOLERANCE = 24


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

    def __init__(self, message: Message) -> None:
        super().__init__()
        self.setObjectName("bubble")
        self.setProperty("direction", message.direction.value)
        self.message = message
        self.text = MessageText(message.content)
        self.meta = QLabel(objectName="meta", textFormat=Qt.TextFormat.PlainText)
        self.problem = QLabel(
            objectName="problem", textFormat=Qt.TextFormat.PlainText, wordWrap=True
        )
        self.retry = push_button(strings.RETRY, "link")
        self.retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry.clicked.connect(lambda: self.retry_requested.emit(self.message))

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        if message.is_outgoing:
            footer.addStretch()
        footer.addWidget(self.meta)
        footer.addWidget(self.retry)
        if not message.is_outgoing:
            footer.addStretch()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(_BUBBLE_PADDING, 8, _BUBBLE_PADDING, 7)
        layout.setSpacing(4)
        layout.addWidget(self.text)
        layout.addWidget(self.problem)
        layout.addLayout(footer)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        # Only now that it has a parent. Qt shows a widget without one as a separate window.
        self.text.setVisible(bool(message.content))
        self._maximum = _MAX_TEXT_WIDTH
        self.update_message(message)

    def update_message(self, message: Message) -> None:
        self.message = message
        status = message.delivery_status
        parts = [clock(message.local_time)]
        if status is not None:
            parts.append(strings.DELIVERY[status])
        self.meta.setText(" · ".join(parts))
        self.problem.setText(message.error_message or "")
        self.problem.setVisible(bool(message.error_message))
        self.retry.setVisible(status is not None and status.can_retry)
        author = "You" if message.is_outgoing else "Received"
        self.setAccessibleName(f"{author}, {self.meta.text()}: {message.content}")
        self.fit(self._maximum)

    def fit(self, maximum: int) -> None:
        self._maximum = maximum
        self.text.fit(maximum)
        if self.problem.text():
            self.problem.ensurePolished()
            natural = self.problem.fontMetrics().horizontalAdvance(self.problem.text()) + 4
            width = min(maximum, natural)
            self.problem.setFixedSize(width, self.problem.heightForWidth(width))


class MessageHistory(QScrollArea):
    """Shows messages from old to new.

    The view follows new messages only while the user is at the end. Otherwise it stays
    exactly where it is and offers a button.
    """

    retry_requested = Signal(object)
    earlier_requested = Signal()
    reached_end = Signal()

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
        self._distance_from_end: int | None = None

        content = QWidget(objectName="transparent")
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(20, 16, 20, 12)
        self._layout.setSpacing(6)
        self._earlier = push_button(strings.LOAD_EARLIER, "quiet")
        self._earlier.clicked.connect(self.earlier_requested)
        self._layout.addWidget(self._earlier, 0, Qt.AlignmentFlag.AlignHCenter)
        self._layout.addStretch(1)
        self._fixed_items = self._layout.count()
        self.setWidget(content)

        self.jump_button = QToolButton(self)
        self.jump_button.setProperty("variant", "floating")
        self.jump_button.setText(strings.NEW_MESSAGES)
        self.jump_button.setIcon(icons.icon("arrow-down", 16))
        self.jump_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.jump_button.clicked.connect(self.scroll_to_end)
        self.jump_button.hide()

        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._on_scrolled)
        bar.rangeChanged.connect(self._on_range_changed)

    @property
    def at_end(self) -> bool:
        return self._follow

    @property
    def messages(self) -> Sequence[Message]:
        return self._messages

    def bubble(self, message_id: int) -> MessageBubble | None:
        return self._bubbles.get(message_id)

    def show_messages(self, messages: Sequence[Message], *, has_earlier: bool) -> None:
        """Replace everything and go to the end."""
        self._rebuild(messages, has_earlier)
        self.scroll_to_end()

    def add_earlier(self, messages: Sequence[Message], *, has_earlier: bool) -> None:
        """Insert older messages without moving the ones the user is looking at."""
        bar = self.verticalScrollBar()
        self._distance_from_end = bar.maximum() - bar.value()
        self._rebuild([*messages, *self._messages], has_earlier)
        # The layout may settle in more than one step before the event loop gets here.
        QTimer.singleShot(50, self._release_anchor)

    def append(self, message: Message) -> None:
        self._insert(message)
        if message.is_outgoing:
            self.scroll_to_end()
        elif not self._follow:
            self.jump_button.show()
            self._place_jump_button()

    def update_message(self, message: Message) -> None:
        bubble = self._bubbles.get(message.id)
        if bubble is not None:
            bubble.update_message(message)

    def scroll_to_end(self) -> None:
        self._follow = True
        self.jump_button.hide()
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
        self.reached_end.emit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        maximum = self._maximum_text_width()
        for bubble in self._bubbles.values():
            bubble.fit(maximum)
        self._place_jump_button()

    # --- Internal ---------------------------------------------------------------------------------

    def _rebuild(self, messages: Sequence[Message], has_earlier: bool) -> None:
        while self._layout.count() > self._fixed_items:
            widget = self._layout.takeAt(self._fixed_items).widget()
            widget.hide()
            widget.deleteLater()
        self._messages, self._bubbles = [], {}
        self._earlier.setVisible(has_earlier)
        for message in messages:
            self._insert(message)

    def _insert(self, message: Message) -> None:
        previous = self._messages[-1] if self._messages else None
        if previous is None or not same_day(previous.local_time, message.local_time):
            separator = label(day(message.local_time), "day")
            separator.setContentsMargins(0, 8, 0, 4)
            self._layout.addWidget(separator, 0, Qt.AlignmentFlag.AlignHCenter)
        bubble = MessageBubble(message)
        bubble.fit(self._maximum_text_width())
        bubble.retry_requested.connect(self.retry_requested)
        side = Qt.AlignmentFlag.AlignRight if message.is_outgoing else Qt.AlignmentFlag.AlignLeft
        self._layout.addWidget(bubble, 0, side)
        self._messages.append(message)
        self._bubbles[message.id] = bubble

    def _maximum_text_width(self) -> int:
        available = self.viewport().width() - 40  # Margins of the content
        return max(120, min(_MAX_TEXT_WIDTH, round(available * 0.76) - 2 * _BUBBLE_PADDING))

    def _on_scrolled(self, value: int) -> None:
        was_at_end = self._follow
        self._follow = value >= self.verticalScrollBar().maximum() - _END_TOLERANCE
        if self._follow and not was_at_end:
            self.jump_button.hide()
            self.reached_end.emit()

    def _on_range_changed(self, _minimum: int, maximum: int) -> None:
        if self._distance_from_end is not None:
            self.verticalScrollBar().setValue(maximum - self._distance_from_end)
        elif self._follow:
            self.verticalScrollBar().setValue(maximum)

    def _release_anchor(self) -> None:
        self._distance_from_end = None

    def _place_jump_button(self) -> None:
        self.jump_button.adjustSize()
        self.jump_button.move(
            (self.width() - self.jump_button.width()) // 2,
            self.height() - self.jump_button.height() - 12,
        )
