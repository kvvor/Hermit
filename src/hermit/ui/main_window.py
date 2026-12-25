"""The main window: onboarding on first launch, then sidebar and conversations."""

import logging

from PySide6.QtCore import QEvent, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QMenu,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
)

from hermit import APP_NAME
from hermit.application import HermitApplication
from hermit.core.errors import HermitError
from hermit.core.events import (
    AddressAnnounced,
    ConversationsChanged,
    Event,
    GroupChanged,
    InvalidMessageRejected,
    MessageAdded,
    MessageUpdated,
    NetworkStatusChanged,
    QuarantineChanged,
)
from hermit.models.group import Group, GroupState, group_id_of
from hermit.models.network import NetworkStatus, TcpState
from hermit.models.network_profile import NetworkMode, NetworkProfile
from hermit.ui import icons, strings
from hermit.ui.appearance import Appearance
from hermit.ui.chat_view import ChatView
from hermit.ui.components.atmosphere import AtmosphereSurface, GrainSurface
from hermit.ui.components.conversation_list import ConversationList
from hermit.ui.components.forms import Notice
from hermit.ui.components.status_view import NetworkLabel, StatusView
from hermit.ui.components.widgets import (
    ElidedLabel,
    LogoLabel,
    icon_button,
    label,
    line,
    push_button,
)
from hermit.ui.conversation_view import ConversationView
from hermit.ui.dialogs import ConfirmDialog, ContactDialog
from hermit.ui.event_bridge import EventBridge
from hermit.ui.group_dialogs import GroupDialog
from hermit.ui.group_view import GroupView
from hermit.ui.onboarding import OnboardingView
from hermit.ui.settings_dialog import SettingsDialog
from hermit.ui.theme import COLORS

log = logging.getLogger(__name__)

_NOTICE_MS = 15_000


class Sidebar(GrainSurface):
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
        self.conversations = ConversationList()
        self.empty = label(role="secondary")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.empty.setContentsMargins(0, 24, 0, 0)
        self.lists = QStackedWidget()
        self.lists.addWidget(self.conversations)
        self.lists.addWidget(self.empty)
        self.notice = label(role="small", wrap=True)
        self.notice.hide()
        self.announce_hint = AnnounceHint()
        self.announce_hint.hide()
        self.network = NetworkLabel(profile)
        self.status = StatusView()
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
        connection.setSpacing(6)
        connection.addWidget(self.network)
        connection.addWidget(self.status)
        footer = QHBoxLayout()
        footer.setContentsMargins(16, 10, 10, 12)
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
        layout.addLayout(tools)
        layout.addWidget(self.lists, 1)
        hints = QVBoxLayout()
        hints.setContentsMargins(12, 0, 12, 8)
        hints.addWidget(self.announce_hint)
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

    def update_empty_state(self) -> None:
        model = self.conversations.conversation_model
        self.empty.setText(
            strings.NO_SEARCH_RESULTS if model.is_filtered else strings.NO_CONVERSATIONS
        )
        self.lists.setCurrentIndex(0 if model.rowCount() else 1)

    def _on_search(self, text: str) -> None:
        self.conversations.set_filter(text)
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
        self.stack = QStackedWidget()
        self.stack.addWidget(self.empty_state)
        self.stack.addWidget(chat_surface)

        self.addWidget(self.sidebar)
        self.addWidget(self.stack)
        self.setHandleWidth(1)
        self.setChildrenCollapsible(False)
        self.setStretchFactor(0, 0)
        self.setStretchFactor(1, 1)
        self.setSizes([300, 820])

        self.sidebar.conversations.opened.connect(self.open_conversation)
        self.sidebar.conversations.confirmed.connect(lambda: self.view.focus_input())
        for view in (self.chat, self.group_chat):
            view.closed.connect(self._show_empty_state)
        hint = self.sidebar.announce_hint
        hint.announce_button.clicked.connect(self._announce)
        hint.dismiss_button.clicked.connect(self._dismiss_announce_hint)
        self.sidebar.set_quarantined(app.messaging.quarantined_count())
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
        self.stack.setCurrentIndex(1)
        view.open(address)
        if view.address is not None:
            self.sidebar.conversations.select(address)

    def set_status(self, status: NetworkStatus) -> None:
        self.sidebar.status.set_status(status)
        self.update_announce_hint()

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

    def refresh_network_name(self) -> None:
        opened = self._app.network_profile.id
        for profile in self._app.profiles.all():
            if profile.id == opened:
                self.sidebar.network.set_name(profile.display_name)

    def refresh_conversations(self) -> None:
        self.sidebar.profile_name.setText(self._app.profile.display_name)
        self.sidebar.conversations.set_conversations(self._app.messaging.conversations())
        self.sidebar.update_empty_state()
        self.view.refresh()

    def _show_empty_state(self) -> None:
        self.sidebar.conversations.select(None)
        self.stack.setCurrentIndex(0)


class MainWindow(QMainWindow):
    #: The window has closed, and Hermit should start again with the changed network.
    restart_requested = Signal()

    def __init__(self, app: HermitApplication, appearance: Appearance) -> None:
        super().__init__()
        self._app = app
        self._appearance = appearance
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
        self.workspace.set_status(self._app.network_status)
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
    def open_settings(self) -> None:
        self.settings_dialog = SettingsDialog(self, self._app, self._appearance)
        self.settings_dialog.finished.connect(self._on_settings_closed)
        self.settings_dialog.restart_requested.connect(self.restart)
        self.settings_dialog.open()

    @Slot()
    def restart(self) -> None:
        """Close Hermit like the user would, then open it again."""
        self.restart_requested.emit()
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
            case AddressAnnounced():
                workspace.update_announce_hint()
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

    @Slot()
    def _focus_search(self) -> None:
        if self.workspace is not None:
            self.workspace.sidebar.search.setFocus()
            self.workspace.sidebar.search.selectAll()
