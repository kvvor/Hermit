"""The privacy page of the settings: who can write, who is blocked, and what others learn."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from hermit.application import HermitApplication
from hermit.config.settings import MessagePolicy
from hermit.ui import strings
from hermit.ui.components.forms import (
    ChoiceGroup,
    ComboBox,
    Section,
    divided,
    field,
    new_page,
    row,
)
from hermit.ui.components.two_line_delegate import DETAIL_ROLE, TwoLineDelegate
from hermit.ui.components.widgets import label, push_button
from hermit.ui.dialogs import ConfirmDialog

_ADDRESS = Qt.ItemDataRole.UserRole
_LIMITS = (100, 500, 1000, 5000, 10_000)


class PrivacyPage(QWidget):
    """Every change is applied and saved at once, for the open network profile."""

    network_settings_requested = Signal()

    def __init__(self, app: HermitApplication) -> None:
        super().__init__(objectName="transparent")
        self._app = app
        page, layout = new_page(strings.SECTION_PRIVACY)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(page)
        for section in (
            self._policy_section(),
            self._receipts_section(),
            self._discovery_section(),
            self._blocked_section(),
            self._announce_section(),
        ):
            layout.addWidget(section)
        layout.addStretch(1)
        self.refresh()

    def _policy_section(self) -> QWidget:
        self.policy = ChoiceGroup(
            [(p, strings.POLICIES[p], strings.POLICY_HINTS[p]) for p in MessagePolicy]
        )
        self.policy.select(self._app.settings.current.message_policy)
        self.policy.group.buttonClicked.connect(self._save_policy)
        section = Section(strings.WHO_CAN_MESSAGE)
        section.body.addWidget(self.policy)
        section.body.addWidget(label(strings.FILTER_NOTE, "small", wrap=True))
        return section

    def _receipts_section(self) -> QWidget:
        self.receipts_checkbox = QCheckBox(
            strings.SEND_READ_RECEIPTS, checked=self._app.settings.current.send_read_receipts
        )
        self.receipts_checkbox.toggled.connect(
            lambda enabled: self._app.update_settings(send_read_receipts=enabled)
        )
        section = divided(strings.READ_RECEIPTS)
        section.body.addWidget(self.receipts_checkbox)
        section.body.addWidget(label(strings.READ_RECEIPTS_HINT, "small", wrap=True))
        return section

    def _discovery_section(self) -> QWidget:
        settings = self._app.settings.current
        self.discovery_checkbox = QCheckBox(
            strings.DISCOVERY_SHOW, checked=settings.discovery_enabled
        )
        self.history_checkbox = QCheckBox(
            strings.DISCOVERY_SAVE, checked=settings.discovery_history
        )
        self.hide_blocked_checkbox = QCheckBox(
            strings.DISCOVERY_HIDE_BLOCKED, checked=settings.discovery_hide_blocked
        )
        self.retention = ComboBox()
        self.retention.addItem(strings.SESSION_ONLY, None)
        for retention, text in strings.RETENTIONS.items():
            self.retention.addItem(text, retention)
        self.limit = ComboBox()
        for limit in sorted({*_LIMITS, settings.discovery_limit}):
            self.limit.addItem(str(limit), limit)
        self.limit.setCurrentIndex(self.limit.findData(settings.discovery_limit))
        self.clear_button = push_button(strings.CLEAR_DISCOVERY, icon="trash")
        self.clear_button.clicked.connect(self._ask_to_clear)
        self.discovery_note = label(role="success", wrap=True)
        self._show_history()

        self.discovery_checkbox.toggled.connect(
            lambda enabled: self._save_discovery(discovery_enabled=enabled)
        )
        self.history_checkbox.toggled.connect(
            lambda enabled: self._save_discovery(discovery_history=enabled)
        )
        self.hide_blocked_checkbox.toggled.connect(
            lambda enabled: self._save_discovery(discovery_hide_blocked=enabled)
        )
        self.retention.activated.connect(self._save_retention)
        self.limit.activated.connect(
            lambda _: self._save_discovery(discovery_limit=self.limit.currentData())
        )
        section = divided(strings.DISCOVERY)
        section.body.addWidget(self.discovery_checkbox)
        section.body.addWidget(label(strings.DISCOVERY_SHOW_HINT, "small", wrap=True))
        section.body.addWidget(self.history_checkbox)
        section.body.addWidget(label(strings.DISCOVERY_SAVE_HINT, "small", wrap=True))
        section.body.addWidget(self.hide_blocked_checkbox)
        section.body.addSpacing(4)
        lists = QHBoxLayout()
        lists.setSpacing(12)
        lists.addLayout(field(strings.DISCOVERY_KEEP, self.retention), 3)
        lists.addLayout(field(strings.DISCOVERY_LIMIT, self.limit), 2)
        section.body.addLayout(lists)
        section.body.addLayout(row(self.clear_button))
        section.body.addWidget(self.discovery_note)
        section.body.addWidget(label(strings.DISCOVERY_INDEPENDENT, "small", wrap=True))
        return section

    def _blocked_section(self) -> QWidget:
        self.blocked = QListWidget(objectName="profiles")
        self.blocked.setAccessibleName(strings.BLOCKED_USERS)
        self.blocked.setItemDelegate(TwoLineDelegate(self.blocked))
        self.blocked.setMouseTracking(True)
        self.blocked.itemSelectionChanged.connect(self._update_button)
        self._nobody = label(strings.NOBODY_BLOCKED, "small")
        self._nobody.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stack = QStackedWidget()
        self._stack.addWidget(self.blocked)
        self._stack.addWidget(self._nobody)
        frame = QFrame(objectName="banner")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(4, 4, 4, 4)
        inside.addWidget(self._stack)
        frame.setFixedHeight(156)
        self.unblock_button = push_button(strings.UNBLOCK)
        self.unblock_button.clicked.connect(self._unblock)
        section = divided(strings.BLOCKED_USERS)
        section.body.addWidget(label(strings.BLOCKED_USERS_HINT, "small", wrap=True))
        section.body.addWidget(frame)
        section.body.addLayout(row(self.unblock_button))
        return section

    def _announce_section(self) -> QWidget:
        self.announce_state = label(role="secondary", wrap=True)
        self.network_button = push_button(strings.OPEN_NETWORK_SETTINGS)
        self.network_button.clicked.connect(self.network_settings_requested)
        section = divided(strings.ANNOUNCEMENTS)
        section.body.addWidget(self.announce_state)
        section.body.addLayout(row(self.network_button))
        return section

    # --- State ------------------------------------------------------------------------------------

    def refresh(self) -> None:
        """Show what may have been changed somewhere else."""
        self.blocked.clear()
        for user in self._app.contacts.blocked():
            name = user.display_name or strings.UNKNOWN_SENDER
            item = QListWidgetItem(name)
            item.setData(DETAIL_ROLE, user.lxmf_address)
            item.setData(_ADDRESS, user.lxmf_address)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{name}, {user.lxmf_address}")
            self.blocked.addItem(item)
        self._stack.setCurrentIndex(0 if self.blocked.count() else 1)
        self._update_button()
        automatic = self._app.settings.current.auto_announce
        self.announce_state.setText(
            strings.AUTO_ANNOUNCE_IS_ON if automatic else strings.AUTO_ANNOUNCE_IS_OFF
        )

    def _update_button(self) -> None:
        self.unblock_button.setEnabled(bool(self.blocked.selectedItems()))

    def _save_policy(self) -> None:
        self._app.update_settings(message_policy=self.policy.value)

    def _show_history(self) -> None:
        """Without a history, the list exists as long as Hermit runs."""
        settings = self._app.settings.current
        kept = settings.discovery_retention if settings.discovery_history else None
        self.retention.setCurrentIndex(self.retention.findData(kept))
        for control in (self.history_checkbox, self.retention, self.limit):
            control.setEnabled(settings.discovery_enabled)
        self.hide_blocked_checkbox.setEnabled(settings.discovery_enabled)

    def _save_discovery(self, **changes: object) -> None:
        self._app.update_settings(**changes)
        self.discovery_note.setText("")
        self._show_history()

    def _save_retention(self) -> None:
        retention = self.retention.currentData()
        if retention is not None:
            self._save_discovery(discovery_retention=retention)
        self.history_checkbox.setChecked(retention is not None)

    def _ask_to_clear(self) -> None:
        dialog = ConfirmDialog(
            self.window(),
            strings.CLEAR_DISCOVERY_TITLE,
            strings.CLEAR_DISCOVERY_TEXT,
            strings.CLEAR,
        )
        dialog.confirmed.connect(lambda _: self._clear())
        dialog.open()

    def _clear(self) -> None:
        self._app.discovery.clear()
        self.discovery_note.setText(strings.CLEARED)

    def _unblock(self) -> None:
        for item in self.blocked.selectedItems():
            self._app.contacts.unblock(item.data(_ADDRESS))
        self.refresh()
