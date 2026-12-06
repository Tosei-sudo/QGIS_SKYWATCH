"""
「3D マップで見る」 in QGIS (core/building_scene.py reads the buildings): a
memory layer 「建物の立体（3D）」 of their faces (MultiPolygonZ, WGS 84, the
height above each building's foot) drawn only in 3D (nothing on the 2D map),
each kind its colour, and QGIS's own 3D map view opened on the map.

QGIS 3.34 gives Python no 3D map canvas (Qgs3DMapCanvas came to PyQGIS in
3.36) and QgisInterface no way to open one, so the view is opened by its
menu action 「新規 3D マップビュー」 (mActionNew3DMapCanvas; checked on 3.34.4:
no name asked, the 2D map's layers and extent taken, the camera straight
down) and tilted with its navigation buttons (mTiltDownButton) to look
across. QGIS draws 3D views only in a projected CRS, so a map in degrees is
put in the UTM zone of its middle first (and said so).
"""
from __future__ import annotations

from typing import Optional, Sequence

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsFeature, QgsField, QgsGeometry, QgsLineString, QgsMultiPolygon, QgsNullSymbolRenderer,
    QgsPoint, QgsPolygon, QgsProject, QgsVectorLayer,
)
from qgis.PyQt.QtCore import QTimer, QVariant
from qgis.PyQt.QtGui import QColor
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QAction, QApplication, QDockWidget, QToolButton, QWidget

from ..core import building_scene as scene_core
from .map_view_io import utm_crs

#: The layer's name and the property that finds it again.
LAYER_NAME = "建物の立体（3D）"
MARK = "mikage/buildingScene"
#: QGIS's action 「新規 3D マップビュー」 and the 3D view's tilt button (3.34).
NEW_3D_ACTION = "mActionNew3DMapCanvas"
TILT_DOWN = "mTiltDownButton"
ZOOM_IN = "mZoomInButton"
#: Presses of 「下に傾ける」 after the view opens (a degree each: from straight down to looking across at 45°) and of
#: 「拡大」 (nearer to the buildings), and the wait (ms) for the view.
TILTS = 45
ZOOMS = 2
TILT_WAIT = 600
#: The kinds' colours (the 「立体」 tab's light colours).
COLORS = {
    scene_core.ROOF: "#b5563f", scene_core.WALL: "#e6e1d6", scene_core.FLOOR: "#a9a59c", scene_core.WINDOW: "#7fa9cc",
    scene_core.DOOR: "#7a5a3e", scene_core.OPEN: "#23262a", scene_core.OTHER: "#a19d95",
}
FIELDS = (("BUILDING_ID", QVariant.String), ("NAME", QVariant.String), ("KIND", QVariant.String), ("LOD", QVariant.Int),
          ("SOURCE", QVariant.String))


def three_d_ready() -> bool:
    """QGIS's 3D library is there (a build without it has no 3D view)."""
    try:
        from qgis import _3d  # noqa: F401
    except ImportError:
        return False
    return True


def find_layer(project: Optional[QgsProject] = None) -> Optional[QgsVectorLayer]:
    project = project or QgsProject.instance()
    return next((lay for lay in project.mapLayers().values() if lay.customProperty(MARK)), None)


def _polygon(rings: Sequence) -> Optional[QgsPolygon]:
    out = QgsPolygon()
    for k, ring in enumerate(rings):
        pts = [(float(x), float(y), float(z)) for x, y, z in ring]
        if len(pts) < 3:
            if k == 0:
                return None
            continue
        line = QgsLineString([QgsPoint(*p) for p in pts + [pts[0]]])
        if k == 0:
            out.setExteriorRing(line)
        else:
            out.addInteriorRing(line)
    return out


def feature_of(piece: scene_core.Piece, layer: QgsVectorLayer) -> Optional[QgsFeature]:
    multi = QgsMultiPolygon()
    for rings in piece.polygons:
        p = _polygon(rings)
        if p is not None:
            multi.addGeometry(p)
    if multi.isEmpty():
        return None
    f = QgsFeature(layer.fields())
    f.setGeometry(QgsGeometry(multi))
    f.setAttributes([piece.building, piece.name, piece.kind, int(piece.lod), piece.source])
    return f


def renderer_3d():
    """A rule per kind: the faces as they are (no extrusion), on the 3D view's ground (relative), both sides, with edges."""
    from qgis._3d import QgsPhongMaterialSettings, QgsPolygon3DSymbol, QgsRuleBased3DRenderer

    root = QgsRuleBased3DRenderer.Rule(None)
    for kind in scene_core.KINDS:
        symbol = QgsPolygon3DSymbol()
        symbol.setAltitudeClamping(Qgis.AltitudeClamping.Relative)
        symbol.setAltitudeBinding(Qgis.AltitudeBinding.Centroid)
        symbol.setExtrusionHeight(0.0)
        symbol.setAddBackFaces(True)
        symbol.setEdgesEnabled(True)
        symbol.setEdgeColor(QColor(45, 45, 45))
        symbol.setEdgeWidth(1.0)
        color = QColor(COLORS.get(kind, "#cccccc"))
        material = QgsPhongMaterialSettings()
        material.setDiffuse(color)
        material.setAmbient(color.darker(170))
        material.setSpecular(QColor(20, 20, 20))
        symbol.setMaterialSettings(material)
        root.appendChild(QgsRuleBased3DRenderer.Rule(symbol, f"\"KIND\" = '{kind}'", kind))
    return QgsRuleBased3DRenderer(root)


def show_pieces(pieces: Sequence[scene_core.Piece], project: Optional[QgsProject] = None) -> QgsVectorLayer:
    """
    The layer 「建物の立体（3D）」 holding these pieces (made the first time,
    its features replaced after). Never taken out and put in again: QGIS
    3.34 crashed when a layer was removed and one added in the same turn
    while a 3D view was open (Qgs3DMapSettings::setLayers on the gone one).
    """
    project = project or QgsProject.instance()
    layer = find_layer(project)
    if layer is None:
        layer = QgsVectorLayer("MultiPolygonZ?crs=EPSG:4326", LAYER_NAME, "memory")
        layer.dataProvider().addAttributes([QgsField(name, kind) for name, kind in FIELDS])
        layer.updateFields()
        layer.setCustomProperty(MARK, True)
        layer.setRenderer(QgsNullSymbolRenderer())
        layer.setRenderer3D(renderer_3d())
        project.addMapLayer(layer)
    else:
        layer.dataProvider().truncate()
    features = [f for f in (feature_of(p, layer) for p in pieces) if f is not None]
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    layer.triggerRepaint()
    # A 3D view open already keeps what it drew until told (QGIS 3.34 does not redraw for a memory layer's new features).
    layer.trigger3DUpdate()
    return layer


def box_of(layer: QgsVectorLayer) -> Optional[tuple]:
    """The layer's faces' box (west, south, east, north; WGS 84), None when empty."""
    e = layer.extent()
    if e.isNull() or e.isEmpty() and layer.featureCount() == 0:
        return None
    return e.xMinimum(), e.yMinimum(), e.xMaximum(), e.yMaximum()


def make_projected(canvas, project: Optional[QgsProject], lon: float, lat: float) -> str:
    """A map in degrees put in the UTM zone of (lon, lat) (QGIS draws 3D views only in a projected CRS): what was done, "" when nothing."""
    project = project or QgsProject.instance()
    crs = canvas.mapSettings().destinationCrs()
    if crs.isValid() and not crs.isGeographic():
        return ""
    utm: QgsCoordinateReferenceSystem = utm_crs(lon, lat)
    # The canvas keeps what it shows through a change of CRS (as 「投影法を画像に合わせる」 does it).
    project.setCrs(utm)
    if canvas.mapSettings().destinationCrs() != utm:
        canvas.setDestinationCrs(utm)
    canvas.refresh()
    return f"3D マップのため地図の投影法を {utm.authid()}（{utm.description()}）に変更"


def three_d_views() -> list[QWidget]:
    """QGIS's 3D map views open now (their navigation widgets)."""
    return [w for w in QApplication.allWidgets() if w.metaObject().className() == "Qgs3DNavigationWidget"]


#: The 3D views opened here (their navigation widgets) and the box (WGS 84) of the layer's faces when each was opened.
_opened: list[tuple[QWidget, tuple]] = []


def _alive(widget: QWidget) -> bool:
    try:
        return not sip.isdeleted(widget) and widget in three_d_views()
    except RuntimeError:
        return False


def _holder(widget: QWidget, main_window) -> Optional[QWidget]:
    """What to close to close a 3D view: its dock, else its own window (never QGIS's main window)."""
    w = widget.parentWidget()
    while w is not None:
        if isinstance(w, QDockWidget):
            return w
        w = w.parentWidget()
    top = widget.window()
    return top if top is not None and top is not main_window else None


def within(inner: Sequence[float], outer: Sequence[float]) -> bool:
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def open_view(main_window, box: Optional[Sequence[float]] = None, tilts: int = TILTS) -> str:
    """
    QGIS's 3D map view on the layer's faces (their box `box`, WGS 84), tilted
    to look across: "" when done, else why not. A view opened here before
    is raised when the faces lie inside what it was opened on (QGIS 3.34
    fixes a view's extent when it opens: the faces outside it are not
    drawn), else closed and a new one opened.
    """
    global _opened
    _opened = [(w, b) for w, b in _opened if _alive(w)]
    if _opened and (box is None or within(box, _opened[-1][1])):
        holder = _holder(_opened[-1][0], main_window)
        if holder is not None:
            holder.show()
            holder.raise_()
        return ""
    action = main_window.findChild(QAction, NEW_3D_ACTION) if main_window is not None else None
    if action is None:
        return "QGIS の「新規 3D マップビュー」が見つからない（ビュー ▸ 3D マップビュー から開く）"
    for widget, _box in _opened:
        holder = _holder(widget, main_window)
        if holder is not None:
            holder.close()
    _opened = []
    known = set(map(id, three_d_views()))
    action.trigger()

    def tilt(left: int = 10) -> None:
        views = [w for w in three_d_views() if id(w) not in known]
        buttons = {b.objectName(): b for v in views[:1] for b in v.findChildren(QToolButton)}
        if TILT_DOWN not in buttons:
            if left > 0:
                QTimer.singleShot(TILT_WAIT, lambda: tilt(left - 1))
            return
        _opened.append((views[0], tuple(box) if box is not None else (-180.0, -90.0, 180.0, 90.0)))
        for _ in range(tilts):
            buttons[TILT_DOWN].click()
        for _ in range(ZOOMS if ZOOM_IN in buttons else 0):
            buttons[ZOOM_IN].click()

    QTimer.singleShot(TILT_WAIT, tilt)
    return ""
