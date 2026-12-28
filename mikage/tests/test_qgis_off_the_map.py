"""
A place given off the earth the map shows (a map zoomed far out) is never taken as a request's area: it raised a Python
error (a UTM map), or left 「東経 250 度」 or an infinite corner in what was saved (2026-12-28, ありえない操作の検証).
"""
import math

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsPointXY, QgsRectangle, QgsVectorLayer  # noqa: E402

from mikage.core.request.model import ImagingRequest  # noqa: E402
from mikage.qgis_io.geometry import WGS84, drawn_box, place_of, shape_of, to_wgs84  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface  # noqa: E402
from mikage.ui.request_form import RequestForm  # noqa: E402

UTM = QgsCoordinateReferenceSystem("EPSG:32654")
OFF = "地図の範囲外の場所。地図の中で指定"


@pytest.fixture
def form():
    f = RequestForm(FakeIface(), ImagingRequest(id=""), lambda _r: None)
    yield f
    f.close()
    f.deleteLater()


@pytest.mark.parametrize("crs, point, box", [
    (UTM, (5e7, 4e6), (4e7, 4e6, 5e7, 5e6)),  # before: QgsCsException in the click, infinite corners in the box
    (WGS84, (250, 35), (200, 30, 250, 40)),
    (WGS84, (139, 95), (130, 91, 140, 120)),
])
def test_a_place_off_the_earth_is_not_taken(form, crs, point, box):
    form.canvas.setDestinationCrs(crs)
    form._point_clicked(QgsPointXY(*point))
    assert not form.rings and form.message.text() == OFF
    form.message.setText("")
    form._extent_drawn(QgsRectangle(*box))
    assert not form.rings and form.message.text() == OFF
    # One on it is, and the message goes.
    form.canvas.setDestinationCrs(WGS84)
    form._point_clicked(QgsPointXY(135.3, 34.6))
    assert form.rings and form.message.text() == ""


def test_a_box_partly_off_the_earth_is_the_part_on_it(form):
    form.canvas.setDestinationCrs(WGS84)
    form._extent_drawn(QgsRectangle(130, 30, 250, 120))
    assert form.rings == [[[130, 30], [180, 30], [180, 90], [130, 90], [130, 30]]]
    box = drawn_box(UTM, QgsRectangle(3e5, 3.9e6, 3e7, 5e6))
    assert box is not None and all(math.isfinite(v) for v in (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()))
    assert -180 <= box.xMinimum() <= 139 and box.yMaximum() <= 90


def test_a_box_on_the_map_is_as_drawn():
    box = drawn_box(QgsCoordinateReferenceSystem("EPSG:3857"), QgsRectangle(1.5e7, 4e6, 1.51e7, 4.1e6))
    west, north = place_of(QgsCoordinateReferenceSystem("EPSG:3857"), QgsPointXY(1.5e7, 4.1e6))
    assert (box.xMinimum(), box.yMaximum()) == pytest.approx((west, north))


def test_a_feature_off_the_earth_has_no_shape(form):
    layer = QgsVectorLayer("Polygon?crs=EPSG:32654", "手書き", "memory")
    f = QgsFeature(layer.fields())
    f.setGeometry(QgsGeometry.fromRect(QgsRectangle(4e7, 4e6, 5e7, 5e6)))
    layer.dataProvider().addFeature(f)
    layer.selectAll()
    assert shape_of(next(layer.getFeatures()).geometry(), to_wgs84(layer.crs())) is None
    form.iface.setActiveLayer(layer)
    form._from_selection()
    assert not form.rings and form.message.text() == "選択した地物に範囲なし"
