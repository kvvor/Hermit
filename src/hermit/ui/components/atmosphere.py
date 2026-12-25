"""Background surfaces with film grain and an optional, short start-up effect."""

import random
from functools import lru_cache

from PySide6.QtCore import QEasingCurve, QPointF, QVariantAnimation
from PySide6.QtGui import QColor, QImage, QPainter, QPaintEvent, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from hermit.ui.appearance import Appearance
from hermit.ui.theme import COLORS, color

_TILE = 256
_SEED = 0x4E17
#: Standard deviation of the noise as opacity of 255. Its average is about 1.5 percent.
_GRAIN_STRENGTH = 5.0
_EFFECT_MS = 1100


@lru_cache(maxsize=4)
def grain_texture(scale: float) -> QPixmap:
    """Return the noise tile. It is generated once per display scale and then reused."""
    generator = random.Random(_SEED)
    data = bytearray(_TILE * _TILE * 4)
    for offset in range(0, len(data), 4):
        # Premultiplied white: all four channels have the value of the opacity.
        opacity = min(24, int(abs(generator.gauss(0.0, _GRAIN_STRENGTH))))
        data[offset : offset + 4] = bytes((opacity,)) * 4
    image = QImage(bytes(data), _TILE, _TILE, QImage.Format.Format_ARGB32_Premultiplied)
    # One noise pixel is one device pixel, so the grain stays fine on high-DPI displays.
    # fromImage copies the pixels, so the buffer may be released afterwards.
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(scale)
    return pixmap


class GrainSurface(QWidget):
    """A plain background with static grain. Child widgets are painted above it."""

    def __init__(
        self, appearance: Appearance, background: str, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._appearance = appearance
        self._background = QColor(background)
        appearance.changed.connect(self.update)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), self._background)
        self.paint_light(painter)
        if self._appearance.grain:
            painter.drawTiledPixmap(self.rect(), grain_texture(self.devicePixelRatioF()))
        painter.end()

    def paint_light(self, painter: QPainter) -> None:
        """Paint between the background and the grain."""


class AtmosphereSurface(GrainSurface):
    """Grain with a dim green light and a one-time "signal acquired" effect.

    The effect fades faint scan lines in and out once. Nothing moves or flashes, no text is
    touched, and no timer runs before or after it.
    """

    def __init__(
        self,
        appearance: Appearance,
        background: str,
        light_center: float = 0.42,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(appearance, background, parent)
        self._light_center = light_center
        self._effect = QVariantAnimation(self)
        self._effect.setDuration(_EFFECT_MS)
        self._effect.setStartValue(0.0)
        self._effect.setKeyValueAt(0.35, 1.0)
        self._effect.setEndValue(0.0)
        self._effect.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._effect.valueChanged.connect(self.update)

    def play_effect(self) -> None:
        if not self._appearance.reduce_motion and self.isVisible():
            self._effect.start()

    @property
    def effect_running(self) -> bool:
        return self._effect.state() == QVariantAnimation.State.Running

    def paint_light(self, painter: QPainter) -> None:
        strength = float(self._effect.currentValue() or 0.0) if self.effect_running else 0.0
        center = QPointF(self.width() / 2, self.height() * self._light_center)
        gradient = QRadialGradient(center, max(self.width(), self.height()) * 0.45)
        gradient.setColorAt(0.0, color(COLORS.accent_secondary, round(70 + 26 * strength)))
        gradient.setColorAt(0.5, color(COLORS.accent_secondary, round(20 + 10 * strength)))
        gradient.setColorAt(1.0, color(COLORS.accent_secondary, 0))
        painter.fillRect(self.rect(), gradient)
        if strength > 0:
            line = color(COLORS.accent, round(11 * strength))
            for y in range(0, self.height(), 4):
                painter.fillRect(0, y, self.width(), 1, line)
