"""
tools/arcgis/plateau_buildings.py（PLATEAU の CityGML を読む）と import_buildings.py --plateau（表への取り込み）。

2026-12-01 tsudo「プラトーも取り込めるようにしたい」→ 質問カード: 流し込みは ArcPy から、OSM で入れた建物と同じ場所の
PLATEAU の建物は PLATEAU で上書き（外形が半分以上重なれば前の ID のまま、値と 3D は PLATEAU、手で直した項目は残す、
あとの OSM の取り込みで上書きしない）。

CityGML はテストのために作った小さなもの（形は 2026-12-01 に大阪市 2025 年度の gml で確かめたものに合わせた: 緯度・経度・
標高の順、lod0FootPrint・lod1Solid、LOD2・LOD3 は boundedBy の面と xlink の Solid、LOD3 の扉は壁の bldg:opening）。
"""
from __future__ import annotations

import json
import math
import os
import sys
import zipfile
from types import SimpleNamespace

import pytest

from mikage.core.buildings import DEFAULT_BUILDING_FIELDS, building_settings_of
from mikage.core.buildings import sight_with_buildings
from mikage.core.esri import EsriClient
from mikage.core.plan.sight_data import DEFAULT_BUILDING3D_FIELDS, DEFAULT_OPENING_FIELDS, load_buildings, load_openings
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_osm_buildings_tool import _arcpy, _empty_tables, _snapshot

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "tools", "arcgis")))

import import_buildings as ib  # noqa: E402
import plateau_buildings as pb  # noqa: E402

REST = "https://gis.example/arcgis/rest/services/Sight/FeatureServer"
WS = "C:\\gis\\test.gdb"
#: 1 m の経度・緯度（35.69°）。
MX, MY = 1 / (111_320 * math.cos(math.radians(35.69))), 1 / 110_574


# ---- 小さな CityGML ----
def _pos(points) -> str:
    pts = list(points) + [points[0]]
    return " ".join(f"{lat:.9f} {lon:.9f} {z:.3f}" for lon, lat, z in pts)


def _poly(points, gid="", holes=()) -> str:
    inner = "".join(f"<gml:interior><gml:LinearRing><gml:posList>{_pos(h)}</gml:posList></gml:LinearRing></gml:interior>" for h in holes)
    attr = f' gml:id="{gid}"' if gid else ""
    return (f"<gml:Polygon{attr}><gml:exterior><gml:LinearRing><gml:posList>{_pos(points)}</gml:posList></gml:LinearRing></gml:exterior>"
            f"{inner}</gml:Polygon>")


def _members(polys) -> str:
    return "".join(f"<gml:surfaceMember>{p}</gml:surfaceMember>" for p in polys)


def _corners(lon, lat, w, d):
    """w m（東西）× d m（南北）の箱の角（南西から）。"""
    return lon, lat, lon + w * MX, lat + d * MY


def _footprint(lon, lat, w, d) -> str:
    x0, y0, x1, y1 = _corners(lon, lat, w, d)
    ring = [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)]  # counter-clockwise, as PLATEAU's
    return f"<bldg:lod0FootPrint><gml:MultiSurface>{_members([_poly(ring)])}</gml:MultiSurface></bldg:lod0FootPrint>"


def _box(lon, lat, w, d, z0, z1) -> list:
    x0, y0, x1, y1 = _corners(lon, lat, w, d)
    return [_poly([(x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)]), _poly([(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]),
            _poly([(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)]), _poly([(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)]),
            _poly([(x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1)]), _poly([(x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1)])]


def _lod1(lon, lat, w, d, z0, z1) -> str:
    return f"<bldg:lod1Solid><gml:Solid><gml:exterior><gml:CompositeSurface>{_members(_box(lon, lat, w, d, z0, z1))}" \
           "</gml:CompositeSurface></gml:exterior></gml:Solid></bldg:lod1Solid>"


def _surface(kind, lod, polys, extra="") -> str:
    return f"<bldg:boundedBy><bldg:{kind}><bldg:lod{lod}MultiSurface><gml:MultiSurface>{_members(polys)}</gml:MultiSurface>" \
           f"</bldg:lod{lod}MultiSurface>{extra}</bldg:{kind}></bldg:boundedBy>"


def _building(bid, body, usage="431", height="10.0", storeys="3", name="", day="2023-03-22") -> str:
    head = f"<gml:name>{name}</gml:name>" if name else ""
    return (f'<core:cityObjectMember><bldg:Building gml:id="bldg_{bid}">{head}<core:creationDate>{day}</core:creationDate>'
            f'<bldg:class codeSpace="../../codelists/Building_class.xml">3001</bldg:class>'
            f'<bldg:usage codeSpace="../../codelists/Building_usage.xml">{usage}</bldg:usage>'
            f'<bldg:measuredHeight uom="m">{height}</bldg:measuredHeight><bldg:storeysAboveGround>{storeys}</bldg:storeysAboveGround>'
            f"{body}<uro:buildingIDAttribute><uro:BuildingIDAttribute><uro:buildingID>{bid}</uro:buildingID>"
            "<uro:prefecture>13</uro:prefecture><uro:city>13101</uro:city></uro:BuildingIDAttribute></uro:buildingIDAttribute>"
            "</bldg:Building></core:cityObjectMember>")


def _gabled(lon, lat, w, d, z0, eave, ridge) -> str:
    """LOD2 の切妻（棟は東西）: 屋根・壁・地面の面と、それを xlink で指す lod2Solid。"""
    x0, y0, x1, y1 = _corners(lon, lat, w, d)
    ym = (y0 + y1) / 2
    roofs = [_poly([(x0, y0, eave), (x1, y0, eave), (x1, ym, ridge), (x0, ym, ridge)], "r1"),
             _poly([(x1, y1, eave), (x0, y1, eave), (x0, ym, ridge), (x1, ym, ridge)], "r2")]
    walls = [_poly([(x0, y0, z0), (x1, y0, z0), (x1, y0, eave), (x0, y0, eave)], "w1"),
             _poly([(x1, y0, z0), (x1, y1, z0), (x1, y1, eave), (x1, ym, ridge), (x1, y0, eave)], "w2"),
             _poly([(x1, y1, z0), (x0, y1, z0), (x0, y1, eave), (x1, y1, eave)], "w3"),
             _poly([(x0, y1, z0), (x0, y0, z0), (x0, y0, eave), (x0, ym, ridge), (x0, y1, eave)], "w4")]
    ground = [_poly([(x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)], "g1")]
    refs = "".join(f'<gml:surfaceMember xlink:href="#{g}"/>' for g in ("r1", "r2", "w1", "w2", "w3", "w4", "g1"))
    solid = f"<bldg:lod2Solid><gml:Solid><gml:exterior><gml:CompositeSurface>{refs}</gml:CompositeSurface></gml:exterior></gml:Solid></bldg:lod2Solid>"
    return solid + _surface("RoofSurface", 2, roofs) + _surface("WallSurface", 2, walls) + _surface("GroundSurface", 2, ground)


def _with_door(lon, lat, w, d, z0, top, door=(4.0, 6.0, 2.5)) -> str:
    """LOD3: 箱の東の壁に扉（南から a〜b m、高さ h m）。壁は扉の所を空けて 3 つに分け、扉は壁の opening。"""
    x0, y0, x1, y1 = _corners(lon, lat, w, d)
    a, b, h = y0 + door[0] * MY, y0 + door[1] * MY, z0 + door[2]
    east = [_poly([(x1, y0, z0), (x1, a, z0), (x1, a, top), (x1, y0, top)]), _poly([(x1, b, z0), (x1, y1, z0), (x1, y1, top), (x1, b, top)]),
            _poly([(x1, a, h), (x1, b, h), (x1, b, top), (x1, a, top)])]
    opening = (f'<bldg:opening><bldg:Door gml:id="dor_east"><bldg:lod3MultiSurface><gml:MultiSurface>'
               f"{_members([_poly([(x1, a, z0), (x1, b, z0), (x1, b, h), (x1, a, h)])])}</gml:MultiSurface></bldg:lod3MultiSurface>"
               "</bldg:Door></bldg:opening>")
    others = [_poly([(x0, y0, z0), (x1, y0, z0), (x1, y0, top), (x0, y0, top)]), _poly([(x1, y1, z0), (x0, y1, z0), (x0, y1, top), (x1, y1, top)]),
              _poly([(x0, y1, z0), (x0, y0, z0), (x0, y0, top), (x0, y1, top)])]
    return (_surface("WallSurface", 3, east, opening) + _surface("WallSurface", 3, others)
            + _surface("RoofSurface", 3, [_poly([(x0, y0, top), (x1, y0, top), (x1, y1, top), (x0, y1, top)])])
            + _surface("GroundSurface", 3, [_poly([(x0, y0, z0), (x0, y1, z0), (x1, y1, z0), (x1, y0, z0)])]))


#: 建物の置き場所（メッシュ 53394525 の中。45 m おき）。
SPOTS = {k: (139.6900 + 0.0005 * k, 35.6870) for k in range(1, 8)}


def city_model(members: str, mesh_box=None) -> str:
    env = ""
    if mesh_box:
        w, s, e, n = mesh_box
        env = (f'<gml:boundedBy><gml:Envelope srsName="http://www.opengis.net/def/crs/EPSG/0/6697" srsDimension="3">'
               f"<gml:lowerCorner>{s} {w} 0</gml:lowerCorner><gml:upperCorner>{n} {e} 100</gml:upperCorner></gml:Envelope></gml:boundedBy>")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0" '
            'xmlns:bldg="http://www.opengis.net/citygml/building/2.0" xmlns:gml="http://www.opengis.net/gml" '
            'xmlns:uro="https://www.geospatial.jp/iur/uro/3.1" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'xmlns:app="http://www.opengis.net/citygml/appearance/2.0">{env}{members}'
            "<app:appearanceMember><app:Appearance><app:theme>rgbTexture</app:theme></app:Appearance></app:appearanceMember>"
            "</core:CityModel>")


def sample_gml() -> str:
    """建物 6 棟（うち 1 棟は 3D がない）: LOD1 の倉庫・LOD2 の切妻・LOD3 の扉のある工場・高さ不明・平面形だけ・部分だけの建物。"""
    lon, lat = SPOTS[1]
    a = _building("13101-bldg-1", _footprint(lon, lat, 20, 10) + _lod1(lon, lat, 20, 10, 3.0, 13.0), "431", "10.0", "3")
    lon, lat = SPOTS[2]
    b = _building("13101-bldg-2", _footprint(lon, lat, 12, 8) + _lod1(lon, lat, 12, 8, 4.0, 13.0) + _gabled(lon, lat, 12, 8, 4.0, 10.0, 13.0),
                  "412", "9.0", "2")
    lon, lat = SPOTS[3]
    c = _building("13101-bldg-3", _footprint(lon, lat, 20, 10) + _lod1(lon, lat, 20, 10, 5.0, 17.0) + _with_door(lon, lat, 20, 10, 5.0, 17.0),
                  "441", "12.0", "3")
    lon, lat = SPOTS[4]
    d = _building("13101-bldg-4", _footprint(lon, lat, 6, 5) + _lod1(lon, lat, 6, 5, 2.0, 5.0), "461", "-9999", "9999")
    lon, lat = SPOTS[5]
    e = _building("13101-bldg-5", _footprint(lon, lat, 6, 5), "411", "6.0", "2")
    lon, lat = SPOTS[6]
    part = f"<bldg:consistsOfBuildingPart><bldg:BuildingPart>{_footprint(lon, lat, 10, 10)}{_lod1(lon, lat, 10, 10, 6.0, 14.0)}" \
           "</bldg:BuildingPart></bldg:consistsOfBuildingPart>"
    f = _building("13101-bldg-6", part, "401", "8.0", "2", name="第6棟", day="2024-01-10")
    return city_model(a + b + c + d + e + f, pb.mesh_box("53394525"))


def other_gml() -> str:
    """隣のメッシュ 53394526 の建物 1 棟。"""
    lon, lat = 139.7050, 35.6870
    return city_model(_building("13101-bldg-9", _footprint(lon, lat, 8, 8) + _lod1(lon, lat, 8, 8, 1.0, 7.0), "411", "6.0", "2"),
                      pb.mesh_box("53394526"))


@pytest.fixture()
def gml(tmp_path):
    path = tmp_path / "53394525_bldg_6697_op.gml"
    path.write_text(sample_gml(), encoding="utf-8")
    return str(path)


def _by_id(data):
    return {b["id"]: b for b in data["buildings"]}


# ---- 読む ----
def test_mesh_codes_are_the_standard_grid():
    assert pb.mesh_box("5339") == pytest.approx((139.0, 35 + 1 / 3, 140.0, 36.0))
    assert pb.mesh_box("533945") == pytest.approx((139.625, 35 + 2 / 3, 139.75, 35.75))
    assert pb.mesh_box("53394525") == pytest.approx((139.6875, 35.683333333, 139.7, 35.691666667))
    assert pb.mesh_box("533985") is None and pb.mesh_box("12345") is None
    assert pb.mesh_of("x/udx/bldg/53394525_bldg_6697_op.gml") == "53394525" and pb.mesh_of("53394525.gml") == ""
    assert pb.wanted("53394525", ["533945"]) and pb.wanted("533945", ["53394525"]) and not pb.wanted("53394526", ["53394525"])
    assert pb.parse_where("53394525, 53394526") == (["53394525", "53394526"], None)
    assert pb.parse_where("139.69,35.68,139.70,35.69") == ([], (139.69, 35.68, 139.70, 35.69))
    with pytest.raises(ValueError):
        pb.parse_where("渋谷")


def test_the_buildings_read_as_the_import_wants_them(gml):
    logged = []
    data = pb.read([gml], log=logged.append)
    ib.check_file(data)
    got = _by_id(data)
    assert sorted(got) == [f"PLATEAU-13101-bldg-{k}" for k in (1, 2, 3, 4, 6)]
    assert any("入れない建物 1 棟: 3D の面がない" in x for x in logged)
    # The date of the data (its newest creation date) and the mesh's area; no city name nor year in a lone gml.
    assert (data["source"], data["sourceDate"]) == ("PLATEAU 13101", "2024-01-10")
    assert data["boxes"] == [list(pb.mesh_box("53394525"))]
    # LOD1: the box from its ground (T.P.), the ledger's values from the attributes.
    a = got["PLATEAU-13101-bldg-1"]
    assert (a["lod"], a["base"], a["height"], a["eave"], a["levels"], a["kind"], a["kindNames"], a["source"]) == (
        1, 3.0, 10.0, 10.0, 3, "warehouse", ["運輸倉庫施設"], "PLATEAU（計測高さ）")
    assert a["roof"] is None and a["roofDirection"] is None and "roof" in a
    # The outline in Esri's order (outer clockwise), the faces from the foot.
    assert ib._area(a["footprint"][0]) < 0 and len(a["faces"]) == 6
    assert ib.z_range(a) == (0.0, 10.0)
    assert ib.outline_text(a["footprint"]).startswith("面積 20")
    # LOD2: the boundedBy surfaces (the Solid only points at them); the eaves the roofs' lowest.
    b = got["PLATEAU-13101-bldg-2"]
    assert (b["lod"], b["height"], b["eave"], b["kind"]) == (2, 9.0, 6.0, "apartments")
    assert sorted(f["kind"] for f in b["faces"]) == ["floor", "roof", "roof", "wall", "wall", "wall", "wall"]
    # LOD3: the door is a gap in the east wall (not a face) and an opening facing east.
    c = got["PLATEAU-13101-bldg-3"]
    assert (c["lod"], c["base"], c["height"], c["kindNames"]) == (3, 5.0, 12.0, ["工場"])
    assert len(c["faces"]) == 6 + 2
    door = next(o for o in data["openings"] if o["building"] == c["id"])
    assert (door["id"], door["kind"], door["bottom"], door["top"], door["note"]) == ("PLATEAU-dor_east", "扉", 0.0, 2.5, "PLATEAU の扉（LOD3）")
    assert door["facing"] == pytest.approx(90.0, abs=0.5)
    (x0, y0), (x1, y1) = door["line"]
    assert math.hypot((x1 - x0) / MX, (y1 - y0) / MY) == pytest.approx(2.0, abs=0.01)
    # Height unknown (-9999, 9999 storeys): its LOD1's 3 m, said so.
    d = got["PLATEAU-13101-bldg-4"]
    assert (d["height"], d["levels"], d["kind"], d["source"]) == (3.0, None, "yes", "PLATEAU（高さは不明。LOD1 は仮の高さ）")
    # A building made of a part: the part's outline and box, the building's name.
    f = got["PLATEAU-13101-bldg-6"]
    assert (f["name"], f["base"], f["height"], f["kind"], len(f["faces"])) == ("第6棟", 6.0, 8.0, "office", 6)


def test_the_city_zip_and_its_folder_with_meshes(tmp_path):
    name = "13101_chiyoda-ku_city_2024_citygml_1_op"
    usage = ('<?xml version="1.0" encoding="UTF-8"?><gml:Dictionary xmlns:gml="http://www.opengis.net/gml" gml:id="cl">'
             "<gml:name>Building_usage</gml:name><gml:dictionaryEntry><gml:Definition gml:id=\"u1\"><gml:description>倉庫（市の名前）"
             "</gml:description><gml:name>431</gml:name></gml:Definition></gml:dictionaryEntry></gml:Dictionary>")
    zpath = tmp_path / f"{name}.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr(f"{name}/udx/bldg/53394525_bldg_6697_op.gml", sample_gml())
        z.writestr(f"{name}/udx/bldg/53394526_bldg_6697_op.gml", other_gml())
        z.writestr(f"{name}/udx/tran/53394525_tran_6697_op.gml", "<x/>")
        z.writestr(f"{name}/codelists/Building_usage.xml", usage)
    data = pb.read([str(zpath)], log=[].append)
    assert len(data["buildings"]) == 6 and data["source"] == "PLATEAU 13101 chiyoda-ku 2024年度"
    assert len(data["boxes"]) == 2 and data["bbox"]["e"] == pytest.approx(139.7125)
    # The city's own code list names the uses.
    assert _by_id(data)["PLATEAU-13101-bldg-1"]["kindNames"] == ["倉庫（市の名前）"]
    # One mesh; a finer mesh than the file's keeps the buildings whose centre is in it.
    assert [b["id"] for b in pb.read([str(zpath)], ["53394526"], log=[].append)["buildings"]] == ["PLATEAU-13101-bldg-9"]
    assert len(pb.read([str(zpath)], ["533945"], log=[].append)["buildings"]) == 6
    with pytest.raises(ValueError, match="見つからない"):
        pb.read([str(zpath)], ["53394527"], log=[].append)
    # The same unzipped (a gml in it alone still knows its city and year).
    folder = tmp_path / "unzipped"
    zipfile.ZipFile(zpath).extractall(folder)
    data = pb.read([str(folder)], ["53394525"], log=[].append)
    assert len(data["buildings"]) == 5 and _by_id(data)["PLATEAU-13101-bldg-1"]["kindNames"] == ["倉庫（市の名前）"]
    one = folder / name / "udx" / "bldg" / "53394526_bldg_6697_op.gml"
    assert pb.read([str(one)], log=[].append)["source"] == "PLATEAU 13101 chiyoda-ku 2024年度"
    # A box keeps the buildings whose centre is in it (and the area read is the box).
    lon, lat = SPOTS[1]
    data = pb.read([str(folder)], box=(lon - 0.0001, lat - 0.0001, lon + 0.0003, lat + 0.0002), log=[].append)
    assert [b["id"] for b in data["buildings"]] == ["PLATEAU-13101-bldg-1"] and data["boxes"][0][0] == pytest.approx(lon - 0.0001)


def test_the_data_catalog_finds_and_fetches_the_newest(tmp_path):
    asked = []

    def get(url):
        asked.append(url)
        files = lambda year: {"bldg": [{"code": "53394525", "maxLod": 3, "features": 5, "fileSize": 2_000_000,  # noqa: E731
                                         "url": f"https://assets.example/{year}/udx/bldg/53394525_bldg_6697_op.gml"},
                                        {"code": "53394526", "maxLod": 1, "features": 1,
                                         "url": f"https://assets.example/{year}/udx/bldg/53394526_bldg_6697_op.gml"}]}
        return {"cities": [{"cityCode": "13101", "cityName": "千代田区", "year": 2023, "files": files(2023)},
                           {"cityCode": "13101", "cityName": "千代田区", "year": 2024, "files": files(2024)}]}

    fetched = []

    def fetcher(url, path):
        fetched.append(url)
        with open(path, "w", encoding="utf-8") as f:
            f.write(sample_gml() if "53394525" in url else other_gml())

    found = pb.catalog_files(["53394525"], None, get)
    assert asked == [pb.CATALOG + "m:53394525?types=bldg"] and [(f["mesh"], f["year"]) for f in found] == [("53394525", 2024)]
    logged = []
    paths, cities, box, temp = pb.fetch("53394525", str(tmp_path / "dl"), logged.append, get, fetcher)
    assert temp is None and box is None and fetched == ["https://assets.example/2024/udx/bldg/53394525_bldg_6697_op.gml"]
    assert os.path.exists(paths[0]) and not os.path.exists(paths[0] + ".part") and "落とす（千代田区 2024年度・LOD3・建物 5 棟 2 MB）" in logged[0]
    data = pb.read(paths, cities=cities, log=[].append)
    assert data["source"] == "PLATEAU 千代田区 2024年度" and len(data["buildings"]) == 5
    # Again: already there, not fetched again.
    pb.fetch("53394525", str(tmp_path / "dl"), logged.append, get, fetcher)
    assert len(fetched) == 1 and "落としてある" in logged[-1]
    # By a box: the meshes the box touches; a temporary folder, removed by the caller (and on a failure).
    paths, cities, box, temp = pb.fetch("139.699,35.684,139.701,35.686", None, [].append, get, fetcher)
    assert asked[-1] == pb.CATALOG + "r:139.699,35.684,139.701,35.686?types=bldg" and box == (139.699, 35.684, 139.701, 35.686)
    assert len(paths) == 2 and temp and paths[0].startswith(temp)
    ib.shutil.rmtree(temp)

    def broken(url, path):
        raise OSError("切れた")

    made = []
    real = pb.tempfile.mkdtemp
    monkey = lambda prefix: made.append(real(prefix=prefix, dir=str(tmp_path))) or made[-1]  # noqa: E731
    pb.tempfile.mkdtemp = monkey
    try:
        with pytest.raises(OSError, match="切れた"):
            pb.fetch("53394525", None, [].append, get, broken)
    finally:
        pb.tempfile.mkdtemp = real
    assert made and not os.path.exists(made[0])


# ---- 取り込み（偽の ArcPy） ----
def _rings(lon, lat, w, d):
    x0, y0, x1, y1 = _corners(lon, lat, w, d)
    return [[[x0, y0], [x0, y1], [x1, y1], [x1, y0], [x0, y0]]]


def _ledger_row(bid, rings, **values):
    row = {"BUILDING_ID": bid, "BUILDING_STATE": "使用中", "SHAPE@JSON": json.dumps({"rings": rings}), "BASE_ELEVATION": 0.0}
    row.update(values)
    return row


def _osm_file(buildings, openings=()) -> dict:
    """OSM の建物ファイル（tools/osm_buildings.html の形。高さ h m の箱）。"""
    out = []
    for bid, rings, h in buildings:
        ring = [p for p in rings[0][:-1]][::-1]
        faces = [{"kind": "roof", "rings": [[[p[0], p[1], h] for p in ring]]}, {"kind": "floor", "rings": [[[p[0], p[1], 0] for p in ring]]}]
        faces += [{"kind": "wall", "rings": [[[*ring[i], 0], [*ring[i - 1], 0], [*ring[i - 1], h], [*ring[i], h]]]} for i in range(len(ring))]
        out.append({"id": bid, "name": "", "kind": "warehouse", "lod": 1, "height": h, "eave": h, "base": 0, "roof": None,
                    "source": "OSM（高さは階数から推定）", "footprint": [rings[0][:-1]], "faces": faces})
    pts = [p for _b, r, _h in buildings for p in r[0]]
    return {"format": "mikage-buildings", "version": 1, "source": "OSM", "sourceDate": "2026-12-01", "buildings": out,
            "openings": list(openings), "bbox": {"w": min(p[0] for p in pts) - 0.001, "s": min(p[1] for p in pts) - 0.001,
                                                 "e": max(p[0] for p in pts) + 0.001, "n": max(p[1] for p in pts) + 0.001}}


@pytest.fixture()
def tables():
    """台帳: OSM の建物（倉庫は高さを手で直した・屋根の形と 3D と扉あり）、手で入れた建物、解体済み、OSM の建物 2 つ。"""
    t = _empty_tables(WS)
    led, b3, op, cat = (t[f"{WS}\\{n}"] for n in (ib.LEDGER, ib.BUILDING3D, ib.OPENING, ib.CATEGORY))
    lon, lat = SPOTS[1]
    led.append(_ledger_row("OSM-w1", _rings(lon + 0.5 * MX, lat + 0.3 * MY, 20, 10), HEIGHT_M=7.5, MANUAL_FIELDS="HEIGHT_M",
                           ROOF_SHAPE="切妻", ROOF_DIRECTION=90.0, SOURCE="OSM", NOTE="影から 7.5 m", LEVELS=2))
    b3.append({"BUILDING_ID": "OSM-w1", "LOD": 2, "SOURCE": "OSM", "OID@": 1})
    op.append({"OPENING_ID": "OSM-n1", "BUILDING_ID": "OSM-w1", "OPEN_STATE": "開", "SHAPE@JSON": "{}"})
    lon, lat = SPOTS[2]
    led.append(_ledger_row("BLD-0001", _rings(lon + 1 * MX, lat, 11, 8), SOURCE="手入力", HEIGHT_M=9.5))
    lon, lat = SPOTS[3]
    led.append(_ledger_row("OSM-w3", _rings(lon, lat, 20, 10), BUILDING_STATE="解体済み", SOURCE="OSM"))
    lon, lat = SPOTS[6]
    led.append(_ledger_row("OSM-w5", _rings(lon, lat, 10, 10), SOURCE="OSM"))
    led.append(_ledger_row("OSM-w6", _rings(lon + 6 * MX, lat + 2 * MY, 10, 5), SOURCE="OSM"))
    lon, lat = SPOTS[7]
    led.append(_ledger_row("OSM-w7", _rings(lon, lat, 8, 8), SOURCE="OSM", HEIGHT_M=6.0))
    cat += [{"CATEGORY_ID": "WAREHOUSE", "CATEGORY_NAME": "倉庫", "CATEGORY_NAME_EN": "warehouse", "ACTIVE": 1},
            {"CATEGORY_ID": "FACTORY", "CATEGORY_NAME": "工場", "CATEGORY_NAME_EN": "factory", "ACTIVE": 1}]
    return t


def test_plateau_goes_over_osm_and_leaves_what_people_made(gml, tables):
    arcpy = _arcpy(tables)
    led, changes, b3, op = (tables[f"{WS}\\{n}"] for n in (ib.LEDGER, ib.CHANGE, ib.BUILDING3D, ib.OPENING))
    row = lambda bid: next(r for r in led if r["BUILDING_ID"] == bid)  # noqa: E731
    hand = dict(row("BLD-0001"))
    data = pb.read([gml], log=[].append)
    logged = []
    counts = ib.import_file(arcpy, data, WS, log=logged.append)
    text = "\n".join(logged)
    # The warehouse over OSM's (their outlines all but the same) and the part-built one over the OSM building it covers
    # most (not the one half on it); the LOD2 house left for the hand-made building on it; the demolished not taken.
    assert (counts["takenOver"], counts["leftForManual"]) == (2, 1)
    assert "PLATEAU-13101-bldg-1→OSM-w1" in text and "PLATEAU-13101-bldg-6→OSM-w5" in text
    assert "手で入れた建物と重なるので入れない PLATEAU の建物 1 棟" in text and "PLATEAU-13101-bldg-2（BLD-0001）" in text
    assert row("BLD-0001") == hand
    assert sorted(r["BUILDING_ID"] for r in led) == ["BLD-0001", "OSM-w1", "OSM-w3", "OSM-w5", "OSM-w6", "OSM-w7",
                                                      "PLATEAU-13101-bldg-3", "PLATEAU-13101-bldg-4"]
    # The OSM warehouse now PLATEAU's: its values, its ground's elevation, the roof's shape cleared (the 3D is PLATEAU's);
    # the height set by hand and the note kept.
    w = row("OSM-w1")
    assert (w["SOURCE"], w["HEIGHT_SOURCE"], w["HEIGHT_M"], w["MANUAL_FIELDS"], w["NOTE"], w["LEVELS"], w["BASE_ELEVATION"],
            w["ROOF_SHAPE"], w["ROOF_DIRECTION"], w["CATEGORY_ID"]) == (
        "PLATEAU 13101", "PLATEAU（計測高さ）", 7.5, "HEIGHT_M", "影から 7.5 m", 3, 3.0, None, None, "WAREHOUSE")
    assert ib.same_outline(json.loads(w["SHAPE@JSON"])["rings"], _by_id(data)["OSM-w1"]["footprint"])
    fields = {c["FIELD_NAME"]: (c["OLD_VALUE"], c["NEW_VALUE"]) for c in changes if c["BUILDING_ID"] == "OSM-w1"}
    assert fields["ROOF_SHAPE"] == ("切妻", "") and fields["SOURCE" if "SOURCE" in fields else "HEIGHT_SOURCE"][1] == "PLATEAU（計測高さ）"
    assert "SHAPE" in fields and "HEIGHT_M" not in fields
    assert {c["CHANGE_SOURCE"] for c in changes} == {"取り込み（PLATEAU 13101 2024-01-10）"}
    # The use by the Japanese name when no English one (工場), the new buildings by PLATEAU's ID.
    assert row("PLATEAU-13101-bldg-3")["CATEGORY_ID"] == "FACTORY" and row("PLATEAU-13101-bldg-3")["BASE_ELEVATION"] == 5.0
    assert counts["categories"] == 2
    # The 3D: OSM's replaced by PLATEAU's (one row), at the ground's elevation; the door an opening, OSM's door kept.
    rows3d = {r["BUILDING_ID"]: r for r in b3}
    assert sorted(rows3d) == ["OSM-w1", "OSM-w5", "PLATEAU-13101-bldg-3", "PLATEAU-13101-bldg-4"] and len(b3) == 4
    assert (rows3d["OSM-w1"]["LOD"], rows3d["OSM-w1"]["SOURCE"], rows3d["OSM-w1"]["BASE_ELEVATION"]) == (1, "PLATEAU（計測高さ）", 3.0)
    assert (rows3d["OSM-w1"]["SHAPE@"].extent.ZMin, rows3d["OSM-w1"]["SHAPE@"].extent.ZMax) == (3.0, 13.0)
    assert rows3d["PLATEAU-13101-bldg-3"]["LOD"] == 3
    assert sorted((r["OPENING_ID"], r["BUILDING_ID"], r["OPEN_STATE"]) for r in op) == [
        ("OSM-n1", "OSM-w1", "開"), ("PLATEAU-dor_east", "PLATEAU-13101-bldg-3", "不明")]
    # OSM's buildings near with the ground at 0 m: said (the sight's heights would not agree).
    assert "近くの OSM の建物 2 棟は地面の標高が 0 m" in text
    # Again: the same buildings (by their outlines), nothing to put right.
    again = ib.import_file(arcpy, pb.read([gml], log=[].append), WS, log=[].append, dry_run=True)
    assert (again["takenOver"], again["ledgerNew"], again["ledgerChanged"], again["notInFile"]) == (2, 0, 0, 0)
    # The warehouse gone from PLATEAU: listed, not deleted.
    data = pb.read([gml], log=[].append)
    data["buildings"] = [b for b in data["buildings"] if b["id"] != "PLATEAU-13101-bldg-1"]
    logged.clear()
    again = ib.import_file(arcpy, data, WS, log=logged.append, dry_run=True)
    assert again["notInFile"] == 1 and any("ファイルにない PLATEAU の建物 1 棟" in x and "OSM-w1" in x for x in logged)


def test_osm_after_plateau_leaves_plateaus_buildings(gml, tables):
    arcpy = _arcpy(tables)
    led, b3 = tables[f"{WS}\\{ib.LEDGER}"], tables[f"{WS}\\{ib.BUILDING3D}"]
    row = lambda bid: next(r for r in led if r["BUILDING_ID"] == bid)  # noqa: E731
    ib.import_file(arcpy, pb.read([gml], log=[].append), WS, log=[].append)
    before = {k: v for k, v in row("OSM-w1").items() if k != "SHAPE@"}
    shape3d = next(r for r in b3 if r["BUILDING_ID"] == "OSM-w1")["SHAPE@JSON"]
    # OSM again: the warehouse (now PLATEAU's) left, a new OSM building on the LOD3 factory not added, the rest as before.
    lon, lat = SPOTS[3]
    osm = _osm_file([("OSM-w1", _rings(*SPOTS[1], 20, 10), 20.0), ("OSM-w9", _rings(lon + MX, lat + MY, 18, 8), 6.0),
                     ("OSM-w7", _rings(*SPOTS[7], 8, 8), 9.0)],
                    [{"id": "OSM-n2", "building": "OSM-w1", "line": [list(SPOTS[1]), [SPOTS[1][0] + 2 * MX, SPOTS[1][1]]], "kind": "扉"}])
    logged = []
    counts = ib.import_file(arcpy, osm, WS, log=logged.append)
    assert (counts["keptPlateau"], counts["underPlateau"]) == (1, 1)
    assert any("PLATEAU から入れた建物なので変えない 1 棟: OSM-w1" in x for x in logged)
    assert any("PLATEAU の建物と重なるので足さない 1 棟: OSM-w9（PLATEAU-13101-bldg-3）" in x for x in logged)
    assert {k: v for k, v in row("OSM-w1").items() if k != "SHAPE@"} == before
    assert next(r for r in b3 if r["BUILDING_ID"] == "OSM-w1")["SHAPE@JSON"] == shape3d
    assert not any(r["BUILDING_ID"] == "OSM-w9" for r in led)
    assert not any(r["OPENING_ID"] == "OSM-n2" for r in tables[f"{WS}\\{ib.OPENING}"])
    assert row("OSM-w7")["HEIGHT_M"] == 9.0
    # OSM's buildings no longer in its file: PLATEAU's not among them.
    osm["buildings"] = [b for b in osm["buildings"] if b["id"] != "OSM-w7"]
    logged.clear()
    counts = ib.import_file(arcpy, osm, WS, log=logged.append, dry_run=True)
    gone = next(x for x in logged if "ファイルにない OSM の建物" in x)
    assert "OSM-w7" in gone and "OSM-w1" not in gone and "OSM-w5" not in gone


def _service(tables) -> tuple:
    """取り込んだ台帳と 3D と口を、プラグインが読むサービス（偽）に。"""
    fake = FakeEsri()
    S, D, I = "esriFieldTypeString", "esriFieldTypeDouble", "esriFieldTypeSmallInteger"
    types = {n: S for n in DEFAULT_OPENING_FIELDS.values()}
    types.update(FACING_AZIMUTH=D, BOTTOM_HEIGHT_M=D, TOP_HEIGHT_M=D)
    fake.add_layer(f"{REST}/0", FakeLayer(types, "esriGeometryPolyline"))
    types = {n: S for n in DEFAULT_BUILDING_FIELDS.values()}
    types.update(HEIGHT_M=D, EAVE_HEIGHT_M=D, BASE_ELEVATION=D, LEVELS=I, ROOF_DIRECTION=D)
    fake.add_layer(f"{REST}/2", FakeLayer(types, "esriGeometryPolygon"))
    types = {n: S for n in DEFAULT_BUILDING3D_FIELDS.values()}
    types.update(LOD=I, BASE_ELEVATION=D)
    fake.add_layer(f"{REST}/3", FakeLayer(types, "esriGeometryMultiPatch"))
    keep = lambda r, names: {n: r.get(n) for n in names if not hasattr(r.get(n), "year")}  # noqa: E731
    for r in tables[f"{WS}\\{ib.LEDGER}"]:
        fake.layers[f"{REST}/2"].add(keep(r, DEFAULT_BUILDING_FIELDS.values()), json.loads(r["SHAPE@JSON"]))
    for r in tables[f"{WS}\\{ib.BUILDING3D}"]:
        if r.get("SHAPE@") is not None:
            fake.layers[f"{REST}/3"].add(keep(r, DEFAULT_BUILDING3D_FIELDS.values()), r["SHAPE@"].JSON)
    for r in tables[f"{WS}\\{ib.OPENING}"]:
        if r.get("SHAPE@") is not None:
            fake.layers[f"{REST}/0"].add(keep(r, DEFAULT_OPENING_FIELDS.values()), r["SHAPE@"].JSON)
    problems = []
    settings = sight_with_buildings(None, building_settings_of({"url": f"{REST}/2", "threeD": f"{REST}/3", "openings": f"{REST}/0"}, problems))
    assert problems == []
    return EsriClient(fake), settings


def test_the_plugin_reads_plateau_as_imported(gml, tables):
    """台帳の高さと 3D の高さが合う（プラグインが屋根を上げ下げしない。手で高さを直した倉庫だけ上げ下げする）。"""
    arcpy = _arcpy(tables)
    ib.import_file(arcpy, pb.read([gml], log=[].append), WS, log=[].append)
    client, settings = _service(tables)
    lon, lat = SPOTS[3]
    at = (lon + 10 * MX, lat + 5 * MY)
    got = load_buildings(client, settings, at)
    assert got.problems == [] and "台帳の高さで屋根を上げ下げ 1 棟" in got.text
    factory = next(b for b in got.buildings if b.id == "PLATEAU-13101-bldg-3")
    tops = {b.id: b.top for b in got.buildings}
    # Heights from the ground at the point (the factory's base, 5 m T.P.): the factory 12 m, the warehouse (3 m T.P.) 7.5 m by hand.
    assert factory.top == pytest.approx(12.0, abs=0.05) and tops["OSM-w1"] == pytest.approx(7.5 - 2.0, abs=0.05)
    door = next(o for o in load_openings(client, settings, at) if o.building == "PLATEAU-13101-bldg-3")
    assert (door.kind, door.top) == ("扉", 2.5)


def test_the_check_and_the_command_line(gml, tables, tmp_path, monkeypatch):
    arcpy = _arcpy(tables)
    before = _snapshot(tables)
    logged = []
    assert ib.check(arcpy, pb.read([gml], log=[].append), WS, log=logged.append) == 0
    text = "\n".join(logged)
    assert _snapshot(tables) == before
    for want in ("建物 5 棟（LOD1 3・LOD2 1・LOD3 1）・口 1 個（PLATEAU 13101、2024-01-10）", "3D の作り方 shapefile: ○ 4 / 4 棟",
                 "OSM などの建物の ID を引き継いで PLATEAU で上書き 2 棟・手で入れた建物と重なるので入れない 1 棟",
                 "台帳に足す 2 棟", "範囲の中でファイルにない PLATEAU の建物 0 棟", "× なし"):
        assert want in text, want
    monkeypatch.setitem(sys.modules, "arcpy", arcpy)
    assert ib.main(["--plateau", gml, "--workspace", WS, "--check"]) == 0
    assert _snapshot(tables) == before
    with pytest.raises(SystemExit):
        ib.main(["--plateau", gml, "--file", gml, "--workspace", WS])
    with pytest.raises(SystemExit, match="メッシュ番号"):
        ib.main(["--plateau", gml, "--mesh", "5339x", "--workspace", WS])
    assert ib.main(["--plateau", gml, "--mesh", "53394525", "--workspace", WS]) == 0
    assert any(r["BUILDING_ID"] == "PLATEAU-13101-bldg-3" for r in tables[f"{WS}\\{ib.LEDGER}"])
    # Fetched: read, then the temporary folder removed.
    made = {}

    def fetch(where, folder, log):
        made["temp"] = str(tmp_path / "t")
        os.makedirs(made["temp"])
        path = os.path.join(made["temp"], "53394525_bldg_6697_op.gml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(sample_gml())
        return [path], {os.path.abspath(path): {"code": "13101", "name": "千代田区", "year": 2024}}, None, made["temp"]

    args = SimpleNamespace(mesh=None, fetch_plateau="53394525", download_to=None, plateau=None)
    (data,) = list(ib.plateau_batches(args, [].append, fetch))
    assert data["source"] == "PLATEAU 千代田区 2024年度" and len(data["buildings"]) == 5 and not os.path.exists(made["temp"])


def test_the_3d_goes_in_where_arcpy_takes_no_multipatch(gml, tables):
    """
    2026-12-01 tsudo（ArcGIS Pro 3.3.2）「Shapefile だと unsupported ジオメトリ」: 3D はジオプロセシングの追加（Append）で
    一時の表から入れ、ArcPy の Python の形（カーソルの SHAPE@）を通さない。形が読めなければ高さは確かめずに入れる。
    """
    arcpy = _arcpy(tables, python_multipatch=False)
    b3 = tables[f"{WS}\\{ib.BUILDING3D}"]
    logged = []
    counts = ib.import_file(arcpy, pb.read([gml], log=[].append), WS, log=logged.append)
    text = "\n".join(logged)
    assert (counts["shapes3d"], counts["buildings3dAdded"], counts["buildings3dFailed"], counts["buildings3dHow"]) == (4, 4, 0, "追加（Append）")
    assert "作った 3D の形を ArcPy で読んで高さを確かめられない（確かめずに入れる）: RuntimeError: unsupported geometry type（_look_over の" in text
    assert sorted(r["BUILDING_ID"] for r in b3) == ["OSM-w1", "OSM-w5", "PLATEAU-13101-bldg-3", "PLATEAU-13101-bldg-4"]
    w = next(r for r in b3 if r["BUILDING_ID"] == "OSM-w1")
    assert (w["LOD"], w["SOURCE"], w["BASE_ELEVATION"], w["SHAPE@"].extent.ZMin, w["SHAPE@"].extent.ZMax) == (1, "PLATEAU（計測高さ）", 3.0, 3.0, 13.0)
    assert w["CREATED_USER"] and "IDX" not in w
    assert not any(p.startswith(arcpy.env.scratchGDB) for p in tables)
    # --check tries the same way into a trial table (and drops it).
    logged.clear()
    assert ib.check(arcpy, pb.read([gml], log=[].append), WS, log=logged.append) == 0
    assert "○ 3D を一時のファイル ジオデータベースの表に試しに入れた: 4 / 4 棟（追加（Append）。入れて消した）" in "\n".join(logged)
    assert not any(p.startswith(arcpy.env.scratchGDB) for p in tables)


def test_obj_cuts_plateaus_faces_into_triangles(gml, tables):
    """2026-12-01 tsudo「メソッドに OBJ を指定すると KeyError: triangles」: PLATEAU の面（三角形なし）は三角形に分けて OBJ に。"""
    data = pb.read([gml], log=[].append)
    for b in data["buildings"]:
        assert all("triangles" not in f for f in b["faces"])
        text = ib.obj_of(b, 0.0, 54)
        pts = [tuple(float(v) for v in x.split()[1:4]) for x in text.splitlines() if x.startswith("v ")]
        tris = [[pts[int(v) - 1] for v in x.split()[1:4]] for x in text.splitlines() if x.startswith("f ")]

        def area(a, b_, c):
            u, v = [b_[k] - a[k] for k in range(3)], [c[k] - a[k] for k in range(3)]
            n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
            return math.sqrt(sum(x * x for x in n)) / 2

        def face_area(rings):
            # Newell's in UTM metres: the outer ring less the holes.
            total = 0.0
            for k, ring in enumerate(rings):
                ring = [(*ib.utm(p[0], p[1], 54), float(p[2])) for p in ring]
                n = [0.0, 0.0, 0.0]
                for i, a in enumerate(ring):
                    c = ring[(i + 1) % len(ring)]
                    n[0] += (a[1] - c[1]) * (a[2] + c[2])
                    n[1] += (a[2] - c[2]) * (a[0] + c[0])
                    n[2] += (a[0] - c[0]) * (a[1] + c[1])
                total += (1 if k == 0 else -1) * math.sqrt(sum(x * x for x in n)) / 2
            return total

        want = sum(face_area(f["rings"]) for f in b["faces"])
        assert sum(area(*t) for t in tris) == pytest.approx(want, rel=1e-3), b["id"]
    # Through the 3D files' import into the tables.
    logged = []
    counts = ib.import_file(_arcpy(tables), pb.read([gml], log=[].append), WS, method="obj", log=logged.append)
    assert (counts["method"], counts["shapes3d"], counts["buildings3dAdded"]) == ("obj", 4, 4)
    assert any("3D の作り方 obj: ○ 4 / 4 棟" in x for x in logged)
    rows3d = {r["BUILDING_ID"]: r for r in tables[f"{WS}\\{ib.BUILDING3D}"]}
    assert (rows3d["OSM-w1"]["SHAPE@"].extent.ZMin, rows3d["OSM-w1"]["SHAPE@"].extent.ZMax) == (3.0, 13.0)


def _city_zip(tmp_path) -> str:
    """市区町村の zip（メッシュ 2 つ: 建物 5 棟と 1 棟）。"""
    name = "13101_chiyoda-ku_city_2024_citygml_1_op"
    path = tmp_path / f"{name}.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{name}/udx/bldg/53394525_bldg_6697_op.gml", sample_gml())
        z.writestr(f"{name}/udx/bldg/53394526_bldg_6697_op.gml", other_gml())
    return str(path)


def test_without_meshes_all_go_in_a_few_meshes_at_a_time(tmp_path, tables, monkeypatch, capsys):
    """2026-12-01 tsudo「メッシュ番号を省略したら全てインポートするようにしておいて」: 全部のメッシュを、
    BATCH_BUILDINGS 棟ほどずつ gml の切れ目で分けて、1 回ずつ（1 回の編集で）入れる。"""
    path = _city_zip(tmp_path)
    # Batches end at a file's end once they reach the size; one batch when they never do.
    sizes = [[b["id"] for b in d["buildings"]] for d in pb.read_batches([path], size=3, log=[].append)]
    assert [len(x) for x in sizes] == [5, 1] and sizes[1] == ["PLATEAU-13101-bldg-9"]
    assert [len(d["buildings"]) for d in pb.read_batches([path], size=100, log=[].append)] == [6]
    assert len(pb.read([path], log=[].append)["buildings"]) == 6
    arcpy = _arcpy(tables)
    monkeypatch.setitem(sys.modules, "arcpy", arcpy)
    monkeypatch.setattr(pb, "BATCH_BUILDINGS", 3)
    before = _snapshot(tables)
    assert ib.main(["--plateau", path, "--workspace", WS, "--check"]) == 0
    out = capsys.readouterr().out
    assert "メッシュの指定なし: 全部のメッシュ" in out and "── 1 回目: メッシュ 53394525・建物 5 棟" in out
    assert "── 2 回目: メッシュ 53394526・建物 1 棟" in out and "全部で 2 回に分けて点検した: × 0 件" in out
    assert _snapshot(tables) == before
    assert ib.main(["--plateau", path, "--workspace", WS]) == 0
    out = capsys.readouterr().out
    assert "全部で（2 回に分けて入れた）" in out and "台帳に足した: 3" in out and "ID を引き継いで PLATEAU で上書きした建物: 2" in out
    led = tables[f"{WS}\\{ib.LEDGER}"]
    assert {"PLATEAU-13101-bldg-3", "PLATEAU-13101-bldg-4", "PLATEAU-13101-bldg-9"} <= {r["BUILDING_ID"] for r in led}
    # A stop in the second: the first stays in, said so.
    refusing = _arcpy(tables, lambda p, row: (_ for _ in ()).throw(RuntimeError("ORA-01031"))
                      if p.endswith(ib.CHANGE) and row.get("BUILDING_ID") == "PLATEAU-13101-bldg-9" else None)
    monkeypatch.setitem(sys.modules, "arcpy", refusing)
    led[:] = [r for r in led if r["BUILDING_ID"] != "PLATEAU-13101-bldg-9"]
    assert ib.main(["--plateau", path, "--workspace", WS]) == 1
    out = capsys.readouterr().out
    assert "1 回目までは入れてある" in out and "ORA-01031" in out
    assert "続きは、同じコマンドに --from 2 を付けて実行する（2 回目から。前の回は読むだけで飛ばす）" in out


def test_from_goes_on_at_the_batch_it_stopped(tmp_path, tables, monkeypatch, capsys):
    """
    2026-12-01 tsudo「68 回目で止まって、再度やるにもまた頭から再登録になる」→ 質問カード「回の番号で続きから」:
    --from N は N 回目から入れる（前の回は同じ切れ目にするために読むだけ。入れない・gml の行も出さない）。
    """
    path = _city_zip(tmp_path)
    monkeypatch.setattr(pb, "BATCH_BUILDINGS", 3)
    led, b3 = tables[f"{WS}\\{ib.LEDGER}"], tables[f"{WS}\\{ib.BUILDING3D}"]
    # Stopped in the second (a lost connection; stopped by hand, Ctrl+C): the way on said.
    for error, said in ((ConnectionError("ORA-03113: end-of-file on communication channel"), "ORA-03113"),
                        (KeyboardInterrupt(), "× 2 回目の途中で止めた")):
        broken = _arcpy(tables, lambda p, row, e=error: (_ for _ in ()).throw(e)
                        if p.endswith(ib.LEDGER) and row.get("BUILDING_ID") == "PLATEAU-13101-bldg-9" else None)
        monkeypatch.setitem(sys.modules, "arcpy", broken)
        assert ib.main(["--plateau", path, "--workspace", WS]) == 1
        out = capsys.readouterr().out
        assert said in out and "1 回目までは入れてある" in out and "--from 2 を付けて" in out
    assert "PLATEAU-13101-bldg-9" not in {r["BUILDING_ID"] for r in led}
    # Again from the second: the first only read (not written, its files not listed), the second in.
    monkeypatch.setitem(sys.modules, "arcpy", _arcpy(tables))
    before = {r["BUILDING_ID"]: dict(r) for r in led}
    rows3d = len(b3)
    assert ib.main(["--plateau", path, "--workspace", WS, "--from", "2"]) == 0
    out = capsys.readouterr().out
    assert "--from 2: 1〜1 回目は読むだけで飛ばす" in out and "── 2 回目: メッシュ 53394526・建物 1 棟" in out
    assert "── 1 回目" not in out and "53394525_bldg_6697_op.gml" not in out and "53394526_bldg_6697_op.gml: 建物 1 棟" in out
    assert "2 回目を入れた" in out and "台帳に足した: 1" in out
    assert {k: v for k, v in ((r["BUILDING_ID"], r) for r in led) if k in before} == before
    assert "PLATEAU-13101-bldg-9" in {r["BUILDING_ID"] for r in led} and len(b3) == rows3d + 1
    # --check from a batch; past the last, and with a single file: said.
    assert ib.main(["--plateau", path, "--workspace", WS, "--from", "2", "--check"]) == 0
    assert "2 回目を点検した: × 0 件" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="3 回目がない（全部で 2 回）"):
        ib.main(["--plateau", path, "--workspace", WS, "--from", "3"])
    with pytest.raises(SystemExit):
        ib.main(["--file", path, "--workspace", WS, "--from", "2"])


def test_overlap_and_categories():
    sq = lambda x, y, s=1.0: [[[x, y], [x, y + s], [x + s, y + s], [x + s, y]]]  # noqa: E731
    assert ib.overlap(sq(0, 0), sq(0, 0)) == 1.0
    assert ib.overlap(sq(0, 0), sq(0.5, 0)) == pytest.approx(0.5, abs=0.05)
    assert ib.overlap(sq(0, 0, 4), sq(1, 1)) == 1.0 and ib.overlap(sq(0, 0), sq(2, 2)) == 0.0
    holed = [sq(0, 0, 4)[0], [[1, 1], [3, 1], [3, 3], [1, 3]]]
    assert ib.outline_area(holed) == pytest.approx(12.0) and ib.overlap(holed, sq(1.5, 1.5)) == 0.0
    cats = {"warehouse": "W", "工場": "F"}
    assert ib.category_of({"kind": "industrial", "kindNames": ["工場"]}, cats) == "F"
    assert ib.category_of({"kind": "Warehouse", "kindNames": ["工場"]}, cats) == "W"
    assert ib.category_of({"kind": "yes"}, cats) is None
    assert ib.is_plateau("PLATEAU 大阪市 2025年度") and not ib.is_plateau("OSM") and ib.from_osm("OSM-w1", None)
