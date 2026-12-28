"""The main window: onboarding on first launch, then sidebar and conversations."""

import logging
from enum import Enum

from PySide6.QtCore import QEvent, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
)

from hermit import APP_NAME, DISPLAY_VERSION
from hermit.application import HermitApplication
from hermit.core.errors import HermitError
from hermit.core.events import (
    AddressAnnounced,
    ConversationsChanged,
    DiscoveryChanged,
    Event,
    GroupChanged,
    InvalidMessageRejected,
    MembersChanged,
    MessageAdded,
    MessageDeleted,
    MessageUpdated,
    NetworkJoined,
    NetworkStatusChanged,
    QuarantineChanged,
    UpdateStatusChanged,
)
from hermit.models.group import Group, GroupState, group_id_of
from hermit.models.network import NetworkStatus, TcpState
from hermit.models.network_profile import NetworkMode, NetworkProfile
from hermit.models.update import UpdateState, UpdateStatus
from hermit.ui import icons, strings
from hermit.ui.access_dialogs import AccessDialog, ImportInvitationDialog
from hermit.ui.appearance import Appearance
from hermit.ui.chat_view import ChatView
from hermit.ui.components.atmosphere import AtmosphereSurface, GrainSurface
from hermit.ui.components.contact_list import ContactList
from hermit.ui.components.conversation_list import ConversationList
from hermit.ui.components.forms import Notice
from hermit.ui.components.notices import ConnectionNotice, RequestsNotice
from hermit.ui.components.status_view import NetworkLabel, StatusView
from hermit.ui.components.update_indicator import UpdateIndicator, UpdateNotice
from hermit.ui.components.widgets import (
    ElidedLabel,
    LogoLabel,
    icon_button,
    label,
    line,
    push_button,
)
from hermit.ui.connection_panel import ConnectionPanel
from hermit.ui.conversation_view import ConversationView
from hermit.ui.dialogs import ConfirmDialog, ContactDialog
from hermit.ui.discovery_view import DiscoveryView
from hermit.ui.event_bridge import EventBridge
from hermit.ui.group_dialogs import GroupDialog
from hermit.ui.group_view import GroupView
from hermit.ui.onboarding import OnboardingView
from hermit.ui.settings_dialog import NETWORK, PRIVACY, UPDATES, SettingsDialog
from hermit.ui.theme import COLORS
from hermit.ui.update_dialog import UpdateDialog
from hermit.updates.first_start import FirstStart

log = logging.getLogger(__name__)

_NOTICE_MS = 15_000
_EMPTY_PAGE, _CHAT_PAGE, _DISCOVERY_PAGE = range(3)


class Tab(Enum):
    MESSAGES = strings.MESSAGES
    CONTACTS = strings.CONTACTS
    DISCOVERY = strings.DISCOVERY


class Sidebar(GrainSurface):
    #: The user has chosen a section.
    tab_chosen = Signal(object)
    new_contact_requested = Signal()
    new_group_requested = Signal()
    settings_requested = Signal()

    def __init__(self, appearance: Appearance, profile: NetworkProfile) -> None:
        super().__init__(appearance, COLORS.sidebar)
        self.setMinimumWidth(240)
        self.setMaximumWidth(420)
        self.profile_name = ElidedLabel(role="small")
        self.search = QLineEdit(placeholderText=strings.SEARCH, clearButtonEnabled=True)
        self.search.setAccessibleName(strings.SEARCH)
        self.search.addAction(
            icons.icon("search", 16, COLORS.text_muted), QLineEdit.ActionPosition.LeadingPosition
        )
        self.new_conversation = push_button(strings.NEW_CONVERSATION, "quiet", "plus")
        self.new_menu = QMenu(self.new_conversation)
        self.new_contact = self.new_menu.addAction(icons.icon("user"), strings.NEW_CONTACT)
        self.new_contact.setShortcut(QKeySequence(QKeySequence.StandardKey.New))
        self.new_contact.triggered.connect(self.new_contact_requested)
        self.new_group = self.new_menu.addAction(icons.icon("users"), strings.NEW_GROUP)
        self.new_group.setShortcut(QKeySequence("Ctrl+G"))
        self.new_group.triggered.connect(self.new_group_requested)
        self.new_conversation.setMenu(self.new_menu)
        self.tabs: dict[Tab, QPushButton] = {}
        group = QButtonGroup(self)
        sections = QHBoxLayout()
        sections.setContentsMargins(12, 0, 12, 10)
        sections.setSpacing(4)
        for tab in Tab:
            button = push_button(tab.value, "tab")
            button.setCheckable(True)
            # Not "clicked": screen readers only toggle a button that can be checked.
            button.toggled.connect(
                lambda checked, tab=tab: self.tab_chosen.emit(tab) if checked else None
            )
            group.addButton(button)
            self.tabs[tab] = button
            sections.addWidget(button, 1)
        self.tabs[Tab.MESSAGES].setChecked(True)
        self.conversations = ConversationList()
        self.contacts = ContactList()
        self.empty = label(role="secondary")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.empty.setContentsMargins(0, 24, 0, 0)
        self.lists = QStackedWidget()
        self.lists.addWidget(self.conversations)
        self.lists.addWidget(self.contacts)
        self.lists.addWidget(self.empty)
        self.notice = label(role="small", wrap=True)
        self.notice.hide()
        self.announce_hint = AnnounceHint()
        self.announce_hint.hide()
        self.update_notice = UpdateNotice()
        self.update_notice.hide()
        self.update_indicator = UpdateIndicator()
        self.update_indicator.hide()
        self.network = NetworkLabel(profile)
        self.status = StatusView(clickable=True)
        self.settings_button = icon_button("settings", f"{strings.SETTINGS} (Ctrl+,)")
        self.settings_button.clicked.connect(self.settings_requested)

        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label(APP_NAME, "brand"))
        names.addWidget(self.profile_name)
        header = QHBoxLayout()
        header.setContentsMargins(16, 14, 16, 12)
        header.setSpacing(12)
        header.addWidget(LogoLabel(40))
        header.addLayout(names, 1)
        tools = QVBoxLayout()
        tools.setContentsMargins(12, 0, 12, 8)
        tools.setSpacing(6)
        tools.addWidget(self.search)
        tools.addWidget(self.new_conversation)
        connection = QVBoxLayout()
        connection.setSpacing(3)
        self.network.setContentsMargins(6, 2, 6, 0)
        connection.addWidget(self.network)
        connection.addWidget(self.status)
        footer = QHBoxLayout()
        footer.setContentsMargins(10, 8, 10, 8)
        footer.setSpacing(8)
        footer.addLayout(connection, 1)
        footer.addWidget(self.settings_button)
        notices = QHBoxLayout()
        notices.setContentsMargins(16, 4, 16, 8)
        notices.addWidget(self.notice)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(header)
        layout.addLayout(sections)
        layout.addLayout(tools)
        layout.addWidget(self.lists, 1)
        hints = QVBoxLayout()
        hints.setContentsMargins(12, 0, 12, 8)
        hints.setSpacing(8)
        for hint in (self.announce_hint, self.update_notice, self.update_indicator):
            hints.addWidget(hint)
        layout.addLayout(notices)
        layout.addLayout(hints)
        layout.addWidget(line())
        layout.addLayout(footer)

        self._quarantined = 0
        self._notice_timer = QTimer(self, singleShot=True, interval=_NOTICE_MS)
        self._notice_timer.timeout.connect(self._show_quarantine)
        self.search.textChanged.connect(self._on_search)
        self.update_empty_state()

    def set_quarantined(self, count: int) -> None:
        self._quarantined = count
        if not self._notice_timer.isActive():
            self._show_quarantine()

    def show_notice(self, text: str) -> None:
        self.notice.setText(text)
        self.notice.show()
        self._notice_timer.start()

    @property
    def tab(self) -> Tab:
        return next(tab for tab, button in self.tabs.items() if button.isChecked())

    def show_tab(self, tab: Tab) -> None:
        self.tabs[tab].setChecked(True)
        self.update_empty_state()

    def update_empty_state(self) -> None:
        """Show the list of the section, or why it is empty."""
        current, text = self.conversations, strings.NO_CONVERSATIONS
        count = self.conversations.conversation_model.rowCount()
        if self.tab is Tab.CONTACTS:
            current, text = self.contacts, strings.NO_ACCEPTED_CONTACTS
            count = self.contacts.count()
        self.empty.setText(strings.NO_SEARCH_RESULTS if self.search.text().strip() else text)
        self.lists.setCurrentWidget(current if count else self.empty)

    def _on_search(self, text: str) -> None:
        self.conversations.set_filter(text)
        self.contacts.set_filter(text)
        self.update_empty_state()

    def _show_quarantine(self) -> None:
        self.notice.setText(strings.quarantine_text(self._quarantined))
        self.notice.setVisible(self._quarantined > 0)


class AnnounceHint(Notice):
    """Explains why nobody writes.

    Nodes of the public network do not search for an address that they do not know, and they
    forget it when the connection of this computer ends.
    """

    def __init__(self) -> None:
        self.dismiss_button = push_button(strings.DO_NOT_SHOW_AGAIN, "link")
        self.announce_button = push_button(strings.ANNOUNCE_NOW, "link")
        super().__init__(self.dismiss_button, self.announce_button)
        self.text.setText(strings.NOT_ANNOUNCED_TEXT)


class Workspace(QSplitter):
    """Sidebar and conversation area. Exists as soon as there is a profile."""

    #: The user wants to see a page of the settings, or the people of the hosted network.
    network_settings_requested = Signal()
    privacy_settings_requested = Signal()
    invitation_requested = Signal()
    access_requested = Signal()
    update_requested = Signal()
    update_settings_requested = Signal()

    def __init__(self, app: HermitApplication, appearance: Appearance) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self._app = app
        self.sidebar = Sidebar(appearance, app.network_profile)
        self.chat = ChatView(app.contacts, app.messaging, app.receipts)
        self.group_chat = GroupView(
            app.groups, app.group_messages, app.contacts, app.messaging, app.receipts
        )
        self.views = QStackedWidget()
        self.views.addWidget(self.chat)
        self.views.addWidget(self.group_chat)
        self.empty_state = AtmosphereSurface(appearance, COLORS.chat)
        empty = QVBoxLayout(self.empty_state)
        empty.addStretch(1)
        empty.addWidget(LogoLabel(112, opacity=0.55), 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addSpacing(8)
        empty.addWidget(label(strings.EMPTY_STATE, "secondary"), 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch(1)
        chat_surface = GrainSurface(appearance, COLORS.chat)
        chat_layout = QVBoxLayout(chat_surface)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.addWidget(self.views)
        self.discovery = DiscoveryView(app)
        discovery_surface = GrainSurface(appearance, COLORS.chat)
        discovery_layout = QVBoxLayout(discovery_surface)
        discovery_layout.setContentsMargins(0, 0, 0, 0)
        discovery_layout.addWidget(self.discovery)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.empty_state)
        self.stack.addWidget(chat_surface)
        self.stack.addWidget(discovery_surface)
        #: What was open before Discovery.
        self._last_page = _EMPTY_PAGE
        self.connection_notice = ConnectionNotice(app.network_profile.display_name)
        self.connection_notice.hide()
        self.requests_notice = RequestsNotice()
        self.requests_notice.hide()
        main = GrainSurface(appearance, COLORS.chat)
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        main_layout.addWidget(self.connection_notice)
        main_layout.addWidget(self.requests_notice)
        main_layout.addWidget(self.stack, 1)
        self.panel: ConnectionPanel | None = None
        self._status = app.network_status

        self.addWidget(self.sidebar)
        self.addWidget(main)
        self.setHandleWidth(1)
        self.setChildrenCollapsible(False)
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)
        self.setSizes([300, 820])

        self.sidebar.tab_chosen.connect(self.show_tab)
        for entries in (self.sidebar.conversations, self.sidebar.contacts):
            entries.opened.connect(self.open_conversation)
            entries.confirmed.connect(lambda: self.view.focus_input())
        self.sidebar.status.clicked.connect(self.show_connection)
        self.discovery.message_requested.connect(self.write_to)
        self.discovery.privacy_settings_requested.connect(self.privacy_settings_requested)
        self.discovery.announce.announced.connect(self.update_announce_hint)
        self.connection_notice.retry_requested.connect(app.retry_connection)
        self.connection_notice.settings_requested.connect(self.network_settings_requested)
        self.connection_notice.invitation_requested.connect(self.invitation_requested)
        self.requests_notice.review_requested.connect(self.access_requested)
        for view in (self.chat, self.group_chat):
            view.closed.connect(self._show_empty_state)
        hint = self.sidebar.announce_hint
        hint.announce_button.clicked.connect(self._announce)
        hint.dismiss_button.clicked.connect(self._dismiss_announce_hint)
        self.sidebar.update_indicator.clicked.connect(self.update_requested)
        notice = self.sidebar.update_notice
        notice.settings_button.clicked.connect(self.update_settings_requested)
        notice.accept_button.clicked.connect(self._accept_update_notice)
        self.sidebar.set_quarantined(app.messaging.quarantined_count())
        if app.network_profile.is_host:
            self.requests_notice.set_pending(app.access.pending_count)
        self.refresh_conversations()

    @property
    def view(self) -> ConversationView:
        """The kind of conversation that is open, or was open last."""
        return self.chat if self.views.currentWidget() is self.chat else self.group_chat

    def open_conversation(self, address: str) -> None:
        view = self.chat if group_id_of(address) is None else self.group_chat
        if view is not self.view:
            self.view.leave()
            self.views.setCurrentWidget(view)
        self._leave_discovery(_CHAT_PAGE)
        view.open(address)
        self._mark_opened()

    def write_to(self, address: str) -> None:
        """Open a conversation with somebody who may not be a contact, like after a search."""
        if self.view is not self.chat:
            self.view.leave()
            self.views.setCurrentWidget(self.chat)
        self._leave_discovery(_CHAT_PAGE)
        self.chat.open_new(address)
        self._mark_opened()
        self.chat.focus_input()

    def _mark_opened(self) -> None:
        self.sidebar.conversations.select(self.view.address)
        self.sidebar.contacts.select(self.view.address)

    def show_tab(self, tab: Tab) -> None:
        self.sidebar.show_tab(tab)
        if tab is Tab.DISCOVERY:
            if self.stack.currentIndex() != _DISCOVERY_PAGE:
                self._last_page = self.stack.currentIndex()
            self.stack.setCurrentIndex(_DISCOVERY_PAGE)
            self.sidebar.conversations.select(None)
            self.sidebar.contacts.select(None)
        elif self.stack.currentIndex() == _DISCOVERY_PAGE:
            self.stack.setCurrentIndex(self._last_page)
            self._mark_opened()
            self.view.window_activated()  # What is visible again may be read now.

    def _leave_discovery(self, page: int) -> None:
        self.stack.setCurrentIndex(page)
        if self.sidebar.tab is Tab.DISCOVERY:
            self.sidebar.show_tab(Tab.MESSAGES)

    def set_status(self, status: NetworkStatus) -> None:
        self._status = status
        self.sidebar.status.set_status(status)
        self.discovery.set_status(status)
        self.connection_notice.set_status(status)
        if self.panel is not None:
            self.panel.set_status(status)
        self.update_announce_hint()

    def show_connection(self) -> None:
        """Open the details above the indicator."""
        panel = ConnectionPanel(self.window(), self._app)
        panel.settings_requested.connect(self.network_settings_requested)
        panel.retry_requested.connect(self._app.retry_connection)
        panel.closed.connect(self._forget_panel)
        panel.set_status(self._status)
        self.panel = panel
        panel.open_above(self.sidebar.status)

    def _forget_panel(self) -> None:
        if self.panel is not None:
            self.panel.deleteLater()
            self.panel = None

    def update_announce_hint(self) -> None:
        """Only the public network needs it. The host of a private one asks all members."""
        status, settings = self._app.network_status, self._app.settings.current
        self.sidebar.announce_hint.setVisible(
            status.mode is NetworkMode.PUBLIC
            and status.tcp.state is TcpState.CONNECTED
            and status.address_ready
            and not settings.auto_announce
            and not self._app.has_announced
            and not settings.announce_hint_hidden
        )

    def _announce(self) -> None:
        try:
            self._app.announce()
        except HermitError as exc:
            self.sidebar.show_notice(exc.user_message)
        else:
            self.sidebar.show_notice(strings.ANNOUNCEMENT_SENT)
        self.update_announce_hint()

    def _dismiss_announce_hint(self) -> None:
        self._app.update_settings(announce_hint_hidden=True)
        self.update_announce_hint()

    def set_update_status(self, status: UpdateStatus) -> None:
        preferences = self._app.preferences
        self.sidebar.update_indicator.set_status(status, notify=preferences.update_notify)
        self.sidebar.update_notice.text.setText(strings.UPDATE_NOTICE[status.transport])
        self.sidebar.update_notice.setVisible(
            status.obstacle is None
            and preferences.update_checks
            and not preferences.update_notice_seen
        )

    def _accept_update_notice(self) -> None:
        self._app.update_preferences(update_notice_seen=True)
        self.sidebar.update_notice.hide()
        if self._app.updates is not None:
            self._app.updates.settings_changed()

    def refresh_network_name(self) -> None:
        opened = self._app.network_profile.id
        for profile in self._app.profiles.all():
            if profile.id == opened:
                self.sidebar.network.set_name(profile.display_name)

    def refresh_conversations(self) -> None:
        self.sidebar.profile_name.setText(self._app.profile.display_name)
        self.sidebar.conversations.set_conversations(self._app.messaging.conversations())
        self.sidebar.contacts.set_contacts(self._app.contacts.accepted())
        self.sidebar.update_empty_state()
        self.view.refresh()
        if self.discovery.isVisible():  # Otherwise it reads everything when it is opened.
            self.discovery.refresh()

    def _show_empty_state(self) -> None:
        self.sidebar.conversations.select(None)
        self.sidebar.contacts.select(None)
        self._last_page = _EMPTY_PAGE
        if self.stack.currentIndex() != _DISCOVERY_PAGE:
            self.stack.setCurrentIndex(_EMPTY_PAGE)


class MainWindow(QMainWindow):
    #: The window has closed, and Hermit should start again with the changed network.
    restart_requested = Signal()

    def __init__(
        self,
        app: HermitApplication,
        appearance: Appearance,
        first_start: FirstStart | None = None,
    ) -> None:
        super().__init__()
        self._app = app
        self._appearance = appearance
        #: The result of the last update, which the user has not seen yet.
        self._first_start = first_start or FirstStart(None)
        self.update_dialog: UpdateDialog | None = None
        self.workspace: Workspace | None = None
        self.onboarding: OnboardingView | None = None
        self.settings_dialog: SettingsDialog | None = None
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 720)
        self.setMinimumSize(800, 550)

        self._bridge = EventBridge(app.events, self)
        self._bridge.received.connect(self._on_event, Qt.ConnectionType.QueuedConnection)
        # Many messages can arrive at once. The list is read only once for all of them.
        self._refresh = QTimer(self, singleShot=True, interval=30)
        self._refresh.timeout.connect(self._refresh_workspace)

        if app.needs_profile:
            self.onboarding = OnboardingView(appearance, app.create_profile)
            self.onboarding.finished.connect(self._open_workspace)
            self.setCentralWidget(self.onboarding)
        else:
            self._open_workspace()

    def play_start_effect(self) -> None:
        view = self.onboarding or (self.workspace.empty_state if self.workspace else None)
        if view is not None:
            view.play_effect()

    def show_pending_notices(self) -> None:
        """Tell the user what they have to know after the start, one thing after the other."""
        if self._first_start.is_first:
            self.show_problem(strings.UPDATE_INSTALLED.format(version=DISPLAY_VERSION))
        problem, journal = self._first_start.problem, self._first_start.journal
        if problem is None or journal is None:
            self._show_announce_notice()
            return
        texts = [problem]
        if self._app.set_aside:
            texts += [strings.DATA_SET_ASIDE, "\n".join(map(str, self._app.set_aside))]
        title = strings.UPDATE_UNDONE.format(version=journal.new)
        dialog = ConfirmDialog(self, title, "\n\n".join(texts), strings.CLOSE, dangerous=False)
        dialog.cancel_button.hide()
        dialog.confirm_button.setFocus()
        dialog.finished.connect(self._first_start.acknowledge)
        dialog.finished.connect(self._show_announce_notice)
        dialog.open()

    def _show_announce_notice(self) -> None:
        """Tell the user of an older profile once what has changed about announcements."""
        if self.workspace is None or not self._app.settings.current.announce_notice:
            return
        dialog = ConfirmDialog(
            self,
            strings.ANNOUNCE_NOTICE_TITLE,
            strings.ANNOUNCE_NOTICE_TEXT,
            strings.KEEP_ON,
            dangerous=False,
        )
        dialog.cancel_button.setText(strings.TURN_OFF)
        dialog.cancel_button.clicked.connect(lambda: self._app.update_settings(auto_announce=False))
        # Also after closing the dialog in another way. Announcements then stay on.
        dialog.finished.connect(lambda: self._app.update_settings(announce_notice=False))
        dialog.confirm_button.setFocus()
        dialog.open()

    def show_problem(self, text: str) -> None:
        """Report something unexpected without interrupting the user."""
        if self.workspace is not None:
            self.workspace.sidebar.show_notice(text)

    @Slot()
    def _open_workspace(self) -> None:
        if not self._app.is_started:  # An existing profile was already started with Hermit.
            self._app.start()  # Returns at once. The network starts on its own thread.
        self.onboarding = None
        self.workspace = Workspace(self._app, self._appearance)
        sidebar = self.workspace.sidebar
        sidebar.new_contact_requested.connect(self.add_contact)
        sidebar.new_group_requested.connect(self.add_group)
        sidebar.settings_requested.connect(self.open_settings)
        self.workspace.network_settings_requested.connect(self.open_network_settings)
        self.workspace.privacy_settings_requested.connect(self.open_privacy_settings)
        self.workspace.invitation_requested.connect(self.use_invitation)
        self.workspace.access_requested.connect(self.manage_access)
        self.workspace.update_requested.connect(self.show_update)
        self.workspace.update_settings_requested.connect(self.open_update_settings)
        self.workspace.set_status(self._app.network_status)
        if self._app.updates is not None:
            self.workspace.set_update_status(self._app.updates.status)
        self.setCentralWidget(self.workspace)
        for keys, action in (
            (QKeySequence.StandardKey.Find, self._focus_search),
            (QKeySequence("Ctrl+,"), self.open_settings),
        ):
            QShortcut(QKeySequence(keys), self, activated=action)
        sidebar.search.setFocus()

    @Slot()
    def add_contact(self) -> None:
        assert self.workspace is not None
        dialog = ContactDialog(self, self._app.contacts.add)
        dialog.saved.connect(self._on_contact_added)
        dialog.open()

    @Slot()
    def add_group(self) -> None:
        groups = self._app.groups
        dialog = GroupDialog(
            self, self._app.contacts.accepted(), groups.free_places(), groups.create
        )
        dialog.saved.connect(self._on_group_created)
        dialog.open()

    @Slot()
    def use_invitation(self) -> None:
        dialog = ImportInvitationDialog(self, self._app)
        dialog.manual_button.hide()  # The page with the other ways is in the settings.
        dialog.joined.connect(self._open_joined)
        dialog.open()

    @Slot(object)
    def _open_joined(self, profile: NetworkProfile) -> None:
        self._app.profiles.select(profile.id)
        self.restart()

    @Slot()
    def manage_access(self) -> None:
        AccessDialog(self, self._app).open()

    @Slot()
    def open_network_settings(self) -> None:
        self._open_page(NETWORK)

    @Slot()
    def open_privacy_settings(self) -> None:
        self._open_page(PRIVACY)

    @Slot()
    def open_update_settings(self) -> None:
        self._open_page(UPDATES)

    @Slot()
    def show_update(self) -> None:
        """Open the new version, above the settings if they are open."""
        updates = self._app.updates
        if updates is None or updates.status.release is None or self.update_dialog is not None:
            return
        self.update_dialog = UpdateDialog(
            self.settings_dialog or self, updates, self._app.messaging.unfinished_count
        )
        self.update_dialog.finished.connect(self._on_update_dialog_closed)
        self.update_dialog.open()

    @Slot()
    def _on_update_dialog_closed(self) -> None:
        self.update_dialog = None

    def _set_update_status(self, status: UpdateStatus) -> None:
        assert self.workspace is not None
        self.workspace.set_update_status(status)
        if self.settings_dialog is not None:
            self.settings_dialog.set_update_status(status)
        if self.update_dialog is not None:
            self.update_dialog.set_status(status)
        if status.state is UpdateState.WAITING:
            self._close_everything()  # The helper continues as soon as this process has ended.

    def _open_page(self, page: int) -> None:
        if self.settings_dialog is None:
            self.open_settings()
        assert self.settings_dialog is not None
        self.settings_dialog.show_page(page)

    @Slot()
    def open_settings(self) -> None:
        self.settings_dialog = SettingsDialog(self, self._app, self._appearance)
        self.settings_dialog.finished.connect(self._on_settings_closed)
        self.settings_dialog.restart_requested.connect(self.restart)
        self.settings_dialog.update_requested.connect(self.show_update)
        self.settings_dialog.open()

    @Slot()
    def restart(self) -> None:
        """Close Hermit like the user would, then open it again."""
        self.restart_requested.emit()
        self._close_everything()

    def _close_everything(self) -> None:
        for dialog in self.findChildren(QDialog):  # A modal dialog would block the window.
            dialog.close()
        self.close()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.ActivationChange
            and self.isActiveWindow()
            and self.workspace is not None
        ):
            self.workspace.view.window_activated()

    def closeEvent(self, event: QCloseEvent) -> None:
        # The application stops the services after the event loop has ended.
        self._bridge.close()
        super().closeEvent(event)

    @Slot(object)
    def _on_event(self, event: Event) -> None:
        workspace = self.workspace
        if workspace is None:
            return
        match event:
            case MessageAdded(message):
                workspace.view.message_added(message)
                if not message.is_outgoing and not self.isActiveWindow():
                    QApplication.alert(self)
            case MessageUpdated(message):
                workspace.view.message_updated(message)
            case MessageDeleted(message):
                for view in (workspace.chat, workspace.group_chat):
                    view.message_deleted(message)
            case GroupChanged(group_id):
                workspace.group_chat.group_changed(group_id)
                self._notice_invitation(group_id)
            case ConversationsChanged():
                # Restarting the timer would delay the update as long as events keep arriving.
                if not self._refresh.isActive():
                    self._refresh.start()
            case QuarantineChanged(count):
                workspace.sidebar.set_quarantined(count)
            case InvalidMessageRejected():
                workspace.sidebar.show_notice(strings.INVALID_SIGNATURE)
            case NetworkStatusChanged(status):
                workspace.set_status(status)
                workspace.chat.refresh_route()
                if self.settings_dialog is not None:
                    self.settings_dialog.set_status(status)
            case UpdateStatusChanged(status):
                self._set_update_status(status)
            case DiscoveryChanged():
                if workspace.discovery.isVisible():
                    workspace.discovery.refresh()
            case MembersChanged(pending):
                workspace.requests_notice.set_pending(pending)
                for dialog in self.findChildren(AccessDialog):
                    dialog.refresh()
                if pending and not self.isActiveWindow():
                    QApplication.alert(self)
            case NetworkJoined():
                workspace.sidebar.show_notice(
                    strings.JOINED.format(name=self._app.network_profile.display_name)
                )
            case AddressAnnounced():
                workspace.update_announce_hint()
                workspace.discovery.announce.refresh()
                if self.settings_dialog is not None:
                    self.settings_dialog.network.show_last_announcement()

    def _notice_invitation(self, group_id: str) -> None:
        group = self._app.groups.get(group_id)
        is_invitation = group is not None and group.state is GroupState.INVITED
        if is_invitation and not self.isActiveWindow():
            QApplication.alert(self)

    @Slot()
    def _refresh_workspace(self) -> None:
        if self.workspace is not None:
            try:
                self.workspace.refresh_conversations()
            except HermitError as exc:
                log.exception("The conversation list could not be updated")
                self.show_problem(exc.user_message)

    @Slot(str)
    def _on_contact_added(self, address: str) -> None:
        """Open the conversation of a new contact or group."""
        assert self.workspace is not None
        self.workspace.sidebar.search.clear()
        self.workspace.refresh_conversations()
        self.workspace.open_conversation(address)
        # After the dialog has closed and given the focus back.
        QTimer.singleShot(0, self.workspace.view.focus_input)

    @Slot(object)
    def _on_group_created(self, group: Group) -> None:
        self._on_contact_added(group.conversation)

    @Slot()
    def _on_settings_closed(self) -> None:
        self.settings_dialog = None
        self._refresh_workspace()
        if self.workspace is not None:
            self.workspace.refresh_network_name()
            self.workspace.update_announce_hint()
            if self._app.updates is not None:
                self.workspace.set_update_status(self._app.updates.status)
            self.workspace.discovery.refresh()

    @Slot()
    def _focus_search(self) -> None:
        if self.workspace is not None:
            if self.workspace.discovery.isVisible():
                self.workspace.discovery.focus_search()
                return
            self.workspace.sidebar.search.setFocus()
            self.workspace.sidebar.search.selectAll()
