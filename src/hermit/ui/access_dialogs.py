"""Dialogs for invitations to a private network and for the people whom its host lets in."""

import time
from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from hermit.application import HermitApplication
from hermit.core import invitations
from hermit.core.errors import HermitError, ValidationError
from hermit.core.identity_service import address_of_key
from hermit.models.access import (
    HostedInvitation,
    Invitation,
    InvitationState,
    MemberState,
    NetworkMember,
)
from hermit.models.network_profile import AccessMode, ConnectionType, ProfileState
from hermit.ui import qr, strings
from hermit.ui.components.forms import ComboBox, Section, caption, field, row, scrollable
from hermit.ui.components.widgets import ElidedLabel, label, line, push_button
from hermit.ui.dialogs import BaseDialog, ConfirmDialog, show_error
from hermit.ui.formatting import time_ago
from hermit.ui.network_dialogs import CopyButton, FormDialog
from hermit.utils.validation import MAX_NAME_LENGTH, short_address

_HOUR = 3600.0
#: What can be chosen for a new invitation. The first entry of each list is the default.
_LIFETIMES = (24 * _HOUR, _HOUR, 7 * 24 * _HOUR, 30 * 24 * _HOUR, None)
_USES = (1, 5, 10, 25, None)


class _EndpointField(Section):
    """The address that others use to reach a TCP host. Only the host can know it."""

    def __init__(self, app: HermitApplication) -> None:
        super().__init__()
        profile = app.profiles.get(app.network_profile.id)
        self._is_needed = profile.connection is ConnectionType.TCP_HOST
        listen = profile.host or ""
        self.input = QLineEdit("" if listen in ("0.0.0.0", "::") else listen)
        self.body.addLayout(field(strings.REACHABLE_ADDRESS, self.input))
        self.body.addWidget(label(strings.REACHABLE_ADDRESS_HINT, "small", wrap=True))
        if not self._is_needed:
            self.hide()

    @property
    def value(self) -> str | None:
        if not self._is_needed:
            return None
        if not self.input.text().strip():
            raise ValidationError(strings.REACHABLE_ADDRESS_MISSING)
        return self.input.text().strip()


class CreateInvitationDialog(FormDialog):
    """Creates an individual invitation and shows it."""

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        super().__init__(parent, strings.CREATE_INVITATION_TITLE, 440)
        self._app = app
        profile = app.profiles.get(app.network_profile.id)
        self.lifetime = ComboBox()
        for lifetime in _LIFETIMES:
            self.lifetime.addItem(strings.lifetime_text(lifetime), lifetime)
        self.uses = ComboBox()
        for uses in _USES:
            self.uses.addItem(strings.UNLIMITED if uses is None else str(uses), uses)
        self.approval = QCheckBox(strings.REQUIRE_APPROVAL, checked=True)
        self.endpoint = _EndpointField(app)

        self.form.addWidget(label(strings.NETWORK_NAME_ROW, "field"))
        self.form.addWidget(ElidedLabel(profile.display_name))
        self.form.addWidget(label(strings.CONNECTION_TYPE, "field"))
        self.form.addWidget(label(strings.hosted_kind(profile)))
        self.form.addWidget(self.endpoint)
        self.form.addLayout(field(strings.EXPIRATION, self.lifetime))
        self.form.addLayout(field(strings.MAXIMUM_USES, self.uses))
        self.form.addWidget(self.approval)
        self.form.addWidget(label(strings.REQUIRE_APPROVAL_HINT, "small", wrap=True))
        button = push_button(strings.GENERATE_INVITATION, "primary")
        button.clicked.connect(self._create)
        self.add_buttons(button)

    def _create(self) -> None:
        def create() -> None:
            invitation, link = self._app.create_invitation(
                lifetime=self.lifetime.currentData(),
                max_uses=self.uses.currentData(),
                needs_approval=self.approval.isChecked(),
                endpoint_host=self.endpoint.value,
            )
            self.accept()
            InvitationDialog(self.parentWidget(), self._app, link, invitation).open()

        self.attempt(create)


class SharedInvitationDialog(FormDialog):
    """Asks how a TCP host can be reached, then shows the link with the network password."""

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        super().__init__(parent, strings.CREATE_INVITATION_TITLE, 440)
        self._app = app
        self.endpoint = _EndpointField(app)
        self.form.addWidget(label(strings.SHARED_INVITATION_TEXT, "secondary", wrap=True))
        self.form.addWidget(self.endpoint)
        button = push_button(strings.GENERATE_INVITATION, "primary")
        button.clicked.connect(self._create)
        self.add_buttons(button)

    def _create(self) -> None:
        def create() -> None:
            link = self._app.shared_invitation(self.endpoint.value)
            self.accept()
            InvitationDialog(self.parentWidget(), self._app, link).open()

        self.attempt(create)


class InvitationDialog(BaseDialog):
    """Shows an invitation as a link and as a QR code."""

    def __init__(
        self,
        parent: QWidget | None,
        app: HermitApplication,
        link: str,
        invitation: HostedInvitation | None = None,
    ) -> None:
        name = app.network_profile.display_name
        super().__init__(parent, strings.INVITATION_TITLE.format(name=name), 440)
        self._app, self._link, self._invitation = app, link, invitation
        self.link = QLineEdit(link, readOnly=True)
        self.link.setProperty("role", "mono")
        self.link.setAccessibleName(strings.INVITATION_LINK)
        self.link.setCursorPosition(0)
        self.copy_button = CopyButton(strings.COPY_INVITATION, lambda: link)
        self.save_button = push_button(strings.SAVE_QR_CODE, icon="qr")
        self.save_button.clicked.connect(self._choose_file)
        self.revoke_button = push_button(strings.REVOKE_INVITATION, "danger")
        self.revoke_button.clicked.connect(self._revoke)
        self.body.addWidget(self.link)
        self.body.addSpacing(4)
        self.body.addLayout(row(self.copy_button, self.save_button))
        self.body.addSpacing(8)
        self.body.addWidget(qr.QrView(link), 0, Qt.AlignmentFlag.AlignHCenter)
        self.body.addSpacing(8)
        if invitation is not None:
            summary = strings.invitation_summary(invitation, time.time())
            self.body.addWidget(label(summary, "secondary", wrap=True))
        warning = strings.INVITATION_WARNING if invitation else strings.SHARED_INVITATION_WARNING
        self.body.addWidget(label(warning, "small", wrap=True))
        done = push_button(strings.DONE, "primary")
        done.clicked.connect(self.accept)
        self.add_buttons(done, self.revoke_button)
        self.revoke_button.setVisible(invitation is not None)
        self.cancel_button.hide()

    def _choose_file(self) -> None:
        dialog = QFileDialog(self, strings.SAVE_QR_CODE)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter(strings.PNG_FILES)
        dialog.setDefaultSuffix("png")
        dialog.selectFile(strings.QR_FILE_NAME)
        dialog.fileSelected.connect(self.save_to)
        dialog.open()

    def save_to(self, path: str) -> None:
        _try(self, lambda: qr.save_qr(self._link, path))

    def _revoke(self) -> None:
        if self._invitation is not None:
            ask_to_revoke(self, self._app, self._invitation, self.accept)


class ImportInvitationDialog(FormDialog):
    """Takes an invitation from a link or a QR code. Reading it does not connect anything."""

    #: The profile of the network, after the user has confirmed.
    joined = Signal(object)
    manual_requested = Signal()

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        super().__init__(parent, strings.JOIN_PRIVATE_NETWORK, 460)
        self._app = app
        self.link_input = QLineEdit(placeholderText=strings.PASTE_LINK_HINT)
        self.link_input.setProperty("role", "mono")
        self.link_input.returnPressed.connect(self._continue)
        self.link_input.textChanged.connect(self.error.hide)
        self.paste_button = push_button(strings.PASTE_FROM_CLIPBOARD, icon="paste")
        self.paste_button.clicked.connect(self._paste)
        self.image_button = push_button(strings.IMPORT_QR_IMAGE, icon="image")
        self.image_button.clicked.connect(self._choose_image)
        self.scan_button = push_button(strings.SCAN_QR_CODE, icon="scan")
        self.scan_button.clicked.connect(self._scan)
        self.manual_button = push_button(strings.ENTER_MANUALLY)
        self.manual_button.clicked.connect(self._enter_manually)
        separator = QHBoxLayout()
        separator.addWidget(line(), 1)
        separator.addWidget(label(strings.OR, "small"))
        separator.addWidget(line(), 1)

        self.form.addLayout(field(strings.INVITATION_LINK, self.link_input))
        self.form.addLayout(row(self.paste_button, self.image_button))
        self.form.addLayout(row(self.scan_button))
        self.form.addWidget(label(strings.SCAN_QR_HINT, "small", wrap=True))
        self.form.addLayout(separator)
        self.form.addLayout(row(self.manual_button))
        button = push_button(strings.CONTINUE, "primary")
        button.clicked.connect(self._continue)
        self.add_buttons(button)
        self.link_input.setFocus()

    def _paste(self) -> None:
        self.link_input.setText(QGuiApplication.clipboard().text().strip())
        self._continue()

    def _choose_image(self) -> None:
        dialog = QFileDialog(self, strings.IMPORT_QR_IMAGE)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        dialog.setNameFilter(strings.PICTURE_FILES)
        dialog.fileSelected.connect(self.read_image)
        dialog.open()

    def read_image(self, path: str) -> None:
        self._use_code(lambda: qr.read_file(path), strings.NO_QR_IN_IMAGE)

    def _scan(self) -> None:
        self._use_code(qr.read_screens, strings.NO_QR_ON_SCREEN)

    def _use_code(self, read: Callable[[], list[str]], nothing_found: str) -> None:
        def use() -> None:
            codes = read()
            links = [code for code in codes if code.lower().startswith(invitations.PREFIX)]
            if not links:
                raise ValidationError(strings.QR_IS_NO_INVITATION if codes else nothing_found)
            if len(set(links)) > 1:
                raise ValidationError(strings.SEVERAL_QR_CODES)
            self.link_input.setText(links[0])

        if self.attempt(use):
            self._continue()

    def _continue(self) -> None:
        def show() -> None:
            invitation = invitations.decode(self.link_input.text())
            if invitations.is_expired(invitation, time.time()):
                raise ValidationError(invitations.EXPIRED)
            if self._app.profiles.is_own_network(invitation):
                raise ValidationError(strings.OWN_INVITATION)
            dialog = ConfirmJoinDialog(self.parentWidget(), self._app, invitation)
            dialog.joined.connect(self.joined)
            self.hide()  # Not closed: its signal is still needed.
            dialog.finished.connect(self.accept)
            dialog.open()

        self.attempt(show)

    def _enter_manually(self) -> None:
        self.accept()
        self.manual_requested.emit()


class ConfirmJoinDialog(FormDialog):
    """Shows what an invitation contains. Nothing is saved or connected before the user agrees."""

    joined = Signal(object)

    def __init__(
        self, parent: QWidget | None, app: HermitApplication, invitation: Invitation
    ) -> None:
        super().__init__(parent, strings.JOIN_TITLE, 460)
        self._app, self._invitation = app, invitation
        known = app.profiles.profile_of(invitation)
        host = address_of_key(bytes.fromhex(invitation.host_key))
        is_managed = invitation.access is AccessMode.MEMBERS
        facts = QGridLayout()
        facts.setHorizontalSpacing(20)
        facts.setVerticalSpacing(5)
        facts.setColumnStretch(1, 1)
        rows = [
            (strings.NETWORK_NAME, invitation.network_name),
            (strings.FACT_TRANSPORT, strings.invitation_transport(invitation)),
            (strings.FACT_ENDPOINT, strings.short_endpoint(f"{invitation.host}:{invitation.port}")),
            (strings.HOST_FINGERPRINT, short_address(host)),
            (strings.INVITATION_EXPIRES, strings.expires_in(invitation.expires_at, time.time())),
        ]
        if not invitation.host:
            rows.pop(2)
        for position, (name, value) in enumerate(rows):
            facts.addWidget(caption(name), position, 0)
            facts.addWidget(ElidedLabel(value), position, 1)
        self.user_name = QLineEdit(app.profile.display_name)
        self.user_name.setMaxLength(MAX_NAME_LENGTH)
        self.user_name.returnPressed.connect(self._join)
        self.form.addLayout(facts)
        self.form.addWidget(label(host, "address", selectable=True))
        self.form.addWidget(label(strings.FINGERPRINT_NOTE, "small", wrap=True))
        name_field = Section()
        name_field.body.addLayout(field(strings.YOUR_DISPLAY_NAME, self.user_name))
        self.form.addWidget(name_field)
        if is_managed:
            self.form.addWidget(label(strings.HOST_SEES_NAME, "small", wrap=True))
        note = strings.PRIVATE_IDENTITY_NOTE
        if known is not None:
            name_field.hide()
            is_member = known.state is ProfileState.READY
            text = strings.KNOWN_NETWORK_MEMBER if is_member else strings.KNOWN_NETWORK
            note = text.format(name=known.display_name)
        self.form.addWidget(label(note, "secondary", wrap=True))
        self.form.addWidget(label(strings.JOIN_RESTARTS, "small", wrap=True))
        button = push_button(strings.JOIN_CONFIRM, "primary")
        button.clicked.connect(self._join)
        self.add_buttons(button)

    def _join(self) -> None:
        def join() -> None:
            profile = self._app.profiles.join_with_invitation(
                self._invitation, self.user_name.text()
            )
            self.joined.emit(profile)
            self.accept()

        self.attempt(join)


class AccessDialog(BaseDialog):
    """The members and the invitations of the open network, for its host."""

    def __init__(self, parent: QWidget | None, app: HermitApplication) -> None:
        name = app.network_profile.display_name
        super().__init__(parent, strings.ACCESS_TITLE.format(name=name), 580)
        self._app = app
        self._shows_old = False
        self._area = scrollable(QWidget(objectName="transparent"))
        self._area.setFixedHeight(min(460, max(200, self._screen_height() - 280)))
        self.body.addWidget(self._area)
        button = push_button(strings.CREATE_INVITATION, "primary", "add-user")
        button.clicked.connect(self._create)
        self.add_buttons(button)
        self.cancel_button.setText(strings.CLOSE)
        self.refresh()

    def _screen_height(self) -> int:
        return self.screen().availableGeometry().height()

    def refresh(self) -> None:
        """Read everything again. Called after every change, also by the network."""
        position = self._area.verticalScrollBar().value()
        members = self._app.access.members()
        by_state = {
            state: [member for member in members if member.state is state] for state in MemberState
        }
        now = time.time()
        invitations_by_state: dict[InvitationState, list[HostedInvitation]] = {
            state: [] for state in InvitationState
        }
        for invitation in self._app.access.invitations():
            invitations_by_state[invitation.state(now)].append(invitation)

        content = QWidget(objectName="transparent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 12, 0)
        layout.setSpacing(8)
        if by_state[MemberState.PENDING]:
            layout.addWidget(label(strings.WANT_TO_JOIN, "section"))
            for member in by_state[MemberState.PENDING]:
                layout.addWidget(self._pending_entry(member, now))
            layout.addSpacing(8)
        layout.addWidget(label(strings.MEMBERS, "section"))
        for member in by_state[MemberState.ACTIVE]:
            layout.addWidget(self._member_entry(member, now))
        if not by_state[MemberState.ACTIVE]:
            layout.addWidget(label(strings.NO_MEMBERS, "small", wrap=True))
        layout.addSpacing(8)
        layout.addWidget(label(strings.ACTIVE_INVITATIONS, "section"))
        for invitation in invitations_by_state[InvitationState.ACTIVE]:
            layout.addWidget(self._invitation_entry(invitation, now))
        if not invitations_by_state[InvitationState.ACTIVE]:
            layout.addWidget(label(strings.NO_ACTIVE_INVITATIONS, "small", wrap=True))
        layout.addWidget(self._old_entries(by_state, invitations_by_state, now))
        layout.addStretch(1)
        self._area.setWidget(content)
        self._area.verticalScrollBar().setValue(position)

    # --- Entries ----------------------------------------------------------------------------------

    def _pending_entry(self, member: NetworkMember, now: float) -> QWidget:
        details = strings.asked_text(time_ago(member.updated_at, now))
        address = member.address
        return _Entry(
            member.display_name,
            [member.address, details],
            self._button(strings.APPROVE, lambda: self._app.access.approve(address), "primary"),
            self._button(strings.DENY, lambda: self._app.access.deny(address), "danger"),
        )

    def _member_entry(self, member: NetworkMember, now: float) -> QWidget:
        seen = member.last_seen_at
        details = strings.last_connected(time_ago(seen, now) if seen is not None else None)
        buttons = []
        if self._app.contacts.get(member.address) is None:
            buttons.append(self._button(strings.ADD_TO_CONTACTS, lambda: self._add_contact(member)))
        remove = push_button(strings.REMOVE, "danger")
        remove.clicked.connect(lambda: self._ask_to_remove(member))
        return _Entry(member.display_name, [member.address, details], *buttons, remove)

    def _invitation_entry(self, invitation: HostedInvitation, now: float) -> QWidget:
        copy = CopyButton(strings.COPY, lambda: self._link(invitation))
        show = push_button(strings.QR, icon="qr")
        show.clicked.connect(lambda: self._show_link(invitation))
        revoke = push_button(strings.REVOKE, "danger")
        revoke.clicked.connect(lambda: ask_to_revoke(self, self._app, invitation, self.refresh))
        return _Entry(
            self._title_of(invitation),
            [
                strings.created_text(time_ago(invitation.created_at, now)),
                *strings.invitation_facts(invitation, now),
            ],
            copy,
            show,
            revoke,
        )

    def _old_entries(
        self,
        members: dict[MemberState, list[NetworkMember]],
        links: dict[InvitationState, list[HostedInvitation]],
        now: float,
    ) -> QWidget:
        """Everything that is over. Hidden until the user wants to see it."""
        section = Section()
        toggle = push_button(strings.HISTORY, "quiet", "collapse" if self._shows_old else "expand")
        details = Section()
        count = 0
        for title, state in (
            (strings.EXPIRED_INVITATIONS, InvitationState.EXPIRED),
            (strings.REVOKED_INVITATIONS, InvitationState.REVOKED),
            (strings.USED_INVITATIONS, InvitationState.USED),
        ):
            if links[state]:
                details.body.addWidget(caption(title))
            for invitation in links[state]:
                count += 1
                text = f"{self._title_of(invitation)} · " + strings.uses_text(invitation)
                details.body.addWidget(ElidedLabel(text, "small"))
        former = members[MemberState.REMOVED] + members[MemberState.DENIED]
        if former:
            details.body.addWidget(caption(strings.FORMER_MEMBERS))
        for member in former:
            count += 1
            state_text = strings.FORMER_STATES[member.state]
            text = f"{member.display_name} · {short_address(member.address)} · {state_text}"
            details.body.addWidget(ElidedLabel(text, "small"))

        def show(visible: bool) -> None:
            self._shows_old = visible
            details.setVisible(visible)

        section.body.addSpacing(8)
        section.body.addWidget(line())
        toggle.setCheckable(True)
        toggle.setChecked(self._shows_old)
        toggle.toggled.connect(show)
        section.body.addLayout(row(toggle))
        section.body.addWidget(details)
        details.setVisible(self._shows_old)
        if not count:
            section.hide()
        return section

    def _title_of(self, invitation: HostedInvitation) -> str:
        return f"{self._app.network_profile.display_name} #{invitation.number:02d}"

    # --- Actions ----------------------------------------------------------------------------------

    def _button(self, text: str, action: Callable[[], object], variant: str = "") -> QPushButton:
        def run() -> None:
            _try(self, action)
            self.refresh()

        button = push_button(text, variant)
        # Not at once, because the refresh replaces the button itself. The dialog is the context,
        # so that the click is not lost if the network causes a refresh in between.
        button.clicked.connect(lambda: QTimer.singleShot(0, self, run))
        return button

    def _add_contact(self, member: NetworkMember) -> None:
        self._app.contacts.add(member.display_name, member.address)

    def _ask_to_remove(self, member: NetworkMember) -> None:
        dialog = ConfirmDialog(
            self,
            strings.REMOVE_ACCESS_TITLE.format(name=member.display_name),
            strings.REMOVE_ACCESS_TEXT,
            strings.REMOVE,
        )

        def remove(_: bool) -> None:
            _try(self, lambda: self._app.access.remove(member.address))
            self.refresh()

        dialog.confirmed.connect(remove)
        dialog.open()

    def _link(self, invitation: HostedInvitation) -> str:
        link = ""

        def read() -> None:
            nonlocal link
            link = self._app.access.link(invitation.id)

        _try(self, read)
        return link

    def _show_link(self, invitation: HostedInvitation) -> None:
        link = self._link(invitation)
        if link:
            dialog = InvitationDialog(self, self._app, link, invitation)
            dialog.finished.connect(self.refresh)
            dialog.open()

    def _create(self) -> None:
        dialog = CreateInvitationDialog(self, self._app)
        dialog.accepted.connect(self.refresh)
        dialog.open()


class _Entry(QFrame):
    """A name with some lines of text and buttons. The name may come from somebody else."""

    def __init__(self, title: str, details: list[str], *buttons: QPushButton) -> None:
        super().__init__(objectName="banner")
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(ElidedLabel(title, "contact"))
        for text in details:
            texts.addWidget(ElidedLabel(text, "small"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(8)
        layout.addLayout(texts, 1)
        for button in buttons:
            layout.addWidget(button)


def ask_to_revoke(
    parent: QWidget,
    app: HermitApplication,
    invitation: HostedInvitation,
    done: Callable[[], object],
) -> None:
    dialog = ConfirmDialog(parent, strings.REVOKE_TITLE, strings.REVOKE_TEXT, strings.REVOKE)

    def revoke(_: bool) -> None:
        if _try(parent, lambda: app.access.revoke(invitation.id)):
            done()

    dialog.confirmed.connect(revoke)
    dialog.open()


def _try(parent: QWidget, action: Callable[[], object]) -> bool:
    try:
        action()
    except HermitError as exc:
        show_error(parent, "Hermit", exc.user_message)
        return False
    return True
