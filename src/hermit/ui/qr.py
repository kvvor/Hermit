"""QR codes for invitations: drawing them, and reading them from a picture or from the screen.

Pictures stay in memory and are never sent anywhere. What a code contains is only text. It is
checked like a pasted invitation.
"""

from pathlib import Path

import zxingcpp
from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage, QImageReader, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from hermit.core.errors import ValidationError
from hermit.ui import strings

#: The light border that a scanner needs, in modules.
_BORDER = 4
_MIN_VIEW_SIZE = 280
_FILE_SCALE = 8
_MAX_FILE_BYTES = 20 * 1024 * 1024
_MAX_SIDE = 12_000


def qr_image(text: str, scale: int = 1) -> QImage:
    """Return a black and white picture with a border."""
    code = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode, ec_level="M")
    modules = memoryview(zxingcpp.write_barcode_to_image(code, scale=1, add_quiet_zones=False))
    height, width = modules.shape
    data = modules.tobytes()
    picture = QImage(data, width, height, width, QImage.Format.Format_Grayscale8)
    result = QImage(
        (width + 2 * _BORDER) * scale,
        (height + 2 * _BORDER) * scale,
        QImage.Format.Format_Grayscale8,
    )
    result.fill(Qt.GlobalColor.white)
    painter = QPainter(result)
    painter.drawImage(
        QRect(_BORDER * scale, _BORDER * scale, width * scale, height * scale), picture
    )
    painter.end()
    return result


def save_qr(text: str, path: str) -> None:
    if not qr_image(text, _FILE_SCALE).save(path, "PNG"):
        raise ValidationError(strings.QR_NOT_SAVED)


def read_codes(image: QImage) -> list[str]:
    """Return the texts of all QR codes in a picture."""
    grey = image.convertToFormat(QImage.Format.Format_Grayscale8)
    if grey.isNull():
        return []
    width, height, stride = grey.width(), grey.height(), grey.bytesPerLine()
    data = bytes(grey.constBits())
    if stride != width:  # Qt fills every line up to a multiple of four bytes.
        data = b"".join(data[y * stride : y * stride + width] for y in range(height))
    pixels = memoryview(data).cast("B", (height, width))
    codes = zxingcpp.read_barcodes(pixels, formats=zxingcpp.BarcodeFormat.QRCode)
    return [code.text for code in codes if code.text]


def read_file(path: str) -> list[str]:
    """Read the QR codes in a picture file. Raises ``ValidationError`` if it is not a picture."""
    try:
        too_large = Path(path).stat().st_size > _MAX_FILE_BYTES
    except OSError as exc:
        raise ValidationError(strings.QR_FILE_UNREADABLE) from exc
    reader = QImageReader(path)
    size = reader.size()
    if too_large or size.width() > _MAX_SIDE or size.height() > _MAX_SIDE:
        raise ValidationError(strings.QR_FILE_TOO_LARGE)
    image = reader.read()
    if image.isNull():
        raise ValidationError(strings.QR_FILE_UNREADABLE)
    return read_codes(image)


def read_screens() -> list[str]:
    """Read the QR codes that are visible on the screens at this moment."""
    found: list[str] = []
    for screen in QGuiApplication.screens():
        found += read_codes(screen.grabWindow(0).toImage())
    return found


class QrView(QWidget):
    """Shows a QR code with sharp edges and in a size that a phone can read."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self._image = qr_image(text)
        modules = self._image.width()
        scale = max(2, -(-_MIN_VIEW_SIZE // modules))
        self.setFixedSize(QSize(modules, modules) * scale)
        self.setAccessibleName(strings.QR_CODE)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.drawImage(self.rect(), self._image)  # Without smoothing.
        painter.end()
