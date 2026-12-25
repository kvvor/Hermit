"""Message input."""

import math

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QResizeEvent
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QToolButton, QVBoxLayout, QWidget

from hermit.ui import icons, strings
from hermit.ui.components.widgets import label, set_tooltip
from hermit.ui.theme import COLORS

_MAX_LINES = 7
_VERTICAL_PADDING = 24
_BUTTON = 40


class ComposerEdit(QPlainTextEdit):
    """Enter submits, Shift+Enter starts a new line. The height follows the text."""

    submitted = Signal()

    def __init__(self) -> None:
        super().__init__(objectName="composer")
        self.setPlaceholderText(strings.TYPE_MESSAGE)
        self.setAccessibleName(strings.TYPE_MESSAGE)
        self.setTabChangesFocus(True)
        self.textChanged.connect(self.adjust_height)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            super().keyPressEvent(event)
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.insertPlainText("\n")
            self.ensureCursorVisible()
        elif not event.isAutoRepeat():
            self.submitted.emit()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.adjust_height()

    def adjust_height(self) -> None:
        # The document of a QPlainTextEdit measures its height in lines, not in pixels.
        lines = min(_MAX_LINES, max(1, round(self.document().size().height())))
        height = math.ceil(lines * self.fontMetrics().lineSpacing()) + _VERTICAL_PADDING
        height = max(_BUTTON, height)
        if height != self.height():
            self.setFixedHeight(height)
        needs_bar = self.document().size().height() > _MAX_LINES
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
            if needs_bar
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )


class Composer(QWidget):
    submitted = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.edit = ComposerEdit()
        self.error = label(role="error", wrap=True)
        self.error.hide()
        self.send = QToolButton()
        self.send.setProperty("variant", "send")
        self.send.setIcon(icons.icon("send", 20, COLORS.text_on_accent))
        self.send.setIconSize(QSize(20, 20))
        self.send.setFixedSize(_BUTTON, _BUTTON)
        self.send.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.send.setAccessibleName(strings.SEND)
        set_tooltip(self.send, strings.SEND)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(self.edit, 1)
        row.addWidget(self.send, 0, Qt.AlignmentFlag.AlignBottom)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 4, 20, 16)
        layout.setSpacing(6)
        layout.addWidget(self.error)
        layout.addLayout(row)

        self.edit.submitted.connect(self._submit)
        self.send.clicked.connect(self._submit)
        self.edit.textChanged.connect(self._on_text_changed)
        self._on_text_changed()

    def text(self) -> str:
        return self.edit.toPlainText()

    def set_text(self, text: str) -> None:
        self.edit.setPlainText(text)
        cursor = self.edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.edit.setTextCursor(cursor)

    def show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(bool(text))

    def _submit(self) -> None:
        if self.text().strip():
            self.submitted.emit(self.text())

    def _on_text_changed(self) -> None:
        self.send.setEnabled(bool(self.text().strip()))
        self.show_error("")
