"""Small building blocks used by several windows."""

import html

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QToolButton, QWidget

from hermit.ui import icons, strings
from hermit.ui.formatting import initials
from hermit.ui.theme import COLORS, sans

_COPIED_MS = 1800


def label(
    text: str = "", role: str = "", *, wrap: bool = False, selectable: bool = False
) -> QLabel:
    """Create a label. Text is never interpreted as HTML, because it may come from a peer."""
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setWordWrap(wrap)
    if role:
        widget.setProperty("role", role)
    if selectable:
        widget.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        widget.setCursor(Qt.CursorShape.IBeamCursor)
    return widget


def set_style_property(widget: QWidget, name: str, value: object) -> None:
    """Change a property that the style sheet depends on."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def set_tooltip(widget: QWidget, text: str) -> None:
    """Set a wrapped tooltip. Qt would interpret tags in a plain string."""
    widget.setToolTip(f"<p>{html.escape(text)}</p>" if text else "")


def push_button(text: str, variant: str = "", icon: str | None = None) -> QPushButton:
    button = QPushButton(text)
    button.setAutoDefault(False)
    if variant:
        button.setProperty("variant", variant)
    if icon:
        is_primary = variant == "primary"
        tint = COLORS.text_on_accent if is_primary else COLORS.text_secondary
        button.setIcon(icons.icon(icon, tint=tint))
        button.setIconSize(QSize(18, 18))
    return button


def icon_button(icon: str, tooltip: str) -> QToolButton:
    button = QToolButton()
    button.setIcon(icons.icon(icon))
    button.setIconSize(QSize(18, 18))
    button.setAccessibleName(tooltip)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    set_tooltip(button, tooltip)
    return button


def line() -> QFrame:
    frame = QFrame()
    frame.setProperty("role", "line")
    return frame


class ElidedLabel(QLabel):
    """One line of plain text that is shortened with an ellipsis if there is no room."""

    def __init__(self, text: str = "", role: str = "") -> None:
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)
        if role:
            self.setProperty("role", role)

    def minimumSizeHint(self) -> QSize:
        return QSize(20, super().minimumSizeHint().height())

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        painter.drawText(self.rect(), int(self.alignment()) | Qt.TextFlag.TextSingleLine, text)
        painter.end()


class CopyAddressButton(QPushButton):
    """Copies the canonical address and confirms it for a moment."""

    def __init__(self, address: str = "", variant: str = "") -> None:
        super().__init__(strings.COPY_ADDRESS)
        self.address = address
        self.setAutoDefault(False)
        self.setIconSize(QSize(18, 18))
        if variant:
            self.setProperty("variant", variant)
        self._timer = QTimer(self, singleShot=True, interval=_COPIED_MS)
        self._timer.timeout.connect(self._reset)
        self.clicked.connect(self._copy)
        self._reset()

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.address)
        self.setText(strings.COPIED)
        self.setIcon(icons.icon("check", tint=COLORS.accent_bright))
        self._timer.start()

    def _reset(self) -> None:
        self.setText(strings.COPY_ADDRESS)
        self.setIcon(icons.icon("copy"))


def draw_avatar(painter: QPainter, rect: QRectF, name: str, *, is_group: bool = False) -> None:
    """Draw initials in a circle, or in a square for a group. Pictures are never loaded."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(COLORS.accent_secondary), 1))
    painter.setBrush(QColor(COLORS.surface_elevated))
    shape = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    radius = shape.height() * (0.28 if is_group else 0.5)
    painter.drawRoundedRect(shape, radius, radius)
    painter.setPen(QColor(COLORS.accent_bright))
    painter.setFont(sans(round(rect.height() * 0.36), QFont.Weight.DemiBold))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, initials(name))
    painter.restore()


class Avatar(QWidget):
    def __init__(self, size: int, *, is_group: bool = False) -> None:
        super().__init__()
        self.setFixedSize(size, size)
        self._name = ""
        self._is_group = is_group

    def set_name(self, name: str) -> None:
        self._name = name
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        draw_avatar(painter, QRectF(self.rect()), self._name, is_group=self._is_group)
        painter.end()


class LogoLabel(QLabel):
    """The bundled logo, sharp at every display scale."""

    def __init__(self, size: int, opacity: float = 1.0) -> None:
        super().__init__()
        self._size, self._opacity = size, opacity
        self.setFixedSize(size, size)
        self.setAccessibleName("Hermit logo")

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.drawPixmap(0, 0, icons.logo(self._size, self.devicePixelRatioF()))
        painter.end()
