"""The list of conversations in the sidebar."""

from collections.abc import Sequence

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from hermit.models.contact import ContactState
from hermit.models.group import GroupState
from hermit.models.message import Conversation, Direction
from hermit.ui import icons, strings
from hermit.ui.components.widgets import draw_avatar
from hermit.ui.formatting import list_time
from hermit.ui.theme import COLORS, sans
from hermit.utils.validation import short_address

CONVERSATION_ROLE = Qt.ItemDataRole.UserRole + 1
_ROW_HEIGHT = 62
_AVATAR = 38
_PREVIEW_CHARS = 160


def title_of(conversation: Conversation) -> str:
    return conversation.display_name or short_address(conversation.peer_address)


def preview_of(conversation: Conversation) -> str:
    if conversation.last_message is None:
        return ""
    text = " ".join(conversation.last_message[:_PREVIEW_CHARS].split())
    if conversation.last_direction is Direction.OUTGOING:
        return strings.YOU + text
    return f"{conversation.last_sender}: {text}" if conversation.last_sender else text


def tag_of(conversation: Conversation) -> str:
    """A word in front of the preview if this is not an ordinary conversation."""
    if conversation.contact_state is ContactState.REQUEST:
        return strings.REQUEST_TAG
    if conversation.group_state is not None:
        return strings.GROUP_TAGS.get(conversation.group_state, "")
    return ""


class ConversationModel(QAbstractListModel):
    def __init__(self) -> None:
        super().__init__()
        self._all: list[Conversation] = []
        self._visible: list[Conversation] = []
        self._filter = ""

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._visible)

    def data(self, index: QModelIndex | QPersistentModelIndex, role: int = 0) -> object:
        if not index.isValid():
            return None
        conversation = self._visible[index.row()]
        if role == CONVERSATION_ROLE:
            return conversation
        if role == Qt.ItemDataRole.DisplayRole:
            return title_of(conversation)
        if role == Qt.ItemDataRole.AccessibleTextRole:
            unread = f", {conversation.unread_count} unread" if conversation.unread_count else ""
            if conversation.group_state is GroupState.ACTIVE:
                unread += f", {strings.members(conversation.member_count or 1)}"
            tag = f" {tag_of(conversation)}." if tag_of(conversation) else ""
            return f"{title_of(conversation)}{unread}.{tag} {preview_of(conversation)}"
        return None

    def set_conversations(self, conversations: Sequence[Conversation]) -> None:
        self._all = list(conversations)
        self._apply()

    def set_filter(self, text: str) -> None:
        self._filter = text.strip().casefold()
        self._apply()

    def row_of(self, address: str | None) -> int:
        for row, conversation in enumerate(self._visible):
            if conversation.peer_address == address:
                return row
        return -1

    @property
    def is_filtered(self) -> bool:
        return bool(self._filter)

    def _apply(self) -> None:
        self.beginResetModel()
        self._visible = [c for c in self._all if self._matches(c)]
        self.endResetModel()

    def _matches(self, conversation: Conversation) -> bool:
        return (
            self._filter in title_of(conversation).casefold()
            or self._filter.replace(" ", "") in conversation.peer_address
        )


class ConversationDelegate(QStyledItemDelegate):
    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(0, _ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        conversation: Conversation = index.data(CONVERSATION_ROLE)
        state = option.state
        selected = bool(state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        card = QRectF(option.rect).adjusted(8, 1, -8, -1)
        if selected or state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS.selected if selected else COLORS.hover))
            painter.drawRoundedRect(card, 8, 8)
        if state & QStyle.StateFlag.State_HasFocus and option.widget.hasFocus():
            painter.setPen(QPen(QColor(COLORS.border_focus), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)

        area = card.toRect().adjusted(10, 0, -10, 0)
        top = area.top() + (area.height() - _AVATAR) // 2
        draw_avatar(
            painter,
            QRectF(area.left(), top, _AVATAR, _AVATAR),
            title_of(conversation),
            is_group=conversation.group_state is not None,
        )
        left = area.left() + _AVATAR + 10
        first = QRect(left, area.top() + 11, area.right() - left, 19)
        second = QRect(left, area.top() + 31, area.right() - left, 18)

        if conversation.last_time is not None:
            time_width = self._draw(
                painter,
                first,
                list_time(conversation.last_time),
                sans(11),
                COLORS.text_secondary if selected else COLORS.text_muted,
                right=True,
            )
            first.setRight(first.right() - time_width - 8)
        if conversation.group_state is GroupState.ACTIVE:
            first.setRight(first.right() - self._draw_members(painter, first, conversation) - 6)
        weight = QFont.Weight.DemiBold if conversation.unread_count else QFont.Weight.Medium
        self._draw(painter, first, title_of(conversation), sans(14, weight), COLORS.text)

        if conversation.unread_count:
            second.setRight(second.right() - self._draw_badge(painter, second, conversation) - 8)
        tag = tag_of(conversation)
        if tag:
            waits = conversation.group_state in (None, GroupState.INVITED, GroupState.JOINING)
            width = self._draw(
                painter,
                second,
                tag,
                sans(12, QFont.Weight.DemiBold),
                COLORS.connecting if waits else COLORS.text_muted,
            )
            second.setLeft(second.left() + width + 6)
        self._draw(painter, second, preview_of(conversation), sans(12), COLORS.text_secondary)
        painter.restore()

    @staticmethod
    def _draw(
        painter: QPainter, rect: QRect, text: str, font: QFont, color: str, *, right: bool = False
    ) -> int:
        """Draw one line of text, shortened if necessary, and return its width."""
        metrics = QFontMetrics(font)
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(0, rect.width()))
        painter.setFont(font)
        painter.setPen(QColor(color))
        alignment = Qt.AlignmentFlag.AlignVCenter | (
            Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
        )
        painter.drawText(rect, alignment | Qt.TextFlag.TextSingleLine, text)
        return metrics.horizontalAdvance(text)

    def _draw_members(self, painter: QPainter, rect: QRect, conversation: Conversation) -> int:
        """The number of members at the right end of the first line."""
        count = str(conversation.member_count)
        tint = COLORS.text_muted
        width = self._draw(painter, rect, count, sans(11), tint, right=True)
        icon = QRect(rect.right() - width - 15, rect.center().y() - 6, 13, 13)
        icons.icon("users", 13, tint).paint(painter, icon)
        return width + 16

    @staticmethod
    def _draw_badge(painter: QPainter, rect: QRect, conversation: Conversation) -> int:
        text = str(conversation.unread_count) if conversation.unread_count < 100 else "99+"
        font = sans(11, QFont.Weight.DemiBold)
        width = max(18, QFontMetrics(font).horizontalAdvance(text) + 10)
        badge = QRectF(rect.right() - width + 1, rect.center().y() - 8.5, width, 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS.accent))
        painter.drawRoundedRect(badge, 9, 9)
        painter.setPen(QColor(COLORS.text_on_accent))
        painter.setFont(font)
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        return width


class ConversationList(QListView):
    """Emits ``opened`` when the user selects another conversation."""

    opened = Signal(str)
    #: The user is done choosing (click or Enter) and wants to type.
    confirmed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._model = ConversationModel()
        self._address: str | None = None
        self.setModel(self._model)
        self.setItemDelegate(ConversationDelegate(self))
        self.setAccessibleName(strings.CONVERSATION_LIST)
        self.setMouseTracking(True)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # The selection and not the current item: screen readers only change the selection.
        self.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.clicked.connect(lambda _: self.confirmed.emit())

    @property
    def conversation_model(self) -> ConversationModel:
        return self._model

    def set_conversations(self, conversations: Sequence[Conversation]) -> None:
        position = self.verticalScrollBar().value()
        self._model.set_conversations(conversations)
        self._restore(position)

    def set_filter(self, text: str) -> None:
        self._model.set_filter(text)
        self._restore(0)

    def select(self, address: str | None) -> None:
        """Mark a conversation as current without emitting ``opened``."""
        self._address = address
        self._restore(self.verticalScrollBar().value())
        if self.currentIndex().isValid():
            self.scrollTo(self.currentIndex())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self.confirmed.emit()
            return
        super().keyPressEvent(event)

    def _restore(self, position: int) -> None:
        # Resetting the model clears the selection. That is not a decision of the user.
        self.selectionModel().blockSignals(True)
        self.setCurrentIndex(self._model.index(self._model.row_of(self._address)))
        self.selectionModel().blockSignals(False)
        self.verticalScrollBar().setValue(position)
        self.viewport().update()

    def _on_selection_changed(self) -> None:
        for index in self.selectionModel().selectedIndexes():
            address = index.data(CONVERSATION_ROLE).peer_address
            if address != self._address:
                self._address = address
                self.opened.emit(address)
