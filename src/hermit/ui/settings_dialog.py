"""Settings: profile, network, privacy, appearance, updates and information about Hermit."""

import PySide6
from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from hermit import APP_NAME, DISPLAY_VERSION
from hermit.application import HermitApplication, component_versions
from hermit.core.errors import HermitError
from hermit.models.network import NetworkStatus
from hermit.models.update import UpdateStatus
from hermit.ui import icons, strings
from hermit.ui.appearance import Appearance
from hermit.ui.components.atmosphere import GrainSurface
from hermit.ui.components.forms import caption, new_page, row, scrollable, show_result
from hermit.ui.components.widgets import CopyAddressButton, LogoLabel, label, push_button
from hermit.ui.network_page import NetworkPage
from hermit.ui.privacy_page import PrivacyPage
from hermit.ui.theme import COLORS
from hermit.ui.updates_page import UpdatesPage
from hermit.utils.validation import MAX_NAME_LENGTH

PROFILE, NETWORK, PRIVACY, APPEARANCE, UPDATES, ABOUT = range(6)
_SECTIONS = (
    (strings.SECTION_PROFILE, "user"),
    (strings.SECTION_NETWORK, "network"),
    (strings.SECTION_PRIVACY, "privacy"),
    (strings.SECTION_APPEARANCE, "appearance"),
    (strings.SECTION_UPDATES, "update"),
    (strings.SECTION_ABOUT, "info"),
)


class SettingsDialog(QDialog):
    restart_requested = Signal()
    #: The user wants to see the new version of Hermit.
    update_requested = Signal()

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
        # From the outside to the inside: moving a finished page into another widget costs time,
        # because Qt applies the style sheet to everything in it again.
        surface = GrainSurface(appearance, COLORS.sidebar)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(surface)
        columns = QHBoxLayout(surface)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(0)
        navigation = QWidget()
        navigation.setFixedWidth(192)
        side = QVBoxLayout(navigation)
        side.setContentsMargins(12, 16, 12, 16)
        side.addWidget(self.sections)
        columns.addWidget(navigation)
        self.pages = QStackedWidget()
        columns.addWidget(self.pages, 1)

        self.network = NetworkPage(app)
        self.network.restart_requested.connect(self.restart_requested)
        self.privacy = PrivacyPage(app)
        self.privacy.network_settings_requested.connect(lambda: self.show_page(NETWORK))
        self.updates = UpdatesPage(app)
        self.updates.update_requested.connect(self.update_requested)
        self.network.auto_announce_checkbox.toggled.connect(self.privacy.refresh)
        for page in (
            self._profile_page(),
            self.network,
            self.privacy,
            self._appearance_page(),
            self.updates,
            self._about_page(),
        ):
            area = scrollable()
            self.pages.addWidget(area)
            area.setWidget(page)
        # The selection and not the current row: screen readers only change the selection.
        self.sections.itemSelectionChanged.connect(self._show_selected_page)
        self.sections.setCurrentRow(PROFILE)

    def set_status(self, status: NetworkStatus) -> None:
        self.network.set_status(status)

    def set_update_status(self, status: UpdateStatus) -> None:
        self.updates.set_status(status)

    def show_page(self, section: int) -> None:
        self.sections.setCurrentRow(section)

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

        page, layout = new_page(strings.SECTION_PROFILE)
        layout.addWidget(caption(strings.DISPLAY_NAME, self.name_input))
        layout.addLayout(row(self.name_input, self.save_name_button, stretch_first=True))
        layout.addWidget(label(strings.DISPLAY_NAME_HINT, "small", wrap=True))
        layout.addWidget(self.name_note)
        layout.addSpacing(8)
        layout.addWidget(caption(strings.LXMF_ADDRESS))
        layout.addWidget(label(profile.lxmf_address, "address", selectable=True))
        layout.addLayout(row(self.copy_button))
        layout.addSpacing(12)
        layout.addWidget(caption(strings.IDENTITY_HASH))
        layout.addWidget(label(profile.identity_hash, "mono", selectable=True))
        layout.addWidget(label(strings.IDENTITY_NOTE, "small", wrap=True))
        layout.addStretch(1)
        return page

    def _appearance_page(self) -> QWidget:
        self.grain_checkbox = QCheckBox(strings.GRAIN, checked=self._appearance.grain)
        self.animation_checkbox = QCheckBox(
            strings.STARTUP_ANIMATION, checked=self._app.preferences.startup_animation
        )
        for checkbox in (self.grain_checkbox, self.animation_checkbox):
            checkbox.toggled.connect(self._apply_appearance)
        page, layout = new_page(strings.SECTION_APPEARANCE)
        layout.addWidget(self.grain_checkbox)
        layout.addWidget(label(strings.GRAIN_HINT, "small", wrap=True))
        layout.addSpacing(12)
        layout.addWidget(self.animation_checkbox)
        layout.addWidget(label(strings.STARTUP_ANIMATION_HINT, "small", wrap=True))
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
        for position, (name, version) in enumerate(
            (component_versions() | {"Qt for Python": PySide6.__version__}).items()
        ):
            versions.addWidget(label(name, "secondary"), position, 0)
            versions.addWidget(label(version, "mono", selectable=True), position, 1)

        page, layout = new_page(strings.SECTION_ABOUT)
        layout.addLayout(heading)
        layout.addSpacing(12)
        layout.addWidget(label(strings.EXPERIMENTAL, "notice", wrap=True))
        layout.addSpacing(12)
        layout.addLayout(versions)
        layout.addSpacing(12)
        layout.addWidget(caption(strings.DATA_DIRECTORY))
        path = QLineEdit(str(self._app.paths.root), readOnly=True)
        path.setProperty("role", "mono")
        path.setAccessibleName(strings.DATA_DIRECTORY)
        layout.addWidget(path)
        layout.addLayout(row(self.open_directory_button))
        layout.addStretch(1)
        return page

    # --- Actions ----------------------------------------------------------------------------------

    def _save_name(self) -> None:
        try:
            settings = self._app.update_settings(display_name=self.name_input.text())
        except HermitError as exc:
            show_result(self.name_note, exc.user_message, ok=False)
            return
        self.name_input.setText(settings.display_name)
        show_result(self.name_note, strings.SAVED, ok=True)

    def _apply_appearance(self) -> None:
        grain = self.grain_checkbox.isChecked()
        self._appearance.set_grain(grain)
        self._app.update_preferences(
            grain_enabled=grain, startup_animation=self.animation_checkbox.isChecked()
        )

    def _open_data_directory(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._app.paths.root)))
