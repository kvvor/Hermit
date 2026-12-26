"""Invitations, QR codes and the members of a hosted network, as the user sees them."""

import time

import pytest
import RNS
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

from fakes import Restarts
from hermit.config.paths import AppPaths
from hermit.core import invitations
from hermit.core.errors import ValidationError
from hermit.core.events import MembersChanged
from hermit.core.identity_service import address_of_key
from hermit.models.access import Admission, InvitationState, MemberState
from hermit.models.network import NetworkPhase, NetworkStatus
from hermit.models.network_profile import AccessMode, ConnectionType, ProfileState, Transport
from hermit.ui import qr, strings
from hermit.ui.access_dialogs import (
    AccessDialog,
    ConfirmJoinDialog,
    CreateInvitationDialog,
    ImportInvitationDialog,
    InvitationDialog,
    SharedInvitationDialog,
)
from hermit.ui.components.widgets import ElidedLabel
from hermit.ui.dialogs import ConfirmDialog
from hermit.ui.network_dialogs import CreateNetworkDialog, NetworkCreatedDialog, PasswordDialog
from hermit.ui.settings_dialog import NETWORK

ONION = "2gzyxa5ihm7nsggfxnu52rck2vv4rvmdlkiu3zzui5du4xyclen53wid.onion"
PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
def start(tmp_path, show):
    """Starts Hermit with the selected profile. There is one data directory for each name."""
    users: dict[str, Restarts] = {}
    windows = []

    def start(name: str = "host"):
        restarts = users.setdefault(name, Restarts(AppPaths(tmp_path / name)))
        app = restarts.open()
        window = show(app)
        windows.append(window)
        window.restarts = []
        window.restart_requested.connect(lambda: window.restarts.append(True))
        return window, app

    yield start
    for window in windows:
        window.restart()
    for restarts in users.values():
        restarts.close()


def host_network(app, connection=ConnectionType.ONION_HOST, access=AccessMode.MEMBERS, **values):
    profile = app.profiles.create_private(
        name="Friends",
        network_id="friends-network",
        password=PASSWORD,
        connection=connection,
        user_name="Host",
        hosting_enabled=True,
        access=access,
        **values,
    )
    if connection is ConnectionType.ONION_HOST:
        app.profiles.save_onion_key(profile.id, "secret-key", ONION)
    app.profiles.select(profile.id)
    return profile


@pytest.fixture
def host(start):
    """The window of somebody who hosts an onion network with invitations."""
    _window, app = start()
    host_network(app)
    return start()


def dialog(window, kind):
    found = [d for d in window.findChildren(kind) if d.isVisible()]
    assert len(found) == 1, found
    return found[0]


def link_of(app, **values) -> str:
    chosen = {"lifetime": 86_400.0, "max_uses": 5, "needs_approval": True} | values
    return app.create_invitation(**chosen)[1]


def ask(app, link: str, name: str = "Anna") -> tuple[str, Admission]:
    """Somebody uses an invitation, as the gate reports it."""
    invitation = invitations.decode(link)
    key = RNS.Identity().get_public_key()
    return address_of_key(key), app.access.redeem(invitation.id, invitation.token, key, name)


def shown_texts(widget) -> str:
    return "\n".join(label.text() for label in widget.findChildren(ElidedLabel))


def button(widget, text: str):
    from PySide6.QtWidgets import QPushButton

    found = [b for b in widget.findChildren(QPushButton) if b.text() == text and b.isVisible()]
    assert found, text
    return found[0]


# --- QR codes -------------------------------------------------------------------------------------


@pytest.mark.parametrize("scale", [1, 3, 8])
def test_qr_code_can_be_read_again(qapp, host, scale):
    link = link_of(host[1])
    assert qr.read_codes(qr.qr_image(link, scale)) == [link]


def test_qr_code_in_a_photo_like_picture(qapp, host):
    """Between other things, coloured, slightly rotated and with a width that needs padding."""
    link = link_of(host[1])
    picture = QImage(1203, 1001, QImage.Format.Format_RGB32)
    picture.fill(QColor("#c8b89a"))
    painter = QPainter(picture)
    painter.fillRect(QRect(20, 20, 300, 90), QColor("#204080"))
    painter.translate(600, 500)
    painter.rotate(7)
    code = qr.qr_image(link, 7)
    painter.drawImage(-code.width() // 2, -code.height() // 2, code)
    painter.end()
    assert qr.read_codes(picture) == [link]


def test_saved_qr_code_and_files_that_are_no_pictures(qapp, host, tmp_path):
    link = link_of(host[1])
    path = tmp_path / "код.png"
    qr.save_qr(link, str(path))
    assert qr.read_file(str(path)) == [link]
    broken = tmp_path / "broken.png"
    broken.write_bytes(path.read_bytes()[:40])
    for name in (broken, tmp_path / "missing.png"):
        with pytest.raises(ValidationError, match="not a picture"):
            qr.read_file(str(name))
    with pytest.raises(ValidationError, match="could not be saved"):
        qr.save_qr(link, str(tmp_path / "missing" / "x.png"))
    empty = QImage(200, 200, QImage.Format.Format_RGB32)
    empty.fill(Qt.GlobalColor.white)
    assert qr.read_codes(empty) == [] and qr.read_codes(QImage()) == []


# --- Creating -------------------------------------------------------------------------------------


def test_create_onion_network_with_invitations(start):
    window, app = start()
    window.open_network_settings()
    window.settings_dialog.network.create_button.click()
    form = dialog(window, CreateNetworkDialog)
    assert form.passwords.isVisible() and not form.access_section.isVisible()
    form.name_input.setText("Friends")
    form.connection.select(ConnectionType.ONION_HOST)
    assert not form.passwords.isVisible() and not form.hosting.isVisible()
    assert form.onion_note.isVisible() and form.access.value is AccessMode.MEMBERS
    form.confirm_button.click()
    profile = app.profiles.all()[-1]
    assert profile.is_owner and profile.hosting_enabled and profile.host is None
    assert (profile.connection, profile.access, profile.transport, profile.port) == (
        ConnectionType.ONION_HOST,
        AccessMode.MEMBERS,
        Transport.TOR,
        4242,
    )
    assert len(app.profiles.password(profile.id)) >= 20
    created = dialog(window, NetworkCreatedDialog)
    assert not created.copy_password.isVisible() and not created.details.isVisible()


def test_create_show_and_revoke_an_invitation(host):
    window, app = host
    window.open_network_settings()
    page = window.settings_dialog.network
    page.invite_button.click()
    form = dialog(window, CreateInvitationDialog)
    assert form.approval.isChecked() and not form.endpoint.isVisible()
    assert (form.lifetime.currentText(), form.uses.currentText()) == ("24 hours", "1")
    form.lifetime.setCurrentIndex(form.lifetime.findText("7 days"))
    form.uses.setCurrentIndex(form.uses.findText("Unlimited"))
    form.confirm_button.click()

    invitation = app.access.invitations()[0]
    assert invitation.max_uses is None and invitation.needs_approval
    assert invitation.expires_at == pytest.approx(time.time() + 7 * 86_400, abs=10)
    result = dialog(window, InvitationDialog)
    link = app.access.link(invitation.id)
    result.copy_button.click()
    assert QGuiApplication.clipboard().text() == link
    assert qr.read_codes(result.grab().toImage()) == [link]  # As somebody else sees it.
    contents = invitations.decode(link)
    assert (contents.host, contents.port, contents.password) == (ONION, 4242, "")

    result.revoke_button.click()
    dialog(result, ConfirmDialog).confirm_button.click()
    assert app.access.invitations()[0].state(time.time()) is InvitationState.REVOKED
    assert ask(app, link)[1] is Admission.REVOKED


def test_tcp_host_has_to_enter_an_address_that_others_reach(start):
    _, app = start()
    host_network(app, ConnectionType.TCP_HOST, host="0.0.0.0", port=4242)
    window, app = start()
    window.open_network_settings()
    window.settings_dialog.network.invite_button.click()
    form = dialog(window, CreateInvitationDialog)
    assert form.endpoint.isVisible() and form.endpoint.input.text() == ""
    form.confirm_button.click()
    assert "Enter the address" in form.error.text()
    form.endpoint.input.setText("0.0.0.0")
    form.confirm_button.click()
    assert "Enter the address" in form.error.text() and app.access.invitations() == []
    form.endpoint.input.setText("10.8.0.2")
    form.confirm_button.click()
    contents = invitations.decode(app.access.link(app.access.invitations()[0].id))
    assert (contents.host, contents.transport) == ("10.8.0.2", Transport.DIRECT)


def test_network_with_a_password_explains_that_its_link_cannot_be_revoked(start):
    _, app = start()
    host_network(app, access=AccessMode.PASSWORD)
    window, app = start()
    window.open_network_settings()
    page = window.settings_dialog.network
    assert not page.access_button.isVisible()
    page.invite_button.click()
    dialog(window, SharedInvitationDialog).confirm_button.click()
    result = dialog(window, InvitationDialog)
    assert not result.revoke_button.isVisible()
    contents = invitations.decode(result.link.text())
    assert contents.password == PASSWORD and contents.expires_at is None


# --- Members --------------------------------------------------------------------------------------


def test_requests_are_shown_and_decided(host, qtbot):
    window, app = host
    link = link_of(app)
    anna, admission = ask(app, link, "Anna <b>")
    assert admission is Admission.PENDING
    boris, _ = ask(app, link, "Boris")
    notice = window.workspace.requests_notice
    qtbot.waitUntil(notice.isVisible)
    assert notice.title.text() == "2 people ask to join your network."
    notice.review_button.click()
    access = dialog(window, AccessDialog)
    assert "Anna <b>" in shown_texts(access) and anna in shown_texts(access)

    # The newest or oldest request comes first. Decide about both with the buttons.
    button(access, strings.APPROVE).click()
    qtbot.waitUntil(lambda: app.access.pending_count == 1)
    qtbot.waitUntil(lambda: "Has not connected since" in shown_texts(access))
    button(access, strings.DENY).click()
    qtbot.waitUntil(lambda: app.access.pending_count == 0)
    qtbot.waitUntil(lambda: not notice.isVisible())
    states = {member.address: member.state for member in app.access.members()}
    assert set(states.values()) == {MemberState.ACTIVE, MemberState.DENIED}
    assert set(states) == {anna, boris}


def test_member_can_be_added_to_contacts_and_removed(host, qtbot):
    window, app = host
    removed = []
    app.access.on_removed = removed.append
    address, _ = ask(app, link_of(app, needs_approval=False), "Anna")
    window.manage_access()
    access = dialog(window, AccessDialog)
    button(access, strings.ADD_TO_CONTACTS).click()
    qtbot.waitUntil(lambda: app.contacts.get(address) is not None)
    qtbot.wait(20)
    button(access, strings.REMOVE).click()
    question = dialog(access, ConfirmDialog)
    assert "another invitation" in strings.REMOVE_ACCESS_TEXT and removed == []
    question.confirm_button.click()
    assert removed == [address]
    assert app.access.members()[0].state is MemberState.REMOVED
    button(access, strings.HISTORY).click()
    assert "removed" in shown_texts(access)


def test_list_of_invitations_follows_the_network(host, qtbot):
    window, app = host
    link = link_of(app, max_uses=1, needs_approval=False)
    window.manage_access()
    access = dialog(window, AccessDialog)
    assert "Friends #01" in shown_texts(access) and "Uses 0/1" in shown_texts(access)
    button(access, strings.QR).click()
    shown = dialog(access, InvitationDialog)
    assert shown.link.text() == link
    shown.confirm_button.click()
    ask(app, link)  # Publishes an event, as if it came from the network.
    qtbot.waitUntil(lambda: "Uses 0/1" not in shown_texts(access))
    button(access, strings.HISTORY).click()
    assert "Uses 1/1" in shown_texts(access)
    app.events.publish(MembersChanged(0))


def test_password_of_a_managed_network_is_replaced_without_showing_it(host):
    window, app = host
    window.open_network_settings()
    page = window.settings_dialog.network
    before = app.profiles.password(app.network_profile.id)
    page.password_button.click()
    assert not window.findChildren(PasswordDialog)
    dialog(window, ConfirmDialog).confirm_button.click()
    assert app.profiles.password(app.network_profile.id) != before
    assert page.network_note.text() == strings.PASSWORD_CHANGED


# --- Joining --------------------------------------------------------------------------------------


def test_joining_needs_a_confirmation(host, start):
    link = link_of(host[1], lifetime=18 * 3600.0)
    window, app = start("guest")
    window.open_network_settings()
    window.settings_dialog.network.join_button.click()
    form = dialog(window, ImportInvitationDialog)
    QGuiApplication.clipboard().setText(f"  {link[:200]}\n{link[200:]} ")  # From an e-mail.
    form.paste_button.click()
    question = dialog(window, ConfirmJoinDialog)
    assert len(app.profiles.all()) == 1  # Nothing was saved yet.
    texts = shown_texts(question)
    assert "Friends" in texts and "Tor Onion Service" in texts and "In 18 hours" in texts
    assert window.restarts == []
    question.user_name.setText("Guest name")
    question.confirm_button.click()

    profile = app.profiles.selected
    assert (profile.display_name, profile.state) == ("Friends", ProfileState.JOINING)
    assert profile.host_key == host[1]._identity.get_public_key().hex()
    assert (profile.endpoint, profile.transport) == (f"{ONION}:4242", Transport.TOR)
    assert not app.profiles.has_password(profile.id)
    assert window.restarts == [True]


def test_cancelled_invitation_leaves_nothing(host, start):
    link = link_of(host[1])
    window, app = start("guest")
    window.use_invitation()
    form = dialog(window, ImportInvitationDialog)
    form.link_input.setText(link)
    form.confirm_button.click()
    dialog(window, ConfirmJoinDialog).cancel_button.click()
    assert len(app.profiles.all()) == 1 and window.restarts == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda link: "", "not a Hermit invitation"),
        (lambda link: "https://example.org/", "not a Hermit invitation"),
        (lambda link: link[:-30], "is not valid|damaged"),
        (lambda link: link[:60] + ("A" if link[60] != "A" else "B") + link[61:], "valid|damaged"),
    ],
)
def test_damaged_invitations_are_explained(host, start, change, message):
    import re

    link = link_of(host[1])
    window, _app = start("guest")
    window.use_invitation()
    form = dialog(window, ImportInvitationDialog)
    form.link_input.setText(change(link))
    form.confirm_button.click()
    assert form.error.isVisible() and re.search(message, form.error.text())
    assert window.findChildren(ConfirmJoinDialog) == []


def test_expired_and_own_invitations_are_refused_before_anything_is_saved(host, start):
    window, app = host
    window.use_invitation()
    form = dialog(window, ImportInvitationDialog)
    form.link_input.setText(link_of(app))
    form.confirm_button.click()
    assert form.error.text() == strings.OWN_INVITATION

    link = link_of(app, lifetime=0.0)
    window, _app = start("guest")
    window.use_invitation()
    form = dialog(window, ImportInvitationDialog)
    form.link_input.setText(link)
    form.confirm_button.click()
    assert "expired" in form.error.text()


def test_qr_code_from_a_picture_and_from_the_screen(host, start, tmp_path, monkeypatch):
    link = link_of(host[1])
    path = str(tmp_path / "invitation.png")
    qr.save_qr(link, path)
    window, _app = start("guest")
    window.use_invitation()
    form = dialog(window, ImportInvitationDialog)
    monkeypatch.setattr(qr, "read_screens", lambda: [])
    form.scan_button.click()
    assert form.error.text() == strings.NO_QR_ON_SCREEN
    monkeypatch.setattr(qr, "read_screens", lambda: ["https://example.org"])
    form.scan_button.click()
    assert form.error.text() == strings.QR_IS_NO_INVITATION
    monkeypatch.setattr(qr, "read_screens", lambda: [link, link[:-1] + "x"])
    form.scan_button.click()
    assert form.error.text() == strings.SEVERAL_QR_CODES
    form.read_image(path)
    assert form.link_input.text() == link
    dialog(window, ConfirmJoinDialog)


def test_known_network_keeps_its_identity(host, start):
    link = link_of(host[1])
    window, app = start("guest")
    first = app.profiles.join_with_invitation(invitations.decode(link), "Guest")
    window.use_invitation()
    form = dialog(window, ImportInvitationDialog)
    form.link_input.setText(link_of(host[1]))
    form.confirm_button.click()
    question = dialog(window, ConfirmJoinDialog)
    assert not question.user_name.isVisible()
    question.confirm_button.click()
    assert [p.id for p in app.profiles.all() if p.is_private] == [first.id]


def test_waiting_and_refused_requests_are_explained(host, start):
    from hermit.models.access import JoinState, JoinStatus
    from hermit.models.network_profile import NetworkMode

    link = link_of(host[1])
    _window, app = start("guest")
    profile = app.profiles.join_with_invitation(invitations.decode(link), "Guest")
    app.profiles.select(profile.id)
    window, _app = start("guest")
    notice = window.workspace.connection_notice

    def show(state: JoinState, refusal: Admission | None = None) -> None:
        joining = JoinStatus(state, refusal)
        window.workspace.set_status(
            NetworkStatus(NetworkPhase.RUNNING, mode=NetworkMode.PRIVATE, joining=joining)
        )

    show(JoinState.WAITING_FOR_APPROVAL)
    assert notice.isVisible() and notice.title.text() == strings.WAITING_TITLE
    show(JoinState.REFUSED, Admission.EXPIRED)
    assert notice.title.text() == strings.REFUSED_TITLE and "expired" in notice.text.text()
    assert notice.invitation_button.isVisible() and not notice.retry_button.isVisible()
    notice.invitation_button.click()
    assert not dialog(window, ImportInvitationDialog).manual_button.isVisible()


def test_page_of_a_member_offers_nothing_that_only_the_host_can_do(host, start):
    link = link_of(host[1])
    _window, app = start("guest")
    profile = app.profiles.join_with_invitation(invitations.decode(link), "Guest")
    app.profiles.select(profile.id)
    window, _app = start("guest")
    window.open_settings()
    window.settings_dialog.show_page(NETWORK)
    page = window.settings_dialog.network
    assert not page.invite_button.isVisible() and not page.access_button.isVisible()
    assert not page.password_button.isVisible() and page.leave_button.isVisible()
    assert page.role_label.text() == strings.JOINING_ROLE
    assert page.transport.value is Transport.TOR
    assert not page.transport.choices.buttons[Transport.DIRECT].isEnabled()
