"""
建物台帳 段階 3 (tsudo 2026-11-29 「全部」): a result of 「AI 結果」 whose
point is in a building's outline shows the building's name (the column
「建物」: the smallest holding it, not demolished), and is recorded at that
building (BUILDING_ID).
"""
import math

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core import buildings as bl  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.tests.building_fakes import REST, add_building_layers  # noqa: E402
from mikage.tests.fake_esri import FakeEsri  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_ai_results import open_catalog_image, plugin  # noqa: E402,F401 (the fixture)
from mikage.ui.ai_results_dock import BUILDING_COLUMN  # noqa: E402

LEDGER = {"buildings": {"url": f"{REST}/2", "changes": f"{REST}/5"}}


def square(lon, lat, half_m):
    k = 111_320.0 * math.cos(math.radians(lat))
    dx, dy = half_m / k, half_m / 110_574.0
    return [[[lon - dx, lat - dy], [lon - dx, lat + dy], [lon + dx, lat + dy], [lon + dx, lat - dy], [lon - dx, lat - dy]]]


def test_buildings_holding_each_point_the_smallest_not_demolished():
    fake = FakeEsri()
    add_building_layers(fake, rows=False, only={2})
    layer = fake.layers[f"{REST}/2"]
    for i, name, state, rings in (("S", "敷地", "使用中", square(139.70, 35.60, 300)), ("H", "格納庫", "使用中", square(139.70, 35.60, 50)),
                                  ("D", "旧倉庫", bl.DEMOLISHED, square(139.72, 35.60, 50))):
        layer.add({"BUILDING_ID": i, "BUILDING_NAME": name, "BUILDING_STATE": state}, {"rings": rings})
    s = bl.BuildingSettings(bl.EsriSource(f"{REST}/2", dict(bl.DEFAULT_BUILDING_FIELDS)))
    points = [(139.70, 35.60), (139.702, 35.60), (139.72, 35.60), (139.80, 35.70)] * 60
    got = bl.buildings_holding(EsriClient(fake), s, points)
    assert [b.id if b else None for b in got[:4]] == ["H", "S", None, None] and len(got) == 240
    assert [b.id if b else None for b in got[-4:]] == ["H", "S", None, None]


@pytest.mark.parametrize("plugin", [{"top": LEDGER}], indirect=True)
def test_a_result_in_a_building_shows_it_and_is_recorded_there(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    view = p.docks["SatObsAiResults"]
    fake = dock.context.esri().transport
    add_building_layers(fake, rows=False, only={2, 5})
    # The ship d-1 (about 139.7005, 35.6001) in a dock building; the truck (139.72, 35.65) in a demolished one.
    ledger = fake.layers[f"{REST}/2"]
    ledger.add({"BUILDING_ID": "BLD-DOCK", "BUILDING_NAME": "第1ドック", "BUILDING_STATE": "使用中"}, {"rings": square(139.7005, 35.6001, 150)})
    ledger.add({"BUILDING_ID": "BLD-OLD", "BUILDING_NAME": "旧車庫", "BUILDING_STATE": bl.DEMOLISHED}, {"rings": square(139.72, 35.65, 50)})
    image = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(image)
    assert wait_for(lambda: len(dock.rows) == 3)
    assert view.list.headerItem().text(BUILDING_COLUMN) == "建物"
    assert wait_for(lambda: len(dock.building_at) == 3 and dock._building_task is None)
    names = {r.key: view.list.topLevelItem(i).text(BUILDING_COLUMN) for i, (_s, r) in enumerate(dock.rows)}
    assert names == {"d-1": "第1ドック", "d-2": "", "1": ""}
    row = next(i for i, (_s, r) in enumerate(dock.rows) if r.key == "d-1")
    assert view.list.topLevelItem(row).toolTip(BUILDING_COLUMN) == "第1ドック（BLD-DOCK）の中。取り込むと観測記録の建物になる"
    dock.ask_classes = lambda _parent, _names, _taxa: {"car": "車両"}
    dock.import_rows(list(range(len(dock.rows))))
    book = p.api.observation_dock.book
    assert wait_for(lambda: len(book.living()) == 3)
    assert sorted(o.building_id for o in book.living()) == ["", "", "BLD-DOCK"]


def test_no_ledger_no_building(plugin):
    p, iface, tmp_path = plugin
    dock = p.api.ai_results
    view = p.docks["SatObsAiResults"]
    image = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(image)
    assert wait_for(lambda: len(dock.rows) == 3)
    assert dock.building_at == {} and dock._building_task is None
    assert [view.list.topLevelItem(i).text(BUILDING_COLUMN) for i in range(3)] == ["", "", ""]
