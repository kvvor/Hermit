"""Dialogs that create, join, change and remove network profiles."""

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from hermit.application import HermitApplication
from hermit.core.credentials import generate_network_id, generate_password
from hermit.core.errors import HermitError, ValidationError
from hermit.models.network_profile import (
    AccessMode,
    ConnectionType,
    NetworkProfile,
    ProfileState,
    Transport,
    is_onion_name,
)
from hermit.ui import icons, strings
from hermit.ui.components.forms import (
    ChoiceGroup,
    ComboBox,
    PasswordInput,
    Section,
    field,
    row,
    scrollable,
)
from hermit.ui.components.status_view import MODE_ICONS
from hermit.ui.components.two_line_delegate import DETAIL_ROLE, TwoLineDelegate
from hermit.ui.components.widgets import icon_button, label, push_button
from hermit.ui.dialogs import BaseDialog, ConfirmDialog, show_error
from hermit.utils.validation import MAX_NAME_LENGTH, MAX_PASSWORD_LENGTH

_ID = Qt.ItemDataRole.UserRole
_DEFAULT_PORT = "4242"
_COPIED_MS = 1800


class FormDialog(BaseDialog):
    """A dialog with a scrollable form, because the fields do not fit on every screen."""

    def __init__(self, parent: QWidget | None, title: str, width: int = 480) -> None:
        super().__init__(parent, title, width)
        content = QWidget(objectName="transparent")
        self.form = QVBoxLayout(content)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setSpacing(10)
        self._content = content
        self._area = scrollable(content)
        self.body.addWidget(self._area)
        self.error = label(role="error", wrap=True)
        self.error.hide()
        self.body.addWidget(self.error)

    def attempt(self, action: Callable[[], object]) -> bool:
        """Run an action and show its error in the dialog."""
        try:
            action()
        except HermitError as exc:
            self.error.setText(exc.user_message)
            self.error.show()
            return False
        self.error.hide()
        return True

    def fit(self) -> None:
        """Use as much height as the form needs and the screen offers."""
        self.form.activate()
        width = self.width() - self.body.contentsMargins().left() * 2
        wanted = max(self.form.heightForWidth(width), self.form.minimumSize().height()) + 4
        available = max(120, self.screen().availableGeometry().height() - 230)
        # The scroll bar needs some room beside the fields.
        self.form.setContentsMargins(0, 0, 12 if wanted > available else 0, 0)
        self._area.setFixedHeight(min(wanted, available))
        self.adjustSize()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.fit()


class _PasswordFields(QWidget):
    """A new password, typed twice or generated."""

    def __init__(self) -> None:
        super().__init__()
        self.password = PasswordInput()
        self.confirmation = PasswordInput()
        for box in (self.password, self.confirmation):
            box.setMaxLength(MAX_PASSWORD_LENGTH)
        self.generate = push_button(strings.GENERATE_PASSWORD, icon="refresh")
        self.generate.clicked.connect(self._generate)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addLayout(field(strings.NETWORK_PASSWORD, self.password, self.generate))
        layout.addWidget(label(strings.PASSWORD_HINT, "small", wrap=True))
        layout.addLayout(field(strings.CONFIRM_PASSWORD, self.confirmation))

    @property
    def value(self) -> str:
        if self.password.text() != self.confirmation.text():
            raise ValidationError(strings.PASSWORDS_DIFFER)
        return self.password.text()

    def _generate(self) -> None:
        password = generate_password()
        self.password.setText(password)
        self.confirmation.setText(password)
        self.password.set_revealed(True)  # The user has to save it somewhere.
        self.password.setCursorPosition(0)


class CreateNetworkDialog(FormDialog):
    """Creates a private network of which this user is the owner."""

    created = Signal(object)

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        super().__init__(parent, strings.CREATE_PRIVATE_NETWORK)
        self._app = app
        self.name_input = QLineEdit(placeholderText=strings.NETWORK_NAME_HINT)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.id_input = QLineEdit(generate_network_id())
        self.id_input.setProperty("role", "mono")
        self.new_id_button = icon_button("refresh", strings.NEW_NETWORK_ID)
        self.new_id_button.clicked.connect(lambda: self.id_input.setText(generate_network_id()))
        self.passwords = _PasswordFields()
        self.connection = ChoiceGroup(
            [
                (ConnectionType.LAN, strings.LAN_NETWORK, strings.LAN_NETWORK_HINT),
                (ConnectionType.TCP_HOST, strings.HOST_NETWORK, strings.HOST_NETWORK_HINT),
                (ConnectionType.ONION_HOST, strings.ONION_NETWORK, strings.ONION_NETWORK_HINT),
            ]
        )
        self.connection.select(ConnectionType.LAN)
        self.connection.group.buttonToggled.connect(self._on_choice_changed)
        self.hosting = HostingFields(app)
        self.onion_note = label(strings.ONION_CREATE_NOTE, "small", wrap=True)
        self.access = ChoiceGroup(
            [
                (AccessMode.MEMBERS, strings.ONLY_INVITED, strings.ONLY_INVITED_HINT),
                (AccessMode.PASSWORD, strings.WITH_PASSWORD, strings.WITH_PASSWORD_HINT),
            ]
        )
        self.access.select(AccessMode.MEMBERS)
        self.access.group.buttonToggled.connect(self._on_choice_changed)
        self.access_section = Section()
        self.access_section.body.addWidget(label(strings.WHO_CAN_JOIN, "field"))
        self.access_section.body.addWidget(self.access)
        self.password_note = label(strings.PASSWORD_IS_AUTOMATIC, "small", wrap=True)
        self.user_name = QLineEdit(app.profile.display_name)
        self.user_name.setMaxLength(MAX_NAME_LENGTH)

        self.form.addLayout(field(strings.NETWORK_NAME, self.name_input))
        self.form.addLayout(field(strings.NETWORK_ID, self.id_input, self.new_id_button))
        self.form.addWidget(label(strings.NETWORK_ID_HINT, "small", wrap=True))
        self.form.addWidget(label(strings.CONNECTION_TYPE, "field"))
        self.form.addWidget(self.connection)
        self.form.addWidget(self.hosting)
        self.form.addWidget(self.onion_note)
        self.form.addWidget(self.access_section)
        self.form.addWidget(self.passwords)
        self.form.addWidget(self.password_note)
        self.form.addLayout(field(strings.YOUR_NAME_HERE, self.user_name))
        self.form.addWidget(label(strings.PRIVATE_IDENTITY_NOTE, "small", wrap=True))

        button = push_button(strings.CREATE_NETWORK_CONFIRM, "primary")
        button.clicked.connect(self._create)
        self.add_buttons(button)
        self._show_fields()
        self.name_input.setFocus()

    @property
    def _access(self) -> AccessMode:
        """Without a host there is nobody who could check invitations."""
        value = self.access.value
        assert isinstance(value, AccessMode)
        return value if self.connection.value is not ConnectionType.LAN else AccessMode.PASSWORD

    def _show_fields(self) -> None:
        connection = self.connection.value
        needs_password = self._access is AccessMode.PASSWORD
        self.hosting.setVisible(connection is ConnectionType.TCP_HOST)
        self.onion_note.setVisible(connection is ConnectionType.ONION_HOST)
        self.access_section.setVisible(connection is not ConnectionType.LAN)
        self.passwords.setVisible(needs_password)
        self.password_note.setVisible(not needs_password)

    def _on_choice_changed(self) -> None:
        self._show_fields()
        self.fit()

    def _create(self) -> None:
        self.attempt(self._create_or_raise)

    def _create_or_raise(self) -> None:
        connection = self.connection.value
        assert isinstance(connection, ConnectionType)
        is_host = connection is ConnectionType.TCP_HOST
        is_onion = connection is ConnectionType.ONION_HOST
        access = self._access
        profile = self._app.profiles.create_private(
            name=self.name_input.text(),
            network_id=self.id_input.text(),
            password=(
                generate_password() if access is AccessMode.MEMBERS else self.passwords.value
            ),
            access=access,
            connection=connection,
            user_name=self.user_name.text(),
            host=self.hosting.address if is_host else "",
            port=self.hosting.port_input.text() if is_host else 0,
            # An onion service opens no port to a network, so choosing it is enough.
            hosting_enabled=is_onion or self.hosting.enabled.isChecked(),
        )
        self.created.emit(profile)
        self.accept()


class HostingFields(QWidget):
    """Where this computer listens, and whether it does. Nothing is switched on by default."""

    def __init__(self, app: HermitApplication, profile: NetworkProfile | None = None) -> None:
        super().__init__()
        self.address_input = ComboBox()
        self.address_input.setEditable(True)  # The address of a VPN may not exist yet.
        self.address_input.setInsertPolicy(ComboBox.InsertPolicy.NoInsert)
        self.address_input.setCompleter(None)
        self.address_input.setItemDelegate(TwoLineDelegate(self.address_input))
        entries = [(entry.address, entry.adapter) for entry in app.listen_addresses()]
        entries += [("127.0.0.1", strings.LOOPBACK_ADAPTER), ("0.0.0.0", strings.ALL_ADAPTERS)]
        for address, adapter in entries:
            self.address_input.addItem(address)
            position = self.address_input.count() - 1
            self.address_input.setItemData(position, adapter, DETAIL_ROLE)
        self.port_input = QLineEdit(_DEFAULT_PORT)
        self.port_input.setFixedWidth(90)
        self.enabled = QCheckBox(strings.ENABLE_HOSTING)
        if profile is not None:
            self.address_input.setEditText(profile.host or "")
            self.port_input.setText(str(profile.port or ""))
            self.enabled.setChecked(profile.hosting_enabled)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addLayout(
            endpoint_row(
                (strings.LISTEN_ADDRESS, self.address_input),
                (strings.LISTEN_PORT, self.port_input),
            )
        )
        layout.addWidget(self.enabled)
        layout.addWidget(label(strings.ENABLE_HOSTING_HINT, "small", wrap=True))
        layout.addWidget(label(strings.HOSTING_REACH, "small", wrap=True))

    @property
    def address(self) -> str:
        return self.address_input.currentText()


class JoinNetworkDialog(FormDialog):
    """Saves the access data of a network that somebody else has created."""

    #: The new profile, and whether it should be opened now.
    saved = Signal(object, bool)

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        super().__init__(parent, strings.JOIN_PRIVATE_NETWORK)
        self._app = app
        self.name_input = QLineEdit(placeholderText=strings.NETWORK_NAME_HINT)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.id_input = QLineEdit()
        self.id_input.setProperty("role", "mono")
        self.password = PasswordInput()
        self.password.setMaxLength(MAX_PASSWORD_LENGTH)
        self.connection = ChoiceGroup(
            [
                (
                    ConnectionType.TCP_CLIENT,
                    strings.JOIN_TCP_NETWORK,
                    strings.JOIN_TCP_NETWORK_HINT,
                ),
                (ConnectionType.LAN, strings.LAN_NETWORK, strings.LAN_NETWORK_HINT),
            ]
        )
        self.connection.select(ConnectionType.TCP_CLIENT)
        self.connection.group.buttonToggled.connect(self._on_connection_changed)
        self.host_input = QLineEdit()
        self.port_input = QLineEdit(_DEFAULT_PORT)
        self.port_input.setFixedWidth(90)
        self.user_name = QLineEdit(app.profile.display_name)
        self.user_name.setMaxLength(MAX_NAME_LENGTH)

        self.through_tor = QCheckBox(strings.THROUGH_TOR)
        self.host_input.textChanged.connect(self._on_host_edited)
        self.endpoint = Section()
        self.endpoint.body.addLayout(
            endpoint_row((strings.TCP_HOST, self.host_input), (strings.TCP_PORT, self.port_input))
        )
        self.endpoint.body.addWidget(self.through_tor)
        self.endpoint.body.addWidget(label(strings.THROUGH_TOR_HINT, "small", wrap=True))
        self.form.addWidget(label(strings.JOIN_NOTE, "small", wrap=True))
        self.form.addLayout(field(strings.NETWORK_NAME, self.name_input))
        self.form.addLayout(field(strings.NETWORK_ID, self.id_input))
        self.form.addWidget(label(strings.CONNECTION_TYPE, "field"))
        self.form.addWidget(self.connection)
        self.form.addWidget(self.endpoint)
        self.form.addLayout(field(strings.NETWORK_PASSWORD, self.password))
        self.form.addLayout(field(strings.YOUR_NAME_HERE, self.user_name))
        self.form.addWidget(label(strings.PRIVATE_IDENTITY_NOTE, "small", wrap=True))

        connect = push_button(strings.CONNECT, "primary")
        connect.clicked.connect(lambda: self._submit(connect=True))
        self.save_button = push_button(strings.SAVE_NETWORK)
        self.save_button.clicked.connect(lambda: self._submit(connect=False))
        self.add_buttons(connect, self.save_button)
        self.name_input.setFocus()

    def _on_connection_changed(self) -> None:
        self.endpoint.setVisible(self.connection.value is ConnectionType.TCP_CLIENT)
        self.fit()

    def _on_host_edited(self, text: str) -> None:
        is_onion = is_onion_name(text)
        if is_onion or not self.through_tor.isEnabled():
            self.through_tor.setChecked(is_onion)
        self.through_tor.setEnabled(not is_onion)

    def _submit(self, *, connect: bool) -> None:
        connection = self.connection.value
        assert isinstance(connection, ConnectionType)
        is_tcp = connection is ConnectionType.TCP_CLIENT

        def save() -> None:
            profile = self._app.profiles.join_private(
                name=self.name_input.text(),
                network_id=self.id_input.text(),
                password=self.password.text(),
                connection=connection,
                user_name=self.user_name.text(),
                host=self.host_input.text() if is_tcp else "",
                port=self.port_input.text() if is_tcp else 0,
                transport=(
                    Transport.TOR if is_tcp and self.through_tor.isChecked() else Transport.DIRECT
                ),
            )
            self.saved.emit(profile, connect)
            self.accept()

        self.attempt(save)


class NetworkCreatedDialog(BaseDialog):
    """Shows what other members need. The password is only copied on request."""

    open_requested = Signal()

    def __init__(
        self, parent: QWidget | None, app: HermitApplication, profile: NetworkProfile
    ) -> None:
        super().__init__(parent, strings.NETWORK_CREATED.format(name=profile.display_name), 460)
        needs_invitation = profile.access is AccessMode.MEMBERS
        text = strings.NETWORK_CREATED_INVITE if needs_invitation else strings.NETWORK_CREATED_TEXT
        self.body.addWidget(label(text, "secondary", wrap=True))
        self.body.addSpacing(8)
        self.details = label(strings.connection_details(profile), "details", selectable=True)
        self.details.setWordWrap(True)
        self.body.addWidget(self.details)
        self.details.setVisible(not needs_invitation)
        self.copy_details = CopyButton(
            strings.COPY_DETAILS, lambda: strings.connection_details(profile)
        )
        self.copy_password = CopyButton(
            strings.COPY_PASSWORD, lambda: app.profiles.password(profile.id)
        )
        self.body.addSpacing(4)
        self.body.addLayout(row(self.copy_details, self.copy_password))
        for button in (self.copy_details, self.copy_password):
            button.setVisible(not needs_invitation)
        button = push_button(strings.SWITCH_NETWORK, "primary")
        button.clicked.connect(self._open)
        self.add_buttons(button)
        self.cancel_button.setText(strings.LATER)

    def _open(self) -> None:
        self.open_requested.emit()
        self.accept()


class PasswordDialog(FormDialog):
    """Changes the stored password of a private network."""

    saved = Signal()

    def __init__(
        self, parent: QWidget | None, app: HermitApplication, profile: NetworkProfile
    ) -> None:
        is_new = profile.is_owner and profile.state is ProfileState.READY
        super().__init__(
            parent, strings.CHANGE_PASSWORD_TITLE if is_new else strings.ENTER_PASSWORD_TITLE, 440
        )
        self._app, self._profile = app, profile
        text = strings.CHANGE_PASSWORD_TEXT if is_new else strings.ENTER_PASSWORD_TEXT
        if profile.state is ProfileState.LEFT:
            text = strings.REJOIN_TEXT
        self.form.addWidget(label(text, "secondary", wrap=True))
        self.passwords: _PasswordFields | None = None
        if is_new:
            self.passwords = _PasswordFields()
            self.password = self.passwords.password
            self.form.addWidget(self.passwords)
        else:
            self.password = PasswordInput()
            self.password.setMaxLength(MAX_PASSWORD_LENGTH)
            self.password.returnPressed.connect(self._save)
            self.form.addLayout(field(strings.NETWORK_PASSWORD, self.password))
        button = push_button(strings.SAVE, "primary")
        button.clicked.connect(self._save)
        self.add_buttons(button)
        self.password.setFocus()

    def _save(self) -> None:
        def save() -> None:
            password = self.passwords.value if self.passwords else self.password.text()
            self._app.profiles.set_password(self._profile.id, password)
            self.saved.emit()
            self.accept()

        self.attempt(save)


class LocalOnlyDialog(FormDialog):
    """Creates the profile for the Local Only mode."""

    created = Signal(object)

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        super().__init__(parent, strings.LOCAL_ONLY_TITLE, 440)
        self._app = app
        self.user_name = QLineEdit(app.profile.display_name)
        self.user_name.setMaxLength(MAX_NAME_LENGTH)
        self.user_name.returnPressed.connect(self._create)
        self.form.addWidget(label(strings.LOCAL_ONLY_TEXT, "secondary", wrap=True))
        self.form.addWidget(label(strings.LOCAL_ONLY_NOTE, "small", wrap=True))
        self.form.addLayout(field(strings.DISPLAY_NAME, self.user_name))
        button = push_button(strings.CREATE_AND_SWITCH, "primary")
        button.clicked.connect(self._create)
        self.add_buttons(button)

    def _create(self) -> None:
        def create() -> None:
            profile = self._app.profiles.create_local_only(self.user_name.text())
            self.created.emit(profile)
            self.accept()

        self.attempt(create)


class RenameProfileDialog(FormDialog):
    def __init__(
        self, parent: QWidget | None, app: HermitApplication, profile: NetworkProfile
    ) -> None:
        super().__init__(parent, strings.RENAME_PROFILE, 400)
        self._app, self._profile = app, profile
        self.name_input = QLineEdit(profile.display_name)
        self.name_input.setMaxLength(MAX_NAME_LENGTH)
        self.name_input.returnPressed.connect(self._save)
        self.form.addLayout(field(strings.NETWORK_NAME, self.name_input))
        button = push_button(strings.SAVE, "primary")
        button.clicked.connect(self._save)
        self.add_buttons(button)
        self.name_input.selectAll()

    def _save(self) -> None:
        if self.attempt(
            lambda: self._app.profiles.rename(self._profile.id, self.name_input.text())
        ):
            self.accept()


class ManageProfilesDialog(BaseDialog):
    """All saved networks, with the actions that are possible for the selected one."""

    #: The user wants to use this profile. Hermit has to restart for that.
    open_requested = Signal(object)
    #: Something about the profiles has changed.
    changed = Signal()

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        super().__init__(parent, strings.MANAGE_PROFILES, 560)
        self._app = app
        self.profiles = QListWidget(objectName="profiles")
        self.profiles.setAccessibleName(strings.NETWORK_PROFILES)
        self.profiles.setItemDelegate(TwoLineDelegate(self.profiles))
        self.profiles.setIconSize(QSize(18, 18))
        self.profiles.setFixedHeight(260)
        self.profiles.setMouseTracking(True)
        self.profiles.itemSelectionChanged.connect(self._update_actions)
        self.profiles.itemDoubleClicked.connect(lambda _: self._open())
        frame = QFrame(objectName="banner")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(4, 4, 4, 4)
        inside.addWidget(self.profiles)
        self.body.addWidget(frame)

        self.rename_button = push_button(strings.RENAME_PROFILE)
        self.rename_button.clicked.connect(self._rename)
        self.password_button = push_button(strings.CHANGE_PASSWORD)
        self.password_button.clicked.connect(self._change_password)
        self.leave_button = push_button(strings.LEAVE_NETWORK, "danger")
        self.leave_button.clicked.connect(self._leave)
        self.delete_button = push_button(strings.DELETE_PROFILE, "danger")
        self.delete_button.clicked.connect(self._delete)
        self.body.addSpacing(6)
        self.body.addLayout(
            row(self.rename_button, self.password_button, self.leave_button, self.delete_button)
        )
        self.open_button = push_button(strings.OPEN_PROFILE, "primary")
        self.open_button.clicked.connect(self._open)
        self.add_buttons(self.open_button)
        self.cancel_button.setText(strings.CLOSE)
        self.refresh()

    @property
    def selected(self) -> NetworkProfile | None:
        items = self.profiles.selectedItems()
        return self._app.profiles.get(items[0].data(_ID)) if items else None

    def select(self, profile_id: str) -> None:
        for position in range(self.profiles.count()):
            if self.profiles.item(position).data(_ID) == profile_id:
                self.profiles.setCurrentRow(position)

    def refresh(self) -> None:
        items = self.profiles.selectedItems()
        chosen = items[0].data(_ID) if items else self._app.network_profile.id
        # A deleted profile would otherwise be selected while the old entries disappear.
        self.profiles.blockSignals(True)
        self.profiles.clear()
        for profile in self._app.profiles.all():
            is_open = profile.id == self._app.network_profile.id
            item = QListWidgetItem(icons.icon(MODE_ICONS[profile.mode]), profile.display_name)
            detail = strings.profile_detail(profile, is_open=is_open)
            item.setData(DETAIL_ROLE, detail)
            item.setData(_ID, profile.id)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{profile.display_name}, {detail}")
            self.profiles.addItem(item)
        self.select(chosen)
        if not self.profiles.selectedItems():
            self.profiles.setCurrentRow(0)
        self.profiles.blockSignals(False)
        self._update_actions()

    def _update_actions(self) -> None:
        profile = self.selected
        is_open = profile is not None and profile.id == self._app.network_profile.id
        has_left = profile is not None and profile.state is ProfileState.LEFT
        private = profile is not None and profile.is_private
        self.open_button.setEnabled(profile is not None and not is_open)
        self.rename_button.setEnabled(profile is not None)
        is_managed = profile is not None and profile.access is AccessMode.MEMBERS
        changes = profile is not None and profile.is_owner and not has_left
        # Members of a managed network never see its password. The host hands it out.
        self.password_button.setEnabled(private and (changes or not is_managed))
        self.password_button.setText(strings.CHANGE_PASSWORD if changes else strings.ENTER_PASSWORD)
        self.leave_button.setEnabled(private and not has_left)
        self.delete_button.setEnabled(profile is not None and not profile.is_original)

    def _open(self) -> None:
        profile = self.selected
        if profile is not None and self.open_button.isEnabled():
            self.open_requested.emit(profile)
            self.accept()

    def _rename(self) -> None:
        self._show(lambda profile: RenameProfileDialog(self, self._app, profile))

    def _change_password(self) -> None:
        profile = self.selected
        if profile is not None and profile.is_owner and profile.access is AccessMode.MEMBERS:
            ask_to_rotate_password(self, self._app, profile, self._on_changed)
        else:
            self._show(lambda profile: PasswordDialog(self, self._app, profile))

    def _show(self, create: Callable[[NetworkProfile], QDialog]) -> None:
        profile = self.selected
        if profile is not None:
            dialog = create(profile)
            dialog.accepted.connect(self._on_changed)
            dialog.open()

    def _leave(self) -> None:
        profile = self.selected
        if profile is not None:
            ask_to_leave(self, self._app, profile, self._on_changed)

    def _delete(self) -> None:
        profile = self.selected
        if profile is not None:
            ask_to_delete(self, self._app, profile, self._on_changed)

    def _on_changed(self) -> None:
        self.refresh()
        self.changed.emit()


def ask_to_leave(
    parent: QWidget, app: HermitApplication, profile: NetworkProfile, done: Callable[[], None]
) -> None:
    is_open = profile.id == app.network_profile.id
    dialog = ConfirmDialog(
        parent,
        strings.LEAVE_TITLE.format(name=profile.display_name),
        strings.LEAVE_TEXT + (strings.LEAVE_ACTIVE_TEXT if is_open else ""),
        strings.LEAVE_NETWORK,
        option=strings.LEAVE_DELETE,
    )

    def leave(with_data: bool) -> None:
        if with_data:  # Asked once more, because this cannot be undone.
            ask_to_delete(parent, app, profile, done)
        elif _attempt(parent, lambda: app.profiles.leave(profile.id)):
            done()

    dialog.confirmed.connect(leave)
    dialog.open()


def ask_to_rotate_password(
    parent: QWidget, app: HermitApplication, profile: NetworkProfile, done: Callable[[], None]
) -> None:
    """Replace the password of a network that hands it out to its members by itself."""
    dialog = ConfirmDialog(
        parent,
        strings.CHANGE_PASSWORD_TITLE,
        strings.ROTATE_PASSWORD_TEXT,
        strings.CHANGE_PASSWORD,
        dangerous=False,
    )

    def change() -> None:
        if profile.id == app.network_profile.id:
            app.change_network_password()
        else:
            app.profiles.set_password(profile.id, generate_password())

    def confirmed(_: bool) -> None:
        if _attempt(parent, change):
            done()

    dialog.confirmed.connect(confirmed)
    dialog.open()


def ask_to_delete(
    parent: QWidget, app: HermitApplication, profile: NetworkProfile, done: Callable[[], None]
) -> None:
    is_open = profile.id == app.network_profile.id
    text = strings.DELETE_PROFILE_TEXT
    if is_open:
        original = next(p for p in app.profiles.all() if p.is_original)
        text += strings.DELETE_ACTIVE_PROFILE_TEXT.format(name=original.display_name)
    dialog = ConfirmDialog(
        parent,
        strings.DELETE_PROFILE_TITLE.format(name=profile.display_name),
        text,
        strings.DELETE_PROFILE,
    )

    def delete(_: bool) -> None:
        if _attempt(parent, lambda: app.profiles.delete(profile.id, in_use=is_open)):
            done()

    dialog.confirmed.connect(delete)
    dialog.open()


def _attempt(parent: QWidget, action: Callable[[], object]) -> bool:
    try:
        action()
    except HermitError as exc:
        show_error(parent, "Hermit", exc.user_message)
        return False
    return True


class CopyButton(QPushButton):
    """Copies a text that is only fetched when the button is used."""

    def __init__(self, text: str, value: Callable[[], str]) -> None:
        super().__init__(text)
        self._text, self._value = text, value
        self.setAutoDefault(False)
        self.setIcon(icons.icon("copy"))
        self.setIconSize(QSize(18, 18))
        self._timer = QTimer(self, singleShot=True, interval=_COPIED_MS)
        self._timer.timeout.connect(lambda: self.setText(self._text))
        self.clicked.connect(self._copy)

    def _copy(self) -> None:
        try:
            QGuiApplication.clipboard().setText(self._value())
        except HermitError as exc:
            show_error(self.window(), "Hermit", exc.user_message)
            return
        self.setText(strings.COPIED_SHORT)
        self._timer.start()


def endpoint_row(first: tuple[str, QWidget], second: tuple[str, QWidget]) -> QHBoxLayout:
    """An address and the port to the right of it."""
    layout = QHBoxLayout()
    layout.setSpacing(8)
    layout.addLayout(field(*first), 1)
    layout.addLayout(field(*second))
    return layout
