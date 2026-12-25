"""
The icons at the middle of the listed images' footprints on the map (tsudo 2026-12-25: 「枠だけじゃなくその中心にアイコンが
ほしい」), the same size at every scale: a footprint is a few pixels when the map shows a wide area. The sign says the kind
of the image's sensor (光学・SAR・IR; a picture: not known), icons overlapping are one with how many they are
(「重なったアイコンをまとめる」; one of several kinds: a picture), the chosen images' are orange as their footprints.

Not drawn, so that the middle of an image looked at stays clear:
- an image opened (or recorded without its file), and the images of the same place (the middle of each in the other's
  footprint) while the one opened is seen as more than a small mark;
- a footprint filling the map.

A map canvas item, as the footprints (ui/catalog_overlay.py, which owns it): nothing is added to the project.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from qgis.core import QgsGeometry, QgsPointXY
from qgis.gui import QgsMapCanvas, QgsMapCanvasItem
from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPolygonF

from ..core.catalog.api import IMAGE_SIGN, OPTICAL_SIGN, RADAR_SIGN, THERMAL_SIGN, IconPlace, common_sign, icon_places
from ..qgis_io.geometry import clip_to_map, from_wgs84

#: An icon's radius (pixels), and how much larger a chosen image's is.
RADIUS = 11.0
CHOSEN_SCALE = 1.25
#: Icons closer than this (pixels) are put together.
NEAR = 24.0
#: A footprint this much of the map's width or height (「範囲へ移動」 leaves 1 / 1.2 of it) has no icon.
FILLS = 0.8
#: An opened image smaller than this on the screen (pixels) hides no other image's icon.
SEEN = 72.0

BLUE, ORANGE, COUNT = "#2563eb", "#f59e0b", "#1e3a8a"


@dataclass
class _Place:
    """A footprint on the map (in its CRS): its middle, its corners and its shape."""
    x: float
    y: float
    corners: list
    size: float
    shape: QgsGeometry


def _place(geometry: Optional[QgsGeometry], crs) -> Optional[_Place]:
    """A footprint (WGS 84) as the map has it; None without one, or where the map cannot show it."""
    shown = clip_to_map(geometry, crs)
    if shown is None:
        return None
    shown = QgsGeometry(shown)
    try:
        shown.transform(from_wgs84(crs))
    except Exception:  # noqa: BLE001 (a place the CRS cannot show)
        return None
    middle = shown.centroid()
    if middle.isNull() or not shown.contains(middle):
        # A bent strip's, or that of several scenes: a place in it.
        middle = shown.pointOnSurface()
    if middle.isNull():
        return None
    p, box = middle.asPoint(), shown.boundingBox()
    if not all(math.isfinite(v) for v in (p.x(), p.y(), box.width(), box.height())):
        return None
    return _Place(p.x(), p.y(), [(v.x(), v.y()) for v in shown.vertices()], max(box.width(), box.height()), shown)


class FootprintIcons(QgsMapCanvasItem):
    def __init__(self, canvas: QgsMapCanvas, grouped: bool = True):
        super().__init__(canvas)
        self.canvas_ = canvas
        self.grouped = grouped
        self._places: list[Optional[_Place]] = []
        self._signs: list[str] = []
        self._chosen: set[int] = set()
        self._opened: set[int] = set()
        #: The icons as worked out for a view (`view`), and the icon of each row.
        self._kept: tuple = (None, [], {})
        self._version = 0
        self._pictures: dict[tuple, QImage] = {}
        # Over the footprints (949–954), under the observation records (1100) and the words (2000).
        self.setZValue(1000)

    # ---- what is shown -----------------------------------------------------------------------------

    def show_images(self, geometries: Sequence[Optional[QgsGeometry]], signs: Sequence[str]) -> None:
        """The images' footprints (WGS 84; None for an image without one), by row, and the signs of their kinds."""
        crs = self.canvas_.mapSettings().destinationCrs()
        self._places = [_place(g, crs) for g in geometries]
        self._signs = list(signs)
        self._changed()

    def set_signs(self, signs: Sequence[str]) -> None:
        self._signs = list(signs)
        self.update()

    def set_opened(self, rows: Iterable[int]) -> None:
        """The images opened (their rows): without an icon."""
        rows = set(rows)
        if rows != self._opened:
            self._opened = rows
            self._changed()

    def set_grouped(self, grouped: bool) -> None:
        """Whether the icons overlapping are put together."""
        self.grouped = grouped
        self._changed()

    def choose(self, rows: Iterable[int]) -> None:
        self._chosen = set(rows)
        self.update()

    def _changed(self) -> None:
        self._version += 1
        self.updatePosition()
        self.update()

    # ---- the icons of a view -----------------------------------------------------------------------

    def view(self) -> tuple:
        """What the icons depend on: the images, the map's scale, turn and size (moving the map changes none)."""
        size = self.canvas_.size()
        return (self._version, self.canvas_.mapUnitsPerPixel(), self.canvas_.rotation(), size.width(), size.height())

    def icons(self) -> list[IconPlace]:
        """The icons of the view, the first rows' (the newest images') first; x and y in pixels of the map's scale."""
        view = self.view()
        if self._kept[0] != view:
            icons = self._icons_of(view[1])
            self._kept = (view, icons, {row: icon for icon in icons for row in icon.rows})
        return self._kept[1]

    def icon_of(self, row: int) -> Optional[IconPlace]:
        """The icon an image is in; None when it has none in this view."""
        self.icons()
        return self._kept[2].get(row)

    def sign_of(self, icon: IconPlace) -> str:
        return common_sign([self._signs[r] if r < len(self._signs) else IMAGE_SIGN for r in icon.rows])

    def _icons_of(self, unit: float) -> list[IconPlace]:
        if not unit > 0:
            return []
        opened = [p for p in (self._places[r] for r in self._opened if r < len(self._places))
                  if p is not None and p.size / unit >= SEEN]
        points = [(row, p.x / unit, p.y / unit) for row, p in enumerate(self._places)
                  if p is not None and row not in self._opened and not self._fills(p, unit)
                  and not any(_same_place(p, o) for o in opened)]
        return icon_places(points, NEAR if self.grouped else 0)

    def _fills(self, place: _Place, unit: float) -> bool:
        """Whether a footprint fills the map (FILLS of its width or height), as the map is turned."""
        width, height = self.canvas_.width() * FILLS, self.canvas_.height() * FILLS
        if place.size / unit * math.sqrt(2) < min(width, height):
            return False
        turn = math.radians(self.canvas_.rotation())
        c, s = math.cos(turn), math.sin(turn)
        across = [x * c + y * s for x, y in place.corners]
        along = [y * c - x * s for x, y in place.corners]
        return (max(across) - min(across)) / unit >= width or (max(along) - min(along)) / unit >= height

    def point_of(self, icon: IconPlace) -> QgsPointXY:
        """Where an icon is, in the map's CRS."""
        unit = self.view()[1]
        return QgsPointXY(icon.x * unit, icon.y * unit)

    def is_chosen(self, icon: IconPlace) -> bool:
        return not self._chosen.isdisjoint(icon.rows)

    def rows_at(self, point: QgsPointXY) -> list[int]:
        """The images of the icon at a place of the map (its CRS): the nearest icon there; [] for none."""
        if not self.isVisible():
            return []
        icons, unit = self.icons(), self.view()[1]
        best, best_d = None, math.inf
        for icon in icons:
            d = math.hypot(icon.x - point.x() / unit, icon.y - point.y() / unit)
            if d < best_d and d <= RADIUS * (CHOSEN_SCALE if self.is_chosen(icon) else 1):
                best, best_d = icon, d
        return list(best.rows) if best is not None else []

    # ---- the canvas item ---------------------------------------------------------------------------

    def updatePosition(self) -> None:  # noqa: N802 (QGIS's name)
        self.setPos(0, 0)
        self.prepareGeometryChange()

    def boundingRect(self) -> QRectF:  # noqa: N802
        size = self.canvas_.size()
        return QRectF(0, 0, size.width(), size.height())

    def paint(self, painter, option=None, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        seen = self.boundingRect().adjusted(-NEAR, -NEAR, NEAR, NEAR)
        ratio = painter.device().devicePixelRatioF() if painter.device() is not None else 1.0
        shown = [(self.toCanvasCoordinates(self.point_of(icon)), icon) for icon in self.icons()]
        # The newest over the older ones, the chosen over all.
        shown = [(at, icon, self.is_chosen(icon)) for at, icon in reversed(shown) if seen.contains(at)]
        shown.sort(key=lambda s: s[2])
        for at, icon, chosen in shown:
            picture = self._picture(self.sign_of(icon), chosen, ratio)
            half = picture.width() / ratio / 2
            painter.drawImage(QPointF(at.x() - half, at.y() - half), picture)
        for at, icon, chosen in shown:
            if len(icon.rows) > 1:
                _draw_count(painter, at, len(icon.rows), CHOSEN_SCALE if chosen else 1.0)

    def _picture(self, sign: str, chosen: bool, ratio: float) -> QImage:
        """An icon drawn once for all the images of its sign."""
        key = (sign, chosen, ratio)
        if key not in self._pictures:
            side = math.ceil((RADIUS + 3) * 2 * CHOSEN_SCALE)
            image = QImage(math.ceil(side * ratio), math.ceil(side * ratio), QImage.Format.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(ratio)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.translate(image.width() / ratio / 2, image.height() / ratio / 2)
                draw_icon(painter, sign, chosen)
            finally:
                painter.end()
            self._pictures[key] = image
        return self._pictures[key]


def _same_place(place: _Place, other: _Place) -> bool:
    """Whether two images are of the same place: the middle of each in the other's footprint."""
    return (other.shape.contains(QgsPointXY(place.x, place.y)) and place.shape.contains(QgsPointXY(other.x, other.y)))


def draw_icon(painter: QPainter, sign: str, chosen: bool = False) -> None:
    """An icon around (0, 0): its sign in a ring on white (the chosen: white on orange), with a white halo."""
    painter.save()
    if chosen:
        painter.scale(CHOSEN_SCALE, CHOSEN_SCALE)
    color, white = QColor(ORANGE if chosen else BLUE), QColor("white")
    ring = QRectF(-RADIUS, -RADIUS, 2 * RADIUS, 2 * RADIUS)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 230), 4))
    painter.drawEllipse(ring)
    painter.setPen(QPen(color, 1.6))
    painter.setBrush(color if chosen else white)
    painter.drawEllipse(ring)
    _draw_sign(painter, sign, white if chosen else color)
    painter.restore()


def _draw_sign(painter: QPainter, sign: str, color: QColor) -> None:
    painter.setPen(QPen(color, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if sign == OPTICAL_SIGN:
        # A camera.
        painter.drawRoundedRect(QRectF(-6.5, -3.8, 13, 9), 1.8, 1.8)
        painter.drawLine(QPointF(-2.6, -5.6), QPointF(2.6, -5.6))
        painter.drawEllipse(QPointF(0, 0.7), 2.5, 2.5)
    elif sign == RADAR_SIGN:
        # Waves from an antenna.
        for r in (5.0, 9.0):
            painter.drawArc(QRectF(-4.6 - r, 4.6 - r, 2 * r, 2 * r), 0, 90 * 16)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(-4.6, 4.6), 1.3, 1.3)
    elif sign == THERMAL_SIGN:
        # A thermometer.
        painter.drawRoundedRect(QRectF(-1.9, -6.8, 3.8, 9.5), 1.9, 1.9)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(0, 4), 2.9, 2.9)
    else:
        # A picture.
        painter.drawRoundedRect(QRectF(-6.5, -5, 13, 10), 1.5, 1.5)
        painter.drawPolyline(QPolygonF([QPointF(-6, 4), QPointF(-2, -0.5), QPointF(1, 2.5), QPointF(3, 0.5), QPointF(6, 3.5)]))


def _draw_count(painter: QPainter, at: QPointF, count: int, scale: float) -> None:
    """How many images an icon stands for, at its top right."""
    font = QFont(painter.font())
    font.setPixelSize(10)
    font.setBold(True)
    text = str(count)
    width = max(14.0, QFontMetricsF(font).horizontalAdvance(text) + 7)
    box = QRectF(at.x() + 5 * scale, at.y() - 9 * scale - 7, width, 14)
    painter.setPen(QPen(QColor("white"), 1.2))
    painter.setBrush(QColor(COUNT))
    painter.drawRoundedRect(box, 7, 7)
    painter.setFont(font)
    painter.setPen(QColor("white"))
    painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
