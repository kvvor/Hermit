"""Bundled line icons, tinted with colours from the theme."""

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from hermit import resources
from hermit.ui.theme import COLORS

#: Rendered at these scales, so that icons are sharp on high-DPI displays.
_SCALES = (1.0, 1.5, 2.0, 3.0)


@lru_cache(maxsize=128)
def icon(name: str, size: int = 18, tint: str = COLORS.text_secondary) -> QIcon:
    """Return an icon in one colour. It turns lighter while the pointer is over it."""
    result = QIcon()
    for mode, value in (
        (QIcon.Mode.Normal, tint),
        (QIcon.Mode.Active, COLORS.accent_bright if tint == COLORS.text_secondary else tint),
        (QIcon.Mode.Disabled, COLORS.text_muted),
    ):
        for scale in _SCALES:
            result.addPixmap(_render(name, size, value, scale), mode)
    return result


def _render(name: str, size: int, tint: str, scale: float) -> QPixmap:
    source = (resources.ICONS / f"{name}.svg").read_text(encoding="utf-8")
    renderer = QSvgRenderer(QByteArray(source.replace("currentColor", tint).encode()))
    pixmap = QPixmap(QSize(round(size * scale), round(size * scale)))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(pixmap.rect()))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


@lru_cache(maxsize=16)
def logo(size: int, scale: float = 1.0) -> QPixmap:
    pixmap = QPixmap(str(resources.LOGO)).scaled(
        round(size * scale),
        round(size * scale),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    pixmap.setDevicePixelRatio(scale)
    return pixmap
