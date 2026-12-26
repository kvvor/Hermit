"""Messages above the conversation about something that the user should know or decide."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from hermit.models.access import JoinState
from hermit.models.network import NetworkState, NetworkStatus
from hermit.ui import icons, strings
from hermit.ui.components.widgets import label, push_button
from hermit.ui.theme import COLORS


class _TopNotice(QWidget):
    """A framed title and text with buttons at the right."""

    def __init__(self, icon: str, *buttons: QPushButton) -> None:
        super().__init__()
        self.title = label(role="section", wrap=True)
        self.text = label(role="secondary", wrap=True)
        self.details = label(role="small", wrap=True)
        picture = label()
        picture.setPixmap(icons.icon(icon, 20, COLORS.connecting).pixmap(20, 20))
        texts = QVBoxLayout()
        texts.setSpacing(3)
        for text in (self.title, self.text, self.details):
            texts.addWidget(text)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for button in buttons:
            actions.addWidget(button)
        actions.addStretch(1)
        texts.addSpacing(4)
        texts.addLayout(actions)
        frame = QFrame(objectName="warning")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        column = QVBoxLayout()
        column.addWidget(picture)
        column.addStretch(1)
        row.addLayout(column)
        row.addLayout(texts, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 4)
        layout.addWidget(frame)

    def show_texts(self, title: str, text: str, details: str = "") -> None:
        self.title.setText(title)
        self.text.setText(text)
        self.details.setText(details)
        self.details.setVisible(bool(details))


class ConnectionNotice(_TopNotice):
    """Why nothing is sent although Hermit runs. Hidden while everything is normal."""

    retry_requested = Signal()
    settings_requested = Signal()
    invitation_requested = Signal()

    def __init__(self, network_name: str) -> None:
        self.retry_button = push_button(strings.RETRY_CONNECTION, icon="refresh")
        self.settings_button = push_button(strings.NETWORK_SETTINGS)
        self.invitation_button = push_button(strings.USE_ANOTHER_INVITATION, icon="key")
        super().__init__("privacy", self.retry_button, self.invitation_button, self.settings_button)
        self._network_name = network_name
        self.retry_button.clicked.connect(self.retry_requested)
        self.settings_button.clicked.connect(self.settings_requested)
        self.invitation_button.clicked.connect(self.invitation_requested)

    def set_status(self, status: NetworkStatus) -> None:
        headline = status.headline
        match headline:
            case NetworkState.BLOCKED:
                self.show_texts(
                    strings.BLOCKED_TITLE, strings.BLOCKED_TEXT, status.tor.problem or ""
                )
            case NetworkState.JOINING:
                if status.joining.state is JoinState.WAITING_FOR_APPROVAL:
                    self.show_texts(strings.WAITING_TITLE, strings.WAITING_TEXT)
                else:
                    self.show_texts(
                        strings.JOINING_TITLE.format(name=self._network_name),
                        strings.JOINING_TEXT,
                        status.joining.problem or "",
                    )
            case NetworkState.JOIN_REFUSED:
                self.show_texts(strings.REFUSED_TITLE, strings.refusal_text(status))
        self.retry_button.setVisible(headline is not NetworkState.JOIN_REFUSED)
        self.invitation_button.setVisible(headline is NetworkState.JOIN_REFUSED)
        self.setVisible(
            headline in (NetworkState.BLOCKED, NetworkState.JOINING, NetworkState.JOIN_REFUSED)
        )


class RequestsNotice(_TopNotice):
    """People wait for a decision of this user, who hosts the network."""

    review_requested = Signal()

    def __init__(self) -> None:
        self.review_button = push_button(strings.REVIEW_REQUESTS, icon="users")
        super().__init__("users", self.review_button)
        self.review_button.clicked.connect(self.review_requested)
        self.text.hide()

    def set_pending(self, count: int) -> None:
        self.show_texts(strings.pending_text(count), "")
        self.setVisible(count > 0)
