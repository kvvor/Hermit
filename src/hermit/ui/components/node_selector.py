"""An input field for the address of a public node, with the bundled list as suggestions."""

from collections.abc import Sequence

from PySide6.QtCore import QEvent, QModelIndex, QObject, QRect, Qt, Signal
from PySide6.QtGui import QKeyEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QCompleter, QListView

from hermit.config.public_nodes import PublicNode
from hermit.ui import strings
from hermit.ui.components.forms import ComboBox
from hermit.ui.components.two_line_delegate import DETAIL_ROLE, NAME_ROLE, TwoLineDelegate

_NODE = Qt.ItemDataRole.UserRole + 1
_SEARCH = Qt.ItemDataRole.UserRole + 2
_VISIBLE_SUGGESTIONS = 6


class NodeSelector(ComboBox):
    """Contains only a hostname or an address. Any text can be typed.

    ``node_chosen`` is the only way in which the list changes something else. It is never emitted
    while the user types, not even if the text is the hostname of a known node: two nodes can
    have the same hostname and different ports.
    """

    node_chosen = Signal(str, int)
    custom_chosen = Signal()

    def __init__(self, nodes: Sequence[PublicNode]) -> None:
        super().__init__()
        self._model = QStandardItemModel(self)
        for node in nodes:
            detail = f"{node.host}:{node.port}"
            if node.operator.lower() not in node.name.lower():
                detail += f" · {node.operator}"
            # QComboBox compares typed text with the entries and would select a matching one.
            # A text with a line break never matches.
            item = QStandardItem(f"{node.name}\n{detail}")
            item.setData(node.name, NAME_ROLE)
            item.setData(detail, DETAIL_ROLE)
            item.setData(node, _NODE)
            item.setData(f"{node.name} {node.host} {node.operator}", _SEARCH)
            self._model.appendRow(item)
        custom = QStandardItem(f"{strings.CUSTOM_ADDRESS}\n")
        custom.setData(strings.CUSTOM_ADDRESS, NAME_ROLE)
        custom.setData("", _SEARCH)
        self._model.appendRow(custom)

        self.setEditable(True)
        self.setInsertPolicy(self.InsertPolicy.NoInsert)
        self.setDuplicatesEnabled(True)
        self.setCompleter(None)  # The one below does not change the text by itself.
        self.setModel(self._model)
        self.setItemDelegate(TwoLineDelegate(self))
        self.setCurrentIndex(-1)
        self.lineEdit().setPlaceholderText("node.example.org")
        self.activated.connect(lambda row: self._choose(self._model.index(row, 0)))

        self.completer_ = QCompleter(self._model, self)
        self.completer_.setWidget(self.lineEdit())
        self.completer_.setCompletionRole(_SEARCH)
        self.completer_.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer_.setFilterMode(Qt.MatchFlag.MatchContains)
        self.completer_.setMaxVisibleItems(_VISIBLE_SUGGESTIONS)
        popup = QListView(objectName="suggestions")
        self.completer_.setPopup(popup)
        popup.setItemDelegate(TwoLineDelegate(popup))
        self.completer_.activated[QModelIndex].connect(self._choose)
        self.lineEdit().textEdited.connect(self._suggest)
        self.lineEdit().installEventFilter(self)

    # The same methods as a text field

    def text(self) -> str:
        return self.currentText()

    def setText(self, text: str) -> None:
        self.setCurrentIndex(-1)
        self.setEditText(text)

    def showPopup(self) -> None:
        self.completer_.popup().hide()
        super().showPopup()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # QComboBox would replace the address at once when an arrow key is pressed.
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.showPopup()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up)
            and watched is self.lineEdit()
        ):
            self.showPopup()
            return True
        return super().eventFilter(watched, event)

    def _suggest(self, text: str) -> None:
        self.completer_.setCompletionPrefix(text.strip())
        if not text.strip() or self.completer_.completionCount() == 0:
            self.completer_.popup().hide()
            return
        field = self.lineEdit()
        # As wide as the whole field, not only as the text in it.
        area = QRect(-field.x(), 0, self.width(), self.height() - field.y())
        self.completer_.complete(area)

    def _choose(self, index: QModelIndex) -> None:
        node = index.data(_NODE)
        if isinstance(node, PublicNode):
            self.setText(node.host)
            self.node_chosen.emit(node.host, node.port)
        else:
            self.setText("")
            self.custom_chosen.emit()
        self.lineEdit().setFocus()
