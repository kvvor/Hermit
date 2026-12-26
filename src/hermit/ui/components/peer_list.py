"""The list of discovered users. Thousands of them can be announced on a public network."""

import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFont,
    QFontMetrics,
    QHelpEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolTip,
)

from hermit.models.contact import ContactState
from hermit.models.discovery import DiscoveredPeer, Freshness, PeerFilter, PeerOrder
from hermit.ui import icons, strings
from hermit.ui.components.widgets import draw_avatar
from hermit.ui.formatting import time_ago
from hermit.ui.theme import COLORS, mono, sans
from hermit.utils.validation import short_address

PEER_ROLE = Qt.ItemDataRole.UserRole + 1
_ROW_HEIGHT = 58
_AVATAR = 36
_BUTTON = 30

FRESHNESS_COLORS = {
    Freshness.NEW: COLORS.connected,
    Freshness.RECENT: COLORS.connecting,
    Freshness.OLD: COLORS.disconnected,
}


@dataclass(frozen=True, slots=True)
class PeerEntry:
    """A discovered user together with what this profile knows about the address."""

    peer: DiscoveredPeer
    contact_name: str | None = None
    contact_state: ContactState | None = None
    is_blocked: bool = False

    @property
    def address(self) -> str:
        return self.peer.address

    @property
    def is_contact(self) -> bool:
        return self.contact_state is ContactState.ACCEPTED

    @property
    def name(self) -> str:
        """The name that the user has given, otherwise the announced one."""
        own = self.contact_name if self.is_contact else None
        return own or self.peer.display_name or strings.UNNAMED_PEER

    @property
    def tag(self) -> str:
        if self.is_blocked:
            return strings.BLOCKED_TAG
        return strings.CONTACT_TAG if self.is_contact else ""


def select_entries(
    entries: Collection[PeerEntry],
    text: str,
    chosen: PeerFilter,
    order: PeerOrder,
    now: float,
    *,
    hide_blocked: bool,
) -> list[PeerEntry]:
    """Search, filter and sort. All of it happens on this computer."""
    words = text.casefold().split()
    address = "".join(words)

    def is_shown(entry: PeerEntry) -> bool:
        if chosen is PeerFilter.BLOCKED:
            if not entry.is_blocked:
                return False
        elif entry.is_blocked and hide_blocked:
            return False
        match chosen:
            case PeerFilter.RECENT if entry.peer.freshness(now) is Freshness.OLD:
                return False
            case PeerFilter.CONTACTS if not entry.is_contact:
                return False
            case PeerFilter.UNKNOWN if entry.is_contact:
                return False
        if not words:
            return True
        names = f"{entry.name}\n{entry.peer.display_name or ''}".casefold()
        return address in entry.address or all(word in names for word in words)

    shown = [entry for entry in entries if is_shown(entry)]
    match order:
        case PeerOrder.LAST_ANNOUNCED:
            shown.sort(key=lambda e: (-e.peer.last_announced, e.address))
        case PeerOrder.FIRST_SEEN:
            shown.sort(key=lambda e: (-e.peer.first_seen, e.address))
        case PeerOrder.NAME:
            shown.sort(key=lambda e: (not e.peer.display_name, e.name.casefold(), e.address))
        case PeerOrder.HOPS:
            shown.sort(key=lambda e: (e.peer.hops is None, e.peer.hops or 0, e.address))
        case PeerOrder.COUNT:
            shown.sort(key=lambda e: (-e.peer.announce_count, e.address))
    return shown


class PeerModel(QAbstractListModel):
    """Changes only the rows that are different, so that the selection and the view stay."""

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[PeerEntry] = []

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = 0) -> object:
        if not index.isValid():
            return None
        entry = self._rows[index.row()]
        if role == PEER_ROLE:
            return entry
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.name
        if role == Qt.ItemDataRole.AccessibleTextRole:
            tag = f", {entry.tag}" if entry.tag else ""
            return f"{entry.name}{tag}. {detail_of(entry, time.time())}. {entry.address}"
        return None

    @property
    def entries(self) -> Sequence[PeerEntry]:
        return tuple(self._rows)

    def row_of(self, address: str | None) -> int:
        for row, entry in enumerate(self._rows):
            if entry.address == address:
                return row
        return -1

    def show(self, entries: Sequence[PeerEntry]) -> None:
        wanted = {entry.address: entry for entry in entries}
        self._remove_others(wanted)
        shown = {entry.address for entry in self._rows}
        for row, entry in enumerate(self._rows):
            if wanted[entry.address] != entry:
                self._rows[row] = wanted[entry.address]
                index = self.index(row)
                self.dataChanged.emit(index, index)
        new = [entry for entry in entries if entry.address not in shown]
        if new:
            first = len(self._rows)
            self.beginInsertRows(QModelIndex(), first, first + len(new) - 1)
            self._rows.extend(new)
            self.endInsertRows()
        self._put_in_order(entries)

    def _remove_others(self, wanted: dict[str, PeerEntry]) -> None:
        row = len(self._rows) - 1
        while row >= 0:
            if self._rows[row].address in wanted:
                row -= 1
                continue
            last = row
            while row >= 0 and self._rows[row].address not in wanted:
                row -= 1
            self.beginRemoveRows(QModelIndex(), row + 1, last)
            del self._rows[row + 1 : last + 1]
            self.endRemoveRows()

    def _put_in_order(self, entries: Sequence[PeerEntry]) -> None:
        if all(old.address == new.address for old, new in zip(self._rows, entries, strict=True)):
            return
        self.layoutAboutToBeChanged.emit()
        persistent = self.persistentIndexList()
        addresses = [self._rows[index.row()].address for index in persistent]
        self._rows = list(entries)
        places = {entry.address: row for row, entry in enumerate(entries)}
        self.changePersistentIndexList(persistent, [self.index(places[a]) for a in addresses])
        self.layoutChanged.emit()


def detail_of(entry: PeerEntry, now: float) -> str:
    peer = entry.peer
    parts = [f"Announced {time_ago(peer.last_announced, now)}"]
    if peer.hops is not None:
        parts.append(strings.hops_text(peer.hops))
    return " · ".join(parts)


class PeerAction(Enum):
    MESSAGE = "message"
    MORE = "more"


_ACTION_TEXTS = {
    PeerAction.MESSAGE: strings.SEND_MESSAGE,
    PeerAction.MORE: strings.MORE_ACTIONS,
}


def _card(area: QRect) -> QRect:
    return area.adjusted(10, 1, -10, -1)


def _action_area(area: QRect, action: PeerAction) -> QRect:
    """Where the button is in the row. The last one is at the right edge."""
    card = _card(area)
    place = 1 if action is PeerAction.MORE else 2
    left = card.right() - 6 - place * _BUTTON - (place - 1) * 2
    return QRect(left, card.center().y() - _BUTTON // 2 + 1, _BUTTON, _BUTTON)


class PeerDelegate(QStyledItemDelegate):
    def __init__(self, view: "PeerList") -> None:
        super().__init__(view)
        self._view = view

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(0, _ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: PeerEntry = index.data(PEER_ROLE)
        now = time.time()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = _card(option.rect)
        if selected or hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS.selected if selected else COLORS.hover))
            painter.drawRoundedRect(card, 8, 8)
        if option.state & QStyle.StateFlag.State_HasFocus and self._view.hasFocus():
            painter.setPen(QPen(QColor(COLORS.border_focus), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(card).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)

        top = card.top() + (card.height() - _AVATAR) // 2
        draw_avatar(painter, QRectF(card.left() + 10, top, _AVATAR, _AVATAR), entry.name)
        left = card.left() + 10 + _AVATAR + 12
        right = _action_area(option.rect, PeerAction.MESSAGE).left() - 8
        first = QRect(left, card.top() + 9, right - left, 19)
        second = QRect(left, card.top() + 29, right - left, 18)

        # The address always stays visible, because only it identifies somebody.
        address = short_address(entry.address)
        width = QFontMetrics(mono(11)).horizontalAdvance(address)
        tag_width = QFontMetrics(sans(11)).horizontalAdvance(entry.tag) + 10 if entry.tag else 0
        room = first.width() - width - tag_width - 10
        has_name = entry.is_contact or entry.peer.display_name is not None
        name_color = COLORS.text if has_name else COLORS.text_muted
        used = _draw(
            painter, first, entry.name, sans(14, QFont.Weight.Medium), name_color, max(room, 60)
        )
        first.setLeft(first.left() + used + 10)
        if entry.tag:
            color = COLORS.error if entry.is_blocked else COLORS.accent_bright
            first.setLeft(first.left() + _draw(painter, first, entry.tag, sans(11), color) + 10)
        _draw(painter, first, address, mono(11), COLORS.text_muted)

        dot = QRectF(second.left() + 0.5, second.center().y() - 2.5, 7, 7)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(FRESHNESS_COLORS[entry.peer.freshness(now)]))
        painter.drawEllipse(dot)
        second.setLeft(second.left() + 14)
        _draw(painter, second, detail_of(entry, now), sans(12), COLORS.text_secondary)

        for action in PeerAction:
            if action is PeerAction.MESSAGE and entry.is_blocked:
                continue
            area = _action_area(option.rect, action)
            is_pointed = hovered and area.contains(self._view.pointer)
            if is_pointed:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(COLORS.pressed))
                painter.drawRoundedRect(area, 6, 6)
            tint = COLORS.accent_bright if is_pointed else COLORS.text_secondary
            size = QRect(0, 0, 18, 18)
            size.moveCenter(area.center())
            icons.icon(action.value, 18, tint).paint(painter, size)
        painter.restore()


def _draw(
    painter: QPainter, area: QRect, text: str, font: QFont, color: str, limit: int | None = None
) -> int:
    """Draw one line of plain text, shortened if necessary, and return its width."""
    metrics = QFontMetrics(font)
    room = max(0, area.width() if limit is None else min(area.width(), limit))
    text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(area, int(Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextSingleLine), text)
    return metrics.horizontalAdvance(text)


class PeerList(QListView):
    """Rows with two buttons. The keyboard reaches both actions too."""

    #: The user looks at another entry, or at none.
    selected = Signal(object)
    message_requested = Signal(object)
    #: The place on the screen where a menu should open.
    menu_requested = Signal(object, QPoint)

    def __init__(self) -> None:
        super().__init__()
        self.peer_model = PeerModel()
        #: Where the mouse is, in coordinates of the viewport.
        self.pointer = QPoint(-1, -1)
        self._pressed: tuple[str, PeerAction] | None = None
        self.setModel(self.peer_model)
        self.setItemDelegate(PeerDelegate(self))
        self.setAccessibleName(strings.PEER_LIST)
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.selectionModel().selectionChanged.connect(lambda: self.selected.emit(self.current))

    @property
    def entries(self) -> Sequence[PeerEntry]:
        """What is shown, from top to bottom."""
        return self.peer_model.entries

    @property
    def current(self) -> PeerEntry | None:
        for index in self.selectionModel().selectedIndexes():
            return index.data(PEER_ROLE)
        return None

    def show_entries(self, entries: Sequence[PeerEntry]) -> None:
        """Update the rows. What the user is looking at does not move away."""
        current = self.current
        if current is not None and all(e.address != current.address for e in entries):
            self.selectionModel().clear()  # Qt would select a neighbour instead.
        bar = self.verticalScrollBar()
        anchor, offset = None, 0
        if bar.value() > 0:
            index = self.indexAt(QPoint(20, 1))
            if index.isValid():
                anchor, offset = index.data(PEER_ROLE).address, self.visualRect(index).top()
        self.peer_model.show(entries)
        row = self.peer_model.row_of(anchor) if anchor is not None else -1
        if row >= 0:
            self.doItemsLayout()
            bar.setValue(row * _ROW_HEIGHT - offset)

    def select(self, address: str | None) -> None:
        self.setCurrentIndex(self.peer_model.index(self.peer_model.row_of(address)))

    def _action_at(self, point: QPoint) -> tuple[PeerEntry, PeerAction] | None:
        index = self.indexAt(point)
        if not index.isValid():
            return None
        entry: PeerEntry = index.data(PEER_ROLE)
        for action in PeerAction:
            is_possible = action is PeerAction.MORE or not entry.is_blocked
            if is_possible and _action_area(self.visualRect(index), action).contains(point):
                return entry, action
        return None

    def _perform(self, entry: PeerEntry, action: PeerAction, point: QPoint) -> None:
        if action is PeerAction.MESSAGE:
            self.message_requested.emit(entry)
        else:
            self.menu_requested.emit(entry, self.viewport().mapToGlobal(point))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self.pointer = event.position().toPoint()
        super().mouseMoveEvent(event)
        self.viewport().update()

    def leaveEvent(self, event: QEvent) -> None:
        self.pointer = QPoint(-1, -1)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        found = self._action_at(event.position().toPoint())
        if found is not None and event.button() is Qt.MouseButton.LeftButton:
            self._pressed = (found[0].address, found[1])
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pressed, self._pressed = self._pressed, None
        if pressed is None:
            super().mouseReleaseEvent(event)
            return
        point = event.position().toPoint()
        found = self._action_at(point)
        # The list may have moved since then. Never act for another user than the chosen one.
        if found is not None and (found[0].address, found[1]) == pressed:
            self._perform(*found, point)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        entry = self.indexAt(event.position().toPoint()).data(PEER_ROLE)
        if entry is not None and self._action_at(event.position().toPoint()) is None:
            self._write_to(entry)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.current is not None:
            self._write_to(self.current)
            return
        super().keyPressEvent(event)

    def _write_to(self, entry: PeerEntry) -> None:
        if not entry.is_blocked:
            self.message_requested.emit(entry)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        by_mouse = event.reason() is QContextMenuEvent.Reason.Mouse
        index = self.indexAt(event.pos()) if by_mouse else self.currentIndex()
        if index.isValid():
            point = event.pos() if by_mouse else self.visualRect(index).center()
            self._perform(index.data(PEER_ROLE), PeerAction.MORE, point)

    def viewportEvent(self, event: QEvent) -> bool:
        if isinstance(event, QHelpEvent):
            found = self._action_at(event.pos())
            index = self.indexAt(event.pos())
            text = ""
            if found is not None:
                text = _ACTION_TEXTS[found[1]]
            elif index.isValid():
                text = strings.FRESHNESS[index.data(PEER_ROLE).peer.freshness(time.time())]
            QToolTip.showText(event.globalPos(), text, self.viewport())
            return True
        return super().viewportEvent(event)
