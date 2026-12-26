"""Truthful display of the network status."""

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QWidget

from hermit.models.network import NetworkState, NetworkStatus
from hermit.models.network_profile import NetworkMode, NetworkProfile
from hermit.ui import icons, strings
from hermit.ui.components.widgets import ElidedLabel, set_tooltip
from hermit.ui.theme import COLORS

_BROKEN = (NetworkState.ERROR, NetworkState.BLOCKED, NetworkState.JOIN_REFUSED)
_IN_PROGRESS = (
    NetworkState.INITIALIZING,
    NetworkState.TOR_CONNECTING,
    NetworkState.TCP_CONNECTING,
    NetworkState.JOINING,
)


def status_color(status: NetworkStatus) -> str:
    """Green only if another node was actually observed."""
    if status.headline in _BROKEN:
        return COLORS.error
    if status.has_evidence_of_peers:
        return COLORS.connected
    return COLORS.connecting if status.headline in _IN_PROGRESS else COLORS.disconnected


class StatusDot(QWidget):
    """Filled if there is a connection to another node, otherwise only an outline."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(10, 10)
        self._color, self._filled = COLORS.connecting, False

    def set_status(self, status: NetworkStatus) -> None:
        self._color, self._filled = status_color(status), status.has_evidence_of_peers
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(self._color), 1.6))
        if self._filled:
            painter.setBrush(QColor(self._color))
        painter.drawEllipse(QRectF(1.5, 1.5, 7, 7))
        painter.end()


MODE_ICONS = {
    NetworkMode.PUBLIC: "globe",
    NetworkMode.PRIVATE: "lock",
    NetworkMode.LOCAL_ONLY: "home",
}


class NetworkLabel(QWidget):
    """Name and kind of the open network. A private one is recognized by its lock and colour."""

    def __init__(self, profile: NetworkProfile) -> None:
        super().__init__()
        is_private = profile.mode is NetworkMode.PRIVATE
        tint = COLORS.accent_bright if is_private else COLORS.text_secondary
        icon = QLabel()
        icon.setPixmap(icons.icon(MODE_ICONS[profile.mode], 14, tint).pixmap(14, 14))
        self.name = ElidedLabel(role="network")
        self.kind = QLabel(strings.MODE_TAGS[profile.mode])
        self.kind.setProperty("role", "tag")
        self.kind.setProperty("private", is_private)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.name, 1)
        layout.addWidget(self.kind, 0, Qt.AlignmentFlag.AlignVCenter)
        self.set_name(profile.display_name)

    def set_name(self, name: str) -> None:
        self.name.setText(name)
        self.setAccessibleName(f"{strings.ACTIVE_NETWORK}: {name}, {self.kind.text()}")
        set_tooltip(self, name)


class StatusView(QWidget):
    """The state in two lines. In the sidebar it opens the connection details."""

    clicked = Signal()

    def __init__(self, *, clickable: bool = False) -> None:
        super().__init__()
        self._is_clickable = clickable
        if clickable:
            self.setObjectName("status")
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._dot = StatusDot()
        self.headline = ElidedLabel()
        self.detail = ElidedLabel(role="small")
        layout = QGridLayout(self)
        margin = 6 if clickable else 0
        layout.setContentsMargins(margin, margin // 2, margin, margin // 2)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(1)
        layout.addWidget(self._dot, 0, 0)
        layout.addWidget(self.headline, 0, 1)
        layout.addWidget(self.detail, 1, 1)
        layout.setColumnStretch(1, 1)
        self.set_status(NetworkStatus())

    def set_status(self, status: NetworkStatus) -> None:
        headline, detail = strings.network_headline(status), strings.network_detail(status)
        self._dot.set_status(status)
        self.headline.setText(headline)
        self.detail.setText(detail)
        self.setAccessibleName(f"{headline}. {detail}")
        set_tooltip(self, detail)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._is_clickable and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        keys = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
        if self._is_clickable and event.key() in keys:
            self.clicked.emit()
            return
        super().keyPressEvent(event)
