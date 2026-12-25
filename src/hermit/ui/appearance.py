"""Visual effect settings, shared by all windows."""

from PySide6.QtCore import QObject, Signal


class Appearance(QObject):
    """Holds the effect switches and tells widgets when to repaint."""

    changed = Signal()

    def __init__(self, *, grain: bool = True) -> None:
        super().__init__()
        self._grain = grain

    @property
    def grain(self) -> bool:
        return self._grain

    def set_grain(self, enabled: bool) -> None:
        if enabled != self._grain:
            self._grain = enabled
            self.changed.emit()
