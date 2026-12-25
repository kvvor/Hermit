"""List entries with a name and a smaller second line."""

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from hermit.ui import icons
from hermit.ui.theme import COLORS, sans

DETAIL_ROLE = Qt.ItemDataRole.UserRole + 20
#: Shown instead of the display text if the entry has one.
NAME_ROLE = Qt.ItemDataRole.UserRole + 21

_MARGIN, _ICON = 10, 16


class TwoLineDelegate(QStyledItemDelegate):
    """Paints plain text. Entries without a second line are one line high.

    An entry with a check state gets a check box. The view decides what changes it.
    """

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        return QSize(120, 46 if index.data(DETAIL_ROLE) else 32)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS.pressed if selected else COLORS.hover))
            painter.drawRoundedRect(area.adjusted(2, 1, -2, -1), 5, 5)
        text = area.adjusted(_MARGIN, 0, -_MARGIN, 0)
        checked = index.data(Qt.ItemDataRole.CheckStateRole)
        if checked is not None:
            box = QRect(text.left(), area.center().y() - _ICON // 2, _ICON, _ICON)
            self._draw_check_box(painter, box, Qt.CheckState(checked) is Qt.CheckState.Checked)
            text.setLeft(text.left() + _ICON + _MARGIN)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QIcon):
            icon.paint(painter, QRect(text.left(), area.center().y() - _ICON // 2, _ICON, _ICON))
            text.setLeft(text.left() + _ICON + _MARGIN)
        detail = index.data(DETAIL_ROLE)
        name = text if not detail else text.adjusted(0, 5, 0, -area.height() // 2 + 1)
        self._draw(painter, name, index.data(NAME_ROLE) or index.data(), COLORS.text, 13)
        if detail:
            below = text.adjusted(0, area.height() // 2, 0, -5)
            self._draw(painter, below, detail, COLORS.text_secondary, 12)
        painter.restore()

    def editorEvent(self, *_: object) -> bool:
        """Qt would look for the check box where the style of Windows draws it."""
        return False

    @staticmethod
    def _draw_check_box(painter: QPainter, box: QRect, checked: bool) -> None:
        painter.setPen(QColor(COLORS.accent if checked else COLORS.accent_muted))
        painter.setBrush(QColor(COLORS.accent if checked else COLORS.surface))
        painter.drawRoundedRect(box.adjusted(0, 0, -1, -1), 4, 4)
        if checked:
            icons.icon("check", _ICON, COLORS.text_on_accent).paint(painter, box)

    @staticmethod
    def _draw(painter: QPainter, area: QRect, text: str, color: str, size: int) -> None:
        font = sans(size)
        painter.setFont(font)
        painter.setPen(QColor(color))
        elided = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, area.width())
        painter.drawText(
            area, int(Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextSingleLine), elided
        )
