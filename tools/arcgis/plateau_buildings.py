"""PLATEAU（国土交通省の 3D 都市モデル）の建物の CityGML を、MIKAGE の建物ファイルの形にする（import_buildings.py --plateau）。

2026-12-01 tsudo「プラトーも取り込めるようにしたい。取得方法は、サイト作るのではなく、既存のプラットフォームから取得し、
ミカゲもしくはArcPyから流し込む感じ？」→ 質問カード: 流し込みは ArcPy から（このモジュールで読み、import_buildings.py が
OSM のファイルと同じ手順で表に入れる）。OSM で入れた建物と同じ場所の PLATEAU の建物は PLATEAU で上書き（import_buildings.py）。

標準ライブラリだけで読む（ArcGIS Pro は Data Interoperability 拡張機能がないと CityGML を読めない）。読めるもの:
- 市区町村ごとの zip（G空間情報センターの「…_citygml_…_op.zip」。中の udx/bldg/<メッシュ番号>_bldg_6697_op.gml）
- その zip を展開したフォルダー、bldg の gml ファイル 1 つ
- PLATEAU のデータカタログ API（api.plateauview.mlit.go.jp。登録不要）でメッシュ番号か範囲から探した gml（fetch）

CityGML の読み方（2026-12-01 に大阪市 2025 年度・横須賀市の gml で確かめた）:
- 座標は EPSG:6697（緯度・経度・T.P. の標高の順）。JGD2011 の緯度経度は WGS84 と数 cm しか違わないので、そのまま WGS84 として使う
- 建物は core:cityObjectMember/bldg:Building（部分は bldg:consistsOfBuildingPart/bldg:BuildingPart。部分の形も建物の形にする）。
  ID は uro:buildingIDAttribute の uro:buildingID（「27100-bldg-458662」）→ BUILDING_ID「PLATEAU-27100-bldg-458662」
- 平面形は bldg:lod0FootPrint（なければ lod0RoofEdge、LOD1 の底、LOD2 の GroundSurface）
- 3D はいちばん細かい LOD（1〜3）の面: LOD1 は lod1Solid、LOD2・LOD3 は bldg:boundedBy の RoofSurface・WallSurface・
  GroundSurface ほかの lod2MultiSurface・lod3MultiSurface（lod2Solid・lod3Solid はそれを xlink で指すだけ）。
  面の向きは経度・緯度・高さの順で外向き（そのまま使う）
- LOD3 の扉と窓は WallSurface の bldg:opening/bldg:Door・bldg:Window。壁はその所を空けて三角に分けてあるので、扉と窓の面を
  入れなければ 3D の穴になる。扉と窓は口（TBL_BUILDING_OPENING）にする
- 高さは 3D の面の高さの幅（計測高さ bldg:measuredHeight とは数 cm しか違わない。台帳の高さと 3D を合わせておかないと、
  プラグインが 3D の屋根を台帳の高さに上げ下げする）。計測高さが -9999（不明）の建物の LOD1 は仮の 3 m の箱
- 用途は bldg:usage のコード（codelists/Building_usage.xml。zip かフォルダーにあればそれを、なければ USAGE）。
  台帳の用途（カテゴリー）は OSM の building の値に直して英語名で、合わなければ日本語の名前で合わせる
- 階数は bldg:storeysAboveGround（9999 は不明）。地面の標高は 3D のいちばん低い所（T.P.）
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

FORMAT = "mikage-buildings"
PREFIX = "PLATEAU-"
#: 出典（台帳の SOURCE）の頭。この頭の建物は、あとの OSM の取り込みで上書きしない。
SOURCE = "PLATEAU"
ID_LENGTH = 64
GML = "http://www.opengis.net/gml"
XLINK = "http://www.w3.org/1999/xlink"
CATALOG = "https://api.plateauview.mlit.go.jp/datacatalog/citygml/"
#: 建物の用途のコード（PLATEAU の codelists/Building_usage.xml。2026-12-01 大阪市 2025 年度で確かめた）→ (名前, OSM の building の値)。
USAGE = {
    "401": ("業務施設", "office"), "402": ("商業施設", "commercial"), "403": ("宿泊施設", "hotel"),
    "404": ("商業系複合施設", "commercial"), "411": ("住宅", "house"), "412": ("共同住宅", "apartments"),
    "413": ("店舗等併用住宅", "residential"), "414": ("店舗等併用共同住宅", "apartments"), "415": ("作業所併用住宅", "residential"),
    "421": ("官公庁施設", "government"), "422": ("文教厚生施設", "public"), "431": ("運輸倉庫施設", "warehouse"),
    "441": ("工場", "industrial"), "451": ("農林漁業用施設", "farm_auxiliary"), "452": ("供給処理施設", "service"),
    "453": ("防衛施設", "military"), "454": ("その他", "yes"), "461": ("不明", "yes"),
}
SURFACES = {"RoofSurface": "roof", "WallSurface": "wall", "GroundSurface": "floor", "ClosureSurface": "wall",
            "OuterCeilingSurface": "roof", "OuterFloorSurface": "floor"}
OPENINGS = {"Door": "扉", "Window": "窓"}
#: 1 回の取り込みの建物の数のめやす（gml の切れ目で分ける。read_batches）。
BATCH_BUILDINGS = 10_000
#: 高さ・階数の「不明」（PLATEAU は -9999・9999）。
UNKNOWN_LEVELS = 999
LOD_TAG = re.compile(r"lod([0-4])(Solid|MultiSurface|Geometry|FootPrint|RoofEdge)$")
BLDG_FILE = re.compile(r"(?:^|[\\/])(\d{6,10})_bldg_[^\\/]*\.gml$", re.IGNORECASE)
CITY_ZIP = re.compile(r"(\d{5})_([a-z0-9\-]+)_[a-z]+_(\d{4})_citygml", re.IGNORECASE)


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _text(el) -> str:
    return (el.text or "").strip() if el is not None else ""


def _child(el, name):
    return next((c for c in el if _local(c.tag) == name), None)


def _number(text):
    try:
        x = float(text)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


# ---- メッシュ番号（標準地域メッシュ: 1 次 4 桁・2 次 6 桁・3 次 8 桁） ----
def mesh_box(code: str):
    """メッシュの範囲 (西, 南, 東, 北)。4・6・8 桁でなければ None。"""
    code = str(code or "").strip()
    if not code.isdigit() or len(code) not in (4, 6, 8):
        return None
    lat = int(code[:2]) / 1.5
    lon = int(code[2:4]) + 100.0
    dlat, dlon = 2 / 3, 1.0
    if len(code) >= 6:
        if int(code[4]) > 7 or int(code[5]) > 7:
            return None
        lat += int(code[4]) * 5 / 60
        lon += int(code[5]) * 7.5 / 60
        dlat, dlon = 5 / 60, 7.5 / 60
    if len(code) == 8:
        lat += int(code[6]) * 30 / 3600
        lon += int(code[7]) * 45 / 3600
        dlat, dlon = 30 / 3600, 45 / 3600
    return (round(lon, 9), round(lat, 9), round(lon + dlon, 9), round(lat + dlat, 9))


def mesh_of(name: str) -> str:
    """bldg の gml のファイル名のメッシュ番号（「52350441_bldg_6697_op.gml」→「52350441」）。なければ ""。"""
    m = BLDG_FILE.search(str(name).replace("\\", "/"))
    return m.group(1) if m else ""


def wanted(mesh: str, meshes) -> bool:
    """メッシュ番号で絞る（どちらかがもう一方の頭なら入れる: 6 桁で 8 桁のファイルを、8 桁で 6 桁のファイルを）。"""
    if not meshes:
        return True
    return any(mesh.startswith(m) or (mesh and m.startswith(mesh)) for m in meshes)


# ---- 読むファイル ----
def gml_sources(paths, meshes=None, opened=None) -> list:
    """
    読む bldg の gml: [{"name", "open"（開く関数）, "city"（zip・フォルダーの名前の市区町村 {code, name, year} か None）,
    "usage"（codelists/Building_usage.xml の (キー, 開く関数) か None）}]。paths は gml・zip・フォルダー。
    meshes（メッシュ番号）があればそのメッシュのファイルだけ。opened: 開いた zip を入れる（読み終えたら閉じる）。
    """
    out = []
    for path in paths:
        path = os.path.abspath(path)
        if os.path.isdir(path):
            gmls, usage = [], None
            for folder, dirs, files in os.walk(path):
                dirs.sort()
                for name in sorted(files):
                    full = os.path.join(folder, name)
                    if name.lower() == "building_usage.xml" and usage is None:
                        usage = full
                    m = mesh_of(full)
                    if m and wanted(m, meshes):
                        gmls.append(full)
            for full in gmls:
                out.append({"name": full, "open": (lambda p=full: open(p, "rb")), "city": city_of(path),
                            "usage": (usage, lambda p=usage: open(p, "rb")) if usage else None})
        elif path.lower().endswith(".zip"):
            z = zipfile.ZipFile(path)
            if opened is not None:
                opened.append(z)
            names = z.namelist()
            usage = next((n for n in names if n.replace("\\", "/").lower().endswith("codelists/building_usage.xml")), None)
            for name in sorted(names):
                m = mesh_of(name)
                if m and "/bldg/" in "/" + name.replace("\\", "/").lower() and wanted(m, meshes):
                    out.append({"name": f"{path}:{name}", "open": (lambda n=name, zz=z: zz.open(n)), "city": city_of(path),
                                "usage": (f"{path}:{usage}", lambda n=usage, zz=z: zz.open(n)) if usage else None})
        elif os.path.isfile(path):
            m = mesh_of(path)
            if not meshes or not m or wanted(m, meshes):
                out.append({"name": path, "open": (lambda p=path: open(p, "rb")), "city": city_of(path),
                            "usage": None})
        else:
            raise ValueError(f"ない: {path}")
    return out


def city_of(path: str):
    """
    パスの zip・フォルダーの名前の市区町村コード・ローマ字の名前・年度（「27100_osaka-shi_city_2025_citygml_1_op.zip」、
    その展開したフォルダーの中の gml も）。なければ None。
    """
    m = None
    for part in reversed(str(path).replace("\\", "/").split("/")):
        m = CITY_ZIP.search(part)
        if m:
            break
    if not m:
        return None
    return {"code": m.group(1), "name": f"{m.group(1)} {m.group(2)}", "year": int(m.group(3))}


def read_usage(stream) -> dict:
    """codelists/Building_usage.xml（gml:Dictionary）→ コード → 名前。"""
    out = {}
    for d in ET.parse(stream).getroot().iter(f"{{{GML}}}Definition"):
        name, desc = d.find(f"{{{GML}}}name"), d.find(f"{{{GML}}}description")
        if name is not None and desc is not None and _text(name):
            out[_text(name)] = _text(desc)
    return out


def usage_of(code: str, names: dict) -> tuple:
    """用途のコード → (名前, OSM の building の値)。"""
    name, osm = USAGE.get(code, ("", "yes"))
    return (names.get(code) or name), osm


# ---- 形 ----
def _ring(el) -> list:
    """gml:LinearRing の点 [(経度, 緯度, 高さ)]（閉じない）。"""
    pos = el.find(f"{{{GML}}}posList")
    values = []
    if pos is not None:
        values = [float(v) for v in (pos.text or "").split()]
        dim = int(pos.get("srsDimension") or 3)
    else:
        dim = 3
        for p in el.iter(f"{{{GML}}}pos"):
            vs = [float(v) for v in (p.text or "").split()]
            dim = len(vs) or 3
            values += vs
    pts = []
    for i in range(0, len(values) - dim + 1, dim):
        pts.append((values[i + 1], values[i], values[i + 2] if dim > 2 else 0.0))
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts


def _polygon(el) -> list:
    """gml:Polygon・gml:Triangle の輪 [外側, 穴…]（3 点ない輪は飛ばす。外側がなければ []）。"""
    rings = []
    for part in el:
        kind = _local(part.tag)
        if kind not in ("exterior", "interior", "outerBoundaryIs", "innerBoundaryIs"):
            continue
        ring_el = next((c for c in part if _local(c.tag) == "LinearRing"), None)
        pts = _ring(ring_el) if ring_el is not None else []
        if len(pts) < 3:
            if kind in ("exterior", "outerBoundaryIs"):
                return []
            continue
        if kind in ("exterior", "outerBoundaryIs"):
            rings.insert(0, pts)
        else:
            rings.append(pts)
    return rings


def _gather(el, found, lod=None, kind=None, surface=None, opening=None):
    """建物の下の面: found に (LOD, lod の種類, 面の種類, 扉・窓の要素, 輪) を足す（LOD4 と部屋の中は見ない）。"""
    name = _local(el.tag)
    if name in ("interiorRoom", "interiorBuildingInstallation", "interiorFurniture", "appearance"):
        return
    m = LOD_TAG.match(name)
    if m:
        lod, kind = int(m.group(1)), m.group(2)
        if lod == 4:
            return
    if name in SURFACES:
        surface = SURFACES[name]
    elif name in OPENINGS:
        opening = el
    if name in ("Polygon", "Triangle"):
        if lod is not None:
            rings = _polygon(el)
            if rings:
                found.append((lod, kind, surface, opening, rings))
        return
    for c in el:
        _gather(c, found, lod, kind, surface, opening)


def signed_area(ring) -> float:
    """(経度, 緯度) の輪の面積（符号つき。反時計回りが正）。"""
    if len(ring) < 3:
        return 0.0
    ox, oy = ring[0][0], ring[0][1]
    n = len(ring)
    return sum((ring[i][0] - ox) * (ring[(i + 1) % n][1] - oy) - (ring[(i + 1) % n][0] - ox) * (ring[i][1] - oy) for i in range(n)) / 2


def esri_rings(polygons) -> list:
    """平面形の輪（Esri の向き: 外側は時計回り、穴は反時計回り。[[経度, 緯度], …] で閉じない）。"""
    out = []
    for rings in polygons:
        for k, ring in enumerate(rings):
            flat = [(round(p[0], 9), round(p[1], 9)) for p in ring]
            flat = [p for i, p in enumerate(flat) if i == 0 or p != flat[i - 1]]
            if len(flat) > 1 and flat[0] == flat[-1]:
                flat = flat[:-1]
            if len(flat) < 3 or abs(signed_area(flat)) < 1e-14:
                continue
            clockwise = signed_area(flat) < 0
            if clockwise != (k == 0):
                flat = flat[::-1]
            out.append([list(p) for p in flat])
    return out


def _metres(lat: float) -> tuple:
    return math.cos(math.radians(lat)) * 111_320.0, 110_574.0


def inside(x: float, y: float, rings) -> bool:
    """点が輪の中（偶奇: 穴は外）。"""
    hit = False
    for ring in rings:
        n = len(ring)
        for i in range(n):
            (ax, ay), (bx, by) = ring[i][:2], ring[i - 1][:2]
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                hit = not hit
    return hit


def opening_of(el, polygons, base: float, footprint, bid: str, building: str) -> dict:
    """LOD3 の扉・窓の面 → 口（線は水平にいちばん離れた 2 点、高さは足もとから、向きは建物の外向き）。小さすぎれば None。"""
    pts = [p for rings in polygons for p in rings[0]]
    if len(pts) < 2:
        return None
    kx, ky = _metres(pts[0][1])
    best, pair = -1.0, None
    for i, a in enumerate(pts):
        for b in pts[i + 1:]:
            d = ((a[0] - b[0]) * kx) ** 2 + ((a[1] - b[1]) * ky) ** 2
            if d > best:
                best, pair = d, (a, b)
    if pair is None or best < 0.05 ** 2:
        return None
    a, b = pair
    ex, ey = (b[0] - a[0]) * kx, (b[1] - a[1]) * ky
    length = math.hypot(ex, ey)
    nx, ny = ey / length, -ex / length
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    # Outward: the side a metre off the opening that is outside the outline.
    if inside(mx + nx / kx, my + ny / ky, footprint) and not inside(mx - nx / kx, my - ny / ky, footprint):
        nx, ny = -nx, -ny
    gid = el.get(f"{{{GML}}}id") or ""
    kind = OPENINGS.get(_local(el.tag), "その他")
    zs = [p[2] for p in pts]
    name = _text(_child(el, "name"))
    return {"id": (PREFIX + (gid or f"{bid}-o"))[:ID_LENGTH], "building": building, "name": name, "kind": kind,
            "facing": round((math.degrees(math.atan2(nx, ny)) + 360) % 360, 1), "bottom": round(min(zs) - base, 2),
            "top": round(max(zs) - base, 2), "line": [[a[0], a[1]], [b[0], b[1]]],
            "note": f"PLATEAU の{kind}（LOD3）"}


def building_of(el, usage_names: dict) -> dict:
    """bldg:Building の要素 → 建物（import_buildings.py の建物ファイルの形）と口のリスト。形がなければ (None, 理由)。"""
    gid = el.get(f"{{{GML}}}id") or ""
    bid = next((_text(e) for e in el.iter() if _local(e.tag) == "buildingID" and _text(e)), "") or gid
    if not bid:
        return None, "ID がない"
    found = []
    for c in el:
        _gather(c, found)
    solid = [f for f in found if f[1] in ("Solid", "MultiSurface", "Geometry") and f[0] in (1, 2, 3)]
    if not solid:
        return None, "3D の面がない"
    lod = max(f[0] for f in solid)
    faces = [f for f in solid if f[0] == lod and f[3] is None]
    if not faces:
        return None, "3D の面がない"
    zs = [p[2] for f in faces for p in f[4][0]]
    base, top = min(zs), max(zs)
    height = round(top - base, 2)
    if height <= 0:
        return None, "高さがない"
    # The eaves: the lowest of the roofs, of LOD2 when there is (LOD3's canopies over doors are roofs too).
    roofs = [p[2] for f in solid if f[0] == min(lod, 2) and f[2] == "roof" and f[3] is None for p in f[4][0]] \
        or [p[2] for f in faces if f[2] == "roof" for p in f[4][0]]
    eave = round(min(roofs) - base, 2) if roofs else height
    # The outline: LOD0, else LOD1's bottom, else LOD2's ground.
    outline = [f[4] for f in found if f[0] == 0 and f[1] == "FootPrint"] or [f[4] for f in found if f[0] == 0 and f[1] == "RoofEdge"]
    if not outline:
        low = [f for f in found if f[0] == 1 and f[1] == "Solid"]
        if low:
            z0 = min(p[2] for f in low for p in f[4][0])
            outline = [f[4] for f in low if all(abs(p[2] - z0) < 0.05 for p in f[4][0])]
    if not outline:
        outline = [f[4] for f in found if f[2] == "floor" and f[0] in (2, 3)]
    footprint = esri_rings(outline)
    if not footprint:
        return None, "平面形がない"
    measured = _number(_text(_child(el, "measuredHeight")))
    measured = measured if measured is not None and measured > 0 else None
    storeys = _number(_text(_child(el, "storeysAboveGround")))
    code = _text(_child(el, "usage"))
    name_ja, osm = usage_of(code, usage_names) if code else ("", "yes")
    if measured is not None:
        source = "PLATEAU（計測高さ）"
    elif lod == 1:
        source = "PLATEAU（高さは不明。LOD1 は仮の高さ）"
    else:
        source = f"PLATEAU（LOD{lod} の形の高さ）"
    building = {
        "id": (PREFIX + bid)[:ID_LENGTH], "plateauId": bid, "name": _text(_child(el, "name")), "kind": osm,
        "kindNames": [name_ja] if name_ja else [], "usage": code, "lod": lod, "height": height, "eave": min(eave, height),
        "levels": int(storeys) if storeys is not None and 0 < storeys < UNKNOWN_LEVELS else None, "base": round(base, 3),
        "measuredHeight": measured, "roof": None, "roofDirection": None, "source": source,
        "created": _text(_child(el, "creationDate")),
        "footprint": footprint,
        "faces": [{"kind": f[2] or ("wall" if lod == 1 else "other"), "rings": [[[p[0], p[1], round(p[2] - base, 3)] for p in r] for r in f[4]]}
                  for f in faces],
    }
    openings = []
    if lod == 3:
        groups = {}
        for f in found:
            if f[0] == 3 and f[3] is not None:
                groups.setdefault(id(f[3]), (f[3], []))[1].append(f[4])
        for k, (op_el, polys) in enumerate(groups.values()):
            o = opening_of(op_el, polys, base, footprint, bid, building["id"])
            if o is not None:
                if not op_el.get(f"{{{GML}}}id"):
                    o["id"] = (PREFIX + f"{bid}-o{k + 1}")[:ID_LENGTH]
                openings.append(o)
    return (building, openings), ""


def read_gml(stream, usage_names: dict, keep=None) -> dict:
    """
    1 つの bldg の gml を読む: {"buildings", "openings", "skipped": 理由 → 数, "envelope": (西, 南, 東, 北) か None}。
    keep(建物) が偽の建物は入れない（範囲で絞るとき）。読み終えた建物の要素は消す（大きな gml でもメモリーを食わない）。
    """
    buildings, openings, skipped = [], [], {}
    envelope = None
    root = None
    depth = 0
    for event, el in ET.iterparse(stream, events=("start", "end")):
        if event == "start":
            if root is None:
                root = el
            depth += 1
            continue
        depth -= 1
        name = _local(el.tag)
        if name == "Envelope" and depth == 2 and envelope is None:
            lo, hi = el.find(f"{{{GML}}}lowerCorner"), el.find(f"{{{GML}}}upperCorner")
            try:
                a, b = [float(v) for v in _text(lo).split()], [float(v) for v in _text(hi).split()]
                envelope = (a[1], a[0], b[1], b[0])
            except (ValueError, IndexError):
                envelope = None
        elif name == "Building" and depth == 2:
            made, why = building_of(el, usage_names)
            if made is None:
                skipped[why] = skipped.get(why, 0) + 1
            elif keep is None or keep(made[0]):
                buildings.append(made[0])
                openings += made[1]
        if depth == 1:
            # A member of the city model read: let it go.
            root.clear()
    return {"buildings": buildings, "openings": openings, "skipped": skipped, "envelope": envelope}


def centre(b: dict) -> tuple:
    """平面形のいちばん大きい輪の点の平均（経度, 緯度）。"""
    ring = max(b["footprint"], key=lambda r: abs(signed_area(r)))
    return sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)


def _clip(a, b):
    """2 つの範囲の重なり（重ならなければ None）。"""
    w, s, e, n = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (w, s, e, n) if w < e and s < n else None


def read(paths=(), meshes=None, box=None, cities=None, log=print) -> dict:
    """
    PLATEAU の gml・zip・フォルダーを読んで、MIKAGE の建物ファイルの形（dict）にする（全部を 1 つに）。
    meshes: メッシュ番号で絞る（なければ全部。ファイルより細かいメッシュなら、平面形の中心がそのメッシュに入る建物だけ）。
    box: (西, 南, 東, 北) に平面形の中心が入る建物だけ。cities: gml のパス → 市区町村の情報（fetch から）。
    同じ ID の建物が 2 度出てきたら先のものだけ。data["boxes"] は読んだ範囲（ファイルのメッシュ・絞った範囲）。
    """
    return next(iter(read_batches(paths, meshes, box, cities, None, log)))


def read_batches(paths=(), meshes=None, box=None, cities=None, size=BATCH_BUILDINGS, log=print):
    """
    read と同じだが、建物が size 棟以上になったら gml（メッシュ）の切れ目でそこまでを 1 つの dict にして順に返す
    （2026-12-01 tsudo「メッシュ番号を省略したら全てインポートするようにしておいて」: 市全体の数十万棟を 1 回に
    読んで 1 回の編集で書かないため）。size が None なら全部で 1 つ。同じ ID の建物は、ほかの回に出ても先のものだけ。
    """
    meshes = [str(m).strip() for m in meshes or [] if str(m).strip()]
    opened = []
    try:
        sources = gml_sources(paths, meshes, opened)
        if not sources:
            raise ValueError("PLATEAU の建物の gml（udx/bldg/…_bldg_….gml）が見つからない" + (f"（メッシュ {', '.join(meshes)}）" if meshes else ""))
        state = {"seen": set(), "seenOpenings": set(), "usages": {}}
        parts = _parts()
        for k, src in enumerate(sources):
            _read_one(src, meshes, box, cities or {}, state, parts, log)
            if size and len(parts["buildings"]) >= size and k < len(sources) - 1:
                yield _finish(parts, log)
                parts = _parts()
        yield _finish(parts, log)
    finally:
        for z in opened:
            z.close()


def _parts() -> dict:
    return {"buildings": [], "openings": [], "boxes": [], "places": [], "skipped": {}, "twice": 0}


def _read_one(src, meshes, box, cities, state, parts, log) -> None:
    """1 つの gml を読んで parts に足す。"""
    names = {}
    if src["usage"]:
        key, opener = src["usage"]
        if key not in state["usages"]:
            try:
                with opener() as f:
                    state["usages"][key] = read_usage(f)
            except (OSError, ET.ParseError, KeyError):
                state["usages"][key] = {}
        names = state["usages"][key]
    mesh = mesh_of(src["name"])
    # The areas kept: meshes finer than the file's, the box.
    finer = [mesh_box(m) for m in meshes if mesh and len(m) > len(mesh) and m.startswith(mesh)]
    finer = [a for a in finer if a]
    areas = finer or ([mesh_box(mesh)] if mesh_box(mesh) else [])
    limited = bool(finer)
    if box:
        areas = [a for a in (_clip(a, box) for a in areas) if a] if areas else [tuple(box)]
        limited = True

    def keep(b):
        if not limited:
            return True
        x, y = centre(b)
        return any(w <= x <= e and s <= y <= n for w, s, e, n in areas)

    with src["open"]() as f:
        got = read_gml(f, names, keep)
    for why, n in got["skipped"].items():
        parts["skipped"][why] = parts["skipped"].get(why, 0) + n
    file_areas = areas or ([got["envelope"]] if got["envelope"] else [])
    parts["boxes"] += [list(a) for a in file_areas]
    city = cities.get(os.path.abspath(src["name"])) or src["city"]
    seen = state["seen"]
    kept = 0
    for b in got["buildings"]:
        if b["id"] in seen:
            parts["twice"] += 1
            continue
        seen.add(b["id"])
        parts["buildings"].append(b)
        kept += 1
    ids = {b["id"] for b in parts["buildings"]}
    for o in got["openings"]:
        if o["building"] in ids and o["id"] not in state["seenOpenings"]:
            state["seenOpenings"].add(o["id"])
            parts["openings"].append(o)
    code = (city or {}).get("code") or next((b["plateauId"][:5] for b in got["buildings"] if re.match(r"^\d{5}-", b["plateauId"])), "")
    parts["places"].append({"file": src["name"], "mesh": mesh, "buildings": kept, "city": (city or {}).get("name") or code,
                            "year": (city or {}).get("year")})
    short = src["name"].replace("\\", "/").rsplit("/", 1)[-1]
    log(f"  {short}: 建物 {kept} 棟" + (f"（メッシュ {mesh}）" if mesh else ""))


def _finish(parts, log) -> dict:
    """読んだ gml の parts を建物ファイルの形にする。"""
    buildings, boxes, places = parts["buildings"], parts["boxes"], parts["places"]
    if parts["twice"]:
        log(f"  同じ ID の建物が 2 度あった {parts['twice']} 棟（先のものだけ）")
    for why, n in sorted(parts["skipped"].items()):
        log(f"  ! 入れない建物 {n} 棟: {why}")
    days = sorted(b["created"] for b in buildings if b.get("created"))
    labels = []
    for p in places:
        label = " ".join(x for x in (p["city"], f"{p['year']}年度" if p["year"] else "") if x)
        if label and label not in labels:
            labels.append(label)
    data = {"format": FORMAT, "version": 1, "source": SOURCE + (" " + labels[0] if labels else "") + (" ほか" if len(labels) > 1 else ""),
            "sourceDate": days[-1][:10] if days else None, "buildings": buildings, "openings": parts["openings"], "boxes": boxes,
            "plateau": {"files": places, "skipped": parts["skipped"], "twice": parts["twice"], "places": labels,
                        "meshes": [p["mesh"] for p in places if p["mesh"]]}}
    if boxes:
        data["bbox"] = {"w": min(b[0] for b in boxes), "s": min(b[1] for b in boxes), "e": max(b[2] for b in boxes),
                        "n": max(b[3] for b in boxes)}
    return data


# ---- PLATEAU のデータカタログ API から探して落とす ----
def parse_where(text: str) -> tuple:
    """「52350441,52350442」→ (メッシュ番号, None)、「西,南,東,北」→ ([], 範囲)。違えば ValueError。"""
    parts = [p.strip() for p in str(text or "").replace("、", ",").split(",") if p.strip()]
    if parts and all(p.isdigit() and len(p) in (6, 8) for p in parts):
        return parts, None
    if len(parts) == 4:
        try:
            w, s, e, n = (float(p) for p in parts)
        except ValueError:
            pass
        else:
            if w < e and s < n and -180 <= w <= 180 and -90 <= s <= 90:
                return [], (w, s, e, n)
    raise ValueError("メッシュ番号（6 桁か 8 桁をカンマ区切り）か範囲（西,南,東,北 の経度・緯度）を渡す")


def _get_json(url: str, timeout: float = 60) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "mikage-import-buildings", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def catalog_files(meshes=None, box=None, get=_get_json) -> list:
    """データカタログで探した bldg の gml: [{"mesh", "url", "city", "code", "year", "maxLod", "features"}]（同じメッシュは新しい年度）。"""
    conditions = [f"m:{m}" for m in meshes or []] or [f"r:{box[0]},{box[1]},{box[2]},{box[3]}"]
    best: dict = {}
    for cond in conditions:
        data = get(CATALOG + urllib.parse.quote(cond, safe=":,.") + "?types=bldg")
        for city in data.get("cities") or []:
            for f in (city.get("files") or {}).get("bldg") or []:
                code = str(f.get("code") or "")
                if meshes and not wanted(code, meshes):
                    continue
                if box:
                    mb = mesh_box(code)
                    if mb and (mb[2] < box[0] or mb[0] > box[2] or mb[3] < box[1] or mb[1] > box[3]):
                        continue
                item = {"mesh": code, "url": f.get("url"), "city": city.get("cityName") or city.get("cityCode"),
                        "code": city.get("cityCode"), "year": city.get("year"), "maxLod": f.get("maxLod"),
                        "features": f.get("features"), "size": f.get("fileSize")}
                key = (code, item["code"])
                if item["url"] and (key not in best or (item["year"] or 0) > (best[key]["year"] or 0)):
                    best[key] = item
    return sorted(best.values(), key=lambda x: (x["mesh"], str(x["code"])))


def download(url: str, path: str, timeout: float = 120) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "mikage-import-buildings"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(path, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)


def fetch(where: str, folder: str = None, log=print, get=_get_json, fetcher=download) -> tuple:
    """
    データカタログで探した gml を folder（なければ一時フォルダー）に落とす。答えは (gml のパス, 市区町村の情報 {パス: …},
    範囲（範囲で探したとき）, 一時フォルダー（消すのは呼んだほう。folder を渡したときは None）)。
    """
    meshes, box = parse_where(where)
    files = catalog_files(meshes, box, get)
    if not files:
        raise ValueError(f"PLATEAU のデータカタログに建物の gml がない（{where}）")
    temp = None
    if not folder:
        folder = temp = tempfile.mkdtemp(prefix="mikage_plateau_")
    os.makedirs(folder, exist_ok=True)
    paths, cities = [], {}
    try:
        for f in files:
            name = os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(f["url"]).path))
            if not mesh_of(name):
                name = f"{f['mesh']}_bldg_{name}"
            sub = os.path.join(folder, f"{f['code']}_{f['year']}")
            os.makedirs(sub, exist_ok=True)
            path = os.path.abspath(os.path.join(sub, name))
            size = f" {f['size'] / 1e6:.0f} MB" if isinstance(f.get("size"), (int, float)) else ""
            if os.path.exists(path) and os.path.getsize(path) > 0:
                log(f"  {name}: 落としてある（{f['city']} {f['year']}年度・LOD{f['maxLod']}・建物 {f['features']} 棟）")
            else:
                log(f"  {name}: 落とす（{f['city']} {f['year']}年度・LOD{f['maxLod']}・建物 {f['features']} 棟{size}）")
                fetcher(f["url"], path + ".part")
                os.replace(path + ".part", path)
            paths.append(path)
            cities[path] = {"code": f["code"], "name": f["city"], "year": f["year"]}
    except BaseException:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)
        raise
    return paths, cities, box, temp
