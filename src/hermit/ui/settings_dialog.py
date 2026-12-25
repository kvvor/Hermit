"""Settings: profile, network, appearance and information about the application."""

import PySide6
from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from hermit import APP_NAME, DISPLAY_VERSION
from hermit.application import HermitApplication, component_versions
from hermit.core.errors import HermitError
from hermit.models.network import NetworkStatus
from hermit.ui import icons, strings
from hermit.ui.appearance import Appearance
from hermit.ui.components.atmosphere import GrainSurface
from hermit.ui.components.status_view import StatusView
from hermit.ui.components.widgets import (
    CopyAddressButton,
    LogoLabel,
    label,
    line,
    push_button,
    set_style_property,
)
from hermit.ui.theme import COLORS
from hermit.utils.validation import MAX_NAME_LENGTH

PROFILE, NETWORK, APPEARANCE, ABOUT = range(4)
_SECTIONS = (
    (strings.SECTION_PROFILE, "user"),
    (strings.SECTION_NETWORK, "network"),
    (strings.SECTION_APPEARANCE, "appearance"),
    (strings.SECTION_ABOUT, "info"),
)


class SettingsDialog(QDialog):
    def __init__(
        self, parent: QWidget | None, app: HermitApplication, appearance: Appearance
    ) -> None:
        super().__init__(parent)
        self._app = app
        self._appearance = appearance
        self.setWindowTitle(strings.SETTINGS)
        self.setModal(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(740, 620)
        self.setMinimumSize(600, 420)

        self.sections = QListWidget(objectName="sections")
        self.sections.setFixedWidth(168)
        self.sections.setIconSize(QSize(18, 18))
        self.sections.setSpacing(1)
        self.sections.setAccessibleName(strings.SETTINGS)
        for text, icon in _SECTIONS:
            self.sections.addItem(QListWidgetItem(icons.icon(icon), text))
        self.pages = QStackedWidget()
        for page in (
            self._profile_page(),
            self._network_page(),
            self._appearance_page(),
            self._about_page(),
        ):
            self.pages.addWidget(_scrollable(page))
        # The selection and not the current row: screen readers only change the selection.
        self.sections.itemSelectionChanged.connect(self._show_selected_page)
        self.sections.setCurrentRow(PROFILE)

        navigation = QWidget()
        navigation.setFixedWidth(192)
        side = QVBoxLayout(navigation)
        side.setContentsMargins(12, 16, 12, 16)
        side.addWidget(self.sections)
        surface = GrainSurface(appearance, COLORS.sidebar)
        row = QHBoxLayout(surface)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(navigation)
        row.addWidget(self.pages, 1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(surface)
        self.set_status(app.network_status)

    def set_status(self, status: NetworkStatus) -> None:
        self.status_view.set_status(status)
        self.last_error.setText(status.error or status.tcp.last_error or strings.NONE)
        self.announce_button.setEnabled(status.has_interface and status.address_ready)
        if status.has_interface and not status.address_ready:
            self.announce_note.setText(strings.PREPARING_ADDRESS)
        elif self.announce_note.text() == strings.PREPARING_ADDRESS:
            self.announce_note.setText("")

    def _show_selected_page(self) -> None:
        for index in self.sections.selectedIndexes():
            self.pages.setCurrentIndex(index.row())

    # --- Pages ------------------------------------------------------------------------------------

    def _profile_page(self) -> QWidget:
        profile = self._app.profile
        self.name_input = QLineEdit(profile.display_name)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.name_input.returnPressed.connect(self._save_name)
        self.save_name_button = push_button(strings.SAVE)
        self.save_name_button.clicked.connect(self._save_name)
        self.name_note = label(role="success", wrap=True)
        self.name_input.textChanged.connect(lambda: self.name_note.setText(""))
        self.copy_button = CopyAddressButton(profile.lxmf_address)

        page, layout = _page(strings.SECTION_PROFILE)
        layout.addWidget(_caption(strings.DISPLAY_NAME, self.name_input))
        layout.addLayout(_row(self.name_input, self.save_name_button, stretch_first=True))
        layout.addWidget(label(strings.DISPLAY_NAME_HINT, "small", wrap=True))
        layout.addWidget(self.name_note)
        layout.addSpacing(8)
        layout.addWidget(_caption(strings.LXMF_ADDRESS))
        layout.addWidget(label(profile.lxmf_address, "address", selectable=True))
        layout.addLayout(_row(self.copy_button))
        layout.addSpacing(12)
        layout.addWidget(_caption(strings.IDENTITY_HASH))
        layout.addWidget(label(profile.identity_hash, "mono", selectable=True))
        layout.addWidget(label(strings.IDENTITY_NOTE, "small", wrap=True))
        layout.addStretch(1)
        return page

    def _network_page(self) -> QWidget:
        settings = self._app.settings.current
        self.lan_checkbox = QCheckBox(strings.LAN_ENABLE, checked=settings.lan_enabled)
        self.tcp_checkbox = QCheckBox(strings.TCP_ENABLE, checked=settings.tcp_enabled)
        self.host_input = QLineEdit(settings.tcp_host, placeholderText="node.example.org")
        self.port_input = QLineEdit(
            str(settings.tcp_port) if settings.tcp_port else "", placeholderText="4242"
        )
        self.port_input.setFixedWidth(110)
        self.apply_button = push_button(strings.APPLY, "primary")
        self.apply_button.clicked.connect(self._apply_network)
        self.network_note = label(role="success", wrap=True)
        self.restart_notice = label(strings.RESTART_NOTICE, "notice", wrap=True)
        for field in (self.host_input, self.port_input):
            field.setEnabled(settings.tcp_enabled)
            field.returnPressed.connect(self._apply_network)
            field.textChanged.connect(self._clear_network_note)
            self.tcp_checkbox.toggled.connect(field.setEnabled)
        for checkbox in (self.lan_checkbox, self.tcp_checkbox):
            checkbox.toggled.connect(self._clear_network_note)

        self.status_view = StatusView()
        self.last_error = label(role="small", wrap=True, selectable=True)
        self.announce_button = push_button(strings.ANNOUNCE, icon="announce")
        self.announce_button.clicked.connect(self._announce)
        self.announce_note = label(role="small", wrap=True)

        endpoint = QGridLayout()
        endpoint.setHorizontalSpacing(8)
        endpoint.setVerticalSpacing(4)
        endpoint.addWidget(_caption(strings.TCP_HOST, self.host_input), 0, 0)
        endpoint.addWidget(_caption(strings.TCP_PORT, self.port_input), 0, 1)
        endpoint.addWidget(self.host_input, 1, 0)
        endpoint.addWidget(self.port_input, 1, 1)

        page, layout = _page(strings.SECTION_NETWORK)
        layout.addWidget(_caption(strings.CONNECTION_STATUS))
        layout.addWidget(self.status_view)
        layout.addSpacing(6)
        layout.addWidget(_caption(strings.LAST_ERROR))
        layout.addWidget(self.last_error)
        layout.addSpacing(8)
        layout.addWidget(line())
        layout.addSpacing(8)
        layout.addWidget(self.lan_checkbox)
        layout.addWidget(label(strings.LAN_HINT, "small", wrap=True))
        layout.addSpacing(8)
        layout.addWidget(self.tcp_checkbox)
        layout.addWidget(label(strings.TCP_HINT, "small", wrap=True))
        layout.addLayout(endpoint)
        layout.addSpacing(4)
        layout.addWidget(self.network_note)
        layout.addWidget(self.restart_notice)
        self.restart_notice.setVisible(self._app.restart_required)
        layout.addLayout(_row(self.apply_button))
        layout.addSpacing(8)
        layout.addWidget(line())
        layout.addSpacing(8)
        layout.addWidget(label(strings.ANNOUNCE_HINT, "small", wrap=True))
        layout.addLayout(_row(self.announce_button))
        layout.addWidget(self.announce_note)
        layout.addStretch(1)
        return page

    def _appearance_page(self) -> QWidget:
        self.grain_checkbox = QCheckBox(strings.GRAIN, checked=self._appearance.grain)
        self.motion_checkbox = QCheckBox(
            strings.REDUCE_MOTION, checked=self._appearance.reduce_motion
        )
        self.animation_checkbox = QCheckBox(
            strings.STARTUP_ANIMATION, checked=self._app.settings.current.startup_animation
        )
        for checkbox in (self.grain_checkbox, self.animation_checkbox, self.motion_checkbox):
            checkbox.toggled.connect(self._apply_appearance)
        page, layout = _page(strings.SECTION_APPEARANCE)
        layout.addWidget(self.grain_checkbox)
        layout.addWidget(label(strings.GRAIN_HINT, "small", wrap=True))
        layout.addSpacing(12)
        layout.addWidget(self.animation_checkbox)
        layout.addWidget(label(strings.STARTUP_ANIMATION_HINT, "small", wrap=True))
        layout.addSpacing(12)
        layout.addWidget(self.motion_checkbox)
        layout.addWidget(label(strings.REDUCE_MOTION_HINT, "small", wrap=True))
        layout.addStretch(1)
        return page

    def _about_page(self) -> QWidget:
        self.open_directory_button = push_button(strings.OPEN_DATA_DIRECTORY, icon="folder")
        self.open_directory_button.clicked.connect(self._open_data_directory)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addStretch()
        names.addWidget(label(APP_NAME, "brand"))
        names.addWidget(label(DISPLAY_VERSION, "mono", selectable=True))
        names.addStretch()
        heading = QHBoxLayout()
        heading.setSpacing(16)
        heading.addWidget(LogoLabel(72))
        heading.addLayout(names, 1)
        versions = QGridLayout()
        versions.setHorizontalSpacing(24)
        versions.setVerticalSpacing(4)
        versions.setColumnStretch(1, 1)
        for row, (name, version) in enumerate(
            (component_versions() | {"Qt for Python": PySide6.__version__}).items()
        ):
            versions.addWidget(label(name, "secondary"), row, 0)
            versions.addWidget(label(version, "mono", selectable=True), row, 1)

        page, layout = _page(strings.SECTION_ABOUT)
        layout.addLayout(heading)
        layout.addSpacing(12)
        layout.addWidget(label(strings.EXPERIMENTAL, "notice", wrap=True))
        layout.addSpacing(12)
        layout.addLayout(versions)
        layout.addSpacing(12)
        layout.addWidget(_caption(strings.DATA_DIRECTORY))
        path = QLineEdit(str(self._app.paths.root), readOnly=True)
        path.setProperty("role", "mono")
        path.setAccessibleName(strings.DATA_DIRECTORY)
        layout.addWidget(path)
        layout.addLayout(_row(self.open_directory_button))
        layout.addStretch(1)
        return page

    # --- Actions ----------------------------------------------------------------------------------

    def _save_name(self) -> None:
        try:
            settings = self._app.update_settings(display_name=self.name_input.text())
        except HermitError as exc:
            _show_result(self.name_note, exc.user_message, ok=False)
            return
        self.name_input.setText(settings.display_name)
        _show_result(self.name_note, strings.SAVED, ok=True)

    def _apply_network(self) -> None:
        changes: dict[str, object] = {
            "lan_enabled": self.lan_checkbox.isChecked(),
            "tcp_enabled": self.tcp_checkbox.isChecked(),
        }
        if self.tcp_checkbox.isChecked():
            # The service validates the text and stores the canonical form.
            changes |= {"tcp_host": self.host_input.text(), "tcp_port": self.port_input.text()}
        try:
            settings = self._app.update_settings(**changes)
        except HermitError as exc:
            _show_result(self.network_note, exc.user_message, ok=False)
            return
        if settings.tcp_enabled:
            self.host_input.setText(settings.tcp_host)
            self.port_input.setText(str(settings.tcp_port))
        _show_result(self.network_note, strings.SAVED, ok=True)
        self.restart_notice.setVisible(self._app.restart_required)

    def _clear_network_note(self) -> None:
        self.network_note.setText("")

    def _announce(self) -> None:
        try:
            self._app.announce()
        except HermitError as exc:
            self.announce_note.setText(exc.user_message)
        else:
            self.announce_note.setText(strings.ANNOUNCED)

    def _apply_appearance(self) -> None:
        grain, reduce_motion = self.grain_checkbox.isChecked(), self.motion_checkbox.isChecked()
        self._appearance.update(grain=grain, reduce_motion=reduce_motion)
        self._app.update_settings(
            grain_enabled=grain,
            reduce_motion=reduce_motion,
            startup_animation=self.animation_checkbox.isChecked(),
        )

    def _open_data_directory(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._app.paths.root)))


def _page(title: str) -> tuple[QWidget, QVBoxLayout]:
    page = QWidget(objectName="transparent")
    layout = QVBoxLayout(page)
    layout.setContentsMargins(20, 24, 28, 24)
    layout.setSpacing(6)
    layout.addWidget(label(title, "title"))
    layout.addSpacing(12)
    return page, layout


def _scrollable(page: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.viewport().setAutoFillBackground(False)
    area.setWidget(page)
    return area


def _caption(text: str, buddy: QWidget | None = None) -> QLabel:
    caption = label(text, "field")
    if buddy is not None:
        caption.setBuddy(buddy)
        buddy.setAccessibleName(text)
    return caption


def _row(*widgets: QWidget, stretch_first: bool = False) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(8)
    for position, widget in enumerate(widgets):
        row.addWidget(widget, 1 if stretch_first and position == 0 else 0)
    if not stretch_first:
        row.addStretch(1)
    return row


def _show_result(note: QLabel, text: str, *, ok: bool) -> None:
    set_style_property(note, "role", "success" if ok else "error")
    note.setText(text)
