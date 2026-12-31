"""
空間 ETL の実行部 (tsudo 2026-12-20 「Spatial ELT ツールみたいな感じで、GUI からソース選択、
変換・統合・空間結合ルールを組み立てて、出力を得る」「ArcGIS Enterprise の WebTool として公開した
うえで、タスクスケジューラやらなんやら外部から呼べる」; 「config に ArcGIS の pyexe を設定して
おいて、組み立ては統合データ分析の新しいタブ、試行を QGIS 経由で呼び出す」「動作確認後、ブラウザ
から直接公開したい」).

A pipeline (組み立て) is JSON: nodes (部品) that read, change, join and write
data, each naming the nodes it takes (`inputs`), and the values a run may be
given (`params`, 実行時の値). This file runs one with ArcPy. The same file runs

- on the person's PC, started by MIKAGE with the ArcGIS Pro Python of the
  settings (`spatialEtl.python`): 試し実行 (`try`: a few rows of each source,
  nothing written, the rows of every node sent back), 本番どおり (`full`:
  everything read and written) and the .sd of a web tool (`stage`);
- on ArcGIS Server, inside the web tool a pipeline is published as (a copy of
  this file beside the tool's .pyt, see `toolbox_files`).

So it imports nothing from the plugin and only the standard library at the top:
ArcPy is handed in (`Runner(arcpy, …)`), which the tests use to give a fake one.
QGIS imports it too, for `check` (the pipeline's problems, no ArcPy).

What it touches is only what the settings name (`places`: SDE connections and
folders, by name). Writes come last, after every other node ran: one write is
one edit (an SDE or geodatabase target is changed in one edit session, so a
failure leaves it as it was; a file is written beside and moved over).

The tools used run on ArcGIS Server Standard (Delete Identical and Feature To
Point are Advanced: 重複を除外 and 重心 are done with cursors here).

Command line (what MIKAGE runs; one request, one answer, progress on stdout):

    python spatial_etl.py run|describe|stage <request.json> <answer.json>
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import sys
import time
from typing import Any, Callable, Iterable, Optional

#: What a pipeline file says it is, and the version of its shape.
FORMAT = "mikage-spatial-etl"
VERSION = 1
#: Rows read from each source in a 試し実行, unless the request says otherwise.
TRY_LIMIT = 500
#: Rows (and features) of each node sent back to the page.
SAMPLE_ROWS = 50
#: The longest text kept in a sampled value.
SAMPLE_TEXT = 200
#: The environment variable that makes a run write nothing (the run ArcGIS Pro needs to make a web tool's .sd).
DRY_ENV = "MIKAGE_ETL_DRY"

#: Node kinds → their input ports (a list port takes several nodes) and the words for them.
KINDS: dict[str, dict] = {
    "read": {"ports": {}, "label": "読み込み"},
    "filter": {"ports": {"in": "one"}, "label": "絞り込み"},
    "fields": {"ports": {"in": "one"}, "label": "列"},
    "calc": {"ports": {"in": "one"}, "label": "計算列"},
    "xy": {"ports": {"in": "one"}, "label": "緯度経度の列から点"},
    "project": {"ports": {"in": "one"}, "label": "座標系"},
    "buffer": {"ports": {"in": "one"}, "label": "バッファ"},
    "centroid": {"ports": {"in": "one"}, "label": "重心"},
    "dissolve": {"ports": {"in": "one"}, "label": "ディゾルブ"},
    "clip": {"ports": {"in": "one", "clip": "one"}, "label": "クリップ"},
    "dedupe": {"ports": {"in": "one"}, "label": "重複を除外"},
    "stats": {"ports": {"in": "one"}, "label": "集計"},
    "merge": {"ports": {"in": "many"}, "label": "縦に結合"},
    "join": {"ports": {"target": "one", "join": "one"}, "label": "属性で結合"},
    "spatialjoin": {"ports": {"target": "one", "join": "one"}, "label": "空間結合"},
    "write": {"ports": {"in": "one"}, "label": "書き出し"},
}
PARAM_TYPES = ("date", "number", "text", "choice")
FIELD_TYPES = ("TEXT", "LONG", "DOUBLE", "DATE", "SHORT", "FLOAT", "BIGINTEGER")
STATS = ("COUNT", "SUM", "MEAN", "MIN", "MAX", "FIRST", "LAST", "RANGE", "STD", "MEDIAN", "UNIQUE")
#: 空間結合の関係 → Spatial Join の match_option.
RELATIONS = {"intersects": "INTERSECT", "within": "WITHIN", "contains": "CONTAINS", "near": "WITHIN_A_DISTANCE",
             "closest": "CLOSEST"}
#: 集計の方法 → field map merge rules (空間結合の 1 対 1).
MERGE_RULES = {"FIRST": "First", "LAST": "Last", "SUM": "Sum", "MEAN": "Mean", "MIN": "Min", "MAX": "Max", "COUNT": "Count",
               "JOIN": "Join", "MEDIAN": "Median", "STD": "StdDev", "RANGE": "Range"}
UNITS = ("Meters", "Kilometers", "NauticalMiles", "Feet", "Miles")
WRITE_MODES = ("replace", "append", "upsert")
FILE_FORMATS = ("gdb", "shp", "csv", "xlsx", "geojson")
GEOMETRIES = ("POINT", "MULTIPOINT", "POLYLINE", "POLYGON")
#: Fields a write never copies (the target keeps its own).
SYSTEM_FIELDS = {"OBJECTID", "FID", "OID", "SHAPE", "SHAPE_LENGTH", "SHAPE_AREA", "SHAPE.LEN", "SHAPE.AREA", "SHAPE.STLENGTH()",
                 "SHAPE.STAREA()", "GLOBALID", "SE_ANNO_CAD_DATA"}


class EtlError(Exception):
    """A run that cannot go on, in the person's words."""


class NodeError(EtlError):
    def __init__(self, node: str, message: str):
        super().__init__(message)
        self.node = node


# --- the pipeline's shape (no ArcPy) -------------------------------------------------------------------------------

def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def node_label(node: dict) -> str:
    return _text(node.get("label")) or KINDS.get(node.get("kind"), {}).get("label") or str(node.get("id"))


def inputs_of(node: dict) -> list[tuple[str, str]]:
    """(port, node id) for every input of a node, in port order."""
    out = []
    ports = KINDS.get(node.get("kind"), {}).get("ports", {})
    given = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
    for port in ports:
        v = given.get(port)
        for one in (v if isinstance(v, list) else [v]):
            if isinstance(one, str) and one:
                out.append((port, one))
    return out


def order(pipeline: dict) -> list[str]:
    """The node ids in an order where every node comes after its inputs (writes last). Raises on a loop."""
    nodes = {n["id"]: n for n in pipeline.get("nodes", []) if isinstance(n, dict) and isinstance(n.get("id"), str)}
    done: list[str] = []
    state: dict[str, int] = {}

    def visit(i: str, path: tuple):
        if state.get(i) == 2:
            return
        if state.get(i) == 1:
            raise EtlError("線が循環: " + " → ".join(node_label(nodes[p]) for p in path + (i,) if p in nodes))
        state[i] = 1
        for _, src in inputs_of(nodes[i]):
            if src in nodes:
                visit(src, path + (i,))
        state[i] = 2
        done.append(i)

    for i, n in nodes.items():
        if n.get("kind") != "write":
            visit(i, ())
    for i, n in nodes.items():
        if n.get("kind") == "write":
            visit(i, ())
    return done


_PLACEHOLDER = re.compile(r"\{([^{}]+)\}")
_OFFSET = re.compile(r"^(?P<name>[^+\-]+?)\s*(?P<sign>[+-])\s*(?P<amount>[^+\-]+?)\s*(?P<unit>d|h|m)$")


def placeholders(text: Any) -> list[str]:
    """The `{…}` in a setting (parameter names, maybe with an offset such as `{基準日時-日数d}`)."""
    return [m.group(1).strip() for m in _PLACEHOLDER.finditer(text)] if isinstance(text, str) else []


def _param_names(p: str) -> list[str]:
    m = _OFFSET.match(p)
    if not m:
        return [p]
    names = [m.group("name").strip()]
    amount = m.group("amount").strip()
    try:
        float(amount)
    except ValueError:
        names.append(amount)
    return names


def _strings(v: Any) -> Iterable[str]:
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def check(pipeline: Any, places: Optional[dict] = None) -> list[dict]:
    """The pipeline's problems: [{node, message, level}] (node None for the whole). `level` error stops every run;
    warn (a node leading nowhere, no write) lets a 試し実行 run but not a 本番どおり or a web tool.

    `places`: the settings' connections and folders by name ({name: {"kind": "sde"|"folder", "path"}}); None skips
    the check that every source and target is one of them.
    """
    out: list[dict] = []

    def bad(node: Optional[str], message: str, level: str = "error"):
        out.append({"node": node, "message": message, "level": level})

    if not isinstance(pipeline, dict):
        return [{"node": None, "message": "組み立てが JSON のオブジェクトでない"}]
    if pipeline.get("format") not in (None, FORMAT):
        bad(None, f"組み立ての形式が不正（{pipeline.get('format')}）")
    if isinstance(pipeline.get("version"), int) and pipeline["version"] > VERSION:
        bad(None, f"組み立ての版 {pipeline['version']} はこの MIKAGE（版 {VERSION}）より新しい")
    params = pipeline.get("params") if isinstance(pipeline.get("params"), list) else []
    names = set()
    for p in params:
        name = _text(p.get("name")) if isinstance(p, dict) else ""
        if not name or not re.fullmatch(r"[^\s{}+\-]+", name):
            bad(None, f"実行時の値の名前「{name}」は空白・{{}}・+・- を含まない文字にする")
            continue
        if name in names:
            bad(None, f"実行時の値「{name}」が 2 つある")
        names.add(name)
        if p.get("type") not in PARAM_TYPES:
            bad(None, f"実行時の値「{name}」の種類は {', '.join(PARAM_TYPES)} のどれか")
        if p.get("type") == "choice" and not (isinstance(p.get("choices"), list) and p["choices"]):
            bad(None, f"実行時の値「{name}」に選択肢なし")
        if p.get("key") not in (None, "") and not _field_name_ok(p.get("key")):
            bad(None, f"実行時の値「{name}」の英名「{p.get('key')}」は英数字と _（先頭は英字）")
    nodes = pipeline.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        bad(None, "部品なし")
        return out
    ids: dict[str, dict] = {}
    for n in nodes:
        if not isinstance(n, dict) or not _text(n.get("id")):
            bad(None, "id のない部品がある")
            continue
        if n["id"] in ids:
            bad(n["id"], "同じ id の部品が 2 つある")
        ids[n["id"]] = n
    used = set()
    for i, n in ids.items():
        kind = n.get("kind")
        if kind not in KINDS:
            bad(i, f"部品の種類「{kind}」は未対応")
            continue
        given = n.get("inputs") if isinstance(n.get("inputs"), dict) else {}
        for port, how in KINDS[kind]["ports"].items():
            v = given.get(port)
            srcs = [x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x]
            if not srcs or (how == "many" and len(srcs) < 2):
                bad(i, f"{node_label(n)}: 入力（{_port_word(kind, port)}）が未接続" if how == "one" or not srcs
                    else f"{node_label(n)}: 縦に結合するには 2 つ以上の接続が必要")
            for s in srcs:
                if s not in ids:
                    bad(i, f"{node_label(n)}: 接続先の部品 {s} なし")
                elif ids[s].get("kind") == "write":
                    bad(i, f"{node_label(n)}: 書き出しの部品の先への接続は不可")
                used.add(s)
        for value in _strings({k: v for k, v in n.items() if k not in ("label", "inputs", "pos")}):
            for p in placeholders(value):
                for name in _param_names(p):
                    if name not in names and name != "now":
                        bad(i, f"{node_label(n)}: {{{p}}} の「{name}」は実行時の値にない")
        for message in _node_problems(n, places):
            bad(i, f"{node_label(n)}: {message}")
    for i, n in ids.items():
        if n.get("kind") in KINDS and n.get("kind") != "write" and i not in used:
            bad(i, f"{node_label(n)}: 出力が未接続（書き出しの部品まで線を引く）", "warn")
    if not any(n.get("kind") == "write" for n in ids.values()):
        bad(None, "書き出しの部品なし", "warn")
    try:
        order(pipeline)
    except EtlError as e:
        bad(None, str(e))
    return out


def _port_word(kind: str, port: str) -> str:
    return {"in": "入力", "clip": "切り抜く形", "target": "対象", "join": "結合するもの"}.get(port, port)


def _place_problem(spec: dict, places: Optional[dict], want: str) -> Optional[str]:
    if places is None:
        return None
    name = _text(spec.get("connection") if want == "sde" else spec.get("folder"))
    if not name:
        return "接続（.sde）を選択" if want == "sde" else "フォルダを選択"
    place = places.get(name)
    if not isinstance(place, dict) or place.get("kind") != want:
        return f"設定ファイルに{'接続' if want == 'sde' else 'フォルダ'}「{name}」なし（spatialEtl）"
    return None


def _read_problems(n: dict, places: Optional[dict], out: list[str]) -> None:
    """What is missing in a 読み込み part (into `out`)."""
    src = n.get("source") if isinstance(n.get("source"), dict) else {}
    t = src.get("type")
    if t == "sde":
        out += [p for p in [_place_problem(src, places, "sde")] if p]
        if not _text(src.get("name")):
            out.append("読み込む表・フィーチャクラスを選択")
        elif not _dataset_name_ok(src.get("name")):
            out.append(f"表の名前「{src.get('name')}」は 所有者.表 か データセット/フィーチャクラス の形で")
    elif t == "file":
        out += [p for p in [_place_problem(src, places, "folder")] if p]
        path = _text(src.get("path"))
        if not path:
            out.append("ファイルを選択")
        elif _escapes(path):
            out.append("ファイルはフォルダ内から選択（.. や絶対パスは不可）")
        elif path.lower().endswith(".geojson") and src.get("geometry") not in GEOMETRIES:
            out.append("GeoJSON は形の種類（点・線・面）を選択")
        elif path.lower().endswith(".gdb") and not _dataset_name_ok(src.get("layer")):
            out.append("ジオデータベース内のフィーチャクラス・表を選択")
    elif t == "service":
        if not re.match(r"^https?://\S+/(FeatureServer|MapServer)/\d+/?$", _text(src.get("url")), re.IGNORECASE):
            out.append("フィーチャサービスのレイヤーの URL（…/FeatureServer/0）を入力")
    else:
        out.append("読み込む対象の種類（SDE・ファイル・フィーチャサービス）を選択")


def _fields_problems(n: dict, out: list[str]) -> None:
    """What is missing in a 列を選ぶ part (into `out`)."""
    fields = n.get("fields") if isinstance(n.get("fields"), list) else []
    if not fields:
        out.append("残す列を選択")
    names = [(_text(f.get("as")) or _text(f.get("name"))).upper() for f in fields if isinstance(f, dict)]
    if len(set(names)) != len(names):
        out.append("同じ名前の列が 2 つになる")
    for f in fields:
        if isinstance(f, dict) and f.get("type") not in (None, "", *FIELD_TYPES):
            out.append(f"列 {f.get('name')} の型 {f.get('type')} は使用不可")


def _spatial_join_problems(n: dict, out: list[str]) -> None:
    """What is missing in a 場所で結ぶ part (into `out`)."""
    rel = n.get("relation")
    if rel not in RELATIONS:
        out.append("関係（交差・内側・含む・距離内・最寄り）を選択")
    if rel == "near" and not _number_or_param(n.get("distance")):
        out.append("距離内の場合は距離を入力")
    if n.get("distance") not in (None, "") and not _number_or_param(n.get("distance")):
        out.append("距離を数か {実行時の値} で入力")
    if n.get("mode", "one") not in ("one", "many"):
        out.append("1 対 1 か 1 対多かを選択")
    for f in n.get("fields") or []:
        if not isinstance(f, dict) or not _text(f.get("name")):
            out.append("追加する列の名前なし")
        elif f.get("stat", "FIRST") not in MERGE_RULES:
            out.append(f"列 {f.get('name')} の集約方法を選択")
    if _text(n.get("distanceField")) and not _field_name_ok(n.get("distanceField")):
        out.append("距離の列の名前（英数字と _）を修正")


def _write_problems(n: dict, places: Optional[dict], out: list[str]) -> None:
    """What is missing in a 書き出し part (into `out`)."""
    t = n.get("target") if isinstance(n.get("target"), dict) else {}
    if t.get("type") == "sde":
        out += [p for p in [_place_problem(t, places, "sde")] if p]
        if not _table_name_ok(t.get("name"), owner=True):
            out.append("書き出す表の名前（英数字と _、先頭は英字。所有者.表 も可能）を入力")
        if n.get("mode") not in WRITE_MODES:
            out.append("書き出し方法（入れ替え・追加・キーで更新）を選択")
        if n.get("mode") == "upsert" and not _text(n.get("key")):
            out.append("キーで更新する場合は、キーの列を選択")
    elif t.get("type") == "file":
        out += [p for p in [_place_problem(t, places, "folder")] if p]
        if t.get("format") not in FILE_FORMATS:
            out.append("ファイルの形式を選択")
        name = _text(t.get("name"))
        if not name:
            out.append("ファイルの名前を入力")
        elif _escapes(name) or re.search(r'[\\/:*?"<>|]', _PLACEHOLDER.sub("x", name)):
            out.append("ファイルの名前に \\ / : * ? \" < > | は使用不可")
        if t.get("format") == "gdb" and not _table_name_ok(t.get("layer")):
            out.append("ジオデータベース内の名前（英数字と _）を入力")
        if t.get("format") == "gdb" and n.get("mode") not in WRITE_MODES:
            out.append("書き出し方法（入れ替え・追加・キーで更新）を選択")
    elif t.get("type") == "result":
        if t.get("format") not in ("csv", "xlsx", "geojson"):
            out.append("返すファイルの形式（csv・xlsx・geojson）を選択")
    else:
        out.append("書き出し先（SDE・ファイル・結果として出力）を選択")


def _node_problems(n: dict, places: Optional[dict]) -> list[str]:
    kind = n["kind"]
    out: list[str] = []
    if kind == "read":
        _read_problems(n, places, out)
    elif kind == "filter" and not _text(n.get("where")):
        out.append("条件を入力")
    elif kind == "fields":
        _fields_problems(n, out)
    elif kind == "calc":
        if not _field_name_ok(n.get("field")):
            out.append("計算する列の名前（英数字と _、先頭は英字）を入力")
        if n.get("type") not in FIELD_TYPES:
            out.append("計算する列の型を選択")
        if not _text(n.get("expression")):
            out.append("式（Arcade）を入力")
    elif kind == "xy":
        if not _text(n.get("x")) or not _text(n.get("y")):
            out.append("経度（X）と緯度（Y）の列を選択")
        if not _wkid_ok(n.get("wkid", 4326)):
            out.append("座標系（WKID）を数値で入力")
    elif kind == "project" and not _wkid_ok(n.get("wkid")):
        out.append("座標系（WKID）を数値で入力")
    elif kind == "buffer":
        if not _number_or_param(n.get("distance")):
            out.append("距離を数か {実行時の値} で入力")
        if n.get("unit", "Meters") not in UNITS:
            out.append("距離の単位を選択")
    elif kind in ("dissolve", "stats"):
        for s in n.get("stats") or []:
            if not isinstance(s, dict) or not _text(s.get("field")) or s.get("stat") not in STATS:
                out.append("集計の列と方法を選択")
        if kind == "stats" and not (n.get("stats") or n.get("groupBy")):
            out.append("集約する列か集計を選択")
    elif kind == "dedupe" and not (isinstance(n.get("fields"), list) and n["fields"]):
        out.append("同じとみなす列を選択")
    elif kind == "join":
        if not _text(n.get("targetKey")) or not _text(n.get("joinKey")):
            out.append("結合する列（キー）を両方選択")
        if n.get("mode", "one") not in ("one", "many"):
            out.append("1 対 1 か 1 対多かを選択")
    elif kind == "spatialjoin":
        _spatial_join_problems(n, out)
    elif kind == "write":
        _write_problems(n, places, out)
    return out


def _escapes(path: str) -> bool:
    p = path.replace("\\", "/")
    return p.startswith("/") or bool(re.match(r"^[A-Za-z]:", p)) or ".." in p.split("/")


def _field_name_ok(v: Any) -> bool:
    return isinstance(v, str) and bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,29}", v))


def _table_name_ok(v: Any, owner: bool = False) -> bool:
    pattern = r"([A-Za-z][A-Za-z0-9_]{0,29}\.)?[A-Za-z][A-Za-z0-9_]{0,63}" if owner else r"[A-Za-z][A-Za-z0-9_]{0,63}"
    return isinstance(v, str) and bool(re.fullmatch(pattern, _PLACEHOLDER.sub("X", v)))


_NAME = r"[^\W\d][\w$#]*"


def _dataset_name_ok(v: Any) -> bool:
    """A dataset inside a connection or geodatabase: NAME, OWNER.NAME, DATASET/NAME (never a path that leaves it)."""
    one = f"{_NAME}(\\.{_NAME})?"
    return isinstance(v, str) and bool(re.fullmatch(f"{one}(/{one})?", v.strip()))


def _wkid_ok(v: Any) -> bool:
    try:
        return int(v) > 0
    except (TypeError, ValueError):
        return False


def _number_or_param(v: Any) -> bool:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v >= 0
    if isinstance(v, str):
        s = v.strip()
        if re.fullmatch(r"\{[^{}]+\}", s):
            return True
        try:
            return float(s) >= 0
        except ValueError:
            return False
    return False


# --- runtime values ------------------------------------------------------------------------------------------------

def param_values(pipeline: dict, given: Optional[dict], now: _dt.datetime) -> dict:
    """The value of every 実行時の値: the given one, else the default (a date's empty default = now)."""
    out: dict[str, Any] = {"now": now}
    given = given or {}
    for p in pipeline.get("params") or []:
        if not isinstance(p, dict) or not _text(p.get("name")):
            continue
        name, kind = p["name"].strip(), p.get("type")
        v = given.get(name, p.get("default"))
        if kind == "date":
            out[name] = _date_of(v, name) if v not in (None, "") else now
        elif kind == "number":
            if v in (None, ""):
                raise EtlError(f"実行時の値「{name}」なし（数値）")
            try:
                out[name] = float(v)
            except (TypeError, ValueError):
                raise EtlError(f"実行時の値「{name}」が数でない: {v}") from None
        elif kind == "choice":
            if v not in (p.get("choices") or []):
                raise EtlError(f"実行時の値「{name}」は {', '.join(map(str, p.get('choices') or []))} のどれか（{v}）")
            out[name] = v
        else:
            out[name] = "" if v is None else str(v)
    return out


def _date_of(v: Any, name: str) -> _dt.datetime:
    if isinstance(v, _dt.datetime):
        return v.replace(tzinfo=None)
    if isinstance(v, _dt.date):
        return _dt.datetime(v.year, v.month, v.day)
    s = str(v).strip().replace("/", "-")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return _dt.datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    raise EtlError(f"実行時の値「{name}」が日時でない: {v}（例 2026-12-20 09:00）")


def _value_of(p: str, values: dict) -> Any:
    m = _OFFSET.match(p)
    if not m:
        if p not in values:
            raise EtlError(f"{{{p}}}: 実行時の値にない")
        return values[p]
    base = values.get(m.group("name").strip())
    if not isinstance(base, _dt.datetime):
        raise EtlError(f"{{{p}}}: 加算・減算が可能なのは日時の実行時の値のみ")
    amount_text = m.group("amount").strip()
    try:
        amount = float(amount_text)
    except ValueError:
        amount = values.get(amount_text)
        if not isinstance(amount, float):
            raise EtlError(f"{{{p}}}: 「{amount_text}」は数の実行時の値でない") from None
    delta = {"d": _dt.timedelta(days=amount), "h": _dt.timedelta(hours=amount), "m": _dt.timedelta(minutes=amount)}[m.group("unit")]
    return base + delta if m.group("sign") == "+" else base - delta


def fill(text: str, values: dict, how: str = "sql") -> str:
    """`{…}` in a setting replaced by the values: as SQL literals (`sql`: dates as TIMESTAMP '…', text quoted), as
    Arcade (`arcade`: Date(…), text as a string), in a file or table name (`name`: dates as 20261220_0900), or plain."""
    def one(m: re.Match) -> str:
        v = _value_of(m.group(1).strip(), values)
        if isinstance(v, _dt.datetime):
            if how == "sql":
                return "TIMESTAMP '" + v.strftime("%Y-%m-%d %H:%M:%S") + "'"
            if how == "arcade":
                return f"Date({v.year}, {v.month - 1}, {v.day}, {v.hour}, {v.minute}, {v.second})"
            return v.strftime("%Y%m%d_%H%M") if how == "name" else v.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(v, float):
            return str(int(v)) if v.is_integer() else repr(v)
        if how == "sql":
            return "'" + str(v).replace("'", "''") + "'"
        if how == "arcade":
            return json.dumps(str(v), ensure_ascii=False)
        return str(v)
    return _PLACEHOLDER.sub(one, text) if isinstance(text, str) else text


def _number(v: Any, values: dict) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    return float(fill(str(v), values, "plain"))


# --- places (the settings' connections and folders) -----------------------------------------------------------------

def place_path(places: dict, name: str, kind: str) -> str:
    place = places.get(name)
    if not isinstance(place, dict) or place.get("kind") != kind or not _text(place.get("path")):
        raise EtlError(f"設定ファイルに{'接続' if kind == 'sde' else 'フォルダ'}「{name}」なし（spatialEtl）")
    return place["path"]


def resolve(pipeline: dict, places: dict) -> dict:
    """The pipeline with every source and target's place written as its path (`path` beside the name), for the web
    tool: ArcGIS Pro finds those paths when it publishes and maps them to the server's registered data stores."""
    out = json.loads(json.dumps(pipeline))
    for n in out.get("nodes", []):
        spec = n.get("source") if n.get("kind") == "read" else n.get("target") if n.get("kind") == "write" else None
        if not isinstance(spec, dict):
            continue
        if spec.get("type") == "sde":
            spec["placePath"] = place_path(places, spec.get("connection"), "sde")
        elif spec.get("type") == "file":
            spec["placePath"] = place_path(places, spec.get("folder"), "folder")
    return out


def _spec_place(spec: dict, places: dict) -> str:
    if _text(spec.get("placePath")):
        return spec["placePath"]
    return place_path(places, spec.get("connection") if spec.get("type") == "sde" else spec.get("folder"),
                      "sde" if spec.get("type") == "sde" else "folder")


# --- running (ArcPy handed in) ---------------------------------------------------------------------------------------

class Runner:
    """One run of a pipeline. `mode`: try (sources cut to `limit` rows, nothing written, rows sampled), full (all read,
    written), dry (sources cut, nothing written, nothing sampled: the run ArcGIS Pro needs to make a web tool's .sd)."""

    def __init__(self, arcpy, pipeline: dict, values: Optional[dict] = None, mode: str = "try", places: Optional[dict] = None,
                 limit: int = TRY_LIMIT, workspace: str = "memory", progress: Callable[[dict], None] = lambda p: None,
                 now: Optional[_dt.datetime] = None, result_folder: Optional[str] = None):
        if mode not in ("try", "full", "dry"):
            raise ValueError(mode)
        self.arcpy, self.pipeline, self.mode, self.places = arcpy, pipeline, mode, places or {}
        self.limit = max(1, int(limit)) if mode in ("try", "dry") else None
        self.workspace = workspace
        self.progress = progress
        self.now = now or _dt.datetime.now().replace(microsecond=0)
        self.values = param_values(pipeline, values, self.now)
        self.result_folder = result_folder
        self.outputs: dict[str, str] = {}
        self.report: dict = {"ok": False, "mode": mode, "nodes": {}, "messages": [], "results": [],
                             "values": {k: (v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, _dt.datetime) else v)
                                        for k, v in self.values.items() if k != "now"}}
        self._n = 0

    # the whole run

    def run(self) -> dict:
        start = time.monotonic()
        problems = [p for p in check(self.pipeline, self.places if self.places else None)
                    if p["level"] == "error" or self.mode != "try"]
        if problems:
            self.report["problems"] = problems
            self.report["messages"].append("組み立てに修正が必要な箇所あり（" + str(len(problems)) + " 件）")
            return self.report
        nodes = {n["id"]: n for n in self.pipeline["nodes"]}
        self.arcpy.env.overwriteOutput = True
        try:
            for i in order(self.pipeline):
                node = nodes[i]
                self.progress({"node": i, "label": node_label(node), "state": "running"})
                t0 = time.monotonic()
                entry = self.report["nodes"].setdefault(i, {"label": node_label(node), "kind": node["kind"]})
                try:
                    getattr(self, "_" + node["kind"])(node, entry)
                except NodeError:
                    raise
                except EtlError as e:
                    raise NodeError(i, str(e)) from None
                except Exception as e:  # noqa: BLE001 (ArcPy's errors: the message is what the person needs)
                    raise NodeError(i, _arcpy_message(self.arcpy, e)) from None
                entry["seconds"] = round(time.monotonic() - t0, 2)
                self.progress({"node": i, "label": node_label(node), "state": "done", "count": entry.get("count")})
            self.report["ok"] = True
        except NodeError as e:
            entry = self.report["nodes"].setdefault(e.node, {"label": node_label(nodes.get(e.node, {"id": e.node}))})
            entry["error"] = str(e)
            self.report["failed"] = e.node
            self.report["messages"].append(f"{entry['label']} で停止: {e}")
        finally:
            self.report["seconds"] = round(time.monotonic() - start, 1)
            self._clean()
        return self.report

    def _clean(self):
        if self.workspace != "memory":
            return
        for path in self.outputs.values():
            try:
                self.arcpy.management.Delete(path)
            except Exception:  # noqa: BLE001 (memory is freed with the process anyway)
                pass

    # helpers

    def _out(self, node: dict) -> str:
        self._n += 1
        name = "etl_" + re.sub(r"[^A-Za-z0-9_]", "_", node["id"])[:40] + f"_{self._n}"
        path = self.workspace.rstrip("\\/") + ("\\" if "\\" in self.workspace or self.workspace == "memory" else "/") + name
        self.outputs[node["id"]] = path
        return path

    def _in(self, node: dict, port: str = "in") -> str:
        for p, src in inputs_of(node):
            if p == port:
                return self.outputs[src]
        raise EtlError(f"入力（{_port_word(node['kind'], port)}）なし")

    def _ins(self, node: dict, port: str = "in") -> list[str]:
        return [self.outputs[src] for p, src in inputs_of(node) if p == port]

    def _describe(self, path: str) -> dict:
        d = self.arcpy.Describe(path)
        shape = getattr(d, "shapeType", None)
        fields = [{"name": f.name, "type": f.type, "alias": getattr(f, "aliasName", f.name), "length": getattr(f, "length", None)}
                  for f in self.arcpy.ListFields(path)]
        sr = getattr(d, "spatialReference", None) if shape else None
        return {"geometry": shape, "fields": fields, "wkid": getattr(sr, "factoryCode", None) if sr else None}

    def _has_shape(self, path: str) -> bool:
        return bool(getattr(self.arcpy.Describe(path), "shapeType", None))

    def _count(self, path: str) -> int:
        return int(self.arcpy.management.GetCount(path)[0])

    def _copy(self, src: str, out: str, where: Optional[str] = None, field_mapping=None):
        kw = {}
        if where:
            kw["where_clause"] = where
        if field_mapping is not None:
            kw["field_mapping"] = field_mapping
        if self._has_shape(src):
            self.arcpy.conversion.ExportFeatures(src, out, **kw)
        else:
            self.arcpy.conversion.ExportTable(src, out, **kw)

    def _finish(self, node: dict, entry: dict, path: str):
        """The node's output: its count, fields and (試し実行) the first rows."""
        info = self._describe(path)
        entry["count"] = self._count(path)
        entry["fields"] = [f for f in info["fields"] if f["type"] not in ("OID", "Geometry")]
        entry["geometry"] = info["geometry"]
        entry["wkid"] = info["wkid"]
        if self.mode == "try":
            entry["rows"], entry["features"] = self._sample(path, entry["fields"], bool(info["geometry"]))

    def _sample(self, path: str, fields: list, has_shape: bool) -> tuple[list, Optional[dict]]:
        names = [f["name"] for f in fields]
        rows, feats = [], []
        cols = names + (["SHAPE@"] if has_shape else [])
        wgs = self.arcpy.SpatialReference(4326) if has_shape else None
        with self.arcpy.da.SearchCursor(path, cols) as cur:
            for k, row in enumerate(cur):
                if k >= SAMPLE_ROWS:
                    break
                attrs = {n: _plain(v) for n, v in zip(names, row[:len(names)])}
                rows.append(attrs)
                if has_shape:
                    geom = row[-1]
                    feats.append({"type": "Feature", "properties": {"_row": k}, "geometry": _geojson(geom, wgs)})
        return rows, ({"type": "FeatureCollection", "features": feats} if has_shape else None)

    # reading

    def _read(self, node: dict, entry: dict):
        src = node["source"]
        out = self._out(node)
        where = fill(src.get("where"), self.values) if _text(src.get("where")) else None
        path = self._source_path(src, out)
        entry["source"] = path
        if self.limit is None:
            self._copy(path, out, where)
        else:
            self._copy_some(path, out, where, self.limit)
            entry["limited"] = self.limit
        self._finish(node, entry, out)

    def _source_path(self, src: dict, out: str) -> str:
        a = self.arcpy
        t = src["type"]
        if t == "service":
            return src["url"].rstrip("/")
        if t == "sde":
            return os.path.join(_spec_place(src, self.places), src["name"])
        folder = _spec_place(src, self.places)
        path = os.path.join(folder, src["path"])
        low = path.lower()
        if low.endswith(".gdb"):
            return os.path.join(path, src["layer"])
        if low.endswith((".xlsx", ".xls")):
            staged = out + "_xl"
            a.conversion.ExcelToTable(path, staged, _text(src.get("layer")) or None)
            self.outputs[node_key(out) + "_xl"] = staged
            return staged
        if low.endswith((".geojson", ".json")):
            staged = out + "_js"
            a.conversion.JSONToFeatures(path, staged, src.get("geometry") or "POINT")
            self.outputs[node_key(out) + "_js"] = staged
            return staged
        return path

    def _copy_some(self, src: str, out: str, where: Optional[str], limit: int):
        """The first `limit` rows (a 試し実行): an empty copy of the schema, then rows by cursor."""
        a = self.arcpy
        d = a.Describe(src)
        ws, name = _split(out)
        shape = getattr(d, "shapeType", None)
        if shape:
            a.management.CreateFeatureclass(ws, name, shape.upper(), template=src, spatial_reference=d.spatialReference,
                                            has_m="ENABLED" if getattr(d, "hasM", False) else "DISABLED",
                                            has_z="ENABLED" if getattr(d, "hasZ", False) else "DISABLED")
        else:
            a.management.CreateTable(ws, name, template=src)
        names = [f.name for f in a.ListFields(out) if f.type not in ("OID", "Geometry", "GlobalID")
                 and not f.name.upper().startswith(("SHAPE_", "SHAPE."))]
        src_names = {f.name.upper(): f.name for f in a.ListFields(src)}
        cols = [src_names.get(n.upper(), n) for n in names] + (["SHAPE@"] if shape else [])
        with a.da.SearchCursor(src, cols, where) as cur, a.da.InsertCursor(out, names + (["SHAPE@"] if shape else [])) as ins:
            for k, row in enumerate(cur):
                if k >= limit:
                    break
                ins.insertRow(row)

    # changing

    def _filter(self, node: dict, entry: dict):
        out = self._out(node)
        where = fill(node["where"], self.values)
        entry["where"] = where
        self._copy(self._in(node), out, where)
        self._finish(node, entry, out)

    def _fields(self, node: dict, entry: dict):
        a = self.arcpy
        src, out = self._in(node), self._out(node)
        have = {f.name.upper(): f.name for f in a.ListFields(src)}
        fms = a.FieldMappings()
        for f in node["fields"]:
            name = have.get(_text(f.get("name")).upper())
            if not name:
                raise EtlError(f"列 {f.get('name')} が入力にない")
            fm = a.FieldMap()
            fm.addInputField(src, name)
            o = fm.outputField
            new = _text(f.get("as")) or name
            o.name, o.aliasName = new, _text(f.get("alias")) or new
            if f.get("type"):
                o.type = _field_type_word(f["type"])
                if f["type"] == "TEXT" and f.get("length"):
                    o.length = int(f["length"])
            fm.outputField = o
            fms.addFieldMap(fm)
        self._copy(src, out, field_mapping=fms)
        self._finish(node, entry, out)

    def _calc(self, node: dict, entry: dict):
        a = self.arcpy
        out = self._out(node)
        self._copy(self._in(node), out)
        a.management.CalculateField(out, node["field"], fill(node["expression"], self.values, "arcade"), "ARCADE",
                                    field_type=node["type"])
        self._finish(node, entry, out)

    def _xy(self, node: dict, entry: dict):
        a = self.arcpy
        out = self._out(node)
        a.management.XYTableToPoint(self._in(node), out, node["x"], node["y"], _text(node.get("z")) or None,
                                    a.SpatialReference(int(node.get("wkid", 4326))))
        self._finish(node, entry, out)

    def _project(self, node: dict, entry: dict):
        a = self.arcpy
        out = self._out(node)
        with a.EnvManager(outputCoordinateSystem=a.SpatialReference(int(node["wkid"]))):
            self._copy(self._in(node), out)
        self._finish(node, entry, out)

    def _buffer(self, node: dict, entry: dict):
        out = self._out(node)
        distance = _number(node["distance"], self.values)
        self.arcpy.analysis.PairwiseBuffer(self._in(node), out, f"{distance:g} {node.get('unit', 'Meters')}",
                                           "ALL" if node.get("dissolve") else "NONE")
        self._finish(node, entry, out)

    def _centroid(self, node: dict, entry: dict):
        a = self.arcpy
        src, out = self._in(node), self._out(node)
        d = a.Describe(src)
        if not getattr(d, "shapeType", None):
            raise EtlError("形状のない表の重心は計算不可")
        ws, name = _split(out)
        a.management.CreateFeatureclass(ws, name, "POINT", template=src, spatial_reference=d.spatialReference)
        names = _plain_fields(a, out)
        inside = node.get("inside", True)
        with a.da.SearchCursor(src, names + ["SHAPE@"]) as cur, a.da.InsertCursor(out, names + ["SHAPE@"]) as ins:
            for row in cur:
                geom = row[-1]
                point = None if geom is None else (geom.labelPoint if inside else geom.centroid)
                ins.insertRow(list(row[:-1]) + [a.PointGeometry(point, d.spatialReference) if point is not None else None])
        self._finish(node, entry, out)

    def _dissolve(self, node: dict, entry: dict):
        out = self._out(node)
        stats = [[s["field"], s["stat"]] for s in node.get("stats") or []]
        self.arcpy.analysis.PairwiseDissolve(self._in(node), out, node.get("fields") or None, stats or None, "MULTI_PART")
        self._finish(node, entry, out)

    def _clip(self, node: dict, entry: dict):
        out = self._out(node)
        self.arcpy.analysis.PairwiseClip(self._in(node), self._in(node, "clip"), out)
        self._finish(node, entry, out)

    def _dedupe(self, node: dict, entry: dict):
        a = self.arcpy
        out = self._out(node)
        self._copy(self._in(node), out)
        have = {f.name.upper(): f.name for f in a.ListFields(out)}
        cols = []
        for f in node["fields"]:
            if str(f).upper() == "SHAPE":
                cols.append("SHAPE@WKT")
            elif str(f).upper() in have:
                cols.append(have[str(f).upper()])
            else:
                raise EtlError(f"列 {f} が入力にない")
        seen, dropped = set(), 0
        with a.da.UpdateCursor(out, cols) as cur:
            for row in cur:
                key = tuple(_plain(v) for v in row)
                if key in seen:
                    cur.deleteRow()
                    dropped += 1
                else:
                    seen.add(key)
        entry["dropped"] = dropped
        self._finish(node, entry, out)

    def _stats(self, node: dict, entry: dict):
        out = self._out(node)
        stats = [[s["field"], s["stat"]] for s in node.get("stats") or []]
        self.arcpy.analysis.Statistics(self._in(node), out, stats or None, node.get("groupBy") or None)
        self._finish(node, entry, out)

    def _merge(self, node: dict, entry: dict):
        ins = self._ins(node)
        kinds = {getattr(self.arcpy.Describe(p), "shapeType", None) for p in ins}
        if len(kinds) > 1:
            raise EtlError("形の種類が異なるもの（" + "・".join(sorted(str(k or "表") for k in kinds)) + "）は縦の結合不可")
        out = self._out(node)
        self.arcpy.management.Merge(ins, out)
        self._finish(node, entry, out)

    def _join(self, node: dict, entry: dict):
        a = self.arcpy
        target, join, out = self._in(node, "target"), self._in(node, "join"), self._out(node)
        tkey, jkey = _field_of(a, target, node["targetKey"]), _field_of(a, join, node["joinKey"])
        fields = [f for f in node.get("fields") or [] if isinstance(f, dict) and _text(f.get("name"))]
        jfields = [_field_of(a, join, f["name"]) for f in fields]
        names_out = [_text(f.get("as")) or n for f, n in zip(fields, jfields)]
        keep_all = node.get("keepAll", True)
        found: dict = {}
        with a.da.SearchCursor(join, [jkey] + jfields) as cur:
            for row in cur:
                found.setdefault(_key(row[0]), []).append(row[1:])
        if node.get("mode", "one") == "one":
            self._copy(target, out)
            jinfo = {f.name: f for f in a.ListFields(join)}
            for name, src in zip(names_out, jfields):
                f = jinfo[src]
                a.management.AddField(out, name, _add_field_type(f.type), field_length=getattr(f, "length", None),
                                      field_alias=getattr(f, "aliasName", name))
            with a.da.UpdateCursor(out, [tkey] + names_out) as cur:
                for row in cur:
                    hit = found.get(_key(row[0]))
                    if hit:
                        cur.updateRow([row[0]] + list(hit[0]))
                    elif not keep_all:
                        cur.deleteRow()
        else:
            d = a.Describe(target)
            ws, name = _split(out)
            shape = getattr(d, "shapeType", None)
            if shape:
                a.management.CreateFeatureclass(ws, name, shape.upper(), template=target, spatial_reference=d.spatialReference)
            else:
                a.management.CreateTable(ws, name, template=target)
            jinfo = {f.name: f for f in a.ListFields(join)}
            for n2, src in zip(names_out, jfields):
                f = jinfo[src]
                a.management.AddField(out, n2, _add_field_type(f.type), field_length=getattr(f, "length", None))
            base = _plain_fields(a, target)
            cols_in = base + (["SHAPE@"] if shape else [])
            cols_out = base + (["SHAPE@"] if shape else []) + names_out
            ki = base.index(tkey) if tkey in base else None
            with a.da.SearchCursor(target, cols_in if ki is not None else cols_in + [tkey]) as cur, \
                    a.da.InsertCursor(out, cols_out) as ins:
                for row in cur:
                    k = row[ki] if ki is not None else row[-1]
                    body = list(row[:len(cols_in)])
                    hits = found.get(_key(k))
                    if hits:
                        for h in hits:
                            ins.insertRow(body + list(h))
                    elif keep_all:
                        ins.insertRow(body + [None] * len(names_out))
        entry["matched"] = len(found)
        self._finish(node, entry, out)

    def _spatialjoin(self, node: dict, entry: dict):
        a = self.arcpy
        target, join, out = self._in(node, "target"), self._in(node, "join"), self._out(node)
        fms = a.FieldMappings()
        fms.addTable(target)
        for f in node.get("fields") or []:
            src = _field_of(a, join, f["name"])
            fm = a.FieldMap()
            fm.addInputField(join, src)
            rule = MERGE_RULES[f.get("stat", "FIRST")]
            fm.mergeRule = rule
            if rule == "Join":
                fm.joinDelimiter = f.get("delimiter", "、")
            o = fm.outputField
            new = _text(f.get("as")) or src
            o.name, o.aliasName = new, new
            if rule == "Join":
                o.type, o.length = "String", 4000
            elif rule == "Count":
                o.type = "Long"
            fm.outputField = o
            fms.addFieldMap(fm)
        rel = node["relation"]
        kw = {"join_operation": "JOIN_ONE_TO_MANY" if node.get("mode") == "many" else "JOIN_ONE_TO_ONE",
              "join_type": "KEEP_ALL" if node.get("keepAll", True) else "KEEP_COMMON",
              "field_mapping": fms, "match_option": RELATIONS[rel]}
        if node.get("distance") not in (None, ""):
            kw["search_radius"] = f"{_number(node['distance'], self.values):g} {node.get('unit', 'Meters')}"
        if rel == "closest" and _text(node.get("distanceField")):
            kw["distance_field_name"] = node["distanceField"]
        a.analysis.SpatialJoin(target, join, out, **kw)
        drop = ["TARGET_FID", "JOIN_FID"] + ([] if node.get("count", True) else ["JOIN_COUNT"])
        have = {f.name.upper() for f in a.ListFields(out)}
        drop = [d for d in drop if d in have]
        if drop:
            a.management.DeleteField(out, drop)
        self._finish(node, entry, out)

    # writing (always after every other node)

    def _write(self, node: dict, entry: dict):
        src = self._in(node)
        t = node["target"]
        entry["count"] = self._count(src)
        if t["type"] == "result":
            self._write_result(node, entry, src)
            return
        if t["type"] == "sde":
            ws = _spec_place(t, self.places)
            path = os.path.join(ws, fill(t["name"], self.values, "name"))
            self._write_table(node, entry, src, ws, path)
            return
        folder = _spec_place(t, self.places)
        name = fill(t["name"], self.values, "name")
        if t["format"] == "gdb":
            gdb = os.path.join(folder, name if name.lower().endswith(".gdb") else name + ".gdb")
            if not self.arcpy.Exists(gdb) and self.mode == "full":
                self.arcpy.management.CreateFileGDB(folder, os.path.basename(gdb))
            self._write_table(node, entry, src, gdb, os.path.join(gdb, fill(t["layer"], self.values, "name")))
            return
        ext = {"shp": ".shp", "csv": ".csv", "xlsx": ".xlsx", "geojson": ".geojson"}[t["format"]]
        path = os.path.join(folder, name if name.lower().endswith(ext) else name + ext)
        entry["target"] = path
        entry["plan"] = "ファイルを書き直し" if self.arcpy.Exists(path) or os.path.exists(path) else "ファイルを作成"
        if self.mode != "full":
            entry["written"] = False
            return
        self._file_out(src, path, t["format"])
        entry["written"] = True

    def _file_out(self, src: str, path: str, fmt: str):
        """Writes `src` beside `path` and moves it over (a reader never sees half a file)."""
        a = self.arcpy
        folder, base = os.path.split(path)
        stem, ext = os.path.splitext(base)
        tmp_stem = f"etltmp_{os.getpid()}_{stem}"
        tmp = os.path.join(folder, tmp_stem + ext)
        if fmt == "shp":
            a.conversion.ExportFeatures(src, tmp)
            for e in (".shp", ".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx", ".shp.xml"):
                if os.path.exists(os.path.join(folder, tmp_stem + e)):
                    os.replace(os.path.join(folder, tmp_stem + e), os.path.join(folder, stem + e))
            return
        if fmt == "csv":
            a.conversion.ExportTable(src, tmp)
        elif fmt == "xlsx":
            a.conversion.TableToExcel(src, tmp)
        else:
            a.conversion.FeaturesToJSON(src, tmp, geoJSON="GEOJSON", outputToWGS84="WGS84")
        os.replace(tmp, path)

    def _write_result(self, node: dict, entry: dict, src: str):
        fmt = node["target"]["format"]
        folder = self.result_folder or getattr(self.arcpy.env, "scratchFolder", None)
        name = re.sub(r'[\\/:*?"<>|\s]', "_", node_label(node))[:60] or "result"
        path = os.path.join(folder, f"{name}.{fmt}") if folder else f"{name}.{fmt}"
        entry["target"] = path
        if self.mode != "full":
            entry["written"] = False
            return
        self._file_out(src, path, fmt)
        entry["written"] = True
        self.report["results"].append({"node": node["id"], "path": path, "format": fmt})

    def _write_table(self, node: dict, entry: dict, src: str, ws: str, path: str):
        """入れ替え・追加・キーで更新 into an SDE or geodatabase table, in one edit; created when missing."""
        a = self.arcpy
        mode = node["mode"]
        entry["target"] = path
        exists = a.Exists(path)
        src_fields = {f.name.upper(): f for f in a.ListFields(src)
                      if f.type not in ("OID", "Geometry", "GlobalID") and f.name.upper() not in SYSTEM_FIELDS}
        if not exists:
            entry["plan"] = "新規に作成して追加"
            entry["fields"] = [{"name": f.name, "type": f.type} for f in src_fields.values()]
            if self.mode != "full":
                entry["written"] = False
                return
            self._copy(src, path)
            entry["written"] = True
            return
        tgt = {f.name.upper(): f for f in a.ListFields(path)
               if f.type not in ("OID", "Geometry", "GlobalID") and f.name.upper() not in SYSTEM_FIELDS
               and f.editable is not False}
        common = [n for n in src_fields if n in tgt]
        entry["matched"] = [tgt[n].name for n in common]
        entry["missing"] = [tgt[n].name for n in tgt if n not in src_fields]
        entry["dropped"] = [src_fields[n].name for n in src_fields if n not in tgt]
        tshape = getattr(a.Describe(path), "shapeType", None)
        sshape = getattr(a.Describe(src), "shapeType", None)
        if tshape and sshape and tshape.upper() != sshape.upper():
            raise EtlError(f"書き出し先の形状（{tshape}）と入力の形状（{sshape}）が不一致")
        key = None
        if mode == "upsert":
            key = node["key"].upper()
            if key not in src_fields or key not in tgt:
                raise EtlError(f"キーの列 {node['key']} が入力か書き出し先になし")
        entry["plan"] = {"replace": "内容を入れ替え", "append": "行を追加", "upsert": "キーで更新し、ない行は追加"}[mode]
        if self.mode != "full":
            entry["written"] = False
            return
        if tshape and sshape:
            sr = a.Describe(path).spatialReference
            projected = self.workspace.rstrip("\\/") + ("\\" if self.workspace == "memory" else "/") + f"etl_w_{self._n}_p"
            self._n += 1
            with a.EnvManager(outputCoordinateSystem=sr):
                a.conversion.ExportFeatures(src, projected)
            self.outputs[f"__w{self._n}"] = projected
            src = projected
        s_cols = [src_fields[n].name for n in common] + (["SHAPE@"] if tshape and sshape else [])
        t_cols = [tgt[n].name for n in common] + (["SHAPE@"] if tshape and sshape else [])
        versioned = bool(getattr(a.Describe(path), "isVersioned", False))
        added = updated = removed = 0
        with a.da.Editor(ws, multiuser_mode=versioned):
            if mode == "replace":
                with a.da.UpdateCursor(path, ["OID@"]) as cur:
                    for _ in cur:
                        cur.deleteRow()
                        removed += 1
            rows = None
            if mode == "upsert":
                ki = common.index(key)
                rows = {}
                with a.da.SearchCursor(src, s_cols) as cur:
                    for row in cur:
                        rows[_key(row[ki])] = row
                with a.da.UpdateCursor(path, t_cols) as cur:
                    for row in cur:
                        new = rows.pop(_key(row[ki]), None)
                        if new is not None:
                            cur.updateRow(new)
                            updated += 1
            with a.da.InsertCursor(path, t_cols) as ins:
                if rows is not None:
                    for row in rows.values():
                        ins.insertRow(row)
                        added += 1
                else:
                    with a.da.SearchCursor(src, s_cols) as cur:
                        for row in cur:
                            ins.insertRow(row)
                            added += 1
        entry.update({"written": True, "added": added, "updated": updated, "removed": removed})


def node_key(path: str) -> str:
    return path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]


def _split(path: str) -> tuple[str, str]:
    if path.startswith("memory\\") or path.startswith("memory/"):
        return "memory", path[7:]
    return os.path.dirname(path), os.path.basename(path)


def _plain_fields(a, path: str) -> list[str]:
    return [f.name for f in a.ListFields(path) if f.type not in ("OID", "Geometry", "GlobalID")
            and f.name.upper() not in SYSTEM_FIELDS]


def _field_of(a, path: str, name: str) -> str:
    have = {f.name.upper(): f.name for f in a.ListFields(path)}
    found = have.get(_text(name).upper())
    if not found:
        raise EtlError(f"列 {name} なし")
    return found


def _key(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _field_type_word(t: str) -> str:
    """FIELD_TYPES → an ArcPy Field object's type."""
    return {"TEXT": "String", "LONG": "Integer", "SHORT": "SmallInteger", "DOUBLE": "Double", "FLOAT": "Single",
            "DATE": "Date", "BIGINTEGER": "BigInteger"}[t]


def _add_field_type(t: str) -> str:
    """An ArcPy Field object's type → AddField's."""
    return {"String": "TEXT", "Integer": "LONG", "SmallInteger": "SHORT", "Double": "DOUBLE", "Single": "FLOAT",
            "Date": "DATE", "BigInteger": "BIGINTEGER", "GUID": "GUID", "DateOnly": "DATEONLY",
            "TimeOnly": "TIMEONLY"}.get(t, "TEXT")


def _plain(v: Any) -> Any:
    if isinstance(v, _dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, (_dt.date, _dt.time)):
        return v.isoformat()
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if isinstance(v, str) and len(v) > SAMPLE_TEXT:
        return v[:SAMPLE_TEXT] + "…"
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"（{len(v)} バイト）"
    return v


def _geojson(geom, wgs) -> Optional[dict]:
    if geom is None:
        return None
    try:
        g = geom.projectAs(wgs) if wgs is not None else geom
        return g.__geo_interface__
    except Exception:  # noqa: BLE001 (a shape that cannot be shown is left off the map)
        return None


def _arcpy_message(arcpy, e: Exception) -> str:
    text = str(e).strip() or type(e).__name__
    try:
        msgs = arcpy.GetMessages(2)
        if msgs and msgs not in text:
            text = msgs + "\n" + text
    except Exception:  # noqa: BLE001
        pass
    return text[:2000]


# --- describe (what the tab lists) -------------------------------------------------------------------------------------

def describe(arcpy, places: dict, request: dict) -> dict:
    """What a place holds (`place`, maybe `path` inside a folder or geodatabase) or what a dataset looks like
    (`dataset`: a read node's source)."""
    if isinstance(request.get("source"), dict):
        src = request["source"]
        problems = _node_problems({"kind": "read", "source": src}, places)
        if problems:
            raise EtlError(problems[0])
        runner = Runner(arcpy, {"nodes": [], "params": []}, mode="try", places=places, limit=1)
        path = runner._source_path(src, "memory\\etl_describe")
        info = runner._describe(path)
        return {"geometry": info["geometry"], "wkid": info["wkid"], "count": runner._count(path),
                "fields": [f for f in info["fields"] if f["type"] not in ("OID", "Geometry")]}
    name = request.get("place")
    place = places.get(name) if isinstance(places, dict) else None
    if not isinstance(place, dict):
        raise EtlError(f"設定ファイルに「{name}」なし（spatialEtl）")
    sub = _text(request.get("path"))
    if sub and _escapes(sub):
        raise EtlError("フォルダの外は参照不可")
    base = os.path.join(place["path"], sub) if sub else place["path"]
    items = []
    if place["kind"] == "folder" and not base.lower().endswith(".gdb"):
        for entry in sorted(os.listdir(base)):
            full = os.path.join(base, entry)
            low = entry.lower()
            if low.endswith(".gdb"):
                items.append({"name": entry, "kind": "gdb"})
            elif os.path.isdir(full):
                items.append({"name": entry, "kind": "folder"})
            elif low.endswith((".shp", ".csv", ".xlsx", ".xls", ".geojson", ".json")):
                items.append({"name": entry, "kind": "file"})
        return {"items": items}
    with arcpy.EnvManager(workspace=base):
        for fc in sorted(arcpy.ListFeatureClasses() or []):
            items.append({"name": fc, "kind": "features",
                          "geometry": getattr(arcpy.Describe(os.path.join(base, fc)), "shapeType", None)})
        for ds in sorted(arcpy.ListDatasets(feature_type="Feature") or []):
            for fc in sorted(arcpy.ListFeatureClasses(feature_dataset=ds) or []):
                items.append({"name": ds + "/" + fc, "kind": "features",
                              "geometry": getattr(arcpy.Describe(os.path.join(base, ds, fc)), "shapeType", None)})
        for tb in sorted(arcpy.ListTables() or []):
            items.append({"name": tb, "kind": "table"})
    return {"items": items}


# --- the web tool ------------------------------------------------------------------------------------------------------

def tool_name(name: str) -> str:
    """A web tool's (service's) name from a pipeline's: letters, digits and _ (ArcGIS's rule), never empty."""
    s = re.sub(r"[^A-Za-z0-9_]", "_", name or "").strip("_")
    s = re.sub(r"_+", "_", s)
    if not s:
        return "MikageEtl"
    if not s[0].isalpha():
        s = "MikageEtl_" + s
    return s[:120]


def param_key(pipeline: dict, k: int) -> str:
    """The name of the web tool's k-th input (what a caller sends to submitJob): the 実行時の値's 英名 (`key`), else
    its name when it is already letters, digits and _, else param<k+1>."""
    params = pipeline.get("params") or []
    taken: set = set()
    out = ""
    for j, p in enumerate(params[:k + 1]):
        key = p.get("key") if _field_name_ok(p.get("key")) else p.get("name") if _field_name_ok(p.get("name")) else ""
        key = key or f"param{j + 1}"
        if key.lower() in taken or key.lower() == "report" or re.fullmatch(r"r\d+", key.lower()):
            key = f"param{j + 1}"
        taken.add(key.lower())
        out = key
    return out


_PYT = '''# -*- coding: utf-8 -*-
# MIKAGE 空間 ETL の Web ツール（ArcGIS Enterprise 11.3 / ArcGIS Pro 3.3）。MIKAGE が組み立てから作った。
# 中身は横の spatial_etl.py（実行部）と etl_pipeline.py（組み立て）。直すときは MIKAGE の統合データ分析の
# 「空間 ETL」で組み立てを直して公開し直す（このファイルは毎回作り直す）。
# このファイルの文字列にファイルやフォルダーのパスを書かない（公開のときに Pro がデータの参照として調べるため）。
import datetime
import json
import os
import sys

import arcpy

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import etl_pipeline  # noqa: E402
import spatial_etl  # noqa: E402


class Toolbox(object):
    def __init__(self):
        self.label = %(label)r
        self.alias = "mikageetl"
        self.tools = [Run]


class Run(object):
    def __init__(self):
        self.label = "Run"
        self.description = %(description)r
        self.canRunInBackground = True

    def getParameterInfo(self):
        out = []
        for p in etl_pipeline.PARAMS:
            kind = {"date": "GPDate", "number": "GPDouble"}.get(p["type"], "GPString")
            param = arcpy.Parameter(displayName=p.get("label") or p["name"], name=p["key"], datatype=kind,
                                    parameterType="Optional", direction="Input")
            if p["type"] == "choice":
                param.filter.type = "ValueList"
                param.filter.list = list(p["choices"])
            if p.get("default") not in (None, ""):
                param.value = p["default"]
            out.append(param)
        out.append(arcpy.Parameter(displayName="件数とメッセージ", name="report", datatype="GPString",
                                   parameterType="Derived", direction="Output"))
        for r in etl_pipeline.RESULTS:
            out.append(arcpy.Parameter(displayName=r["label"], name=r["key"], datatype="DEFile",
                                       parameterType="Derived", direction="Output"))
        return out

    def isLicensed(self):
        return True

    def execute(self, parameters, messages):
        values = {}
        for p, param in zip(etl_pipeline.PARAMS, parameters):
            v = param.value
            if v not in (None, ""):
                values[p["name"]] = v
        dry = os.environ.get(spatial_etl.DRY_ENV) == "1"
        runner = spatial_etl.Runner(arcpy, etl_pipeline.PIPELINE, values, mode="dry" if dry else "full",
                                    workspace="memory", result_folder=arcpy.env.scratchFolder,
                                    progress=lambda p: p.get("state") == "running" and arcpy.AddMessage(p["label"]))
        report = runner.run()
        for i, entry in report["nodes"].items():
            line = entry.get("label", i) + ": " + str(entry.get("count", "")) + " 件"
            if entry.get("plan"):
                line += "（" + entry["plan"] + "）"
            arcpy.AddMessage(line)
        n = len(etl_pipeline.PARAMS)
        parameters[n].value = json.dumps({k: report.get(k) for k in ("ok", "seconds", "messages", "failed")}, ensure_ascii=False)
        for k, r in enumerate(etl_pipeline.RESULTS):
            done = [x for x in report["results"] if x["node"] == r["node"]]
            if done:
                parameters[n + 1 + k].value = done[0]["path"]
        if not report["ok"]:
            for m in report["messages"]:
                arcpy.AddError(m)
            raise arcpy.ExecuteError("\\n".join(report["messages"]))
'''


def toolbox_files(pipeline: dict, places: dict) -> dict[str, str]:
    """The files of a pipeline's web tool (one folder: the .pyt, this file, the pipeline): name → text.

    The pipeline goes in as a Python literal, one string per value, so ArcGIS Pro sees each source and target's path
    when it publishes (and maps it to the server's registered data store, or says it would copy it).
    """
    resolved = resolve(pipeline, places)
    params = []
    for k, p in enumerate(resolved.get("params") or []):
        params.append({"name": p["name"], "key": param_key(resolved, k), "type": p["type"],
                       "label": _text(p.get("label")) or p["name"], "default": p.get("default"),
                       "choices": p.get("choices") or []})
    results = [{"node": n["id"], "key": f"r{k + 1}", "label": node_label(n)}
               for k, n in enumerate(x for x in resolved["nodes"] if x.get("kind") == "write"
                                     and (x.get("target") or {}).get("type") == "result")]
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        engine = f.read()
    label = _text(resolved.get("name")) or "MIKAGE 空間 ETL"
    description = _text(resolved.get("description")) or f"MIKAGE の空間 ETL「{label}」を実行する。"
    module = ("# -*- coding: utf-8 -*-\n# MIKAGE 空間 ETL の組み立て（MIKAGE が作った。直さない）。\n"
              f"PIPELINE = {_py_literal(resolved)}\n\nPARAMS = {_py_literal(params)}\n\nRESULTS = {_py_literal(results)}\n")
    return {"MikageEtl.pyt": _PYT % {"label": label, "description": description},
            "spatial_etl.py": engine, "etl_pipeline.py": module}


def _py_literal(v: Any, indent: int = 0) -> str:
    """A JSON-ish value as Python source, one literal per string (so ArcGIS Pro can look at each path)."""
    pad = "    " * (indent + 1)
    if isinstance(v, dict):
        if not v:
            return "{}"
        return "{\n" + "".join(f"{pad}{_py_literal(k)}: {_py_literal(x, indent + 1)},\n" for k, x in v.items()) + "    " * indent + "}"
    if isinstance(v, list):
        if not v:
            return "[]"
        return "[\n" + "".join(f"{pad}{_py_literal(x, indent + 1)},\n" for x in v) + "    " * indent + "]"
    if isinstance(v, str):
        return repr(v)
    if v is None or isinstance(v, bool):
        return repr(v)
    if isinstance(v, (int, float)):
        return repr(v)
    return repr(str(v))


def mark_replacement(sddraft_text: str) -> str:
    """An .sddraft that overwrites the service of the same name (ArcGIS Enterprise 11.3's Publish Service Definition
    has no overwrite option; an .sd of type Replacement does it, Esri Community 1123239)."""
    from xml.dom import minidom  # noqa: PLC0415

    doc = minidom.parseString(sddraft_text.encode("utf-8"))
    for tag, value in (("Type", "esriServiceDefinitionType_Replacement"), ("State", "esriSDState_Published")):
        for el in doc.getElementsByTagName(tag):
            if el.parentNode.tagName == "SVCManifest" and el.firstChild is not None:
                el.firstChild.data = value
    return doc.toxml()


#: Analyzer warnings (CreateGPSDDraft) that mean data would be copied to the server: refused (24011 「Data source is not
#: registered with the server and data will be copied to the server」).
COPY_CODES = {24011}


def stage(arcpy, pipeline: dict, places: dict, folder: str, service: dict, progress: Callable[[dict], None] = lambda p: None) -> dict:
    """A web tool's .sd: the toolbox folder written, the tool run once writing nothing, its draft made for the portal,
    checked (no data copied to the server) and staged. Returns {"sd": path, "warnings": […]}.

    `service`: {"name", "folder"?, "summary"?, "tags"?, "sync"?: bool, "overwrite"?: bool, "maxUsageTime"?: s,
    "maxInstances"?}.
    """
    problems = check(pipeline, places)
    if problems:
        raise EtlError("組み立てに修正が必要な箇所あり: " + " / ".join(p["message"] for p in problems[:5]))
    name = tool_name(service.get("name") or pipeline.get("name"))
    tool_dir = os.path.join(folder, name)
    os.makedirs(tool_dir, exist_ok=True)
    for fname, text in toolbox_files(pipeline, places).items():
        with open(os.path.join(tool_dir, fname), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    progress({"state": "running", "label": "Web ツールを 1 回実行（書き込みなし）"})
    os.environ[DRY_ENV] = "1"
    no_cache = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # no __pycache__ in the tool's folder (it is packed into the .sd)
    try:
        tb = arcpy.ImportToolbox(os.path.join(tool_dir, "MikageEtl.pyt"))
        run = getattr(tb, "Run") if hasattr(tb, "Run") else getattr(arcpy, "Run_mikageetl")
        result = run()
    finally:
        os.environ.pop(DRY_ENV, None)
        sys.dont_write_bytecode = no_cache
    progress({"state": "running", "label": "サービス定義のドラフトを作成"})
    sddraft = os.path.join(folder, name + ".sddraft")
    sd = os.path.join(folder, name + ".sd")
    messages = arcpy.CreateGPSDDraft(
        result, sddraft, name, server_type="MY_HOSTED_SERVICES", copy_data_to_server=False,
        folder_name=_text(service.get("folder")) or None, summary=_text(service.get("summary")) or None,
        tags=_text(service.get("tags")) or None, executionType="Synchronous" if service.get("sync") else "Asynchronous",
        resultMapServer=False, showMessages="Info", maximumRecords=1000,
        maxInstances=int(service.get("maxInstances") or 2), maxUsageTime=int(service.get("maxUsageTime") or 3600))
    errors = messages.get("errors") or {}
    warnings = messages.get("warnings") or {}
    copied = [f"{text}（{', '.join(str(x) for x in where)}）" for (text, code), where in warnings.items()
              if int(code) in COPY_CODES]
    if errors:
        raise EtlError("サービス定義の解析でエラー: " + " / ".join(f"{t}（{c}）" for (t, c) in errors))
    if copied:
        raise EtlError("サーバーに登録されていないデータがある（公開するとサーバーへコピーされる）。接続（.sde）とフォルダを"
                       "サーバーのデータストアに登録する: " + " / ".join(copied))
    if service.get("overwrite"):
        with open(sddraft, encoding="utf-8") as f:
            text = f.read()
        with open(sddraft, "w", encoding="utf-8") as f:
            f.write(mark_replacement(text))
    progress({"state": "running", "label": "サービス定義（.sd）を作成"})
    if os.path.exists(sd):
        os.remove(sd)
    arcpy.server.StageService(sddraft, sd)
    return {"sd": sd, "name": name, "warnings": [f"{t}（{c}）" for (t, c) in warnings]}


# --- command line (MIKAGE runs this with ArcGIS Pro's Python) ----------------------------------------------------------

def _emit(value: dict):
    sys.stdout.write(json.dumps({"progress": value}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 3 or argv[0] not in ("run", "describe", "stage"):
        sys.stderr.write("使い方: python spatial_etl.py run|describe|stage <request.json> <answer.json>\n")
        return 2
    command, req_path, out_path = argv
    with open(req_path, encoding="utf-8") as f:
        request = json.load(f)
    answer: dict
    try:
        import arcpy  # noqa: PLC0415 (only in ArcGIS Pro's Python)
        places = request.get("places") or {}
        if command == "run":
            if request.get("mode", "try") != "try":
                raise EtlError("MIKAGE から実行できるのは試し実行のみ（本番は公開した Web ツールで実行）")
            runner = Runner(arcpy, request["pipeline"], request.get("values"), "try", places,
                            int(request.get("limit") or TRY_LIMIT), request.get("workspace") or "memory", _emit,
                            result_folder=request.get("resultFolder"))
            answer = runner.run()
        elif command == "describe":
            answer = describe(arcpy, places, request)
        else:
            answer = stage(arcpy, request["pipeline"], places, request["folder"], request.get("service") or {}, _emit)
        answer.setdefault("ok", True)
    except Exception as e:  # noqa: BLE001 (everything goes back to MIKAGE as words)
        answer = {"ok": False, "error": str(e) or type(e).__name__, "kind": type(e).__name__}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(answer, f, ensure_ascii=False, default=str)
    return 0


if __name__ == "__main__":
    sys.exit(main())
