"""Release notes. They are written in Markdown, and shown here without executing any of it."""

import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextOption
from PySide6.QtWidgets import QTextEdit

from hermit.ui import strings
from hermit.ui.theme import COLORS, MONO_FAMILIES, color

_HEADING = re.compile(r"#{1,6}\s+(.*?)\s*#*")
_ITEM = re.compile(r"(\s*)(?:[-*+]|\d{1,3}[.)])\s+(.*)")
_FENCE = re.compile(r"\s*(```|~~~)")
_RULE = re.compile(r"\s*([-*_])(\s*\1){2,}\s*")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)[^)]*\)")
_INLINE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`)")
_MAX_LINES = 1500


class ReleaseNotes(QTextEdit):
    """Understands headings, lists, paragraphs, bold text and code. Everything else is plain text.

    Nothing here is HTML: every piece is inserted as text. There are no links to click, addresses
    are only written out, and pictures are replaced by their description.
    """

    def __init__(self) -> None:
        super().__init__(readOnly=True)
        self.setObjectName("notes")
        self.setAccessibleName(strings.WHATS_NEW)
        self.setTabChangesFocus(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(10)

    def loadResource(self, kind: int, url: QUrl) -> None:
        """Nothing is ever loaded, neither from the Internet nor from the disk."""

    def show_notes(self, notes: str) -> None:
        self.clear()
        cursor = QTextCursor(self.document())
        is_first, is_code, paragraph = True, False, []

        def start(indent: int = 0, space: int = 6, hanging: int = 0) -> None:
            nonlocal is_first
            shape = QTextBlockFormat()
            shape.setTopMargin(0 if is_first else space)
            shape.setLeftMargin(indent + hanging)
            shape.setTextIndent(-hanging)
            shape.setTabPositions([QTextOption.Tab(hanging, QTextOption.TabType.LeftTab)])
            if is_first:
                cursor.setBlockFormat(shape)
            else:
                cursor.insertBlock(shape)
            is_first = False

        def finish_paragraph() -> None:
            if paragraph:
                start()
                self._insert(cursor, " ".join(paragraph))
                paragraph.clear()

        for line in (notes.strip() or strings.NO_NOTES).splitlines()[:_MAX_LINES]:
            if _FENCE.match(line):
                finish_paragraph()
                is_code = not is_code
            elif is_code:
                start(space=0)
                cursor.insertText(line, _format(is_code=True))
            elif match := _HEADING.fullmatch(line):
                finish_paragraph()
                start(space=12)
                cursor.insertText(_plain(match.group(1)), _format(is_strong=True, size=14))
            elif _RULE.fullmatch(line):
                finish_paragraph()
            elif match := _ITEM.fullmatch(line):
                finish_paragraph()
                start(6 + 14 * min(3, len(match.group(1)) // 2), 3, 14)
                self._insert(cursor, f"•\t{match.group(2)}")
            elif line.strip():
                paragraph.append(line.strip())
            else:
                finish_paragraph()
        finish_paragraph()
        self.moveCursor(QTextCursor.MoveOperation.Start)

    @staticmethod
    def _insert(cursor: QTextCursor, text: str) -> None:
        for part in _INLINE.split(_plain(text)):
            if len(part) > 4 and part.startswith("**"):
                cursor.insertText(part[2:-2], _format(is_strong=True))
            elif len(part) > 2 and part.startswith("`"):
                cursor.insertText(part[1:-1], _format(is_code=True))
            else:
                cursor.insertText(part, _format())


def _plain(text: str) -> str:
    return _LINK.sub(r"\1 (\2)", _IMAGE.sub(r"\1", text))


def _format(*, is_strong: bool = False, is_code: bool = False, size: int = 13) -> QTextCharFormat:
    result = QTextCharFormat()
    result.setForeground(color(COLORS.text if is_strong else COLORS.text_secondary))
    result.setProperty(QTextCharFormat.Property.FontPixelSize, 12 if is_code else size)
    if is_strong:
        result.setFontWeight(QFont.Weight.DemiBold)
    if is_code:
        result.setFontFamilies(list(MONO_FAMILIES))
    return result
