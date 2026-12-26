"""The network page and its dialogs. Nothing here connects to anything."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QLabel, QLineEdit

from fakes import Restarts
from hermit.config.paths import AppPaths
from hermit.core.events import NetworkStatusChanged
from hermit.models.network import (
    HostStatus,
    ListenAddress,
    Membership,
    NetworkPhase,
    NetworkStatus,
    TcpState,
    TcpStatus,
)
from hermit.models.network_profile import (
    AccessMode,
    ConnectionType,
    NetworkMode,
    ProfileState,
)
from hermit.ui import strings
from hermit.ui.access_dialogs import ImportInvitationDialog
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.network_dialogs import (
    CreateNetworkDialog,
    JoinNetworkDialog,
    LocalOnlyDialog,
    ManageProfilesDialog,
    NetworkCreatedDialog,
    PasswordDialog,
    RenameProfileDialog,
)
from hermit.ui.settings_dialog import NETWORK

LEFT = Qt.MouseButton.LeftButton
PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
def start(tmp_path, show, qapp):
    """Starts Hermit with the selected profile and opens the network page."""
    restarts = Restarts(AppPaths(tmp_path / "data"))
    windows = []

    def start():
        for window in windows:
            window.restart()
        app = restarts.open()
        window = show(app)
        windows[:] = [window]
        window.restarts = []
        window.restart_requested.connect(lambda: window.restarts.append(True))
        window.open_settings()
        window.settings_dialog.show_page(NETWORK)
        return window, app, window.settings_dialog.network

    yield start
    for window in windows:
        window.restart()
    restarts.close()


def visible(window, kind) -> QDialog:
    found = [d for d in window.findChildren(kind) if d.isVisible()]
    assert len(found) == 1, found
    return found[0]


def add(app, *, name="Friends", connection=ConnectionType.LAN, joined=False, **values):
    create = app.profiles.join_private if joined else app.profiles.create_private
    profile = create(
        name=name,
        network_id="friends-network",
        password=PASSWORD,
        connection=connection,
        user_name="Viktor",
        **values,
    )
    return profile


def click(button) -> None:
    assert button.isVisible() and button.isEnabled()
    button.click()


# --- Page -----------------------------------------------------------------------------------------


def test_public_profile_is_shown_first(start):
    window, _app, page = start()
    assert page.network_selector.currentText() == "Public Reticulum"
    assert page.modes.value is NetworkMode.PUBLIC
    assert page.tcp_checkbox.isVisible() and page.lan_checkbox.isVisible()
    assert not page.switch_notice.isVisible() and not page.restart_notice.isVisible()
    assert window.workspace.sidebar.network.name.text() == "Public Reticulum"
    assert window.workspace.sidebar.network.kind.text() == "Public"


def test_choosing_a_network_changes_nothing_before_it_is_confirmed(start):
    window, app, page = start()
    friends = add(app)
    page.refresh()
    position = page.network_selector.findData(friends.id)
    page.network_selector.setCurrentIndex(position)
    page.network_selector.activated.emit(position)
    assert page.modes.value is NetworkMode.PRIVATE
    assert "Friends" in page.switch_notice.text.text()
    assert not page.connection_section.isVisible()
    assert app.profiles.selected.is_original and window.restarts == []

    click(page.keep_button)
    assert page.modes.value is NetworkMode.PUBLIC
    assert page.connection_section.isVisible()
    assert app.profiles.selected.is_original

    page.choose(friends)
    click(page.switch_button)
    assert app.profiles.selected.id == friends.id
    assert window.restarts == [True]
    assert not window.isVisible()


def test_modes_select_a_matching_profile(start):
    window, app, page = start()
    page.modes.buttons[NetworkMode.PRIVATE].click()
    assert page.switch_notice.text.text() == strings.NO_PRIVATE_NETWORK
    assert not page.switch_button.isVisible()
    page.modes.buttons[NetworkMode.PUBLIC].click()
    assert page.connection_section.isVisible() and not page.switch_notice.isVisible()

    add(app, name="First")
    add(app, name="Second")
    page.modes.buttons[NetworkMode.PRIVATE].click()
    assert "Second" in page.switch_notice.text.text()
    page.modes.buttons[NetworkMode.PUBLIC].click()
    assert window.restarts == []


def test_local_only_needs_its_own_profile_and_has_no_tcp(start):
    window, app, page = start()
    page.modes.buttons[NetworkMode.LOCAL_ONLY].click()
    dialog = visible(window, LocalOnlyDialog)
    assert page.modes.value is NetworkMode.PUBLIC
    dialog.reject()
    assert app.profiles.local_only is None

    page.modes.buttons[NetworkMode.LOCAL_ONLY].click()
    click(visible(window, LocalOnlyDialog).confirm_button)
    assert app.profiles.selected == app.profiles.local_only
    assert window.restarts == [True]

    window, app, page = start()
    assert page.modes.value is NetworkMode.LOCAL_ONLY
    assert window.workspace.sidebar.network.kind.text() == "Local"
    assert not hasattr(page, "tcp_checkbox") and not hasattr(page, "host_input")
    texts = [text.text() for text in page.findChildren(QLabel) if text.isVisible()]
    assert strings.LOCAL_ONLY_NOTE in texts and "not an isolated network" in strings.LOCAL_ONLY_NOTE
    page.lan_checkbox.setChecked(False)
    click(page.apply_button)
    assert not app.settings.current.lan_enabled


def test_private_client_shows_only_its_own_connection(start):
    _, app, page = start()
    app.update_settings(tcp_enabled=True, tcp_host="node.example.org", tcp_port=1234)
    profile = add(app, connection=ConnectionType.TCP_CLIENT, joined=True, host="10.0.0.1", port=1)
    app.profiles.select(profile.id)
    window, app, page = start()
    assert window.workspace.sidebar.network.kind.text() == "Private"
    assert not hasattr(page, "tcp_checkbox") and not hasattr(page, "lan_checkbox")
    shown = [box.text() for box in page.findChildren(QLineEdit)]
    assert "10.0.0.1" in shown and "node.example.org" not in shown
    assert page.role_label.text() == strings.ROLES[ConnectionType.TCP_CLIENT]

    page.host_input.setText("bad host")
    click(page.apply_button)
    assert "hostname" in page.network_note.text()
    page.host_input.setText("10.0.0.2")
    page.port_input.setText("4242")
    click(page.apply_button)
    assert app.profiles.get(profile.id).endpoint == "10.0.0.2:4242"
    assert page.restart_notice.isVisible()
    click(page.restart_button)
    assert window.restarts == [True]


def test_hosting_starts_only_after_it_was_applied(start):
    _, app, _ = start()
    profile = add(app, connection=ConnectionType.TCP_HOST, host="127.0.0.1", port=4242)
    app.profiles.select(profile.id)
    _, app, page = start()
    assert not page.hosting.enabled.isChecked()
    page.hosting.enabled.setChecked(True)
    assert not app.profiles.get(profile.id).hosting_enabled
    click(page.apply_button)
    assert app.profiles.get(profile.id).hosting_enabled
    assert page.restart_notice.isVisible()


# --- Create and join ------------------------------------------------------------------------------


def test_create_private_local_network(start):
    window, app, page = start()
    click(page.create_button)
    form = visible(window, CreateNetworkDialog)
    assert form.passwords.password.echoMode() is QLineEdit.EchoMode.Password
    assert not form.hosting.isVisible()
    click(form.confirm_button)
    assert form.error.text() == "Enter a name."
    form.name_input.setText("Friends")
    form.passwords.password.setText(PASSWORD)
    click(form.confirm_button)
    assert form.error.text() == strings.PASSWORDS_DIFFER
    form.passwords.confirmation.setText(PASSWORD)
    click(form.confirm_button)
    assert not form.isVisible()

    profile = app.profiles.all()[-1]
    assert (profile.display_name, profile.connection) == ("Friends", ConnectionType.LAN)
    assert profile.is_owner and app.profiles.password(profile.id) == PASSWORD
    details = visible(window, NetworkCreatedDialog)
    assert profile.network_id in details.details.text()
    assert PASSWORD not in details.details.text()
    click(details.copy_details)
    assert QGuiApplication.clipboard().text() == details.details.text()
    click(details.copy_password)
    assert QGuiApplication.clipboard().text() == PASSWORD
    click(details.cancel_button)
    assert app.profiles.selected.is_original and window.restarts == []
    QGuiApplication.clipboard().clear()


def test_create_hosted_network(start, monkeypatch):
    window, app, page = start()
    vpn = ListenAddress("10.1.2.3", "Some VPN")
    monkeypatch.setattr(type(app), "listen_addresses", staticmethod(lambda: [vpn]))
    click(page.create_button)
    form = visible(window, CreateNetworkDialog)
    form.name_input.setText("Family")
    form.connection.select(ConnectionType.TCP_HOST)
    form.access.select(AccessMode.PASSWORD)
    assert form.hosting.isVisible() and not form.hosting.enabled.isChecked()
    assert form.hosting.address == "10.1.2.3"  # Never all adapters without a decision.
    click(form.passwords.generate)
    assert form.passwords.password.is_revealed
    password = form.passwords.password.text()
    form.hosting.port_input.setText("70000")
    click(form.confirm_button)
    assert "65535" in form.error.text()
    form.hosting.port_input.setText("4343")
    form.hosting.enabled.setChecked(True)
    click(form.confirm_button)
    profile = app.profiles.all()[-1]
    assert (profile.endpoint, profile.hosting_enabled) == ("10.1.2.3:4343", True)
    assert app.profiles.password(profile.id) == password
    click(visible(window, NetworkCreatedDialog).confirm_button)
    assert app.profiles.selected.id == profile.id
    assert window.restarts == [True]


def test_join_a_network(start):
    window, app, page = start()
    click(page.join_button)
    click(visible(window, ImportInvitationDialog).manual_button)
    form = visible(window, JoinNetworkDialog)
    form.name_input.setText("Friends")
    form.id_input.setText("friends-network")
    form.host_input.setText("host.example.org")
    form.password.setText("short")  # The rules only apply to new networks.
    click(form.save_button)
    profile = app.profiles.all()[-1]
    assert (profile.connection, profile.endpoint) == (
        ConnectionType.TCP_CLIENT,
        "host.example.org:4242",
    )
    assert not profile.is_owner
    assert app.profiles.selected.is_original and window.restarts == []

    click(page.join_button)
    click(visible(window, ImportInvitationDialog).manual_button)
    form = visible(window, JoinNetworkDialog)
    form.connection.select(ConnectionType.LAN)
    assert not form.endpoint.isVisible()
    form.name_input.setText("At home")
    form.id_input.setText("home-network")
    form.password.setText(PASSWORD)
    click(form.confirm_button)
    assert app.profiles.selected.display_name == "At home"
    assert window.restarts == [True]


# --- Manage, password and leave -------------------------------------------------------------------


def test_manage_profiles_offers_only_what_is_possible(start):
    window, app, page = start()
    friends = add(app)
    joined = add(app, name="University", joined=True)
    click(page.manage_button)
    dialog = visible(window, ManageProfilesDialog)
    assert dialog.selected.is_original
    assert not dialog.open_button.isEnabled() and not dialog.delete_button.isEnabled()
    assert not dialog.password_button.isEnabled() and not dialog.leave_button.isEnabled()
    dialog.select(joined.id)
    assert dialog.password_button.text() == strings.ENTER_PASSWORD
    dialog.select(friends.id)
    assert dialog.password_button.text() == strings.CHANGE_PASSWORD

    click(dialog.rename_button)
    rename = visible(window, RenameProfileDialog)
    rename.name_input.setText("Best friends")
    click(rename.confirm_button)
    assert dialog.selected.display_name == "Best friends"

    click(dialog.leave_button)
    click(visible(window, ConfirmDialog).confirm_button)
    assert app.profiles.get(friends.id).state is ProfileState.LEFT
    assert not dialog.leave_button.isEnabled()
    assert dialog.password_button.text() == strings.ENTER_PASSWORD
    assert window.restarts == []

    click(dialog.delete_button)
    click(visible(window, ConfirmDialog).confirm_button)
    assert friends.id not in [p.id for p in app.profiles.all()]
    assert not app.profiles.paths_of(friends).root.exists()
    dialog.select(joined.id)
    click(dialog.open_button)
    assert app.profiles.selected.id == joined.id and window.restarts == [True]


@pytest.mark.parametrize("is_owner", [True, False])
def test_password_of_the_open_network_can_be_changed(start, is_owner):
    _, app, _ = start()
    profile = add(app, joined=not is_owner)
    app.profiles.select(profile.id)
    window, app, page = start()
    click(page.password_button)
    dialog = visible(window, PasswordDialog)
    assert (dialog.passwords is not None) == is_owner
    dialog.password.setText("new-password-for-all")
    if is_owner:
        click(dialog.confirm_button)
        assert dialog.error.text() == strings.PASSWORDS_DIFFER
        dialog.passwords.confirmation.setText("new-password-for-all")
    click(dialog.confirm_button)
    assert app.profiles.password(profile.id) == "new-password-for-all"
    assert page.restart_notice.isVisible()


def test_leaving_the_open_network_never_opens_the_public_one(start):
    _, app, _ = start()
    profile = add(app)
    app.profiles.select(profile.id)
    window, app, page = start()
    click(page.leave_button)
    question = visible(window, ConfirmDialog)
    assert not question.option.isChecked()
    click(question.confirm_button)
    assert window.restarts == [True]
    assert not app.profiles.has_password(profile.id)

    window, app, page = start()
    assert app.network_profile.id == profile.id
    assert app.network_configs == []  # The network is not started at all.
    assert not page.leave_button.isVisible()
    assert page.role_label.text() == strings.REJOIN_TEXT
    click(page.password_button)
    dialog = visible(window, PasswordDialog)
    dialog.password.setText(PASSWORD)
    click(dialog.confirm_button)
    assert app.profiles.get(profile.id).state is ProfileState.READY
    assert page.restart_notice.isVisible()


def test_data_of_the_open_network_are_only_deleted_after_a_second_question(start):
    _, app, _ = start()
    profile = add(app)
    app.profiles.select(profile.id)
    window, app, page = start()
    click(page.leave_button)
    question = visible(window, ConfirmDialog)
    question.option.setChecked(True)
    click(question.confirm_button)
    second = visible(window, ConfirmDialog)
    second.reject()
    assert app.profiles.get(profile.id).state is ProfileState.READY

    click(page.leave_button)
    question = visible(window, ConfirmDialog)
    question.option.setChecked(True)
    click(question.confirm_button)
    click(visible(window, ConfirmDialog).confirm_button)
    assert window.restarts == [True]
    location = app.profiles.paths_of(profile).root
    window, app, page = start()
    assert app.network_profile.is_original
    assert not location.exists()


# --- Status ---------------------------------------------------------------------------------------


def private_status(**values) -> NetworkStatus:
    values = {"mode": NetworkMode.PRIVATE, "membership": Membership.UNKNOWN} | values
    return NetworkStatus(phase=NetworkPhase.RUNNING, address_ready=True, **values)


TCP = TcpStatus(TcpState.CONNECTED, "10.0.0.1:4242")


@pytest.mark.parametrize(
    ("status", "headline", "detail"),
    [
        (private_status(tcp=TCP), "Connected, checking network", "10.0.0.1:4242"),
        (
            private_status(tcp=TCP, membership=Membership.NOT_VERIFIED),
            "Connected — private network not verified",
            "may be wrong",
        ),
        (
            private_status(tcp=TCP, membership=Membership.VERIFIED),
            "Private TCP Network",
            "10.0.0.1:4242",
        ),
        (
            private_status(host=HostStatus(True, True, "10.0.0.1:1")),
            "Hosting, nobody connected yet",
            "Listening on 10.0.0.1:1",
        ),
        (
            private_status(host=HostStatus(True, True, "10.0.0.1:1", 1, 0, 1)),
            "Hosting, no verified member",
            "wrong identifier or password",
        ),
        (
            private_status(
                host=HostStatus(True, True, "10.0.0.1:1", 2, 1), membership=Membership.VERIFIED
            ),
            "Private TCP Network",
            "1 member connected",
        ),
        (
            private_status(host=HostStatus(True, problem="Port 1 is already used.")),
            "Disconnected",
            "Port 1 is already used.",
        ),
        (private_status(), "Disconnected", "Hosting is switched off"),
    ],
)
def test_private_status_never_claims_more_than_is_proven(status, headline, detail):
    assert strings.network_headline(status) == headline
    assert detail in strings.network_detail(status)


def test_details_and_errors_are_shown(start, qtbot):
    window, app, page = start()
    refused = TcpStatus(TcpState.DISCONNECTED, "x:1", "The endpoint refused the connection.")
    status = NetworkStatus(phase=NetworkPhase.RUNNING, tcp=refused, address_ready=True)
    app.events.publish(NetworkStatusChanged(status))
    qtbot.waitUntil(page.last_error.isVisible)
    assert "refused" in page.last_error.text()
    assert not page.advanced.isVisible()
    click(page.advanced_button)
    assert page.advanced.isVisible()
    assert window.settings_dialog.isVisible()
