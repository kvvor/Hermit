"""What is known about the connection, in a small window beside the status indicator."""

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from hermit.application import HermitApplication
from hermit.models.network import NetworkState, NetworkStatus, TcpState
from hermit.models.network_profile import ConnectionType, NetworkMode
from hermit.ui import strings
from hermit.ui.components.widgets import ElidedLabel, label, push_button, set_tooltip

_WIDTH = 352


def reticulum_state(status: NetworkStatus) -> str:
    """Whether Reticulum has a neighbour. Tor alone does not count."""
    if status.headline is NetworkState.INITIALIZING:
        return "Starting"
    if status.has_neighbours:
        return "Connected"
    if status.host.listening or status.lan.active:
        return "Ready, nobody connected"
    return "Connecting" if status.tcp.state is TcpState.CONNECTING else "Not connected"


def transport_text(status: NetworkStatus, connection: ConnectionType | None) -> str:
    if connection is ConnectionType.ONION_HOST:
        return strings.TRANSPORT_ONION
    if connection is ConnectionType.TCP_HOST:
        return strings.TRANSPORT_HOST
    if connection is ConnectionType.LAN or status.mode is NetworkMode.LOCAL_ONLY:
        return strings.TRANSPORT_LOCAL
    if status.mode is NetworkMode.PRIVATE and status.uses_tor:
        endpoint = (status.tcp.endpoint or "").rpartition(":")[0]
        return strings.TRANSPORT_ONION if endpoint.endswith(".onion") else "Tor"
    return strings.TRANSPORTS[status.transport]


def connection_facts(app: HermitApplication, status: NetworkStatus) -> list[tuple[str, str]]:
    """Only what is really the case in this session, not what the settings say."""
    profile, settings = app.network_profile, app.settings.current
    is_tor, is_host = status.uses_tor, profile.is_host
    facts = [
        (strings.FACT_PROFILE, profile.display_name),
        (strings.FACT_MODE, strings.MODE_TAGS[profile.mode]),
        (strings.FACT_TRANSPORT, transport_text(status, profile.connection)),
    ]
    if is_tor:
        text = strings.TOR_STATES[status.tor.state]
        if not status.tor.is_connected and status.tor.progress:
            text = f"{text} ({status.tor.progress}%)"
        facts.append((strings.FACT_TOR, text))
    if profile.connection is ConnectionType.ONION_HOST:
        facts.append((strings.FACT_ONION, strings.onion_text(status.onion)))
    if status.tcp.endpoint and status.tcp.state is not TcpState.DISABLED:
        facts.append((strings.FACT_ENDPOINT, strings.short_endpoint(status.tcp.endpoint)))
    facts.append((strings.FACT_RETICULUM, reticulum_state(status)))
    if is_host:
        facts.append((strings.FACT_MEMBERS, str(status.host.members)))
    lan = strings.ENABLED if status.lan.enabled else strings.DISABLED
    facts.append((strings.FACT_DISCOVERY, strings.BLOCKED if is_tor else lan))
    if is_tor:
        facts.append((strings.FACT_DIRECT, strings.BLOCKED))
        facts.append((strings.FACT_KILL_SWITCH, strings.ACTIVE))
    facts.append(
        (
            strings.FACT_ANNOUNCEMENTS,
            strings.AUTOMATIC if settings.auto_announce else strings.MANUAL_ONLY,
        )
    )
    receipts = strings.ENABLED if settings.send_read_receipts else strings.DISABLED
    facts.append((strings.FACT_RECEIPTS, receipts))
    return facts


def privacy_note(status: NetworkStatus, connection: ConnectionType | None) -> str:
    if status.uses_tor:
        return strings.NOTE_TOR
    if connection is ConnectionType.TCP_HOST:
        return strings.NOTE_HOST
    if status.tcp.state is not TcpState.DISABLED:
        return strings.NOTE_DIRECT
    return strings.NOTE_LOCAL if status.lan.enabled else ""


class ConnectionPanel(QFrame):
    """Closes when the user clicks somewhere else or presses Escape."""

    settings_requested = Signal()
    retry_requested = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget, app: HermitApplication) -> None:
        super().__init__(parent, Qt.WindowType.Popup, objectName="panel")
        self._app = app
        self.setFixedWidth(_WIDTH)
        self.setAccessibleName(strings.CONNECTION_DETAILS)
        self.facts: dict[str, str] = {}
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(16)
        self._grid.setVerticalSpacing(5)
        self._grid.setColumnStretch(1, 1)
        self._labels: list[tuple[QLabel, QLabel]] = []
        self.note = label(role="small", wrap=True)
        self.settings_button = push_button(strings.NETWORK_SETTINGS)
        self.settings_button.clicked.connect(self._open_settings)
        self.retry_button = push_button(strings.RETRY_CONNECTION, icon="refresh")
        self.retry_button.clicked.connect(self.retry_requested)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.settings_button)
        buttons.addWidget(self.retry_button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(label(strings.CONNECTION_DETAILS, "section"))
        layout.addLayout(self._grid)
        layout.addWidget(self.note)
        layout.addLayout(buttons)

    def set_status(self, status: NetworkStatus) -> None:
        facts = connection_facts(self._app, status)
        while len(self._labels) < len(facts):
            row = len(self._labels)
            pair = (label(role="secondary"), ElidedLabel())
            self._labels.append(pair)
            self._grid.addWidget(pair[0], row, 0)
            self._grid.addWidget(pair[1], row, 1)
        for position, (name, value) in enumerate(self._labels):
            is_used = position < len(facts)
            name.setText(facts[position][0] if is_used else "")
            value.setText(facts[position][1] if is_used else "")
            set_tooltip(value, value.text())
            name.setVisible(is_used)
            value.setVisible(is_used)
        self.facts = dict(facts)
        note = privacy_note(status, self._app.network_profile.connection)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.retry_button.setVisible(
            status.headline in (NetworkState.BLOCKED, NetworkState.TCP_DISCONNECTED)
        )
        self._fit()

    def _fit(self) -> None:
        self.layout().activate()
        bottom = self.geometry().bottom()
        height = self.layout().totalHeightForWidth(_WIDTH)
        if height < 0:  # No text that could be wrapped.
            height = self.layout().totalSizeHint().height()
        self.setFixedHeight(height)
        if self.isVisible():
            self.move(self.x(), bottom - height + 1)

    def open_above(self, widget: QWidget) -> None:
        """Show the panel above a widget, but always completely on the screen."""
        self._fit()
        corner = widget.mapToGlobal(QPoint(0, 0))
        screen = widget.screen().availableGeometry()
        top = max(screen.top() + 4, corner.y() - self.height() - 8)
        left = min(max(corner.x() - 6, screen.left() + 4), screen.right() - self.width() - 4)
        self.move(left, top)
        self.show()
        self.settings_button.setFocus()

    def _open_settings(self) -> None:
        self.close()
        self.settings_requested.emit()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self.closed.emit()
