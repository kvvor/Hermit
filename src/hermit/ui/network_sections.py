"""Parts of the network page that depend on the transport and on the role in a network."""

from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QLineEdit, QProgressBar, QVBoxLayout

from hermit.application import HermitApplication
from hermit.models.network import NetworkState, NetworkStatus
from hermit.models.network_profile import ConnectionType, NetworkProfile, Transport
from hermit.models.tor import OnionState
from hermit.ui import strings
from hermit.ui.components.forms import ChoiceGroup, Section, caption, row
from hermit.ui.components.widgets import ElidedLabel, label, push_button, set_style_property
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.network_dialogs import CopyButton


class TransportChoice(Section):
    """Direct TCP or Tor. A choice that is impossible stays visible, with the reason."""

    changed = Signal()

    def __init__(
        self, transport: Transport, *, blocked: Transport | None = None, reason: str = ""
    ) -> None:
        super().__init__()
        self.choices = ChoiceGroup(
            [(t, strings.TRANSPORTS[t], strings.TRANSPORT_HINTS[t]) for t in Transport]
        )
        self.choices.select(transport)
        self.choices.group.buttonToggled.connect(lambda _, on: self.changed.emit() if on else None)
        self.reason = label(reason, "small", wrap=True)
        if blocked is not None:
            self.choices.buttons[blocked].setEnabled(False)
        self.body.addWidget(label(strings.CONNECTION_TRANSPORT, "field"))
        self.body.addWidget(self.choices)
        self.body.addWidget(self.reason)
        self.reason.setVisible(bool(reason))

    @property
    def value(self) -> Transport:
        value = self.choices.value
        assert isinstance(value, Transport)
        return value

    @property
    def is_tor(self) -> bool:
        return self.value is Transport.TOR


class TorProgress(QProgressBar):
    """How far Tor is, as Tor itself reports it. Hidden if it is not connecting."""

    def __init__(self) -> None:
        super().__init__(textVisible=False)
        self.setRange(0, 100)
        self.setAccessibleName(strings.CONNECTING_TO_TOR_NETWORK)

    def set_status(self, status: NetworkStatus) -> None:
        self.setValue(status.tor.progress)
        self.setVisible(status.headline is NetworkState.TOR_CONNECTING)


class ProtectionPanel(QFrame):
    """What the kill switch blocks. It cannot be switched off while Tor is used."""

    def __init__(self) -> None:
        super().__init__(objectName="banner")
        self.state = label(role="tag")
        heading = row(label(strings.KILL_SWITCH, "section"), self.state)
        facts = QGridLayout()
        facts.setHorizontalSpacing(24)
        facts.setVerticalSpacing(3)
        facts.setColumnStretch(1, 1)
        for position, (name, value) in enumerate(strings.KILL_SWITCH_FACTS):
            facts.addWidget(label(name, "small"), position, 0)
            facts.addWidget(label(value), position, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        layout.addLayout(heading)
        layout.addWidget(label(strings.KILL_SWITCH_TEXT, "small", wrap=True))
        layout.addLayout(facts)
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        """``False`` means that Tor is chosen, but this session still uses the old settings."""
        self.state.setText(strings.KILL_SWITCH_ACTIVE if active else strings.AFTER_RESTART)
        set_style_property(self.state, "private", active)


class OnionPanel(Section):
    """The onion service of a hosted network, and what others need to find it."""

    def __init__(self, app: HermitApplication, attempt: Callable[[Callable[[], object]], bool]):
        super().__init__()
        self._app, self._attempt = app, attempt
        profile = app.network_profile
        self._values: dict[str, ElidedLabel] = {}
        facts = QGridLayout()
        facts.setHorizontalSpacing(24)
        facts.setVerticalSpacing(4)
        facts.setColumnStretch(1, 1)
        for position, name in enumerate(
            (
                strings.STATUS,
                strings.FACT_TRANSPORT,
                strings.HOSTING,
                strings.NETWORK_ID,
                strings.VIRTUAL_PORT,
                strings.CONNECTED_CLIENTS,
            )
        ):
            self._values[name] = ElidedLabel()
            facts.addWidget(caption(name), position, 0)
            facts.addWidget(self._values[name], position, 1)
        self._values[strings.FACT_TRANSPORT].setText(strings.TRANSPORT_ONION)
        self._values[strings.NETWORK_ID].setText(profile.network_id or "")
        self._values[strings.VIRTUAL_PORT].setText(str(profile.port or ""))
        self.address = QLineEdit(readOnly=True)
        self.address.setProperty("role", "mono")
        self.problem = label(role="error", wrap=True)
        self.hosting_button = push_button(strings.STOP_HOSTING, icon="stop")
        self.hosting_button.clicked.connect(self._toggle_hosting)
        self.replace_button = push_button(strings.NEW_ONION_ADDRESS, "danger", "refresh")
        self.replace_button.clicked.connect(self._ask_to_replace)
        self.body.addLayout(facts)
        self.body.addWidget(caption(strings.ONION_ADDRESS, self.address))
        self.copy_button = CopyButton(strings.COPY_ADDRESS, self.address.text)
        self.body.addLayout(row(self.address, self.copy_button, stretch_first=True))
        self.body.addWidget(self.problem)
        self.body.addWidget(label(strings.ONION_NOTE, "small", wrap=True))
        self.body.addLayout(row(self.hosting_button, self.replace_button))
        self.set_status(app.network_status)

    def value(self, name: str) -> str:
        return self._values[name].text()

    def set_status(self, status: NetworkStatus) -> None:
        profile = self._app.network_profile
        onion = status.onion
        address = onion.address or self._app.profiles.get(profile.id).host or ""
        is_enabled = profile.hosting_enabled
        text = strings.ONION_STATES[OnionState.DISABLED]
        if is_enabled:
            text = strings.onion_text(onion)
        if is_enabled and status.uses_tor and not status.tor.is_connected:
            text = strings.network_headline(status)
        self._values[strings.STATUS].setText(text)
        self._values[strings.HOSTING].setText(strings.ENABLED if is_enabled else strings.DISABLED)
        self._values[strings.CONNECTED_CLIENTS].setText(str(status.host.members))
        if self.address.text() != address:
            self.address.setText(address)
            self.address.setCursorPosition(0)
        self.address.setPlaceholderText(strings.ADDRESS_NOT_CREATED)
        self.problem.setText(onion.problem or "")
        self.problem.setVisible(bool(onion.problem))
        self.hosting_button.setText(strings.STOP_HOSTING if is_enabled else strings.START_HOSTING)
        self.replace_button.setEnabled(bool(address))
        self.copy_button.setEnabled(bool(address))

    def _toggle_hosting(self) -> None:
        enabled = not self._app.network_profile.hosting_enabled
        if self._attempt(lambda: self._app.set_hosting(enabled)):
            self.set_status(self._app.network_status)

    def _ask_to_replace(self) -> None:
        dialog = ConfirmDialog(
            self.window(),
            strings.NEW_ONION_TITLE,
            strings.NEW_ONION_TEXT,
            strings.NEW_ONION_CONFIRM,
        )
        dialog.confirmed.connect(lambda _: self._attempt(self._app.replace_onion_address))
        dialog.open()


def transport_choice_of(profile: NetworkProfile) -> TransportChoice:
    """The choice for a private network, with everything that cannot work switched off."""
    match profile.connection:
        case ConnectionType.LAN:
            return TransportChoice(
                Transport.DIRECT, blocked=Transport.TOR, reason=strings.NO_TOR_ON_LAN
            )
        case ConnectionType.TCP_HOST:
            return TransportChoice(
                Transport.DIRECT, blocked=Transport.TOR, reason=strings.NO_TOR_FOR_HOST
            )
        case ConnectionType.ONION_HOST:
            return TransportChoice(
                Transport.TOR, blocked=Transport.DIRECT, reason=strings.ONION_NEEDS_TOR
            )
    if profile.is_onion:
        return TransportChoice(
            Transport.TOR, blocked=Transport.DIRECT, reason=strings.ONION_NEEDS_TOR
        )
    return TransportChoice(profile.transport)
