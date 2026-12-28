"""A context menu."""

from collections.abc import Callable

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QWidget

from hermit.ui import icons


class Menu(QMenu):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setToolTipsVisible(True)
        self.aboutToHide.connect(self.deleteLater)

    def add(self, text: str, action: Callable[[], object], icon: str | None = None) -> QAction:
        """The action runs after the menu has closed, because it may open a dialog."""
        entry = self.addAction(text)
        if icon is not None:
            entry.setIcon(icons.icon(icon))
        entry.triggered.connect(lambda _checked: action())
        return entry
