"""The button that announces the local address, and why it may not be possible right now."""

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from hermit.application import HermitApplication
from hermit.core.errors import HermitError
from hermit.models.network import NetworkStatus
from hermit.ui import strings
from hermit.ui.components.widgets import label, push_button, set_style_property


class AnnounceControl(QWidget):
    announced = Signal()

    def __init__(self, app: HermitApplication, text: str = strings.ANNOUNCE_NOW) -> None:
        super().__init__()
        self._app = app
        self._status = app.network_status
        self._result = ""
        self._has_failed = False
        self.button = push_button(text, icon="announce")
        self.button.clicked.connect(self._announce)
        self.note = label(role="small", wrap=True)
        line = QHBoxLayout()
        line.addWidget(self.button)
        line.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addLayout(line)
        layout.addWidget(self.note)
        #: Counts down the pause between two announcements.
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self.refresh)
        self.refresh()

    def set_status(self, status: NetworkStatus) -> None:
        self._status = status
        self.refresh()

    def refresh(self) -> None:
        reason = self._reason()
        self.button.setEnabled(not reason)
        pause = self._app.announce_pause
        if pause and not self._timer.isActive():
            self._timer.start()
        elif not pause:
            self._timer.stop()
        result = "error" if self._has_failed else "success"
        set_style_property(self.note, "role", result if self._result else "small")
        self.note.setText(" ".join(filter(None, (self._result, reason))))
        self.note.setVisible(bool(self.note.text()))

    def _reason(self) -> str:
        """Why nothing can be announced now. Empty if it is possible."""
        status = self._status
        if status.uses_tor and not status.tor.is_connected:
            return strings.ANNOUNCE_NEEDS_TOR
        if status.has_interface and not status.address_ready:
            return strings.PREPARING_ADDRESS
        if not status.has_neighbours:
            return strings.ANNOUNCE_NOBODY
        pause = self._app.announce_pause
        return strings.announce_again(pause) if pause else ""

    def _announce(self) -> None:
        try:
            self._app.announce()
        except HermitError as exc:
            self._result, self._has_failed = exc.user_message, True
        else:
            self._result, self._has_failed = f"{strings.ANNOUNCEMENT_SENT}.", False
            self.announced.emit()
        self.refresh()
