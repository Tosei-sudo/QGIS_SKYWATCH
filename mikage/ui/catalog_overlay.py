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

At the middle of each footprint an icon says the kind of the image's sensor (tsudo 2026-12-25; ui/catalog_icons.py), seen
where the map shows so wide an area that the footprints are a few pixels; a click on it picks its images. 'hidden' hides
the icons too.

Drawn again when the map's CRS changes (「投影法を画像に合わせる」 puts the map
in an image's UTM): rubber bands and labels keep map coordinates.
"""
from __future__ import annotations

import math
from typing import Callable, Optional, Sequence

from qgis.core import Qgis, QgsGeometry, QgsPointXY, QgsRectangle, QgsWkbTypes
from qgis.gui import QgsMapCanvas, QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtGui import QColor

from ..core.catalog.api import IMAGE_SIGN
from ..qgis_io.geometry import WGS84, clicked_place, clip_to_map, from_wgs84, map_point, no_click_text, place_of, rings_geometry
from .catalog_icons import CHOSEN_SCALE, RADIUS, FootprintIcons
from .plan_overlay import LabelItem


def tr(text: str) -> str:
    return QCoreApplication.translate("Mikage", text)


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
    def __init__(self, canvas: QgsMapCanvas, style: str = "fill", grouped: bool = True):
        self.canvas = canvas
        self.all = _band(canvas, "#2563eb", 1, _FILLS["all"], 950)
        self.chosen = _band(canvas, "#f59e0b", 3, _FILLS["chosen"], 952)
        self.reference = _band(canvas, "#dc2626", 2, _FILLS["reference"], 951, Qt.PenStyle.DashLine)
        self.area = _band(canvas, "#16a34a", 2, _FILLS["area"], 949, Qt.PenStyle.DashLine)
        self.icons = FootprintIcons(canvas, grouped)
        self._labels: list = []
        #: The view of the icons (FootprintIcons.view) the labels were put for: those beside a small footprint's icon move with the scale.
        self._labels_view: Optional[tuple] = None
        self._signs: list[str] = []
        self._geometries: list[Optional[QgsGeometry]] = []
        self._reference: Optional[QgsGeometry] = None
        self._chosen: tuple[list, list] = ([], [])
        self._area_rings: Optional[Sequence] = None
        self.style = style if style in STYLES else "fill"
        self._fill()
        self.icons.setVisible(self.style != "hidden")
        canvas.destinationCrsChanged.connect(self._crs_changed)
        canvas.extentsChanged.connect(self._view_changed)
        canvas.rotationChanged.connect(self._view_changed)

    def _view_changed(self, *_args) -> None:
        """The map zoomed or turned: the chosen footprints' labels put by their icons as they are now."""
        try:
            if self._labels and self._labels_view != self.icons.view():
                self._put_labels()
        except RuntimeError:  # (QGIS closing)
            pass

    def _crs_changed(self) -> None:
        """Everything drawn again in the map's new CRS."""
        try:
            chosen = self._chosen
            self.show(self._geometries, self._reference, self._signs)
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
        self.icons.setVisible(self.style != "hidden")
        chosen = self._chosen
        self.show(self._geometries, self._reference, self._signs)
        self.choose(*chosen)
        self.area.update()

    def set_signs(self, signs: Sequence[str]) -> None:
        """The signs of the images' icons (core/catalog/map_icons.py), by row: their kinds known now."""
        self._signs = list(signs)
        self.icons.set_signs(self._signs)

    def set_opened(self, rows: Sequence[int]) -> None:
        """The images opened: their middle stays clear (no icon)."""
        self.icons.set_opened(rows)
        self._put_labels()

    def set_grouped(self, grouped: bool) -> None:
        """「重なったアイコンをまとめる」."""
        self.icons.set_grouped(grouped)
        self._put_labels()

    def show(self, geometries: Sequence[Optional[QgsGeometry]], reference: Optional[QgsGeometry] = None,
             signs: Sequence[str] = ()) -> None:
        """
        Draws the footprints of the list (WGS 84; None for an image without one), their icons (`signs`; a picture when not
        given) and the image compared with.
        """
        self._geometries = list(geometries)
        self._signs = list(signs) or [IMAGE_SIGN] * len(self._geometries)
        self._reference = reference
        drawn = self.style != "hidden"
        self.all.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for g in self._geometries:
            if g is not None and drawn:
                self._put(self.all, g)
        self.reference.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if reference is not None and drawn:
            self._put(self.reference, reference)
        self.icons.show_images(self._geometries if drawn else [], self._signs)
        self.choose([], [])

    def choose(self, indexes: Sequence[int], labels: Sequence[str]) -> None:
        """Marks the chosen footprints with their labels (kept, not drawn, while hidden)."""
        self._chosen = (list(indexes), list(labels))
        self.chosen.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if self.style != "hidden":
            for i in self._chosen[0]:
                g = self._geometry(i)
                if g is not None:
                    self._put(self.chosen, g)
        self.icons.choose(self._chosen[0])
        self._put_labels()

    def _geometry(self, row: int) -> Optional[QgsGeometry]:
        return self._geometries[row] if 0 <= row < len(self._geometries) else None

    def _put_labels(self) -> None:
        """
        The chosen images' ids: just above the footprint's top corner (the image's middle stays clear), in its middle when
        filled; above its icon where that would cover the id, one for the images of an icon (「A ほか 2 件」).
        """
        for item in self._labels:
            self.canvas.scene().removeItem(item)
        self._labels = []
        self._labels_view = self.icons.view()
        if self.style == "hidden":
            return
        crs = self.canvas.mapSettings().destinationCrs()
        beside: dict = {}
        for i, label in zip(*self._chosen):
            g = self._geometry(i)
            if g is None or not label:
                continue
            outline = self.style == "outline"
            c = g.pointOnSurface().asPoint()
            p = _top_vertex(g, crs) if outline else map_point(crs, c.x(), c.y())
            if p is None:
                continue
            icon = self.icons.icon_of(i)
            if icon is not None and not (outline and self._clear_of(p, icon)):
                beside.setdefault(icon, []).append(label)
            else:
                self._labels.append(LabelItem(self.canvas, p, label, "#111111", False, offset_y=-6 if outline else 0))
        for icon, labels in beside.items():
            text = labels[0] if len(labels) == 1 else tr("{id} ほか {n} 件").format(id=labels[0], n=len(labels) - 1)
            # (Higher over a count, at the icon's top right.)
            above = -(RADIUS * CHOSEN_SCALE + (12 if len(icon.rows) > 1 else 8))
            self._labels.append(LabelItem(self.canvas, self.icons.point_of(icon), text, "#111111", False, offset_y=above))

    def _clear_of(self, top: QgsPointXY, icon) -> bool:
        """Whether a footprint's top is out of its icon (chosen), so that the id over it is not covered (on a turned map, beside it)."""
        at, middle = (self.icons.toCanvasCoordinates(p) for p in (top, self.icons.point_of(icon)))
        up = middle.y() - at.y()
        return up >= RADIUS * CHOSEN_SCALE + (6 if len(icon.rows) > 1 else 2) or math.hypot(up, middle.x() - at.x()) >= 5 * RADIUS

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

    def rows_at(self, lon: float, lat: float, tolerance: float) -> list[int]:
        """The images a click picks: all those of the icon there, else the one whose footprint is under it (`at`)."""
        p = map_point(self.canvas.mapSettings().destinationCrs(), lon, lat)
        rows = self.icons.rows_at(p) if p is not None else []
        if rows:
            return rows
        row = self.at(lon, lat, tolerance)
        return [row] if row is not None else []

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
        for item in (self.all, self.chosen, self.reference, self.area, self.icons):
            self.canvas.scene().removeItem(item)
        for signal, slot in ((self.canvas.destinationCrsChanged, self._crs_changed), (self.canvas.extentsChanged, self._view_changed),
                             (self.canvas.rotationChanged, self._view_changed)):
            try:
                signal.disconnect(slot)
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


#: A drag draws a rectangle when both its sides are this long on the screen (px); less is a click of a hand not quite still.
BOX_SIDE = 8


class DrawTool(QgsMapTool):
    """
    Draws a polygon on the map: a click adds a corner, a double click or a
    right click closes it (three corners at least), Esc gives up. `drawn` is
    told its corners (WGS 84, longitude / latitude).

    With no corner clicked yet, a drag draws a rectangle (tsudo, 2026-12-28:
    whoever dragged got one corner and no area): upright on the screen (on a
    turned map too), done when the button is let go; Esc or a right click
    meanwhile drops it.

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
        #: Where the left button went down with no corner yet (map coordinates: the map may zoom meanwhile).
        self._from: Optional[QgsPointXY] = None
        #: The button still held after a rectangle was dropped: letting it go is no click.
        self._dropped = False
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _show(self, moving: Optional[QgsPointXY] = None) -> None:
        self._show_shape(self.points + ([moving] if moving is not None else []))

    def _show_shape(self, shape: list) -> None:
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        for i, p in enumerate(shape):
            self.band.addPoint(p, i == len(shape) - 1)
        self.corners.reset(QgsWkbTypes.GeometryType.PointGeometry)
        for i, p in enumerate(self.points):
            self.corners.addPoint(p, i == len(self.points) - 1)

    def _box_to(self, pos) -> list[QgsPointXY]:
        """The rectangle of a drag from where the button went down to `pos` (its corners on the map); [] while there is none."""
        if self._from is None:
            return []
        to_map = self.canvas().getCoordinateTransform()
        start = to_map.transform(self._from)
        x0, y0, x1, y1 = round(start.x()), round(start.y()), pos.x(), pos.y()
        if min(abs(x1 - x0), abs(y1 - y0)) < BOX_SIDE:
            return []
        return [to_map.toMapCoordinates(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]

    def _drop_box(self) -> None:
        """Gives up the rectangle being dragged, if any."""
        self._dropped = self._from is not None
        self._from = None

    def canvasPressEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if event.button() == Qt.MouseButton.LeftButton:
            self._dropped = False
            self._from = None if self.points else QgsPointXY(event.mapPoint())

    def canvasMoveEvent(self, event) -> None:  # noqa: N802
        if self.points:
            self._show(event.mapPoint())
        elif self._from is not None:
            if not event.buttons() & Qt.MouseButton.LeftButton:
                self._from = None  # (let go where the map was not told)
            self._show_shape(self._box_to(event.pos()))

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            box = self._box_to(event.pos())
            dropped, self._from, self._dropped = self._dropped, None, False
            if box:
                self._finish_box(box)
                return
            if dropped:
                return
        if self._closing:
            # The release ending a double click: the polygon closed (not a corner of a next one).
            self._closing = False
            self.finish()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._drop_box()
            self.finish()
        elif event.button() == Qt.MouseButton.LeftButton:
            if clicked_place(self.canvas(), event.mapPoint()) is None:
                # Off the earth the map shows, or a map with nothing on it yet: said at once (the polygon closed with it
                # was dropped without a word).
                self._say(no_click_text(self.canvas()))
                return
            self.points.append(QgsPointXY(event.mapPoint()))
            self._show()

    def canvasDoubleClickEvent(self, event) -> None:  # noqa: N802
        # The double click's first click already added the last corner; closed on its release.
        self._closing = True

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.points = []
            self._drop_box()
            self._show()

    def _say(self, text: str) -> None:
        """In QGIS's message bar (QGIS shows what its map tool emits)."""
        self.messageEmitted.emit(text, Qgis.MessageLevel.Info)

    def _finish_box(self, box: list) -> None:
        self._show()
        corners = [clicked_place(self.canvas(), p) for p in box]
        if any(p is None for p in corners):
            self._say(no_click_text(self.canvas()))
            return
        self._drawn([[p.x(), p.y()] for p in corners])

    def finish(self) -> None:
        unique = [p for i, p in enumerate(self.points) if i == 0 or p != self.points[i - 1]]
        self.points = []
        self._show()
        if len(unique) < 3:
            if unique:
                self._say(tr("範囲は 3 点以上で確定（クリックで頂点を 1 つずつ追加。ドラッグなら四角）"))
            return
        crs = self.canvas().mapSettings().destinationCrs()
        corners = [place_of(crs, p) for p in unique]
        if any(p is None for p in corners):
            return
        self._drawn([[p.x(), p.y()] for p in corners])

    def deactivate(self) -> None:
        self.points = []
        self._closing = self._dropped = False
        self._from = None
        self._show()
        super().deactivate()

    def remove(self) -> None:
        self.canvas().scene().removeItem(self.band)
        self.canvas().scene().removeItem(self.corners)
