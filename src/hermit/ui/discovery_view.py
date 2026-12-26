"""Users whose announcements were received in the open network."""

import time
from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import (
    QGuiApplication,
    QHideEvent,
    QKeySequence,
    QResizeEvent,
    QShortcut,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from hermit.application import HermitApplication
from hermit.core.errors import HermitError
from hermit.models.contact import ContactState
from hermit.models.discovery import PeerFilter, PeerOrder
from hermit.models.network import NetworkStatus
from hermit.ui import icons, strings
from hermit.ui.components.announce import AnnounceControl
from hermit.ui.components.forms import ComboBox, caption, scrollable
from hermit.ui.components.peer_list import PeerEntry, PeerList, select_entries
from hermit.ui.components.widgets import (
    Avatar,
    CopyAddressButton,
    ElidedLabel,
    icon_button,
    label,
    line,
    push_button,
    set_tooltip,
)
from hermit.ui.dialogs import ConfirmDialog, ContactDialog, show_error
from hermit.ui.formatting import date_and_time, time_ago
from hermit.ui.theme import COLORS

_DETAILS_WIDTH = 316
#: Below this width there is only room for the list or the details.
_WIDTH_FOR_BOTH = 620
#: How often “12 seconds ago” is brought up to date.
_CLOCK_MS = 1000
_FILTER_MS = 30_000


class DiscoveryView(QWidget):
    """The list, its filters and the details of one user. It never sends anything by itself."""

    message_requested = Signal(str)
    privacy_settings_requested = Signal()

    def __init__(self, app: HermitApplication) -> None:
        super().__init__()
        self._app = app
        self._entries: list[PeerEntry] = []

        self.details = PeerDetails(app)
        self.details.hide()
        self.details.closed.connect(self._close_details)
        self.details.message_requested.connect(self._write)
        self.details.contact_requested.connect(self._add_contact)
        self.details.block_requested.connect(self._block)
        self.details.remove_requested.connect(self._remove)
        self.overview = self._overview()
        self.divider = QFrame()
        self.divider.setProperty("role", "divider")
        self.divider.hide()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.overview, 1)
        layout.addWidget(self.divider)
        layout.addWidget(self.details)

        self._clock = QTimer(self, interval=_CLOCK_MS)
        self._clock.timeout.connect(self._tick)
        self._ageing = QTimer(self, interval=_FILTER_MS)  # For the filter “Recent”.
        self._ageing.timeout.connect(self._show)
        QShortcut(
            QKeySequence(Qt.Key.Key_Escape),
            self,
            activated=self._close_details,
            context=Qt.ShortcutContext.WidgetWithChildrenShortcut,
        )
        self.refresh()

    # --- Construction -----------------------------------------------------------------------------

    def _overview(self) -> QWidget:
        self.count = label(role="secondary")
        heading = QHBoxLayout()
        heading.addWidget(label(strings.DISCOVERY, "title"))
        heading.addStretch(1)
        heading.addWidget(self.count)

        self.search = QLineEdit(placeholderText=strings.SEARCH_PEERS, clearButtonEnabled=True)
        self.search.setAccessibleName(strings.SEARCH_PEERS)
        self.search.addAction(
            icons.icon("search", 16, COLORS.text_muted), QLineEdit.ActionPosition.LeadingPosition
        )
        self.search.textChanged.connect(self._show)

        self.filters = QButtonGroup(self)
        self.filter_buttons = {}
        chips = QHBoxLayout()
        chips.setSpacing(4)
        for entry in PeerFilter:
            button = push_button(strings.PEER_FILTERS[entry], "chip")
            button.setCheckable(True)
            set_tooltip(button, strings.PEER_FILTER_HINTS[entry])
            self.filters.addButton(button)
            self.filter_buttons[entry] = button
            chips.addWidget(button)
        chips.addStretch(1)
        self.filter_buttons[PeerFilter.ALL].setChecked(True)
        # Not "clicked": screen readers only toggle a button that can be checked.
        self.filters.buttonToggled.connect(lambda _, checked: self._show() if checked else None)
        self.order = ComboBox()
        self.order.setAccessibleName(strings.SORT_BY)
        self.order.setMinimumContentsLength(12)
        for entry in PeerOrder:
            self.order.addItem(strings.PEER_ORDERS[entry], entry)
        self.order.currentIndexChanged.connect(self._show)
        sorting = QHBoxLayout()
        sorting.setSpacing(8)
        sorting.addWidget(caption(strings.SORT_BY, self.order))
        sorting.addWidget(self.order)
        sorting.addStretch(1)

        self.list = PeerList()
        self.list.selected.connect(self._on_selected)
        self.list.message_requested.connect(self._write)
        self.list.menu_requested.connect(self._open_menu)
        self.empty_title = label(role="section")
        self.empty_text = label(role="secondary", wrap=True)
        self.privacy_button = push_button(strings.OPEN_PRIVACY_SETTINGS)
        self.privacy_button.clicked.connect(self.privacy_settings_requested)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.list)
        self.pages.addWidget(self._empty_page())

        self.announce_state = label(role="small")
        self.announce = AnnounceControl(self._app, strings.ANNOUNCE_MYSELF)
        footer = QVBoxLayout()
        footer.setContentsMargins(20, 10, 20, 14)
        footer.setSpacing(6)
        footer.addWidget(self.announce_state)
        footer.addWidget(self.announce)

        top = QVBoxLayout()
        top.setContentsMargins(20, 16, 20, 10)
        top.setSpacing(10)
        top.addLayout(heading)
        top.addWidget(self.search)
        top.addLayout(chips)
        top.addLayout(sorting)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addWidget(line())
        layout.addWidget(self.pages, 1)
        layout.addWidget(line())
        layout.addLayout(footer)
        return page

    def _empty_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(32, 24, 32, 24)
        layout.setSpacing(8)
        for text in (self.empty_title, self.empty_text):
            text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(2)
        layout.addWidget(self.empty_title)
        layout.addWidget(self.empty_text)
        layout.addSpacing(6)
        layout.addWidget(self.privacy_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(3)
        return page

    # --- Called by the main window ----------------------------------------------------------------

    def refresh(self) -> None:
        """Read the discovered users, the contacts and the settings again."""
        contacts = {c.lxmf_address: c for c in self._app.contacts.known()}
        blocked = set(self._app.contacts.blocked_addresses())
        entries = []
        for peer in self._app.discovery.peers():
            contact = contacts.get(peer.address)
            entries.append(
                PeerEntry(
                    peer,
                    contact.display_name if contact else None,
                    contact.state if contact else None,
                    peer.address in blocked,
                )
            )
        self._entries = entries
        automatic = strings.ON if self._app.settings.current.auto_announce else strings.OFF
        self.announce_state.setText(strings.AUTO_ANNOUNCE_STATE.format(state=automatic))
        self._show()

    def set_status(self, status: NetworkStatus) -> None:
        self.announce.set_status(status)

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    # --- State ------------------------------------------------------------------------------------

    @property
    def filter(self) -> PeerFilter:
        return next(f for f, button in self.filter_buttons.items() if button.isChecked())

    def _show(self) -> None:
        settings = self._app.settings.current
        shown = select_entries(
            self._entries,
            self.search.text(),
            self.filter,
            PeerOrder(self.order.currentData()),
            time.time(),
            hide_blocked=settings.discovery_hide_blocked,
        )
        self.list.show_entries(shown)
        # Blocked users that are hidden are not counted, or the number would raise questions.
        hidden = 0
        if settings.discovery_hide_blocked and self.filter is not PeerFilter.BLOCKED:
            hidden = sum(entry.is_blocked for entry in self._entries)
        self.count.setText(strings.peer_count(len(shown), len(self._entries) - hidden))
        self.count.setVisible(settings.discovery_enabled)
        self.pages.setCurrentIndex(0 if shown else 1)
        if not settings.discovery_enabled:
            title, text = strings.DISCOVERY_IS_OFF, strings.DISCOVERY_IS_OFF_TEXT
        elif self._entries:
            title, text = strings.NOBODY_MATCHES, ""
        else:
            title, text = strings.NOBODY_DISCOVERED, strings.NOBODY_DISCOVERED_TEXT
        self.empty_title.setText(title)
        self.empty_text.setText(text)
        self.privacy_button.setVisible(not settings.discovery_enabled)
        self._update_details()

    def _update_details(self) -> None:
        """The details follow the entry, even if a filter hides it from the list."""
        address = self.details.address
        if address is None:
            return
        entry = next((e for e in self._entries if e.address == address), None)
        if entry is None:
            self._close_details()
        else:
            self.details.show_entry(entry)

    def _on_selected(self, entry: PeerEntry | None) -> None:
        if entry is not None:
            self.details.show_entry(entry)
            self._arrange()

    def _close_details(self) -> None:
        if self.details.address is None:
            return
        self.details.forget()
        self._arrange()
        self.list.selectionModel().clear()
        self.list.setFocus()

    def _arrange(self) -> None:
        is_open = self.details.address is not None
        fits = self.width() >= _WIDTH_FOR_BOTH
        self.details.setVisible(is_open)
        self.divider.setVisible(is_open and fits)
        self.overview.setVisible(not is_open or fits)
        if fits:
            self.details.setFixedWidth(_DETAILS_WIDTH)
        else:
            self.details.setMinimumWidth(0)
            self.details.setMaximumWidth(16_777_215)

    def _tick(self) -> None:
        self.list.viewport().update()
        self.details.update_times()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()
        self._clock.start()
        self._ageing.start()

    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._clock.stop()
        self._ageing.stop()

    # --- Actions ----------------------------------------------------------------------------------

    def _open_menu(self, entry: PeerEntry, place: QPoint) -> None:
        self.menu = QMenu(self)
        self.menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        add = self.menu.addAction
        if not entry.is_blocked:
            add(icons.icon("message"), strings.SEND_MESSAGE, lambda: self._write(entry))
        add(icons.icon("info"), strings.SHOW_DETAILS, lambda: self.list.select(entry.address))
        if not entry.is_contact:
            add(icons.icon("add-user"), strings.ADD_TO_CONTACTS, lambda: self._add_contact(entry))
        clipboard = QGuiApplication.clipboard()
        add(icons.icon("copy"), strings.COPY_ADDRESS, lambda: clipboard.setText(entry.address))
        self.menu.addSeparator()
        text = strings.UNBLOCK if entry.is_blocked else strings.BLOCK
        add(icons.icon("block"), text, lambda: self._block(entry))
        add(icons.icon("trash"), strings.REMOVE_FROM_DISCOVERY, lambda: self._remove(entry))
        self.menu.popup(place)

    def _write(self, entry: PeerEntry) -> None:
        self.message_requested.emit(entry.address)

    def _add_contact(self, entry: PeerEntry) -> None:
        """The announced name is only a suggestion. The user sees and confirms it."""
        ContactDialog(
            self.window(),
            self._app.contacts.add,
            title=strings.ADD_TO_CONTACTS,
            name=entry.peer.display_name or "",
            address=entry.address,
        ).open()

    def _block(self, entry: PeerEntry) -> None:
        if entry.is_blocked:
            self._attempt(lambda: self._app.contacts.unblock(entry.address))
            return
        dialog = ConfirmDialog(
            self.window(),
            strings.BLOCK_TITLE.format(name=entry.name),
            strings.BLOCK_TEXT,
            strings.BLOCK,
        )
        dialog.confirmed.connect(
            lambda _: self._attempt(lambda: self._app.contacts.block(entry.address))
        )
        dialog.open()

    def _remove(self, entry: PeerEntry) -> None:
        self._attempt(lambda: self._app.discovery.remove(entry.address))

    def _attempt(self, action: Callable[[], object]) -> None:
        try:
            action()
        except HermitError as exc:
            show_error(self.window(), "Hermit", exc.user_message)


class PeerDetails(QWidget):
    """Everything that is known about one discovered user, and nothing that is only guessed."""

    closed = Signal()
    message_requested = Signal(object)
    contact_requested = Signal(object)
    block_requested = Signal(object)
    remove_requested = Signal(object)

    def __init__(self, app: HermitApplication) -> None:
        super().__init__()
        self._app = app
        self._entry: PeerEntry | None = None
        self.close_button = icon_button("close", strings.CLOSE_DETAILS)
        self.close_button.clicked.connect(self.closed)
        self.avatar = Avatar(44)
        self.name = ElidedLabel(role="contact")
        self.address_label = label(role="address", selectable=True)
        self.address_label.setAccessibleName(strings.LXMF_ADDRESS)
        heading = QHBoxLayout()
        heading.setSpacing(12)
        heading.addWidget(self.avatar)
        heading.addWidget(self.name, 1)
        heading.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)

        self._values: dict[str, QLabel] = {}
        facts = QGridLayout()
        facts.setHorizontalSpacing(16)
        facts.setVerticalSpacing(5)
        facts.setColumnStretch(1, 1)
        for row, name in enumerate(
            (
                strings.ANNOUNCED_NAME,
                strings.FIRST_DISCOVERED,
                strings.LAST_ANNOUNCED,
                strings.ROUTE_DISTANCE,
                strings.RECEIVED_THROUGH,
                strings.ANNOUNCEMENT_COUNT,
                strings.CONTACT_STATUS,
                strings.VERIFICATION,
                strings.NETWORK_NAME_ROW,
            )
        ):
            value = ElidedLabel()
            facts.addWidget(caption(name), row, 0)
            facts.addWidget(value, row, 1)
            self._values[name] = value

        self.message_button = push_button(strings.SEND_MESSAGE, "primary")
        self.contact_button = push_button(strings.ADD_TO_CONTACTS, icon="add-user")
        self.copy_button = CopyAddressButton()
        self.block_button = push_button(strings.BLOCK, "danger", "block")
        self.remove_button = push_button(strings.REMOVE_FROM_DISCOVERY, icon="trash")
        set_tooltip(self.remove_button, strings.REMOVED_MAY_RETURN)
        for button, signal in (
            (self.message_button, self.message_requested),
            (self.contact_button, self.contact_requested),
            (self.block_button, self.block_requested),
            (self.remove_button, self.remove_requested),
        ):
            button.clicked.connect(lambda _=False, signal=signal: signal.emit(self._entry))

        content = QWidget(objectName="transparent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(8)
        layout.addLayout(heading)
        layout.addSpacing(4)
        layout.addWidget(self.address_label)
        layout.addSpacing(4)
        layout.addLayout(facts)
        layout.addSpacing(4)
        layout.addWidget(label(strings.PEER_NOTE, "small", wrap=True))
        layout.addSpacing(4)
        for button in (
            self.message_button,
            self.contact_button,
            self.copy_button,
            self.block_button,
            self.remove_button,
        ):
            layout.addWidget(button)
        layout.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrollable(content))

    @property
    def address(self) -> str | None:
        return self._entry.address if self._entry is not None else None

    def forget(self) -> None:
        self._entry = None

    def value(self, name: str) -> str:
        return self._values[name].text()

    def show_entry(self, entry: PeerEntry) -> None:
        self._entry = entry
        peer = entry.peer
        self.avatar.set_name(entry.name)
        self.name.setText(entry.name)
        set_tooltip(self.name, entry.name)
        self.address_label.setText(entry.address)
        self.copy_button.address = entry.address
        known = {
            strings.ANNOUNCED_NAME: peer.display_name or strings.UNKNOWN,
            strings.FIRST_DISCOVERED: date_and_time(peer.first_seen),
            strings.ROUTE_DISTANCE: strings.hops_text(peer.hops),
            strings.RECEIVED_THROUGH: peer.interface or strings.UNKNOWN,
            strings.ANNOUNCEMENT_COUNT: str(peer.announce_count),
            strings.CONTACT_STATUS: strings.BLOCKED_TAG
            if entry.is_blocked
            else strings.CONTACT_STATES[entry.contact_state],
            strings.VERIFICATION: strings.NOT_VERIFIED,
            strings.NETWORK_NAME_ROW: self._app.network_profile.display_name,
        }
        for name, text in known.items():
            self._values[name].setText(text)
            set_tooltip(self._values[name], text)
        self.update_times()
        self.message_button.setEnabled(not entry.is_blocked)
        self.contact_button.setVisible(entry.contact_state is not ContactState.ACCEPTED)
        self.block_button.setText(strings.UNBLOCK if entry.is_blocked else strings.BLOCK)

    def update_times(self) -> None:
        if self._entry is not None:
            text = time_ago(self._entry.peer.last_announced, time.time())
            self._values[strings.LAST_ANNOUNCED].setText(text)
