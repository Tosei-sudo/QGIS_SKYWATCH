"""
What the image catalog draws on the map while its dock is open, as the
viewer's footprint layer: the listed images' footprints (blue), the chosen
ones (orange, with their id), the area drawn for the search (green,
dashed) and, for 「類似画像の検索」, the image compared
with (red, dashed). Rubber bands only: nothing is added to the project. A
map tool picks footprints by a click (Ctrl / Shift: adds); another draws
the area.

Styles (「フットプリント」, tsudo 2026-11-09: filled footprints over an opened
image made it hard to see): 'fill' as above, 'outline' (no fill, the ids at
the footprints' top so the image's middle stays clear), 'hidden' (no
footprints; picking by a click still works, the area drawn stays as a
frame).

Drawn again when the map's CRS changes (「投影法を画像に合わせる」 puts the map
in an image's UTM): rubber bands and labels keep map coordinates.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle, QgsWkbTypes
from qgis.gui import QgsMapCanvas, QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

from ..qgis_io.geometry import WGS84, clip_to_map, from_wgs84, map_point, place_of, rings_geometry
from .plan_overlay import LabelItem


def _band(canvas: QgsMapCanvas, stroke: str, width: int, fill: QColor, z: float, dash=None) -> QgsRubberBand:
    band = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
    band.setStrokeColor(QColor(stroke))
    band.setWidth(width)
    band.setFillColor(fill)
    if dash is not None:
        band.setLineStyle(dash)
    band.setZValue(z)
    return band


#: The fills of the bands for the style 'fill' (the others have none).
_FILLS = {"all": QColor(37, 99, 235, 10), "chosen": QColor(245, 158, 11, 46), "reference": QColor(0, 0, 0, 0), "area": QColor(22, 163, 74, 20)}
_NO_FILL = QColor(0, 0, 0, 0)
#: The styles, in the order the dock offers them.
STYLES = ("fill", "outline", "hidden")


class FootprintOverlay:
    def __init__(self, canvas: QgsMapCanvas, style: str = "fill"):
        self.canvas = canvas
        self.all = _band(canvas, "#2563eb", 1, _FILLS["all"], 950)
        self.chosen = _band(canvas, "#f59e0b", 3, _FILLS["chosen"], 952)
        self.reference = _band(canvas, "#dc2626", 2, _FILLS["reference"], 951, Qt.PenStyle.DashLine)
        self.area = _band(canvas, "#16a34a", 2, _FILLS["area"], 949, Qt.PenStyle.DashLine)
        self._labels: list = []
        self._geometries: list[Optional[QgsGeometry]] = []
        self._reference: Optional[QgsGeometry] = None
        self._chosen: tuple[list, list] = ([], [])
        self._area_rings: Optional[Sequence] = None
        self.style = style if style in STYLES else "fill"
        self._fill()
        canvas.destinationCrsChanged.connect(self._crs_changed)

    def _crs_changed(self) -> None:
        """Everything drawn again in the map's new CRS."""
        try:
            chosen = self._chosen
            self.show(self._geometries, self._reference)
            self.choose(*chosen)
            self.show_area(self._area_rings)
        except RuntimeError:
            pass

    def _put(self, band: QgsRubberBand, g: QgsGeometry) -> None:
        """A footprint (WGS84) on a band: what the map can show of it (QGIS puts a place a UTM map cannot show at inf)."""
        g = clip_to_map(g, self.canvas.mapSettings().destinationCrs())
        if g is not None:
            band.addGeometry(g, WGS84)

    def _fill(self) -> None:
        for name in ("all", "chosen", "reference", "area"):
            getattr(self, name).setFillColor(_FILLS[name] if self.style == "fill" else _NO_FILL)

    def set_style(self, style: str) -> None:
        """'fill', 'outline' or 'hidden' (see the module's note): everything drawn again."""
        style = style if style in STYLES else "fill"
        if style == self.style:
            return
        self.style = style
        self._fill()
        chosen = self._chosen
        self.show(self._geometries, self._reference)
        self.choose(*chosen)
        self.area.update()

    def show(self, geometries: Sequence[Optional[QgsGeometry]], reference: Optional[QgsGeometry] = None) -> None:
        """Draws the footprints of the list (WGS 84; None for an image without one) and the image compared with."""
        self._geometries = list(geometries)
        self._reference = reference
        drawn = self.style != "hidden"
        self.all.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for g in self._geometries:
            if g is not None and drawn:
                self._put(self.all, g)
        self.reference.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if reference is not None and drawn:
            self._put(self.reference, reference)
        self.choose([], [])

    def choose(self, indexes: Sequence[int], labels: Sequence[str]) -> None:
        """Marks the chosen footprints with their labels (kept, not drawn, while hidden)."""
        self._chosen = (list(indexes), list(labels))
        self.chosen.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for item in self._labels:
            self.canvas.scene().removeItem(item)
        self._labels = []
        if self.style == "hidden":
            return
        crs = self.canvas.mapSettings().destinationCrs()
        for i, label in zip(indexes, labels):
            g = self._geometries[i] if 0 <= i < len(self._geometries) else None
            if g is None:
                continue
            self._put(self.chosen, g)
            if not label:
                continue
            if self.style == "outline":
                # Just above the footprint's top corner: the image's middle stays clear.
                p = _top_vertex(g, crs)
                if p is not None:
                    self._labels.append(LabelItem(self.canvas, p, label, "#111111", False, offset_y=-6))
            else:
                c = g.pointOnSurface().asPoint()
                p = map_point(crs, c.x(), c.y())
                if p is not None:
                    self._labels.append(LabelItem(self.canvas, p, label, "#111111", False))

    @property
    def labels(self) -> list:
        """The label items of the chosen footprints."""
        return list(self._labels)

    def extent(self, indexes: Sequence[int]) -> Optional[QgsRectangle]:
        """The WGS 84 extent of some footprints."""
        box: Optional[QgsRectangle] = None
        for i in indexes:
            g = self._geometries[i] if 0 <= i < len(self._geometries) else None
            if g is None:
                continue
            if box is None:
                box = QgsRectangle(g.boundingBox())
            else:
                box.combineExtentWith(g.boundingBox())
        return box

    def at(self, lon: float, lat: float, tolerance: float) -> Optional[int]:
        """The footprint under a point (the smallest when they overlap); None for none."""
        point = QgsGeometry.fromPointXY(QgsPointXY(lon, lat)).buffer(tolerance, 4)
        hits = [(g.area(), i) for i, g in enumerate(self._geometries) if g is not None and g.intersects(point)]
        return min(hits)[1] if hits else None

    def show_area(self, rings: Optional[Sequence]) -> None:
        """The area drawn for the search (its rings; green, dashed); None hides it."""
        self._area_rings = rings
        self.area.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if rings:
            self._put(self.area, rings_geometry(rings))

    def clear(self) -> None:
        self.show([])

    def remove(self) -> None:
        self.clear()
        for band in (self.all, self.chosen, self.reference, self.area):
            self.canvas.scene().removeItem(band)
        try:
            self.canvas.destinationCrsChanged.disconnect(self._crs_changed)
        except (TypeError, RuntimeError):
            pass


def _top_vertex(g: QgsGeometry, crs) -> Optional[QgsPointXY]:
    """
    The footprint's top on the map (in the canvas's CRS): its highest corner,
    or the middle of a level top edge; None where the map cannot show it.
    """
    middle = g.pointOnSurface().asPoint()
    if map_point(crs, middle.x(), middle.y()) is None:
        return None
    shown = QgsGeometry(g)
    try:
        shown.transform(from_wgs84(crs))
    except Exception:  # noqa: BLE001 (a place the CRS cannot show: its middle as before)
        return map_point(crs, middle.x(), middle.y())
    points = [(v.x(), v.y()) for v in shown.vertices()]
    if not points:
        return map_point(crs, middle.x(), middle.y())
    box = shown.boundingBox()
    top = max(y for _x, y in points)
    level = [x for x, y in points if top - y <= box.height() * 1e-6]
    return QgsPointXY((min(level) + max(level)) / 2, top)


class FootprintTool(QgsMapTool):
    """A click picks the footprint under it; Ctrl or Shift adds it to the ones chosen."""

    def __init__(self, canvas: QgsMapCanvas, picked: Callable[[float, float, float, bool], None]):
        super().__init__(canvas)
        self._picked = picked
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        canvas = self.canvas()
        crs = canvas.mapSettings().destinationCrs()
        p = place_of(crs, event.mapPoint())
        # Three pixels around the click, in degrees.
        q = place_of(crs, QgsPointXY(event.mapPoint().x() + 3 * canvas.mapUnitsPerPixel(), event.mapPoint().y()))
        if p is None or q is None:
            return
        add = bool(event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        self._picked(p.x(), p.y(), abs(q.x() - p.x()) or 1e-6, add)


class DrawTool(QgsMapTool):
    """
    Draws a polygon on the map: a click adds a corner, a double click or a
    right click closes it (three corners at least), Esc gives up. `drawn` is
    told its corners (WGS 84, longitude / latitude).

    The polygon is shown while it is drawn (tsudo, 2026-11-19: it only
    appeared on the double click): the corners clicked as dots and the shape
    up to the mouse. QgsRubberBand.reset hides an empty band and addPoint only
    shows it again when told to update, so the last point added does.

    A double click closes it on its last release (Qt: press, release, double
    click, release): closed on the double click itself, the dock gave the map
    back to the tool before (the pan tool), which took that release for a
    click and moved the map's centre there.
    """

    def __init__(self, canvas: QgsMapCanvas, drawn: Callable[[list], None]):
        super().__init__(canvas)
        self._drawn = drawn
        self.points: list[QgsPointXY] = []
        self.band = _band(canvas, "#16a34a", 2, QColor(22, 163, 74, 30), 953, Qt.PenStyle.DashLine)
        self.corners = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PointGeometry)
        self.corners.setIcon(QgsRubberBand.IconType.ICON_CIRCLE)
        self.corners.setIconSize(7)
        self.corners.setColor(QColor("#16a34a"))
        self.corners.setFillColor(QColor("#ffffff"))
        self.corners.setWidth(2)
        self.corners.setZValue(954)
        #: A double click is under way: its release closes the polygon (its last corner was added by its first click).
        self._closing = False
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _show(self, moving: Optional[QgsPointXY] = None) -> None:
        shape = self.points + ([moving] if moving is not None else [])
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for i, p in enumerate(shape):
            self.band.addPoint(p, i == len(shape) - 1)
        self.corners.reset(QgsWkbTypes.GeometryType.PointGeometry)
        for i, p in enumerate(self.points):
            self.corners.addPoint(p, i == len(self.points) - 1)

    def canvasMoveEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if self.points:
            self._show(event.mapPoint())

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802
        if self._closing:
            # The release ending a double click: the polygon closed (not a corner of a next one).
            self._closing = False
            self.finish()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.finish()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.points.append(QgsPointXY(event.mapPoint()))
            self._show()

    def canvasDoubleClickEvent(self, event) -> None:  # noqa: N802
        # The double click's first click already added the last corner; closed on its release.
        self._closing = True

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.points = []
            self._show()

    def finish(self) -> None:
        unique = [p for i, p in enumerate(self.points) if i == 0 or p != self.points[i - 1]]
        self.points = []
        self._show()
        if len(unique) < 3:
            return
        crs = self.canvas().mapSettings().destinationCrs()
        corners = [place_of(crs, p) for p in unique]
        if any(p is None for p in corners):
            return
        self._drawn([[p.x(), p.y()] for p in corners])

    def deactivate(self) -> None:
        self.points = []
        self._closing = False
        self._show()
        super().deactivate()

    def remove(self) -> None:
        self.canvas().scene().removeItem(self.band)
        self.canvas().scene().removeItem(self.corners)
