"""Create the layers of the start animation from the original artwork.

    python tools/make_splash_assets.py [logo_Hermit.png]

The artwork itself is only read. The results are committed, so this only has to run again when
the artwork changes. The outlines of the ribbons below then have to be adapted.

All results have the size of ``logo.png``, which is an unchanged section of the artwork:

===================  ============================================================================
``figures``          Both hermits without the ribbons. The halves left and right of the centre are
                     the left and the right hermit.
``ribbon_over``      The ribbon on top at the crossing: left lower arm to right upper arm.
``ribbon_under``     The ribbon below it: left upper arm to right lower arm.
``path_over/under``  Where a pixel lies *along* its ribbon. 1 is inside the left cloak, 128 is the
                     crossing in the centre, 255 is inside the right cloak. This single map gives
                     the left segments, the right segments and the intersection. It follows every
                     fold, so a front or a light that moves along it does so too.
``emergence``        The order in which the folds of the cloaks become visible.
``highlights``       The bright facets.
``faces``            The black faces, which cover the light behind the figures.
``silhouette``       The complete logo including the faces.
===================  ============================================================================

``figures + ribbon_over + ribbon_under`` is exactly ``silhouette`` without the faces. Adding the
layers therefore gives the original picture without visible seams.
"""

import argparse
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPolygonF

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "src" / "hermit" / "resources" / "brand" / "splash"

#: The part of the artwork that is used. Its centre is the axis of symmetry of the logo.
SECTION = QRect(122, 264, 1010, 738)
ARTWORK_SIZE = 1254

type Point = tuple[float, float]
type Line = tuple[Point, Point]

#: The front edge of each cloak. Ribbons are inside the cloak on one side of it, and between
#: the hermits on the other.
LEFT_EDGE: Line = ((481, 578), (476, 722))
RIGHT_EDGE: Line = ((774, 578), (778, 722))
#: Everything in this area is ribbon. Its corners stay away from the edges of the cloaks.
BETWEEN = ((481, 583.5), (774, 583.5), (778, 717), (773, 717), (773, 727), (481, 727),
           (481, 717), (476.5, 717))  # fmt: skip

#: Position on the way from the inside of a cloak (0) to the crossing (1) at the front edge.
EDGE = 0.35


@dataclass(frozen=True)
class Segment:
    """A flat piece of ribbon between two lines across it, usually two folds."""

    outline: Sequence[Point]
    start: Line
    end: Line
    #: Position along the whole ribbon at both lines: 0 left cloak, 0.5 crossing, 1 right cloak.
    positions: tuple[float, float]


def left(position: float) -> float:
    return position / 2


def right(position: float) -> float:
    return 1 - position / 2


# Coordinates in the artwork. Upper arms include the dark underside of the ribbon.
_UPPER_FOLD_L: Line = ((553, 587), (500, 618))
_UPPER_FOLD_R: Line = ((700, 586), (757, 617))
_LOWER_FOLD_L: Line = ((521, 684), (564, 716))
_LOWER_FOLD_R: Line = ((736, 684), (694, 717))
_CENTER_OVER: Line = ((609, 620), (646, 683))
_CENTER_UNDER: Line = ((646, 620), (609, 683))

UNDER = (
    Segment(
        [(404, 630), (410, 627), (449, 604.5), (481, 584), (480, 640), (460, 643), (436, 652),
         (416, 658)],
        ((404, 630), (424, 670)), LEFT_EDGE, (left(0), left(EDGE)),
    ),
    Segment(
        [(481, 584), (553, 587), (500, 618), (514, 623), (478, 637)],
        LEFT_EDGE, _UPPER_FOLD_L, (left(EDGE), left(0.63)),
    ),
    Segment(
        [(553, 587), (626, 625.5), (629, 678), (586, 652.5), (514, 623), (500, 618)],
        _UPPER_FOLD_L, _CENTER_UNDER, (left(0.63), 0.5),
    ),
    Segment(
        [(626, 625.5), (669, 654), (702.5, 670), (736, 684), (694, 717), (629, 677.5)],
        _CENTER_UNDER, _LOWER_FOLD_R, (0.5, right(0.65)),
    ),
    Segment(
        [(736, 684), (777, 668), (778, 716), (694, 717)],
        _LOWER_FOLD_R, RIGHT_EDGE, (right(0.65), right(EDGE)),
    ),
    Segment(
        [(777, 668), (821, 652.5), (846, 657), (838, 688), (778, 716)],
        RIGHT_EDGE, ((848, 650), (838, 692)), (right(EDGE), right(0)),
    ),
)  # fmt: skip
OVER = (
    Segment(
        [(408, 657), (436, 652), (477, 667), (476, 716), (416, 688)],
        ((406, 650), (416, 692)), LEFT_EDGE, (left(0), left(EDGE)),
    ),
    Segment(
        [(477, 667), (521, 684), (564, 716), (476, 716)],
        LEFT_EDGE, _LOWER_FOLD_L, (left(EDGE), left(0.65)),
    ),
    Segment(
        [(521, 684), (586, 652.5), (626, 625.5), (629, 677.5), (564, 716)],
        _LOWER_FOLD_L, _CENTER_OVER, (left(0.65), 0.5),
    ),
    Segment(
        [(626, 625.5), (700, 586), (757, 617), (740, 624), (669, 654), (629, 677.5)],
        _CENTER_OVER, _UPPER_FOLD_R, (0.5, right(0.63)),
    ),
    Segment(
        [(700, 586), (774, 584), (777, 637), (740, 624), (757, 617)],
        _UPPER_FOLD_R, RIGHT_EDGE, (right(0.63), right(EDGE)),
    ),
    Segment(
        [(774, 584), (805, 607.5), (826, 633), (840, 648), (836, 658), (821, 652.5), (776, 637)],
        RIGHT_EDGE, ((850, 630), (830, 670)), (right(EDGE), right(0)),
    ),
)  # fmt: skip

#: The black faces between the hood and the thin outline of the chin.
FACES = (
    [(543, 370), (503, 437), (490, 483), (463, 503), (440, 480), (413, 454), (450, 414),
     (495, 385)],
    [(711, 370), (751, 437), (764, 483), (791, 503), (814, 480), (841, 454), (804, 414),
     (759, 385)],
)  # fmt: skip


class Mask:
    """A greyscale picture of the size of the section with fast access to its pixels."""

    width, height = SECTION.width(), SECTION.height()

    def __init__(self, data: bytearray | None = None) -> None:
        self.data = data if data is not None else bytearray(self.width * self.height)

    @classmethod
    def of_image(cls, image: QImage) -> "Mask":
        image = image.convertToFormat(QImage.Format.Format_Grayscale8)
        view, stride = memoryview(image.constBits()), image.bytesPerLine()
        rows = (view[y * stride : y * stride + cls.width] for y in range(cls.height))
        return cls(bytearray(b"".join(rows)))

    @classmethod
    def of_polygons(cls, polygons: Sequence[Sequence[Point]], grow: float = 0) -> "Mask":
        """Draw smooth polygons, optionally enlarged by a number of pixels on every side."""
        image = QImage(cls.width, cls.height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.black)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.GlobalColor.white)
        pen = QPen(Qt.GlobalColor.white, grow * 2)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen if grow else Qt.PenStyle.NoPen)
        # One common outline. Separate pieces would leave thin seams between neighbours.
        whole = QPainterPath()
        for polygon in polygons:
            piece = QPainterPath()
            piece.addPolygon(_polygon(polygon))
            piece.closeSubpath()
            whole = whole.united(piece)
        painter.drawPath(whole)
        painter.end()
        return cls.of_image(image)

    def image(self) -> QImage:
        image = QImage(
            bytes(self.data), self.width, self.height, self.width, QImage.Format.Format_Grayscale8
        )
        return image.copy()  # The copy owns its pixels.

    def blurred(self, factor: int) -> "Mask":
        small = self.image().scaled(
            self.width // factor,
            self.height // factor,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        return Mask.of_image(
            small.scaled(
                self.width,
                self.height,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def enlarged(self, radius: int) -> "Mask":
        """Extend bright areas on every side."""
        source = self.image().convertToFormat(QImage.Format.Format_RGB32)
        result = source.copy()
        painter = QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Lighten)
        for step in range(16):
            angle = math.tau * step / 16
            painter.drawImage(
                round(radius * math.cos(angle)), round(radius * math.sin(angle)), source
            )
        painter.end()
        return Mask.of_image(result)

    def mapped(self, function) -> "Mask":
        return Mask(self.data.translate(bytes(_byte(function(value)) for value in range(256))))


def _polygon(points: Sequence[Point]) -> QPolygonF:
    return QPolygonF([QPointF(x - SECTION.x(), y - SECTION.y()) for x, y in points])


def _byte(value: float) -> int:
    return max(0, min(255, round(value)))


def _smooth(value: float, low: float, high: float) -> float:
    x = max(0.0, min(1.0, (value - low) / (high - low)))
    return x * x * (3 - 2 * x)


def _side(point: Point, line: Line) -> float:
    """Distance to a line. The sign tells on which side of it the point is."""
    (ax, ay), (bx, by) = line
    dx, dy = bx - ax, by - ay
    return ((point[0] - ax) * dy - (point[1] - ay) * dx) / math.hypot(dx, dy)


def path_map(segments: Sequence[Segment]) -> Mask:
    """Return the position along the ribbon for every pixel on it and close to it."""
    # Which segment does a pixel belong to? Drawn enlarged first, so that the edge of the
    # ribbon has valid values on both sides, and then exactly.
    index = QImage(SECTION.size(), QImage.Format.Format_ARGB32_Premultiplied)
    index.fill(Qt.GlobalColor.black)
    painter = QPainter(index)
    for grow in (24, 12, 0):
        for number, segment in enumerate(segments, 1):
            color = QColor(number, number, number)
            painter.setBrush(color)
            painter.setPen(QPen(color, grow * 2) if grow else Qt.PenStyle.NoPen)
            painter.drawPolygon(_polygon(segment.outline))
    painter.end()
    owner, result = Mask.of_image(index), Mask()
    for offset, number in enumerate(owner.data):
        if number:
            segment = segments[number - 1]
            y, x = divmod(offset, Mask.width)
            point = (x + 0.5 + SECTION.x(), y + 0.5 + SECTION.y())
            # Towards the inside both distances are positive. At a fold one of them is zero,
            # so neighbouring segments have the same value there.
            inside = _side(_center(segment), segment.start), _side(_center(segment), segment.end)
            before = max(0.0, _side(point, segment.start) * math.copysign(1, inside[0]))
            after = max(0.0, _side(point, segment.end) * math.copysign(1, inside[1]))
            share = before / (before + after) if before + after else 0.0
            first, last = segment.positions
            result.data[offset] = 1 + _byte((first + (last - first) * share) * 254)
    return result


def _center(segment: Segment) -> Point:
    xs, ys = zip(*segment.outline, strict=True)
    return sum(xs) / len(xs), sum(ys) / len(ys)


def create(artwork: QImage) -> dict[str, Mask]:
    section = artwork.copy(SECTION).convertToFormat(QImage.Format.Format_RGBX8888)
    pixels = bytes(section.constBits())
    red, green, blue = pixels[0::4], pixels[1::4], pixels[2::4]
    brightness = Mask(bytearray(map(max, red, green, blue)))

    # The background is pure black, so soft edges are already part of the picture. The mask is
    # a little larger than the figure and never darkens it.
    visible = brightness.mapped(lambda v: 255 * _smooth(v, 3, 12)).blurred(2)
    visible = visible.mapped(lambda v: 255 * _smooth(v, 10, 90))

    over = Mask.of_polygons([segment.outline for segment in OVER])
    over_large = Mask.of_polygons([segment.outline for segment in OVER], grow=5)
    under_large = Mask.of_polygons([segment.outline for segment in UNDER], grow=5)
    # Inside the cloaks a small overlap hides differences between outline and artwork.
    over_inside = Mask.of_polygons([segment.outline for segment in OVER], grow=1)
    under_inside = Mask.of_polygons([segment.outline for segment in UNDER], grow=1)

    between = Mask.of_polygons([BETWEEN])

    figures, ribbon_over, ribbon_under = Mask(), Mask(), Mask()
    for offset, shown in enumerate(visible.data):
        if not shown:
            continue
        if between.data[offset] > 127:
            top = over.data[offset] if under_large.data[offset] else 255
            if not over_large.data[offset]:
                top = 0
            bottom = 255 - top
        else:
            top = over_inside.data[offset]
            bottom = min(255 - top, under_inside.data[offset])
        ribbon_over.data[offset] = shown * top // 255
        ribbon_under.data[offset] = shown * bottom // 255
        figures.data[offset] = shown - ribbon_over.data[offset] - ribbon_under.data[offset]

    # A little larger than the facets. Otherwise their edges would appear before them.
    highlights = Mask(bytearray(green)).enlarged(4).blurred(4)
    highlights = highlights.mapped(lambda v: 255 * _smooth(v, 88, 138)).enlarged(2).blurred(2)
    emergence = Mask()
    for offset, light in enumerate(highlights.data):
        y, x = divmod(offset, Mask.width)
        outwards = abs(x / Mask.width - 0.5) * 2
        # From the hood down to the hem, and the bright facets a little after the dark ones.
        order = 0.42 * y / Mask.height + 0.18 * outwards + 0.40 * light / 255
        emergence.data[offset] = _byte(255 * order)

    faces = Mask.of_polygons(FACES, grow=1)
    silhouette = Mask(bytearray(map(max, visible.data, faces.data)))
    return {
        "figures": figures,
        "ribbon_over": ribbon_over,
        "ribbon_under": ribbon_under,
        "path_over": path_map(OVER),
        "path_under": path_map(UNDER),
        "emergence": emergence,
        "highlights": highlights,
        "faces": faces,
        "silhouette": silhouette,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("artwork", nargs="?", type=Path, default=ROOT / "logo_Hermit.png")
    arguments = parser.parse_args()
    application = QGuiApplication([])  # Needed for QPainter.
    artwork = QImage(str(arguments.artwork))
    if artwork.width() != ARTWORK_SIZE or artwork.height() != ARTWORK_SIZE:
        raise SystemExit("The outlines in this script belong to a different picture.")
    (TARGET / "masks").mkdir(parents=True, exist_ok=True)
    artwork.copy(SECTION).convertToFormat(QImage.Format.Format_RGB888).save(
        str(TARGET / "logo.png")
    )
    for name, mask in create(artwork).items():
        mask.image().save(str(TARGET / "masks" / f"{name}.png"))
    print(f"Written to {TARGET}")
    del application


if __name__ == "__main__":
    main()
