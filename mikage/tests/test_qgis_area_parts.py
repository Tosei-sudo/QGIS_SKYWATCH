"""
関心地域の離れた部分 in QGIS (tsudo 2026-12-03): a part added apart as it is, merged with the parts it overlaps, several
features' shapes joined; the shape as a geometry whichever way its rings turn (a layer's polygons: anticlockwise).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core.shapes import polygons_of  # noqa: E402
from mikage.qgis_io.area_parts import add_parts, area_geometry, joined, rings_of  # noqa: E402
from mikage.tests.test_area_parts import square  # noqa: E402


def test_the_geometry_of_parts_whichever_way_they_turn():
    g = area_geometry([square(0, 0), square(3, 0)])
    assert g.isMultipart() and len(g.asMultiPolygon()) == 2 and g.area() == pytest.approx(2.0)
    g = area_geometry([square(0, 0, 4), square(1, 1)])
    assert not g.isMultipart() and g.area() == pytest.approx(15.0)
    assert area_geometry([]) is None and area_geometry(None) is None


def test_a_part_apart_is_added_as_it_is_and_one_overlapping_is_merged():
    rings = [square(0, 0)]
    rings = add_parts(rings, [[5, 0], [6, 0], [6, 1]])
    assert len(polygons_of(rings)) == 2 and rings[0] == square(0, 0) and rings[1][0] == [5.0, 0.0]
    # Overlapping the first part: merged with it; the part apart kept as it was.
    rings = add_parts(rings, square(0.5, 0.5))
    parts = polygons_of(rings)
    assert len(parts) == 2 and [[5.0, 0.0], [6.0, 0.0], [6.0, 1.0], [5.0, 0.0]] in rings
    assert area_geometry(rings).area() == pytest.approx(1 + 0.5 + 1 - 0.25)
    # Bridging both: one part.
    rings = add_parts(rings, [[1, 0.2], [5.5, 0.2], [5.5, 0.4], [1, 0.4]])
    assert len(polygons_of(rings)) == 1


def test_several_features_joined():
    rings = joined([[square(0, 0)], [square(5, 0)], [square(0.5, 0, 1)], [square(20, 20, 4), square(21, 21)]])
    parts = polygons_of(rings)
    assert len(parts) == 3 and sum(len(p) - 1 for p in parts) == 1


def test_rings_of_a_geometry():
    from qgis.core import QgsGeometry

    assert rings_of(QgsGeometry()) == [] and rings_of(None) == []
    rings = rings_of(QgsGeometry.fromWkt("MULTIPOLYGON(((0 0,1 0,1 1,0 0)),((5 5,6 5,6 6,5 5),(5.2 5.1,5.8 5.1,5.8 5.7,5.2 5.1)))"))
    assert len(rings) == 3 and len(polygons_of(rings)) == 2
    assert rings_of(QgsGeometry.fromWkt("LINESTRING(0 0, 1 1)")) == []
