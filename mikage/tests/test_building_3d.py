"""
立体の編集 (core/building_3d.py; tsudo 2026-11-30 「じゃおすすめで」 and the cards
「別ウィンドウ＋読むタブ」「プラグインからも書く」「かまぼこ屋根を足す」): a ledger
building as the numbers to edit, its openings on its walls, the 3D written
in the place of its rows where the server takes it (the numbers alone and
why where it does not), and a 3D made in ArcGIS Pro kept on 「台帳の高さだけ保存」.
"""
import math

import pytest

from mikage.core import building_3d as b3
from mikage.core import building_shape as bs
from mikage.core import buildings as bl
from mikage.core.esri import EsriClient
from mikage.core.plan import sight_data as sd
from mikage.core.training import sample
from mikage.tests.building_fakes import REST, add_building_layers
from mikage.tests.fake_esri import FakeEsri

SETTINGS = bl.building_settings_of({"url": f"{REST}/2", "changes": f"{REST}/5", "threeD": f"{REST}/3", "areaLinks": f"{REST}/4",
                                    "openings": f"{REST}/0"}, [])


def service(fake=None):
    fake = fake or FakeEsri()
    add_building_layers(fake)
    return fake, EsriClient(fake)


def rows(fake, n):
    return fake.layers[f"{REST}/{n}"].rows


def read(client, bid):
    b = bl.load_by_ids(client, SETTINGS, [bid])[0]
    openings = bl.load_openings_of(client, SETTINGS, bid)
    three = b3.load_3d(client, SETTINGS, bid, b.centre)
    return b, openings, three, b3.model_of(b, openings, three)


def test_a_building_as_its_numbers_and_its_openings_on_its_walls():
    _fake, client = service()
    b, openings, three, m = read(client, "BLD-0001")
    assert (m.roof, m.height, m.eave, m.levels, m.direction) == ("gabled", 10.0, 9.0, 2, None)
    assert three == [] and m.off_wall == []
    # The warehouse runs east–west: its ridge too when ROOF_DIRECTION is empty.
    assert m.auto_direction() == pytest.approx(90.0)
    (o,) = m.openings
    _p, _q, length, e, n = m.wall(o.edge)
    assert (round(length), round(math.degrees(math.atan2(n[0], n[1])) % 360)) == (20, 90)
    assert (o.kind, o.state, o.bottom, o.top, round(o.width, 2), round(o.t, 3)) == ("軒下", "開", 7.0, 9.5, 12.0, 0.5)
    # As a row again: the same line and facing.
    row = b3.opening_row(m, o)
    assert row.facing == 90.0 and row.state_date == openings[0].state_date
    for got, want in zip(row.line, openings[0].line):
        assert got == pytest.approx(want, abs=2e-7)
    # Its hole: under the gable's roof line (the roof 9.4 m at the hole's ends).
    made = m.made()
    assert made.lod == 3 and made.placed[0].top_z == pytest.approx(9.3, abs=0.01)


def test_editing_the_numbers():
    _fake, client = service()
    *_rest, m = read(client, "BLD-0001")
    before = m.copy()
    m.set_roof("flat")
    assert m.eave_used == m.height == 10.0
    m.set_height(8.0)
    assert (m.height, m.eave) == (8.0, 8.0)
    m.set_roof("hipped")
    assert m.eave == pytest.approx(8.0 - b3.default_rise(m.outer)) and m.eave_used < m.height
    m.set_eave(20)
    assert m.eave == 8.0
    m.set_height(0.2)
    assert m.height == b3.LOWEST
    m.set_height(12.0)
    m.set_eave(9.5)
    # A door on the long south wall: 3 m by 2.5 m; one on a short wall is narrower.
    south = next(i for i in range(4) if round(m.edge_azimuth(i)) == 90)
    door = m.add_opening(south, 0.3)
    assert (door.width, door.top, door.kind, door.state, door.row) == (3.0, 2.5, "扉", sd.UNKNOWN, None)
    small = bs.outline_rings([[(0, 0), (2, 0), (2, 10), (0, 10)]])[0]
    tiny = b3.Model(m.building, m.origin, small, [], height=3.0, eave=3.0)
    assert tiny.add_opening(0, 0.5).width == 0.8
    m.remove_opening(m.openings[0].id)
    assert [r.id for r in m.removed] == [before.openings[0].id]
    assert m.differences(before) == ["屋根の形", "棟の高さ", "軒の高さ", "開口部"]
    assert before.differences(before.copy()) == []


def test_saving_writes_the_ledger_the_openings_and_the_3d():
    fake, client = service()
    b, _o, _t, m = read(client, "BLD-0001")
    before = m.copy()
    m.set_roof("hipped")
    m.direction = 80.0
    south = next(i for i in range(4) if round(m.edge_azimuth(i)) == 90)
    door = m.add_opening(south, 0.25)
    m.remove_opening(m.openings[0].id)
    saved = b3.save_model(client, SETTINGS, m, before, source="IMG-1（影の長さ）")
    assert saved.wrote_3d and saved.three_d == "3D の表に書き込み済み（LOD 3）"
    assert (saved.openings_saved, saved.openings_removed, saved.problems) == (1, 1, [])
    ledger = next(r["attributes"] for r in rows(fake, 2) if r["attributes"]["BUILDING_ID"] == "BLD-0001")
    assert (ledger["ROOF_SHAPE"], ledger["ROOF_DIRECTION"]) == ("寄棟", 80.0)
    assert set(ledger["MANUAL_FIELDS"].split(",")) >= {"ROOF_SHAPE", "ROOF_DIRECTION"}
    changes = [r["attributes"] for r in rows(fake, 5) if r["attributes"]["BUILDING_ID"] == "BLD-0001"]
    assert {(c["FIELD_NAME"], c["OLD_VALUE"] or "", c["NEW_VALUE"], c["CHANGE_SOURCE"]) for c in changes} >= {
        ("ROOF_SHAPE", "切妻", "寄棟", "IMG-1（影の長さ）"), ("ROOF_DIRECTION", "", "80", "IMG-1（影の長さ）")}
    # The openings: the door added (facing south, on the building), the 軒下 deleted.
    (o,) = [r["attributes"] for r in rows(fake, 0)]
    assert (o["OPENING_ID"], o["BUILDING_ID"], o["FACING_AZIMUTH"], o["OPENING_KIND"], o["OPEN_STATE"]) == (
        door.id, "BLD-0001", 180.0, "扉", "不明")
    assert o["STATE_SOURCE"] == "IMG-1（影の長さ）"
    # The 3D: one row, from the numbers, on the building's ground (BASE_ELEVATION 3 m).
    (row,) = [r for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0001"]
    assert (row["attributes"]["SOURCE"], row["attributes"]["LOD"], row["attributes"]["BASE_ELEVATION"]) == (b3.MIKAGE_SOURCE, 3, 3.0)
    zs = [p[2] for r in row["geometry"]["rings"] for p in r]
    assert (min(zs), max(zs)) == (3.0, 13.0) and row["geometry"]["hasZ"]
    assert all(r[0] == r[-1] for r in row["geometry"]["rings"])
    # Read back as 見通し reads a multipatch: the same faces, the door a hole in its wall.
    polygons = sd.multipatch_polygons(row["geometry"], bs.local_of(m.origin))
    made = saved.model.made()
    assert len(polygons) == len(made.faces) and sorted(len(p) for p in polygons)[-1] == 2
    # Saved again: the same row put right (not one more).
    again = saved.model.copy()
    again.set_height(11.0)
    saved2 = b3.save_model(client, SETTINGS, again, saved.model)
    assert saved2.wrote_3d and saved2.openings_saved == 0
    (row2,) = [r for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0001"]
    assert row2["attributes"]["OBJECTID"] == row["attributes"]["OBJECTID"]
    assert max(p[2] for r in row2["geometry"]["rings"] for p in r) == 14.0


def test_a_3d_made_in_pro_is_kept_or_replaced():
    fake, client = service()
    b, _o, three, m = read(client, "BLD-0003")
    assert [(r.source, r.lod, r.ours) for r in three] == [("モック", 3, False)] and three[0].polygons
    assert b3.shape_source(b, three) == "3D の表（モック）"
    faces, lod = b3.shown_faces(b, three, m)
    assert lod == 3 and max(p[2] for f in faces for p in f["rings"][0]) == pytest.approx(15.0, abs=0.05)
    before = m.copy()
    m.set_height(16.0)
    m.set_roof("gabled")
    # 「台帳の高さだけ保存」: the heights written, the roof's shape and the Pro 3D left.
    saved = b3.save_model(client, SETTINGS, m, before, heights_only=True)
    assert saved.three_d == "" and not saved.wrote_3d
    ledger = next(r["attributes"] for r in rows(fake, 2) if r["attributes"]["BUILDING_ID"] == "BLD-0003")
    assert (ledger["HEIGHT_M"], ledger.get("ROOF_SHAPE")) == (16.0, None)
    assert [r["attributes"]["SOURCE"] for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0003"] == ["モック"]
    # 「置き換えて保存」: the row is the shape from the numbers now.
    saved = b3.save_model(client, SETTINGS, m, before)
    assert saved.wrote_3d
    assert [r["attributes"]["SOURCE"] for r in rows(fake, 3) if r["attributes"]["BUILDING_ID"] == "BLD-0003"] == [b3.MIKAGE_SOURCE]
    b = bl.load_by_ids(client, SETTINGS, ["BLD-0003"])[0]
    assert b.roof_shape == "切妻" and b3.shape_source(b, b3.load_3d(client, SETTINGS, "BLD-0003", b.centre)) == "数値から作成（屋根の形と高さ）"


class RefusingEsri(FakeEsri):
    """A server whose 3D layer takes no multipatch edits (the answer of ArcGIS Server for a geometry it cannot store)."""

    def _apply(self, layer, form):
        if layer.geometry == "esriGeometryMultiPatch":
            key = "updateResults" if form.get("updates") else "addResults"
            return {key: [{"success": False, "error": {"code": 1000, "description": "Multipatch geometry is not supported."}}]}
        return super()._apply(layer, form)


def test_a_server_that_takes_no_3d_keeps_the_numbers_and_says_why():
    fake, client = service(RefusingEsri())
    _b, _o, _t, m = read(client, "BLD-0002")
    before = m.copy()
    m.set_roof("skillion")
    saved = b3.save_model(client, SETTINGS, m, before)
    assert not saved.wrote_3d and "Multipatch geometry is not supported." in saved.three_d
    assert "--from-ledger" in saved.three_d and "台帳の数値は保存済み" in saved.three_d
    ledger = next(r["attributes"] for r in rows(fake, 2) if r["attributes"]["BUILDING_ID"] == "BLD-0002")
    assert ledger["ROOF_SHAPE"] == "片流れ"
    # A layer the service does not let edit: not tried at all.
    fake2, client2 = service()
    fake2.layers[f"{REST}/3"].extra["capabilities"] = "Query"
    _b, _o, _t, m = read(client2, "BLD-0002")
    asked = len(fake2.asked)
    saved = b3.save_model(client2, SETTINGS, m, m.copy())
    assert "編集不可の設定（サービスの機能: Query）" in saved.three_d
    assert not any(u.endswith("/3/applyEdits") for u, _f in fake2.asked[asked:])
    # Without a 3D table: nothing said of it.
    plain = bl.building_settings_of({"url": f"{REST}/2", "openings": f"{REST}/0"}, [])
    assert b3.save_model(client2, plain, m, m.copy()).three_d == ""


def test_a_building_without_its_numbers():
    b = bl.LedgerBuilding("X", rings=[[sample._sight_at(x, y) for x, y in ((0, 0), (30, 0), (30, 12), (0, 12))]], levels=3)
    m = b3.model_of(b)
    # Levels × 3 m, a flat roof (the ledger's empty shape).
    assert (m.roof, m.height, m.eave_used) == ("flat", 9.0, 9.0)
    m.set_roof("gabled")
    assert m.eave == pytest.approx(9.0 - b3.default_rise(m.outer)) and b3.default_rise(m.outer) == pytest.approx(3.5)
    assert b3.model_of(bl.LedgerBuilding("Y")) is None
    assert b3.shape_source(bl.LedgerBuilding("Y"), []) == "なし（高さなし）"
    assert b3.shown_faces(bl.LedgerBuilding("Y"), [], None) == ([], 0)
    # The value written: the shape's Japanese name; a direction only for a roof with a way.
    m.set_roof("pyramidal")
    m.direction = 30.0
    v = b3.ledger_value(m)
    assert (v.roof_shape, v.roof_direction, v.eave) == ("方形", None, m.eave)
