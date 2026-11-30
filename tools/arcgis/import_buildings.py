"""建物のファイル（tools/osm_buildings.html が出す MIKAGE の建物ファイル）を、建物台帳と見通しの表に入れる（ArcGIS Pro の ArcPy）。

2026-11-29 tsudo「OSM から指定の範囲を LOD2 か 3 にするツール」「出力を ArcGIS で取り込みたい」→ 取り込みは
このスクリプトで表に直接入れる（質問カードの答え）。同じ日「ミカゲとして汎用的に建物を管理したい」→ 平面形の表は
建物台帳（TBL_BUILDING）になり、手で直した値は取り込みで上書きしない（MANUAL_FIELDS）。

使い方（ArcGIS Pro の Python で。表に書き込めるユーザーで接続した .sde を渡す）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" import_buildings.py ^
        --file mikage_buildings_20261129_35.295_139.755.json --workspace C:\\gis\\connections\\mikage_owner.sde

はじめての環境では先に --check（3D の書き込み方を確かめるだけ。表は変えない）:

    ... import_buildings.py --file ….json --workspace ….sde --check

すること（ファイルにある建物だけ。ほかの建物の行は触らない。何度実行してもよい）:
1. TBL_BUILDING（建物台帳）: 外形（ポリゴン）・名前・用途・状態・高さ・軒の高さ・階数・高さのもと・出典。
   ない建物は足す。ある建物は値を直すが、手で直した項目（MANUAL_FIELDS に名前がある項目。外形は SHAPE）と
   メモはそのまま。用途は OSM の building の値（warehouse など）を TBL_AREA_CATEGORY の英語名
   （CATEGORY_NAME_EN）と大文字小文字を区別せずに突き合わせ、合うカテゴリーがなければ用途は変えない。
   状態は building=construction なら「建設中」、ほかは「使用中」。屋根の形（ROOF_SHAPE）と棟の向き（ROOF_DIRECTION）は
   部分（building:part）のない地面からの建物だけ入れる（プラグインがこの数値から立体を作る。部分のある建物は空にして 3D の行を使う。
   2026-11-30 tsudo「じゃおすすめで」）。台帳にこの 2 列がなければ入れない
2. TBL_BUILDING_CHANGE（変更の記録）: 足した建物（ADDED）と、直した項目ごとに 1 行（前の値・後の値・
   CHANGE_SOURCE「取り込み（OSM 2026-11-29）」）。外形の変更は前の外形を形に残す
3. 範囲（ファイルの bbox）の中の台帳の OSM の建物（BUILDING_ID が OSM-）でファイルにないものは、消さずに数と
   ID を出す（解体か OSM から消えたか、画像で確かめて状態を「解体済み」にする）
4. TBL_BUILDING_3D: 3D（マルチパッチ。LOD1 の箱・LOD2 の屋根・LOD3 の扉と窓の穴）。同じ BUILDING_ID の行は入れ替える
   （台帳の高さを手で直していれば、プラグインが屋根を台帳の高さに上げ下げする）
5. TBL_BUILDING_OPENING: 口（ライン）。同じ OPENING_ID の行は形と大きさだけ直し、開閉（OPEN_STATE・STATE_DATE・
   STATE_SOURCE）・名前・メモは残す（担当が確かめた開閉を消さない）。新しい口の開閉は「不明」
6. TBL_BUILDING_AREA_LINK: 地名（TBL_NAMED_AREA）のポリゴンに建物の中心が入れば「所属」で紐付ける。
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
どれも使えなければ 3D は書かずに、台帳・口・紐付けだけ入れる（プラグインは外形と高さで箱を作る）。

台帳の数値から 3D を作り直す（--from-ledger。2026-11-30 tsudo「プラグインからも書く」: 3D の表への書き込みを受けない
サーバーでは、プラグインは台帳の数値と口だけ保存する）: 屋根の形（ROOF_SHAPE）のある建物の 3D を、台帳の屋根の形・棟の向き・
棟と軒の高さと口（TBL_BUILDING_OPENING）から作り、TBL_BUILDING_3D の行を入れ替える（出典「MIKAGE（数値から）」）。
形の作り方はプラグインの mikage/core/building_shape.py（MIKAGE のフォルダーの tools/arcgis から実行する）:

    ... import_buildings.py --from-ledger --workspace ….sde [--ids BLD-0001,BLD-0002] [--dry-run]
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
import uuid
from contextlib import contextmanager

import mikage_schema as schema

FORMAT = "mikage-buildings"
LEDGER, CHANGE, BUILDING3D, OPENING, AREA_LINK, NAMED_AREA, CATEGORY = (
    "TBL_BUILDING", "TBL_BUILDING_CHANGE", "TBL_BUILDING_3D", "TBL_BUILDING_OPENING", "TBL_BUILDING_AREA_LINK", "TBL_NAMED_AREA",
    "TBL_AREA_CATEGORY")
#: 台帳の状態（mikage/core/buildings.py と同じ）。
IN_USE, BUILDING_UP, DEMOLISHED = "使用中", "建設中", "解体済み"
#: 取り込みが書く台帳の項目と値の形（core/buildings.py の EDITABLE と同じ形で変更の記録に書く）。状態の確認日は状態と一緒に。
IMPORTED = (("name", "text"), ("category", "text"), ("state", "text"), ("stateDate", "day"), ("height", "number"), ("eave", "number"),
            ("levels", "count"), ("base", "number"), ("heightSource", "text"), ("roofShape", "text"), ("roofDirection", "number"))
#: 変更の記録の FIELD_NAME: 外形・足した建物。CHANGE_SOURCE はこれで始める（プラグインが取り込みの行と見分ける）。
SHAPE, ADDED = "SHAPE", "ADDED"
IMPORT_SOURCE = "取り込み"
VALUE_LENGTH = 2000
#: この取り込みが作った紐付けの出典（入れ替えるのはこれだけ）。
AUTO_LINK = "建物の取り込み（自動）"
LINK_KIND = "所属"
UNKNOWN = "不明"
METHODS = ("rings", "parts", "triangles", "obj")
#: --from-ledger が作った 3D の出典（プラグインの「立体の編集」と同じ。core/building_3d.MIKAGE_SOURCE）。
LEDGER_SOURCE = "MIKAGE（数値から）"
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


# ---- 台帳（TBL_BUILDING）: 値の形・外形の比べ方は mikage/core/buildings.py と同じ ----
def value_text(kind: str, value) -> str:
    """変更の記録に書く値（数は小数 2 桁まで・末尾の 0 なし、日は 2026-11-29）。空は ""。"""
    if value is None or value == "":
        return ""
    if kind == "day":
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d")
        return str(value)[:10]
    if kind in ("number", "count"):
        try:
            x = float(value)
        except (TypeError, ValueError):
            return ""
        if not math.isfinite(x):
            return ""
        if kind == "count":
            return str(int(round(x)))
        text = f"{x:.2f}".rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    return str(value).strip()[:VALUE_LENGTH]


def manual_names(value) -> set:
    """MANUAL_FIELDS の項目名（大文字）。"""
    text = "" if value is None else str(value)
    return {n.strip().upper() for n in text.replace("、", ",").replace(" ", ",").split(",") if n.strip()}


def clean_rings(rings) -> list:
    """(lon, lat) の輪（閉じない、3 点以上）。"""
    out = []
    for ring in rings or []:
        pts = [(float(p[0]), float(p[1])) for p in ring or [] if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) >= 3:
            out.append(pts)
    return out


def same_outline(a, b, tolerance: float = 1e-6) -> bool:
    """同じ外形か（同じ輪で点が tolerance 度、約 0.1 m の内。輪の始まりと向きは問わない）。"""
    ra, rb = clean_rings(a), clean_rings(b)
    if len(ra) != len(rb):
        return False
    close = lambda p, q: abs(p[0] - q[0]) <= tolerance and abs(p[1] - q[1]) <= tolerance  # noqa: E731
    for x, y in zip(ra, rb):
        if len(x) != len(y):
            return False
        start = next((k for k, p in enumerate(y) if close(p, x[0])), None)
        if start is None:
            return False
        y2 = y[start:] + y[:start]
        if not all(close(p, q) for p, q in zip(x, y2)):
            y3 = [y2[0]] + list(reversed(y2[1:]))
            if not all(close(p, q) for p, q in zip(x, y3)):
                return False
    return True


def outline_text(rings) -> str:
    """「面積 1,234 m²・頂点 12」（穴は引く）。"""
    rs = clean_rings(rings)
    if not rs:
        return ""
    lon0, lat0 = rs[0][0]
    k = math.cos(math.radians(lat0)) * 111_320.0
    total = 0.0
    areas = []
    for r in rs:
        pts = [((x - lon0) * k, (y - lat0) * 111_320.0) for x, y in r]
        areas.append(sum(pts[j - 1][0] * pts[j][1] - pts[j][0] * pts[j - 1][1] for j in range(len(pts))) / 2)
    # Esri の向き: 外側は時計回り（負）、穴は反時計回り（正）。
    total = sum(-a for a in areas)
    if total < 0:
        total = -total
    return f"面積 {total:,.0f} m²・頂点 {sum(len(r) for r in rs)}"


def kind_state(b: dict) -> str:
    """ファイルの建物の状態: building=construction は建設中、ほかは使用中。"""
    return BUILDING_UP if str(b.get("kind") or "").lower() == "construction" else IN_USE


def import_source(data: dict) -> str:
    """変更の記録の CHANGE_SOURCE:「取り込み（OSM 2026-11-29）」。"""
    return f"{IMPORT_SOURCE}（{data.get('source') or 'OSM'} {source_date(data).strftime('%Y-%m-%d')}）"


def file_values(b: dict, data: dict, base: float, categories: dict) -> dict:
    """ファイルの建物の台帳の値（役割で。用途はカテゴリーが合ったときだけ）。"""
    levels = b.get("levels")
    out = {"name": b.get("name") or "", "state": kind_state(b), "stateDate": source_date(data), "height": b.get("height"),
           "eave": b.get("eave"), "levels": int(round(float(levels))) if isinstance(levels, (int, float)) and levels > 0 else None,
           "base": base, "heightSource": b.get("source") or data.get("source") or "OSM"}
    if "roof" in b:
        # A file of the tool before 2026-11-30 says nothing of the roof: the ledger's left as it is.
        out["roofShape"] = b.get("roof") or None
        out["roofDirection"] = b.get("roofDirection")
    category = categories.get(str(b.get("kind") or "").strip().casefold())
    if category:
        out["category"] = category
    return out


def bbox_of(data: dict):
    """ファイルの範囲 (西, 南, 東, 北)。{s, w, n, e} か [西, 南, 東, 北]。なければ None。"""
    b = data.get("bbox")
    try:
        if isinstance(b, dict):
            return float(b["w"]), float(b["s"]), float(b["e"]), float(b["n"])
        if isinstance(b, (list, tuple)) and len(b) == 4:
            return tuple(float(v) for v in b)
    except (KeyError, TypeError, ValueError):
        return None
    return None


def plan_ledger(data: dict, existing: dict, categories: dict, bases: dict) -> dict:
    """
    台帳に書くこと: adds（足す建物）、updates（ID → 直す値。外形は "SHAPE"）、changes（変更の記録の行:
    (建物 ID, 項目名, 前, 後, 前の外形の輪)）、kept（手で直してあって残した項目の数）。
    existing: ID → {"manual": 項目名の集まり, "rings": 外形, "values": 役割 → 値, "names": 役割 → 項目名}。
    """
    adds, updates, changes, kept = [], {}, [], 0
    for b in data.get("buildings") or []:
        base = bases.get(b["id"], float(b.get("base") or 0))
        values = file_values(b, data, base, categories)
        old = existing.get(b["id"])
        if old is None:
            adds.append((b, values))
            changes.append((b["id"], ADDED, "", values["name"] or b["id"], None))
            continue
        manual, names, now = old["manual"], old["names"], old["values"]
        new: dict = {}
        state_changed = False
        for role, kind in IMPORTED:
            name = names.get(role)
            if not name or role not in values:
                continue
            if role == "stateDate" and not state_changed:
                continue
            if name.upper() in manual:
                kept += 1
                continue
            before, after = value_text(kind, now.get(role)), value_text(kind, values[role])
            if before != after:
                new[role] = values[role]
                changes.append((b["id"], name.upper(), before, after, None))
                if role == "state":
                    state_changed = True
        rings = [r for r in b["footprint"]]
        if SHAPE in manual:
            kept += 1
        elif not same_outline(old["rings"], rings):
            new[SHAPE] = rings
            changes.append((b["id"], SHAPE, outline_text(old["rings"]), outline_text(rings), old["rings"]))
        updates[b["id"]] = new
    return {"adds": adds, "updates": updates, "changes": changes, "kept": kept}


def vanished(data: dict, rows) -> list:
    """範囲の中の台帳の OSM の建物（解体済みは除く）でファイルにないものの ID。rows: (ID, 外形の輪, 状態)。"""
    box = bbox_of(data)
    if box is None:
        return []
    w, s, e, n = box
    ids = {b["id"] for b in data.get("buildings") or []}
    out = []
    for bid, rings, state in rows:
        if not str(bid).startswith("OSM-") or bid in ids or state == DEMOLISHED:
            continue
        pts = [p for r in clean_rings(rings) for p in r]
        if not pts:
            continue
        x, y = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        if w <= x <= e and s <= y <= n:
            out.append(str(bid))
    return sorted(out)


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


def categories_of(arcpy, path: str) -> dict:
    """TBL_AREA_CATEGORY の英語名（小文字）→ カテゴリー ID（無効のものは除く。同じ名前は先の行）。"""
    c = _fields(CATEGORY)
    names = {f.name.upper() for f in arcpy.ListFields(path)}
    cols = [c["id"], c["nameEn"]] + ([c["active"]] if c["active"].upper() in names else [])
    out = {}
    with arcpy.da.SearchCursor(path, cols) as cursor:
        for row in cursor:
            if len(row) > 2 and row[2] is not None and not row[2]:
                continue
            key = str(row[1] or "").strip().casefold()
            if key and row[0] and key not in out:
                out[key] = str(row[0])
    return out


def _present(arcpy, path: str, fields: dict) -> dict:
    """表にある項目だけ（役割 → 名前）。"""
    names = {f.name.upper() for f in arcpy.ListFields(path)}
    return {r: n for r, n in fields.items() if n.upper() in names}


def read_ledger(arcpy, path: str, ids) -> dict:
    """台帳のファイルの建物の行（plan_ledger の existing の形）。"""
    f = _present(arcpy, path, _fields(LEDGER))
    roles = [r for r, _k in IMPORTED if r in f]
    cols = [f["id"], "SHAPE@JSON"] + [f[r] for r in roles] + ([f["manual"]] if "manual" in f else [])
    out = {}
    for chunk in _chunks(ids):
        with arcpy.da.SearchCursor(path, cols, _where_in(f["id"], chunk), spatial_reference=_wgs84(arcpy)) as cursor:
            for row in cursor:
                rings = (json.loads(row[1]) if row[1] else {}).get("rings") or []
                values = dict(zip(roles, row[2:2 + len(roles)]))
                out[str(row[0])] = {"manual": manual_names(row[-1]) if "manual" in f else set(), "rings": rings, "values": values,
                                    "names": {r: f[r] for r in roles}}
    return out


def write_ledger(arcpy, path: str, plan: dict, data: dict, sr, when) -> dict:
    """台帳に足して直す。答えは数。"""
    f = _present(arcpy, path, _fields(LEDGER))
    stamps = _stamp_fields(arcpy, path)
    now, user = _dt.datetime.now(), getpass.getuser()
    roles = [r for r, _k in IMPORTED if r in f]
    source = _fit(data.get("source") or "OSM", _length(LEDGER, "source"))
    tail = [r for r in ("source", "sourceDate") if r in f]

    def fit(role, v):
        return _fit(v, _length(LEDGER, role)) if isinstance(v, str) else v

    add_stamp = [r for r in ("createdAt", "createdBy", "updatedAt", "updatedBy") if r in stamps]
    with arcpy.da.InsertCursor(path, ["SHAPE@", f["id"]] + [f[r] for r in roles + tail] + [stamps[r] for r in add_stamp]) as cursor:
        for b, values in plan["adds"]:
            g = _to(arcpy, arcpy.AsShape(footprint_json(b), True), sr)
            row = [g, b["id"]] + [fit(r, values.get(r)) for r in roles] + [source if r == "source" else when for r in tail]
            cursor.insertRow(row + [now if r.endswith("At") else user for r in add_stamp])
    upd_stamp = [r for r in ("updatedAt", "updatedBy") if r in stamps]
    cols = ["SHAPE@", f["id"]] + [f[r] for r in roles + tail] + [stamps[r] for r in upd_stamp]
    updated = 0
    files = {b["id"]: b for b in data.get("buildings") or []}
    for chunk in _chunks(plan["updates"]):
        with arcpy.da.UpdateCursor(path, cols, _where_in(f["id"], chunk)) as cursor:
            for row in cursor:
                new = plan["updates"].get(str(row[1]))
                if new is None:
                    continue
                if SHAPE in new:
                    row[0] = _to(arcpy, arcpy.AsShape(footprint_json(files[str(row[1])]), True), sr)
                for k, r in enumerate(roles):
                    if r in new:
                        row[2 + k] = fit(r, new[r])
                for k, r in enumerate(tail):
                    row[2 + len(roles) + k] = source if r == "source" else when
                for k, r in enumerate(upd_stamp):
                    row[2 + len(roles) + len(tail) + k] = now if r == "updatedAt" else user
                cursor.updateRow(row)
                updated += 1 if new else 0
    return {"ledgerAdded": len(plan["adds"]), "ledgerUpdated": updated}


def write_changes(arcpy, path: str, changes, data: dict, sr) -> int:
    """変更の記録の行を足す（外形の変更は前の外形を形に）。答えは足した数。"""
    c = _present(arcpy, path, _fields(CHANGE))
    stamps = _stamp_fields(arcpy, path)
    now, user = _dt.datetime.now(), getpass.getuser()
    shaped = str(getattr(arcpy.Describe(path), "shapeType", "") or "").lower() == "polygon"
    stamp = [r for r in ("createdAt", "createdBy", "updatedAt", "updatedBy") if r in stamps]
    roles = [r for r in ("id", "building", "field", "old", "new", "source") if r in c]
    cols = (["SHAPE@"] if shaped else []) + [c[r] for r in roles] + [stamps[r] for r in stamp]
    text = _fit(import_source(data), _length(CHANGE, "source"))
    with arcpy.da.InsertCursor(path, cols) as cursor:
        for bid, name, old, new, rings in changes:
            values = {"id": str(uuid.uuid4()).upper(), "building": bid, "field": name, "old": _fit(old, VALUE_LENGTH),
                      "new": _fit(new, VALUE_LENGTH), "source": text}
            row = [values[r] for r in roles] + [now if r.endswith("At") else user for r in stamp]
            if shaped:
                g = None
                if rings:
                    g = _to(arcpy, arcpy.AsShape({"rings": [_closed(r) for r in rings], "spatialReference": {"wkid": WGS84}}, True), sr)
                row = [g] + row
            cursor.insertRow(row)
    return len(changes)


def ledger_in_box(arcpy, path: str) -> list:
    """台帳の OSM の建物 (ID, 外形の輪, 状態)。"""
    f = _present(arcpy, path, _fields(LEDGER))
    cols = [f["id"], "SHAPE@JSON"] + ([f["state"]] if "state" in f else [])
    out = []
    with arcpy.da.SearchCursor(path, cols, f"{f['id']} LIKE 'OSM-%'", spatial_reference=_wgs84(arcpy)) as cursor:
        for row in cursor:
            rings = (json.loads(row[1]) if row[1] else {}).get("rings") or []
            out.append((str(row[0]), rings, row[2] if len(row) > 2 else None))
    return out


def import_file(arcpy, data: dict, workspace: str, method: str = "auto", dem=None, links: bool = True, dry_run: bool = False,
                log=print) -> dict:
    """表に入れる。答えは数（足した・直した・残した）。"""
    buildings = data.get("buildings") or []
    openings = data.get("openings") or []
    when = source_date(data)
    ids = [b["id"] for b in buildings]
    paths = {t: _path(workspace, t) for t in (LEDGER, CHANGE, BUILDING3D, OPENING, AREA_LINK, NAMED_AREA, CATEGORY)}
    have = {t: arcpy.Exists(p) for t, p in paths.items()}
    for t in (LEDGER, BUILDING3D, OPENING):
        if not have[t]:
            log(f"  ! {t} がない（create_tables.py で作る）: 入れない")
    if have[LEDGER] and not have[CHANGE]:
        log(f"  ! {CHANGE} がない: 台帳は直すが変更の記録は残らない（create_tables.py で作る）")
    counts = {"buildings": len(buildings), "openings": len(openings)}
    bases = dem_bases(arcpy, dem, buildings) if dem else {}
    if dem:
        log(f"  標高: {len(bases)} / {len(buildings)} 棟（ラスターの外・NoData は 0 m）")
    # The ledger: what to add and put right (the values edited by hand left).
    plan = None
    if have[LEDGER]:
        categories = categories_of(arcpy, paths[CATEGORY]) if have[CATEGORY] else {}
        if not have[CATEGORY]:
            log(f"  ! {CATEGORY} がない: 用途は入れない")
        plan = plan_ledger(data, read_ledger(arcpy, paths[LEDGER], ids), categories, bases)
        counts["ledgerNew"] = len(plan["adds"])
        counts["ledgerChanged"] = sum(1 for v in plan["updates"].values() if v)
        counts["keptByHand"] = plan["kept"]
        counts["categories"] = sum(1 for b in buildings if str(b.get("kind") or "").strip().casefold() in categories)
        gone = vanished(data, ledger_in_box(arcpy, paths[LEDGER]))
        counts["notInFile"] = len(gone)
        if gone:
            log(f"  範囲の中でファイルにない OSM の建物 {len(gone)} 棟（消していない。画像で確かめて状態を「解体済み」に）: "
                + ", ".join(gone[:10]) + (" ほか" if len(gone) > 10 else ""))
    # How to make the 3D.
    shapes3d: dict = {}
    if have[BUILDING3D] and buildings:
        shapes3d, counts["method"] = make_3d(arcpy, data, bases, method, log)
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
    op, ln = _fields(OPENING), _fields(AREA_LINK)
    sr = {t: arcpy.Describe(paths[t]).spatialReference for t in (LEDGER, CHANGE, BUILDING3D, OPENING) if have[t]}
    w = _wgs84(arcpy)
    writing = [paths[t] for t in (LEDGER, CHANGE, BUILDING3D, OPENING, AREA_LINK) if have[t]]
    with editing(arcpy, workspace, writing):
        if plan is not None:
            counts.update(write_ledger(arcpy, paths[LEDGER], plan, data, sr[LEDGER], when))
            if have[CHANGE] and plan["changes"]:
                counts["changesWritten"] = write_changes(arcpy, paths[CHANGE], plan["changes"], data, sr[CHANGE])
        if have[BUILDING3D] and shapes3d:
            counts["buildings3dReplaced"] = put_3d(arcpy, paths[BUILDING3D], buildings, shapes3d, bases, sr[BUILDING3D], when)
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


def make_3d(arcpy, data: dict, bases: dict, method: str = "auto", log=print) -> tuple:
    """建物ごとのマルチパッチ（建物 ID → 形）と使った書き込み方。作れなければ空の辞書と None。"""
    buildings = data.get("buildings") or []
    tried = probe(arcpy, data, first=True) if method == "auto" else [(method, True, "")]
    chosen = next((m for m, ok, _ in tried if ok), None)
    for m, ok, text in tried:
        if method == "auto":
            log(f"  3D の書き込み方 {m}: {'○' if ok else '×'} {text}")
    shapes3d = {}
    if chosen is None:
        log("  ! 3D を作れない: 3D のほかだけ入れる（--check で確かめる。プラグインは台帳の数値か外形と高さで形を作る）")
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
            log(f"  ! 3D を作れなかった建物 {len(missing)} 棟（3D は入れない）: {', '.join(missing[:10])}")
    return shapes3d, chosen


def put_3d(arcpy, path: str, buildings, shapes3d: dict, bases: dict, sr, when) -> int:
    """3D の行を建物ごとに入れ替える（作れた建物だけ）。答えは消した前の行の数。"""
    b3 = _fields(BUILDING3D)
    made = [b["id"] for b in buildings if b["id"] in shapes3d]
    replaced = sum(_delete_where(arcpy, path, _where_in(b3["id"], chunk)) for chunk in _chunks(made))
    stamps = _stamp_fields(arcpy, path)
    stamp = [r for r in ("createdAt", "createdBy", "updatedAt", "updatedBy") if r in stamps]
    now, user = _dt.datetime.now(), getpass.getuser()
    cols = ["SHAPE@", b3["id"], b3["name"], b3["lod"], b3["base"], b3["source"], b3["sourceDate"]] + [stamps[r] for r in stamp]
    with arcpy.da.InsertCursor(path, cols) as cursor:
        for b in buildings:
            g = shapes3d.get(b["id"])
            if g is None:
                continue
            cursor.insertRow([_to(arcpy, g, sr), b["id"], _fit(b.get("name"), _length(BUILDING3D, "name")), int(b.get("lod") or 1),
                              bases.get(b["id"], float(b.get("base") or 0)), _fit(b.get("source") or "OSM", _length(BUILDING3D, "source")),
                              when] + [now if r.endswith("At") else user for r in stamp])
    return replaced


# ---- 台帳の数値から 3D を作り直す（--from-ledger） ----
def shape_module():
    """
    プラグインの形の作り方（mikage/core/building_shape.py。プラグインの「立体の編集」・見通しと同じ形になる）。
    このスクリプトの隣か、MIKAGE のフォルダー（tools/arcgis の 2 つ上の mikage/core）から読む。
    """
    import importlib.util

    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, "building_shape.py"), os.path.join(here, "..", "..", "mikage", "core", "building_shape.py")):
        if os.path.exists(path):
            name = "mikage_building_shape"
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            return module
    raise SystemExit("building_shape.py が見つからない（MIKAGE のフォルダーの tools/arcgis から実行するか、"
                     "mikage/core/building_shape.py をこのスクリプトの隣に置く）")


def _centre(rings) -> tuple:
    return centre_of({"footprint": [r for r in rings if len(r) >= 3]})


def ledger_buildings(bs, ledger_rows, openings) -> list:
    """
    台帳の行（屋根の形のある建物）と口から、建物のファイルと同じ形の建物（面は lon, lat と足もとからの高さ。三角形も）。
    屋根の形・棟の向き・棟と軒の高さ・口の作り方はプラグインと同じ（building_shape.volume_faces）。
    """
    by_building: dict = {}
    for o in openings:
        if o.get("building") and o.get("line") and o.get("top") is not None:
            by_building.setdefault(o["building"], []).append(o)
    out = []
    for r in ledger_rows:
        roof = bs.shape_key(r.get("roofShape"))
        height = r.get("height")
        rings = [[p[:2] for p in ring] for ring in r.get("rings") or [] if len(ring) >= 3]
        if roof is None or not height or height <= 0 or not rings:
            continue
        centre = _centre(rings)
        to_local = bs.local_of(centre)
        outer, inners = bs.outline_rings([[to_local(p[0], p[1]) for p in ring] for ring in rings])
        if len(outer) < 3:
            continue
        eave = r.get("eave")
        eave = height if eave is None or roof == "flat" else min(max(float(eave), 0.0), float(height))
        doors = []
        for o in by_building.get(r["id"], []):
            hit = bs.on_wall(outer, to_local(*o["line"][0][:2]), to_local(*o["line"][1][:2]))
            if hit is not None:
                doors.append(bs.Door(o["id"], hit[0], hit[1], hit[2], float(o["top"]), float(o.get("bottom") or 0.0)))
        direction = r.get("roofDirection")
        made = bs.volume_faces(outer, inners, 0.0, eave, float(height), roof, None if direction is None else float(direction) % 360, doors)
        faces = []
        for f in made.faces:
            local = [[tuple(p) for p in ring] for ring in f["rings"]]
            faces.append({"kind": f["kind"], "rings": [[[*bs.lon_lat_of(centre, x, y), z] for x, y, z in ring] for ring in local],
                          "triangles": [list(t) for t in bs.triangulate3d(local)]})
        out.append({"id": r["id"], "name": r.get("name") or "", "lod": made.lod, "source": LEDGER_SOURCE, "footprint": rings,
                    "faces": faces, "base": r.get("base") or 0.0, "notes": made.notes})
    return out


def read_ledger_roofs(arcpy, path: str, ids=None) -> list:
    """台帳の屋根の形のある建物（ids を渡せばその建物だけ）。"""
    f = _present(arcpy, path, _fields(LEDGER))
    if "roofShape" not in f:
        raise SystemExit(f"{LEDGER} に ROOF_SHAPE がない（create_tables.py で列を足す）")
    roles = [r for r in ("name", "height", "eave", "base", "roofShape", "roofDirection") if r in f]
    cols = [f["id"], "SHAPE@JSON"] + [f[r] for r in roles]
    out = []
    for where in ([_where_in(f["id"], chunk) for chunk in _chunks(ids)] if ids else [None]):
        with arcpy.da.SearchCursor(path, cols, where, spatial_reference=_wgs84(arcpy)) as cursor:
            for row in cursor:
                if not row[0]:
                    continue
                values = dict(zip(roles, row[2:]))
                if not str(values.get("roofShape") or "").strip():
                    continue
                out.append({"id": str(row[0]), "rings": (json.loads(row[1]) if row[1] else {}).get("rings") or [], **values})
    return out


def read_openings_of(arcpy, path: str, ids) -> list:
    """その建物の口（線は lon, lat）。"""
    op = _present(arcpy, path, _fields(OPENING))
    cols = [op["id"], op["building"], op["bottom"], op["top"], "SHAPE@JSON"]
    out = []
    for chunk in _chunks(ids):
        with arcpy.da.SearchCursor(path, cols, _where_in(op["building"], chunk), spatial_reference=_wgs84(arcpy)) as cursor:
            for oid, building, bottom, top, text in cursor:
                paths = (json.loads(text) if text else {}).get("paths") or []
                pts = [p for path_ in paths for p in path_]
                if oid and len(pts) >= 2:
                    out.append({"id": str(oid), "building": str(building or ""), "bottom": bottom, "top": top, "line": [pts[0], pts[-1]]})
    return out


def from_ledger(arcpy, workspace: str, ids=None, method: str = "auto", dry_run: bool = False, log=print) -> dict:
    """
    台帳の屋根の形のある建物の 3D を、台帳の数値と口から作り直す（プラグインが 3D の表に書けないサーバーのとき。
    2026-11-30 tsudo「プラグインからも書く」: 受けないサーバーではこのスクリプトで）。3D の行は建物ごとに入れ替える。
    """
    paths = {t: _path(workspace, t) for t in (LEDGER, BUILDING3D, OPENING)}
    for t in (LEDGER, BUILDING3D):
        if not arcpy.Exists(paths[t]):
            raise SystemExit(f"{t} がない（create_tables.py で作る）")
    bs = shape_module()
    rows = read_ledger_roofs(arcpy, paths[LEDGER], ids)
    openings = read_openings_of(arcpy, paths[OPENING], [r["id"] for r in rows]) if arcpy.Exists(paths[OPENING]) and rows else []
    buildings = ledger_buildings(bs, rows, openings)
    counts = {"ledgerRoofs": len(rows), "shapes": len(buildings), "openings": len(openings)}
    for b in buildings:
        for note in b["notes"]:
            log(f"  {b['id']}: {note}")
    if dry_run or not buildings:
        return counts
    data = {"buildings": buildings}
    bases = {b["id"]: float(b["base"] or 0.0) for b in buildings}
    shapes3d, counts["method"] = make_3d(arcpy, data, bases, method, log)
    counts["shapes3d"] = len(shapes3d)
    sr = arcpy.Describe(paths[BUILDING3D]).spatialReference
    with editing(arcpy, workspace, [paths[BUILDING3D]]):
        counts["buildings3dReplaced"] = put_3d(arcpy, paths[BUILDING3D], buildings, shapes3d, bases, sr, _dt.datetime.now())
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
    parser = argparse.ArgumentParser(description="建物のファイル（tools/osm_buildings.html）を建物台帳と見通しの表に入れる")
    parser.add_argument("--file", help="建物のファイル（mikage_buildings_….json）。--from-ledger では要らない")
    parser.add_argument("--workspace", required=True, help="表のある .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--dem", help="標高のラスター（建物の中心の標高を BASE_ELEVATION に入れる）")
    parser.add_argument("--method", default="auto", choices=("auto",) + METHODS, help="3D の作り方（既定 auto: 順に試す）")
    parser.add_argument("--no-links", action="store_true", help="地名との紐付けを作らない")
    parser.add_argument("--check", action="store_true", help="3D の書き込み方を試すだけ（表は変えない）")
    parser.add_argument("--dry-run", action="store_true", help="入れる数だけ出す（表は変えない）")
    parser.add_argument("--from-ledger", action="store_true",
                        help="ファイルからではなく、台帳の屋根の形のある建物の 3D を台帳の数値と口から作り直す（プラグインが 3D を書けないサーバーのとき）")
    parser.add_argument("--ids", help="--from-ledger で作り直す建物 ID（カンマ区切り。なければ屋根の形のある建物すべて）")
    args = parser.parse_args(argv)
    if args.from_ledger:
        import arcpy  # ArcGIS Pro の Python にだけある

        ids = [i.strip() for i in (args.ids or "").split(",") if i.strip()] or None
        counts = from_ledger(arcpy, args.workspace, ids, args.method, args.dry_run)
        names = {"ledgerRoofs": "台帳の屋根の形のある建物", "shapes": "形を作った建物", "openings": "口", "method": "3D の書き込み方",
                 "shapes3d": "3D を作った", "buildings3dReplaced": "前の 3D の行を消した"}
        for key, label in names.items():
            if key in counts:
                print(f"  {label}: {counts[key]}")
        if args.dry_run:
            print("（--dry-run: 何も変えていない）")
        return 0
    if not args.file:
        parser.error("--file か --from-ledger を指定する")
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
    names = {"ledgerNew": "台帳に足す建物", "ledgerChanged": "台帳の値が変わる建物", "keptByHand": "手で直してあって残した項目",
             "categories": "用途（カテゴリー）が合った建物", "notInFile": "範囲の中でファイルにない OSM の建物（消していない）",
             "ledgerAdded": "台帳に足した", "ledgerUpdated": "台帳を直した", "changesWritten": "変更の記録",
             "buildings3dReplaced": "3D を入れ替え", "shapes3d": "3D を作った",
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
