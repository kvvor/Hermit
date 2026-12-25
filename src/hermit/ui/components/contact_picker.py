"""A searchable list of contacts of which several can be selected."""

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hermit.models.contact import Contact
from hermit.ui import icons, strings
from hermit.ui.components.two_line_delegate import DETAIL_ROLE, TwoLineDelegate
from hermit.ui.components.widgets import label
from hermit.ui.theme import COLORS
from hermit.utils.validation import short_address

_ADDRESS = Qt.ItemDataRole.UserRole


class _Contacts(QListWidget):
    """A click anywhere on a row, or Space, changes its check mark."""

    def __init__(self) -> None:
        super().__init__()
        self.setItemDelegate(TwoLineDelegate(self))
        self.setMouseTracking(True)
        self.setAccessibleName(strings.CONTACTS)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.itemClicked.connect(self.toggle)

    def toggle(self, item: QListWidgetItem) -> None:
        checked = item.checkState() is Qt.CheckState.Checked
        item.setCheckState(Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        item = self.currentItem()
        if event.key() == Qt.Key.Key_Space and item is not None and not item.isHidden():
            self.toggle(item)
            return
        super().keyPressEvent(event)


class ContactPicker(QWidget):
    changed = Signal()

    def __init__(self, contacts: Sequence[Contact], limit: int) -> None:
        super().__init__()
        self._limit = limit
        self.search = QLineEdit(placeholderText=strings.SEARCH_CONTACTS, clearButtonEnabled=True)
        self.search.setAccessibleName(strings.SEARCH_CONTACTS)
        self.search.addAction(
            icons.icon("search", 16, COLORS.text_muted), QLineEdit.ActionPosition.LeadingPosition
        )
        self.search.textChanged.connect(self._filter)
        self.list = _Contacts()
        self.list.setFixedHeight(4 * 46 + 8)
        self.empty = label(role="secondary", wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.empty.setContentsMargins(0, 24, 0, 24)
        self.counter = label(role="small")
        for contact in contacts:
            item = QListWidgetItem(contact.display_name)
            item.setData(_ADDRESS, contact.lxmf_address)
            item.setData(DETAIL_ROLE, short_address(contact.lxmf_address))
            item.setCheckState(Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.itemChanged.connect(self._on_changed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.search)
        layout.addWidget(self.list)
        layout.addWidget(self.empty)
        layout.addWidget(self.counter)
        self._filter("")
        self._on_changed()

    @property
    def selected(self) -> list[str]:
        return [
            item.data(_ADDRESS)
            for item in self._items()
            if item.checkState() is Qt.CheckState.Checked
        ]

    @property
    def is_too_many(self) -> bool:
        return len(self.selected) > self._limit

    def _items(self) -> list[QListWidgetItem]:
        return [self.list.item(row) for row in range(self.list.count())]

    def _filter(self, text: str) -> None:
        """Hidden contacts stay selected."""
        wanted, found = text.strip().casefold(), False
        for item in self._items():
            matches = wanted in item.text().casefold() or wanted in item.data(_ADDRESS)
            item.setHidden(not matches)
            found = found or matches
        self.list.setVisible(found)
        self.empty.setVisible(not found)
        has_contacts = self.list.count() > 0
        self.empty.setText(strings.NO_SEARCH_RESULTS if has_contacts else strings.NOBODY_TO_INVITE)

    def _on_changed(self) -> None:
        count = len(self.selected)
        self.counter.setText(strings.selected_text(count, self._limit))
        self.changed.emit()
