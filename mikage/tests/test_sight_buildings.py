"""
見通し from buildings (core/plan/sight_sky.py, sight_data.py; tsudo 2026-11-29): the
sky seen from a point among footprints raised to their heights and 3D faces,
an LOD3's holes as openings, SAR's overlap, the multipatch's JSON in either
form, and the tables of openings and targets (`sight`).
"""
import json

import numpy as np
import pytest

from mikage.core.esri import EsriClient, EsriError
from mikage.core.plan.sight import SightBox, box_text, elevation_range, is_box, note_of, sees, sight_pass, window_text
from mikage.core.plan.sight_data import (
    DEFAULT_AREA_LINK_FIELDS, DEFAULT_BUILDING3D_FIELDS, DEFAULT_OPENING_FIELDS, DEFAULT_TARGET_FIELDS, Opening, SightTarget,
    delete_opening, load_buildings, load_openings, load_targets, merge_triangles, multipatch_polygons, opening_rect, save_opening,
    save_target, sight_settings_of, target_from_dict, targets_through,
)
from mikage.core.plan.sight_sky import (
    AZIMUTHS, ELEVATIONS, Building, Face, OpeningRect, box_faces, holes_of, local_of, lon_lat_of, overlap, window_of,
)
from mikage.core.buildings import building_settings_of
from mikage.core.buildings import sight_with_buildings
from mikage.core.training import sample
from mikage.tests.building_fakes import add_building_layers, buildings_config
from mikage.tests.fake_esri import FakeEsri, FakeLayer

S, D, T, I = "esriFieldTypeString", "esriFieldTypeDouble", "esriFieldTypeDate", "esriFieldTypeInteger"
REST = "https://example.com/arcgis/rest/services/Sight/FeatureServer"


def _box_building(bid, x0, y0, x1, y1, top, bottom=0.0):
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return Building(bid, box_faces([ring], bottom, top, bid), ring, bottom, top)


def test_buildings_make_the_window_the_box_says():
    # The eaves (5 m, 30 m wide, facing east) 3 m in front of the point, the next building 8 m on, 10 m high and long.
    box = SightBox(90, 30, 0, 5, 3, 0, 8, 10)
    own = _box_building("own", -20, -15, 3, 15, 6)
    neighbour = _box_building("nb", 11, -3000, 40, 3000, 10)
    window = window_of([own, neighbour], 0.0, OpeningRect((3, 15), (3, -15), 0, 5, 90))
    analytic = np.array([[sees(box, a, e) for e in ELEVATIONS] for a in AZIMUTHS])
    assert window.own == "own" and not is_box(window)
    assert (analytic != window.grid).sum() == 0 and window.grid.sum() > 4000
    low, high = elevation_range(box, 90)
    got = window.range_at(90)
    assert got[0] == pytest.approx(low, abs=0.5) and got[1] == pytest.approx(high, abs=0.5)
    assert window_text(window).startswith("方位 12〜168°")
    assert "建物から作成した窓" in box_text(window) and "東向き" in box_text(window)
    # How deep the line reaches, as the box (the opening without what stands in front).
    assert window.reach(90, 45)[1] == pytest.approx(5.0, abs=0.01)


def test_the_own_building_counts_only_beyond_the_opening():
    # An L-shaped building: the point in one wing looks out of an opening facing east, the other wing stands in front to the north-east.
    wing = _box_building("L", -10, -5, 2, 5, 8)
    other = Building("L", box_faces([[(2, 8), (22, 8), (22, 18), (2, 18)]], 0, 8, "L"), [(2, 8), (22, 8), (22, 18), (2, 18)], 0, 8)
    opening = OpeningRect((2, -3), (2, 3), 0, 6, 90, "L")
    window = window_of([wing, other], 1.0, opening)
    alone = window_of([wing], 1.0, opening)
    # Out of the opening's own wall (the wing's east wall is not in the way) …
    assert window.sees(90, 20) and window.own == "L"
    # … but the other wing (the same building) is, beyond it.
    assert alone.sees(60, 10) and not window.sees(60, 10) and alone.grid.sum() > window.grid.sum()


def test_a_point_in_the_open_among_buildings():
    a = _box_building("a", -30, -5, -5, 5, 20)
    b = _box_building("b", 5, -5, 30, 5, 20)
    window = window_of([a, b], 0.0, None, "平面形と高さで 2 棟")
    # Between two tall buildings: north and south open, east and west only high up.
    assert window.sees(0, 5) and window.sees(180, 5)
    assert not window.sees(90, 30) and window.sees(90, 80)
    assert "屋外の高さ 0 m の点" in window.text()


def test_overlap_finds_the_roofs_and_walls_at_the_same_range():
    # The radar in the west (the line of sight's azimuth 270°): what stands behind the point, higher up, is at its range (layover).
    neighbour = _box_building("nb", 11, -50, 40, 50, 10)
    assert overlap(neighbour.faces, 0.0, 270, 50, 3.0) == ["屋根", "壁"]
    # Low: the line of the same range passes over its roof. From the east (the radar in front of it) nothing.
    assert overlap(neighbour.faces, 0.0, 270, 40, 3.0) == []
    assert overlap(neighbour.faces, 0.0, 90, 60, 3.0) == []
    # A tall one: only its wall facing the radar.
    tall = _box_building("tall", 6, -50, 30, 50, 60)
    assert overlap(tall.faces, 0.0, 270, 50, 3.0) == ["壁"] and overlap(tall.faces, 0.0, 90, 50, 3.0) == []


def test_the_holes_of_an_lod3_wall_are_openings():
    polygons = multipatch_polygons(sample.sight_hangar(), local_of(sample.SIGHT_ORIGIN))
    faces = [Face(p, "H") for p in polygons]
    hangar = Building("H", faces, [(-15, -60), (15, -60), (15, -40), (-15, -40)], 0, 15, lod=3, kind="3d")
    for f in faces:
        from mikage.core.plan.sight_sky import orient
        orient(f, (0, -50))
    holes = holes_of([hangar])
    assert len(holes) == 1
    door = holes[0]
    assert door.label == "北の壁" and door.rect.facing == pytest.approx(0, abs=0.01)
    assert door.rect.width == pytest.approx(10, abs=0.05) and door.rect.top == pytest.approx(8)
    # The lines through the hole pass, the rest of the wall stops them (from inside, 5 m behind the door).
    origin = sample.SIGHT_ORIGIN
    to_local = local_of(origin)
    x0, y0 = to_local(*sample._sight_at(0, -45))
    moved = [Building("H", [Face([[(x - x0, y - y0, z) for x, y, z in r] for r in f.rings], "H") for f in faces], [], 0, 15, lod=3,
                      kind="3d")]
    through = window_of(moved, 2.0, None)
    assert through.sees(0, 30) and not through.sees(0, 60) and not through.sees(90, 30)


def test_the_multipatch_in_either_form():
    outer = [(0, 0, 0), (10, 0, 0), (10, 0, 6), (0, 0, 6)]
    hole = [(4, 0, 2), (6, 0, 2), (6, 0, 4), (4, 0, 4)]
    # rings: a hole is the next ring in the same plane, inside.
    rings = multipatch_polygons({"rings": [outer + outer[:1], hole + hole[:1], [(0, 0, 6), (10, 0, 6), (10, 8, 6), (0, 8, 6)]]})
    assert [len(p) for p in rings] == [2, 1]
    # parts: outer and inner rings by name or by the shapefile's numbers, triangle strips.
    named = multipatch_polygons({"parts": [{"type": "esriPatchTypeOuterRing", "coords": outer},
                                           {"type": "esriPatchTypeInnerRing", "coords": hole}]})
    numbered = multipatch_polygons({"parts": [{"type": 2, "points": outer}, {"type": 3, "points": hole}]})
    assert [len(p) for p in named] == [len(p) for p in numbered] == [2]
    strip = multipatch_polygons({"parts": [{"type": "triangleStrip", "coords": [[0, 0, 0], [0, 8, 0], [10, 0, 0], [10, 8, 0]]}]})
    assert len(strip) == 1 and len(strip[0][0]) == 4
    # Triangles cut around a window are put back into a wall with its hole (an opening).
    o, h = outer, hole
    tris = [[o[0], o[1], h[1]], [o[0], h[1], h[0]], [o[1], o[2], h[2]], [o[1], h[2], h[1]],
            [o[2], o[3], h[3]], [o[2], h[3], h[2]], [o[3], o[0], h[0]], [o[3], h[0], h[3]]]
    wall = multipatch_polygons({"parts": [{"type": "triangles", "coords": [list(p) for t in tris for p in t]}]})
    assert len(wall) == 1 and [len(r) for r in wall[0]] == [4, 4]
    # Windings mixed up are still one plane; triangles that do not close stay as they are.
    flipped = [t if i % 2 else t[::-1] for i, t in enumerate(tris)]
    assert len(merge_triangles([[t] for t in flipped])) == 1
    assert len(merge_triangles([[tris[0]], [[(50, 50, 0), (51, 50, 0), (50, 51, 5)]]])) == 2
    assert multipatch_polygons(None) == [] and multipatch_polygons({"parts": "x"}) == []


def test_the_settings():
    problems = []
    s = sight_settings_of({"targets": {"url": f"{REST}/1", "fields": {"name": "NAME"}}, "radius": 500}, problems)
    assert problems == [] and s.radius == 500 and s.targets.fields["name"] == "NAME" and not s.has_buildings
    problems = []
    assert sight_settings_of("x", problems) is None and problems
    problems = []
    s = sight_settings_of({"openings": f"{REST}/0", "radius": 1, "other": 1}, problems)
    # The tables are the building ledger's (`buildings`), not the sight's.
    assert len(problems) == 3 and "sight.openings は使用不可のキー" in problems[0] and s.radius == 300 and not s.has_buildings


def _fake():
    fake = FakeEsri()
    add_building_layers(fake)
    problems = []
    config = buildings_config(REST)
    settings = sight_with_buildings(sight_settings_of(config["sight"], problems), building_settings_of(config["buildings"], problems))
    assert problems == []
    return fake, EsriClient(fake), settings


def test_the_buildings_around_the_point():
    fake, client, settings = _fake()
    target = load_targets(client, settings)[0]
    at = (target.lon, target.lat)
    got = load_buildings(client, settings, at)
    assert got.text == "3D で 1 棟・屋根の形と高さで 1 棟・平面形と高さで 1 棟" and got.problems == []
    # The heights on the ground at the point (the warehouse's base, 3 m).
    assert got.ground == 3.0 and {b.id: b.top for b in got.buildings} == {"BLD-0003": 15.0, "BLD-0001": 10.0, "BLD-0002": 12.0}
    # Linked to their named areas (a building in two: the main port inside the port).
    assert got.areas() == [("NA-000102", 3), ("NA-000101", 1)] and got.area_at(0, 0) == "NA-000102"
    warehouse = next(b for b in got.buildings if b.id == "BLD-0001")
    got.area_names = {"NA-000102": "横須賀本港", "NA-000101": "横須賀港"}
    assert got.building_text(warehouse) == "倉庫（サンプル）（横須賀本港・所属、横須賀港・所属）"
    assert [(h.building, h.label) for h in got.holes] == [("BLD-0003", "北の壁")]
    # The multipatch asked for with its z and without its materials.
    asked = [f for u, f in fake.asked if u.startswith(f"{REST}/3/query")]
    assert asked and asked[0]["returnZ"] == "true" and asked[0]["multipatchOption"] == "stripMaterials"
    openings = load_openings(client, settings, at)
    assert [o.name for o in openings] == ["倉庫の東の軒下"] and openings[0].state == "開" and openings[0].width == pytest.approx(12, abs=0.01)
    window = window_of(got.buildings, target.height, opening_rect(openings[0], at), got.text)
    assert window.own == "BLD-0001" and window_text(window) == "方位 40〜140°・入射角 32〜55°"
    # The ledger's outline of a building also in 3D is left out (its 3D wins), its roof moved to the ledger's height.
    ledger = {r["attributes"]["BUILDING_ID"]: r["attributes"] for r in fake.layers[f"{REST}/2"].rows}
    ledger["BLD-0003"]["HEIGHT_M"] = 20.0
    got = load_buildings(client, settings, at)
    assert got.text == "3D で 1 棟・屋根の形と高さで 1 棟・平面形と高さで 1 棟・台帳の高さで屋根を上げ下げ 1 棟"
    hangar = next(b for b in got.buildings if b.id == "BLD-0003")
    assert hangar.top == pytest.approx(20.0) and hangar.kind == "3d"
    # The door (up to 8 m) stays where it was.
    assert [(h.building, round(h.rect.top, 1)) for h in got.holes] == [("BLD-0003", 8.0 + 3.0 - got.ground)]
    # A building pulled down is left out (of the ledger and its 3D).
    ledger["BLD-0002"]["BUILDING_STATE"] = "解体済み"
    ledger["BLD-0003"]["BUILDING_STATE"] = "解体済み"
    got = load_buildings(client, settings, at)
    assert got.text == "屋根の形と高さで 1 棟・解体済み 2 棟は除いた" and [b.id for b in got.buildings] == ["BLD-0001"]
    # Far from any building: none.
    assert load_buildings(client, settings, (140.5, 36.0)).buildings == []


def test_the_buildings_with_a_roofs_shape_are_made_from_their_numbers():
    """tsudo 2026-11-30 「じゃおすすめで」 (数値で形を作る): ROOF_SHAPE makes the 3D, in the place of a 3D row."""
    fake, client, settings = _fake()
    target = load_targets(client, settings)[0]
    at = (target.lon, target.lat)
    got = load_buildings(client, settings, at)
    warehouse = next(b for b in got.buildings if b.id == "BLD-0001")
    # 切妻, its ridge along its long side (east–west): 9 m eaves, 10 m ridge, the east 軒下 a hole in its gable wall.
    assert (warehouse.kind, warehouse.lod, warehouse.top) == ("numbers", 3, 10.0)
    roofs = [f for f in warehouse.faces if f.roof]
    assert len(roofs) == 2 and max(f.points[:, 2].max() for f in roofs) == pytest.approx(10.0)
    assert min(f.points[:, 2].min() for f in roofs) == pytest.approx(9.0)
    east = next(f for f in warehouse.faces if not f.roof and len(f.rings) == 2)
    assert east.normal[0] == pytest.approx(1.0) and east.rings[1][:, 2].max() == pytest.approx(9.3, abs=0.01)
    # Its holes are the openings' rows: not listed again as 3D holes.
    assert [h.building for h in got.holes] == ["BLD-0003"]
    # The hangar given a roof's shape: its 3D row left out (and its door with it: no row), the ridge across when said.
    ledger = {r["attributes"]["BUILDING_ID"]: r["attributes"] for r in fake.layers[f"{REST}/2"].rows}
    ledger["BLD-0003"].update({"ROOF_SHAPE": "切妻", "EAVE_HEIGHT_M": 11.0, "ROOF_DIRECTION": 0.0})
    # An opening with no building: on the wall it lies on.
    fake.layers[f"{REST}/0"].add({"OPENING_ID": "O-2", "OPENING_KIND": "扉", "FACING_AZIMUTH": 0.0, "BOTTOM_HEIGHT_M": 0.0,
                                  "TOP_HEIGHT_M": 6.0, "OPEN_STATE": "開"},
                                 {"paths": [[sample._sight_at(-4.0, -40.2), sample._sight_at(4.0, -40.2)]]})
    got = load_buildings(client, settings, at)
    assert got.text == "屋根の形と高さで 2 棟・平面形と高さで 1 棟" and got.holes == [] and got.problems == []
    hangar = next(b for b in got.buildings if b.id == "BLD-0003")
    assert (hangar.kind, hangar.lod, hangar.top) == ("numbers", 3, 15.0)
    ridge = [p for f in hangar.faces if f.roof for p in f.points if p[2] > 15.0 - 1e-6]
    # Its ridge along north–south (across its long side; x from the point, 15 m east of the middle), its gables north and south.
    assert {round(float(p[0]), 3) for p in ridge} == {-15.0} and {round(float(p[1]), 3) for p in ridge} == {-60.0, -40.0}
    north = next(f for f in hangar.faces if not f.roof and len(f.rings) == 2)
    assert north.normal[1] == pytest.approx(1.0) and north.rings[1][:, 2].max() == pytest.approx(6.0)
    # An outline with no roof's shape: a box, as before.
    assert next(b for b in got.buildings if b.id == "BLD-0002").kind == "footprint"


def test_a_server_that_does_not_know_the_option_is_asked_without_it():
    fake, client, settings = _fake()
    layer = fake.layers[f"{REST}/3"]
    seen = []
    original = fake._query

    def picky(target, form):
        seen.append(dict(form))
        if target is layer and "multipatchOption" in form:
            return {"error": {"code": 400, "message": "Invalid multipatchOption"}}
        return original(target, form)

    fake._query = picky
    target = load_targets(client, settings)[0]
    got = load_buildings(client, settings, (target.lon, target.lat))
    assert got.text.startswith("3D で 1 棟") and any("multipatchOption" not in f and "returnZ" in f for f in seen)


def test_openings_and_targets_are_saved_and_deleted():
    fake, client, settings = _fake()
    at = sample._sight_at(0, 0)
    line = (tuple(sample._sight_at(-20, -4)), tuple(sample._sight_at(-20, 4)))
    drawn = Opening(id="NEW-1", facing=270, top=4, bottom=0, line=line, name="西の扉", kind="扉", building="BLD-0001")
    saved = save_opening(client, settings, drawn)
    assert saved.oid is not None
    row = fake.layers[f"{REST}/0"].rows[-1]
    assert row["attributes"]["OPENING_KIND"] == "扉" and row["geometry"]["paths"][0][0] == list(line[0])
    with pytest.raises(ValueError):
        save_opening(client, settings, Opening(id="X", facing=0, top=1, bottom=2, line=line))
    # Updated in place (its state seen closed).
    from dataclasses import replace
    save_opening(client, settings, replace(saved, state="閉", state_source="画像 A"))
    assert fake.layers[f"{REST}/0"].rows[-1]["attributes"]["OPEN_STATE"] == "閉"
    assert {o.name for o in load_openings(client, settings, at)} == {"倉庫の東の軒下", "西の扉"}
    target = SightTarget(id="T-1", name="西の奥", lon=at[0], lat=at[1], height=1.0, opening="NEW-1", named_area="NA-000102")
    kept = save_target(client, settings, target)
    assert kept.oid is not None and fake.layers[f"{REST}/1"].rows[-1]["geometry"]["x"] == at[0]
    assert targets_through(client, settings, "NEW-1") == ["西の奥"]
    # Two people at once: each writes what they changed (2026-12-28).
    save_target(client, settings, replace(kept, height=2.5), original=kept)
    save_target(client, settings, replace(kept, name="西の奥の部屋"), original=kept)
    row = fake.layers[f"{REST}/1"].rows[-1]["attributes"]
    assert (row["TARGET_NAME"], row["TARGET_HEIGHT_M"]) == ("西の奥の部屋", 2.5)
    save_target(client, settings, replace(kept, height=2.5), original=replace(kept, name="西の奥の部屋"))
    save_opening(client, settings, replace(saved, name="西の大扉"), original=saved)
    assert fake.layers[f"{REST}/0"].rows[-1]["attributes"]["OPEN_STATE"] == "閉"
    save_opening(client, settings, saved, original=replace(saved, name="西の大扉"))
    delete_opening(client, settings, saved)
    assert {o.name for o in load_openings(client, settings, at)} == {"倉庫の東の軒下"}
    # Without the table's needed fields: told.
    fake.layers[f"{REST}/0"].types.pop("TOP_HEIGHT_M")
    with pytest.raises(EsriError, match="TOP_HEIGHT_M"):
        load_openings(client, settings, at)


def test_targets_kept_on_this_pc_read_back():
    t = SightTarget(id="L-1", name="手元", lon=139.0, lat=35.0, height=2.0, block_distance=8.0, block_height=10.0, local=True)
    back = target_from_dict(json.loads(json.dumps(t.to_dict())))
    assert back == t
    assert target_from_dict({"id": "x"}) is None and target_from_dict("x") is None


def test_the_pass_and_the_note_tell_the_overlap():
    neighbour = _box_building("nb", 11, -50, 40, 50, 10)
    window = window_of([neighbour], 0.0, None, "平面形と高さで 1 棟")
    from types import SimpleNamespace

    op = SimpleNamespace(azimuth=270.0, elevation=50.0, time=0, incidence=40.0, squint=0.0)
    sar = SimpleNamespace(name="SAR-1", mode="", sar=True, daylight=False, resolution=3.0)
    p = sight_pass(window, op, sar, (139.0, 35.0))
    assert p.inside and p.overlap == ["屋根", "壁"]
    assert "重なり 屋根・壁" in note_of(window, "倉庫", [p], "T-1") and note_of(window, "倉庫", [p], "T-1").startswith("見通しの対象: T-1\n")
    optical = SimpleNamespace(name="OPT", mode="", sar=False, daylight=False, resolution=1.0)
    assert sight_pass(window, op, optical, (139.0, 35.0)).overlap is None


def test_local_metres_round_trip():
    origin = (139.75, 35.29)
    to_local = local_of(origin)
    x, y = to_local(139.7511, 35.2911)
    lon, lat = lon_lat_of(origin, x, y)
    assert (lon, lat) == pytest.approx((139.7511, 35.2911), abs=1e-9)
