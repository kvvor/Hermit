"""The start animation: two hermits step out of the dark and establish a connection.

The picture is a function of the elapsed time only, so a slow frame never delays the sequence
and every moment can be tested. All movement uses the original artwork. The masks next to it are
made by ``tools/make_splash_assets.py``, which also explains them.

The connection is symbolic. It says nothing about the state of the network.
"""

import math
import random
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPixmap,
    QRadialGradient,
)

from hermit import resources
from hermit.ui import theme
from hermit.ui.components.atmosphere import grain_texture
from hermit.ui.theme import SPLASH, color

# The timeline in milliseconds
FIGURES = (300, 800)
RIBBONS = (800, 1400)  # The ends reach the crossing at about 1300 and close at 1400.
CONNECTED = 1400
INTERFERENCE_END = 1480
PULSE_END = 1580
#: Nothing moves in this period, so short blocking work is not noticed.
STILL = (PULSE_END, 1700)
SIGNAL = (1700, 2000)
TITLE = (2000, 2300)
#: From here on the picture is complete and does not change any more.
INTRO_MS = 2300
#: The window fades out after that.
FADE_OUT_MS = 200

TITLE_TEXT = "HERMIT"

# Geometry as a share of the size of the window
_LOGO_WIDTH = 0.515
_LOGO_CENTER = 0.435
_TITLE_CENTER = 0.825
_TITLE_SIZE = 20 / 420

#: Width of the visible logo in the pixels of the artwork section.
_VISIBLE_WIDTH = 978
#: The crossing of the ribbons as a share of the size of the section.
_CROSSING = QPointF(0.5, 0.5255)

_FIGURE_SHIFT = 8  # logical pixels
_TITLE_SHIFT = 4

#: Where the ribbons leave the cloaks, on the way from the inside (0) to the crossing (1).
_CLOAK_EDGE = 0.35
_FOLD_SOFTNESS = 0.55
_FRONT_SOFTNESS = 0.05
_GRAIN = 0.7


def progress(ms: float, period: tuple[int, int]) -> float:
    start, end = period
    return max(0.0, min(1.0, (ms - start) / (end - start)))


def smooth(x: float) -> float:
    """Slow start and slow end. Values outside of 0 to 1 are limited."""
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def ease_out(x: float) -> float:
    return 1 - (1 - x) ** 3


def pulse(ms: float) -> float:
    """Strength of the reaction to the connection: a quick rise and a soft end."""
    if not CONNECTED <= ms < PULSE_END:
        return 0.0
    return smooth((ms - CONNECTED) / 45) * (1 - smooth((ms - CONNECTED - 45) / 135))


class StartupAnimation:
    """Paints the animation in device pixels onto an area of ``size`` times ``ratio``."""

    def __init__(self, size: QSize, ratio: float, *, grain: bool = True) -> None:
        self.ratio = ratio
        self.area = QRect(0, 0, round(size.width() * ratio), round(size.height() * ratio))
        artwork = QImage(str(resources.SPLASH / "logo.png"))
        scale = self.area.width() * _LOGO_WIDTH / _VISIBLE_WIDTH
        self._size = QSize(round(artwork.width() * scale), round(artwork.height() * scale))
        #: Position of the logo, on whole pixels so that the final picture is sharp.
        self._left = (self.area.width() - self._size.width()) // 2
        self._top = round(self.area.height() * _LOGO_CENTER - self._size.height() / 2)

        self._figures = self._layer(artwork, "figures")
        self._over = self._layer(artwork, "ribbon_over")
        self._under = self._layer(artwork, "ribbon_under")
        self._bright = self._layer(artwork, "highlights")
        self._logo = self._layer(artwork, "silhouette")
        plain = QImage(artwork.size(), QImage.Format.Format_RGB32)
        plain.fill(Qt.GlobalColor.black)
        self._faces = self._layer(plain, "faces")
        plain.fill(QColor(SPLASH.signal))
        self._signal = self._layer(plain, "ribbon_over")
        self._emergence = self._index("emergence")
        self._path_over = self._index("path_over")
        self._path_under = self._index("path_under")

        self._frame = QImage(self._size, QImage.Format.Format_ARGB32_Premultiplied)
        self._scratch = QImage(self._size, QImage.Format.Format_ARGB32_Premultiplied)
        self._light = self._background_light()
        self._grain: QPixmap | None = None
        if grain:
            self._grain = QPixmap(grain_texture(ratio))
            self._grain.setDevicePixelRatio(1.0)
        self._title, self._title_size = _title_path(self.area.height() * _TITLE_SIZE)
        self._bands = _interference_bands(self._size.height(), ratio)
        self._complete: QPixmap | None = None

    # --- Painting ---------------------------------------------------------------------------------

    def paint(self, painter: QPainter, ms: float) -> None:
        """Paint the picture at one moment."""
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        appearing = smooth(ms / FIGURES[0])
        painter.fillRect(self.area, QColor(SPLASH.background))
        painter.setOpacity(appearing * (0.55 + 0.45 * progress(ms, FIGURES)))
        painter.drawPixmap(0, 0, self._light)
        painter.setOpacity(1.0)
        reaction = pulse(ms)
        if reaction:
            self._paint_glow(painter, reaction)
        if ms > FIGURES[0]:
            if ms < CONNECTED:
                self._paint_approach(painter, ms)
            else:
                self._paint_connected(painter, ms, reaction)
        if ms > TITLE[0]:
            self._paint_title(painter, ease_out(progress(ms, TITLE)))
        if self._grain is not None:
            painter.setOpacity(_GRAIN * appearing)
            painter.drawTiledPixmap(self.area, self._grain)
            if reaction:
                painter.setOpacity(0.6 * reaction)
                painter.drawTiledPixmap(self.area, self._grain, QPointF(97, 53).toPoint())
        painter.setOpacity(1.0)

    def complete_picture(self) -> QPixmap:
        """The final picture, for fades that do not show the sequence."""
        if self._complete is None:
            self._complete = QPixmap(self.area.size())
            painter = QPainter(self._complete)
            self.paint(painter, INTRO_MS)
            painter.end()
        return self._complete

    # --- Phases -----------------------------------------------------------------------------------

    def _paint_approach(self, painter: QPainter, ms: float) -> None:
        """Both figures approach, then their ribbons grow towards each other."""
        step = progress(ms, FIGURES)
        reveal = smooth(step) * (1 + _FOLD_SOFTNESS)
        front = 0.0
        if ms > RIBBONS[0]:
            x = progress(ms, RIBBONS)
            front = (0.5 - 0.5 * math.cos(math.pi * x)) * (1 + _FRONT_SOFTNESS)
        self._compose(reveal, front)

        width, half = self._size.width(), self._size.width() / 2
        shift = _FIGURE_SHIFT * self.ratio * (1 - ease_out(step))
        for x, offset in ((0.0, -shift), (half, shift)):
            source = QRectF(x, 0, width - half, self._size.height())
            target = source.translated(self._left + offset, self._top)
            painter.setOpacity(smooth(step * 2))
            painter.drawImage(target, self._faces, source)
            painter.setOpacity(1.0)
            painter.drawImage(target, self._frame, source)

    def _compose(self, reveal: float, front: float) -> None:
        """Put the visible parts of the figures and the ribbons together in ``_frame``."""
        painter = QPainter(self._frame)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.drawImage(0, 0, self._figures)

        def ribbon(position: float) -> float:
            way = 1 - abs(2 * position - 1)  # 0 inside of either cloak, 1 at the crossing
            shown = smooth((front - way) / _FRONT_SOFTNESS)
            if way < _CLOAK_EDGE:
                # Before the connection the folds inside the cloaks lie in the shadow.
                shown = max(shown, 1 - 0.92 * smooth(way / _CLOAK_EDGE))
            return shown

        def front_light(position: float) -> float:
            distance = (front - _FRONT_SOFTNESS - (1 - abs(2 * position - 1))) / 0.10
            return 0.32 * math.exp(-distance * distance)

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        shown = _alpha_table(ribbon)
        light = _alpha_table(lambda p: front_light(p) * ribbon(p)) if front else None
        for layer, path in ((self._under, self._path_under), (self._over, self._path_over)):
            painter.drawImage(0, 0, self._along(layer, path, shown))
            if light:
                painter.drawImage(0, 0, self._along(layer, path, light))
        if reveal < 1 + _FOLD_SOFTNESS:
            # Each fold appears when the light reaches its place in the order.
            self._emergence.setColorTable(
                _alpha_table(lambda order: smooth((reveal - order) / _FOLD_SOFTNESS))
            )
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.drawImage(0, 0, self._emergence)
        painter.end()

    def _paint_connected(self, painter: QPainter, ms: float, reaction: float) -> None:
        """The complete logo, with the reaction to the connection and the travelling signal."""
        picture = self._logo
        sending = SIGNAL[0] < ms < SIGNAL[1]
        if reaction or sending:
            picture = self._frame
            composer = QPainter(picture)
            composer.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            composer.drawImage(0, 0, self._logo)
            composer.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            if reaction:
                composer.setOpacity(0.26 * reaction)
                composer.drawImage(0, 0, self._bright)
            if sending:
                table = _signal_table(progress(ms, SIGNAL))
                # More of the material itself keeps its texture and folds visible in the light.
                for layer, amount in ((self._over, 0.4), (self._signal, 0.28)):
                    composer.setOpacity(amount)
                    composer.drawImage(0, 0, self._along(layer, self._path_over, table))
            composer.end()
        if ms < INTERFERENCE_END:
            self._paint_interference(painter, picture, ms)
        else:
            painter.drawImage(self._left, self._top, picture)

    def _paint_interference(self, painter: QPainter, picture: QImage, ms: float) -> None:
        """For a moment some lines are shifted by up to three pixels, like a signal that locks."""
        x = progress(ms, (CONNECTED, INTERFERENCE_END))
        strength = math.sin(math.pi * min(1.0, 0.25 + 0.75 * x))
        step = min(2, int(x * 3))
        width = picture.width()
        for top, height, shifts in self._bands:
            shift = round(shifts[step] * strength * self.ratio)
            source = QRect(0, top, width, height)
            painter.drawImage(self._left + shift, self._top + top, picture, *source.getRect())

    def _paint_glow(self, painter: QPainter, strength: float) -> None:
        center = QPointF(
            self._left + self._size.width() * _CROSSING.x(),
            self._top + self._size.height() * _CROSSING.y(),
        )
        radius = 78 * self.ratio
        gradient = QRadialGradient(center, radius)
        gradient.setColorAt(0.0, color(SPLASH.glow, round(74 * strength)))
        gradient.setColorAt(0.45, color(SPLASH.glow, round(22 * strength)))
        gradient.setColorAt(1.0, color(SPLASH.glow, 0))
        painter.fillRect(QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius),
                         gradient)  # fmt: skip

    def _paint_title(self, painter: QPainter, amount: float) -> None:
        painter.save()
        painter.setOpacity(amount)
        painter.translate(
            (self.area.width() - self._title_size[0]) / 2,
            self.area.height() * _TITLE_CENTER
            + self._title_size[1] / 2
            + (1 - amount) * _TITLE_SHIFT * self.ratio,
        )
        painter.fillPath(self._title, QColor(SPLASH.text))
        painter.restore()

    # --- Layers -----------------------------------------------------------------------------------

    def _along(self, layer: QImage, path: QImage, table: list[int]) -> QImage:
        """Return ``layer`` with an opacity that depends on the position along the ribbon."""
        path.setColorTable(table)
        painter = QPainter(self._scratch)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.drawImage(0, 0, layer)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, path)
        painter.end()
        return self._scratch

    def _mask(self, name: str) -> QImage:
        image = QImage(str(resources.SPLASH / "masks" / f"{name}.png"))
        return image.convertToFormat(QImage.Format.Format_Grayscale8)

    def _layer(self, artwork: QImage, name: str) -> QImage:
        """Cut a layer out of the artwork at full resolution, then scale it down once."""
        mask = self._mask(name)
        mask.reinterpretAsFormat(QImage.Format.Format_Alpha8)
        image = artwork.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(image)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, mask)
        painter.end()
        return _scaled(image, self._size)

    def _index(self, name: str) -> QImage:
        """Load a map whose values are looked up in a colour table for each picture."""
        image = _scaled(self._mask(name), self._size)
        image = image.convertToFormat(QImage.Format.Format_Grayscale8)
        image.reinterpretAsFormat(QImage.Format.Format_Indexed8)
        return image

    def _background_light(self) -> QPixmap:
        pixmap = QPixmap(self.area.size())
        pixmap.fill(QColor(SPLASH.background))
        center = QPointF(self.area.width() / 2, self.area.height() * _LOGO_CENTER)
        gradient = QRadialGradient(center, self.area.width() * 0.48)
        for position, alpha in ((0.0, 48), (0.35, 30), (0.7, 9), (1.0, 0)):
            gradient.setColorAt(position, color(SPLASH.light, alpha))
        painter = QPainter(pixmap)
        painter.fillRect(self.area, gradient)
        painter.end()
        return pixmap


def _scaled(image: QImage, size: QSize) -> QImage:
    return image.scaled(
        size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


def _alpha_table(alpha: Callable[[float], float]) -> list[int]:
    """Colour table for a map: the opacity for each position from 0 to 1.

    The value 0 of a map means "not on the ribbon". It gets the opacity of its neighbour, because
    the outline is already part of the layer.
    """
    table = [(max(0, min(255, round(255 * alpha(i / 254)))) << 24) for i in range(255)]
    return [table[0], *table]


def _signal_table(x: float) -> list[int]:
    """A soft light with a short tail, on its way from the left hermit to the right one."""
    head = 0.06 + 1.02 * (0.35 * x + 0.65 * smooth(x))
    visible = smooth(x / 0.12) * smooth((1 - x) / 0.12)

    def strength(position: float) -> float:
        distance = head - position
        if distance < 0:
            return visible * math.exp(-((distance / 0.022) ** 2))
        return visible * math.exp(-distance / 0.09)

    return _alpha_table(strength)


def _interference_bands(height: int, ratio: float) -> list[tuple[int, int, tuple[float, ...]]]:
    """Cut the logo into lines. Those near the crossing are shifted the most."""
    generator = random.Random(7)
    bands, top = [], 0
    while top < height:
        size = min(height - top, max(1, round(generator.uniform(2, 9) * ratio)))
        distance = ((top + size / 2) / height - _CROSSING.y()) / 0.13
        reach = 0.25 + 1.75 * math.exp(-distance * distance)
        shifts = tuple(generator.choice((-1, 0, 0, 0, 1)) * reach for _ in range(3))
        bands.append((top, size, shifts))
        top += size
    return bands


def _title_path(pixels: float) -> tuple[QPainterPath, tuple[float, float]]:
    """The title as an outline, which can be moved by fractions of a pixel without trembling."""
    font = theme.sans(round(pixels), QFont.Weight.Medium)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    metrics, path, x = QFontMetricsF(font), QPainterPath(), 0.0
    spacing = pixels * 0.62
    for letter in TITLE_TEXT:
        path.addText(x, 0, font, letter)
        x += metrics.horizontalAdvance(letter) + spacing
    box = path.boundingRect()
    path.translate(-box.left(), 0)
    return path, (box.width(), metrics.capHeight())
