"""Truthful display of the network status."""

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QGridLayout, QWidget

from hermit.models.network import NetworkState, NetworkStatus
from hermit.ui import strings
from hermit.ui.components.widgets import ElidedLabel, set_tooltip
from hermit.ui.theme import COLORS


def status_color(status: NetworkStatus) -> str:
    """Green only if another node was actually observed."""
    if status.headline is NetworkState.ERROR:
        return COLORS.error
    if status.has_evidence_of_peers:
        return COLORS.connected
    if status.headline in (NetworkState.INITIALIZING, NetworkState.TCP_CONNECTING):
        return COLORS.connecting
    return COLORS.disconnected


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


class StatusView(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._dot = StatusDot()
        self.headline = ElidedLabel()
        self.detail = ElidedLabel(role="small")
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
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
