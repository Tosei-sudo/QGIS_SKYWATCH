"""建物のファイル（tools/osm_buildings.html が出す MIKAGE の建物ファイル）を、建物台帳と見通しの表に入れる（ArcGIS Pro の ArcPy）。

2026-11-29 tsudo「OSM から指定の範囲を LOD2 か 3 にするツール」「出力を ArcGIS で取り込みたい」→ 取り込みは
このスクリプトで表に直接入れる（質問カードの答え）。同じ日「ミカゲとして汎用的に建物を管理したい」→ 平面形の表は
建物台帳（TBL_BUILDING）になり、手で直した値は取り込みで上書きしない（MANUAL_FIELDS）。

使い方（ArcGIS Pro の Python で。表に書き込めるユーザーで接続した .sde を渡す）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" import_buildings.py ^
        --file mikage_buildings_20261129_35.295_139.755.json --workspace C:\\gis\\connections\\mikage_owner.sde

はじめての環境では先に --check（表には何も書かずに点検する。--dry-run も同じ）:

    ... import_buildings.py --file ….json --workspace ….sde --check

--check が見ること（2026-11-30 tsudo「チェックモードは OBJ を作るやつになってた」→ 表と形を点検するものに直した）:
表があるか・形状の種類（台帳はポリゴン、3D はマルチパッチ、口はライン）・書くのに要る列・座標系・バージョン対応、
全部の建物の平面形・口の線・3D を作れるか（3D は一時のファイル ジオデータベースに試しに入れて消す）、
取り込むと何棟足して何棟直すか。最後に「×」の数を出す（0 ならそのまま取り込める）。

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
   このスクリプトが作った紐付け（SOURCE が「建物の取り込み（自動）」）だけ入れ替え、手で入れた紐付けは残す。
   同じ建物と地名の行がほかにあれば作らない（MIKAGE の建物ドックで外した紐付けは LINK_KIND「外した」の行で残るので、
   作り直さない）

高さ（Z）は建物の足もとから（0 m）。--dem に標高のラスターを渡すと、建物の中心の標高を BASE_ELEVATION に入れ、
3D をその高さに置く。渡さなければ BASE_ELEVATION は 0（プラグインは点のまわりの地面を平らと見る）。

3D の書き込み（2026-11-30 tsudo「SDE 書き込みツール、unsupported ジオメトリタイプエラーになる」で直した。前は Esri JSON を
arcpy.AsShape でマルチパッチにしようとしていたが、AsShape が作れるのは点・マルチポイント・ライン・ポリゴンだけ。
2026-12-01 tsudo（ArcGIS Pro 3.3.2）「Shapefile だと unsupported ジオメトリ、OBJ を指定すると KeyError: triangles」で
もう一度直した: ArcPy の Python の形（カーソルの SHAPE@）ではマルチパッチを確かに扱えないので、形はジオプロセシングの
ツールだけで動かす）: ArcPy にはマルチパッチを点から作る方法がないので、形式の決まったファイルに書き、ツールで
一時のファイル ジオデータベース（scratchGDB）のマルチパッチの表（3D の表の座標系）に入れ、属性（BUILDING_ID など）を
カーソルで入れて（形には触らない）、追加（arcpy.management.Append）で 3D の表に入れる。
- shapefile（既定）: マルチパッチのシェープファイル（Esri Shapefile Technical Description の MultiPatch。面ごとに
  外側の輪、扉・窓の穴は内側の輪。WGS84）を一時フォルダに書き、追加で一時の表に入れる（座標系はツールが変える）。
  拡張機能は要らない
- obj: 建物ごとの OBJ（三角形のない面は三角形に分ける。PLATEAU の面）を書き、3D ファイルのインポート
  （arcpy.ddd.Import3DFiles）で読み、追加で一時の表に入れる。3D Analyst が要る場合がある
既定（auto）は shapefile、だめなら obj。どちらも使えなければ 3D は書かずに、台帳・口・紐付けだけ入れる
（プラグインは台帳の外形・高さ・屋根の形で立体を作る）。作った形の高さは、ArcPy が形を読めれば確かめ（合わない建物は
入れない）、読めなければ確かめずに入れる。3D の表への追加がだめなら 1 棟ずつ（カーソル）入れてみる。一時のファイルと表は
終わったら消す。エラーにはスクリプトのどこ（関数と行）で止まったかも付けて出す。

書き込みは 1 回の編集で行い、途中でエラーになれば全部取り消す（.sde のとき。表は元のまま）。3D の行だけは、入れられ
なかった建物を飛ばして続ける（その建物の前の 3D は残す）。エラーにはどの表のどの段階かを付けて出す。

PLATEAU（国の 3D 都市モデル）の建物（2026-12-01 tsudo「プラトーも取り込めるようにしたい」→ 質問カード「ArcPy から」
「PLATEAU で上書き」）: CityGML を plateau_buildings.py で建物ファイルと同じ形にして、上と同じ手順で入れる。

    ... import_buildings.py --plateau 13101_chiyoda-ku_city_2024_citygml_1_op.zip --mesh 53394525 --workspace ….sde [--check]
    ... import_buildings.py --fetch-plateau 53394525,53394526 --workspace ….sde [--download-to D:\\plateau]
    ... import_buildings.py --plateau 27100_osaka-shi_city_2025_citygml_1_op.zip --workspace ….sde --from 68

- --plateau は市区町村の zip・それを展開したフォルダー・bldg の gml。--fetch-plateau は PLATEAU のデータカタログで
  メッシュ番号か範囲（西,南,東,北）の gml を探して落とす
- --mesh を省くと全部のメッシュ。1 万棟ほどずつ gml の切れ目で分けて、1 回ずつ（1 回の編集で）入れる（plateau_batches）
- 途中の回で止まったら、同じコマンドに --from <止まった回> を付けて続きから（前の回は読むだけで書かない。
  2026-12-01 tsudo「68 回目で止まって、再度やるにもまた頭から」→ 質問カード「回の番号で続きから」。試し直しはしない）
- 外形が半分以上重なる OSM か PLATEAU から入れた建物は、その ID を引き継いで値と 3D を PLATEAU にする（手で直した項目は残す）。
  手で入れた建物と重なる PLATEAU の建物は入れない（take_over）
- 出典（SOURCE）が「PLATEAU」で始まる建物は、OSM のファイルの取り込みで変えない。重なる OSM の建物も足さない（keep_plateau）
- 地面の標高は PLATEAU の標高（T.P.）。--dem は使わない

台帳の数値から 3D を作り直す（--from-ledger。2026-11-30 tsudo「プラグインからも書く」: 3D の表への書き込みを受けない
サーバーでは、プラグインは台帳の数値と口だけ保存する）: 屋根の形（ROOF_SHAPE）のある建物の 3D を、台帳の屋根の形・棟の向き・
棟と軒の高さと口（TBL_BUILDING_OPENING）から作り、TBL_BUILDING_3D の行を入れ替える（3D の作り方と書き込みは上と同じ）（出典「MIKAGE（数値から）」）。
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
import shutil
import struct
import sys
import tempfile
import traceback
import urllib.error
import uuid
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager

import mikage_schema as schema
import plateau_buildings as plateau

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
#: 3D の作り方（auto はこの順に試す）。
METHODS = ("shapefile", "obj")
METHOD_TEXT = {"shapefile": "マルチパッチのシェープファイルを一時フォルダに書き、追加（Append）で一時の表に入れた",
               "obj": "OBJ を一時フォルダに書き、3D ファイルのインポートと追加（Append）で一時の表に入れた"}
#: --from-ledger が作った 3D の出典（プラグインの「立体の編集」と同じ。core/building_3d.MIKAGE_SOURCE）。
LEDGER_SOURCE = "MIKAGE（数値から）"
BATCH = 200
WGS84 = 4326
#: 表の形状（Describe の shapeType、小文字）。None は形状なしでもよい。違う表には書かない。
SHAPES = {"TBL_BUILDING": ("polygon",), "TBL_BUILDING_CHANGE": ("polygon", None), "TBL_BUILDING_3D": ("multipatch",),
          "TBL_BUILDING_OPENING": ("polyline",), "TBL_NAMED_AREA": ("polygon",)}
SHAPE_TEXT = {"polygon": "ポリゴン", "polyline": "ライン", "multipatch": "マルチパッチ", "point": "ポイント", None: "形状なし"}
#: 書く（読む）のに要る列（役割）。ない表には書かない。
NEEDED = {"TBL_BUILDING": ("id",), "TBL_BUILDING_CHANGE": ("building", "field", "old", "new"),
          "TBL_BUILDING_3D": ("id", "name", "lod", "base", "source", "sourceDate"),
          "TBL_BUILDING_OPENING": ("id", "name", "kind", "building", "facing", "bottom", "top", "note", "state"),
          "TBL_BUILDING_AREA_LINK": ("building", "namedArea", "kind", "source", "note"), "TBL_NAMED_AREA": ("id",),
          "TBL_AREA_CATEGORY": ("id", "nameEn")}
#: 3D の行を入れるエラーがこの数続いたら（1 棟も入らずに）3D はあきらめる（同じエラーを全部の建物で出さない）。
GIVE_UP = 3
#: 同じ建物と見る外形の重なり（小さいほうの外形の割合）。2026-12-01 tsudo の質問カード「PLATEAU で上書き」: 半分以上。
SAME_BUILDING = 0.5
#: 台帳の行を読む範囲を、ファイルの範囲からこれだけ（度、約 50 m）広げる（範囲の縁にかかる建物も重なりを見る）。
NEAR_MARGIN = 0.0005


class StepError(RuntimeError):
    """どの表のどの段階のエラーか（取り込みを止めた）。"""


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


def is_plateau(source) -> bool:
    """出典が PLATEAU（台帳の SOURCE・ファイルの source が「PLATEAU」で始まる）。"""
    return str(source or "").strip().upper().startswith(plateau.SOURCE)


def from_osm(bid, source) -> bool:
    """OSM から入れた建物（ID が OSM- か、出典が OSM）。"""
    return str(bid or "").startswith("OSM-") or str(source or "").strip().upper().startswith("OSM")


def category_of(b: dict, categories: dict):
    """建物の用途のカテゴリー ID: kind（OSM の building の値）、なければ kindNames（PLATEAU の用途の名前）で。なければ None。"""
    for key in [b.get("kind")] + list(b.get("kindNames") or []):
        found = categories.get(str(key or "").strip().casefold())
        if found:
            return found
    return None


def _box_of(rings):
    pts = [p for r in rings for p in r]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)) if pts else None


def outline_area(rings) -> float:
    """外形の面積（経度・緯度のまま。穴は引く。比べるだけに使う）。"""
    rs = clean_rings(rings)
    if not rs:
        return 0.0
    outer = max(abs(_area(r)) for r in rs)
    return max(0.0, 2 * outer - sum(abs(_area(r)) for r in rs)) if len(rs) > 1 else outer


def overlap(a, b, grid: int = 12) -> float:
    """
    2 つの外形（(経度, 緯度) の輪）の重なり: 小さいほうの外形のうち、もう一方に入る割合（0〜1）。小さいほうの外形の箱に
    grid × grid の点を置き、小さいほうに入る点のうちもう一方にも入る点の割合で見る（点が入らない細い外形は頂点で）。
    """
    ra, rb = clean_rings(a), clean_rings(b)
    if not ra or not rb:
        return 0.0
    if outline_area(ra) > outline_area(rb):
        ra, rb = rb, ra
    x0, y0, x1, y1 = _box_of(ra)
    pts = [(x0 + (x1 - x0) * (i + 0.5) / grid, y0 + (y1 - y0) * (j + 0.5) / grid) for i in range(grid) for j in range(grid)]
    pts = [p for p in pts if inside(p[0], p[1], ra)] or [p for r in ra for p in r]
    return sum(1 for x, y in pts if inside(x, y, rb)) / len(pts)


class OutlineIndex:
    """台帳の行の外形を、経度・緯度の升目で引けるようにする（重なりを見る相手を近くの行だけにする）。"""
    CELL = 0.001

    def __init__(self, rows):
        self.cells: dict = {}
        for row in rows:
            box = _box_of(clean_rings(row["rings"]))
            if box is None:
                continue
            row["box"] = box
            for key in self._keys(box):
                self.cells.setdefault(key, []).append(row)

    def _keys(self, box):
        c = self.CELL
        for i in range(int(math.floor(box[0] / c)), int(math.floor(box[2] / c)) + 1):
            for j in range(int(math.floor(box[1] / c)), int(math.floor(box[3] / c)) + 1):
                yield i, j

    def near(self, rings):
        """外形の箱と箱が重なる行。"""
        box = _box_of(clean_rings(rings))
        if box is None:
            return []
        seen, out = set(), []
        for key in self._keys(box):
            for row in self.cells.get(key, ()):
                b = row["box"]
                if id(row) in seen or b[2] < box[0] or b[0] > box[2] or b[3] < box[1] or b[1] > box[3]:
                    continue
                seen.add(id(row))
                out.append(row)
        return out


def same_place(b: dict, rows, index: OutlineIndex):
    """建物と同じ場所（外形が SAME_BUILDING 以上重なる）の台帳の行 [(重なり, 行)]（重なりの大きい順）。"""
    out = []
    for row in index.near(b["footprint"]):
        k = overlap(b["footprint"], row["rings"])
        if k >= SAME_BUILDING:
            out.append((k, row))
    return sorted(out, key=lambda x: -x[0])


def _rename(data: dict, renames: dict) -> None:
    for b in data.get("buildings") or []:
        if b["id"] in renames:
            b["id"] = renames[b["id"]]
    for o in data.get("openings") or []:
        if o.get("building") in renames:
            o["building"] = renames[o["building"]]


def _drop(data: dict, ids) -> None:
    ids = set(ids)
    data["buildings"] = [b for b in data.get("buildings") or [] if b["id"] not in ids]
    data["openings"] = [o for o in data.get("openings") or [] if o.get("building") not in ids]


def take_over(data: dict, rows) -> dict:
    """
    PLATEAU のファイルの建物を台帳の建物に合わせる（2026-12-01 tsudo の質問カード「PLATEAU で上書き」）。data を書き換える。
    rows: 範囲の近くの台帳の行（ledger_near）。
    - 台帳に同じ ID の行があればその行（前の取り込みの PLATEAU の建物）
    - なければ、外形が半分以上重なる OSM か PLATEAU から入れた行（解体済みは除く）の ID を引き継ぐ（値と 3D は PLATEAU に
      なり、手で直した項目は残る）。1 つの行を引き継ぐのは、いちばん重なる 1 棟だけ
    - 手で入れた建物（OSM・PLATEAU 以外。解体済みは除く）と半分以上重なる建物は入れない（手の建物を残す）
    答え: {"renamed": [(PLATEAU の ID, 引き継いだ ID)], "manual": [(PLATEAU の ID, 手の建物の ID)]}。
    """
    have = {r["id"] for r in rows}
    file_ids = {b["id"] for b in data.get("buildings") or []}
    live = [r for r in rows if r.get("state") != DEMOLISHED and r["id"] not in file_ids]
    index = OutlineIndex(live)
    pairs, manual = [], []
    for b in data.get("buildings") or []:
        if b["id"] in have:
            continue
        hits = same_place(b, live, index)
        hand = next((r for _k, r in hits if not (from_osm(r["id"], r.get("source")) or is_plateau(r.get("source"))
                                                 or str(r["id"]).startswith(plateau.PREFIX))), None)
        if hand is not None:
            manual.append((b["id"], hand["id"]))
            continue
        pairs += [(k, b["id"], r["id"]) for k, r in hits]
    renames, taken = {}, set()
    for _k, bid, rid in sorted(pairs, key=lambda x: -x[0]):
        if bid in renames or rid in taken:
            continue
        renames[bid] = rid
        taken.add(rid)
    _drop(data, [bid for bid, _ in manual])
    _rename(data, renames)
    return {"renamed": sorted(renames.items()), "manual": manual}


def keep_plateau(data: dict, existing: dict, rows) -> dict:
    """
    OSM のファイルの取り込みで、PLATEAU から入れた建物を変えない（2026-12-01 tsudo の質問カード「PLATEAU で上書き」）。
    data を書き換える。existing: read_ledger の答え（ID → 行）。rows: 範囲の近くの台帳の行。
    - 台帳の出典が PLATEAU の建物（OSM の ID を引き継いだものも）は、台帳・3D・口を入れない
    - 台帳にない建物で、出典が PLATEAU の建物と外形が半分以上重なるものは足さない
    答え: {"kept": [ID], "under": [(ファイルの ID, PLATEAU の建物の ID)]}。
    """
    kept = sorted(bid for bid, row in existing.items() if is_plateau(row.get("source")))
    ours = [r for r in rows if is_plateau(r.get("source")) and r.get("state") != DEMOLISHED]
    index = OutlineIndex(ours)
    under = []
    for b in data.get("buildings") or []:
        if b["id"] in existing:
            continue
        hits = same_place(b, ours, index)
        if hits:
            under.append((b["id"], hits[0][1]["id"]))
    _drop(data, kept + [bid for bid, _ in under])
    for bid in kept:
        existing.pop(bid, None)
    return {"kept": kept, "under": under}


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
    category = category_of(b, categories)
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
    """
    範囲の中の台帳の建物（解体済みは除く）でファイルにないものの ID。rows: 台帳の行（ledger_near）。
    OSM のファイルは ID が OSM- の建物（出典が PLATEAU のものは除く）、PLATEAU のファイルは出典が PLATEAU の建物で、
    読んだ範囲（data["boxes"]: メッシュごと。なければ bbox）の中のもの。
    """
    boxes = [tuple(b) for b in data.get("boxes") or [] if len(b) == 4]
    if not boxes:
        box = bbox_of(data)
        if box is None:
            return []
        boxes = [box]
    ids = {b["id"] for b in data.get("buildings") or []}
    ours = is_plateau(data.get("source"))
    out = []
    for row in rows:
        bid, state, source = row["id"], row.get("state"), row.get("source")
        if bid in ids or state == DEMOLISHED:
            continue
        if ours and not is_plateau(source):
            continue
        if not ours and (not str(bid).startswith("OSM-") or is_plateau(source)):
            continue
        pts = [p for r in clean_rings(row["rings"]) for p in r]
        if not pts:
            continue
        x, y = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        if any(w <= x <= e and s <= y <= n for w, s, e, n in boxes):
            out.append(str(bid))
    return sorted(out)


# ---- マルチパッチのシェープファイル（Esri Shapefile Technical Description, 1998 の MultiPatch、シェープ タイプ 31） ----
SHP_MULTIPATCH, SHP_NULL = 31, 0
OUTER_RING, INNER_RING = 2, 3
#: シェープファイルの属性（行の番号 = ファイルの建物の順）。
IDX_FIELD = "IDX"
WGS84_PRJ = ('GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
             'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]')


def _normal(ring) -> tuple:
    """輪の法線（Newell。経度・緯度を m にして。右ねじの向き）。"""
    lon0, lat0 = float(ring[0][0]), float(ring[0][1])
    kx, ky = math.cos(math.radians(lat0)) * 111_320.0, 110_574.0
    pts = [((float(p[0]) - lon0) * kx, (float(p[1]) - lat0) * ky, float(p[2])) for p in ring]
    nx = ny = nz = 0.0
    for i, a in enumerate(pts):
        c = pts[(i + 1) % len(pts)]
        nx += (a[1] - c[1]) * (a[2] + c[2])
        ny += (a[2] - c[2]) * (a[0] + c[0])
        nz += (a[0] - c[0]) * (a[1] + c[1])
    return nx, ny, nz


def patches_of(b: dict, base: float = 0.0) -> list:
    """
    建物のマルチパッチのパーツ [(パーツの種類, 閉じた輪 [[lon, lat, z], …])]。面ごとに外側の輪（OuterRing）と、
    その穴（扉・窓）の内側の輪（InnerRing。外側と逆回りにそろえる）。z は足もとからの高さ + base。
    3 点ない輪は飛ばす（外側の輪を飛ばしたらその面ごと）。
    """
    out = []
    for f in b.get("faces") or []:
        outer = None
        for i, ring in enumerate(f.get("rings") or []):
            pts = _lifted(ring, base)
            if len(pts) > 1 and pts[0] == pts[-1]:
                pts = pts[:-1]
            if len(pts) < 3:
                if i == 0:
                    break
                continue
            if i == 0:
                outer = _normal(pts)
                out.append((OUTER_RING, pts + [pts[0]]))
                continue
            if sum(a * c for a, c in zip(_normal(pts), outer)) > 0:
                pts = [pts[0]] + pts[:0:-1]
            out.append((INNER_RING, pts + [pts[0]]))
    return out


def _multipatch_record(parts) -> bytes:
    """1 棟のレコードの中身（リトル エンディアン。M はなし）。パーツがなければヌルのシェープ。"""
    if not parts:
        return struct.pack("<i", SHP_NULL)
    pts = [p for _kind, ring in parts for p in ring]
    xs, ys, zs = [p[0] for p in pts], [p[1] for p in pts], [p[2] for p in pts]
    starts, k = [], 0
    for _kind, ring in parts:
        starts.append(k)
        k += len(ring)
    head = struct.pack("<i4d2i", SHP_MULTIPATCH, min(xs), min(ys), max(xs), max(ys), len(parts), len(pts))
    body = struct.pack(f"<{len(parts)}i", *starts) + struct.pack(f"<{len(parts)}i", *[kind for kind, _ in parts])
    body += struct.pack(f"<{2 * len(pts)}d", *[v for p in pts for v in p[:2]])
    body += struct.pack("<2d", min(zs), max(zs)) + struct.pack(f"<{len(pts)}d", *zs)
    return head + body


def _shp_header(file_words: int, box) -> bytes:
    """.shp・.shx の頭の 100 バイト（長さは 16 ビットの語の数）。"""
    return (struct.pack(">7i", 9994, 0, 0, 0, 0, 0, file_words) + struct.pack("<2i", 1000, SHP_MULTIPATCH)
            + struct.pack("<8d", *box))


def write_multipatch_shapefile(path: str, records, numbers=None) -> None:
    """
    マルチパッチのシェープファイル（path の .shp・.shx・.dbf・.prj）を書く。records: 1 行 1 棟の patches_of。
    属性は IDX（numbers。なければ行の番号。0 から）だけ。座標は WGS84 の経度・緯度、z は m。
    """
    numbers = list(range(len(records))) if numbers is None else list(numbers)
    stem = os.path.splitext(path)[0]
    contents = [_multipatch_record(parts) for parts in records]
    pts = [p for parts in records for _kind, ring in parts for p in ring]
    if pts:
        box = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts),
               min(p[2] for p in pts), max(p[2] for p in pts), 0.0, 0.0)
    else:
        box = (0.0,) * 8
    shp_words = (100 + sum(8 + len(c) for c in contents)) // 2
    with open(stem + ".shp", "wb") as shp, open(stem + ".shx", "wb") as shx:
        shp.write(_shp_header(shp_words, box))
        shx.write(_shp_header((100 + 8 * len(contents)) // 2, box))
        offset = 50
        for n, c in enumerate(contents, start=1):
            shp.write(struct.pack(">2i", n, len(c) // 2) + c)
            shx.write(struct.pack(">2i", offset, len(c) // 2))
            offset += 4 + len(c) // 2
    # dBASE III: 数値の列 IDX（10 桁）だけ。
    today = _dt.date.today()
    width = 10
    with open(stem + ".dbf", "wb") as dbf:
        dbf.write(struct.pack("<4BIHH20x", 3, today.year - 1900, today.month, today.day, len(records), 32 + 32 + 1, 1 + width))
        dbf.write(struct.pack("<11sc4xBB14x", IDX_FIELD.encode("ascii"), b"N", width, 0))
        dbf.write(b"\r")
        for n in numbers:
            dbf.write(b" " + str(n).rjust(width).encode("ascii"))
        dbf.write(b"\x1a")
    with open(stem + ".prj", "w", encoding="ascii") as prj:
        prj.write(WGS84_PRJ)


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


_SHAPE_MODULE = []


def _open_ring(ring) -> list:
    ring = [p for p in ring]
    return ring[:-1] if len(ring) > 1 and list(ring[0]) == list(ring[-1]) else ring


def face_triangles(rings) -> list:
    """
    面（外側の輪と穴。lon, lat, z。閉じない）の三角形（点の番号は輪の順）。PLATEAU の面のように三角形のない面に。
    プラグインと同じ三角形分割（mikage/core/building_shape.triangulate3d）を、面のまわりの m にして使う。
    """
    if not _SHAPE_MODULE:
        try:
            _SHAPE_MODULE.append(shape_module())
        except SystemExit as stop:  # (OBJ が作れないだけにする)
            raise RuntimeError(str(stop)) from None
    bs = _SHAPE_MODULE[0]
    lon0, lat0 = float(rings[0][0][0]), float(rings[0][0][1])
    kx, ky = math.cos(math.radians(lat0)) * 111_320.0, 110_574.0
    local = [[((float(p[0]) - lon0) * kx, (float(p[1]) - lat0) * ky, float(p[2])) for p in ring] for ring in rings]
    return [list(t) for t in bs.triangulate3d(local)]


def obj_of(b: dict, base: float, zone: int) -> str:
    """
    建物の OBJ（UTM の m、Z が上）。面は三角形（穴はファイルの三角形で抜けている。三角形のない面は face_triangles で分ける。
    2026-12-01 tsudo「メソッドに OBJ を指定すると KeyError: triangles」: PLATEAU の面には三角形がなかった）。
    """
    lines = [f"# MIKAGE {b['id']}"]
    done = 0
    for f in b["faces"]:
        if f.get("triangles") is not None:
            rings = f["rings"]
            triangles = f["triangles"]
        else:
            rings = [_open_ring(r) for r in f["rings"]]
            rings = [r for r in rings if len(r) >= 3]
            if not rings:
                continue
            triangles = face_triangles(rings)
        pts = [p for r in rings for p in r]
        for lon, lat, z in (p[:3] for p in pts):
            x, y = utm(lon, lat, zone)
            lines.append(f"v {x:.3f} {y:.3f} {float(z) + base:.3f}")
        for i, j, k in triangles:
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


def _why(error) -> str:
    """エラーの種類と文（1 行に）と、このスクリプトのどこ（関数・行）で起きたか（どこで止まったかが分かるように）。"""
    text = " / ".join(s.strip() for s in str(error).splitlines() if s.strip())
    where = [f for f in traceback.extract_tb(error.__traceback__) if os.path.basename(f.filename) == os.path.basename(__file__)]
    out = f"{type(error).__name__}: {text}"
    if where:
        f = where[-1]
        out += f"（{f.name} の {f.lineno} 行目" + (f": {f.line.strip()}" if f.line else "") + "）"
    return out


def _z_fits(geometry, b: dict, base: float):
    """
    作った形がマルチパッチで高さの幅がファイルと合うか（True・False）。None は ArcPy がこの形の属性を出さず確かめられない。
    """
    if geometry is None:
        return False
    try:
        kind = str(geometry.type).lower()
        ext = geometry.extent
        zmin, zmax = float(ext.ZMin), float(ext.ZMax)
    except Exception:  # noqa: BLE001 (ArcPy の版でマルチパッチの属性の出し方が違う)
        return None
    if kind != "multipatch":
        return False
    lo, hi = z_range(b)
    return abs((zmax - zmin) - (hi - lo)) < 0.5 and abs(zmin - (lo + base)) < 0.5


class Made3D:
    """
    作った 3D: 一時のファイル ジオデータベース（scratchGDB）のマルチパッチの表（3D の表の座標系。列 IDX = 建物の番号）。
    建物 ID の並び（ids）として数え・回せる。終わったら drop で消す。
    """

    def __init__(self, arcpy, path: str, buildings, method: str):
        self.arcpy, self.path, self.method = arcpy, path, method
        self.buildings = list(buildings)
        self.index = {}  # 建物 ID → IDX（表にある建物）

    @property
    def ids(self) -> list:
        return [b["id"] for b in self.buildings if b["id"] in self.index]

    def __len__(self):
        return len(self.index)

    def __iter__(self):
        return iter(self.ids)

    def __contains__(self, bid):
        return bid in self.index

    def drop(self) -> None:
        try:
            if self.arcpy.Exists(self.path):
                self.arcpy.management.Delete(self.path)
        except Exception:  # noqa: BLE001 - 一時の表が消せなくても続ける
            pass


def _scratch(arcpy, stem: str) -> str:
    """一時のファイル ジオデータベースの表のパス（前の同じ名前は消す）。"""
    path = os.path.join(arcpy.env.scratchGDB, f"{stem}_{os.getpid()}")
    if arcpy.Exists(path):
        arcpy.management.Delete(path)
    return path


def _new_multipatch(arcpy, path: str, sr) -> None:
    """一時のマルチパッチの表（Z あり、列 IDX）。"""
    gdb, name = os.path.split(path)
    arcpy.management.CreateFeatureclass(gdb, name, "MULTIPATCH", has_z="ENABLED", spatial_reference=sr)
    arcpy.management.AddField(path, IDX_FIELD, "LONG")


def shapefile_3d(arcpy, buildings, bases: dict, sr=None) -> Made3D:
    """
    マルチパッチのシェープファイル（WGS84）を一時フォルダに書き、ジオプロセシングの追加（Append）で一時の表（sr の座標系）に
    入れる。ArcPy の Python の形（Geometry）は通さない。読めなければ例外。一時フォルダは消す。
    """
    work = tempfile.mkdtemp(prefix="mikage_3d_")
    made = Made3D(arcpy, _scratch(arcpy, "mikage_3d"), buildings, "shapefile")
    try:
        shp = os.path.join(work, "mikage_3d.shp")
        records = [(i, patches_of(b, bases.get(b["id"], 0.0))) for i, b in enumerate(buildings)]
        records = [(i, parts) for i, parts in records if parts]
        if not records:
            raise ValueError("面のある建物がない")
        write_multipatch_shapefile(shp, [parts for _i, parts in records], [i for i, _parts in records])
        _new_multipatch(arcpy, made.path, sr)
        arcpy.management.Append([shp], made.path, "NO_TEST")
        return made
    except BaseException:
        made.drop()
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def obj_3d(arcpy, buildings, bases: dict, sr=None) -> Made3D:
    """
    建物ごとの OBJ を一時フォルダに書き、3D ファイルのインポート（Import3DFiles）で読み、追加（Append）で一時の表（sr の座標系）に
    入れる。ArcPy の Python の形は通さない。読めなければ例外。
    """
    lon, lat = centre_of(buildings[0])
    zone = utm_zone(lon)
    utm_sr = arcpy.SpatialReference((32700 if lat < 0 else 32600) + zone)
    work = tempfile.mkdtemp(prefix="mikage_obj_")
    made = Made3D(arcpy, _scratch(arcpy, "mikage_3d"), buildings, "obj")
    imported = _scratch(arcpy, "mikage_obj")
    try:
        names = {}
        for i, b in enumerate(buildings):
            stem = f"b{i:06d}"
            names[stem] = i
            with open(os.path.join(work, stem + ".obj"), "w", encoding="ascii") as f:
                f.write(obj_of(b, bases.get(b["id"], 0.0), zone))
        if arcpy.CheckExtension("3D") == "Available":
            arcpy.CheckOutExtension("3D")
        arcpy.ddd.Import3DFiles(work, imported, "ONE_FILE_ONE_FEATURE", utm_sr, "Z_IS_UP", "OBJ")
        texts = [f.name for f in arcpy.ListFields(imported) if f.type == "String"]
        arcpy.management.AddField(imported, IDX_FIELD, "LONG")
        found = 0
        with arcpy.da.UpdateCursor(imported, [IDX_FIELD] + texts) as cursor:
            for row in cursor:
                for value in row[1:]:
                    stem = os.path.splitext(os.path.basename(str(value or "")))[0].lower()
                    if stem in names:
                        row[0] = names[stem]
                        cursor.updateRow(row)
                        found += 1
                        break
        if found < len(buildings):
            raise RuntimeError(f"3D ファイルのインポートで {len(buildings)} 棟のうち {found} 棟しか読めない（ファイル名の属性がない）")
        _new_multipatch(arcpy, made.path, sr)
        arcpy.management.Append([imported], made.path, "NO_TEST")
        return made
    except BaseException:
        made.drop()
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
        try:
            if arcpy.Exists(imported):
                arcpy.management.Delete(imported)
        except Exception:  # noqa: BLE001 - 一時の表が消せなくても続ける
            pass


def _look_over(arcpy, made: Made3D, bases: dict, log) -> None:
    """
    一時の表の行を確かめて made.index を作る。形が読めて高さが合わない行・ない建物の行は消す。ArcPy が形を出さなければ
    （Python の形でマルチパッチを読めない版）、確かめずに全部の行を使う。
    """
    by_idx = dict(enumerate(made.buildings))
    bad, unchecked = set(), None
    try:
        with arcpy.da.SearchCursor(made.path, [IDX_FIELD, "SHAPE@"]) as cursor:
            for idx, g in cursor:
                b = by_idx.get(int(idx)) if idx is not None else None
                fits = _z_fits(g, b, bases.get(b["id"], 0.0)) if b else False
                if fits is None:
                    raise RuntimeError("マルチパッチの範囲（extent）が読めない")
                if not fits or b["id"] in made.index:
                    bad.add(idx)
                else:
                    made.index[b["id"]] = int(idx)
    except Exception as error:  # noqa: BLE001
        unchecked = error
        made.index.clear()
        bad.clear()
        with arcpy.da.SearchCursor(made.path, [IDX_FIELD]) as cursor:
            for (idx,) in cursor:
                b = by_idx.get(int(idx)) if idx is not None else None
                if b is None or b["id"] in made.index:
                    bad.add(idx)
                else:
                    made.index[b["id"]] = int(idx)
        log(f"  ! 作った 3D の形を ArcPy で読んで高さを確かめられない（確かめずに入れる）: {_why(unchecked)}")
    if bad:
        with arcpy.da.UpdateCursor(made.path, [IDX_FIELD]) as cursor:
            for (idx,) in cursor:
                if idx in bad:
                    cursor.deleteRow()


def make_3d(arcpy, buildings, bases: dict, sr=None, method: str = "auto", log=print) -> tuple:
    """
    3D（Made3D: 一時の表）と使った方法。auto は shapefile、だめなら obj。作れなかった建物・方法は log に出す（どこで止まったかも）。
    どの方法でも作れなければ (None, None)。
    """
    if not buildings:
        return None, None
    makers = {"shapefile": shapefile_3d, "obj": obj_3d}
    for m in (METHODS if method == "auto" else (method,)):
        try:
            made = makers[m](arcpy, buildings, bases, sr)
            _look_over(arcpy, made, bases, log)
        except Exception as error:  # noqa: BLE001 (ArcPy の版で例外の種類が違う)
            log(f"  3D の作り方 {m}: × 作れない: {_why(error)}")
            continue
        if not made:
            made.drop()
            log(f"  3D の作り方 {m}: × 一時の表に入ったがマルチパッチでないか高さが合わない")
            continue
        log(f"  3D の作り方 {m}: ○ {len(made)} / {len(buildings)} 棟（{METHOD_TEXT[m]}）")
        bad = [b["id"] for b in buildings if b["id"] not in made]
        if bad:
            log(f"  ! 3D を作れなかった建物 {len(bad)} 棟（台帳だけ入れる）: {', '.join(bad[:10])}{' ほか' if len(bad) > 10 else ''}")
        return made, m
    return None, None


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
    with _step("編集", "編集を始める（バージョン対応 " + ("あり" if versioned else "なし") + "）"):
        editor = arcpy.da.Editor(workspace)
        editor.startEditing(False, versioned)
        editor.startOperation()
    try:
        yield
    except BaseException:
        editor.abortOperation()
        editor.stopEditing(False)
        raise
    with _step("編集", "保存する"):
        editor.stopOperation()
        editor.stopEditing(True)


def _title(table: str) -> str:
    t = schema.BY_NAME.get(table)
    return t.title if t else table


@contextmanager
def _step(table: str, what: str):
    """エラーにどの表のどの段階かを付ける（StepError）。"""
    try:
        yield
    except StepError:
        raise
    except Exception as error:  # noqa: BLE001 (ArcPy の版で例外の種類が違う)
        where = f"{table}（{_title(table)}）" if table in schema.BY_NAME else table
        raise StepError(f"{where}の「{what}」で止まった: {type(error).__name__}: {str(error).strip()}") from error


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
    """
    TBL_AREA_CATEGORY の英語名（小文字）と名前 → カテゴリー ID（無効のものは除く。同じ名前は先の行。英語名と名前が
    同じなら英語名の行）。名前は PLATEAU の用途の名前（工場・共同住宅など）を合わせる。
    """
    c = _fields(CATEGORY)
    names = {f.name.upper() for f in arcpy.ListFields(path)}
    ja = c["name"].upper() in names
    cols = [c["id"], c["nameEn"]] + ([c["name"]] if ja else []) + ([c["active"]] if c["active"].upper() in names else [])
    english, japanese = {}, {}
    with arcpy.da.SearchCursor(path, cols) as cursor:
        for row in cursor:
            row = list(row) + [None] * (4 - len(row))
            active = row[3] if ja else row[2]
            if len(cols) > (3 if ja else 2) and active is not None and not active:
                continue
            for out, value in ((english, row[1]), (japanese, row[2] if ja else None)):
                key = str(value or "").strip().casefold()
                if key and row[0] and key not in out:
                    out[key] = str(row[0])
    return {**japanese, **english}


def _present(arcpy, path: str, fields: dict) -> dict:
    """表にある項目だけ（役割 → 名前）。"""
    names = {f.name.upper() for f in arcpy.ListFields(path)}
    return {r: n for r, n in fields.items() if n.upper() in names}


def read_ledger(arcpy, path: str, ids) -> dict:
    """台帳のファイルの建物の行（plan_ledger の existing の形。出典 "source" も）。"""
    f = _present(arcpy, path, _fields(LEDGER))
    roles = [r for r, _k in IMPORTED if r in f]
    extra = [r for r in ("manual", "source") if r in f]
    cols = [f["id"], "SHAPE@JSON"] + [f[r] for r in roles] + [f[r] for r in extra]
    out = {}
    for chunk in _chunks(ids):
        with arcpy.da.SearchCursor(path, cols, _where_in(f["id"], chunk), spatial_reference=_wgs84(arcpy)) as cursor:
            for row in cursor:
                rings = (json.loads(row[1]) if row[1] else {}).get("rings") or []
                values = dict(zip(roles, row[2:2 + len(roles)]))
                more = dict(zip(extra, row[2 + len(roles):]))
                out[str(row[0])] = {"manual": manual_names(more.get("manual")), "rings": rings, "values": values,
                                    "names": {r: f[r] for r in roles}, "source": more.get("source")}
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


def near_box(data: dict):
    """台帳の行を読む範囲 (西, 南, 東, 北): ファイルの範囲か建物の外形の範囲を NEAR_MARGIN 広げたもの。建物がなければ None。"""
    box = bbox_of(data)
    pts = [p for b in data.get("buildings") or [] for r in b.get("footprint") or [] for p in r]
    if pts:
        fp = (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))
        box = fp if box is None else (min(box[0], fp[0]), min(box[1], fp[1]), max(box[2], fp[2]), max(box[3], fp[3]))
    if box is None:
        return None
    m = NEAR_MARGIN
    return box[0] - m, box[1] - m, box[2] + m, box[3] + m


def ledger_near(arcpy, path: str, box) -> list:
    """
    範囲の中の台帳の行 [{"id", "rings", "state", "source", "base"}]（外形の箱が範囲にかかるもの）。範囲で引く
    （SearchCursor の spatial_filter）。その版の ArcPy・表で引けなければ全部読んで範囲で絞る。
    """
    if box is None:
        return []
    f = _present(arcpy, path, _fields(LEDGER))
    extra = [r for r in ("state", "source", "base") if r in f]
    cols = [f["id"], "SHAPE@JSON"] + [f[r] for r in extra]
    w = _wgs84(arcpy)

    def rows(**options):
        out = []
        with arcpy.da.SearchCursor(path, cols, spatial_reference=w, **options) as cursor:
            for row in cursor:
                rings = (json.loads(row[1]) if row[1] else {}).get("rings") or []
                got = _box_of(clean_rings(rings))
                if not row[0] or got is None or got[2] < box[0] or got[0] > box[2] or got[3] < box[1] or got[1] > box[3]:
                    continue
                out.append({"id": str(row[0]), "rings": rings, **dict(zip(extra, row[2:]))})
        return out

    try:
        area = arcpy.Extent(box[0], box[1], box[2], box[3], spatial_reference=w).polygon
        return rows(spatial_filter=area)
    except Exception:  # noqa: BLE001 - spatial_filter is Pro 3.2 and later
        return rows()


ALL_TABLES = (LEDGER, CHANGE, BUILDING3D, OPENING, AREA_LINK, NAMED_AREA, CATEGORY)


def _sr_text(sr) -> str:
    if sr is None:
        return "なし"
    name, code = str(getattr(sr, "name", "") or ""), getattr(sr, "factoryCode", 0) or 0
    return f"{name}（{code}）" if name and code else (name or str(code) or "不明")


def inspect_table(arcpy, path: str, table: str) -> dict:
    """
    表の様子（読むだけ）: exists・shape（小文字）・sr・versioned・tracking・storage・missing（書くのに要る列でないもの）・
    lacking（ほかのない列）・usable（書ける形か）・problem（usable でない理由）。
    """
    info = {"table": table, "exists": False, "usable": False, "problem": "", "missing": [], "lacking": [], "shape": None, "sr": None}
    try:
        info["exists"] = bool(arcpy.Exists(path))
        if not info["exists"]:
            info["problem"] = "ない（create_tables.py で作る）"
            return info
        d = arcpy.Describe(path)
        shape = getattr(d, "shapeType", None)
        info["shape"] = str(shape).lower() if shape else None
        info["sr"] = getattr(d, "spatialReference", None) if shape else None
        info["hasZ"] = getattr(d, "hasZ", None)
        info["versioned"] = bool(getattr(d, "isVersioned", False))
        info["tracking"] = bool(getattr(d, "editorTrackingEnabled", False))
        info["storage"] = getattr(d, "geometryStorage", None)
        names = {f.name.upper() for f in arcpy.ListFields(path)}
    except Exception as error:  # noqa: BLE001
        info["problem"] = f"確かめられない: {type(error).__name__}: {str(error).strip()}"
        return info
    fields = _fields(table)
    info["missing"] = [fields[r] for r in NEEDED.get(table, ()) if fields[r].upper() not in names]
    info["lacking"] = [f for f in fields.values() if f.upper() not in names and f not in info["missing"]]
    want = SHAPES.get(table)
    if want is not None and info["shape"] not in want:
        got = SHAPE_TEXT.get(info["shape"], info["shape"])
        info["problem"] = f"形状が{got}（{SHAPE_TEXT[want[0]]}のはず。create_tables.py は作り直さないので、退避して消してから作る）"
    elif info["missing"]:
        info["problem"] = f"書くのに要る列がない: {', '.join(info['missing'])}（create_tables.py で足す）"
    else:
        info["usable"] = True
    return info


def inspect_tables(arcpy, workspace: str) -> dict:
    return {t: inspect_table(arcpy, _path(workspace, t), t) for t in ALL_TABLES}


def log_table_problems(tables: dict, links: bool, log=print) -> None:
    """取り込みの前に、書けない表とそのために入れないものを出す。"""
    for t in (LEDGER, BUILDING3D, OPENING):
        if not tables[t]["usable"]:
            log(f"  ! {t}（{_title(t)}）: {tables[t]['problem']}。入れない")
    if tables[LEDGER]["usable"] and not tables[CHANGE]["usable"]:
        log(f"  ! {CHANGE}（{_title(CHANGE)}）: {tables[CHANGE]['problem']}。台帳は直すが変更の記録は残らない")
    if tables[LEDGER]["usable"] and not tables[CATEGORY]["usable"]:
        log(f"  ! {CATEGORY}（{_title(CATEGORY)}）: {tables[CATEGORY]['problem']}。用途は入れない")
    if links:
        for t in (AREA_LINK, NAMED_AREA):
            if not tables[t]["usable"]:
                log(f"  ! {t}（{_title(t)}）: {tables[t]['problem']}。地名との紐付けは作らない")


def prepare(arcpy, data: dict, workspace: str, tables: dict, method: str = "auto", dem=None, links: bool = True, log=print) -> dict:
    """
    取り込みの前の、読むだけの段階: 台帳に書くこと・3D の形・紐付けと数。PLATEAU のファイルは重なる OSM の建物の ID を
    引き継ぎ（take_over）、OSM のファイルは PLATEAU から入れた建物を外す（keep_plateau）。どちらも data を書き換える。
    """
    paths = {t: _path(workspace, t) for t in ALL_TABLES}
    have = {t: info["usable"] for t, info in tables.items()}
    ours = is_plateau(data.get("source"))
    counts = {"buildings": len(data.get("buildings") or []), "openings": len(data.get("openings") or [])}
    # The ledger near the file: the same buildings (PLATEAU over OSM), the ones no longer in the file.
    near, existing = [], {}
    if have[LEDGER]:
        with _step(LEDGER, "範囲の中の建物を読む"):
            near = ledger_near(arcpy, paths[LEDGER], near_box(data))
        if ours:
            taken = take_over(data, near)
            counts["takenOver"], counts["leftForManual"] = len(taken["renamed"]), len(taken["manual"])
            if taken["renamed"]:
                log(f"  OSM などの建物の ID を引き継いで PLATEAU で上書きする {len(taken['renamed'])} 棟（手で直した項目は残す）: "
                    + ", ".join(f"{a}→{b}" for a, b in taken["renamed"][:5]) + (" ほか" if len(taken["renamed"]) > 5 else ""))
            if taken["manual"]:
                log(f"  ! 手で入れた建物と重なるので入れない PLATEAU の建物 {len(taken['manual'])} 棟（手の建物を残す）: "
                    + ", ".join(f"{a}（{b}）" for a, b in taken["manual"][:5]) + (" ほか" if len(taken["manual"]) > 5 else ""))
        with _step(LEDGER, "ファイルの建物の行を読む"):
            existing = read_ledger(arcpy, paths[LEDGER], [b["id"] for b in data.get("buildings") or []])
        if not ours:
            kept = keep_plateau(data, existing, near)
            counts["keptPlateau"], counts["underPlateau"] = len(kept["kept"]), len(kept["under"])
            if kept["kept"]:
                log(f"  PLATEAU から入れた建物なので変えない {len(kept['kept'])} 棟: " + ", ".join(kept["kept"][:10])
                    + (" ほか" if len(kept["kept"]) > 10 else ""))
            if kept["under"]:
                log(f"  PLATEAU の建物と重なるので足さない {len(kept['under'])} 棟: "
                    + ", ".join(f"{a}（{b}）" for a, b in kept["under"][:5]) + (" ほか" if len(kept["under"]) > 5 else ""))
    buildings = data.get("buildings") or []
    ids = [b["id"] for b in buildings]
    # The ground: the file's (PLATEAU's T.P.), else the raster's at the building's centre.
    bases = {b["id"]: float(b.get("base") or 0) for b in buildings}
    if dem and ours:
        log("  標高: PLATEAU の標高（T.P.）を使う（--dem は使わない）")
    elif dem:
        with _step("標高", f"ラスター {dem} を読む"):
            found = dem_bases(arcpy, dem, buildings)
        bases.update(found)
        log(f"  標高: {len(found)} / {len(buildings)} 棟（ラスターの外・NoData は 0 m）")
    if ours and near:
        low = [r["id"] for r in near if from_osm(r["id"], r.get("source")) and not is_plateau(r.get("source"))
               and not r.get("base") and r["id"] not in ids and r.get("state") != DEMOLISHED]
        high = [v for v in bases.values() if v > 2]
        if low and len(high) > len(bases) / 2:
            log(f"  ! 近くの OSM の建物 {len(low)} 棟は地面の標高が 0 m（PLATEAU の建物は T.P. の標高）。見通しの高さが合うように、"
                "OSM の取り込みを --dem をつけてやり直す")
    # The ledger: what to add and put right (the values edited by hand left).
    plan = None
    if have[LEDGER]:
        with _step(CATEGORY, "カテゴリーを読む"):
            categories = categories_of(arcpy, paths[CATEGORY]) if have[CATEGORY] else {}
        plan = plan_ledger(data, existing, categories, bases)
        counts["ledgerNew"] = len(plan["adds"])
        counts["ledgerChanged"] = sum(1 for v in plan["updates"].values() if v)
        counts["keptByHand"] = plan["kept"]
        counts["categories"] = sum(1 for b in buildings if category_of(b, categories))
        gone = vanished(data, near)
        counts["notInFile"] = len(gone)
        if gone:
            what = "PLATEAU" if ours else "OSM"
            log(f"  範囲の中でファイルにない {what} の建物 {len(gone)} 棟（消していない。画像で確かめて状態を「解体済み」に）: "
                + ", ".join(gone[:10]) + (" ほか" if len(gone) > 10 else ""))
    # Links: the named areas holding each building's centre.
    found_links = []
    if links and have[AREA_LINK] and have[NAMED_AREA]:
        na = _fields(NAMED_AREA)
        areas = []
        with _step(NAMED_AREA, "地名のポリゴンを読む"), \
                arcpy.da.SearchCursor(paths[NAMED_AREA], [na["id"], "SHAPE@JSON"], spatial_reference=_wgs84(arcpy)) as cursor:
            for area_id, text in cursor:
                if not area_id or not text:
                    continue
                rings = (json.loads(text) or {}).get("rings") or []
                if rings:
                    areas.append((str(area_id), rings))
        found_links = links_of(buildings, areas)
    counts["links"] = len(found_links)
    # The 3D, in the 3D table's coordinates (a scratch table: last, so nothing after it stops; dropped by the caller).
    shapes3d = None
    if have[BUILDING3D] and buildings:
        shapes3d, counts["method"] = make_3d(arcpy, buildings, bases, tables[BUILDING3D]["sr"], method, log)
        if counts["method"] is None:
            log("  ! 3D を作れない: 台帳・口・紐付けだけ入れる（プラグインは台帳の外形・高さ・屋根の形で立体を作る）")
    counts["shapes3d"] = len(shapes3d) if shapes3d else 0
    return {"counts": counts, "plan": plan, "shapes3d": shapes3d, "links": found_links, "tables": tables, "have": have,
            "paths": paths, "bases": bases, "when": source_date(data), "ids": ids, "linking": bool(links and have[AREA_LINK] and have[NAMED_AREA])}


def import_file(arcpy, data: dict, workspace: str, method: str = "auto", dem=None, links: bool = True, dry_run: bool = False,
                log=print) -> dict:
    """表に入れる。答えは数（足した・直した・残した）。dry_run は書かずに数だけ。止まったら StepError（.sde は全部取り消す）。"""
    tables = inspect_tables(arcpy, workspace)
    log_table_problems(tables, links, log)
    state = prepare(arcpy, data, workspace, tables, method, dem, links, log)
    try:
        if not dry_run:
            write(arcpy, data, workspace, state, log)
    finally:
        if state["shapes3d"] is not None:
            state["shapes3d"].drop()
    return state["counts"]


def write(arcpy, data: dict, workspace: str, state: dict, log=print) -> None:
    """prepare で決めたことを 1 回の編集で書く（数は state["counts"] に足す）。"""
    buildings = data.get("buildings") or []
    openings = data.get("openings") or []
    counts, plan, have, paths, tables = state["counts"], state["plan"], state["have"], state["paths"], state["tables"]
    ids, when = state["ids"], state["when"]
    op, ln = _fields(OPENING), _fields(AREA_LINK)
    w = _wgs84(arcpy)
    writing = [paths[t] for t in (LEDGER, CHANGE, BUILDING3D, OPENING, AREA_LINK) if have[t]]
    with editing(arcpy, workspace, writing):
        if plan is not None:
            with _step(LEDGER, "台帳に足す・直す"):
                counts.update(write_ledger(arcpy, paths[LEDGER], plan, data, tables[LEDGER]["sr"], when))
            if have[CHANGE] and plan["changes"]:
                with _step(CHANGE, "変更の記録を足す"):
                    counts["changesWritten"] = write_changes(arcpy, paths[CHANGE], plan["changes"], data, tables[CHANGE]["sr"])
        if have[BUILDING3D] and state["shapes3d"]:
            counts.update(write_3d(arcpy, paths[BUILDING3D], buildings, state["shapes3d"], state["bases"], when, log))
        if have[OPENING] and openings:
            with _step(OPENING, "口を足す・直す"):
                counts.update(_write_openings(arcpy, paths[OPENING], op, openings, tables[OPENING]["sr"], w, ids))
        if state["linking"]:
            with _step(AREA_LINK, "地名との紐付けを入れ替える"):
                removed = sum(_delete_where(arcpy, paths[AREA_LINK], f"{_where_in(ln['building'], chunk)} AND {ln['source']} = {_quote(AUTO_LINK)}")
                              for chunk in _chunks(ids))
                manual = set()
                for chunk in _chunks(ids):
                    with arcpy.da.SearchCursor(paths[AREA_LINK], [ln["building"], ln["namedArea"]], _where_in(ln["building"], chunk)) as cursor:
                        manual.update((str(a), str(b)) for a, b in cursor)
                added = 0
                with arcpy.da.InsertCursor(paths[AREA_LINK], [ln["building"], ln["namedArea"], ln["kind"], ln["source"], ln["note"]]) as cursor:
                    for bid, area in state["links"]:
                        if (bid, area) in manual:
                            continue
                        cursor.insertRow([bid, area, LINK_KIND, AUTO_LINK, "建物の中心が地名のポリゴンの中"])
                        added += 1
            counts["linksReplaced"], counts["linksAdded"], counts["linksKeptByHand"] = removed, added, len(manual)


#: ListFields の type → AddField の field_type（一時の表に 3D の表と同じ列を作る）。
FIELD_TYPES = {"String": "TEXT", "Double": "DOUBLE", "Single": "FLOAT", "Integer": "LONG", "SmallInteger": "SHORT",
               "BigInteger": "BIGINTEGER", "Date": "DATE", "DateOnly": "DATEONLY", "TimeOnly": "TIMEONLY",
               "TimestampOffset": "TIMESTAMPOFFSET", "Guid": "GUID", "GUID": "GUID"}
#: 3D の表への入れ方。
HOW_TEXT = {"append": "追加（Append）", "rows": "1 棟ずつ（カーソル）"}


def _columns_3d(arcpy, path: str) -> list:
    """3D の表に入れる列 [(役割, 名前)]（作成者・更新者は編集者トラッキングが付けないときだけ）。"""
    b3 = _fields(BUILDING3D)
    stamps = _stamp_fields(arcpy, path)
    return ([(r, b3[r]) for r in ("id", "name", "lod", "base", "source", "sourceDate")]
            + [(r, stamps[r]) for r in ("createdAt", "createdBy", "updatedAt", "updatedBy") if r in stamps])


def _add_columns(arcpy, path: str, like: str, names) -> None:
    """path に like（3D の表）と同じ型・長さの列を足す（もうある列は飛ばす）。"""
    have = {f.name.upper() for f in arcpy.ListFields(path)}
    source = {f.name.upper(): f for f in arcpy.ListFields(like)}
    for name in names:
        if name.upper() in have:
            continue
        f = source.get(name.upper())
        kind = FIELD_TYPES.get(str(getattr(f, "type", "String")), "TEXT")
        length = getattr(f, "length", None) if kind == "TEXT" else None
        arcpy.management.AddField(path, name, kind, field_length=length or None)


def _values_3d(b: dict, bases: dict, when, now, user) -> dict:
    """3D の表の 1 行の値（役割 → 値）。"""
    return {"id": b["id"], "name": _fit(b.get("name"), _length(BUILDING3D, "name")), "lod": int(b.get("lod") or 1),
            "base": bases.get(b["id"], float(b.get("base") or 0)), "source": _fit(b.get("source") or "OSM", _length(BUILDING3D, "source")),
            "sourceDate": when, "createdAt": now, "updatedAt": now, "createdBy": user, "updatedBy": user}


def _fill_3d(arcpy, made: Made3D, target: str, bases: dict, when) -> list:
    """一時の表に 3D の表の列を足して値を入れる（形には触らない）。答えは列 [(役割, 名前)]。"""
    cols = _columns_3d(arcpy, target)
    _add_columns(arcpy, made.path, target, [n for _r, n in cols])
    by_idx = {i: b for i, b in enumerate(made.buildings)}
    now, user = _dt.datetime.now(), getpass.getuser()
    with arcpy.da.UpdateCursor(made.path, [IDX_FIELD] + [n for _r, n in cols]) as cursor:
        for row in cursor:
            b = by_idx.get(int(row[0])) if row[0] is not None else None
            if b is None:
                continue
            values = _values_3d(b, bases, when, now, user)
            cursor.updateRow([row[0]] + [values[r] for r, _n in cols])
    return cols


def _append_3d(arcpy, made: Made3D, target: str, cols, old_oids, log) -> tuple:
    """
    一時の表の 3D を target に入れる。まず追加（Append。ArcPy の Python の形を通さない）、だめなら 1 棟ずつ（カーソル）。
    追加が途中で止まって入った行は消してから（old_oids は前からある行）。1 棟ずつでは入らない建物を飛ばし、1 棟も入らずに
    GIVE_UP 棟続けば止める。答えは (入った建物 ID の集まり, [(建物 ID, エラー)], 入れ方)。
    """
    try:
        arcpy.management.Append([made.path], target, "NO_TEST")
        return set(made.ids), [], HOW_TEXT["append"]
    except Exception as error:  # noqa: BLE001 (ArcPy の版で例外の種類が違う)
        log(f"  ! 3D を追加（Append）で入れられない（1 棟ずつ入れてみる）: {_why(error)}")
    key = _fields(BUILDING3D)["id"]
    for chunk in _chunks(made.ids):
        with arcpy.da.UpdateCursor(target, ["OID@", key], _where_in(key, chunk)) as cursor:
            for oid, _bid in cursor:
                if oid not in old_oids:
                    cursor.deleteRow()
    by_idx = {i: b["id"] for i, b in enumerate(made.buildings)}
    names = [n for _r, n in cols]
    put, failed = set(), []
    with arcpy.da.SearchCursor(made.path, [IDX_FIELD, "SHAPE@"] + names) as rows, \
            arcpy.da.InsertCursor(target, ["SHAPE@"] + names) as cursor:
        for row in rows:
            bid = by_idx.get(int(row[0])) if row[0] is not None else None
            if bid is None:
                continue
            try:
                cursor.insertRow(list(row[1:]))
            except Exception as error:  # noqa: BLE001
                failed.append((bid, _why(error)))
                if not put and len(failed) >= GIVE_UP:
                    break
                continue
            put.add(bid)
    return put, failed, HOW_TEXT["rows"]


def write_3d(arcpy, path: str, buildings, made: Made3D, bases: dict, when, log=print) -> dict:
    """
    3D の行を入れ、入った建物の前の行を消す（入らなかった建物の前の 3D は残す）。入れ方は _append_3d。
    3D が入らなくても取り込みは止めない。
    """
    b3 = _fields(BUILDING3D)
    ids = made.ids
    old: dict = {}
    put, failed = set(), []
    try:
        for chunk in _chunks(ids):
            with arcpy.da.SearchCursor(path, ["OID@", b3["id"]], _where_in(b3["id"], chunk)) as cursor:
                for oid, bid in cursor:
                    old.setdefault(str(bid), set()).add(oid)
        cols = _fill_3d(arcpy, made, path, bases, when)
        put, failed, how = _append_3d(arcpy, made, path, cols, {oid for oids in old.values() for oid in oids}, log)
        stale = {oid for bid in put for oid in old.get(bid, ())}
        replaced = 0
        for chunk in _chunks(sorted(put)) if stale else ():
            with arcpy.da.UpdateCursor(path, ["OID@", b3["id"]], _where_in(b3["id"], chunk)) as cursor:
                for oid, _bid in cursor:
                    if oid in stale:
                        cursor.deleteRow()
                        replaced += 1
    except Exception as error:  # noqa: BLE001
        log(f"  ! {BUILDING3D}（{_title(BUILDING3D)}）に書けない（3D は入れずに続ける）: {_why(error)}")
        return {"buildings3dAdded": len(put), "buildings3dFailed": len(ids) - len(put)}
    if failed:
        rest = len(ids) - len(put) - len(failed)
        log(f"  ! 3D を入れられなかった建物 {len(failed) + rest} 棟（前の 3D はそのまま）。はじめのエラー {failed[0][0]}: {failed[0][1]}")
        if rest:
            log(f"    （1 棟も入らずに {GIVE_UP} 棟続けて入らなかったので、残り {rest} 棟は試していない）")
    return {"buildings3dAdded": len(put), "buildings3dReplaced": replaced, "buildings3dFailed": len(ids) - len(put),
            "buildings3dHow": how}


# ---- --check（表には書かない） ----
def trial_3d(arcpy, made: Made3D, target: str, sr, bases: dict, when, log=print) -> tuple:
    """
    3D を一時のファイル ジオデータベース（scratchGDB）の、3D の表と同じ列の表に、取り込みと同じ入れ方で試しに入れて消す。
    答えは (入った数, [(建物 ID, エラー)], 入れ方)。
    """
    out = _scratch(arcpy, "mikage_check")
    gdb, name = os.path.split(out)
    arcpy.management.CreateFeatureclass(gdb, name, "MULTIPATCH", has_z="ENABLED", spatial_reference=sr)
    try:
        cols = _fill_3d(arcpy, made, target, bases, when)
        _add_columns(arcpy, out, target, [n for _r, n in cols])
        put, failed, how = _append_3d(arcpy, made, out, cols, set(), log)
        return len(put), failed, how
    finally:
        try:
            arcpy.management.Delete(out)
        except Exception:  # noqa: BLE001
            pass


def _count_ids(arcpy, path: str, field: str, ids) -> int:
    """表にある ID の数（読むだけ）。"""
    found = set()
    for chunk in _chunks(ids):
        with arcpy.da.SearchCursor(path, [field], _where_in(field, chunk)) as cursor:
            found.update(str(v) for (v,) in cursor)
    return len(found)


def _connection_text(arcpy, workspace: str) -> str:
    try:
        d = arcpy.Describe(workspace)
    except Exception as error:  # noqa: BLE001
        return f"開けない: {type(error).__name__}: {str(error).strip()}"
    kind = {"RemoteDatabase": "エンタープライズ ジオデータベース", "LocalDatabase": "ファイル ジオデータベース"}.get(
        str(getattr(d, "workspaceType", "")), str(getattr(d, "workspaceType", "") or "不明"))
    props = getattr(d, "connectionProperties", None)
    parts = [kind]
    for label, key in (("インスタンス", "instance"), ("ユーザー", "user"), ("バージョン", "version"), ("ブランチ", "branch")):
        value = getattr(props, key, None) if props is not None else None
        if value:
            parts.append(f"{label} {value}")
    return "・".join(parts)


def check(arcpy, data: dict, workspace: str, method: str = "auto", dem=None, links: bool = True, log=print) -> int:
    """
    表には何も書かずに点検し、結果を出す。答えは「×」の数（0 ならそのまま取り込める）。
    一時フォルダのシェープファイルと一時のファイル ジオデータベースの表は作って消す。
    """
    held = []
    try:
        return _check(arcpy, data, workspace, method, dem, links, log, held)
    finally:
        for state in held:
            if state["shapes3d"] is not None:
                state["shapes3d"].drop()


def _check(arcpy, data: dict, workspace: str, method: str, dem, links: bool, log, held: list) -> int:
    problems = []

    def bad(text):
        problems.append(text)
        log(f"  × {text}")

    buildings = data.get("buildings") or []
    openings = data.get("openings") or []
    lods = {}
    for b in buildings:
        lods[int(b.get("lod") or 1)] = lods.get(int(b.get("lod") or 1), 0) + 1
    log("ファイル")
    log(f"  建物 {len(buildings)} 棟（" + "・".join(f"LOD{k} {v}" for k, v in sorted(lods.items())) + f"）・口 {len(openings)} 個"
        f"（{data.get('source') or 'OSM'}、{data.get('sourceDate') or '日付なし'}）")
    box = bbox_of(data)
    if box:
        log(f"  範囲: 西 {box[0]:.5f}・南 {box[1]:.5f}・東 {box[2]:.5f}・北 {box[3]:.5f}")
    log("接続")
    log(f"  {workspace}: {_connection_text(arcpy, workspace)}")
    log("表")
    tables = inspect_tables(arcpy, workspace)
    blocking = {LEDGER, BUILDING3D, OPENING}
    for t in ALL_TABLES:
        info = tables[t]
        head = f"{t}（{_title(t)}）"
        if not info["usable"]:
            (bad if t in blocking else (lambda x: log(f"  ! {x}")))(f"{head}: {info['problem']}")
            continue
        bits = [SHAPE_TEXT.get(info["shape"], str(info["shape"]))]
        if info["shape"]:
            bits.append(f"座標系 {_sr_text(info['sr'])}")
        if info.get("storage"):
            bits.append(f"形の格納 {info['storage']}")
        bits.append("バージョン対応" if info.get("versioned") else "バージョン対応なし")
        if info.get("tracking"):
            bits.append("編集者トラッキング")
        log(f"  ○ {head}: " + "・".join(bits))
        if info["lacking"]:
            log(f"    ! ない列（その値は入れない。create_tables.py で足せる）: {', '.join(info['lacking'])}")
    log("形と、取り込むと変わること")
    try:
        state = prepare(arcpy, data, workspace, tables, method, dem, links, log)
        held.append(state)
    except StepError as error:
        bad(str(error))
        state = None
    # (PLATEAU's buildings over hand-made ones, OSM's under PLATEAU's: left out by prepare.)
    buildings = data.get("buildings") or []
    openings = data.get("openings") or []
    # The outlines and openings as the tables keep them.
    broken = []
    for b in buildings:
        try:
            g = _to(arcpy, arcpy.AsShape(footprint_json(b), True), tables[LEDGER]["sr"])
            if g is None or not getattr(g, "pointCount", 1):
                raise ValueError("点がない")
        except Exception as error:  # noqa: BLE001
            broken.append((b["id"], f"{type(error).__name__}: {str(error).strip()}"))
    if broken:
        bad(f"平面形を作れない建物 {len(broken)} 棟: {broken[0][0]}: {broken[0][1]}")
    else:
        log(f"  ○ 平面形（ポリゴン）: {len(buildings)} / {len(buildings)} 棟")
    broken = []
    for o in openings:
        try:
            _to(arcpy, arcpy.AsShape(opening_json(o), True), tables[OPENING]["sr"])
        except Exception as error:  # noqa: BLE001
            broken.append((o["id"], f"{type(error).__name__}: {str(error).strip()}"))
    if broken:
        bad(f"線を作れない口 {len(broken)} 個: {broken[0][0]}: {broken[0][1]}")
    elif openings:
        log(f"  ○ 口（ライン）: {len(openings)} / {len(openings)} 個")
    if state is not None:
        shapes = state["shapes3d"]
        if tables[BUILDING3D]["usable"] and buildings:
            if not shapes:
                bad("3D（マルチパッチ）を作れない（上の「3D の作り方」の ×）")
            else:
                try:
                    ok, failed, how = trial_3d(arcpy, shapes, state["paths"][BUILDING3D], tables[BUILDING3D]["sr"], state["bases"],
                                               state["when"], log)
                except Exception as error:  # noqa: BLE001
                    log(f"  ! 3D を一時の表で試せなかった（取り込みでは試す）: {_why(error)}")
                else:
                    if failed or ok < len(shapes):
                        first = f"{failed[0][0]}: {failed[0][1]}" if failed else ""
                        bad(f"3D を表に入れられない建物 {len(shapes) - ok} 棟（一時のファイル ジオデータベースで試した）: {first}")
                    else:
                        log(f"  ○ 3D を一時のファイル ジオデータベースの表に試しに入れた: {ok} / {len(shapes)} 棟（{how}。入れて消した）")
        counts = state["counts"]
        paths = state["paths"]
        lines = []
        if "ledgerNew" in counts:
            what = "PLATEAU" if is_plateau(data.get("source")) else "OSM"
            lines.append(f"台帳に足す {counts['ledgerNew']} 棟・値が変わる {counts['ledgerChanged']} 棟・手で直してあって残す項目 {counts['keptByHand']}"
                         f"・用途が合う {counts['categories']} 棟・範囲の中でファイルにない {what} の建物 {counts.get('notInFile', 0)} 棟（消さない）")
        if "takenOver" in counts:
            lines.append(f"OSM などの建物の ID を引き継いで PLATEAU で上書き {counts['takenOver']} 棟"
                         f"・手で入れた建物と重なるので入れない {counts['leftForManual']} 棟")
        if "keptPlateau" in counts and (counts["keptPlateau"] or counts["underPlateau"]):
            lines.append(f"PLATEAU から入れた建物なので変えない {counts['keptPlateau']} 棟・PLATEAU の建物と重なるので足さない {counts['underPlateau']} 棟")
        if tables[BUILDING3D]["usable"] and shapes:
            try:
                lines.append(f"3D を入れる {len(shapes)} 棟（うち前の 3D を入れ替える {_count_ids(arcpy, paths[BUILDING3D], _fields(BUILDING3D)['id'], list(shapes))} 棟）")
            except Exception:  # noqa: BLE001
                lines.append(f"3D を入れる {len(shapes)} 棟")
        if tables[OPENING]["usable"] and openings:
            try:
                there = _count_ids(arcpy, paths[OPENING], _fields(OPENING)["id"], [o["id"] for o in openings])
                lines.append(f"口を足す {len(openings) - there} 個・形を直す {there} 個（開閉・名前・メモは残す）")
            except Exception:  # noqa: BLE001
                lines.append(f"口 {len(openings)} 個")
        if state["linking"]:
            lines.append(f"地名に入る建物の紐付け {counts['links']} 件（自動の紐付けだけ入れ替える）")
        for line in lines:
            log(f"  {line}")
    log("結果")
    if problems:
        log(f"  × が {len(problems)} 件。直してから、もう一度 --check する（表は変えていない）")
    else:
        log("  × なし。--check を外して実行すれば取り込める（表は変えていない。一時のファイルは作って消した）")
    return len(problems)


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
    table = inspect_table(arcpy, paths[BUILDING3D], BUILDING3D)
    if not table["usable"]:
        raise SystemExit(f"{BUILDING3D}（{_title(BUILDING3D)}）: {table['problem']}")
    bases = {b["id"]: float(b["base"] or 0.0) for b in buildings}
    shapes3d, counts["method"] = make_3d(arcpy, buildings, bases, table["sr"], method, log)
    counts["shapes3d"] = len(shapes3d) if shapes3d else 0
    if not shapes3d:
        return counts
    try:
        with editing(arcpy, workspace, [paths[BUILDING3D]]):
            counts.update(write_3d(arcpy, paths[BUILDING3D], buildings, shapes3d, bases, _dt.datetime.now(), log))
    finally:
        shapes3d.drop()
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


def plateau_batches(args, log=print, fetch=None):
    """
    --plateau・--fetch-plateau の PLATEAU の CityGML を、建物ファイルの形にして 1 回ずつ返す（--mesh がなければ全部の
    メッシュ。plateau.BATCH_BUILDINGS 棟ほどずつ gml の切れ目で分ける。2026-12-01 tsudo「メッシュ番号を省略したら
    全てインポートするようにしておいて」）。一時フォルダーに落としたものは終わったら消す。
    --from N（args.start）: N 回目から返す。前の回は同じ切れ目にするために読むだけで、返さない（読んだ gml の行も出さない）
    （2026-12-01 tsudo「68 回目で止まって、再度やるにもまた頭から再登録になる」→ 質問カード「回の番号で続きから」）。
    """
    meshes = [m.strip() for m in (args.mesh or "").replace("、", ",").split(",") if m.strip()]
    if any(not (m.isdigit() and len(m) in (4, 6, 8)) for m in meshes):
        raise ValueError(f"メッシュ番号は 4・6・8 桁の数字: {args.mesh}")
    start = getattr(args, "start", None) or 1
    log("PLATEAU" + ("" if meshes or args.fetch_plateau else "（メッシュの指定なし: 全部のメッシュ）"))
    if start > 1:
        log(f"  --from {start}: 1〜{start - 1} 回目は読むだけで飛ばす（同じ回の切れ目にするため）")
    quiet = [start > 1]

    def say(text):
        if not quiet[0]:
            log(text)

    temp = None
    try:
        if args.fetch_plateau:
            log(f"  データカタログ（{plateau.CATALOG}）で探す: {args.fetch_plateau}")
            paths, cities, box, temp = (fetch or plateau.fetch)(args.fetch_plateau, args.download_to, log)
            batches = plateau.read_batches(paths, meshes, box, cities, plateau.BATCH_BUILDINGS, say)
        else:
            batches = plateau.read_batches(args.plateau, meshes, None, None, plateau.BATCH_BUILDINGS, say)
        given = 0
        for data in batches:
            check_file(data)
            if not data["buildings"]:
                say("  （この回は入れる建物がない）")
                continue
            given += 1
            if given < start:
                # The next one read is the first given: its files said.
                quiet[0] = given + 1 < start
                continue
            log(f"  出典: {data['source']}（データの作成日 {data.get('sourceDate') or '不明'}）")
            yield data
        if given < start:
            raise ValueError(f"{start} 回目がない（全部で {given} 回）" if start > 1 else "入れる建物がない")
    finally:
        if temp:
            shutil.rmtree(temp, ignore_errors=True)


#: 取り込みの数の名前（終わりに出す）。
COUNT_NAMES = {"ledgerAdded": "台帳に足した", "ledgerUpdated": "台帳を直した", "keptByHand": "手で直してあって残した項目",
               "categories": "用途（カテゴリー）が合った建物", "notInFile": "範囲の中でファイルにない建物（消していない）",
               "changesWritten": "変更の記録", "method": "3D の作り方", "shapes3d": "3D を作った",
               "buildings3dAdded": "3D を入れた", "buildings3dReplaced": "前の 3D を消した（入れ替え）", "buildings3dFailed": "3D を入れられなかった",
               "buildings3dHow": "3D の入れ方",
               "openingsUpdated": "口を直した", "openingsAdded": "口を足した", "openingsNotInFile": "ファイルにない OSM の口（残した）",
               "links": "地名に入る建物", "linksAdded": "紐付けを足した", "linksReplaced": "前の自動の紐付けを消した",
               "linksKeptByHand": "手で入れた紐付け（残した）",
               "takenOver": "ID を引き継いで PLATEAU で上書きした建物", "leftForManual": "手で入れた建物と重なるので入れなかった PLATEAU の建物",
               "keptPlateau": "PLATEAU から入れた建物なので変えなかった", "underPlateau": "PLATEAU の建物と重なるので足さなかった"}
READ_ERRORS = (OSError, ValueError, zipfile.BadZipFile, ET.ParseError, urllib.error.URLError)


def _add_counts(total: dict, counts: dict) -> None:
    for key, value in counts.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            total[key] = total.get(key, 0) + value
        elif value is not None:
            total[key] = value


def _batch_head(data: dict, k: int) -> str:
    meshes = (data.get("plateau") or {}).get("meshes") or []
    where = f"メッシュ {meshes[0]}" + (f"〜{meshes[-1]}（{len(meshes)} 個）" if len(meshes) > 1 else "") if meshes else "PLATEAU"
    return f"── {k} 回目: {where}・建物 {len(data.get('buildings') or [])} 棟"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="建物のファイル（tools/osm_buildings.html）か PLATEAU の CityGML を建物台帳と見通しの表に入れる")
    parser.add_argument("--file", help="建物のファイル（mikage_buildings_….json）")
    parser.add_argument("--plateau", nargs="+", metavar="PATH",
                        help="PLATEAU の CityGML: 市区町村の zip・それを展開したフォルダー・bldg の gml（いくつでも）")
    parser.add_argument("--mesh", help="--plateau で読むメッシュ番号（6 桁か 8 桁。カンマ区切り）。なければ全部のメッシュを 1 万棟ほどずつ順に入れる")
    parser.add_argument("--fetch-plateau", metavar="MESH_OR_BOX",
                        help="PLATEAU のデータカタログから探して落として読む: メッシュ番号（カンマ区切り）か範囲（西,南,東,北）")
    parser.add_argument("--download-to", help="--fetch-plateau で落とした gml を残すフォルダー（なければ一時フォルダーに落として消す）")
    parser.add_argument("--workspace", required=True, help="表のある .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--dem", help="標高のラスター（建物の中心の標高を BASE_ELEVATION に入れる）")
    parser.add_argument("--method", default="auto", choices=("auto",) + METHODS,
                        help="3D の作り方（既定 auto: shapefile、だめなら obj）")
    parser.add_argument("--no-links", action="store_true", help="地名との紐付けを作らない")
    parser.add_argument("--check", action="store_true",
                        help="表には書かずに点検する（表・列・形状・座標系、全部の建物の形、取り込むと変わること）")
    parser.add_argument("--dry-run", action="store_true", help="--check と同じ")
    parser.add_argument("--from-ledger", action="store_true",
                        help="ファイルからではなく、台帳の屋根の形のある建物の 3D を台帳の数値と口から作り直す（プラグインが 3D を書けないサーバーのとき）")
    parser.add_argument("--ids", help="--from-ledger で作り直す建物 ID（カンマ区切り。なければ屋根の形のある建物すべて）")
    parser.add_argument("--from", dest="start", type=int, metavar="N",
                        help="PLATEAU: N 回目から入れる（途中で止まったときの続き。前の回は読むだけで飛ばす。--mesh などはそのときと同じに）")
    args = parser.parse_args(argv)
    if args.from_ledger:
        import arcpy  # ArcGIS Pro の Python にだけある

        ids = [i.strip() for i in (args.ids or "").split(",") if i.strip()] or None
        try:
            counts = from_ledger(arcpy, args.workspace, ids, args.method, args.dry_run)
        except StepError as error:
            traceback.print_exc()
            print(f"× {error}")
            return 1
        names = {"ledgerRoofs": "台帳の屋根の形のある建物", "shapes": "形を作った建物", "openings": "口", "method": "3D の作り方",
                 "shapes3d": "3D を作った", "buildings3dAdded": "3D を入れた", "buildings3dReplaced": "前の 3D の行を消した",
                 "buildings3dFailed": "3D を入れられなかった", "buildings3dHow": "3D の入れ方"}
        for key, label in names.items():
            if key in counts:
                print(f"  {label}: {counts[key]}")
        if args.dry_run:
            print("（--dry-run: 何も変えていない）")
        return 0
    given = [x for x in ("file", "plateau", "fetch_plateau") if getattr(args, x)]
    if len(given) != 1:
        parser.error("--file・--plateau・--fetch-plateau・--from-ledger のどれか 1 つを指定する")
    if args.start is not None and (args.file or args.start < 1):
        parser.error("--from は --plateau・--fetch-plateau で、1 以上の回の番号")
    batches = plateau_batches(args) if not args.file else None
    try:
        try:
            data = read_file(args.file) if args.file else next(batches)
        except READ_ERRORS as error:
            raise SystemExit(f"ファイルを読めない: {type(error).__name__}: {error}")
        return _run(args, data, batches)
    finally:
        if batches is not None:
            batches.close()


def _run(args, data: dict, batches) -> int:
    """読んだ建物を点検するか入れる。PLATEAU は 1 回ずつ（batches の残り）。"""
    import arcpy  # ArcGIS Pro の Python にだけある

    checking = args.check or args.dry_run
    total: dict = {}
    problems = 0
    first = getattr(args, "start", None) or 1
    done = first - 1
    while data is not None:
        done += 1
        if batches is not None:
            print(_batch_head(data, done))
        if checking:
            problems += check(arcpy, data, args.workspace, args.method, args.dem, not args.no_links)
        else:
            print(f"  建物 {len(data.get('buildings') or [])} 棟・口 {len(data.get('openings') or [])} 個（{data.get('source')}、{data.get('sourceDate')}）")
            try:
                counts = import_file(arcpy, data, args.workspace, args.method, args.dem, not args.no_links)
            except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001 (StepError のほか、ArcPy・接続の例外も続きを出す)
                if isinstance(error, KeyboardInterrupt):
                    print(f"× {done} 回目の途中で止めた")
                else:
                    traceback.print_exc()
                    print(f"× {error if isinstance(error, StepError) else _why(error)}")
                if args.workspace.lower().rstrip("\\/").endswith(".gdb"):
                    print("  ファイル ジオデータベースでは、止まる前に書いたものは残っている")
                else:
                    print("  この回の書き込みは全部取り消した（表は元のまま）。--check で表を確かめる")
                if batches is not None:
                    if done > first:
                        print(f"  {first}〜{done - 1} 回目は入れてある" if first > 1 else f"  {done - 1} 回目までは入れてある")
                    print(f"  続きは、同じコマンドに --from {done} を付けて実行する（{done} 回目から。前の回は読むだけで飛ばす）")
                return 1
            _add_counts(total, counts)
        data = None
        if batches is not None:
            try:
                data = next(batches, None)
            except READ_ERRORS as error:
                print(f"× {done + 1} 回目を読めない: {type(error).__name__}: {error}")
                print(f"  {done} 回目までは{'点検した' if checking else '入れてある'}（続きは --from {done + 1}）")
                return 1
    span = f"{first}〜{done} 回目" if done > first else f"{done} 回目"
    if checking:
        if done > 1:
            print((f"{span}を点検した" if first > 1 else f"全部で {done} 回に分けて点検した") + f": × {problems} 件"
                  + ("" if problems else "（--check を外して実行すれば取り込める）"))
        return 1 if problems else 0
    if done > 1:
        print(f"{span}を入れた" if first > 1 else f"全部で（{done} 回に分けて入れた）")
    for key, label in COUNT_NAMES.items():
        if key in total:
            print(f"  {label}: {total[key]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
