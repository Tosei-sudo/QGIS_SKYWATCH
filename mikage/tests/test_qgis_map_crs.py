"""
Places (WGS84) on a map in whatever CRS it has (qgis_io/geometry: map_reach,
clip_to_map, map_point, map_box, view_box, place_of; tsudo, 2026-12-03:
「投影法が UTM とかに変わってるとき撮像計画ドックからのレイヤーがエラーを出す」).
A transverse Mercator (UTM, 平面直角座標系) has no answer 90° from its
meridian near the equator, and stretches what is far from it across the map.
"""
import math

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsCsException, QgsGeometry, QgsPointXY, QgsRectangle  # noqa: E402
from qgis.gui import QgsMapCanvas  # noqa: E402

from mikage.qgis_io.geometry import (  # noqa: E402
    LOCAL_REACH, WGS84, clip_to_map, fit_map, from_wgs84, map_box, map_point, map_reach, place_of, view_box,
)

UTM54 = QgsCoordinateReferenceSystem("EPSG:32654")
PLANE9 = QgsCoordinateReferenceSystem("EPSG:6677")


def test_what_qgis_does_on_a_utm_map():
    # Why: on UTM 54N (central meridian 141°E) a place near the equator 90° away cannot be transformed at all…
    with pytest.raises(QgsCsException):
        from_wgs84(UTM54).transform(QgsPointXY(51, 0))
    # …and one farther round comes back on the far side of the pole (no error: a stripe across the map when joined).
    far = from_wgs84(UTM54).transform(QgsPointXY(-39, 35))
    assert far.y() > 1.5e7


def test_the_reach_of_a_local_projection():
    utm = map_reach(UTM54)
    assert utm.boundingBox().yMinimum() == -90 and utm.boundingBox().yMaximum() == 90
    # 141 ± 75: 66°E to 216°E, across the antimeridian in two boxes.
    assert utm.contains(QgsGeometry.fromPointXY(QgsPointXY(66.5, 0))) and utm.contains(QgsGeometry.fromPointXY(QgsPointXY(-144.5, 0)))
    assert not utm.contains(QgsGeometry.fromPointXY(QgsPointXY(65.5, 0))) and not utm.contains(QgsGeometry.fromPointXY(QgsPointXY(-143.5, 0)))
    assert LOCAL_REACH == 75
    # 平面直角座標系 IX (Tokyo): the same, round its area of use.
    plane = map_reach(PLANE9)
    assert plane.contains(QgsGeometry.fromPointXY(QgsPointXY(65.5, 0))) and not plane.contains(QgsGeometry.fromPointXY(QgsPointXY(64, 0)))
    # Drawn whole: degrees, world-wide maps, and a CRS that does not say where it is used.
    assert map_reach(WGS84) is None
    assert map_reach(QgsCoordinateReferenceSystem("EPSG:3857")) is None
    assert map_reach(QgsCoordinateReferenceSystem("EPSG:3031")) is None
    custom = QgsCoordinateReferenceSystem.fromProj("+proj=tmerc +lon_0=141.3 +k=0.9999 +x_0=0 +datum=WGS84 +units=m")
    assert custom.isValid() and map_reach(custom) is None


def test_points_and_boxes_on_a_utm_map():
    tokyo = map_point(UTM54, 139.7, 35.7)
    assert tokyo is not None and 350000 < tokyo.x() < 400000 and 3.9e6 < tokyo.y() < 4.0e6
    # Past the reach (the equator 90° away: no answer; Paris: on the far side of the pole): none.
    assert map_point(UTM54, 51, 0) is None and map_point(UTM54, 2.35, 48.85) is None
    # The whole of a box near it; only the part in reach of one across it; none of one past it.
    box = map_box(UTM54, QgsRectangle(139, 35, 140, 36))
    assert box is not None and box.contains(tokyo)
    world = map_box(UTM54, QgsRectangle(-180, -85, 180, 85))
    assert world is not None and all(math.isfinite(v) for v in (world.xMinimum(), world.yMinimum(), world.xMaximum(), world.yMaximum()))
    assert world.yMaximum() < 1.2e7
    assert map_box(UTM54, QgsRectangle(49, 0, 51, 1)) is None
    # Degrees: as the transform gives it.
    assert map_box(WGS84, QgsRectangle(49, 0, 51, 1)) == QgsRectangle(49, 0, 51, 1)


def test_cut_to_what_the_map_shows():
    line = QgsGeometry.fromPolylineXY([QgsPointXY(x, 10) for x in range(0, 181, 5)])
    cut = clip_to_map(line, UTM54)
    assert cut.boundingBox().xMinimum() == pytest.approx(66) and cut.boundingBox().xMaximum() == 180
    assert clip_to_map(line, WGS84) is line
    inside = QgsGeometry.fromWkt("POLYGON((139 35, 140 35, 140 36, 139 36, 139 35))")
    assert clip_to_map(inside, UTM54) is inside
    assert clip_to_map(QgsGeometry.fromWkt("POLYGON((0 0, 10 0, 10 10, 0 10, 0 0))"), UTM54) is None
    # A polygon touching the edge leaves no line beside the part kept.
    touching = QgsGeometry.fromWkt("MULTIPOLYGON(((60 0, 66 0, 66 10, 60 10, 60 0)),((70 0, 80 0, 80 10, 70 10, 70 0)))")
    kept = clip_to_map(touching, UTM54)
    assert kept.type() == touching.type() and kept.area() == pytest.approx(100)
    # Every vertex of what is kept goes on the map.
    assert all(map_point(UTM54, v.x(), v.y()) is not None for v in cut.vertices())


def test_the_view_and_a_click_read_back():
    canvas = QgsMapCanvas()
    canvas.resize(400, 300)
    canvas.setDestinationCrs(UTM54)
    # A new map shows nothing yet: a null box, not an error.
    assert view_box(canvas).isNull()
    assert fit_map(canvas, QgsRectangle(139, 35, 140, 36))
    seen = view_box(canvas)
    assert seen.contains(QgsPointXY(139.5, 35.5)) and seen.width() < 3
    # A place the map cannot show: it stays where it is.
    before = canvas.extent()
    assert not fit_map(canvas, QgsRectangle(49, 0, 51, 1))
    assert canvas.extent() == before
    # A wide view (most of the world in UTM 54N): read point by point when the box as a whole cannot be.
    canvas.setExtent(QgsRectangle(-2e7, -1e7, 2e7, 2e7))
    wide = view_box(canvas)
    assert not wide.isNull() and wide.width() > 100
    p = place_of(UTM54, QgsPointXY(382000, 3951000))
    assert p.x() == pytest.approx(139.7, abs=0.01) and p.y() == pytest.approx(35.7, abs=0.01)
    assert place_of(UTM54, QgsPointXY(1e9, 1e9)) is None


def test_the_catalogs_footprints_follow_the_maps_crs():
    # 「投影法を画像に合わせる」 puts the map in an image's UTM: the listed footprints and the chosen one's label go with it.
    from mikage.ui.catalog_overlay import FootprintOverlay

    canvas = QgsMapCanvas()
    canvas.resize(400, 300)
    canvas.setDestinationCrs(WGS84)
    overlay = FootprintOverlay(canvas)
    near = QgsGeometry.fromWkt("POLYGON((139.6 35.5, 139.9 35.5, 139.9 35.8, 139.6 35.8, 139.6 35.5))")
    far = QgsGeometry.fromWkt("POLYGON((50 0.5, 50.3 0.5, 50.3 0.8, 50 0.8, 50 0.5))")
    overlay.show([near, far])
    overlay.choose([0, 1], ["IMG-1", "IMG-2"])
    assert overlay.chosen.asGeometry().boundingBox().xMaximum() < 180 and len(overlay.labels) == 2
    canvas.setDestinationCrs(UTM54)
    box = overlay.all.asGeometry().boundingBox()
    assert 300000 < box.xMinimum() and box.yMaximum() < 4.0e6
    # The one the map cannot show (90° from 141°E at the equator): no label, no error.
    [label] = overlay.labels
    assert 350000 < label._map_point.x() < 400000
    overlay.remove()
    canvas.setDestinationCrs(WGS84)
    assert overlay.all.asGeometry().isEmpty()
