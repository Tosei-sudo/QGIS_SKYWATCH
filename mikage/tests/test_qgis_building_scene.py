"""
外部の LOD3 を正しく表示する, in QGIS (tsudo 2026-12-06; cards 「立体タブ＋3D マップ」
「SDE の 3D の表だけ」): the 「立体」 tab's view draws by depth (a roof hides
the pillars under it), quickly while turned when that is slow; 「3D マップで
見る」 puts the map's buildings in the layer 「建物の立体（3D）」 (drawn only in
3D, a colour per kind), the map in UTM when in degrees, and opens QGIS's 3D
map view by its own action.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle  # noqa: E402
from qgis.PyQt.QtGui import QColor  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtWidgets import QAction, QDockWidget, QMainWindow, QToolButton, QWidget  # noqa: E402

from mikage.core import building_scene as bscene  # noqa: E402
from mikage.qgis_io import building_scene_io as scene_io  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_building_scene import box_faces, camera, project  # noqa: E402
from mikage.tests.test_qgis_buildings_dock import idle, open_dock, plugin  # noqa: E402,F401
from mikage.ui import building_view as view_module  # noqa: E402
from mikage.ui.building_view import BuildingView  # noqa: E402


def hall_faces():
    """A roof slab over a pillar near its edge (the pillar's middle nearer the eye than the roof's)."""
    roof = {"kind": "roof", "rings": [[(-10, -10, 6), (10, -10, 6), (10, 10, 6), (-10, 10, 6)]]}
    return [roof] + [{"kind": "wall", "rings": p} for p in box_faces(4, -9, 5, -8, 0, 5.9)]


def test_the_view_draws_by_depth_and_quickly_while_turned():
    view = BuildingView()
    view.resize(400, 300)
    view.set_faces(hall_faces(), [], fit=True)
    view.yaw, view.pitch = 35.0, 60.0
    image = view.grab().toImage()
    assert view.cost is not None and view._picture is not None
    cam = view.camera()
    x, y = project(cam, (4.5, -8.5, 5.9))
    roof = QColor(view_module.COLORS["light"]["roof"])
    got = image.pixelColor(x, y)
    # The roof's red (shaded), not the pillar's grey: the pillar is under the roof.
    assert got.red() > got.green() + 40 and got.red() <= roof.red() + 1, got.name()
    # Turned and slow: the quick way (no exact picture) until it stays still.
    view.cost = 10.0
    view._still.start()
    assert view.exact_picture(cam, view_module.COLORS["light"]) is None
    view._still.stop()
    assert view.exact_picture(cam, view_module.COLORS["light"]) is not None
    # New faces: measured again.
    view.set_faces(hall_faces(), [])
    assert view.cost is None


def test_boards_have_their_colours():
    view = BuildingView()
    c = view_module.COLORS["light"]
    assert view.board_color("窓", "閉", c).name() == c["glass"]
    assert view.board_color("扉", "不明", c).name() == c["door"]
    assert view.board_color("窓", "開", c).name() == c["hole"]
    assert view.base_color({"kind": "floor"}, c).name() == c["floor"]
    assert view.base_color({"kind": "opening", "what": "扉", "state": "閉"}, c).name() == c["door"]


def test_the_layer_for_the_3d_map():
    QgsProject.instance().removeAllMapLayers()
    piece = bscene.Piece("B", "駅舎", bscene.WALL, 3, "PLATEAU", [[[(139.7, 35.3, 0.0), (139.7001, 35.3, 0.0), (139.7001, 35.3, 5.0)]]])
    board = bscene.Piece("B", "駅舎", bscene.WINDOW, 3, "PLATEAU", [[[(139.7, 35.3, 1.0), (139.70005, 35.3, 1.0), (139.70005, 35.3, 2.0)]]])
    layer = scene_io.show_pieces([piece, board])
    assert layer.name() == scene_io.LAYER_NAME and layer.featureCount() == 2 and scene_io.find_layer() is layer
    assert layer.renderer().type() == "nullSymbol" and layer.renderer3D().type() == "rulebased"
    f = next(layer.getFeatures())
    assert f["KIND"] == bscene.WALL and f["LOD"] == 3 and f.geometry().constGet().is3D()
    # Shown again: the same layer, its features replaced.
    again = scene_io.show_pieces([piece])
    assert again is layer and layer.featureCount() == 1 and len(QgsProject.instance().mapLayersByName(scene_io.LAYER_NAME)) == 1
    QgsProject.instance().removeAllMapLayers()


class Qgs3DNavigationWidget(QWidget):
    """Stands in for QGIS's 3D view's navigation (found by its class name, as QGIS's own)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.clicks = {}
        for name in (scene_io.TILT_DOWN, scene_io.ZOOM_IN):
            button = QToolButton(self)
            button.setObjectName(name)
            button.clicked.connect(lambda _=False, n=name: self.clicks.__setitem__(n, self.clicks.get(n, 0) + 1))


def test_the_3d_view_opened_by_qgis_action(monkeypatch):
    monkeypatch.setattr(scene_io, "TILT_WAIT", 10)
    monkeypatch.setattr(scene_io, "_opened", [])
    window = QMainWindow()
    assert "見つからない" in scene_io.open_view(window)
    action = QAction("New 3D Map View", window)
    action.setObjectName(scene_io.NEW_3D_ACTION)
    window.addAction(action)
    docks = []

    def new_view():
        dock = QDockWidget("3D", window)
        dock.setWidget(QWidget())
        Qgs3DNavigationWidget(dock.widget())
        window.addDockWidget(Qt.RightDockWidgetArea, dock)
        dock.show()
        docks.append(dock)

    action.triggered.connect(new_view)
    assert scene_io.open_view(window, (139.70, 35.60, 139.71, 35.61)) == "" and len(docks) == 1
    nav = docks[0].findChild(Qgs3DNavigationWidget)
    # Tilted to look across, and zoomed in a little.
    assert wait_for(lambda: nav.clicks.get(scene_io.TILT_DOWN) == scene_io.TILTS, 3000)
    assert nav.clicks.get(scene_io.ZOOM_IN) == scene_io.ZOOMS
    # Faces inside what it was opened on: the same view.
    docks[0].hide()
    assert scene_io.open_view(window, (139.701, 35.601, 139.709, 35.609)) == "" and len(docks) == 1
    assert not docks[0].isHidden()
    # Faces outside: QGIS would not draw them there, so it is closed and a new one opened.
    assert scene_io.open_view(window, (139.69, 35.60, 139.72, 35.62)) == "" and len(docks) == 2
    assert docks[0].isHidden()
    second = docks[1].findChild(Qgs3DNavigationWidget)
    assert wait_for(lambda: second.clicks.get(scene_io.TILT_DOWN) == scene_io.TILTS, 3000)


@pytest.fixture
def map_kept(plugin):
    """The map's projection, extent and layers as they were before (the 3D map changes them)."""
    iface = plugin[2]
    crs, project_crs, extent = iface.canvas.mapSettings().destinationCrs(), QgsProject.instance().crs(), iface.canvas.extent()
    yield plugin
    layer = scene_io.find_layer()
    if layer is not None:
        QgsProject.instance().removeMapLayer(layer.id())
    iface.canvas.setDestinationCrs(crs)
    QgsProject.instance().setCrs(project_crs)
    iface.canvas.setExtent(extent)


def test_the_3d_map_from_the_dock(map_kept):
    p, fake, iface = map_kept
    dock = open_dock(p)
    iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    QgsProject.instance().setCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    assert dock.map3d_button.isEnabled() and not dock.map3d_button.isHidden()
    dock.map3d_button.click()
    assert wait_for(lambda: dock.scene_task is None and not dock._tasks, 15000), dock.status.text()
    text = dock.status.text()
    assert "3D マップ: 3 棟（3D の表から 1 棟）" in text, text
    # In degrees: put in UTM (zone 54 at 139.7° E), and said.
    assert QgsProject.instance().crs().authid() == "EPSG:32654" and "EPSG:32654" in text
    layer = scene_io.find_layer()
    assert layer is not None and {f["BUILDING_ID"] for f in layer.getFeatures()} == {"BLD-0001", "BLD-0002", "BLD-0003"}
    # No QGIS 3D action in the test's window: said so.
    assert "新規 3D マップビュー" in text
    # Zoomed far out: asked to zoom in.
    iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    iface.canvas.setExtent(QgsRectangle(139.0, 35.0, 140.5, 36.0))
    dock.show_3d_map()
    assert "地図を拡大すると 3D マップで見られる" in dock.status.text()
