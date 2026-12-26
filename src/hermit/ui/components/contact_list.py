"""The contacts of the open profile, by name. It shows people, not conversations."""

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem

from hermit.models.contact import Contact
from hermit.ui import icons, strings
from hermit.ui.components.two_line_delegate import DETAIL_ROLE, TwoLineDelegate
from hermit.utils.validation import short_address

_ADDRESS = Qt.ItemDataRole.UserRole


class ContactList(QListWidget):
    #: The address of the contact that the user has selected.
    opened = Signal(str)
    #: The user is done choosing (click or Enter) and wants to type.
    confirmed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._contacts: list[Contact] = []
        self._filter = ""
        self._address: str | None = None
        self.setAccessibleName(strings.CONTACTS)
        self.setItemDelegate(TwoLineDelegate(self))
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setViewportMargins(8, 0, 8, 0)
        self.itemSelectionChanged.connect(self._on_selection_changed)
        self.itemClicked.connect(lambda _: self.confirmed.emit())

    def set_contacts(self, contacts: Sequence[Contact]) -> None:
        contacts = sorted(contacts, key=lambda c: (c.display_name.casefold(), c.lxmf_address))
        if contacts != self._contacts:
            self._contacts = contacts
            self._fill()

    def set_filter(self, text: str) -> None:
        self._filter = text.strip().casefold()
        self._fill()

    def select(self, address: str | None) -> None:
        """Mark a contact as current without emitting ``opened``."""
        self._address = address
        self.blockSignals(True)
        self.clearSelection()
        self.setCurrentRow(-1)
        for row in range(self.count()):
            if self.item(row).data(_ADDRESS) == address:
                self.setCurrentRow(row)
        self.blockSignals(False)
        self.viewport().update()

    def _fill(self) -> None:
        position = self.verticalScrollBar().value()
        self.blockSignals(True)
        self.clear()
        for contact in self._contacts:
            address = contact.lxmf_address
            words = self._filter.replace(" ", "")
            if self._filter in contact.display_name.casefold() or words in address:
                item = QListWidgetItem(icons.icon("user"), contact.display_name)
                item.setData(DETAIL_ROLE, short_address(address))
                item.setData(_ADDRESS, address)
                text = f"{contact.display_name}, {address}"
                item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
                self.addItem(item)
        self.blockSignals(False)
        self.select(self._address)
        self.verticalScrollBar().setValue(position)

    def _on_selection_changed(self) -> None:
        for item in self.selectedItems():
            address = item.data(_ADDRESS)
            if address != self._address:
                self._address = address
                self.opened.emit(address)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.selectedItems():
            self.confirmed.emit()
            return
        super().keyPressEvent(event)
