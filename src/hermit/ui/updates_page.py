"""The updates page of the settings."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from hermit import APP_NAME, DISPLAY_VERSION
from hermit.application import HermitApplication
from hermit.models.network_profile import NetworkMode
from hermit.models.update import Channel, CheckInterval, UpdateState, UpdateStatus
from hermit.ui import strings
from hermit.ui.components.forms import ComboBox, Section, divided, field, new_page, row
from hermit.ui.components.widgets import label, push_button, set_style_property
from hermit.ui.formatting import date_and_time
from hermit.ui.update_dialog import ReleaseHistoryDialog


class UpdatesPage(QWidget):
    """Every change is saved at once and used without a restart."""

    #: The user wants to see the new version.
    update_requested = Signal()

    def __init__(self, app: HermitApplication) -> None:
        super().__init__(objectName="transparent")
        assert app.updates is not None
        self._app, self._service = app, app.updates
        page, layout = new_page(strings.SECTION_UPDATES)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        for section in (
            self._version_section(),
            self._preferences_section(),
            self._network_section(),
            self._history_section(),
        ):
            layout.addWidget(section)
        layout.addStretch(1)
        self.set_status(self._service.status)

    # --- Sections ---------------------------------------------------------------------------------

    def _version_section(self) -> QWidget:
        self.state = label(role="secondary", wrap=True)
        self.check_button = push_button(strings.CHECK_FOR_UPDATES, icon="refresh")
        self.check_button.clicked.connect(self._check)
        self.show_button = push_button(strings.SHOW_UPDATE, "primary", "update")
        self.show_button.clicked.connect(self.update_requested)
        section = Section(strings.CURRENT_VERSION)
        section.body.addWidget(label(f"{APP_NAME} {DISPLAY_VERSION}", selectable=True))
        section.body.addWidget(self.state)
        section.body.addSpacing(4)
        section.body.addLayout(row(self.show_button, self.check_button))
        return section

    def _preferences_section(self) -> QWidget:
        preferences = self._app.preferences
        self.checks = QCheckBox(strings.AUTOMATIC_CHECKS, checked=preferences.update_checks)
        self.download = QCheckBox(strings.AUTOMATIC_DOWNLOAD, checked=preferences.update_download)
        self.notify = QCheckBox(strings.NOTIFY_UPDATES, checked=preferences.update_notify)
        self.channel, self.interval = ComboBox(), ComboBox()
        for channel in Channel:
            self.channel.addItem(strings.CHANNELS[channel], channel)
        self.channel.setCurrentIndex(self.channel.findData(preferences.update_channel))
        for interval in CheckInterval:
            self.interval.addItem(strings.CHECK_INTERVALS[interval], interval)
        self.interval.setCurrentIndex(self.interval.findData(preferences.update_interval))
        self.channel_hint = label(role="small", wrap=True)
        self._show_choices()

        self.checks.toggled.connect(self._save_checks)
        self.download.toggled.connect(lambda enabled: self._save(update_download=enabled))
        self.notify.toggled.connect(lambda enabled: self._save(update_notify=enabled))
        self.channel.activated.connect(
            lambda _: self._save(update_channel=self.channel.currentData())
        )
        self.interval.activated.connect(
            lambda _: self._save(update_interval=self.interval.currentData())
        )
        section = divided(strings.UPDATE_PREFERENCES)
        for checkbox in (self.checks, self.download):
            section.body.addWidget(checkbox)
        section.body.addWidget(label(strings.AUTOMATIC_DOWNLOAD_HINT, "small", wrap=True))
        section.body.addWidget(self.notify)
        section.body.addSpacing(4)
        lists = QHBoxLayout()
        lists.setSpacing(12)
        lists.addLayout(field(strings.UPDATE_CHANNEL, self.channel), 1)
        lists.addLayout(field(strings.CHECK_FREQUENCY, self.interval), 1)
        section.body.addLayout(lists)
        section.body.addWidget(self.channel_hint)
        return section

    def _network_section(self) -> QWidget:
        self.transport = label()
        values = QGridLayout()
        values.setHorizontalSpacing(24)
        values.setVerticalSpacing(4)
        values.setColumnStretch(1, 1)
        for number, (name, value) in enumerate(
            (
                (strings.UPDATE_CONNECTION, label(strings.FOLLOWS_POLICY)),
                (strings.CURRENT_TRANSPORT, self.transport),
            )
        ):
            values.addWidget(label(name, "secondary"), number, 0)
            values.addWidget(value, number, 1)
        self.privacy = label(role="small", wrap=True)
        self.consent = QCheckBox(
            strings.ALLOW_UPDATES, checked=self._app.settings.current.updates_allowed
        )
        self.consent.toggled.connect(self._save_consent)
        consent_hint = label(strings.ALLOW_UPDATES_HINT, "small", wrap=True)
        section = divided(strings.NETWORK_PRIVACY)
        section.body.addLayout(values)
        section.body.addWidget(self.privacy)
        section.body.addSpacing(4)
        for widget in (self.consent, consent_hint):
            section.body.addWidget(widget)
            widget.setVisible(self._app.network_profile.mode is NetworkMode.PRIVATE)
        return section

    def _history_section(self) -> QWidget:
        self.last_check = label()
        self.history_button = push_button(strings.VIEW_HISTORY, icon="history")
        self.history_button.clicked.connect(self._show_history)
        section = divided(strings.LAST_CHECK)
        section.body.addWidget(self.last_check)
        section.body.addSpacing(4)
        section.body.addLayout(row(self.history_button))
        return section

    # --- State ------------------------------------------------------------------------------------

    def set_status(self, status: UpdateStatus) -> None:
        channel = self._app.preferences.update_channel
        self.state.setText(strings.update_state_text(status, channel))
        is_problem = status.check_error is not None and status.obstacle is None
        set_style_property(self.state, "role", "error" if is_problem else "secondary")
        can_check = status.obstacle is None and not status.is_busy
        self.check_button.setEnabled(can_check)
        self.show_button.setVisible(
            status.release is not None
            and status.obstacle is None
            and status.state is not UpdateState.CHECKING
        )
        self.transport.setText(strings.TRANSPORTS[status.transport])
        self.privacy.setText(strings.UPDATE_PRIVACY[status.transport])
        self.last_check.setText(
            date_and_time(status.last_success) if status.last_success else strings.NEVER
        )

    def _show_choices(self) -> None:
        hint = strings.CHANNEL_HINTS[self.channel.currentData()]
        self.channel_hint.setText(f"{hint} {strings.NO_DOWNGRADE}")
        self.interval.setEnabled(self.checks.isChecked())

    # --- Actions ----------------------------------------------------------------------------------

    def _check(self) -> None:
        self._service.check_now()

    def _save(self, **changes: object) -> None:
        # Whoever changes something here has also read what is written here.
        self._app.update_preferences(update_notice_seen=True, **changes)
        self._show_choices()
        self._service.settings_changed()

    def _save_checks(self, enabled: bool) -> None:
        self._save(update_checks=enabled)

    def _save_consent(self, allowed: bool) -> None:
        self._app.update_settings(updates_allowed=allowed)
        self._service.settings_changed()
        self.set_status(self._service.status)

    def _show_history(self) -> None:
        ReleaseHistoryDialog(self, self._service.status.history).open()
