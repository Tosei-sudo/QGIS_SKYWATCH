"""
A dashboard's 「MIKAGE の地図で見る」 (ui/dashboard_map.py): the panel's shapes
(WKT) become layers of 「受け取った図形」 named after the panel, the map goes
there, sending the panel again replaces them, and the page's request (a thread
of its server) waits for QGIS's main thread.
"""
import threading

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle  # noqa: E402

from mikage.core.dashboards import DashboardError  # noqa: E402
from mikage.qgis_io.link_shapes_io import GROUP, SENDER_PROPERTY  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui.dashboard_map import PANEL_PROPERTY, SENDER, DashboardMap  # noqa: E402


@pytest.fixture
def shown():
    iface = FakeIface()
    iface.canvas.setFixedSize(200, 200)
    iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    iface.canvas.setExtent(QgsRectangle(0, 0, 10, 10))
    m = DashboardMap(iface)
    yield m, iface
    m.close_down()
    QgsProject.instance().removeAllMapLayers()
    root = QgsProject.instance().layerTreeRoot()
    group = root.findGroup(GROUP)
    if group is not None:
        root.removeChildNode(group)


def layers():
    return [layer for layer in QgsProject.instance().mapLayers().values() if layer.customProperty(SENDER_PROPERTY) == SENDER]


def test_the_shapes_become_layers_and_the_map_goes_there(shown):
    m, iface = shown
    got = m.show("観測記録", ["POINT (139.7 35.6)", "POINT (139.8 35.7)", "POLYGON ((139 35, 140 35, 140 36, 139 35))"])
    assert got["shown"] == 3 and "レイヤー「観測記録」" in got["message"]
    by_name = {layer.name(): layer for layer in layers()}
    assert set(by_name) == {"観測記録（点）", "観測記録（面）"}
    assert by_name["観測記録（点）"].featureCount() == 2 and by_name["観測記録（面）"].customProperty(PANEL_PROPERTY) == "観測記録"
    group = QgsProject.instance().layerTreeRoot().findGroup(GROUP)
    assert group is not None and {n.layer().name() for n in group.findLayers()} == set(by_name)
    assert iface.canvas.extent().contains(QgsRectangle(139, 35, 140, 36))
    # The same panel again: its layers replaced; another panel's kept.
    m.show("観測記録", ["POINT (139.7 35.6)"])
    m.show("新着画像", ["LINESTRING (139 35, 140 36)"])
    assert sorted(layer.name() for layer in layers()) == ["新着画像", "観測記録"]
    # Nothing readable: why, and no layer.
    with pytest.raises(DashboardError, match="地図に表示可能な図形なし"):
        m.show("x", ["POINT (abc)"])
    # A shape not readable among others: shown, and told.
    assert "読み込みに失敗したもの" in m.show("観測記録", ["POINT (139 35)", "NOT A SHAPE"])["message"]


def test_the_page_s_request_waits_for_qgis_s_main_thread(shown):
    m, _iface = shown
    box = {}
    t = threading.Thread(target=lambda: box.update(value=m.show("船", ["POINT (139 35)"])))
    t.start()
    assert wait_for(lambda: "value" in box)
    t.join(5)
    assert box["value"]["shown"] == 1 and [layer.name() for layer in layers()] == ["船"]
