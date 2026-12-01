"""
tools/osm_buildings.html（OSM 建物 3D 作成ツール）と tools/arcgis/import_buildings.py（表への取り込み）。

ツールの計算の部分（<script id="osm-lod-core">）を node で動かし、見本の OSM（data/osm/sample_overpass.json。
テストのために作ったもので OSM のデータではない）から建物のファイルを作る。それを取り込みスクリプトが表に書く形
（Esri JSON）にして、プラグインの見通しが読めること、取り込みスクリプトが担当の入れた開閉と紐付けを残すことを確かめる。
決めごと（tsudo 2026-11-29 の質問カード）: 高さは height → 階数×階の高さ → 種類の既定（推定は出典に）、
roof:shape のタグがなければ平らな箱、取り込みはスクリプトで表に入れる。
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from mikage.core import building_shape as bs
from mikage.core.buildings import DEFAULT_BUILDING_FIELDS, building_settings_of
from mikage.core.config import sight_with_buildings
from mikage.core.esri import EsriClient
from mikage.core.plan import sight_sky as sky
from mikage.core.plan.sight import window_text
from mikage.core.plan.sight_data import (
    DEFAULT_BUILDING3D_FIELDS, DEFAULT_OPENING_FIELDS, load_buildings, load_openings, opening_rect, unsaved_holes,
)
from mikage.tests.fake_esri import FakeEsri, FakeLayer

HERE = os.path.dirname(__file__)
HTML = os.path.join(HERE, "..", "..", "tools", "osm_buildings.html")
SAMPLE = os.path.join(HERE, "data", "osm", "sample_overpass.json")
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "tools", "arcgis")))

import import_buildings as ib  # noqa: E402

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node がない（ツールの計算は node で動かす）")
REST = "https://gis.example/arcgis/rest/services/Sight/FeatureServer"


def _core() -> str:
    html = open(HTML, encoding="utf-8").read()
    m = re.search(r'<script id="osm-lod-core">(.*?)</script>', html, re.S)
    assert m, "osm-lod-core のブロックがない"
    return m.group(1)


def run_core(js: str):
    """ツールの計算の部分のあとに js を足して node で動かし、console.log した JSON を返す。"""
    done = subprocess.run([NODE, "-"], input=_core() + "\n" + js, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _build(text: str) -> str:
    return (f"const data = OsmLod.parseAny({json.dumps(text)}); const r = OsmLod.buildAll(data, {{}});"
            "console.log(JSON.stringify({file: OsmLod.fileOf(r.buildings, {sourceDate: '2026-11-29', made: 'x'}), notes: r.notes,"
            " models: r.buildings.map(b => ({id: b.id, lod: b.lod, height: b.height, eave: b.eave, source: b.source,"
            " from: b.heightFrom, notes: b.notes}))}));")


@pytest.fixture(scope="module")
def made():
    if NODE is None:
        pytest.skip("node がない")
    return run_core(_build(open(SAMPLE, encoding="utf-8").read()))


def _local(b):
    return sky.local_of(b["faces"][0]["rings"][0][0][:2])


@needs_node
def test_the_sample_becomes_buildings_by_the_rules_on_the_cards(made):
    m = {x["id"]: x for x in made["models"]}
    assert sorted(m) == sorted(["OSM-w1001", "OSM-w1002", "OSM-w1003", "OSM-w1004", "OSM-w1007", "OSM-w1008", "OSM-w1009", "OSM-w1010",
                                "OSM-r2001"])
    # Heights: the tag, else the levels × 3 m, else the kind's; the guesses said in the source.
    assert (m["OSM-w1001"]["height"], m["OSM-w1001"]["source"]) == (6, "OSM（高さは階数から推定）")
    assert (m["OSM-w1007"]["height"], m["OSM-w1007"]["source"]) == (12, "OSM（高さは種類から推定）")
    assert (m["OSM-w1002"]["height"], m["OSM-w1002"]["eave"], m["OSM-w1002"]["source"]) == (8, 5, "OSM")
    assert m["OSM-w1003"]["source"] == "OSM（高さは階数から推定・屋根の高さは推定）" and m["OSM-w1003"]["eave"] == 3
    # Roofs only where roof:shape says (LOD2); doors make LOD3; the rest boxes (LOD1).
    assert {k: v["lod"] for k, v in m.items()} == {
        "OSM-w1001": 3, "OSM-w1002": 2, "OSM-w1003": 2, "OSM-w1004": 1, "OSM-w1007": 3, "OSM-w1008": 1, "OSM-w1009": 2, "OSM-w1010": 2,
        "OSM-r2001": 1}
    # The parts (20 m and 5 m) instead of their outline; the courtyard a hole in the roof and the floor.
    assert m["OSM-w1004"]["height"] == 20
    files = {b["id"]: b for b in made["file"]["buildings"]}
    roofs = [f for f in files["OSM-w1004"]["faces"] if f["kind"] == "roof"]
    assert sorted(round(f["rings"][0][0][2]) for f in roofs) == [5, 20]
    # The levels (building:levels) for the ledger.
    assert (files["OSM-w1001"]["levels"], files["OSM-w1003"]["levels"], files["OSM-w1002"]["levels"]) == (2, 1, None)
    school = files["OSM-r2001"]
    assert [len(f["rings"]) for f in school["faces"] if f["kind"] != "wall"] == [2, 2] and len(school["footprint"]) == 2
    # No roof:shape: a flat roof at the height.
    assert {p[2] for f in files["OSM-w1001"]["faces"] if f["kind"] == "roof" for r in f["rings"] for p in r} == {6}
    # The canopy (building=roof): its roof only.
    assert [f["kind"] for f in files["OSM-w1008"]["faces"]] == ["roof"]
    # The gabled roof: two slopes up to the ridge (8 m) from the eaves (5 m).
    house = [f for f in files["OSM-w1002"]["faces"] if f["kind"] == "roof"]
    assert len(house) == 2 and all(sorted({p[2] for p in f["rings"][0]}) == [5, 8] for f in house)
    assert made["file"]["format"] == "mikage-buildings" and made["file"]["sourceDate"] == "2026-11-29"


@needs_node
def test_the_ledgers_roof_makes_the_same_shape_in_mikage(made):
    """ROOF_SHAPE and ROOF_DIRECTION (tsudo 2026-11-30 「じゃおすすめで」): for a building of one volume on the ground, made again from them."""
    files = {b["id"]: b for b in made["file"]["buildings"]}
    assert {k: (v["roof"], v["roofDirection"]) for k, v in files.items()} == {
        "OSM-w1001": ("陸屋根", None), "OSM-w1002": ("切妻", None), "OSM-w1003": ("寄棟", None), "OSM-w1004": (None, None),
        "OSM-w1007": ("陸屋根", None), "OSM-w1008": (None, None), "OSM-w1009": ("片流れ", 180), "OSM-w1010": ("方形", None),
        "OSM-r2001": ("陸屋根", None)}
    for bid, b in files.items():
        if not b["roof"]:
            continue
        to = _local(b)
        outer, inners = bs.outline_rings([[to(*p) for p in r] for r in b["footprint"]])
        doors = []
        for o in made["file"]["openings"]:
            if o["building"] == bid:
                edge, t, width = bs.on_wall(outer, to(*o["line"][0]), to(*o["line"][1]))
                doors.append(bs.Door(o["id"], edge, t, width, o["top"], o["bottom"]))
        again = bs.volume_faces(outer, inners, 0.0, b["eave"], b["height"], bs.shape_key(b["roof"]), b["roofDirection"], doors)
        assert again.lod == b["lod"], bid
        # The same walls; the roof cut the same (its pieces may be joined otherwise: the ring starts elsewhere).
        walls = [f for f in b["faces"] if f["kind"] == "wall"]
        assert len([f for f in again.faces if f["kind"] == "wall"]) == len(walls), bid

        def roof_area(faces, local):
            return sum(abs(bs.area2([local(p)[:2] for p in f["rings"][0]])) for f in faces if f["kind"] == "roof")

        assert roof_area(again.faces, lambda p: p) == pytest.approx(roof_area(b["faces"], lambda p: to(p[0], p[1])), rel=0.005), bid
        for kind in ("roof", "wall"):
            zs = [p[2] for f in b["faces"] if f["kind"] == kind for r in f["rings"] for p in r]
            zs2 = [p[2] for f in again.faces if f["kind"] == kind for r in f["rings"] for p in r]
            assert (min(zs2), max(zs2)) == (pytest.approx(min(zs), abs=0.02), pytest.approx(max(zs), abs=0.02)), (bid, kind)
        holes = sum(len(f["rings"]) - 1 for f in b["faces"] if f["kind"] == "wall")
        assert len(again.placed) == holes, bid


@needs_node
def test_faces_are_flat_and_their_triangles_fill_them(made):
    for b in made["file"]["buildings"]:
        to = _local(b)
        for f in b["faces"]:
            rings = [np.array([[*to(p[0], p[1]), p[2]] for p in r]) for r in f["rings"]]
            n = sky.newell(rings[0])
            d = float(n @ rings[0][0])
            assert all(abs(float(n @ p) - d) < 0.02 for r in rings for p in r), (b["id"], f["kind"])
            # The triangles' area is the face's less its holes.
            pts = np.vstack(rings)
            tri = sum(0.5 * float(np.linalg.norm(np.cross(pts[j] - pts[i], pts[k] - pts[i]))) for i, j, k in f["triangles"])

            def area(r):
                return 0.5 * abs(float(n @ sum(np.cross(r[i], r[(i + 1) % len(r)]) for i in range(len(r)))))

            want = area(rings[0]) - sum(area(r) for r in rings[1:])
            assert tri == pytest.approx(want, rel=0.01, abs=0.05), (b["id"], f["kind"])
        # The footprint in Esri's turn: the outer ring clockwise.
        ring = b["footprint"][0]
        assert ib._area(ring) < 0


@needs_node
def test_entrances_on_a_wall_become_doors(made):
    doors = {o["building"]: o for o in made["file"]["openings"]}
    assert sorted(doors) == ["OSM-w1001", "OSM-w1007"]
    w = doors["OSM-w1001"]
    to = sky.local_of(w["line"][0])
    width = math.hypot(*to(*w["line"][1]))
    # entrance=service: 2.0 × 2.4 m on the east wall.
    assert (w["kind"], w["facing"], w["bottom"], w["top"], width) == ("扉", 90, 0, 2.4, pytest.approx(2.0, abs=0.02))
    assert w["id"].startswith("OSM-n") and "entrance=service" in w["note"]
    h = doors["OSM-w1007"]
    to = sky.local_of(h["line"][0])
    # A hangar's main door: the big one (10 × 6 m), on the north wall.
    assert (h["facing"], h["top"], math.hypot(*to(*h["line"][1]))) == (0, 6, pytest.approx(10.0, abs=0.02))
    walls = [f for b in made["file"]["buildings"] if b["id"] == "OSM-w1001" for f in b["faces"] if f["kind"] == "wall"]
    assert sorted(len(f["rings"]) for f in walls) == [1, 1, 1, 2]


def _xml(data: dict) -> str:
    """見本の JSON を OSM の XML に（XML の読み取りも同じ建物になること）。"""
    from xml.sax.saxutils import quoteattr

    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="test">']
    for e in data["elements"]:
        tags = "".join(f"<tag k={quoteattr(k)} v={quoteattr(v)}/>" for k, v in (e.get("tags") or {}).items())
        if e["type"] == "node":
            out.append(f'<node id="{e["id"]}" lat="{e["lat"]}" lon="{e["lon"]}"' + (f">{tags}</node>" if tags else "/>"))
        elif e["type"] == "way":
            out.append(f'<way id="{e["id"]}">' + "".join(f'<nd ref="{n}"/>' for n in e["nodes"]) + tags + "</way>")
        else:
            out.append(f'<relation id="{e["id"]}">' + "".join(
                f'<member type="{m["type"]}" ref="{m["ref"]}" role="{m["role"]}"/>' for m in e["members"]) + tags + "</relation>")
    return "\n".join(out + ["</osm>"])


@needs_node
def test_the_osm_xml_reads_the_same(made):
    data = json.load(open(SAMPLE, encoding="utf-8"))
    assert run_core(_build(_xml(data)))["file"] == made["file"]


@needs_node
def test_tags_and_the_query():
    got = run_core("console.log(JSON.stringify([OsmLod.length('12 m'), OsmLod.length('40 ft'), OsmLod.length('x'), OsmLod.count('3;4'),"
                   " OsmLod.direction('SE'), OsmLod.direction('200'), OsmLod.roofOf({'roof:shape': 'gambrel'}),"
                   " OsmLod.roofOf({'roof:shape': 'weird'}), OsmLod.overpassQuery(35.29, 139.75, 35.30, 139.76)]))")
    assert got[:6] == [12, pytest.approx(12.192), None, 3, 135, 200]
    assert got[6]["shape"] == "gabled" and got[6]["approx"] and got[7]["shape"] == "flat" and got[7]["unknown"]
    q = got[8]
    assert q.startswith("[out:json]") and '(35.2900000,139.7500000,35.3000000,139.7600000)' in q and 'way["building:part"]' in q


def _multipatch_json(b: dict, form: str, base: float = 0.0) -> dict:
    """サービスが返しうるマルチパッチの Esri JSON（面ごとの輪・外側と内側の輪のパーツ・三角形のパーツ）。プラグインはどれも読む。"""
    sr = {"wkid": 4326}
    lifted = lambda ring: [[p[0], p[1], float(p[2]) + base] for p in ring]  # noqa: E731
    if form == "rings":
        return {"hasZ": True, "rings": [ib._closed(lifted(r)) for f in b["faces"] for r in f["rings"]], "spatialReference": sr}
    if form == "parts":
        parts = [{"type": "esriPatchTypeOuterRing" if i == 0 else "esriPatchTypeInnerRing", "points": ib._closed(lifted(r))}
                 for f in b["faces"] for i, r in enumerate(f["rings"])]
        return {"hasZ": True, "parts": parts, "spatialReference": sr}
    pts = []
    for f in b["faces"]:
        flat = lifted([p for r in f["rings"] for p in r])
        for t in f["triangles"]:
            pts += [flat[t[0]], flat[t[1]], flat[t[2]]]
    return {"hasZ": True, "parts": [{"type": "esriPatchTypeTriangles", "points": pts}], "spatialReference": sr}


def _fake_service(file: dict, form: str):
    """サービスが返す形（Esri JSON）で、建物と口を偽のサービスに入れる。"""
    fake = FakeEsri()
    S, D, T, I = "esriFieldTypeString", "esriFieldTypeDouble", "esriFieldTypeDate", "esriFieldTypeSmallInteger"
    types = {n: S for n in DEFAULT_OPENING_FIELDS.values()}
    types.update(FACING_AZIMUTH=D, BOTTOM_HEIGHT_M=D, TOP_HEIGHT_M=D, STATE_DATE=T)
    fake.add_layer(f"{REST}/0", FakeLayer(types, "esriGeometryPolyline"))
    types = {n: S for n in DEFAULT_BUILDING_FIELDS.values()}
    types.update(HEIGHT_M=D, EAVE_HEIGHT_M=D, BASE_ELEVATION=D, SOURCE_DATE=T, STATE_DATE=T, LEVELS=I)
    fake.add_layer(f"{REST}/2", FakeLayer(types, "esriGeometryPolygon"))
    types = {n: S for n in DEFAULT_BUILDING3D_FIELDS.values()}
    types.update(LOD=I, BASE_ELEVATION=D, SOURCE_DATE=T)
    fake.add_layer(f"{REST}/3", FakeLayer(types, "esriGeometryMultiPatch"))
    fp, b3, op = ib._fields(ib.LEDGER), ib._fields(ib.BUILDING3D), ib._fields(ib.OPENING)
    for b in file["buildings"]:
        fake.layers[f"{REST}/2"].add({fp["id"]: b["id"], fp["height"]: b["height"], fp["base"]: 0.0, fp["state"]: ib.kind_state(b)},
                                     ib.footprint_json(b))
        fake.layers[f"{REST}/3"].add({b3["id"]: b["id"], b3["lod"]: b["lod"], b3["base"]: 0.0}, _multipatch_json(b, form))
    for o in file["openings"]:
        fake.layers[f"{REST}/0"].add({op["id"]: o["id"], op["kind"]: o["kind"], op["building"]: o["building"], op["facing"]: o["facing"],
                                      op["bottom"]: o["bottom"], op["top"]: o["top"], op["state"]: "不明"}, ib.opening_json(o))
    problems = []
    settings = sight_with_buildings(None, building_settings_of({"url": f"{REST}/2", "threeD": f"{REST}/3", "openings": f"{REST}/0"}, problems))
    assert problems == []
    return EsriClient(fake), settings


@needs_node
@pytest.mark.parametrize("form", ["rings", "parts", "triangles"])
def test_the_plugin_reads_the_buildings_as_the_import_writes_them(made, form):
    file = made["file"]
    client, settings = _fake_service(file, form)
    warehouse = next(b for b in file["buildings"] if b["id"] == "OSM-w1001")
    # A point in the warehouse, 5 m in from its east door.
    centre = ib.centre_of(warehouse)
    at = sky.lon_lat_of(centre, 15.0, 0.0)
    got = load_buildings(client, settings, at)
    assert got.text == "3D で 9 棟" and got.problems == []
    assert next(b for b in got.buildings if b.id == "OSM-w1001").top == pytest.approx(6.0)
    # The doors are holes in the 3D, each also an opening in the table: listed once (as the opening).
    assert sorted((h.building, h.label) for h in got.holes) == [("OSM-w1001", "東の壁"), ("OSM-w1007", "北の壁")]
    openings = load_openings(client, settings, at)
    assert {o.building for o in openings} == {"OSM-w1001", "OSM-w1007"}
    assert unsaved_holes(got.holes, openings, at) == []
    assert len(unsaved_holes(got.holes, [], at)) == 2
    # Through the east door (2 m wide, 2.4 m high, 5 m away) at 1.5 m: low to the east, less the gabled house (8 m) beyond it.
    door = next(o for o in openings if o.building == "OSM-w1001")
    window = sky.window_of(got.buildings, 1.5, opening_rect(door, at), got.text)
    assert window.own == "OSM-w1001" and window_text(window) == "方位 79〜83°・97〜101°・入射角 80〜90°"


def test_the_import_reads_only_its_own_files(tmp_path):
    good = {"format": "mikage-buildings", "version": 1, "buildings": [
        {"id": "A", "footprint": [[[0, 0], [0, 1], [1, 1], [1, 0]]], "faces": [{"kind": "roof", "rings": [[[0, 0, 1]]], "triangles": []}]}],
        "openings": [{"id": "D", "building": "A", "line": [[0, 0], [0, 1]]}]}
    p = tmp_path / "b.json"
    p.write_text(json.dumps(good), encoding="utf-8")
    assert ib.read_file(str(p))["buildings"][0]["id"] == "A"
    for bad, why in ((dict(good, format="x"), "format"), (dict(good, version=2), "新しい版"),
                     (dict(good, buildings=good["buildings"] * 2), "重なって"),
                     (dict(good, openings=[{"id": "D", "building": "Z", "line": [[0, 0], [0, 1]]}]), "口")):
        with pytest.raises(ValueError, match=why):
            ib.check_file(bad)


def test_utm_and_obj():
    # Against PROJ (EPSG:32654 / 32756).
    x, y = ib.utm(139.755, 35.295, 54)
    assert (x, y) == (pytest.approx(386797.9446, abs=0.002), pytest.approx(3906468.9278, abs=0.002))
    x, y = ib.utm(151.2, -33.87, 56)
    assert (x, y) == (pytest.approx(333510.6501, abs=0.002), pytest.approx(6250800.2412, abs=0.002))
    assert (ib.utm_zone(139.755), ib.utm_zone(-0.1), ib.utm_zone(179.9)) == (54, 30, 60)
    b = {"id": "A", "faces": [{"rings": [[[139.755, 35.295, 0], [139.7551, 35.295, 0], [139.7551, 35.2951, 0]]], "triangles": [[0, 1, 2]]}]}
    text = ib.obj_of(b, 10.0, 54)
    assert text.count("\nv ") == 3 and text.count("\nf ") == 1 and " 10.000" in text and "f 1 2 3" in text


def test_links_by_the_building_centre():
    b = {"id": "B", "footprint": [[[0, 0], [0, 2], [2, 2], [2, 0]]]}
    assert ib.centre_of(b) == pytest.approx((1, 1))
    ring = [[-1, -1], [3, -1], [3, 3], [-1, 3], [-1, -1]]
    hole = [[0.5, 0.5], [1.5, 0.5], [1.5, 1.5], [0.5, 1.5], [0.5, 0.5]]
    assert ib.links_of([b], [("NA-1", [ring]), ("NA-2", [[[5, 5], [6, 5], [6, 6], [5, 5]]]), ("NA-3", [ring, hole])]) == [("B", "NA-1")]


# ---- 偽の ArcPy（取り込みの手順を確かめる） ----
class _Geom:
    def __init__(self, kind, points, js):
        self.type, self.pointCount, self.JSON = kind, len(points), js
        zs = [p[2] for p in points if len(p) > 2] or [0.0]
        self.extent = SimpleNamespace(ZMin=min(zs), ZMax=max(zs))
        self.spatialReference = SimpleNamespace(factoryCode=4326)


class _Cursor:
    oids = iter(range(1, 10 ** 9))

    def __init__(self, rows, fields, where=None, refuse=None):
        self.rows, self.fields, self.refuse = rows, fields, refuse
        self.picked = [r for r in rows if _matches(r, where)]
        self.deleted, self.current = [], None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        for r in self.deleted:
            self.rows.remove(r)

    def __iter__(self):
        for r in self.picked:
            self.current = r
            yield [r.get(f) for f in self.fields]

    def updateRow(self, row):  # noqa: N802
        self.current.update(dict(zip(self.fields, row)))
        if self.current.get("SHAPE@") is not None:
            self.current["SHAPE@JSON"] = json.dumps(self.current["SHAPE@"].JSON)

    def deleteRow(self):  # noqa: N802
        self.deleted.append(self.current)

    def insertRow(self, row):  # noqa: N802
        r = dict(zip(self.fields, row))
        if self.refuse:
            self.refuse(r)
        if "SHAPE@" in r and r["SHAPE@"] is not None:
            r["SHAPE@JSON"] = json.dumps(r["SHAPE@"].JSON)
        r["OID@"] = next(self.oids)
        self.rows.append(r)
        return r["OID@"]


def _matches(row, where) -> bool:
    if not where:
        return True
    for clause in where.split(" AND "):
        m = re.match(r"(\w+) IN \((.*)\)$", clause.strip())
        if m:
            values = re.findall(r"'((?:[^']|'')*)'", m.group(2))
            if str(row.get(m.group(1))) not in [v.replace("''", "'") for v in values]:
                return False
            continue
        m = re.match(r"(\w+) LIKE '((?:[^']|'')*)'$", clause.strip())
        if m:
            pattern = re.escape(m.group(2).replace("''", "'")).replace("%", ".*")
            if not re.fullmatch(pattern, str(row.get(m.group(1)))):
                return False
            continue
        m = re.match(r"(\w+) = '((?:[^']|'')*)'$", clause.strip())
        assert m, clause
        if str(row.get(m.group(1))) != m.group(2).replace("''", "'"):
            return False
    return True


def read_multipatch_shapefile(path):
    """シェープファイル（Esri Shapefile Technical Description の MultiPatch）を仕様どおりに読む: [(IDX, パーツ [(種類, [(x, y, z)])])]。"""
    import struct

    shp = open(path, "rb").read()
    assert struct.unpack(">i", shp[:4])[0] == 9994 and struct.unpack("<2i", shp[28:36]) == (1000, 31)
    assert struct.unpack(">i", shp[24:28])[0] * 2 == len(shp)
    records, offsets, i = [], [], 100
    while i < len(shp):
        number, words = struct.unpack(">2i", shp[i:i + 8])
        assert number == len(records) + 1
        offsets.append((i // 2, words))
        c = shp[i + 8:i + 8 + 2 * words]
        i += 8 + 2 * words
        if struct.unpack("<i", c[:4])[0] == 0:
            records.append([])
            continue
        kind, x0, y0, x1, y1, nparts, npts = struct.unpack("<i4d2i", c[:44])
        assert kind == 31
        starts = struct.unpack(f"<{nparts}i", c[44:44 + 4 * nparts])
        types = struct.unpack(f"<{nparts}i", c[44 + 4 * nparts:44 + 8 * nparts])
        o = 44 + 8 * nparts
        xy = struct.unpack(f"<{2 * npts}d", c[o:o + 16 * npts])
        o += 16 * npts
        zmin, zmax = struct.unpack("<2d", c[o:o + 16])
        zs = struct.unpack(f"<{npts}d", c[o + 16:o + 16 + 8 * npts])
        assert o + 16 + 8 * npts == len(c)  # no M
        assert (x0, y0, x1, y1, zmin, zmax) == (min(xy[::2]), min(xy[1::2]), max(xy[::2]), max(xy[1::2]), min(zs), max(zs))
        ends = list(starts[1:]) + [npts]
        records.append([(types[k], [(xy[2 * j], xy[2 * j + 1], zs[j]) for j in range(starts[k], ends[k])]) for k in range(nparts)])
    stem = os.path.splitext(path)[0]
    shx = open(stem + ".shx", "rb").read()
    assert shx[:24] == shp[:24] and shx[28:100] == shp[28:100] and struct.unpack(">i", shx[24:28])[0] * 2 == len(shx)
    assert [struct.unpack(">2i", shx[100 + 8 * k:108 + 8 * k]) for k in range(len(records))] == offsets
    dbf = open(stem + ".dbf", "rb").read()
    count, head, size = struct.unpack("<IHH", dbf[4:12])
    assert count == len(records) and dbf[32:35] == b"IDX" and dbf[43:44] == b"N" and dbf[head - 1:head] == b"\r" and dbf[-1:] == b"\x1a"
    idx = [int(dbf[head + k * size + 1:head + (k + 1) * size]) for k in range(count)]
    return list(zip(idx, records))


def _arcpy(tables: dict, refuse=None, shapes=None, workspace="C:\\gis\\test.gdb", python_multipatch=True):
    """
    偽の ArcPy。refuse(path, row) は表が行を断る（例外。追加 Append は 1 行でも断られれば何も入れない）。
    shapes: パス → 形状の種類（表と違う形状の表）。python_multipatch=False: カーソルがマルチパッチの形（SHAPE@）を
    読めず入れられない ArcPy（2026-12-01 tsudo の Pro 3.3.2「unsupported ジオメトリ」）。
    """
    shapes = shapes or {}
    shapefiles = []
    columns: dict = {}  # 一時の表 → 列
    appended = []

    def no_multipatch(path, fields):
        if not python_multipatch and "SHAPE@" in fields and any(isinstance(r.get("SHAPE@"), _Geom) and r["SHAPE@"].type == "multipatch"
                                                                for r in tables.get(path, [])):
            raise RuntimeError("unsupported geometry type")

    def fields_of(path):
        if path in columns:
            return list(columns[path])
        return [f.name for f in schema_fields(path)]

    def as_shape(js, esri):
        # Like ArcPy: points, multipoints, lines and polygons only.
        assert esri
        if "paths" in js:
            return _Geom("polyline", [p for path in js["paths"] for p in path], js)
        if "rings" in js:
            return _Geom("polygon", [p for r in js["rings"] for p in r], js)
        raise RuntimeError("Unsupported geometry type")

    def search(path, fields, where=None, spatial_reference=None):
        if path.lower().endswith(".shp"):
            shapefiles.append(path)
            rows = []
            for idx, parts in read_multipatch_shapefile(path):
                pts = [p for _kind, ring in parts for p in ring]
                js = {"hasZ": True, "parts": [{"type": "esriPatchTypeOuterRing" if kind == ib.OUTER_RING else "esriPatchTypeInnerRing",
                                               "points": [list(p) for p in ring]} for kind, ring in parts], "spatialReference": {"wkid": 4326}}
                rows.append({"IDX": idx, "SHAPE@": _Geom("multipatch", pts, js) if pts else None})
            return _Cursor(rows, fields)
        no_multipatch(path, fields)
        return _Cursor(tables[path], fields, where)

    def insert(path, fields):
        def check(r):
            if not python_multipatch and isinstance(r.get("SHAPE@"), _Geom) and r["SHAPE@"].type == "multipatch":
                raise RuntimeError("unsupported geometry type")
            if refuse:
                refuse(path, r)
        return _Cursor(tables[path], fields, refuse=check)

    def append(inputs, target, schema_type="TEST", *a, **kw):
        assert schema_type == "NO_TEST"
        source = inputs[0] if isinstance(inputs, list) else inputs
        if source.lower().endswith(".shp"):
            shapefiles.append(source)
            rows = []
            for idx, parts in read_multipatch_shapefile(source):
                pts = [p for _kind, ring in parts for p in ring]
                js = {"hasZ": True, "parts": [{"type": "esriPatchTypeOuterRing" if kind == ib.OUTER_RING else "esriPatchTypeInnerRing",
                                               "points": [list(p) for p in ring]} for kind, ring in parts], "spatialReference": {"wkid": 4326}}
                rows.append({"IDX": idx, "SHAPE@": _Geom("multipatch", pts, js) if pts else None})
        else:
            rows = tables[source]
        keep = {n.upper() for n in fields_of(target)}
        new = []
        for r in rows:
            row = {k: v for k, v in r.items() if k.upper() in keep or k == "SHAPE@"}
            if row.get("SHAPE@") is not None:
                row["SHAPE@JSON"] = json.dumps(row["SHAPE@"].JSON)
            if refuse:
                refuse(target, row)
            new.append(row)
        for row in new:
            row["OID@"] = next(_Cursor.oids)
        tables[target].extend(new)
        appended.append((source, target))

    def add_field(path, name, kind, field_length=None, **kw):
        assert path in columns and name not in columns[path]
        columns[path].append(name)

    def import_3d(folder, out, how, sr, up, kind):
        # 3D ファイルのインポート: 1 ファイル 1 行（ファイル名の列）、形は OBJ の点（z はそのまま）。
        assert (how, up, kind) == ("ONE_FILE_ONE_FEATURE", "Z_IS_UP", "OBJ")
        rows = []
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding="ascii") as f:
                lines = f.read().splitlines()
            pts = [tuple(float(v) for v in x.split()[1:4]) for x in lines if x.startswith("v ")]
            faces = [[int(v) - 1 for v in x.split()[1:4]] for x in lines if x.startswith("f ")]
            assert faces and all(0 <= i < len(pts) for f in faces for i in f)
            js = {"hasZ": True, "parts": [{"type": "esriPatchTypeTriangles", "points": [list(pts[i]) for i in f]} for f in faces]}
            rows.append({"FILE_NAME": name, "SHAPE@": _Geom("multipatch", pts, js)})
        tables[out] = rows
        columns[out] = ["FILE_NAME"]

    def describe(p):
        if p == workspace:
            return SimpleNamespace(workspaceType="LocalDatabase", connectionProperties=None)
        t = _table(p)
        shape = shapes.get(p, t.geometry.title() if t.geometry else None)
        return SimpleNamespace(spatialReference=SimpleNamespace(factoryCode=4326, name="GCS_WGS_1984"), isVersioned=False,
                               editorTrackingEnabled=False, **({"shapeType": shape} if shape else {}))

    def create(gdb, name, kind, **kw):
        assert kind == "MULTIPATCH" and kw.get("has_z") == "ENABLED"
        tables[os.path.join(gdb, name)] = []
        columns[os.path.join(gdb, name)] = []

    def delete(path):
        tables.pop(path, None)
        columns.pop(path, None)

    edits = []

    class Editor:
        def __init__(self, ws):
            edits.append(("open", ws))

        def __getattr__(self, name):
            return lambda *a: edits.append((name,) + a)

    def update(path, fields, where=None):
        no_multipatch(path, fields)
        return _Cursor(tables[path], fields, where)

    da = SimpleNamespace(SearchCursor=search, UpdateCursor=update, InsertCursor=insert, Editor=Editor)
    return SimpleNamespace(
        AsShape=as_shape, Exists=lambda p: p in tables, da=da, SpatialReference=lambda code: SimpleNamespace(factoryCode=code),
        Describe=describe, ListFields=lambda p: [SimpleNamespace(name=n, type="String", length=255) for n in fields_of(p)],
        env=SimpleNamespace(scratchGDB="C:\\temp\\scratch.gdb"),
        management=SimpleNamespace(CreateFeatureclass=create, Delete=delete, Append=append, AddField=add_field),
        ddd=SimpleNamespace(Import3DFiles=import_3d), CheckExtension=lambda name: "Available", CheckOutExtension=lambda name: None,
        shapefiles=shapefiles, edits=edits, appended=appended,
    )


def _table(path):
    name = path.rsplit("\\", 1)[-1]
    return next(t for t in ib.schema.TABLES if t.name == name)


def schema_fields(path):
    t = _table(path)
    return list(t.fields) + (list(ib.schema.EDIT_FIELDS) if t.writable else [])


def _box(cx, cy, half=0.0003):
    return [[cx - half, cy - half], [cx - half, cy + half], [cx + half, cy + half], [cx + half, cy - half], [cx - half, cy - half]]


@needs_node
def test_the_import_writes_the_tables_and_keeps_what_people_set(made):
    ws = "C:\\gis\\test.gdb"
    tables = {f"{ws}\\{t}": [] for t in (ib.LEDGER, ib.CHANGE, ib.BUILDING3D, ib.OPENING, ib.AREA_LINK, ib.NAMED_AREA, ib.CATEGORY)}
    file = json.loads(json.dumps(made["file"]))
    warehouse = next(b for b in file["buildings"] if b["id"] == "OSM-w1001")
    cx, cy = ib.centre_of(warehouse)
    tables[f"{ws}\\{ib.NAMED_AREA}"].append({"NAMED_AREA_ID": "NA-000102", "SHAPE@JSON": json.dumps({"rings": [_box(cx, cy)]})})
    # The uses: the named areas' categories, matched by their English name (an inactive one not).
    tables[f"{ws}\\{ib.CATEGORY}"] += [{"CATEGORY_ID": "WAREHOUSE", "CATEGORY_NAME_EN": "Warehouse", "ACTIVE": 1},
                                       {"CATEGORY_ID": "HANGAR", "CATEGORY_NAME_EN": "hangar", "ACTIVE": 0},
                                       {"CATEGORY_ID": "SCHOOL", "CATEGORY_NAME_EN": "school", "ACTIVE": 1}]
    # A link put in by hand before: kept.
    tables[f"{ws}\\{ib.AREA_LINK}"].append({"BUILDING_ID": "OSM-w1001", "NAMED_AREA_ID": "NA-000101", "LINK_KIND": "関連", "SOURCE": "手入力"})
    arcpy = _arcpy(tables)
    logged = []
    counts = ib.import_file(arcpy, file, ws, log=logged.append)
    # The 3D through a multipatch shapefile (ArcPy's AsShape makes no multipatch), read back and deleted.
    assert counts["method"] == "shapefile" and counts["shapes3d"] == 9 and any("shapefile: ○" in x for x in logged)
    assert len(arcpy.shapefiles) == 1 and not os.path.exists(os.path.dirname(arcpy.shapefiles[0]))
    assert counts["buildings3dAdded"] == 9 and counts.get("buildings3dFailed") == 0
    ledger, changes, b3, op = (tables[f"{ws}\\{t}"] for t in (ib.LEDGER, ib.CHANGE, ib.BUILDING3D, ib.OPENING))
    assert len(ledger) == 9 and len(b3) == 9 and len(op) == 2 and counts["ledgerAdded"] == 9 and counts["categories"] == 2
    row = next(r for r in ledger if r["BUILDING_ID"] == "OSM-w1001")
    assert (row["BUILDING_NAME"], row["CATEGORY_ID"], row["BUILDING_STATE"], row["HEIGHT_M"], row["LEVELS"], row["HEIGHT_SOURCE"],
            row["SOURCE"], row["SOURCE_DATE"].year, row["SHAPE@"].type, row["CREATED_USER"] != "") == (
        "第1倉庫", "WAREHOUSE", "使用中", 6, 2, "OSM（高さは階数から推定）", "OSM", 2026, "polygon", True)
    # The roof for MIKAGE to make the shape from (one volume on the ground only).
    roofs = {r["BUILDING_ID"]: (r["ROOF_SHAPE"], r["ROOF_DIRECTION"]) for r in ledger}
    assert (roofs["OSM-w1002"], roofs["OSM-w1009"], roofs["OSM-w1004"], roofs["OSM-w1008"]) == (
        ("切妻", None), ("片流れ", 180), (None, None), (None, None))
    uses = {r["BUILDING_ID"]: r["CATEGORY_ID"] for r in ledger}
    assert uses["OSM-w1007"] is None and uses["OSM-r2001"] == "SCHOOL"
    # One change row a building added, from the import.
    assert len(changes) == 9 and {c["FIELD_NAME"] for c in changes} == {"ADDED"}
    assert {c["CHANGE_SOURCE"] for c in changes} == {"取り込み（OSM 2026-11-29）"}
    assert next(c for c in changes if c["BUILDING_ID"] == "OSM-w1001")["NEW_VALUE"] == "第1倉庫"
    assert {r["LOD"] for r in b3} == {1, 2, 3} and all(r["SHAPE@"].type == "multipatch" for r in b3)
    door = next(r for r in op if r["BUILDING_ID"] == "OSM-w1001")
    assert (door["OPEN_STATE"], door["OPENING_KIND"], door["TOP_HEIGHT_M"], door["CREATED_USER"] != "") == ("不明", "扉", 2.4, True)
    links = tables[f"{ws}\\{ib.AREA_LINK}"]
    assert sorted((r["BUILDING_ID"], r["NAMED_AREA_ID"], r["SOURCE"]) for r in links) == [
        ("OSM-w1001", "NA-000101", "手入力"), ("OSM-w1001", "NA-000102", ib.AUTO_LINK)]
    # Again with nothing changed: nothing to put right.
    counts = ib.import_file(arcpy, file, ws, log=logged.append, dry_run=True)
    assert (counts["ledgerNew"], counts["ledgerChanged"], counts["keptByHand"]) == (0, 0, 0)
    # Someone put the warehouse's height right from an image (marked as edited by hand) and wrote a note, and checked the door
    # (開) and named it. OSM's house is taller now and its outline moved; a building in the area no longer in OSM.
    row.update(HEIGHT_M=7.5, MANUAL_FIELDS="HEIGHT_M", NOTE="影から 7.5 m")
    door.update(OPEN_STATE="開", OPENING_NAME="東の搬入口", STATE_SOURCE="画像 2026-11-28")
    house = next(b for b in file["buildings"] if b["id"] == "OSM-w1002")
    house["height"] = 9
    house["footprint"] = [[[p[0] + 0.00001, p[1]] for p in r] for r in house["footprint"]]
    old_house = next(r for r in ledger if r["BUILDING_ID"] == "OSM-w1002")["SHAPE@JSON"]
    ledger.append({"BUILDING_ID": "OSM-w9999", "BUILDING_STATE": "使用中", "SHAPE@JSON": json.dumps({"rings": [_box(cx, cy, 0.00005)]})})
    ledger.append({"BUILDING_ID": "OSM-w8888", "BUILDING_STATE": "使用中", "SHAPE@JSON": json.dumps({"rings": [_box(cx + 1, cy, 0.00005)]})})
    pts = [p for b in file["buildings"] for r in b["footprint"] for p in r]
    file["bbox"] = {"s": min(p[1] for p in pts), "w": min(p[0] for p in pts), "n": max(p[1] for p in pts), "e": max(p[0] for p in pts)}
    logged.clear()
    before = len(changes)
    counts = ib.import_file(arcpy, file, ws, log=logged.append)
    assert (len(ledger), len(b3), len(op)) == (11, 9, 2)
    assert (row["HEIGHT_M"], row["MANUAL_FIELDS"], row["NOTE"]) == (7.5, "HEIGHT_M", "影から 7.5 m") and counts["keptByHand"] == 1
    assert counts["ledgerChanged"] == 1 and counts["ledgerUpdated"] == 1
    new = changes[before:]
    assert sorted((c["BUILDING_ID"], c["FIELD_NAME"], c["OLD_VALUE"], c["NEW_VALUE"][:2]) for c in new) == [
        ("OSM-w1002", "HEIGHT_M", "8", "9"), ("OSM-w1002", "SHAPE", ib.outline_text(json.loads(old_house)["rings"]), "面積")]
    # The outline before kept as the change's shape.
    shape_row = next(c for c in new if c["FIELD_NAME"] == "SHAPE")
    assert ib.same_outline(shape_row["SHAPE@"].JSON["rings"], json.loads(old_house)["rings"])
    assert ib.same_outline(json.loads(next(r for r in ledger if r["BUILDING_ID"] == "OSM-w1002")["SHAPE@JSON"])["rings"], house["footprint"])
    # The building no longer in OSM is listed, not deleted (the one outside the area not at all).
    assert counts["notInFile"] == 1 and any("OSM-w9999" in x and "OSM-w8888" not in x for x in logged)
    door = next(r for r in op if r["BUILDING_ID"] == "OSM-w1001")
    assert (door["OPEN_STATE"], door["OPENING_NAME"], door["STATE_SOURCE"]) == ("開", "東の搬入口", "画像 2026-11-28")
    assert counts["openingsUpdated"] == 2 and counts["openingsAdded"] == 0
    assert len(links) == 2 and counts["linksReplaced"] == 1 and counts["linksKeptByHand"] == 1
    # A building now under construction in OSM: its state follows (not edited by hand).
    house["kind"] = "construction"
    before = len(changes)
    ib.import_file(arcpy, file, ws, log=logged.append)
    assert next(r for r in ledger if r["BUILDING_ID"] == "OSM-w1002")["BUILDING_STATE"] == "建設中"
    # (Its 状態の確認日 already the file's day: one row.)
    assert [(c["BUILDING_ID"], c["FIELD_NAME"], c["OLD_VALUE"], c["NEW_VALUE"]) for c in changes[before:]] == [
        ("OSM-w1002", "BUILDING_STATE", "使用中", "建設中")]
    # Without the 3D table: the rest still goes in, said in the log.
    del tables[f"{ws}\\{ib.BUILDING3D}"]
    logged.clear()
    counts = ib.import_file(arcpy, file, ws, log=logged.append, dry_run=True)
    assert any(ib.BUILDING3D in x for x in logged) and counts["shapes3d"] == 0 and counts["links"] == 1


# ---- 3D の書き込み・止まったとき・--check（2026-11-30 tsudo「SDE 書き込みツール、unsupported ジオメトリタイプエラー」） ----
def _empty_tables(ws):
    return {f"{ws}\\{t}": [] for t in ib.ALL_TABLES}


def _snapshot(tables):
    return {p: [sorted((k, str(v)) for k, v in r.items() if k != "SHAPE@") for r in rows] for p, rows in tables.items()}


@needs_node
def test_the_multipatch_shapefile_is_as_the_spec_says(made, tmp_path):
    file = made["file"]
    warehouse = next(b for b in file["buildings"] if b["id"] == "OSM-w1001")
    parts = ib.patches_of(warehouse, 10.0)
    # A face a ring (outer), the east door a hole of its wall (inner, the other way round), closed, lifted by the base.
    assert [k for k, _ in parts] == [ib.OUTER_RING] * 3 + [ib.INNER_RING] + [ib.OUTER_RING] * 3
    assert all(ring[0] == ring[-1] and len(ring) == 5 for _, ring in parts)
    wall, door = (np.array(ib._normal(ring[:-1])) for _, ring in parts[2:4])
    assert wall @ door < 0
    lo, hi = ib.z_range(warehouse)
    assert (min(p[2] for _, r in parts for p in r), max(p[2] for _, r in parts for p in r)) == (lo + 10, hi + 10)
    # A hole the same way round as its face is turned.
    face = {"faces": [{"rings": [[[0, 0, 0], [0.001, 0, 0], [0.001, 0.001, 0], [0, 0.001, 0]],
                                 [[0.0002, 0.0002, 0], [0.0004, 0.0002, 0], [0.0004, 0.0004, 0], [0.0002, 0.0004, 0]]]}]}
    (_, outer), (_, inner) = ib.patches_of(face)
    assert np.array(ib._normal(outer[:-1])) @ np.array(ib._normal(inner[:-1])) < 0
    # Too few points: the ring skipped (the face with it).
    assert ib.patches_of({"faces": [{"rings": [[[0, 0, 0], [1, 0, 0]], [[0, 0, 0], [1, 0, 0], [1, 1, 0]]]}]}) == []
    records = [ib.patches_of(b) for b in file["buildings"]] + [[]]
    path = str(tmp_path / "mp.shp")
    ib.write_multipatch_shapefile(path, records)
    got = read_multipatch_shapefile(path)
    assert [i for i, _ in got] == list(range(len(records)))
    assert [[(k, [tuple(p) for p in r]) for k, r in parts] for _, parts in got] == [
        [(k, [tuple(p) for p in r]) for k, r in parts] for parts in records]
    assert open(str(tmp_path / "mp.prj"), encoding="ascii").read().startswith('GEOGCS["GCS_WGS_1984"')


@needs_node
def test_the_multipatch_shapefile_reads_in_pyshp(made, tmp_path):
    shapefile = pytest.importorskip("shapefile")
    records = [ib.patches_of(b) for b in made["file"]["buildings"]]
    ib.write_multipatch_shapefile(str(tmp_path / "mp.shp"), records)
    r = shapefile.Reader(str(tmp_path / "mp.shp"))
    assert r.shapeType == shapefile.MULTIPATCH and len(r) == len(records)
    for k, parts in enumerate(records):
        s = r.shape(k)
        assert list(s.partTypes) == [kind for kind, _ in parts] and len(s.points) == sum(len(ring) for _, ring in parts)
        assert r.record(k)[0] == k


@needs_node
def test_a_3d_the_table_refuses_is_left_and_the_rest_goes_in(made):
    ws = "C:\\gis\\test.gdb"
    tables = _empty_tables(ws)
    file = json.loads(json.dumps(made["file"]))
    ib.import_file(_arcpy(tables), file, ws, log=[].append)
    b3 = tables[f"{ws}\\{ib.BUILDING3D}"]
    before = {r["BUILDING_ID"]: r["OID@"] for r in b3}

    def refuse(path, row):
        if path.endswith(ib.BUILDING3D) and row["BUILDING_ID"] == "OSM-w1002":
            raise RuntimeError("unsupported geometry type")

    logged = []
    counts = ib.import_file(_arcpy(tables, refuse), file, ws, log=logged.append)
    after = {r["BUILDING_ID"]: r["OID@"] for r in b3}
    # The house keeps its 3D from before; the others' replaced.
    assert len(b3) == 9 and after["OSM-w1002"] == before["OSM-w1002"]
    assert all(after[k] != before[k] for k in after if k != "OSM-w1002")
    assert (counts["buildings3dAdded"], counts["buildings3dReplaced"], counts["buildings3dFailed"]) == (8, 8, 1)
    assert any("3D を入れられなかった建物 1 棟" in x and "OSM-w1002: RuntimeError: unsupported geometry type" in x for x in logged)
    # The table takes no 3D at all: given up after a few, the rest of the import done.
    logged.clear()
    ledger = tables[f"{ws}\\{ib.LEDGER}"]
    next(b for b in file["buildings"] if b["id"] == "OSM-w1002")["height"] = 9
    counts = ib.import_file(_arcpy(tables, lambda path, row: (_ for _ in ()).throw(RuntimeError("unsupported geometry type"))
                                   if path.endswith(ib.BUILDING3D) else None), file, ws, log=logged.append)
    assert {r["BUILDING_ID"]: r["OID@"] for r in b3} == after
    assert counts["buildings3dAdded"] == 0 and counts["buildings3dFailed"] == 9
    assert any(f"残り {9 - ib.GIVE_UP} 棟は試していない" in x for x in logged)
    assert next(r for r in ledger if r["BUILDING_ID"] == "OSM-w1002")["HEIGHT_M"] == 9


@needs_node
def test_a_table_of_another_shape_is_not_written(made):
    ws = "C:\\gis\\test.gdb"
    tables = _empty_tables(ws)
    logged = []
    counts = ib.import_file(_arcpy(tables, shapes={f"{ws}\\{ib.BUILDING3D}": "Polygon"}), made["file"], ws, log=logged.append)
    assert tables[f"{ws}\\{ib.BUILDING3D}"] == [] and "method" not in counts and len(tables[f"{ws}\\{ib.LEDGER}"]) == 9
    assert any("TBL_BUILDING_3D（建物の 3D）: 形状がポリゴン（マルチパッチのはず" in x for x in logged)


@needs_node
def test_a_stop_says_which_table_and_undoes_the_edit(made):
    ws = "C:\\gis\\connections\\mikage_owner.sde"
    tables = _empty_tables(ws)

    def refuse(path, row):
        if path.endswith("\\" + ib.LEDGER):
            raise RuntimeError("ORA-01031: insufficient privileges")

    arcpy = _arcpy(tables, refuse, workspace=ws)
    with pytest.raises(ib.StepError, match=r"TBL_BUILDING（建物台帳）の「台帳に足す・直す」で止まった: RuntimeError: ORA-01031"):
        ib.import_file(arcpy, made["file"], ws, log=[].append)
    assert [e[0] for e in arcpy.edits] == ["open", "startEditing", "startOperation", "abortOperation", "stopEditing"]
    assert arcpy.edits[-1] == ("stopEditing", False)


@needs_node
def test_the_check_writes_nothing_and_says_what_would_change(made, tmp_path, monkeypatch):
    ws = "C:\\gis\\test.gdb"
    tables = _empty_tables(ws)
    file = json.loads(json.dumps(made["file"]))
    arcpy = _arcpy(tables)
    before = _snapshot(tables)
    logged = []
    assert ib.check(arcpy, file, ws, log=logged.append) == 0
    assert _snapshot(tables) == before
    text = "\n".join(logged)
    for want in ("建物 9 棟（LOD1 ", "○ TBL_BUILDING（建物台帳）: ポリゴン・座標系 GCS_WGS_1984（4326）",
                 "○ TBL_BUILDING_3D（建物の 3D）: マルチパッチ", "○ TBL_BUILDING_OPENING（開口部）: ライン",
                 "3D の作り方 shapefile: ○ 9 / 9 棟", "○ 平面形（ポリゴン）: 9 / 9 棟", "○ 口（ライン）: 2 / 2 個",
                 "○ 3D を一時のファイル ジオデータベースの表に試しに入れた: 9 / 9 棟", "台帳に足す 9 棟・値が変わる 0 棟",
                 "3D を入れる 9 棟（うち前の 3D を入れ替える 0 棟）", "口を足す 2 個・形を直す 0 個", "× なし。--check を外して"):
        assert want in text, want
    assert "OBJ" not in text and not any(p.startswith(arcpy.env.scratchGDB) for p in tables)
    # After the import: what would change, nothing.
    ib.import_file(arcpy, file, ws, log=[].append)
    logged.clear()
    assert ib.check(arcpy, file, ws, log=logged.append) == 0
    assert "台帳に足す 0 棟・値が変わる 0 棟" in "\n".join(logged) and "前の 3D を入れ替える 9 棟" in "\n".join(logged)
    # A table missing and one the 3D will not go in: said with ×, still nothing written.
    del tables[f"{ws}\\{ib.OPENING}"]
    before = _snapshot(tables)
    # (The trial table only: the 3D is made in the scratch geodatabase too.)
    refusing = _arcpy(tables, lambda path, row: (_ for _ in ()).throw(RuntimeError("The geometry is not Z-aware"))
                      if "mikage_check" in path else None)
    logged.clear()
    assert ib.check(refusing, file, ws, log=logged.append) == 2
    text = "\n".join(logged)
    assert "× TBL_BUILDING_OPENING（開口部）: ない（create_tables.py で作る）" in text
    assert "× 3D を表に入れられない建物 9 棟（一時のファイル ジオデータベースで試した）: OSM-" in text and "The geometry is not Z-aware" in text
    assert "× が 2 件" in text and _snapshot(tables) == before
    # From the command line: --check (and --dry-run) check, exit 1 with an ×.
    path = tmp_path / "b.json"
    path.write_text(json.dumps(file), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "arcpy", refusing)
    assert ib.main(["--file", str(path), "--workspace", ws, "--check"]) == 1
    assert ib.main(["--file", str(path), "--workspace", ws, "--dry-run"]) == 1
    assert _snapshot(tables) == before


def test_pro_makes_the_3d_from_the_ledger_as_the_plugin_does():
    """--from-ledger (a server that takes no 3D from the plugin): the 3D of the buildings with a roof's shape, made as the plugin makes it."""
    from mikage.core import building_3d as b3
    from mikage.core import buildings as bl
    from mikage.core.plan.sight_data import multipatch_polygons, opening_of, DEFAULT_OPENING_FIELDS
    from mikage.core.training import sample

    ws = "C:\\gis\\test.gdb"
    ledger, three, opening = (f"{ws}\\{t}" for t in (ib.LEDGER, ib.BUILDING3D, ib.OPENING))
    tables = {ledger: [], three: [], opening: []}
    rows = sample.sight_features(0)
    for key, path in (("buildings", ledger), ("openings", opening)):
        for f in rows[key]:
            tables[path].append({**f["attributes"], "SHAPE@JSON": json.dumps(f["geometry"])})
    tables[three].append({"BUILDING_ID": "BLD-0001", "SOURCE": "OSM", "LOD": 1})
    tables[three].append({"BUILDING_ID": "BLD-0003", "SOURCE": "モック", "LOD": 3})
    logs = []
    counts = ib.from_ledger(_arcpy(tables), ws, log=logs.append)
    # Only the warehouse has a roof's shape: its row replaced, the hangar's (made in Pro) left.
    assert {k: counts[k] for k in ("ledgerRoofs", "shapes", "openings", "shapes3d", "buildings3dReplaced", "method")} == {
        "ledgerRoofs": 1, "shapes": 1, "openings": 1, "shapes3d": 1, "buildings3dReplaced": 1, "method": "shapefile"}
    assert [(r["BUILDING_ID"], r["SOURCE"]) for r in tables[three]] == [("BLD-0003", "モック"), ("BLD-0001", b3.MIKAGE_SOURCE)]
    row = tables[three][1]
    assert (row["LOD"], row["BASE_ELEVATION"]) == (3, 3.0) and row["CREATED_USER"]
    # The same faces as the plugin writes (its 「立体の編集」, core/building_3d.py).
    b = bl.building_of({"attributes": rows["buildings"][0]["attributes"], "geometry": rows["buildings"][0]["geometry"]},
                       bl.DEFAULT_BUILDING_FIELDS)
    o = opening_of(rows["openings"][0], DEFAULT_OPENING_FIELDS)
    m = b3.model_of(b, [o])
    to_local = bs.local_of(m.origin)
    got = multipatch_polygons(json.loads(row["SHAPE@JSON"]), to_local)
    want = multipatch_polygons(b3.multipatch(m.made(), m.origin, 3.0), to_local)
    assert len(got) == len(want) == len(m.made().faces)
    for g, w in zip(got, want):
        assert len(g) == len(w)
        for rg, rw in zip(g, w):
            assert np.allclose(np.asarray(rg)[:len(rw)], np.asarray(rw)[:len(rg)], atol=0.05)
    # A ledger without the roof's columns: said, nothing written.
    with pytest.raises(SystemExit, match="ROOF_SHAPE"):
        ib.read_ledger_roofs(SimpleNamespace(ListFields=lambda p: [SimpleNamespace(name="BUILDING_ID")]), ledger)
    # --dry-run: the counts only.
    before = [dict(r) for r in tables[three]]
    assert ib.from_ledger(_arcpy(tables), ws, ids=["BLD-0001"], dry_run=True)["shapes"] == 1
    assert tables[three] == before
