"""
「データ分析」 (tsudo, 2026-11-08): the Esri tables of the settings file and
the project's own layers and tables joined and summed up in SQL.

The tables a query names are read (Esri: `query` only, never written; a
project layer: its features) into an in-memory SQLite database of the
Python standard library, and the query runs there: anything SQLite does
(JOIN, GROUP BY, COUNT(DISTINCT …), CASE, window functions, WITH …) without
a new library. Only reading statements run (an authorizer refuses the rest:
no ATTACH, no PRAGMA, no writing).

- The Esri tables are named as the 「Esri 側のテーブル定義」 (docs/admin/esri-tables.md)
  (TBL_IMAGE_CATALOG, TBL_AI_RESULT …; a second entry of one kind
  TBL_AI_RESULT_2), the project's layers by their layer name made a name.
- Columns are the attribute names as they are; dates are text in the
  zone the person shows times in (時刻の表示: 日本時間・UTC,
  core/time_display.py) (`YYYY-MM-DD HH:MM:SS`, so `date(…)`,
  `strftime(…)` and comparisons with '2026-11-08' work); the shape is the
  column SHAPE (WKT in WGS 84), read only when the query names SHAPE.
- `:name` in the query is a value asked for when it runs (as text; columns
  have the type of their attribute, so `SCORE >= :min` compares numbers).
- 「かんたん集計」 (Builder) writes the SQL of a table, its joins (the key
  pairs suggested from the attributes' roles), a condition, the columns
  grouped by and the figures (件数, 異なる値の数, 合計, 平均, 最小, 最大).
- What the Esri server sends is narrowed for any query, never its result
  (core/analysis_plan.py, 2026-11-17): the columns it reads, its
  conditions and join keys; answers are kept a few minutes
  (core/analysis_cache.py).

An analysis (its name, SQL, the builder's choices, the values of the
parameters and the conditions each table is read with) is kept in the QGIS
project, not in the settings file (tsudo: shared analyses are not wanted
yet).
"""
from __future__ import annotations

import csv
import io
import math
import re
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable, Iterable, Optional, Sequence

from . import classification, time_display
from .errors import Coded
from .util import formula_safe

#: The most rows read from one table (more is an error: narrow it with its condition).
DEFAULT_TABLE_LIMIT = 100_000
#: The most rows a query returns (the rest are left out, and the result says so).
RESULT_LIMIT = 200_000
#: The column holding the shape (WKT, WGS 84).
SHAPE = "SHAPE"
#: The key in the project where the analyses are kept.
PROJECT_SCOPE, PROJECT_KEY = "mikage", "analyses"

#: Each kind of Esri table: its SQL name (docs/admin/esri-tables.md 「Esri 側のテーブル定義」) and what it is.
KINDS: dict[str, tuple[str, str]] = {
    "catalog": ("TBL_IMAGE_CATALOG", "画像カタログ"),
    "satellite": ("TBL_SATELLITE", "衛星カタログ"),
    "sensor": ("TBL_SENSOR_MODE", "センサーモード"),
    "satelliteMode": ("TBL_SATELLITE_MODE_LINK", "衛星とモードの紐付け"),
    "groundStation": ("TBL_GROUND_STATION", "地上局"),
    "stationLink": ("TBL_GROUND_STATION_LINK", "地上局の紐付け"),
    "processStep": ("TBL_PROCESS_STEP", "処理の工程"),
    "alias": ("TBL_SATELLITE_ALIAS", "衛星名の対応表"),
    "request": ("TBL_IMAGING_REQUEST", "撮像依頼台帳"),
    "requestHistory": ("TBL_REQUEST_HISTORY", "撮像依頼の出力履歴"),
    "observation": ("TBL_OBSERVATION", "観測記録"),
    "obsPart": ("TBL_OBS_PART", "観測記録の可動部"),
    "area": ("TBL_OBSERVATION_AREA", "不可範囲・誤検出"),
    "taxonomy": ("TBL_TAXONOMY", "分類体系"),
    "alertRule": ("TBL_ALERT_RULE", "通報の条件"),
    "geofence": ("TBL_ALERT_GEOFENCE", "ジオフェンス"),
    "namedArea": ("TBL_NAMED_AREA", "地名のポリゴン"),
    "alertLog": ("TBL_ALERT_LOG", "通報記録"),
    "assignment": ("TBL_ASSIGNMENT", "分担"),
    "handover": ("TBL_HANDOVER_MEMO", "引き継ぎメモ"),
    "event": ("TBL_EVENT", "イベント"),
    "eventLink": ("TBL_EVENT_LINK", "イベントの紐付け"),
    "aiResult": ("TBL_AI_RESULT", "外部 AI の結果"),
    "detection": ("TBL_DETECTION", "検出結果の転記先"),
    "areaCategory": ("TBL_AREA_CATEGORY", "地域のカテゴリー"),
    "building": ("TBL_BUILDING", "建物台帳"),
    "buildingChange": ("TBL_BUILDING_CHANGE", "建物の変更記録"),
}

#: In RELATIONS, a table's object id (OBJECTID) rather than a role.
OBJECT_ID = "@objectId"
#: Keys that join two kinds of table: (kind, role) = (kind, role), as the plugin writes them (or, for the named
#: area of a record, as an attribute rule of the enterprise geodatabase does: the area's OBJECTID, 2026-11-17).
RELATIONS: list[tuple[tuple[str, str], tuple[str, str]]] = [
    (("aiResult", "imageId"), ("catalog", "id")),
    (("observation", "imageId"), ("catalog", "id")),
    (("assignment", "imageId"), ("catalog", "id")),
    (("requestHistory", "imageId"), ("catalog", "id")),
    (("aiResult", "imageId"), ("observation", "imageId")),
    (("aiResult", "imageId"), ("assignment", "imageId")),
    (("observation", "imageId"), ("assignment", "imageId")),
    (("alertLog", "obsId"), ("observation", "id")),
    # 可動部 (core/obs/parts.py, 2026-12-01): a record's parts, one row a part (left when the record is deleted).
    (("obsPart", "recordId"), ("observation", "id")),
    (("eventLink", "event"), ("event", "id")),
    (("eventLink", "item"), ("catalog", "id")),
    (("eventLink", "item"), ("observation", "id")),
    (("eventLink", "item"), ("request", "id")),
    (("eventLink", "item"), ("building", "id")),
    (("buildingChange", "building"), ("building", "id")),
    (("observation", "buildingId"), ("building", "id")),
    # 分類 ID (core/obs/class_ids.py, 2026-12-01): a record's (and an area's) class, whatever it is called now.
    (("observation", "classId"), ("taxonomy", "id")),
    (("area", "classId"), ("taxonomy", "id")),
    (("building", "category"), ("areaCategory", "id")),
    (("requestHistory", "requestId"), ("request", "id")),
    (("requestHistory", "satellite"), ("satellite", "name")),
    # 衛星とモードの紐付け (core/plan/modes.py, 2026-12-25): the modes a satellite has, by the two's IDs.
    (("satelliteMode", "satellite"), ("satellite", "satId")),
    (("satelliteMode", "mode"), ("sensor", "modeId")),
    # 地上局と処理の工程 (core/plan/stations.py, 2026-12-25): the satellites that can use a station, a step's satellite and station.
    (("stationLink", "station"), ("groundStation", "id")),
    (("stationLink", "satellite"), ("satellite", "satId")),
    (("processStep", "satellite"), ("satellite", "satId")),
    (("processStep", "station"), ("groundStation", "id")),
    (("observation", "namedAreaObjectId"), ("namedArea", OBJECT_ID)),
]

#: The figures of 「かんたん集計」: key → (label, SQL with {c} for the column).
AGGREGATES: dict[str, tuple[str, str]] = {
    "count": ("件数", "COUNT(*)"),
    "countDistinct": ("異なる値の数", "COUNT(DISTINCT {c})"),
    "sum": ("合計", "SUM({c})"),
    "avg": ("平均", "AVG({c})"),
    "min": ("最小", "MIN({c})"),
    "max": ("最大", "MAX({c})"),
}
JOIN_TYPES = {"inner": ("一致する行のみ（内部結合）", "JOIN"), "left": ("一致しない行も残す（左外部結合）", "LEFT JOIN")}

_ID_COLUMNS = {"objectid", "fid", "gid", "oid", "globalid", "shape", "shape_length", "shape_area", "shape__length", "shape__area"}


class AnalysisError(Coded):
    """A query that cannot run, or a table that cannot be read (the reason in Japanese)."""


# ---- tables -------------------------------------------------------------------------------------

@dataclass
class Column:
    name: str
    #: SQLite type: INTEGER, REAL or TEXT (dates are TEXT).
    type: str = "TEXT"
    #: The attribute's role in the plugin (imageId, kind …), when it has one.
    role: str = ""
    alias: str = ""
    #: The table's object id (esriFieldTypeOID).
    oid: bool = False


@dataclass
class Table:
    """A table a query can name."""
    name: str
    title: str
    #: "esri" (a table of the settings file) or "layer" (a layer or table of the project).
    source: str
    kind: str = ""
    url: str = ""
    #: The settings file's own condition (always added to the one of the analysis).
    where: Optional[str] = None
    #: Attribute names by role.
    roles: dict[str, str] = field(default_factory=dict)
    #: How an image catalog says its images' 機密区分 (`imageCatalogs[].securityLevel`).
    level_words: classification.Words = classification.AS_WRITTEN
    #: The project layer's id.
    layer_id: str = ""
    #: Whether it has shapes (None: not known until read).
    spatial: Optional[bool] = None
    #: Its columns, once known (read, or from the layer).
    columns: list[Column] = field(default_factory=list)

    def role_of(self, column: str) -> str:
        for role, name in self.roles.items():
            if isinstance(name, str) and name.lower() == column.lower():
                return role
        return ""


def _web(url: Any) -> bool:
    return isinstance(url, str) and url.lower().startswith(("http://", "https://"))


def _roles(fields: Any) -> dict[str, str]:
    if not isinstance(fields, dict):
        return {}
    return {k: v for k, v in fields.items() if isinstance(v, str) and v}


def esri_tables(config: Any) -> list[Table]:
    """Every Esri table and layer of the settings file, in the order of docs/admin/esri-tables.md, by their SQL names."""
    found: list[tuple[str, str, Any, dict[str, str]]] = []

    def add(kind: str, label: str, entry: Any, fields: Any = None) -> None:
        if entry is None or not _web(getattr(entry, "url", None)):
            return
        found.append((kind, label or "", entry, _roles(fields if fields is not None else getattr(entry, "fields", None))))

    c = config
    for x in getattr(c, "image_catalogs", []) or []:
        add("catalog", x.label, x)
    for x in getattr(c, "satellite_catalogs", []) or []:
        add("satellite", x.label, x)
    for x in getattr(c, "sensor_catalogs", []) or []:
        add("sensor", x.label, x)
    add("satelliteMode", "", getattr(c, "satellite_modes", None))
    stations = getattr(c, "ground_stations", None)
    if stations is not None:
        add("groundStation", "", stations.table)
        add("stationLink", "", stations.links)
        add("processStep", "", stations.steps)
    for x in getattr(c, "satellite_aliases", []) or []:
        add("alias", x.label, x)
    for x in getattr(c, "request_stores", []) or []:
        add("request", x.label, x)
        if _web(x.history):
            found.append(("requestHistory", x.label, _Url(x.history), _roles(x.history_fields)))
    for x in getattr(c, "observation_stores", []) or []:
        add("observation", x.label, x)
        add("obsPart", x.label, getattr(x, "parts", None))
        add("area", x.label, x.areas)
        add("taxonomy", x.label, x.taxonomy_table)
    alerts = getattr(c, "alert_reports", None)
    if alerts is not None:
        add("alertRule", "", alerts.rules)
        add("geofence", "", alerts.geofences)
        add("namedArea", "", alerts.named_areas)
        add("alertLog", "", alerts.table)
    add("assignment", "", getattr(c, "assignments", None))
    handover = getattr(c, "handover", None)
    add("handover", "", getattr(handover, "table", None))
    events = getattr(c, "events", None)
    if events is not None:
        add("event", "", events.layer)
        add("eventLink", "", events.links)
    for x in getattr(c, "ai_result_sources", []) or []:
        if not getattr(x, "local", False):
            add("aiResult", x.label, x)
    for x in getattr(c, "detection_outputs", []) or []:
        add("detection", x.label, x)
    named = getattr(c, "named_areas", None)
    add("areaCategory", "", getattr(named, "categories", None))
    buildings = getattr(c, "buildings", None)
    if buildings is not None:
        add("building", "", buildings.ledger)
        changes = buildings.changes
        if changes is not None:
            # When a change was made and by whom: the edit tracking's (a change row is only ever added).
            tracking = getattr(getattr(c, "edit_tracking", None), "fields", None) or {}
            at, by = tracking.get("createdAt", "CREATED_DATE"), tracking.get("createdBy", "CREATED_USER")
            add("buildingChange", "", changes, {**changes.fields, **({"at": at} if at else {}), **({"by": by} if by else {})})

    out: list[Table] = []
    taken: set[str] = set()
    for kind, label, entry, roles in found:
        base, what = KINDS[kind]
        name = unique_name(base, taken)
        title = f"{what}（{label}）" if label and label != what else what
        words = getattr(entry, "words", None) or classification.AS_WRITTEN
        out.append(Table(name=name, title=title, source="esri", kind=kind, url=entry.url,
                         where=getattr(entry, "where", None) or None, roles=classification.analysis_roles(roles, words), level_words=words))
    return out


@dataclass
class _Url:
    url: str


def unique_name(base: str, taken: set[str]) -> str:
    """`base`, or `base_2`, `base_3` … the first not taken (case does not matter); the name is added to `taken`."""
    name, n = base, 1
    while name.lower() in taken:
        n += 1
        name = f"{base}_{n}"
    taken.add(name.lower())
    return name


def table_name(text: str) -> str:
    """A layer's name made a SQL name: letters (any script), digits and _ (a digit first: _ before it)."""
    name = re.sub(r"\W+", "_", text or "").strip("_") or "LAYER"
    return "_" + name if name[0].isdigit() else name


def esri_columns(table: Table, fields: Iterable[dict]) -> list[Column]:
    """
    A table's columns of its layer's fields (those SQLite can hold: no shape, blob, raster), then those made of its rows
    that the layer lacks (what a catalog's 対比表 says of its images, classification.row_says).
    """
    out = [Column(f["name"], esri_type(f.get("type", "")), table.role_of(f["name"]), str(f.get("alias") or ""),
                   str(f.get("type", "")).lower() == "esrifieldtypeoid")
            for f in fields if str(f.get("type", "")).lower() not in ("esrifieldtypegeometry", "esrifieldtypeblob", "esrifieldtyperaster")]
    said, there = classification.row_says(table.roles, table.level_words), {c.name.lower() for c in out}
    if said is not None and table.level_words.rules:
        out += [Column(name, "TEXT", table.role_of(name), {"level": "機密区分", "category": "情報の種類"}[part])
                for name, part in said.columns.items() if name.lower() not in there]
    return out


def esri_type(field_type: str) -> str:
    t = (field_type or "").lower()
    if t in ("esrifieldtypeoid", "esrifieldtypeinteger", "esrifieldtypesmallinteger", "esrifieldtypebiginteger"):
        return "INTEGER"
    if t in ("esrifieldtypedouble", "esrifieldtypesingle"):
        return "REAL"
    return "TEXT"


# ---- reading the SQL ----------------------------------------------------------------------------

_STRING_OR_COMMENT = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?(?:\*/|$)", re.DOTALL)
_WORD = re.compile(r'"((?:[^"]|"")+)"|\[([^\]]+)\]|`([^`]+)`|([^\W\d]\w*)')
_PARAMETER = re.compile(r"(?<![\w:]):([^\W\d]\w*)")


def _code(sql: str) -> str:
    """The SQL without its string literals and comments (each left as a space)."""
    return _STRING_OR_COMMENT.sub(" ", sql or "")


def words(sql: str) -> list[str]:
    """The names in the SQL (quoted ones unquoted), outside strings and comments."""
    out = []
    for m in _WORD.finditer(_code(sql)):
        q = m.group(1)
        out.append(q.replace('""', '"') if q is not None else (m.group(2) or m.group(3) or m.group(4)))
    return out


def referenced(sql: str, names: Iterable[str]) -> list[str]:
    """The tables of `names` the SQL names (in the order of `names`; case does not matter)."""
    used = {w.lower() for w in words(sql)}
    return [n for n in names if n.lower() in used]


def wants_shape(sql: str) -> bool:
    return any(w.upper() == SHAPE for w in words(sql))


def parameters(sql: str) -> list[str]:
    """The `:name` values the SQL asks for, in order, once each."""
    return list(dict.fromkeys(m.group(1) for m in _PARAMETER.finditer(_code(sql))))


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def fold(name: str) -> str:
    """A name as SQLite matches it (a–z without case, other letters as they are)."""
    return (name or "").translate(_ASCII_LOWER)


def quote_name(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ---- values -------------------------------------------------------------------------------------

def local_time(ms: Any) -> Optional[str]:
    """
    An Esri date (ms since 1970, UTC) as text in the zone the person shows times in (時刻の表示: 日本時間・UTC,
    core/time_display.py; no mark: a value to compare); None for none.
    """
    if ms is None or isinstance(ms, bool):
        return None
    try:
        text = time_display.value_text(float(ms))
    except (TypeError, ValueError):
        return str(ms)
    return text if text is not None else str(ms)


def plain(value: Any) -> Any:
    """A value as SQLite keeps it: None, int, float or text (a date as text, a boolean as 0/1)."""
    if value is None or isinstance(value, (int, float, str)) and not isinstance(value, bool):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    return str(value)


def _ring_area(ring: Sequence[Sequence[float]]) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:])) / 2


def _coords(points: Sequence[Sequence[float]]) -> str:
    return ", ".join(f"{p[0]!r} {p[1]!r}" for p in points)


def esri_wkt(geometry: Any) -> Optional[str]:
    """An Esri JSON geometry as WKT (points, multipoints, lines, polygons: Esri's clockwise rings outer, the others holes)."""
    if not isinstance(geometry, dict):
        return None
    try:
        if "x" in geometry and "y" in geometry:
            if geometry["x"] is None or geometry["y"] is None or (isinstance(geometry["x"], float) and math.isnan(geometry["x"])):
                return None
            return f"POINT ({float(geometry['x'])!r} {float(geometry['y'])!r})"
        if geometry.get("points"):
            return "MULTIPOINT (" + ", ".join(f"({float(p[0])!r} {float(p[1])!r})" for p in geometry["points"]) + ")"
        if geometry.get("paths"):
            paths = [p for p in geometry["paths"] if len(p) >= 2]
            if len(paths) == 1:
                return f"LINESTRING ({_coords(paths[0])})"
            return "MULTILINESTRING (" + ", ".join(f"({_coords(p)})" for p in paths) + ")" if paths else None
        if geometry.get("rings"):
            polygons: list[list] = []
            for ring in geometry["rings"]:
                if len(ring) < 4:
                    continue
                # Esri: outer rings clockwise (negative area here), holes counter-clockwise.
                if _ring_area(ring) <= 0 or not polygons:
                    polygons.append([ring])
                else:
                    polygons[-1].append(ring)
            if not polygons:
                return None
            parts = ["(" + ", ".join(f"({_coords(r)})" for r in rings) + ")" for rings in polygons]
            return f"POLYGON {parts[0]}" if len(parts) == 1 else "MULTIPOLYGON (" + ", ".join(parts) + ")"
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return None


# ---- the database -------------------------------------------------------------------------------

@dataclass
class Result:
    columns: list[str]
    rows: list[tuple]
    #: Rows left out past RESULT_LIMIT.
    cut: bool = False
    seconds: float = 0.0


_ALLOWED = {getattr(sqlite3, n) for n in ("SQLITE_SELECT", "SQLITE_READ", "SQLITE_FUNCTION", "SQLITE_RECURSIVE") if hasattr(sqlite3, n)}
#: Functions a query may not call even though they only read (security audit 2026-11-08):
#: fts3_tokenizer hands out and takes pointers into the process' memory, the rest reach
#: files or extensions when the SQLite of the computer has them.
DENIED_FUNCTIONS = frozenset({
    "fts3_tokenizer", "load_extension", "readfile", "writefile", "edit", "fsdir", "zipfile", "sqlar_compress", "sqlar_uncompress",
    "sqlite_dbpage", "sqlite_dbdata", "sqlite_dbptr", "shell_add_schema", "shell_module_schema", "shell_escape_crnl",
})
#: The longest text or blob a query can make (randomblob, printf, group_concat …): 100 MB, not the default 1 GB.
LENGTH_LIMIT = 100_000_000


def _reading_only(action: int, arg1: Any = None, arg2: Any = None, *_args) -> int:
    if action not in _ALLOWED:
        return sqlite3.SQLITE_DENY
    if action == getattr(sqlite3, "SQLITE_FUNCTION", -1) and isinstance(arg2, str) and arg2.lower() in DENIED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _limit(conn: sqlite3.Connection, name: str, value: int) -> None:
    """A run-time limit of the connection (Python 3.11 and later; older ones keep SQLite's own)."""
    if hasattr(conn, "setlimit") and hasattr(sqlite3, name):
        conn.setlimit(getattr(sqlite3, name), value)


class Database:
    """The tables read, in memory, and the query run on them."""

    def __init__(self):
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        # Belt and braces with the authorizer: no other database can be attached, and no huge values.
        _limit(self.conn, "SQLITE_LIMIT_ATTACHED", 0)
        _limit(self.conn, "SQLITE_LIMIT_LENGTH", LENGTH_LIMIT)
        self.tables: dict[str, list[Column]] = {}

    def close(self) -> None:
        self.conn.close()

    def add(self, name: str, columns: Sequence[Column], rows: Iterable[Sequence[Any]]) -> int:
        """Makes table `name` of `columns` with `rows` (values in the columns' order); how many rows."""
        if not columns:
            raise AnalysisError(f"{name} に列なし")
        seen: set[str] = set()
        for c in columns:
            if c.name.lower() in seen:
                raise AnalysisError(f"{name} に同じ名前の列が 2 つ（{c.name}）")
            seen.add(c.name.lower())
        spec = ", ".join(f"{quote_name(c.name)} {c.type}" for c in columns)
        self.conn.execute(f"DROP TABLE IF EXISTS {quote_name(name)}")
        self.conn.execute(f"CREATE TABLE {quote_name(name)} ({spec})")
        marks = ", ".join("?" for _ in columns)
        cur = self.conn.executemany(f"INSERT INTO {quote_name(name)} VALUES ({marks})", (tuple(plain(v) for v in r) for r in rows))
        self.tables[name] = list(columns)
        return cur.rowcount if cur.rowcount >= 0 else 0

    def run(self, sql: str, values: Optional[dict[str, Any]] = None, cancelled: Optional[Callable[[], bool]] = None,
            limit: int = RESULT_LIMIT) -> Result:
        """Runs one reading statement (anything else is refused); its columns and rows."""
        text = (sql or "").strip().rstrip(";").strip()
        if not text:
            raise AnalysisError("SQL が空")
        names = parameters(text)
        given = {n: (values or {}).get(n) for n in names}
        missing = [n for n, v in given.items() if v is None]
        if missing:
            raise AnalysisError("値が未入力: " + "、".join(":" + n for n in missing))
        start = time.monotonic()
        self.conn.set_authorizer(_reading_only)
        if cancelled is not None:
            self.conn.set_progress_handler(lambda: 1 if cancelled() else 0, 10_000)
        try:
            cur = self.conn.execute(text, given)
            if cur.description is None:
                raise AnalysisError("結果を返す SELECT 文（または WITH …）で記述")
            columns = [d[0] for d in cur.description]
            rows = cur.fetchmany(limit + 1)
        except sqlite3.Warning as error:
            raise AnalysisError(_sql_message(error)) from None
        except sqlite3.DatabaseError as error:
            if cancelled is not None and cancelled():
                raise AnalysisError("取消") from None
            raise AnalysisError(_sql_message(error)) from None
        finally:
            self.conn.set_authorizer(None)
            self.conn.set_progress_handler(None, 0)
        return Result(columns, rows[:limit], len(rows) > limit, time.monotonic() - start)


def _sql_message(error: Exception) -> str:
    text = str(error)
    if "not authorized" in text:
        return "読み取り（SELECT）以外の文は実行不可"
    if "one statement at a time" in text:
        return "一度に実行可能な文は 1 つ"
    if text.startswith("no such table:"):
        return "該当する表なし: " + text.split(":", 1)[1].strip() + "（左の一覧の名前で記述）"
    if text.startswith("no such column:"):
        return "該当する列なし: " + text.split(":", 1)[1].strip()
    return "SQL のエラー: " + text


# ---- reading an Esri table ----------------------------------------------------------------------

def read_esri(client: Any, table: Table, where: str = "", shape: bool = False, limit: int = DEFAULT_TABLE_LIMIT,
              token: Optional[str] = None, cancelled: Optional[Callable[[], bool]] = None, pushed: Sequence[str] = (),
              key: Optional[tuple[Callable[[Sequence[str]], str], Sequence[str]]] = None, notes: Optional[list[str]] = None,
              fields: Optional[set[str]] = None, cache_minutes: float = 0) -> tuple[list[Column], list[list[Any]]]:
    """
    The columns and rows of an Esri table (the settings file's condition and
    `where` both apply). What core/analysis_plan.py lets the server leave
    out: `pushed` (Esri WHERE texts), `key` (values as Esri literals, and the
    condition some of them make: only those rows) and `fields` (the columns read, as `fold`
    writes them; the object id always; None for all). When the server refuses them, the
    table is read without them ("fallback" in `notes`). Answers within
    `cache_minutes` come from core/analysis_cache.py ("cache:<seconds>" in
    `notes`, "read" for one asked of the server).
    """
    from .esri import EsriError, InvalidTokenError, TooManyError, UnreachableError, own_condition
    clauses = [f"({table.where})"] if table.where and table.where.strip() else []
    if where and where.strip():
        try:
            # In parentheses that it cannot close: the settings file's `where` always applies.
            clauses.append(own_condition(where))
        except EsriError as error:
            raise AnalysisError(f"{table.name} の読み込み条件: {error}") from None
    notes = notes if notes is not None else []
    try:
        # Asked again (one of the last minute taken): when its data last changed says whether what is kept is still so.
        info = client.layer(table.url, token, refresh=True)
        layer_fields = [f for f in info.raw.get("fields") or [] if isinstance(f, dict) and isinstance(f.get("name"), str)]
        geometry = bool(info.geometry_type) and shape
        full = esri_columns(table, layer_fields)
        drawn = geometry and not any(c.name.upper() == SHAPE for c in full)
        if drawn:
            full.append(Column(SHAPE, "TEXT", "", "形状（WKT）"))
        columns = full if fields is None else [c for c in full if fold(c.name) in fields or c.oid]
        said = classification.row_says(table.roles, table.level_words)
        out = None
        if len(columns) < len(full):
            out = [c.name for c in columns if c.name in info.field_types]
            if said is not None and any(c.name in said.columns for c in columns):
                out += [n for n in said.reads if n in info.field_types and n not in out]
            if info.object_id_field not in out and info.object_id_field in info.field_types:
                out.append(info.object_id_field)
        try:
            features = _esri_features(client, table, info, clauses + [f"({p})" for p in pushed], key, token,
                                      drawn and any(c.name == SHAPE for c in columns), limit, cancelled, out, cache_minutes, notes)
        except (TooManyError, UnreachableError, InvalidTokenError):
            raise
        except EsriError:
            if not (pushed or key or len(columns) < len(full)) or (cancelled is not None and cancelled()):
                raise
            columns = full
            features = _esri_features(client, table, info, clauses, None, token, drawn, limit, cancelled, None, cache_minutes, notes)
            notes.append("fallback")
    except TooManyError as error:
        raise AnalysisError(f"{table.name}: {error.message}", code=error.code) from None
    except EsriError as error:
        raise AnalysisError(f"{table.name} の取得に失敗: {error.message}", code=error.code, detail=error.detail) from None
    table.spatial = bool(info.geometry_type)
    dates = {f["name"] for f in layer_fields if str(f.get("type", "")).lower() == "esrifieldtypedate"}
    said = said if said is not None and any(c.name in said.columns for c in columns) else None
    rows = []
    for f in features:
        a = f.get("attributes") or {}
        a = {**a, **said.of(a.get)} if said is not None else a
        row = []
        for c in columns:
            if c.name == SHAPE and drawn:
                row.append(esri_wkt(f.get("geometry")))
            elif c.name in dates:
                row.append(local_time(a.get(c.name)))
            else:
                row.append(a.get(c.name))
        rows.append(row)
    table.columns = full
    return columns, rows


def _esri_features(client: Any, table: Table, info: Any, clauses: Sequence[str], key: Optional[tuple[Callable[[Sequence[str]], str], Sequence[str]]],
                   token: Optional[str], geometry: bool, limit: int, cancelled: Optional[Callable[[], bool]],
                   names: Optional[Sequence[str]] = None, cache_minutes: float = 0,
                   notes: Optional[list[str]] = None) -> list[dict[str, Any]]:
    """The features of the clauses (and of each chunk of the key's values), the attributes `names` only (None: all)."""
    from .esri import EsriError, TooManyError
    from . import analysis_cache
    wanted = frozenset(n.lower() for n in names) if names is not None else None
    stamp = analysis_cache.stamp_of(info.raw)

    def query(where: str) -> list[dict[str, Any]]:
        got = analysis_cache.features(table.url, where, token, wanted, geometry, stamp, cache_minutes)
        if got is not None:
            if len(got[0]) > limit:
                raise TooManyError(f"件数が上限（{limit:,} 件）を超えたため読み込みを中止（条件で絞るか、古い行を整理）")
            if notes is not None:
                notes.append(f"cache:{got[1]:.0f}")
            return got[0]
        since = analysis_cache.mark(table.url)
        found = client.query_all(table.url, where, token, out_fields=",".join(names) if names is not None else "*",
                                 geometry=geometry, limit=limit, cancelled=cancelled)
        analysis_cache.keep_features(table.url, where, token, wanted, geometry, stamp, found, cache_minutes, since=since)
        if notes is not None:
            notes.append("read")
        return found

    if key is None:
        return query(" AND ".join(clauses) or "1=1")
    from .analysis_plan import CHUNK
    among, values = key
    out: dict[Any, dict[str, Any]] = {}
    oid = info.object_id_field
    for start in range(0, len(values), CHUNK):
        if cancelled and cancelled():
            raise EsriError("取消")
        for i, f in enumerate(query(" AND ".join([*clauses, among(values[start:start + CHUNK])]))):
            a = f.get("attributes") or {}
            # A value of two requests may match the same row (a server that compares text in any case).
            out[a[oid] if a.get(oid) is not None else ("row", start, i)] = f
        if len(out) > limit:
            raise TooManyError(f"件数が上限（{limit:,} 件）を超えたため読み込みを中止（条件で絞るか、古い行を整理）")
    found = list(out.values())
    # In object id order, as a whole table is read (the order of a query without ORDER BY stays the same).
    ids = [(f.get("attributes") or {}).get(oid) for f in found]
    if all(isinstance(i, (int, float)) and not isinstance(i, bool) for i in ids):
        found = [f for _i, f in sorted(zip(ids, found), key=lambda x: x[0])]
    return found


# ---- join keys ----------------------------------------------------------------------------------

def _key_of(table: Table, role: str) -> Optional[str]:
    """
    The column of a table a relation names: its role's attribute, or its
    object id (`OBJECT_ID`: OBJECTID until the columns are read). None
    when it has neither, or the columns read lack it.
    """
    known = {c.name.lower() for c in table.columns}
    if role == OBJECT_ID:
        oid = next((c.name for c in table.columns if c.oid), None)
        return oid or (None if known else "OBJECTID")
    name = table.roles.get(role)
    return name if name and (not known or name.lower() in known) else None


def suggest_join(left: Table, right: Table) -> Optional[tuple[str, str]]:
    """The columns that join `left` to `right`: a relation of their roles, else the same attribute name (not ids)."""
    for (ka, ra), (kb, rb) in RELATIONS:
        for (k1, r1), (k2, r2) in (((ka, ra), (kb, rb)), ((kb, rb), (ka, ra))):
            if left.kind == k1 and right.kind == k2:
                a, b = _key_of(left, r1), _key_of(right, r2)
                if a and b:
                    return a, b
    lefts = {c.name.lower(): c.name for c in left.columns}
    for c in right.columns:
        if c.name.lower() in lefts and c.name.lower() not in _ID_COLUMNS:
            return lefts[c.name.lower()], c.name
    for role, name in left.roles.items():
        if role in right.roles and role not in ("note", "id"):
            return name, right.roles[role]
    return None


# ---- 「かんたん集計」 -----------------------------------------------------------------------------

@dataclass
class Join:
    table: str
    left: str
    right: str
    #: "inner" or "left".
    type: str = "inner"
    #: The table (alias) the left column is of; "" for the base table.
    of: str = ""


@dataclass
class Figure:
    #: A key of AGGREGATES.
    function: str = "count"
    #: "alias.column" ("" for 件数).
    column: str = ""
    name: str = ""


@dataclass
class Builder:
    table: str = ""
    joins: list[Join] = field(default_factory=list)
    where: str = ""
    #: "alias.column" grouped by.
    group: list[str] = field(default_factory=list)
    figures: list[Figure] = field(default_factory=list)
    #: Largest first by the first figure.
    descending: bool = True
    limit: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "table": self.table, "where": self.where, "group": list(self.group), "descending": self.descending, "limit": self.limit,
            "joins": [{"table": j.table, "left": j.left, "right": j.right, "type": j.type, "of": j.of} for j in self.joins],
            "figures": [{"function": f.function, "column": f.column, "name": f.name} for f in self.figures],
        }

    @staticmethod
    def from_json(value: Any) -> "Builder":
        if not isinstance(value, dict):
            return Builder()
        joins = [Join(str(j.get("table") or ""), str(j.get("left") or ""), str(j.get("right") or ""),
                      "left" if j.get("type") == "left" else "inner", str(j.get("of") or ""))
                 for j in value.get("joins") or [] if isinstance(j, dict)]
        figures = [Figure(f.get("function") if f.get("function") in AGGREGATES else "count", str(f.get("column") or ""), str(f.get("name") or ""))
                   for f in value.get("figures") or [] if isinstance(f, dict)]
        limit = value.get("limit")
        return Builder(str(value.get("table") or ""), joins, str(value.get("where") or ""),
                       [str(g) for g in value.get("group") or [] if isinstance(g, str)], figures,
                       bool(value.get("descending", True)), int(limit) if isinstance(limit, int) and limit > 0 else 0)


def aliases(builder: Builder) -> list[tuple[str, str]]:
    """(alias, table) of the base table (t0) and each join (t1, t2 …)."""
    return [("t0", builder.table)] + [(f"t{i + 1}", j.table) for i, j in enumerate(builder.joins)]


_ALIAS = re.compile(r"t\d{1,3}")


def _alias(alias: str) -> str:
    """A table's alias of 「かんたん集計」 (t0, t1 …); anything else (a project file's text) is refused."""
    if not _ALIAS.fullmatch(alias or ""):
        raise AnalysisError(f"表の別名が t0, t1 … 以外: {alias}")
    return alias


def _column(ref: str) -> str:
    alias, _, name = ref.partition(".")
    return f"{_alias(alias)}.{quote_name(name)}" if name else quote_name(alias)


def figure_name(f: Figure) -> str:
    if f.name:
        return f.name
    label = AGGREGATES[f.function][0]
    return label if f.function == "count" or not f.column else f"{f.column.partition('.')[2] or f.column}の{label}"


def build_sql(builder: Builder) -> str:
    """The SQL of 「かんたん集計」."""
    if not builder.table:
        raise AnalysisError("基にする表を選択")
    lines = []
    group = [g for g in builder.group if g]
    figures = list(builder.figures)
    picked, names = [], []
    for g in group:
        name = g.partition(".")[2] or g
        if name in names:
            # The same attribute of two tables (t0.ID, t1.ID): the second by its table.
            name = g.replace(".", "_")
        names.append(name)
        picked.append(f"{_column(g)} AS {quote_name(name)}")
    for f in figures:
        if f.function != "count" and not f.column:
            raise AnalysisError(f"「{AGGREGATES[f.function][0]}」の列を選択")
        name = figure_name(f)
        while name in names:
            name += "_"
        names.append(name)
        picked.append(AGGREGATES[f.function][1].format(c=_column(f.column)) + f" AS {quote_name(name)}")
    if not picked:
        picked = ["t0.*"]
    lines.append("SELECT " + ",\n       ".join(picked))
    lines.append(f"FROM {quote_name(builder.table)} AS t0")
    for i, j in enumerate(builder.joins):
        if not (j.table and j.left and j.right):
            raise AnalysisError(f"結合 {i + 1} の表と列を選択")
        alias = f"t{i + 1}"
        left = _alias(j.of or "t0")
        lines.append(f"{JOIN_TYPES[j.type][1]} {quote_name(j.table)} AS {alias} ON {left}.{quote_name(j.left)} = {alias}.{quote_name(j.right)}")
    if builder.where.strip():
        lines.append(f"WHERE {builder.where.strip()}")
    if group and figures:
        lines.append("GROUP BY " + ", ".join(_column(g) for g in group))
    if figures:
        lines.append(f"ORDER BY {quote_name(names[len(group)])} {'DESC' if builder.descending else 'ASC'}")
    elif group:
        lines.append("ORDER BY " + ", ".join(_column(g) for g in group))
    if builder.limit:
        lines.append(f"LIMIT {int(builder.limit)}")
    return "\n".join(lines)


# ---- an analysis, as kept in the project --------------------------------------------------------

@dataclass
class Analysis:
    name: str
    sql: str = ""
    builder: Builder = field(default_factory=Builder)
    #: The values of `:name` last given.
    values: dict[str, str] = field(default_factory=dict)
    #: The condition each table is read with (Esri: its `where`; a project layer: a QGIS expression).
    conditions: dict[str, str] = field(default_factory=dict)
    #: "builder" or "sql": the page shown.
    mode: str = "builder"

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "sql": self.sql, "builder": self.builder.to_json(), "values": dict(self.values),
                "conditions": {k: v for k, v in self.conditions.items() if v}, "mode": self.mode}

    @staticmethod
    def from_json(value: Any) -> Optional["Analysis"]:
        if not isinstance(value, dict) or not isinstance(value.get("name"), str) or not value["name"].strip():
            return None

        def texts(v: Any) -> dict[str, str]:
            return {str(k): str(x) for k, x in v.items() if x is not None} if isinstance(v, dict) else {}

        return Analysis(value["name"].strip(), str(value.get("sql") or ""), Builder.from_json(value.get("builder")),
                        texts(value.get("values")), texts(value.get("conditions")), "sql" if value.get("mode") == "sql" else "builder")


def analyses_of(text: str) -> list[Analysis]:
    """The analyses kept in the project (JSON); none for anything else."""
    import json
    try:
        value = json.loads(text) if text else []
    except ValueError:
        return []
    out = [a for a in (Analysis.from_json(v) for v in value) if a] if isinstance(value, list) else []
    return list({a.name: a for a in out}.values())


def analyses_text(analyses: Sequence[Analysis]) -> str:
    import json
    return json.dumps([a.to_json() for a in analyses], ensure_ascii=False)


def examples(tables: Sequence[Table]) -> list[Analysis]:
    """Ready-made analyses for the tables of the settings file (offered as 「例」, not kept until saved)."""
    out: list[Analysis] = []
    by_kind: dict[str, list[Table]] = {}
    for t in tables:
        if t.source == "esri":
            by_kind.setdefault(t.kind, []).append(t)
    catalog = (by_kind.get("catalog") or [None])[0]
    for t in by_kind.get("aiResult", []):
        image, cls, model = t.roles.get("imageId"), t.roles.get("class"), t.roles.get("model")
        if not image:
            continue
        group = [f"t0.{image}"] + ([f"t0.{cls}"] if cls else [])
        joins = []
        if catalog is not None and catalog.roles.get("id"):
            joins.append(Join(catalog.name, image, catalog.roles["id"]))
            if catalog.roles.get("acquired"):
                group.insert(1, f"t1.{catalog.roles['acquired']}")
        where = f"t0.{quote_name(model)} = :model" if model else ""
        b = Builder(t.name, joins, where, group, [Figure("count")])
        title = f"{t.title}: " + ("モデルを指定して" if model else "") + "画像・クラスごとの件数"
        out.append(Analysis(title, build_sql(b), b))
        if model:
            b2 = Builder(t.name, [], "", [f"t0.{model}"] + ([f"t0.{cls}"] if cls else []),
                         [Figure("count"), Figure("countDistinct", f"t0.{image}", "画像の数")])
            out.append(Analysis(f"{t.title}: モデル・クラスごとの件数と画像の数", build_sql(b2), b2))
    for t in by_kind.get("observation", [])[:1]:
        kind, image = t.roles.get("kind"), t.roles.get("imageId")
        if kind:
            figures = [Figure("count")] + ([Figure("countDistinct", f"t0.{image}", "画像の数")] if image else [])
            b = Builder(t.name, [], "", [f"t0.{kind}"], figures)
            out.append(Analysis(f"{t.title}: 種別ごとの件数", build_sql(b), b))
    events, links = by_kind.get("event"), by_kind.get("eventLink")
    if events and links:
        e, x = events[0], links[0]
        if e.roles.get("id") and x.roles.get("event") and e.roles.get("name") and x.roles.get("type"):
            b = Builder(e.name, [Join(x.name, e.roles["id"], x.roles["event"], "left")], "",
                        [f"t0.{e.roles['name']}", f"t1.{x.roles['type']}"], [Figure("countDistinct", f"t1.{x.roles.get('item') or x.roles['event']}", "項目の数")])
            out.append(Analysis("イベント: 種類ごとの項目の数", build_sql(b), b))
    return out


# ---- writing the result -------------------------------------------------------------------------

def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return repr(value) if not value.is_integer() or abs(value) >= 1e16 else str(int(value))
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _safe(text: str) -> str:
    """A cell a spreadsheet would read as a formula, with ' in front (CSV injection)."""
    return formula_safe(text)


def csv_text(result: Result, delimiter: str = ",") -> str:
    out = io.StringIO()
    w = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    # The column names too: an alias of the SQL (or of a project file) can be a formula.
    w.writerow([_safe(str(c)) for c in result.columns])
    for r in result.rows:
        w.writerow([_safe(cell_text(v)) for v in r])
    return out.getvalue()


def _tsv_cell(text: str) -> str:
    # Pasted into a spreadsheet as well: other people's text never a formula (security audit 2026-11-08).
    return _safe(text.replace("\t", " ").replace("\r", " ").replace("\n", " "))


def tsv_text(result: Result) -> str:
    lines = ["\t".join(_tsv_cell(str(c)) for c in result.columns)]
    for r in result.rows:
        lines.append("\t".join(_tsv_cell(cell_text(v)) for v in r))
    return "\n".join(lines) + "\n"


def column_type(values: Iterable[Any]) -> str:
    """INTEGER, REAL or TEXT: what a column of a result holds (None left out)."""
    kind = ""
    for v in values:
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return "TEXT"
        kind = "REAL" if isinstance(v, float) or kind == "REAL" else "INTEGER"
    return kind or "TEXT"
