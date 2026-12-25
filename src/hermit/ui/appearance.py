"""Visual effect settings, shared by all windows."""

from PySide6.QtCore import QObject, Signal


class Appearance(QObject):
    """Holds the effect switches and tells widgets when to repaint."""

    changed = Signal()

    def __init__(self, *, grain: bool = True, reduce_motion: bool = False) -> None:
        super().__init__()
        self._grain = grain
        self._reduce_motion = reduce_motion

    @property
    def grain(self) -> bool:
        return self._grain

    @property
    def reduce_motion(self) -> bool:
        return self._reduce_motion

    def update(self, *, grain: bool, reduce_motion: bool) -> None:
        if (grain, reduce_motion) != (self._grain, self._reduce_motion):
            self._grain, self._reduce_motion = grain, reduce_motion
            self.changed.emit()
