"""The quotation of another message, in a bubble and above the message input."""

import math
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QEnterEvent,
    QFont,
    QFontMetrics,
    QPainter,
    QPaintEvent,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy

from hermit.models.message import Original
from hermit.ui import strings
from hermit.ui.components.widgets import set_tooltip
from hermit.ui.theme import COLORS, sans

_BAR = 3
_LEFT, _RIGHT, _VERTICAL = 11, 10, 6
_MAX_LINES = 2
#: A quotation alone does not make a bubble wider than this.
_NATURAL_WIDTH = 340


@dataclass(frozen=True, slots=True)
class QuoteContent:
    """What is shown. All texts can come from others and are only drawn as plain text."""

    title: str
    text: str
    tooltip: str = ""
    #: False for a text that nobody but the author of the reply vouches for, and for remarks.
    is_original: bool = True
    title_tint: str = COLORS.accent_bright


def content_of(original: Original) -> str:
    return original.excerpt or original.note or strings.NO_TEXT


class QuoteBlock(QAbstractButton):
    """Title and at most two lines of text. It is a button, so it works with the keyboard.

    Without anything to go to, it only shows the text.
    """

    def __init__(self, *, is_on_outgoing: bool = False) -> None:
        super().__init__()
        self._content = QuoteContent("", "")
        self._background = COLORS.quote_out if is_on_outgoing else COLORS.quote
        self._muted = COLORS.text_on_bubble_out if is_on_outgoing else COLORS.text_secondary
        self._lines: list[str] = []
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.set_target(False)

    @property
    def content(self) -> QuoteContent:
        return self._content

    @property
    def lines(self) -> list[str]:
        """The text as it is shown now."""
        return self._lines

    def set_content(self, content: QuoteContent) -> None:
        if content == self._content:
            return
        self._content = content
        set_tooltip(self, content.tooltip)
        self.setAccessibleName(f"{content.title} {content.text}".strip())
        self.fit(self.width())

    def set_target(self, exists: bool) -> None:
        """Whether a click leads to the original."""
        self.setEnabled(exists)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if exists else Qt.FocusPolicy.NoFocus)
        shape = Qt.CursorShape.PointingHandCursor if exists else Qt.CursorShape.ArrowCursor
        self.setCursor(shape)

    def natural_width(self, maximum: int) -> int:
        """How much room the content wants."""
        title = QFontMetrics(self._title_font()).horizontalAdvance(self._content.title)
        text = QFontMetrics(self._text_font()).horizontalAdvance(self._content.text)
        return min(maximum, _NATURAL_WIDTH, max(title, text) + _LEFT + _RIGHT + 2)

    def fit(self, width: int) -> None:
        width = max(width, 60)
        self._lines = self._wrap(width - _LEFT - _RIGHT)
        height = 2 * _VERTICAL + len(self._lines) * self._line_height(self._text_font())
        if self._content.title:
            height += self._line_height(self._title_font()) + 1
        self.setFixedSize(width, height)
        self.update()

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def enterEvent(self, event: QEnterEvent) -> None:
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        super().leaveEvent(event)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect())
        painter.setPen(Qt.PenStyle.NoPen)
        is_hovered = self.isEnabled() and self.underMouse()
        painter.setBrush(QColor(COLORS.quote_hover if is_hovered else self._background))
        painter.drawRoundedRect(area, 6, 6)
        # The bar follows the rounded corners of the area.
        painter.setClipRect(QRectF(0, 0, _BAR, area.height()))
        painter.setBrush(
            QColor(COLORS.accent if self._content.is_original else COLORS.accent_muted)
        )
        painter.drawRoundedRect(QRectF(0, 0, 12, area.height()), 6, 6)
        painter.setClipping(False)
        if self.hasFocus():
            painter.setPen(QColor(COLORS.border_focus))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(area.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        self._paint_text(painter)
        painter.end()

    def _paint_text(self, painter: QPainter) -> None:
        room = self.width() - _LEFT - _RIGHT
        top = float(_VERTICAL)
        if self._content.title:
            font = self._title_font()
            metrics = QFontMetrics(font)
            painter.setFont(font)
            painter.setPen(QColor(self._content.title_tint))
            title = metrics.elidedText(self._content.title, Qt.TextElideMode.ElideRight, room)
            painter.drawText(QPointF(_LEFT, top + metrics.ascent()), title)
            top += self._line_height(font) + 1
        font = self._text_font()
        metrics = QFontMetrics(font)
        painter.setFont(font)
        painter.setPen(QColor(self._muted))
        for line in self._lines:
            painter.drawText(QPointF(_LEFT, top + metrics.ascent()), line)
            top += self._line_height(font)

    def _wrap(self, width: int) -> list[str]:
        """Break the text into lines. The last one is shortened if there is more."""
        text, font = self._content.text, self._text_font()
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout = QTextLayout(text, font)
        layout.setTextOption(option)
        # Positions in Qt count UTF-16 units. An emoji is one character here, but two there.
        units = text.encode("utf-16-le")
        lines: list[str] = []
        layout.beginLayout()
        while len(lines) < _MAX_LINES:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            start = line.textStart()
            end = start + line.textLength()
            if len(lines) == _MAX_LINES - 1:
                end = len(units) // 2
            lines.append(units[2 * start : 2 * end].decode("utf-16-le", "ignore").strip())
        layout.endLayout()
        if lines:
            metrics = QFontMetrics(font)
            lines[-1] = metrics.elidedText(lines[-1], Qt.TextElideMode.ElideRight, width)
        return lines

    def _title_font(self) -> QFont:
        return sans(12, QFont.Weight.DemiBold)

    def _text_font(self) -> QFont:
        font = sans(13)
        font.setItalic(not self._content.is_original)
        return font

    @staticmethod
    def _line_height(font: QFont) -> int:
        return math.ceil(QFontMetrics(font).lineSpacing())
