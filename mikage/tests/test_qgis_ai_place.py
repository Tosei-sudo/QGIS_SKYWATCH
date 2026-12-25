"""
Where an AI result is recorded, without QGIS (core/ai_place.py: 「観測記録の作成」 on a dashboard) and with it
(qgis_io/ai_results_io.py, qgis_io/review_io.py): the same place, sizes, outline and 誤検出 area; and on an image moved in
QGIS (位置ずらし) the page has the results where the dock has them, their pixel the file's.
"""
import math
import random
from types import SimpleNamespace

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsGeometry, QgsPointXY  # noqa: E402

from mikage.core import ai_place  # noqa: E402
from mikage.core.ai_results import AiResult  # noqa: E402
from mikage.core.obs.api import get_distance  # noqa: E402
from mikage.qgis_io import ai_results_io, review_io, shift_io  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_ai_shift import DX, DY, open_image, plugin  # noqa: E402,F401
from mikage.ui.dash_inputs_web import DashInputsWeb  # noqa: E402
from mikage.ui.dash_views_web import DashViewsWeb  # noqa: E402

LAT = 35.6


def turned(lon, lat, length, width, heading, bend=0.0):
    """The closed ring (clockwise) of a box (m) turned to a heading, its rear cut in (`bend`: how much)."""
    a, kx, ky = math.radians(heading), 111_320 * math.cos(math.radians(lat)), 111_000
    corners = [(length / 2, width / 2), (-length / 2, width / 2), (-length / 2 * (1 - bend), 0), (-length / 2, -width / 2), (length / 2, -width / 2)]
    ring = [[lon + (u * math.sin(a) + v * math.cos(a)) / kx, lat + (u * math.cos(a) - v * math.sin(a)) / ky] for u, v in corners]
    return [*ring, ring[0]]


def shapes():
    rng = random.Random(4)
    for _ in range(40):
        length = rng.uniform(5, 400)
        yield {"rings": [turned(139.7 + rng.uniform(-1, 1), LAT + rng.uniform(-20, 20), length, length * rng.uniform(0.1, 0.9), rng.uniform(0, 360),
                                rng.uniform(0, 0.8))]}
    ship = turned(139.7, LAT, 200, 30, 40)
    yield {"rings": [ship, turned(139.71, LAT + 0.004, 90, 20, 100)]}  # two parts
    yield {"rings": [ship, turned(139.7001, LAT + 0.0001, 100, 10, 40)[::-1]]}  # a hole
    yield {"rings": [ship[::-1]]}
    yield {"xmin": 139.7, "ymin": 35.6, "xmax": 139.701, "ymax": 35.6005}
    yield {"x": 139.7, "y": 35.6}
    yield {"points": [[139.7, 35.6]]}
    yield {"paths": [[[139.7, 35.6], [139.701, 35.6], [139.701, 35.603]]]}
    yield {"rings": []}
    yield None


def result(geometry, length=None):
    return AiResult("AI", 1, "1", "IMG", "ship", 0.9, "", None, "", "", "", length, None, "", geometry, {})


def apart(a, b):
    return get_distance((a[0], a[1]), (b[0], b[1]))


@pytest.mark.parametrize("n, geometry", list(enumerate(shapes())))
def test_the_same_place_sizes_and_areas_as_qgis(n, geometry):
    r = result(geometry, 25 if n % 2 else None)
    theirs, mine = ai_results_io.place_of(r), ai_place.place_of(geometry)
    assert (theirs is None) == (mine is None)
    if theirs is None:
        assert ai_place.rejection_ring(geometry) is None and review_io.rejection_ring(r) is None
        return
    assert apart(theirs, mine) < 0.5
    for a, b in zip(theirs[2:], mine[2:]):
        assert (a is None) == (b is None) and (a is None or b == pytest.approx(a, abs=max(0.2, a * 0.003)))
    ring, other = ai_results_io.ring_of(r), ai_place.ring_of(geometry)
    assert (ring is None) == (other is None)
    if ring is not None:
        a, b = (QgsGeometry.fromPolygonXY([[QgsPointXY(*p) for p in x]]) for x in (ring, other))
        assert a.symDifference(b).area() < a.area() * 1e-6
        assert ai_place.holds(geometry, *mine[:2], 0)
    a, b = (QgsGeometry.fromPolygonXY([[QgsPointXY(*p) for p in x]]) for x in (review_io.rejection_ring(r), ai_place.rejection_ring(geometry, r.length)))
    assert a.symDifference(b).area() < a.area() * 0.02


def test_on_a_moved_image_the_page_has_them_where_the_dock_has(plugin):  # noqa: F811
    p, iface, tmp_path = plugin
    dock, feed = p.api.observation_dock, p.api.ai_results
    image = open_image(tmp_path, "IMG1", catalog=True)
    iface.setActiveLayer(image)
    assert wait_for(lambda: len(feed.rows) == 1)
    shift_io.set_shift(image, DX, DY, folder=str(tmp_path))
    assert wait_for(lambda: feed.rows and abs(ai_results_io.geometry_of(feed.rows[0][1].geometry).boundingBox().xMinimum() - 139.70 - DX) < 1e-7)
    web = DashInputsWeb(iface, p.context, SimpleNamespace(observations=lambda: dock), lambda _f: True)
    DashViewsWeb(web)

    def call(path, **body):
        status, value = web.inputs.handle("POST", f"/obs_new/{path}", {}, {"image": {"id": "IMG1"}, **body})
        assert status == 200, value
        return value

    try:
        around = call("around")
        assert around["image"]["qgis"]
        (found,) = call("ai")["results"]
        e = feed.seen(0)
        assert (found["tag"], found["state"], found["kind"]) == (feed.rows[0][1].tag, "new", e.kind)
        assert apart((found["lon"], found["lat"]), (e.lon, e.lat)) < 0.5 and found["length"] == pytest.approx(e.length, abs=0.2)
        said = {"kinds": {found["called"]: around["kinds"][0]}} if found["problem"] else {}
        got = call("ai_record", tags=[found["tag"]], ai=said)
        assert got["ok"], got
        (o,) = [r for r in dock.book.records if r.image_id == "IMG1"]
        assert o.pixel_x == pytest.approx((o.lon - DX - 139.6) / 0.01, abs=0.01) and o.pixel_y == pytest.approx((35.7 - (o.lat - DY)) / 0.01, abs=0.01)
        assert o.ai is not None and wait_for(lambda: found["tag"] in feed.imported)
        # Put back: found on the image as it is now
        shift_io.set_shift(image, 0, 0)
        assert call("ai")["recorded"] == 1
    finally:
        web.close_down()
