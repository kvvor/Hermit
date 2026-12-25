"""Create the bundled logo and icon files from the original artwork.

    python tools/make_brand_assets.py [logo_Hermit.png]

The artwork has an opaque black background. This script turns that background into real
transparency, crops the figure and writes the sizes that the application needs. The results
are committed, so this only has to run again when the artwork changes.
"""

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "src" / "hermit" / "resources" / "brand"

#: Brightness range over which the edge of the figure fades into the background.
EDGE_LOW, EDGE_HIGH = 10, 38
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
#: From this size on the icon has a dark tile behind the figure.
TILE_FROM = 40
TILE_COLOR = "#0B100D"


def remove_background(source: QImage) -> QImage:
    image = source.convertToFormat(QImage.Format.Format_RGBA8888)
    data = memoryview(image.bits()).cast("B")
    for offset in range(0, len(data), 4):
        brightness = max(data[offset : offset + 3])
        if brightness >= EDGE_HIGH:
            continue
        alpha = max(0, brightness - EDGE_LOW) / (EDGE_HIGH - EDGE_LOW)
        if alpha:
            # The visible colour was already mixed with black. Undo that for soft edges.
            for channel in range(3):
                data[offset + channel] = min(255, round(data[offset + channel] / alpha))
        data[offset + 3] = round(alpha * 255)
    return image


def crop(image: QImage) -> QImage:
    """Cut away the empty border and return a square image."""
    data, stride = memoryview(image.constBits()).cast("B"), image.bytesPerLine()
    width, height = image.width(), image.height()
    rows = [
        y for y in range(height) if any(b > 24 for b in data[y * stride + 3 : (y + 1) * stride : 4])
    ]
    columns = [x for x in range(width) if any(b > 24 for b in data[x * 4 + 3 :: stride])]
    box = QRect(columns[0], rows[0], columns[-1] - columns[0] + 1, rows[-1] - rows[0] + 1)
    side = max(box.width(), box.height())
    square = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    square.fill(Qt.GlobalColor.transparent)
    painter = QPainter(square)
    painter.drawImage((side - box.width()) // 2, (side - box.height()) // 2, image.copy(box))
    painter.end()
    return square


def scaled(image: QImage, size: int) -> QImage:
    """Scale down in steps of two, which keeps thin lines visible at icon sizes."""
    while image.width() >= size * 2:
        image = image.scaled(
            image.width() // 2,
            image.height() // 2,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    return image.scaled(
        size,
        size,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def icon(figure: QImage, size: int) -> QImage:
    canvas = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    inner = size
    if size >= TILE_FROM:
        tile = QPainterPath()
        tile.addRoundedRect(QRectF(0, 0, size, size), size * 0.2, size * 0.2)
        painter.fillPath(tile, QColor(TILE_COLOR))
        inner = round(size * 0.84)
    painter.drawImage((size - inner) // 2, (size - inner) // 2, scaled(figure, inner))
    painter.end()
    return canvas


def png_bytes(image: QImage) -> bytes:
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def write_ico(path: Path, images: list[QImage]) -> None:
    """Write a Windows icon that contains one PNG image per size."""
    blobs = [png_bytes(image) for image in images]
    offset = 6 + 16 * len(images)
    header, body = struct.pack("<HHH", 0, 1, len(images)), b""
    for image, blob in zip(images, blobs, strict=True):
        side = image.width() % 256  # The format stores 256 as 0.
        header += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(blob), offset + len(body))
        body += blob
    path.write_bytes(header + body)


def main() -> None:
    application = QGuiApplication([])  # Needed for QPainter.
    source = QImage(str(sys.argv[1] if len(sys.argv) > 1 else ROOT / "logo_Hermit.png"))
    if source.isNull():
        raise SystemExit("The logo image could not be read.")
    figure = crop(remove_background(source))
    TARGET.mkdir(parents=True, exist_ok=True)
    scaled(figure, 512).save(str(TARGET / "logo.png"))
    write_ico(TARGET / "hermit.ico", [icon(figure, size) for size in ICON_SIZES])
    print(f"Written to {TARGET}")
    del application


if __name__ == "__main__":
    main()
