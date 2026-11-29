"""建物のファイル（tools/osm_buildings.html が出す MIKAGE の建物ファイル）を、見通しの建物の表に入れる（ArcGIS Pro の ArcPy）。

2026-11-29 tsudo「OSM から指定の範囲を LOD2 か 3 にするツール」「出力を ArcGIS で取り込みたい」→ 取り込みは
このスクリプトで表に直接入れる（質問カードの答え）。

使い方（ArcGIS Pro の Python で。表に書き込めるユーザーで接続した .sde を渡す）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" import_buildings.py ^
        --file mikage_buildings_20261129_35.295_139.755.json --workspace C:\\gis\\connections\\mikage_owner.sde

はじめての環境では先に --check（3D の書き込み方を確かめるだけ。表は変えない）:

    ... import_buildings.py --file ….json --workspace ….sde --check

すること（ファイルにある建物だけ。ほかの建物の行は触らない。何度実行してもよい）:
1. TBL_BUILDING_FOOTPRINT: 平面形（ポリゴン）と高さ・軒の高さ・出典。同じ BUILDING_ID の行は入れ替える
2. TBL_BUILDING_3D: 3D（マルチパッチ。LOD1 の箱・LOD2 の屋根・LOD3 の扉と窓の穴）。同じ BUILDING_ID の行は入れ替える
3. TBL_BUILDING_OPENING: 口（ライン）。同じ OPENING_ID の行は形と大きさだけ直し、開閉（OPEN_STATE・STATE_DATE・
   STATE_SOURCE）・名前・メモは残す（担当が確かめた開閉を消さない）。新しい口の開閉は「不明」
4. TBL_BUILDING_AREA_LINK: 地名（TBL_NAMED_AREA）のポリゴンに建物の中心が入れば「所属」で紐付ける。
   このスクリプトが作った紐付け（SOURCE が「建物の取り込み（自動）」）だけ入れ替え、手で入れた紐付けは残す

高さ（Z）は建物の足もとから（0 m）。--dem に標高のラスターを渡すと、建物の中心の標高を BASE_ELEVATION に入れ、
3D をその高さに置く。渡さなければ BASE_ELEVATION は 0（プラグインは点のまわりの地面を平らと見る）。

3D の書き込み: ArcPy でマルチパッチを作る方法は版によって使えるものが違うので、順に試して使えた方法で書く
（--method で選べる）。
- rings: Esri JSON（面ごとの輪。穴は同じ面の次の輪）を arcpy.AsShape で
- parts: Esri JSON（外側の輪・内側の輪のパーツ）を arcpy.AsShape で
- triangles: Esri JSON（三角形のパーツ）を arcpy.AsShape で
- obj: 建物ごとの OBJ ファイルを書き、3D ファイルのインポート（arcpy.ddd.Import3DFiles）で読む。
  3D Analyst のライセンスが要る場合がある
どれも使えなければ 3D は書かずに、平面形・口・紐付けだけ入れる（プラグインは平面形と高さで箱を作る）。
"""
from __future__ import annotations

import argparse
import datetime as _dt
import getpass
import json
import math
import os
import re
import sys
import tempfile
from contextlib import contextmanager

import mikage_schema as schema

FORMAT = "mikage-buildings"
FOOTPRINT, BUILDING3D, OPENING, AREA_LINK, NAMED_AREA = (
    "TBL_BUILDING_FOOTPRINT", "TBL_BUILDING_3D", "TBL_BUILDING_OPENING", "TBL_BUILDING_AREA_LINK", "TBL_NAMED_AREA")
#: この取り込みが作った紐付けの出典（入れ替えるのはこれだけ）。
AUTO_LINK = "建物の取り込み（自動）"
LINK_KIND = "所属"
UNKNOWN = "不明"
METHODS = ("rings", "parts", "triangles", "obj")
BATCH = 200
WGS84 = 4326


def _fields(table: str) -> dict:
    """表の属性名を役割で（mikage_schema と同じ）。"""
    t = next(t for t in schema.TABLES if t.name == table)
    return {f.role: f.name for f in t.fields}


def _length(table: str, role: str):
    t = next(t for t in schema.TABLES if t.name == table)
    return next((f.length for f in t.fields if f.role == role), None)


# ---- ファイル ----
def read_file(path: str) -> dict:
    """建物のファイルを読んで形を確かめる（違えば ValueError）。"""
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    check_file(data)
    return data


def check_file(data) -> None:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"MIKAGE の建物ファイルではない（format が {FORMAT} でない）")
    if int(data.get("version") or 0) > 1:
        raise ValueError(f"新しい版のファイル（version {data.get('version')}）。スクリプトを新しくする")
    seen = set()
    for b in data.get("buildings") or []:
        bid = str(b.get("id") or "")
        if not bid or bid in seen:
            raise ValueError(f"建物 ID がないか重なっている: {bid!r}")
        seen.add(bid)
        if not b.get("footprint") or not b.get("faces"):
            raise ValueError(f"{bid} に平面形か面がない")
    for o in data.get("openings") or []:
        if not o.get("id") or o.get("building") not in seen or len(o.get("line") or []) != 2:
            raise ValueError(f"口 {o.get('id')!r} の建物か線がない")


def source_date(data) -> _dt.datetime:
    try:
        return _dt.datetime.strptime(str(data.get("sourceDate"))[:10], "%Y-%m-%d")
    except ValueError:
        return _dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)


def _fit(text, length):
    text = "" if text is None else str(text)
    return text[:length] if length else text


# ---- 形（Esri JSON。lon, lat） ----
def _closed(ring):
    ring = [list(p) for p in ring]
    return ring + [ring[0]] if ring and ring[0] != ring[-1] else ring


def footprint_json(b: dict) -> dict:
    """平面形のポリゴン（ファイルの輪は Esri の向き: 外側は時計回り、穴は反時計回り）。"""
    return {"rings": [_closed([p[:2] for p in r]) for r in b["footprint"]], "spatialReference": {"wkid": WGS84}}


def opening_json(o: dict) -> dict:
    return {"paths": [[list(o["line"][0][:2]), list(o["line"][1][:2])]], "spatialReference": {"wkid": WGS84}}


def _lifted(ring, base):
    return [[p[0], p[1], round(float(p[2]) + base, 3)] for p in ring]


def multipatch_json(b: dict, method: str, base: float = 0.0) -> dict:
    """3D のマルチパッチ（Esri JSON）。z は足もとからの高さ + base。"""
    sr = {"wkid": WGS84}
    if method == "rings":
        rings = [_closed(_lifted(r, base)) for f in b["faces"] for r in f["rings"]]
        return {"hasZ": True, "hasM": False, "rings": rings, "spatialReference": sr}
    if method == "parts":
        parts = []
        for f in b["faces"]:
            for i, r in enumerate(f["rings"]):
                parts.append({"type": "esriPatchTypeOuterRing" if i == 0 else "esriPatchTypeInnerRing", "points": _closed(_lifted(r, base))})
        return {"hasZ": True, "hasM": False, "parts": parts, "spatialReference": sr}
    if method == "triangles":
        pts = []
        for f in b["faces"]:
            flat = _lifted([p for r in f["rings"] for p in r], base)
            for t in f["triangles"]:
                pts += [flat[t[0]], flat[t[1]], flat[t[2]]]
        return {"hasZ": True, "hasM": False, "parts": [{"type": "esriPatchTypeTriangles", "points": pts}], "spatialReference": sr}
    raise ValueError(method)


def z_range(b: dict) -> tuple:
    zs = [float(p[2]) for f in b["faces"] for r in f["rings"] for p in r]
    return min(zs), max(zs)


# ---- 地名との紐付け ----
def centre_of(b: dict) -> tuple:
    """平面形のいちばん大きい輪の重心（lon, lat）。"""
    ring = max(b["footprint"], key=lambda r: abs(_area(r)))
    # About its first point: lon, lat themselves are large next to a building's size.
    ox, oy = ring[0][0], ring[0][1]
    pts = [(p[0] - ox, p[1] - oy) for p in ring]
    a = _area(pts)
    if abs(a) < 1e-18:
        return sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)
    cx = cy = 0.0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        k = x0 * y1 - x1 * y0
        cx += (x0 + x1) * k
        cy += (y0 + y1) * k
    return ox + cx / (6 * a), oy + cy / (6 * a)


def _area(ring) -> float:
    """輪の面積（符号つき。反時計回りが正）。"""
    if not ring:
        return 0.0
    ox, oy = ring[0][0], ring[0][1]
    n = len(ring)
    return sum((ring[i][0] - ox) * (ring[(i + 1) % n][1] - oy) - (ring[(i + 1) % n][0] - ox) * (ring[i][1] - oy) for i in range(n)) / 2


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


def links_of(buildings, areas) -> list:
    """(建物 ID, 地名の管理番号): 建物の中心が地名のポリゴン（lon, lat の輪）に入る組。"""
    out = []
    boxes = []
    for area_id, rings in areas:
        pts = [p for r in rings for p in r]
        if pts:
            boxes.append((area_id, rings, min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)))
    for b in buildings:
        x, y = centre_of(b)
        for area_id, rings, x0, y0, x1, y1 in boxes:
            if x0 <= x <= x1 and y0 <= y <= y1 and inside(x, y, rings):
                out.append((b["id"], area_id))
    return out


# ---- OBJ（3D ファイルのインポートで読む） ----
def utm_zone(lon: float) -> int:
    return int((lon + 180) // 6) % 60 + 1


def utm(lon: float, lat: float, zone: int) -> tuple:
    """WGS84 → UTM（m。南半球は北に 10,000 km 足す）。Krüger の級数（1 mm より細かい）。"""
    a, f = 6378137.0, 1 / 298.257223563
    k0 = 0.9996
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    al = (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240)
    phi, lam = math.radians(lat), math.radians(lon - (zone * 6 - 183))
    e = 2 * math.sqrt(n) / (1 + n)
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi, eta = math.atan2(t, math.cos(lam)), math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    x = eta + sum(al[j] * math.cos(2 * (j + 1) * xi) * math.sinh(2 * (j + 1) * eta) for j in range(3))
    y = xi + sum(al[j] * math.sin(2 * (j + 1) * xi) * math.cosh(2 * (j + 1) * eta) for j in range(3))
    return 500000 + k0 * big_a * x, (10000000 if lat < 0 else 0) + k0 * big_a * y


def obj_of(b: dict, base: float, zone: int) -> str:
    """建物の OBJ（UTM の m、Z が上）。面は三角形（穴はファイルの三角形で抜けている）。"""
    lines = [f"# MIKAGE {b['id']}"]
    done = 0
    for f in b["faces"]:
        pts = [p for r in f["rings"] for p in r]
        for lon, lat, z in (p[:3] for p in pts):
            x, y = utm(lon, lat, zone)
            lines.append(f"v {x:.3f} {y:.3f} {float(z) + base:.3f}")
        for i, j, k in f["triangles"]:
            lines.append(f"f {done + i + 1} {done + j + 1} {done + k + 1}")
        done += len(pts)
    return "\n".join(lines) + "\n"


# ---- ArcPy ----
def _path(workspace: str, table: str) -> str:
    return workspace.rstrip("\\/") + "\\" + table


def _quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _chunks(items, size=BATCH):
    items = list(items)
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _where_in(field: str, values) -> str:
    return f"{field} IN ({', '.join(_quote(v) for v in values)})"


def _wgs84(arcpy):
    return arcpy.SpatialReference(WGS84)


def _same_sr(a, b) -> bool:
    return bool(getattr(a, "factoryCode", 0)) and getattr(a, "factoryCode", 0) == getattr(b, "factoryCode", -1)


def _to(arcpy, geometry, sr):
    """形を表の座標系に。"""
    if geometry is None or sr is None or _same_sr(geometry.spatialReference, sr):
        return geometry
    return geometry.projectAs(sr)


def _good_multipatch(geometry, b: dict, base: float) -> bool:
    """作った形がマルチパッチで、高さの幅がファイルと合う。"""
    if geometry is None or str(getattr(geometry, "type", "")).lower() != "multipatch" or not getattr(geometry, "pointCount", 0):
        return False
    lo, hi = z_range(b)
    ext = geometry.extent
    try:
        return abs((ext.ZMax - ext.ZMin) - (hi - lo)) < 0.5 and abs(ext.ZMin - (lo + base)) < 0.5
    except (TypeError, AttributeError):
        return False


def json_multipatch(arcpy, b: dict, method: str, base: float):
    """arcpy.AsShape で作ったマルチパッチ（作れなければ None）。"""
    try:
        g = arcpy.AsShape(multipatch_json(b, method, base), True)
    except Exception:  # noqa: BLE001 (ArcPy の版で例外の種類が違う)
        return None
    return g if _good_multipatch(g, b, base) else None


def obj_multipatches(arcpy, buildings, bases: dict, folder=None) -> dict:
    """OBJ を書いて 3D ファイルのインポートで読んだマルチパッチ（建物 ID → 形）。読めなければ RuntimeError。"""
    if not buildings:
        return {}
    lon, lat = centre_of(buildings[0])
    zone = utm_zone(lon)
    utm_sr = arcpy.SpatialReference((32700 if lat < 0 else 32600) + zone)
    work = folder or tempfile.mkdtemp(prefix="mikage_obj_")
    names = {}
    for i, b in enumerate(buildings):
        stem = f"b{i:06d}"
        names[stem] = b["id"]
        with open(os.path.join(work, stem + ".obj"), "w", encoding="ascii") as f:
            f.write(obj_of(b, bases.get(b["id"], 0.0), zone))
    if arcpy.CheckExtension("3D") == "Available":
        arcpy.CheckOutExtension("3D")
    out = os.path.join(arcpy.env.scratchGDB, f"mikage_obj_{os.getpid()}")
    if arcpy.Exists(out):
        arcpy.management.Delete(out)
    arcpy.ddd.Import3DFiles(work, out, "ONE_FILE_ONE_FEATURE", utm_sr, "Z_IS_UP", "OBJ")
    texts = [f.name for f in arcpy.ListFields(out) if f.type == "String"]
    got = {}
    with arcpy.da.SearchCursor(out, ["SHAPE@"] + texts) as cursor:
        for row in cursor:
            for value in row[1:]:
                stem = os.path.splitext(os.path.basename(str(value or "")))[0].lower()
                if stem in names:
                    got[names[stem]] = row[0]
                    break
    arcpy.management.Delete(out)
    if len(got) < len(buildings):
        raise RuntimeError(f"3D ファイルのインポートで {len(buildings)} 棟のうち {len(got)} 棟しか読めない（ファイル名の属性がない）")
    return got


def probe(arcpy, data: dict, methods=METHODS, first: bool = False) -> list:
    """
    3D の書き込み方を順に試した結果 [(方法, 使えるか, 説明)]。試すのは穴のある建物（なければ最初の建物）。
    first: 使える方法が見つかったらそこでやめる。
    """
    buildings = data.get("buildings") or []
    if not buildings:
        return []
    sample = next((b for b in buildings if any(len(f["rings"]) > 1 for f in b["faces"] if f.get("kind") == "wall")), buildings[0])
    out = []
    for m in methods:
        if m == "obj":
            try:
                got = obj_multipatches(arcpy, [sample], {})
                ok = _good_multipatch(got.get(sample["id"]), sample, 0.0)
                out.append((m, ok, "3D ファイルのインポートで読めた" if ok else "読めたがマルチパッチでないか高さが合わない"))
            except Exception as error:  # noqa: BLE001
                out.append((m, False, f"使えない: {error}"))
            if first and out[-1][1]:
                break
            continue
        g = json_multipatch(arcpy, sample, m, 0.0)
        out.append((m, g is not None, "arcpy.AsShape で作れた" if g is not None else "arcpy.AsShape で作れない"))
        if first and g is not None:
            break
    return out


def dem_bases(arcpy, dem: str, buildings) -> dict:
    """建物の中心の標高（建物 ID → m。ラスターの外・NoData の建物はない）。"""
    import numpy

    raster = arcpy.Raster(dem)
    sr = raster.spatialReference
    w = _wgs84(arcpy)
    pts = {}
    for b in buildings:
        lon, lat = centre_of(b)
        p = arcpy.PointGeometry(arcpy.Point(lon, lat), w).projectAs(sr).firstPoint
        pts[b["id"]] = (p.X, p.Y)
    ext, cw, ch = raster.extent, raster.meanCellWidth, raster.meanCellHeight
    xs = [x for x, _ in pts.values()]
    ys = [y for _, y in pts.values()]
    x0 = max(ext.XMin, ext.XMin + math.floor((min(xs) - ext.XMin) / cw) * cw)
    y0 = max(ext.YMin, ext.YMin + math.floor((min(ys) - ext.YMin) / ch) * ch)
    ncols = max(1, min(int(math.ceil((min(max(xs), ext.XMax) - x0) / cw)) + 1, int(round((ext.XMax - x0) / cw))))
    nrows = max(1, min(int(math.ceil((min(max(ys), ext.YMax) - y0) / ch)) + 1, int(round((ext.YMax - y0) / ch))))
    arr = arcpy.RasterToNumPyArray(raster, arcpy.Point(x0, y0), ncols, nrows, numpy.nan)
    if arr.ndim == 3:
        arr = arr[0]
    top = y0 + nrows * ch
    out = {}
    for bid, (x, y) in pts.items():
        col, row = int((x - x0) // cw), int((top - y) // ch)
        if 0 <= row < arr.shape[0] and 0 <= col < arr.shape[1]:
            v = float(arr[row, col])
            if math.isfinite(v):
                out[bid] = round(v, 2)
    return out


@contextmanager
def editing(arcpy, workspace: str, paths):
    """エンタープライズ ジオデータベースでは編集セッションの中で書く（バージョン対応の表があればマルチユーザー）。"""
    if workspace.lower().rstrip("\\/").endswith(".gdb"):
        yield
        return
    versioned = any(getattr(arcpy.Describe(p), "isVersioned", False) for p in paths)
    editor = arcpy.da.Editor(workspace)
    editor.startEditing(False, versioned)
    editor.startOperation()
    try:
        yield
    except BaseException:
        editor.abortOperation()
        editor.stopEditing(False)
        raise
    editor.stopOperation()
    editor.stopEditing(True)


def _delete_where(arcpy, path: str, where: str) -> int:
    n = 0
    with arcpy.da.UpdateCursor(path, ["OID@"], where) as cursor:
        for _row in cursor:
            cursor.deleteRow()
            n += 1
    return n


def _stamp_fields(arcpy, path: str) -> dict:
    """作成者・更新者の属性（ジオデータベースの編集者トラッキングが付けないとき、このスクリプトが入れる）。"""
    d = arcpy.Describe(path)
    if getattr(d, "editorTrackingEnabled", False):
        return {}
    names = {f.name.upper() for f in arcpy.ListFields(path)}
    return {f.role: f.name for f in schema.EDIT_FIELDS if f.name.upper() in names}


def import_file(arcpy, data: dict, workspace: str, method: str = "auto", dem=None, links: bool = True, dry_run: bool = False,
                log=print) -> dict:
    """表に入れる。答えは数（入れた・入れ替えた・残した）。"""
    buildings = data.get("buildings") or []
    openings = data.get("openings") or []
    when = source_date(data)
    ids = [b["id"] for b in buildings]
    paths = {t: _path(workspace, t) for t in (FOOTPRINT, BUILDING3D, OPENING, AREA_LINK, NAMED_AREA)}
    have = {t: arcpy.Exists(p) for t, p in paths.items()}
    for t in (FOOTPRINT, BUILDING3D, OPENING):
        if not have[t]:
            log(f"  ! {t} がない（create_tables.py で作る）: 入れない")
    counts = {"buildings": len(buildings), "openings": len(openings)}
    bases = dem_bases(arcpy, dem, buildings) if dem else {}
    if dem:
        log(f"  標高: {len(bases)} / {len(buildings)} 棟（ラスターの外・NoData は 0 m）")
    # How to make the 3D.
    shapes3d: dict = {}
    if have[BUILDING3D] and buildings:
        tried = probe(arcpy, data, first=True) if method == "auto" else [(method, True, "")]
        chosen = next((m for m, ok, _ in tried if ok), None)
        for m, ok, text in tried:
            if method == "auto":
                log(f"  3D の書き込み方 {m}: {'○' if ok else '×'} {text}")
        if chosen is None:
            log("  ! 3D を作れない: 平面形・口・紐付けだけ入れる（--check で確かめる。プラグインは平面形と高さで箱を作る）")
        elif chosen == "obj":
            shapes3d = obj_multipatches(arcpy, buildings, bases)
        else:
            missing = []
            for b in buildings:
                g = json_multipatch(arcpy, b, chosen, bases.get(b["id"], 0.0))
                if g is None:
                    missing.append(b["id"])
                else:
                    shapes3d[b["id"]] = g
            if missing:
                log(f"  ! 3D を作れなかった建物 {len(missing)} 棟（平面形だけ入れる）: {', '.join(missing[:10])}")
        counts["method"] = chosen
    counts["shapes3d"] = len(shapes3d)
    # Links: the named areas holding each building's centre.
    found_links = []
    if links and have[AREA_LINK] and have[NAMED_AREA]:
        na = _fields(NAMED_AREA)
        areas = []
        with arcpy.da.SearchCursor(paths[NAMED_AREA], [na["id"], "SHAPE@JSON"], spatial_reference=_wgs84(arcpy)) as cursor:
            for area_id, text in cursor:
                if not area_id or not text:
                    continue
                rings = (json.loads(text) or {}).get("rings") or []
                if rings:
                    areas.append((str(area_id), rings))
        found_links = links_of(buildings, areas)
    counts["links"] = len(found_links)
    if dry_run:
        return counts
    fp, b3, op, ln = _fields(FOOTPRINT), _fields(BUILDING3D), _fields(OPENING), _fields(AREA_LINK)
    sr = {t: arcpy.Describe(paths[t]).spatialReference for t in (FOOTPRINT, BUILDING3D, OPENING) if have[t]}
    w = _wgs84(arcpy)
    writing = [paths[t] for t in (FOOTPRINT, BUILDING3D, OPENING, AREA_LINK) if have[t]]
    with editing(arcpy, workspace, writing):
        if have[FOOTPRINT]:
            replaced = sum(_delete_where(arcpy, paths[FOOTPRINT], _where_in(fp["id"], chunk)) for chunk in _chunks(ids))
            cols = ["SHAPE@", fp["id"], fp["name"], fp["height"], fp["eave"], fp["base"], fp["source"], fp["sourceDate"]]
            with arcpy.da.InsertCursor(paths[FOOTPRINT], cols) as cursor:
                for b in buildings:
                    g = _to(arcpy, arcpy.AsShape(footprint_json(b), True), sr[FOOTPRINT])
                    cursor.insertRow([g, b["id"], _fit(b.get("name"), _length(FOOTPRINT, "name")), b.get("height"), b.get("eave"),
                                      bases.get(b["id"], float(b.get("base") or 0)), _fit(b.get("source") or "OSM", _length(FOOTPRINT, "source")),
                                      when])
            counts["footprintsReplaced"] = replaced
        if have[BUILDING3D] and shapes3d:
            replaced = sum(_delete_where(arcpy, paths[BUILDING3D], _where_in(b3["id"], chunk)) for chunk in _chunks(ids))
            cols = ["SHAPE@", b3["id"], b3["name"], b3["lod"], b3["base"], b3["source"], b3["sourceDate"]]
            with arcpy.da.InsertCursor(paths[BUILDING3D], cols) as cursor:
                for b in buildings:
                    g = shapes3d.get(b["id"])
                    if g is None:
                        continue
                    cursor.insertRow([_to(arcpy, g, sr[BUILDING3D]), b["id"], _fit(b.get("name"), _length(BUILDING3D, "name")),
                                      int(b.get("lod") or 1), bases.get(b["id"], float(b.get("base") or 0)),
                                      _fit(b.get("source") or "OSM", _length(BUILDING3D, "source")), when])
            counts["buildings3dReplaced"] = replaced
        if have[OPENING] and openings:
            counts.update(_write_openings(arcpy, paths[OPENING], op, openings, sr[OPENING], w, ids))
        if have[AREA_LINK] and links:
            removed = sum(_delete_where(arcpy, paths[AREA_LINK], f"{_where_in(ln['building'], chunk)} AND {ln['source']} = {_quote(AUTO_LINK)}")
                          for chunk in _chunks(ids))
            manual = set()
            for chunk in _chunks(ids):
                with arcpy.da.SearchCursor(paths[AREA_LINK], [ln["building"], ln["namedArea"]], _where_in(ln["building"], chunk)) as cursor:
                    manual.update((str(a), str(b)) for a, b in cursor)
            added = 0
            with arcpy.da.InsertCursor(paths[AREA_LINK], [ln["building"], ln["namedArea"], ln["kind"], ln["source"], ln["note"]]) as cursor:
                for bid, area in found_links:
                    if (bid, area) in manual:
                        continue
                    cursor.insertRow([bid, area, LINK_KIND, AUTO_LINK, "建物の中心が地名のポリゴンの中"])
                    added += 1
            counts["linksReplaced"], counts["linksAdded"], counts["linksKeptByHand"] = removed, added, len(manual)
    return counts


def _write_openings(arcpy, path: str, op: dict, openings, sr, w, building_ids) -> dict:
    """口: あるものは形と大きさだけ直し（開閉・名前・メモは残す）、ないものは足す。"""
    by_id = {o["id"]: o for o in openings}
    stamps = _stamp_fields(arcpy, path)
    now = _dt.datetime.now()
    user = getpass.getuser()
    updated = set()
    cols = ["SHAPE@", op["id"], op["name"], op["kind"], op["building"], op["facing"], op["bottom"], op["top"], op["note"]]
    upd_stamp = [stamps[r] for r in ("updatedAt", "updatedBy") if r in stamps]
    for chunk in _chunks(by_id):
        with arcpy.da.UpdateCursor(path, cols + upd_stamp, _where_in(op["id"], chunk)) as cursor:
            for row in cursor:
                o = by_id.get(str(row[1]))
                if o is None:
                    continue
                row[0] = _to(arcpy, arcpy.AsShape(opening_json(o), True), sr)
                row[2] = row[2] or _fit(o.get("name"), _length(OPENING, "name"))
                row[3], row[4] = o.get("kind") or "その他", o["building"]
                row[5], row[6], row[7] = o.get("facing"), o.get("bottom") or 0.0, o.get("top")
                row[8] = row[8] or _fit(o.get("note"), _length(OPENING, "note"))
                for k, r in enumerate(r for r in ("updatedAt", "updatedBy") if r in stamps):
                    row[len(cols) + k] = now if r == "updatedAt" else user
                cursor.updateRow(row)
                updated.add(o["id"])
    new = [o for o in openings if o["id"] not in updated]
    add_stamp = [stamps[r] for r in ("createdAt", "createdBy", "updatedAt", "updatedBy") if r in stamps]
    with arcpy.da.InsertCursor(path, cols + [op["state"]] + add_stamp) as cursor:
        for o in new:
            stamp = [now if r.endswith("At") else user for r in ("createdAt", "createdBy", "updatedAt", "updatedBy") if r in stamps]
            cursor.insertRow([_to(arcpy, arcpy.AsShape(opening_json(o), True), sr), o["id"], _fit(o.get("name"), _length(OPENING, "name")),
                              o.get("kind") or "その他", o["building"], o.get("facing"), o.get("bottom") or 0.0, o.get("top"),
                              _fit(o.get("note"), _length(OPENING, "note")), UNKNOWN] + stamp)
    # Openings of these buildings no longer in the file: kept (a target may point at one), counted.
    gone = 0
    for chunk in _chunks(building_ids):
        with arcpy.da.SearchCursor(path, [op["id"]], _where_in(op["building"], chunk)) as cursor:
            gone += sum(1 for (oid,) in cursor if str(oid) not in by_id and re.match(r"^OSM-", str(oid)))
    return {"openingsUpdated": len(updated), "openingsAdded": len(new), "openingsNotInFile": gone}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="建物のファイル（tools/osm_buildings.html）を見通しの建物の表に入れる")
    parser.add_argument("--file", required=True, help="建物のファイル（mikage_buildings_….json）")
    parser.add_argument("--workspace", required=True, help="表のある .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--dem", help="標高のラスター（建物の中心の標高を BASE_ELEVATION に入れる）")
    parser.add_argument("--method", default="auto", choices=("auto",) + METHODS, help="3D の作り方（既定 auto: 順に試す）")
    parser.add_argument("--no-links", action="store_true", help="地名との紐付けを作らない")
    parser.add_argument("--check", action="store_true", help="3D の書き込み方を試すだけ（表は変えない）")
    parser.add_argument("--dry-run", action="store_true", help="入れる数だけ出す（表は変えない）")
    args = parser.parse_args(argv)
    try:
        data = read_file(args.file)
    except (OSError, ValueError) as error:
        raise SystemExit(f"ファイルを読めない: {error}")

    import arcpy  # ArcGIS Pro の Python にだけある

    print(f"  建物 {len(data.get('buildings') or [])} 棟・口 {len(data.get('openings') or [])} 個（{data.get('source')}、{data.get('sourceDate')}）")
    if args.check:
        for m, ok, text in probe(arcpy, data):
            print(f"  {m}: {'○ 使える' if ok else '× 使えない'}（{text}）")
        print("  （--check: 表は変えていない。○ の方法があれば、そのまま取り込める）")
        return 0
    counts = import_file(arcpy, data, args.workspace, args.method, args.dem, not args.no_links, args.dry_run)
    names = {"footprintsReplaced": "平面形を入れ替え", "buildings3dReplaced": "3D を入れ替え", "shapes3d": "3D を作った",
             "openingsUpdated": "口を直した", "openingsAdded": "口を足した", "openingsNotInFile": "ファイルにない OSM の口（残した）",
             "links": "地名に入る建物", "linksAdded": "紐付けを足した", "linksReplaced": "前の自動の紐付けを消した",
             "linksKeptByHand": "手で入れた紐付け（残した）", "method": "3D の書き込み方"}
    for key, label in names.items():
        if key in counts:
            print(f"  {label}: {counts[key]}")
    if args.dry_run:
        print("（--dry-run: 何も変えていない）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
