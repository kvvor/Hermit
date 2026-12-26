"""The network page of the settings: which network is used, and how it is connected."""

import contextlib
from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QHideEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from hermit.application import HermitApplication
from hermit.config.public_nodes import load_public_nodes
from hermit.core.endpoint_check import TIMEOUT_SECONDS, EndpointCheck, EndpointResult
from hermit.core.errors import HermitError
from hermit.core.network_policy import check_endpoint
from hermit.models.network import NetworkStatus
from hermit.models.network_profile import (
    AccessMode,
    ConnectionType,
    NetworkMode,
    NetworkProfile,
    ProfileState,
    Transport,
)
from hermit.ui import icons, strings
from hermit.ui.access_dialogs import (
    AccessDialog,
    CreateInvitationDialog,
    ImportInvitationDialog,
    SharedInvitationDialog,
)
from hermit.ui.components.announce import AnnounceControl
from hermit.ui.components.forms import (
    ChoiceGroup,
    ComboBox,
    Notice,
    Section,
    caption,
    divided,
    field,
    new_page,
    row,
    show_result,
)
from hermit.ui.components.node_selector import NodeSelector
from hermit.ui.components.status_view import MODE_ICONS, StatusView
from hermit.ui.components.widgets import (
    ElidedLabel,
    label,
    line,
    push_button,
    set_tooltip,
)
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.formatting import date_and_time
from hermit.ui.network_dialogs import (
    CopyButton,
    CreateNetworkDialog,
    HostingFields,
    JoinNetworkDialog,
    LocalOnlyDialog,
    ManageProfilesDialog,
    NetworkCreatedDialog,
    PasswordDialog,
    ask_to_leave,
    ask_to_rotate_password,
    endpoint_row,
)
from hermit.ui.network_sections import (
    OnionPanel,
    ProtectionPanel,
    TorProgress,
    TransportChoice,
    transport_choice_of,
)
from hermit.utils.validation import validate_host, validate_port

#: Tor may have to start first, and an onion service takes longer than a direct connection.
_TOR_TEST_SECONDS = 90.0


class NetworkPage(QWidget):
    """Shows the open network profile.

    Choosing another network or mode only prepares the change. Hermit restarts after the user
    has confirmed it, because Reticulum cannot change its interfaces while it runs.
    """

    restart_requested = Signal()
    #: Comes from the thread of a test, with the test and its result.
    _endpoint_tested = Signal(object, object)

    def __init__(self, app: HermitApplication) -> None:
        super().__init__(objectName="transparent")
        self._test: EndpointCheck | None = None
        self._endpoint_tested.connect(self._show_test_result, Qt.ConnectionType.QueuedConnection)
        self._app = app
        #: The network that the user has chosen but not confirmed yet.
        self._chosen: NetworkProfile | None = None
        #: The two check boxes as they are with direct connections. Tor fixes both of them.
        self._direct = app.settings.current.tcp_enabled, app.settings.current.lan_enabled
        self._status = app.network_status

        page, layout = new_page(strings.SECTION_NETWORK)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        for section in (
            self._network_section(),
            self._status_section(),
            self._profiles_section(),
        ):
            layout.addWidget(section)
        self.connection_section = self._connection_section()
        self.announce_section = self._announce_section()
        for section in (self.connection_section, self.announce_section):
            layout.addWidget(section)
        layout.addWidget(self._advanced_section())
        layout.addStretch(1)
        self.refresh()
        self.set_status(self._status)

    # --- Construction -----------------------------------------------------------------------------

    def _network_section(self) -> QWidget:
        self.network_selector = ComboBox()
        self.network_selector.activated.connect(self._on_network_chosen)
        self.modes = ChoiceGroup(
            [(mode, strings.MODES[mode], strings.MODE_HINTS[mode]) for mode in NetworkMode]
        )
        self.modes.group.buttonClicked.connect(lambda _: self._on_mode_chosen())

        self.switch_button = push_button(strings.SWITCH_NETWORK, "primary")
        self.switch_button.clicked.connect(self._switch)
        self.keep_button = push_button(strings.CANCEL)
        self.keep_button.clicked.connect(self.refresh)
        self.switch_notice = Notice(self.keep_button, self.switch_button)

        section = Section()
        section.body.addLayout(field(strings.ACTIVE_NETWORK, self.network_selector))
        section.body.addSpacing(6)
        section.body.addWidget(label(strings.NETWORK_MODE, "field"))
        section.body.addWidget(self.modes)
        section.body.addWidget(self.switch_notice)
        return section

    def _status_section(self) -> QWidget:
        self.status_view = StatusView()
        self.tor_progress = TorProgress()
        self.last_error = label(role="small", wrap=True, selectable=True)
        section = divided(strings.CONNECTION_STATUS)
        section.body.addWidget(self.status_view)
        section.body.addWidget(self.tor_progress)
        section.body.addWidget(self.last_error)
        return section

    def _profiles_section(self) -> QWidget:
        self.create_button = push_button(strings.CREATE_NETWORK, icon="plus")
        self.create_button.clicked.connect(self.create_network)
        self.join_button = push_button(strings.JOIN_NETWORK, icon="key")
        self.join_button.clicked.connect(self.join_network)
        self.manage_button = push_button(strings.MANAGE_PROFILES)
        self.manage_button.clicked.connect(self.manage_profiles)
        section = divided(strings.NETWORK_PROFILES)
        section.body.addLayout(row(self.create_button, self.join_button, self.manage_button))
        return section

    def _connection_section(self) -> QWidget:
        """Only the controls of the open profile exist. Its mode never changes."""
        profile = self._app.network_profile
        self.apply_button = push_button(strings.APPLY, "primary")
        self.network_note = label(role="success", wrap=True)
        self.restart_button = push_button(strings.RESTART_NOW)
        self.restart_button.clicked.connect(self.restart_requested)
        self.restart_notice = Notice(self.restart_button)
        self.restart_notice.text.setText(strings.RESTART_NOTICE)

        self.protection = ProtectionPanel()
        self.onion: OnionPanel | None = None

        section = divided(strings.CONNECTION_SETTINGS)
        if profile.is_private:
            self._add_private_controls(section, profile)
        else:
            self._add_open_controls(section, profile)
        section.body.addSpacing(4)
        section.body.addWidget(self.protection)
        self.transport.changed.connect(self._on_transport_changed)
        self._on_transport_changed()
        section.body.addWidget(self.network_note)
        section.body.addWidget(self.restart_notice)
        section.body.addLayout(row(self.apply_button))
        if profile.is_private:
            self._add_member_actions(section, profile)
        return section

    def _add_open_controls(self, section: Section, profile: NetworkProfile) -> None:
        settings = self._app.settings.current
        is_local = profile.mode is NetworkMode.LOCAL_ONLY
        self.transport = (
            TransportChoice(Transport.DIRECT, blocked=Transport.TOR, reason=strings.NO_TOR_ON_LAN)
            if is_local
            else TransportChoice(self._app.profiles.get(profile.id).transport)
        )
        self.lan_checkbox = QCheckBox(strings.LAN_ENABLE, checked=settings.lan_enabled)
        self.lan_checkbox.toggled.connect(self._clear_note)
        self.lan_hint = label(strings.LAN_HINT, "small", wrap=True)
        if is_local:
            section.body.addWidget(self.lan_checkbox)
            section.body.addWidget(self.lan_hint)
            section.body.addWidget(label(strings.LOCAL_ONLY_NOTE, "small", wrap=True))
            section.body.addWidget(self.transport)
            self.apply_button.clicked.connect(self._apply_local_only)
            return
        self.tcp_checkbox = QCheckBox(strings.TCP_ENABLE, checked=settings.tcp_enabled)
        self.host_input = NodeSelector(load_public_nodes())
        self.host_input.setText(settings.tcp_host)
        self.host_input.node_chosen.connect(self._on_node_chosen)
        self.port_input = QLineEdit(
            str(settings.tcp_port) if settings.tcp_port else "", placeholderText="4242"
        )
        self.port_input.setFixedWidth(110)
        self.test_button = push_button(strings.TEST_CONNECTION)
        self.test_button.clicked.connect(self._test_endpoint)
        self.test_note = label(role="small", wrap=True)
        for box in (self.host_input, self.port_input, self.test_button):
            box.setEnabled(settings.tcp_enabled)
            self.tcp_checkbox.toggled.connect(box.setEnabled)
        for line_edit in (self.host_input.lineEdit(), self.port_input):
            line_edit.returnPressed.connect(self._apply_public)
            line_edit.textChanged.connect(self._on_endpoint_edited)
        self.tcp_checkbox.toggled.connect(self._on_endpoint_edited)
        self.apply_button.clicked.connect(self._apply_public)
        self.tcp_hint = label(strings.TCP_HINT, "small", wrap=True)
        section.body.addWidget(self.transport)
        section.body.addSpacing(8)
        section.body.addWidget(self.tcp_checkbox)
        section.body.addWidget(self.tcp_hint)
        section.body.addLayout(
            endpoint_row((strings.TCP_HOST, self.host_input), (strings.TCP_PORT, self.port_input))
        )
        self.nodes_note = label(strings.PUBLIC_NODES_NOTE, "small", wrap=True)
        section.body.addWidget(self.nodes_note)
        test = QHBoxLayout()
        test.setSpacing(10)
        test.addWidget(self.test_button)
        test.addWidget(self.test_note, 1)
        section.body.addLayout(test)
        section.body.addSpacing(8)
        section.body.addWidget(self.lan_checkbox)
        section.body.addWidget(self.lan_hint)

    def _add_private_controls(self, section: Section, profile: NetworkProfile) -> None:
        self.private_name = label(profile.display_name, "contact")
        self.role_label = label(role="secondary", wrap=True)
        section.body.addWidget(self.private_name)
        section.body.addWidget(self.role_label)
        section.body.addSpacing(4)

        self.hosting: HostingFields | None = None
        self.transport = transport_choice_of(self._app.profiles.get(profile.id))
        connection = profile.connection
        if connection is ConnectionType.TCP_HOST:
            self.hosting = HostingFields(self._app, profile)
            self.hosting.enabled.toggled.connect(self._clear_note)
            self.port_input = self.hosting.port_input
            section.body.addWidget(self.hosting)
        elif connection is ConnectionType.TCP_CLIENT:
            self.host_input = QLineEdit(profile.host or "")
            self.port_input = QLineEdit(str(profile.port or ""))
            self.port_input.setFixedWidth(110)
            self.host_input.returnPressed.connect(self._apply_private)
            self.host_input.textChanged.connect(self._clear_note)
            section.body.addLayout(
                endpoint_row(
                    (strings.TCP_HOST, self.host_input), (strings.TCP_PORT, self.port_input)
                )
            )
        elif connection is ConnectionType.ONION_HOST:
            self.onion = OnionPanel(self._app, self._attempt)
            section.body.addWidget(self.onion)
        section.body.addSpacing(4)
        section.body.addWidget(self.transport)
        if connection in (ConnectionType.LAN, ConnectionType.ONION_HOST):
            self.apply_button.hide()
        else:
            self.port_input.returnPressed.connect(self._apply_private)
            self.port_input.textChanged.connect(self._clear_note)
            self.apply_button.clicked.connect(self._apply_private)

    def _add_member_actions(self, section: Section, profile: NetworkProfile) -> None:
        """What a member can do depends on the role, and on how the host checks its members."""
        self.invite_button = push_button(strings.CREATE_INVITATION, "primary", "add-user")
        self.invite_button.clicked.connect(self.create_invitation)
        self.access_button = push_button(strings.MANAGE_ACCESS, icon="users")
        self.access_button.clicked.connect(self.manage_access)
        self.copy_details_button = CopyButton(
            strings.COPY_DETAILS,
            lambda: strings.connection_details(self._app.profiles.get(profile.id)),
        )
        self.password_button = push_button(strings.CHANGE_PASSWORD, icon="key")
        self.password_button.clicked.connect(self._change_password)
        self.leave_button = push_button(strings.LEAVE_NETWORK, "danger", "leave")
        self.leave_button.clicked.connect(self._leave)
        section.body.addSpacing(8)
        section.body.addLayout(row(self.invite_button, self.access_button))
        section.body.addLayout(row(self.copy_details_button))
        section.body.addLayout(row(self.password_button, self.leave_button))

    def _announce_section(self) -> QWidget:
        settings = self._app.settings.current
        self.auto_announce_checkbox = QCheckBox(
            strings.AUTO_ANNOUNCE, checked=settings.auto_announce
        )
        self.auto_announce_checkbox.toggled.connect(
            lambda enabled: self._app.update_settings(auto_announce=enabled)
        )
        self.announce_name_checkbox = QCheckBox(
            strings.ANNOUNCE_NAME, checked=settings.announce_name
        )
        self.announce_name_checkbox.toggled.connect(
            lambda enabled: self._app.update_settings(announce_name=enabled)
        )
        self.announce = AnnounceControl(self._app)
        self.announce_button, self.announce_note = self.announce.button, self.announce.note
        self.announce.announced.connect(self.show_last_announcement)
        self.last_announcement = label(role="small", wrap=True)
        section = divided(strings.ANNOUNCEMENTS)
        section.body.addWidget(self.auto_announce_checkbox)
        section.body.addWidget(label(strings.AUTO_ANNOUNCE_HINT, "small", wrap=True))
        section.body.addWidget(self.announce_name_checkbox)
        section.body.addWidget(label(strings.ANNOUNCE_NAME_HINT, "small", wrap=True))
        section.body.addSpacing(4)
        section.body.addWidget(self.announce)
        section.body.addWidget(self.last_announcement)
        section.body.addWidget(label(strings.ANNOUNCE_PRIVACY, "small", wrap=True))
        if self._app.network_profile.mode is NetworkMode.PUBLIC:
            section.body.addWidget(label(strings.ANNOUNCE_ONCE_HINT, "small", wrap=True))
        self.show_last_announcement()
        return section

    def _advanced_section(self) -> QWidget:
        self.advanced_button = push_button(strings.ADVANCED, "quiet", "expand")
        self.advanced_button.setCheckable(True)
        self.advanced_button.toggled.connect(self._show_advanced)
        self.advanced = QWidget()
        self._advanced_values: dict[str, ElidedLabel] = {}
        grid = QGridLayout(self.advanced)
        grid.setContentsMargins(10, 0, 0, 0)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        for position, name in enumerate(
            (
                strings.NETWORK_ID,
                strings.TCP_HOST,
                strings.NODES_NEARBY,
                strings.CONNECTIONS,
                strings.MEMBERS_CONNECTED,
                strings.REJECTED,
                strings.PROFILE_DIRECTORY,
            )
        ):
            value = ElidedLabel(role="mono")
            grid.addWidget(caption(name), position, 0)
            grid.addWidget(value, position, 1)
            self._advanced_values[name] = value
        self.advanced.hide()
        section = Section()
        section.body.addSpacing(8)
        section.body.addWidget(line())
        section.body.addLayout(row(self.advanced_button))
        section.body.addWidget(self.advanced)
        return section

    # --- State ------------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Show the open profile again, and everything that may have changed about it."""
        self._chosen = None
        opened = self._app.network_profile
        self.network_selector.clear()
        for profile in self._app.profiles.all():
            icon = icons.icon(MODE_ICONS[profile.mode])
            self.network_selector.addItem(icon, profile.display_name, profile.id)
        self._show_choice(opened, opened.mode)
        self.switch_notice.hide()
        self._show_connection(True)
        if opened.is_private:
            self._refresh_private()
        self.restart_notice.setVisible(self._app.restart_required)

    def _refresh_private(self) -> None:
        profile = self._current_profile()
        if profile is None:  # Deleted. It stays open until the restart.
            return
        has_left = profile.state is ProfileState.LEFT
        self.private_name.setText(profile.display_name)
        is_managed = profile.access is AccessMode.MEMBERS
        role = strings.role_text(profile)
        if has_left:
            role = strings.REJOIN_WITH_INVITATION if is_managed else strings.REJOIN_TEXT
        self.role_label.setText(role)
        self.leave_button.setVisible(not has_left)
        changes = profile.is_owner and not has_left
        self.password_button.setText(strings.CHANGE_PASSWORD if changes else strings.ENTER_PASSWORD)
        # Members of a managed network never see its password. The host hands it out.
        self.password_button.setVisible(not is_managed or profile.is_owner)
        self.copy_details_button.setVisible(not is_managed)
        self.invite_button.setVisible(profile.is_owner and not has_left)
        self.access_button.setVisible(profile.is_owner and is_managed and not has_left)

    def _current_profile(self) -> NetworkProfile | None:
        opened = self._app.network_profile.id
        return next((p for p in self._app.profiles.all() if p.id == opened), None)

    def set_status(self, status: NetworkStatus) -> None:
        self._status = status
        self.status_view.set_status(status)
        self.tor_progress.set_status(status)
        self.announce.set_status(status)
        if self.onion is not None:
            self.onion.set_status(status)
        problem = status.error or status.host.problem or status.tcp.last_error
        self.last_error.setText(f"{strings.LAST_ERROR}: {problem}" if problem else "")
        self.last_error.setVisible(bool(problem))
        self._show_details(status)

    def _show_details(self, status: NetworkStatus) -> None:
        host = status.host
        opened = self._app.network_profile
        values = {
            strings.NETWORK_ID: opened.network_id,
            strings.TCP_HOST: host.endpoint or status.tcp.endpoint,
            strings.NODES_NEARBY: status.lan.peers if status.lan.enabled else None,
            strings.CONNECTIONS: host.clients if host.enabled else None,
            strings.MEMBERS_CONNECTED: host.members if host.enabled else None,
            strings.REJECTED: host.rejected if host.enabled else None,
            strings.PROFILE_DIRECTORY: self._app.paths.root,
        }
        for name, value in values.items():
            text = strings.NONE if value is None else str(value)
            self._advanced_values[name].setText(text)
            set_tooltip(self._advanced_values[name], text)

    def _on_transport_changed(self) -> None:
        """Switch off what does not work with Tor, and say why."""
        is_tor = self.transport.is_tor
        self._clear_note()
        self.protection.setVisible(is_tor)
        self.protection.set_active(self._app.network_status.uses_tor)
        if self._app.network_profile.mode is not NetworkMode.PUBLIC:
            return
        self._on_endpoint_edited()
        self.lan_hint.setText(strings.LAN_NOT_WITH_TOR if is_tor else strings.LAN_HINT)
        self.tcp_hint.setText(strings.TOR_NODE_HINT if is_tor else strings.TCP_HINT)
        self.nodes_note.setText(
            strings.PUBLIC_NODES_TOR_NOTE if is_tor else strings.PUBLIC_NODES_NOTE
        )
        # Without a node there would be nothing that Tor could connect to.
        if is_tor and self.tcp_checkbox.isEnabled():
            self._direct = self.tcp_checkbox.isChecked(), self.lan_checkbox.isChecked()
        for box, saved, with_tor in zip(
            (self.tcp_checkbox, self.lan_checkbox), self._direct, (True, False), strict=True
        ):
            if is_tor or not box.isEnabled():
                box.setChecked(with_tor if is_tor else saved)
            box.setEnabled(not is_tor)

    def _show_advanced(self, visible: bool) -> None:
        self.advanced.setVisible(visible)
        self.advanced_button.setIcon(icons.icon("collapse" if visible else "expand"))

    def _show_connection(self, visible: bool) -> None:
        """The settings below always belong to the open profile, so hide them for another."""
        self.connection_section.setVisible(visible)
        self.announce_section.setVisible(visible)

    # --- Choosing another network -----------------------------------------------------------------

    def _on_network_chosen(self, position: int) -> None:
        self.choose(self._app.profiles.get(self.network_selector.itemData(position)))

    def _on_mode_chosen(self) -> None:
        mode = self.modes.value
        assert isinstance(mode, NetworkMode)
        opened = self._app.network_profile
        profile = next(
            (p for p in (opened, *reversed(self._app.profiles.all())) if p.mode is mode), None
        )
        if profile is not None:
            self.choose(profile)
        elif mode is NetworkMode.LOCAL_ONLY:
            self._show_choice(self._app.network_profile, self._app.network_profile.mode)
            dialog = LocalOnlyDialog(self.window(), self._app)
            dialog.created.connect(self._open_profile)
            dialog.open()
        else:
            self._chosen = None
            self.network_selector.setCurrentIndex(-1)
            self.switch_notice.text.setText(strings.NO_PRIVATE_NETWORK)
            self.switch_button.hide()
            self.switch_notice.show()
            self._show_connection(False)

    def choose(self, profile: NetworkProfile) -> None:
        """Offer to restart with another network. Nothing changes before that is confirmed."""
        opened = self._app.network_profile
        if profile.id == opened.id:
            self.refresh()
            return
        self._chosen = profile
        self._show_choice(profile, profile.mode)
        text = strings.SWITCH_TEXT.format(name=profile.display_name, current=opened.display_name)
        self.switch_notice.text.setText(text)
        self.switch_button.show()
        self.switch_notice.show()
        self._show_connection(False)

    def _show_choice(self, profile: NetworkProfile, mode: NetworkMode) -> None:
        self.network_selector.setCurrentIndex(self.network_selector.findData(profile.id))
        self.modes.select(mode)

    def _switch(self) -> None:
        if self._chosen is not None:
            self._open_profile(self._chosen)

    def _open_profile(self, profile: NetworkProfile) -> None:
        self._app.profiles.select(profile.id)
        self.restart_requested.emit()

    # --- Dialogs ----------------------------------------------------------------------------------

    def create_network(self) -> None:
        dialog = CreateNetworkDialog(self.window(), self._app)
        dialog.created.connect(self._on_created)
        dialog.open()

    def _on_created(self, profile: NetworkProfile) -> None:
        self.refresh()
        dialog = NetworkCreatedDialog(self.window(), self._app, profile)
        dialog.open_requested.connect(lambda: self._open_profile(profile))
        dialog.open()

    def join_network(self) -> None:
        """Ask for an invitation. The manual way stays available in the dialog."""
        dialog = ImportInvitationDialog(self.window(), self._app)
        dialog.joined.connect(lambda profile: self._on_joined(profile, connect=True))
        dialog.manual_requested.connect(self.join_manually)
        dialog.open()

    def join_manually(self) -> None:
        dialog = JoinNetworkDialog(self.window(), self._app)
        dialog.saved.connect(self._on_joined)
        dialog.open()

    def _on_joined(self, profile: NetworkProfile, connect: bool) -> None:
        self.refresh()
        if connect:
            self._open_profile(profile)

    def manage_profiles(self) -> None:
        dialog = ManageProfilesDialog(self.window(), self._app)
        dialog.open_requested.connect(self._open_profile)
        dialog.changed.connect(self._on_profiles_changed)
        dialog.open()

    def _change_password(self) -> None:
        profile = self._current_profile()
        if profile is not None and profile.is_host and profile.access is AccessMode.MEMBERS:
            ask_to_rotate_password(self.window(), self._app, profile, self._on_password_rotated)
        elif profile is not None:
            dialog = PasswordDialog(self.window(), self._app, profile)
            dialog.saved.connect(self._on_password_saved)
            dialog.open()

    def _on_password_rotated(self) -> None:
        show_result(self.network_note, strings.PASSWORD_CHANGED, ok=True)

    def create_invitation(self) -> None:
        """An individual invitation, or the link of a network that everybody can enter."""
        profile = self._current_profile()
        if profile is None:
            return
        if profile.access is AccessMode.MEMBERS:
            CreateInvitationDialog(self.window(), self._app).open()
        else:
            SharedInvitationDialog(self.window(), self._app).open()

    def manage_access(self) -> None:
        AccessDialog(self.window(), self._app).open()

    def _attempt(self, action: Callable[[], object]) -> bool:
        try:
            action()
        except HermitError as exc:
            show_result(self.network_note, exc.user_message, ok=False)
            return False
        self._clear_note()
        return True

    def _on_password_saved(self) -> None:
        self.refresh()
        show_result(self.network_note, strings.PASSWORD_SAVED, ok=True)

    def _leave(self) -> None:
        profile = self._current_profile()
        if profile is not None:
            ask_to_leave(self.window(), self._app, profile, self._on_profiles_changed)

    def _on_profiles_changed(self) -> None:
        """The open network was left or deleted, or another profile has changed."""
        current = self._current_profile()
        has_left = current is not None and (
            current.state is ProfileState.LEFT
            and self._app.network_profile.state is not ProfileState.LEFT
        )
        if current is None or has_left:
            self.restart_requested.emit()
        else:
            self.refresh()

    # --- Settings of the open profile -------------------------------------------------------------

    def _apply_public(self) -> None:
        self._confirm_transport(self._save_public)

    def _confirm_transport(self, save: Callable[[], None]) -> None:
        """Leaving Tor needs a decision of its own, because it shows the address of the user."""
        saved = self._app.profiles.get(self._app.network_profile.id).transport
        if saved is not Transport.TOR or self.transport.is_tor:
            save()
            return
        dialog = ConfirmDialog(
            self.window(), strings.LEAVE_TOR_TITLE, strings.LEAVE_TOR_TEXT, strings.LEAVE_TOR
        )
        dialog.confirmed.connect(lambda _: save())
        dialog.open()

    def _save_public(self) -> None:
        try:
            # The service validates the texts and stores the canonical form.
            self._app.update_public_connection(
                transport=self.transport.value,
                lan_enabled=self.lan_checkbox.isChecked(),
                tcp_enabled=self.tcp_checkbox.isChecked(),
                host=self.host_input.text(),
                port=self.port_input.text(),
            )
        except HermitError as exc:
            show_result(self.network_note, exc.user_message, ok=False)
            return
        settings = self._app.settings.current
        if settings.tcp_enabled:
            self.host_input.setText(settings.tcp_host)
            self.port_input.setText(str(settings.tcp_port))
        self._on_applied()

    def _on_node_chosen(self, _host: str, port: int) -> None:
        """The user has picked an entry of the list. Nothing is connected or saved yet."""
        self.port_input.setText(str(port))

    def _on_endpoint_edited(self) -> None:
        self._clear_note()
        self._cancel_test()
        self.test_note.setText("")

    def _test_endpoint(self) -> None:
        """Open one connection to the endpoint in the fields, without using it.

        It takes the way that is chosen above, so a test with Tor does not show the IP address.
        """
        self._cancel_test()
        transport = self.transport.value
        try:
            host = validate_host(self.host_input.text())
            port = validate_port(self.port_input.text())
            check_endpoint(transport, host)
        except HermitError as exc:
            self.test_note.setText(exc.user_message)
            return
        is_tor = transport is Transport.TOR
        self.test_note.setText(
            strings.TESTING_THROUGH_TOR if is_tor else strings.TESTING_CONNECTION
        )
        self._test = EndpointCheck(
            host,
            port,
            self._report_test,
            _TOR_TEST_SECONDS if is_tor else TIMEOUT_SECONDS,
            lambda is_cancelled: self._app.open_test_connection(
                host, port, transport, is_cancelled
            ),
        )
        self._test.start()

    def _report_test(self, test: EndpointCheck, result: EndpointResult) -> None:
        with contextlib.suppress(RuntimeError):  # The page was closed in this moment.
            self._endpoint_tested.emit(test, result)

    def _show_test_result(self, test: EndpointCheck, result: EndpointResult) -> None:
        if test is not self._test:  # The address has been changed since then.
            return
        self._test = None
        text = test.problem or strings.ENDPOINT_RESULTS[result]
        if result is EndpointResult.REACHABLE:
            text = f"{text}. {strings.ENDPOINT_REACHABLE_NOTE}"
        self.test_note.setText(text)

    def _cancel_test(self) -> None:
        if self._test is not None:
            self._test.cancel()
            self._test = None

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._cancel_test()

    def _apply_local_only(self) -> None:
        self._app.update_settings(lan_enabled=self.lan_checkbox.isChecked())
        self._on_applied()

    def _apply_private(self) -> None:
        self._confirm_transport(self._save_private)

    def _save_private(self) -> None:
        host = self.hosting.address if self.hosting else self.host_input.text()
        try:
            self._app.profiles.update_connection(
                self._app.network_profile.id,
                host=host,
                port=self.port_input.text(),
                hosting_enabled=self.hosting.enabled.isChecked() if self.hosting else None,
                transport=self.transport.value,
            )
        except HermitError as exc:
            show_result(self.network_note, exc.user_message, ok=False)
            return
        self._on_applied()

    def _on_applied(self) -> None:
        show_result(self.network_note, strings.SAVED, ok=True)
        self.restart_notice.setVisible(self._app.restart_required)

    def _clear_note(self) -> None:
        self.network_note.setText("")

    def show_last_announcement(self) -> None:
        last = self._app.settings.current.last_announced_at
        text = date_and_time(last) if last else strings.NEVER
        self.last_announcement.setText(strings.LAST_ANNOUNCEMENT.format(time=text))
