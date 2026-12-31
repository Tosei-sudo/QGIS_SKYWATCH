"""
The practice server of 練習モード (core/training): a stand-in for the ArcGIS
feature services the plugin uses, answering on this computer only
(127.0.0.1) from one SQLite file. Python's standard library only, so the
Windows zip needs nothing more. Started as a thread inside QGIS by
qgis_io/training_io.py; scripts/mock_esri/mock_esri.py starts it from the
command line for development (as before this moved here, 2026-11-22).

What it answers (as ArcGIS Server 11 does, for what the plugin and QGIS ask):

    /arcgis/rest/info, /arcgis/rest/services
    /arcgis/rest/services/<name>/FeatureServer              layers and tables
    /arcgis/rest/services/<name>/FeatureServer/<id>         layer information
        /query           where (SQL, run by SQLite), objectIds, geometry (box),
                         outFields, orderByFields, resultOffset / resultRecordCount,
                         returnIdsOnly, returnCountOnly, returnExtentOnly,
                         returnDistinctValues, outSR / inSR (4326, 3857),
                         outStatistics (sum, count, min, max, avg) with
                         groupByFieldsForStatistics (paged as the features)
        /applyEdits      adds, updates, deletes (rollbackOnFailure)
        /addFeatures, /updateFeatures, /deleteFeatures
    /arcgis/rest/services/<name>/FeatureServer/applyEdits   edits of several layers
    /arcgis/tokens/generateToken, /arcgis/sharing/rest/generateToken
    /arcgis/sharing/rest/content/items/<id>[/data]   a Web Map item (mock_esri.py's sample only)
    /arcgis/admin/logs/query   the server's log (mock_esri.py's `--server-logs` only)
    /files/<path>        the files under <data>/files (HTTP ranges, for /vsicurl/)

Not a full server: geometry filters compare bounding boxes, there are no
versions or relationships; files are attached to the rows of a layer with `hasAttachments`. The layers are defined
in JSON (see sample.py and scripts/mock_esri/README.md). A layer can have
the two kinds of attribute rule the plugin's tables use (`attributeRules`: a
field set to the OBJECTID of the smallest polygon of another layer holding
the point, on every add and update; an empty field numbered from a sequence,
as 管理番号 NA-000123 of the named areas).
"""
from __future__ import annotations

import json
import math
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from typing import Any, Callable, Iterable, Optional
from urllib.parse import parse_qsl, unquote, urlsplit

from ..local_http import LocalServer

VERSION = 11.1

#: Short names of field types (in service definitions).
TYPES = {
    "string": "esriFieldTypeString", "text": "esriFieldTypeString",
    "integer": "esriFieldTypeInteger", "int": "esriFieldTypeInteger",
    "smallinteger": "esriFieldTypeSmallInteger", "biginteger": "esriFieldTypeBigInteger",
    "double": "esriFieldTypeDouble", "single": "esriFieldTypeSingle", "float": "esriFieldTypeDouble",
    "date": "esriFieldTypeDate", "guid": "esriFieldTypeGUID", "globalid": "esriFieldTypeGlobalID",
}
INTEGER_TYPES = {"esriFieldTypeInteger", "esriFieldTypeSmallInteger", "esriFieldTypeBigInteger"}
REAL_TYPES = {"esriFieldTypeDouble", "esriFieldTypeSingle"}
GEOMETRY_TYPES = {"point": "esriGeometryPoint", "multipoint": "esriGeometryMultipoint", "polyline": "esriGeometryPolyline",
                  "polygon": "esriGeometryPolygon", "envelope": "esriGeometryEnvelope", "multipatch": "esriGeometryMultiPatch"}
MERCATOR = {102100, 3857, 900913, 102113}
R = 6378137.0


class ServiceError(Exception):
    """Answered as an Esri error (`{"error": {...}}`)."""

    def __init__(self, message: str, code: int = 400, details: Iterable[str] = ()):
        super().__init__(message)
        self.code = code
        self.details = list(details)


def now_ms() -> int:
    return int(time.time() * 1000)


class GpTool:
    """
    A web tool the server answers (`…/rest/services/<service>/GPServer/<task>`; mock_esri.py's 「日次の計算」,
    core/request/day_sample.register_daily): `run(params)` → its outputs by name, its parameters as sent
    (those of `files`, a `{"itemID"}` of an upload, as the path of the uploaded file); an exception fails
    the job with its message (as a tool's AddError). The job runs when it is submitted.
    """

    def __init__(self, run: Callable[[dict], dict], files: Iterable[str] = (), label: str = "", name: str = ""):
        self.run = run
        self.files = tuple(files)
        self.label = label
        #: The task's name as the service lists it ("" : as registered).
        self.name = name


def ms_of_text(text: str) -> Optional[int]:
    """An ISO 8601 date / time (UTC when it has no zone) in ms, or None."""
    t = text.strip().replace(" ", "T")
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(t)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp() * 1000)


# --- geometry ---------------------------------------------------------------------------------------------


def _to_mercator(x: float, y: float) -> list[float]:
    y = max(-85.06, min(85.06, y))
    return [x * math.pi / 180 * R, math.log(math.tan(math.pi / 4 + y * math.pi / 360)) * R]


def _from_mercator(x: float, y: float) -> list[float]:
    return [x / R * 180 / math.pi, (2 * math.atan(math.exp(y / R)) - math.pi / 2) * 180 / math.pi]


def wkid_of(sr: Any) -> int:
    if isinstance(sr, dict):
        sr = sr.get("latestWkid") or sr.get("wkid")
    try:
        return int(sr)
    except (TypeError, ValueError):
        return 4326


def reproject(geometry: Optional[dict], source: int, target: int) -> Optional[dict]:
    """A geometry between WGS 84 and Web Mercator (others are left as they are)."""
    if not geometry or source == target or not ({source, target} & MERCATOR and {source, target} & {4326}):
        return geometry
    move = _to_mercator if target in MERCATOR else _from_mercator

    def points(ps):
        return [[*move(p[0], p[1]), *p[2:]] for p in ps]

    g = {k: v for k, v in geometry.items() if k != "spatialReference"}
    if "x" in g and g["x"] is not None:
        g["x"], g["y"] = move(g["x"], g["y"])
    if "points" in g:
        g["points"] = points(g["points"])
    if "paths" in g:
        g["paths"] = [points(p) for p in g["paths"]]
    if "rings" in g:
        g["rings"] = [points(p) for p in g["rings"]]
    if "xmin" in g:
        (g["xmin"], g["ymin"]), (g["xmax"], g["ymax"]) = move(g["xmin"], g["ymin"]), move(g["xmax"], g["ymax"])
    g["spatialReference"] = {"wkid": target, "latestWkid": 3857 if target in MERCATOR else target}
    return g


def bbox_of(g: Optional[dict]) -> Optional[tuple[float, float, float, float]]:
    """The bounding box of an Esri point, multipoint, polyline, polygon or envelope."""
    if not g:
        return None
    if "xmin" in g:
        return g["xmin"], g["ymin"], g["xmax"], g["ymax"]
    if g.get("x") is not None:
        return g["x"], g["y"], g["x"], g["y"]
    pts = g.get("points") or [p for part in (g.get("paths") or g.get("rings") or []) for p in part]
    if not pts and isinstance(g.get("parts"), list):
        # A multipatch's parts (their coords).
        pts = [p for part in g["parts"] if isinstance(part, dict) for p in (part.get("coords") or part.get("points") or [])]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def filter_geometry(text: str, kind: Optional[str]) -> dict:
    """The `geometry` of a query: JSON, `x,y` or `xmin,ymin,xmax,ymax`."""
    text = text.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except ValueError:
            raise ServiceError("geometry が JSON 以外") from None
    nums = [float(v) for v in text.split(",") if v.strip()]
    if len(nums) == 2:
        return {"x": nums[0], "y": nums[1]}
    if len(nums) == 4:
        return {"xmin": nums[0], "ymin": nums[1], "xmax": nums[2], "ymax": nums[3]}
    raise ServiceError("geometry は読み取り不可")


# --- where clauses ----------------------------------------------------------------------------------------

_TOKEN = re.compile(r"""
    (?P<space>\s+)
  | (?P<string>[Nn]?'(?:[^']|'')*')
  | (?P<number>\d+(?:\.\d*)?(?:[eE][-+]?\d+)?|\.\d+)
  | (?P<name>[A-Za-z_][A-Za-z0-9_.]*)
  | (?P<quoted>"[^"]+")
  | (?P<op><>|!=|>=|<=|\|\||[=<>(),+\-*/%])
""", re.VERBOSE)
_KEYWORDS = {"AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE", "BETWEEN", "ESCAPE", "TRUE", "FALSE", "CASE", "WHEN", "THEN",
             "ELSE", "END", "CAST", "AS", "INTEGER", "FLOAT", "REAL", "VARCHAR", "CHAR"}
_FUNCTIONS = {"UPPER": "UPPER", "LOWER": "LOWER", "TRIM": "TRIM", "ABS": "ABS", "ROUND": "ROUND", "COALESCE": "COALESCE",
              "CHAR_LENGTH": "LENGTH", "LENGTH": "LENGTH", "SUBSTRING": "SUBSTR", "SUBSTR": "SUBSTR", "MOD": "MOD"}


def sql_where(where: Optional[str], columns: dict[str, str]) -> tuple[str, list[Any]]:
    """
    An ArcGIS where clause as SQLite: `TIMESTAMP '…'` / `DATE '…'` and
    CURRENT_TIMESTAMP / CURRENT_DATE as ms, field names checked
    (`columns`: upper-case name → column), string literals bound.
    """
    if not where or not where.strip():
        return "1=1", []
    out: list[str] = []
    args: list[Any] = []
    pos = 0
    tokens: list[tuple[str, str]] = []
    while pos < len(where):
        m = _TOKEN.match(where, pos)
        if not m:
            raise ServiceError("where は読み取り不可", details=[f"'{where[pos:pos + 20]}' 付近"])
        pos = m.end()
        if m.lastgroup != "space":
            tokens.append((m.lastgroup, m.group()))
    i = 0
    while i < len(tokens):
        kind, text = tokens[i]
        up = text.upper()
        if kind == "name" and up in ("TIMESTAMP", "DATE") and i + 1 < len(tokens) and tokens[i + 1][0] == "string":
            literal = tokens[i + 1][1].lstrip("Nn")[1:-1].replace("''", "'")
            ms = ms_of_text(literal)
            if ms is None:
                raise ServiceError(f"{up} の日時は読み取り不可（{literal}）")
            out.append(str(ms))
            i += 2
            continue
        if kind == "name" and up == "CURRENT_TIMESTAMP":
            out.append(str(now_ms()))
        elif kind == "name" and up == "CURRENT_DATE":
            out.append(str(now_ms() // 86_400_000 * 86_400_000))
        elif kind == "name" and up in _KEYWORDS:
            out.append(up)
        elif kind == "name" and up in _FUNCTIONS and i + 1 < len(tokens) and tokens[i + 1][1] == "(":
            out.append(_FUNCTIONS[up])
        elif kind in ("name", "quoted"):
            key = text.strip('"').upper()
            if key not in columns:
                raise ServiceError("where に存在しない属性", details=[text])
            out.append(columns[key])
        elif kind == "string":
            args.append(text.lstrip("Nn")[1:-1].replace("''", "'"))
            out.append("?")
        elif kind == "op" and text == "!=":
            out.append("<>")
        else:
            out.append(text)
        i += 1
    return " ".join(out), args


# --- storage ----------------------------------------------------------------------------------------------


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def field_of(name: str, spec: Any) -> dict:
    """A field definition from `"TYPE"` or `{"type": …, "length": …, "alias": …}`."""
    spec = {"type": spec} if isinstance(spec, str) else dict(spec)
    t = spec.get("type", "string")
    t = TYPES.get(str(t).lower(), t)
    f = {"name": name, "type": t, "alias": spec.get("alias", name), "nullable": spec.get("nullable", True),
         "editable": spec.get("editable", t != "esriFieldTypeOID")}
    if t == "esriFieldTypeString":
        f["length"] = int(spec.get("length", 255))
    if t == "esriFieldTypeDate":
        f["length"] = 8
    if spec.get("domain"):
        f["domain"] = spec["domain"]
    return f


@dataclass(frozen=True)
class Raw:
    """An answer that is a file, not JSON."""
    data: bytes
    type: str


class Layer:
    """One layer or table of a service: its definition and its SQLite table."""

    def __init__(self, service: str, definition: dict):
        self.service = service
        self.id = int(definition.get("id", 0))
        self.name = definition.get("name") or f"{service}_{self.id}"
        gt = definition.get("geometryType")
        self.geometry_type = GEOMETRY_TYPES.get(str(gt).lower(), gt) if gt else None
        self.oid = definition.get("objectIdField", "OBJECTID")
        self.max_record_count = int(definition.get("maxRecordCount", 2000))
        self.pagination = bool(definition.get("supportsPagination", True))
        raw = definition.get("fields") or {}
        items = raw.items() if isinstance(raw, dict) else [(f["name"], f) for f in raw]
        self.fields = [field_of(self.oid, "esriFieldTypeOID")] + [field_of(n, s) for n, s in items if n != self.oid]
        self.types = {f["name"]: f["type"] for f in self.fields}
        self.description = definition.get("description", "")
        self.table = q(f"t_{service}_{self.id}")
        #: Calculation rules, as an enterprise geodatabase's attribute rules: [{"field", "smallestContaining": "<service>/<id>"}]
        #: (the OBJECTID of the smallest polygon holding the point) or [{"field", "sequence": {"prefix", "digits"}}] (an empty
        #: field numbered from a sequence: NA-000123, as SEQ_NAMED_AREA_ID's rule).
        #: Files may be attached to its rows (`<oid>/attachments`, `<oid>/addAttachment`).
        self.attachments = bool(definition.get("hasAttachments"))
        self.rules = [r for r in definition.get("attributeRules") or []
                      if isinstance(r, dict) and r.get("field") in self.types
                      and (isinstance(r.get("smallestContaining"), str) or isinstance(r.get("sequence"), dict))]

    @property
    def is_table(self) -> bool:
        return self.geometry_type is None

    def columns(self) -> dict[str, str]:
        """Upper-case field name → SQL column."""
        return {f["name"].upper(): ("oid" if f["name"] == self.oid else q(f["name"])) for f in self.fields}

    def definition(self) -> dict:
        d = {"id": self.id, "name": self.name, "objectIdField": self.oid, "maxRecordCount": self.max_record_count,
             "supportsPagination": self.pagination, "description": self.description,
             "fields": {f["name"]: {k: v for k, v in f.items() if k not in ("name", "editable", "nullable")} for f in self.fields[1:]}}
        if self.geometry_type:
            d["geometryType"] = self.geometry_type
        if self.rules:
            d["attributeRules"] = self.rules
        if self.attachments:
            d["hasAttachments"] = True
        return d


class Store:
    """The services and their features in one SQLite file."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS _layers (service TEXT, id INTEGER, definition TEXT, PRIMARY KEY (service, id))")
        self.db.execute("CREATE TABLE IF NOT EXISTS _meta (key TEXT PRIMARY KEY, value TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS _attachments (id INTEGER PRIMARY KEY AUTOINCREMENT, layer TEXT, oid INTEGER, name TEXT, type TEXT, data BLOB)")
        self.layers: dict[tuple[str, int], Layer] = {}
        self.reload()

    def reload(self) -> None:
        with self.lock:
            self.layers = {}
            for service, _id, text in self.db.execute("SELECT service, id, definition FROM _layers ORDER BY service, id"):
                layer = Layer(service, json.loads(text))
                self.layers[(service.lower(), layer.id)] = layer

    def close(self) -> None:
        with self.lock:
            self.db.close()

    def meta(self, key: str, value: Optional[str] = None) -> Optional[str]:
        with self.lock:
            if value is not None:
                self.db.execute("INSERT OR REPLACE INTO _meta VALUES (?, ?)", (key, value))
                return value
            row = self.db.execute("SELECT value FROM _meta WHERE key = ?", (key,)).fetchone()
            return row[0] if row else None

    def services(self) -> list[str]:
        seen: dict[str, str] = {}
        for layer in self.layers.values():
            seen.setdefault(layer.service.lower(), layer.service)
        return sorted(seen.values())

    def service_layers(self, service: str) -> list[Layer]:
        return sorted((l for (s, _), l in self.layers.items() if s == service.lower()), key=lambda l: l.id)

    def layer(self, service: str, layer_id: int) -> Layer:
        layer = self.layers.get((service.lower(), layer_id))
        if layer is None:
            raise ServiceError("レイヤーなし", code=404 if not self.service_layers(service) else 400,
                               details=[f"{service}/FeatureServer/{layer_id}"])
        return layer

    def define(self, service: str, definition: dict, replace: bool = False) -> Layer:
        """Adds (or with `replace`, recreates) a layer; new fields of an existing one are added as columns."""
        layer = Layer(service, definition)
        with self.lock:
            old = self.layers.get((service.lower(), layer.id))
            if old and replace:
                self.db.execute(f"DROP TABLE IF EXISTS {old.table}")
                old = None
            cols = ", ".join(f"{q(f['name'])} {self._sql_type(f['type'])}" for f in layer.fields[1:])
            self.db.execute(f"CREATE TABLE IF NOT EXISTS {layer.table} (oid INTEGER PRIMARY KEY AUTOINCREMENT"
                            f"{', ' + cols if cols else ''}, _geom TEXT, _xmin REAL, _ymin REAL, _xmax REAL, _ymax REAL)")
            have = {r[1] for r in self.db.execute(f"PRAGMA table_info({layer.table})")}
            for f in layer.fields[1:]:
                if f["name"] not in have:
                    self.db.execute(f"ALTER TABLE {layer.table} ADD COLUMN {q(f['name'])} {self._sql_type(f['type'])}")
            self.db.execute("INSERT OR REPLACE INTO _layers VALUES (?, ?, ?)", (service, layer.id, json.dumps(layer.definition(), ensure_ascii=False)))
            self.layers[(service.lower(), layer.id)] = layer
        return layer

    # --- files attached to a row ----------------------------------------------------------------------

    def attached(self, layer: Layer, oid: int) -> list[dict]:
        """The files of a row, as `attachmentInfos` says them."""
        with self.lock:
            return [{"id": i, "contentType": kind, "size": size, "name": name} for i, kind, size, name in self.db.execute(
                "SELECT id, type, length(data), name FROM _attachments WHERE layer = ? AND oid = ? ORDER BY id", (layer.table, oid)).fetchall()]

    def attachment(self, layer: Layer, oid: int, file: int) -> Optional[tuple[str, str, bytes]]:
        """(name, type, bytes) of a row's file; None: no such one."""
        with self.lock:
            row = self.db.execute("SELECT name, type, data FROM _attachments WHERE layer = ? AND oid = ? AND id = ?", (layer.table, oid, file)).fetchone()
        return (row[0], row[1], bytes(row[2])) if row else None

    def attach(self, layer: Layer, oid: int, name: str, data: bytes) -> int:
        with self.lock:
            kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
            return int(self.db.execute("INSERT INTO _attachments (layer, oid, name, type, data) VALUES (?, ?, ?, ?, ?)",
                                       (layer.table, oid, name, kind, data)).lastrowid)

    def detach(self, layer: Layer, oid: int, file: int) -> bool:
        with self.lock:
            return bool(self.db.execute("DELETE FROM _attachments WHERE layer = ? AND oid = ? AND id = ?", (layer.table, oid, file)).rowcount)

    def drop_all(self) -> None:
        with self.lock:
            for layer in self.layers.values():
                self.db.execute(f"DROP TABLE IF EXISTS {layer.table}")
            self.db.execute("DELETE FROM _layers")
            self.db.execute("DELETE FROM _attachments")
            self.db.execute("DELETE FROM _meta")
            self.db.execute("DELETE FROM sqlite_sequence") if self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone() else None
            self.layers = {}

    @staticmethod
    def _sql_type(t: str) -> str:
        return "INTEGER" if t in INTEGER_TYPES or t == "esriFieldTypeDate" else "REAL" if t in REAL_TYPES else "TEXT"

    # --- values -------------------------------------------------------------------------------------

    @staticmethod
    def stored(field: dict, value: Any) -> Any:
        """A value as the column keeps it; raises ValueError when the field cannot take it."""
        if value is None:
            return None
        t = field["type"]
        if t == "esriFieldTypeDate":
            if isinstance(value, bool):
                raise ValueError(f"{field['name']} は日時（ms）で指定")
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, str):
                if not value.strip():
                    return None
                ms = ms_of_text(value)
                if ms is not None:
                    return ms
            raise ValueError(f"{field['name']} は日時（ms）で指定（{value!r}）")
        if t in INTEGER_TYPES:
            if isinstance(value, bool):
                return int(value)
            if isinstance(value, (int, float)) and float(value).is_integer():
                return int(value)
            if isinstance(value, str) and re.fullmatch(r"\s*-?\d+\s*", value):
                return int(value)
            if isinstance(value, str) and not value.strip():
                return None
            raise ValueError(f"{field['name']} は整数で指定（{value!r}）")
        if t in REAL_TYPES:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
            if isinstance(value, str):
                if not value.strip():
                    return None
                try:
                    return float(value)
                except ValueError:
                    pass
            raise ValueError(f"{field['name']} は数値で指定（{value!r}）")
        if isinstance(value, (dict, list)):
            raise ValueError(f"{field['name']} は文字列で指定")
        text = value if isinstance(value, str) else json.dumps(value) if isinstance(value, bool) else str(value)
        if field.get("length") and len(text) > field["length"]:
            raise ValueError(f"{field['name']} が長すぎる（{len(text)} 文字、上限 {field['length']}）")
        return text

    def _row_values(self, layer: Layer, attributes: dict, warn: list[str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        by_upper = {f["name"].upper(): f for f in layer.fields[1:]}
        for name, value in (attributes or {}).items():
            f = by_upper.get(str(name).upper())
            if f is None:
                if str(name).upper() != layer.oid.upper():
                    warn.append(str(name))
                continue
            out[f["name"]] = self.stored(f, value)
        return out

    @staticmethod
    def _geometry_values(geometry: Optional[dict], in_sr: int) -> dict[str, Any]:
        if not geometry:
            return {"_geom": None, "_xmin": None, "_ymin": None, "_xmax": None, "_ymax": None}
        g = reproject(geometry, wkid_of(geometry.get("spatialReference")) if geometry.get("spatialReference") else in_sr, 4326)
        g = {k: v for k, v in g.items() if k != "spatialReference"}
        box = bbox_of(g)
        return {"_geom": json.dumps(g), "_xmin": box[0] if box else None, "_ymin": box[1] if box else None,
                "_xmax": box[2] if box else None, "_ymax": box[3] if box else None}

    # --- edits --------------------------------------------------------------------------------------

    def add(self, layer: Layer, feature: dict, in_sr: int = 4326, warn: Optional[list[str]] = None) -> int:
        values = self._row_values(layer, feature.get("attributes") or {}, warn if warn is not None else [])
        if not layer.is_table:
            values.update(self._geometry_values(feature.get("geometry"), in_sr))
        cols = list(values)
        with self.lock:
            cur = self.db.execute(f"INSERT INTO {layer.table} ({', '.join(q(c) for c in cols)}) VALUES ({', '.join('?' for _ in cols)})"
                                  if cols else f"INSERT INTO {layer.table} DEFAULT VALUES", [values[c] for c in cols])
            self.calculate(layer, int(cur.lastrowid))
            return int(cur.lastrowid)

    def update(self, layer: Layer, feature: dict, in_sr: int = 4326, warn: Optional[list[str]] = None) -> int:
        attributes = feature.get("attributes") or {}
        oid = next((v for k, v in attributes.items() if str(k).upper() == layer.oid.upper()), None)
        if not isinstance(oid, (int, float)) or isinstance(oid, bool):
            raise ValueError(f"{layer.oid} なし")
        values = self._row_values(layer, attributes, warn if warn is not None else [])
        if not layer.is_table and feature.get("geometry"):
            values.update(self._geometry_values(feature["geometry"], in_sr))
        with self.lock:
            if not self.db.execute(f"SELECT 1 FROM {layer.table} WHERE oid = ?", (int(oid),)).fetchone():
                raise LookupError(int(oid))
            if values:
                self.db.execute(f"UPDATE {layer.table} SET {', '.join(q(c) + ' = ?' for c in values)} WHERE oid = ?",
                                [*values.values(), int(oid)])
            self.calculate(layer, int(oid))
        return int(oid)

    # --- attribute rules ----------------------------------------------------------------------------

    def calculate(self, layer: Layer, oid: Optional[int] = None) -> None:
        """
        Runs the layer's attribute rules on one feature (`oid`), or on all of
        them: each rule's field becomes the OBJECTID of the smallest active
        polygon of its layer holding the feature's point (NULL in none, or
        for a feature that is not a point), whatever the edit sent.
        """
        if not layer.rules:
            return
        self._number(layer, oid)
        places = [r for r in layer.rules if isinstance(r.get("smallestContaining"), str)]
        if not places or layer.is_table:
            return
        with self.lock:
            rows = self.db.execute(f"SELECT oid, _geom FROM {layer.table}" + (" WHERE oid = ?" if oid is not None else ""),
                                   (oid,) if oid is not None else ()).fetchall()
            for row_oid, text in rows:
                g = json.loads(text) if text else None
                point = (g["x"], g["y"]) if isinstance(g, dict) and isinstance(g.get("x"), (int, float)) and isinstance(g.get("y"), (int, float)) else None
                values = {r["field"]: self._smallest_containing(r["smallestContaining"], point) for r in places}
                self.db.execute(f"UPDATE {layer.table} SET {', '.join(q(c) + ' = ?' for c in values)} WHERE oid = ?",
                                [*values.values(), row_oid])

    def _number(self, layer: Layer, oid: Optional[int] = None) -> None:
        """
        The sequence rules: an empty field of the row `oid` (of every row
        when None, in object id order) given the prefix and one past the
        largest number of that form in the layer, as the geodatabase's rule
        on an Oracle sequence (NextSequenceValue) would.
        """
        for r in layer.rules:
            seq = r.get("sequence")
            if not isinstance(seq, dict):
                continue
            prefix, digits = str(seq.get("prefix", "")), int(seq.get("digits", 6) or 6)
            col = q(r["field"])
            with self.lock:
                empty = [row[0] for row in self.db.execute(
                    f"SELECT oid FROM {layer.table} WHERE ({col} IS NULL OR TRIM({col}) = '')"
                    + (" AND oid = ?" if oid is not None else "") + " ORDER BY oid", (oid,) if oid is not None else ()).fetchall()]
                if not empty:
                    continue
                largest = 0
                for (value,) in self.db.execute(f"SELECT {col} FROM {layer.table} WHERE {col} IS NOT NULL").fetchall():
                    text = str(value).strip()
                    if text.upper().startswith(prefix.upper()) and text[len(prefix):].isdigit():
                        largest = max(largest, int(text[len(prefix):]))
                for row_oid in empty:
                    largest += 1
                    self.db.execute(f"UPDATE {layer.table} SET {col} = ? WHERE oid = ?", (f"{prefix}{largest:0{digits}d}", row_oid))

    def calculate_all(self) -> None:
        for layer in list(self.layers.values()):
            self.calculate(layer)

    def _smallest_containing(self, target: str, point: Optional[tuple[float, float]]) -> Optional[int]:
        service, _, number = target.rpartition("/")
        polygons = self.layers.get((service.lower(), int(number))) if number.isdigit() else None
        if point is None or polygons is None or polygons.geometry_type != "esriGeometryPolygon":
            return None
        x, y = point
        active = next((f["name"] for f in polygons.fields if f["name"].upper() == "ACTIVE"), None)
        # 用途 関心地域 (an organisation's area of interest only) is not a place: `AREA_USE <> '関心地域'` of the rule.
        use = next((f["name"] for f in polygons.fields if f["name"].upper() == "AREA_USE"), None)
        rows = self.db.execute(f"SELECT oid, _geom, {q(active) if active else 'NULL'}, {q(use) if use else 'NULL'} FROM {polygons.table} "
                               "WHERE _xmin <= ? AND _xmax >= ? AND _ymin <= ? AND _ymax >= ?", (x, x, y, y)).fetchall()
        best, smallest = None, None
        for row in rows:
            if active and row[2] is not None and row[2] == 0:
                continue
            if use and row[3] is not None and str(row[3]).strip() == "関心地域":
                continue
            rings = (json.loads(row[1]) or {}).get("rings") or [] if row[1] else []
            if not _inside(x, y, rings):
                continue
            size = abs(sum(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(r, r[1:] + r[:1])) / 2 for r in rings))
            if smallest is None or size < smallest:
                best, smallest = int(row[0]), size
        return best

    def delete(self, layer: Layer, oid: int) -> bool:
        with self.lock:
            return self.db.execute(f"DELETE FROM {layer.table} WHERE oid = ?", (int(oid),)).rowcount > 0

    # --- reading ------------------------------------------------------------------------------------

    def select(self, layer: Layer, where: str = "1=1", args: Iterable[Any] = (), order: str = "oid") -> list[sqlite3.Row]:
        with self.lock:
            self.db.row_factory = sqlite3.Row
            try:
                return list(self.db.execute(f"SELECT * FROM {layer.table} WHERE {where} ORDER BY {order}", list(args)))
            except sqlite3.Error as error:
                raise ServiceError("条件で問い合わせできない", details=[str(error)]) from None
            finally:
                self.db.row_factory = None

    def rows(self, sql: str, args: Iterable[Any] = ()) -> list[dict]:
        """The rows of a SELECT (each a dict by column name)."""
        with self.lock:
            self.db.row_factory = sqlite3.Row
            try:
                return [dict(r) for r in self.db.execute(sql, list(args))]
            except sqlite3.Error as error:
                raise ServiceError("集計できない", details=[str(error)]) from None
            finally:
                self.db.row_factory = None

    def count(self, layer: Layer) -> int:
        with self.lock:
            return self.db.execute(f"SELECT COUNT(*) FROM {layer.table}").fetchone()[0]

    def extent(self, layer: Layer, where: str = "1=1", args: Iterable[Any] = ()) -> Optional[dict]:
        with self.lock:
            row = self.db.execute(f"SELECT MIN(_xmin), MIN(_ymin), MAX(_xmax), MAX(_ymax) FROM {layer.table} WHERE {where}", list(args)).fetchone()
        if row is None or row[0] is None:
            return None
        return {"xmin": row[0], "ymin": row[1], "xmax": row[2], "ymax": row[3], "spatialReference": {"wkid": 4326, "latestWkid": 4326}}


# --- the service ------------------------------------------------------------------------------------------


def _inside(x: float, y: float, rings: list) -> bool:
    """Whether a point is inside polygon rings (even-odd: holes are rings inside rings)."""
    inside = False
    for ring in rings:
        for (x1, y1, *_), (x2, y2, *_) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
    return inside


def _truthy(v: Optional[str]) -> bool:
    return str(v or "").strip().lower() in ("true", "1", "yes")


class Service:
    """Answers ArcGIS REST requests from a Store."""

    def __init__(self, store: Store, token: Optional[str] = None, log=print):
        self.store = store
        self.token = token
        self.issued: set[str] = set()
        self.log = log
        #: Web Map items of the portal (`/arcgis/sharing/rest/content/items/<id>`): id → {"item": …, "data": …}.
        #: Only mock_esri.py's (sample.web_maps): 練習モード has none.
        self.web_maps: dict[str, dict] = {}
        #: Web tools: (service, task) in lower case → GpTool. Only mock_esri.py's: 練習モード has none.
        self.gp_tools: dict[tuple[str, str], GpTool] = {}
        #: Their uploads (item id → (file name, bytes)) and jobs (job id → state), the latest kept.
        self.uploads: dict[str, tuple[str, bytes]] = {}
        self.jobs: dict[str, dict] = {}
        self._gp_lock = threading.Lock()
        #: ArcGIS Server's log, the oldest first (`logMessages`); None: the administration is not answered (練習モード).
        self.server_logs: Optional[list[dict]] = None
        #: How far this server's clock is ahead of this computer's (s): its `Date` headers and its log's times.
        self.clock_ahead = 0.0
        #: The whole digits a number column holds, by its name in capitals (an Oracle NUMBER made narrow: ORA-01438 beyond).
        self.whole_digits: dict[str, int] = {}

    # --- the server's log ----------------------------------------------------------------------------------

    def noted(self, level: str, message: str, source: str, code: int, user: str = "", method: str = "", elapsed: str = "") -> None:
        if self.server_logs is not None:
            self.server_logs.append({
                "type": level, "message": message, "time": now_ms() + round(self.clock_ahead * 1000), "source": source, "machine": "GISSERVER.EXAMPLE",
                "user": user, "code": code, "elapsed": elapsed, "process": "4392", "thread": "1", "methodName": method, "requestID": str(uuid.uuid4())})

    def _too_wide(self, layer: Layer, feature: dict) -> None:
        """Refuses (ValueError) a row with a number its column has no room for, as a database does, and logs why."""
        for name, value in (feature.get("attributes") or {}).items():
            digits = self.whole_digits.get(str(name).upper())
            if digits is not None and isinstance(value, (int, float)) and abs(value) >= 10 ** digits:
                self.noted("SEVERE", "Error performing apply edits operation Error: Underlying DBMS error [ORA-01438: value larger than specified "
                           f"precision allowed for this column] [MIKAGE.{layer.name}]", f"{layer.service}.MapServer", 10837, method="ApplyEdits")
                raise ValueError("Unable to complete operation.")

    def logs(self, form: dict[str, str]) -> dict:
        """`logs/query`: the newest first, those between `endTime` and `startTime`, `pageSize` at most."""
        ranks = ["SEVERE", "WARNING", "INFO", "FINE", "VERBOSE", "DEBUG"]
        least = ranks.index(form["level"]) if form.get("level") in ranks else 1
        newest, oldest = float(form.get("startTime") or "inf"), float(form.get("endTime") or 0)
        size = int(form.get("pageSize") or 1000)
        found = [m for m in reversed(self.server_logs or []) if oldest <= m["time"] <= newest and ranks.index(m["type"]) <= least]
        page = found[:size]
        return {"hasMore": len(found) > size, "startTime": page[0]["time"] if page else None, "endTime": page[-1]["time"] if page else None, "logMessages": page}

    # --- information ------------------------------------------------------------------------------------

    def layer_info(self, layer: Layer) -> dict:
        info: dict[str, Any] = {
            "currentVersion": VERSION, "id": layer.id, "name": layer.name, "type": "Table" if layer.is_table else "Feature Layer",
            "description": layer.description, "copyrightText": "mock_esri", "defaultVisibility": True,
            "editFieldsInfo": None, "relationships": [], "isDataVersioned": False,
            "supportsRollbackOnFailureParameter": True, "supportsStatistics": True, "supportsAdvancedQueries": True,
            "supportsCoordinatesQuantization": False, "supportsApplyEditsWithGlobalIds": False,
            "advancedQueryCapabilities": {"supportsPagination": layer.pagination, "supportsOrderBy": True, "supportsDistinct": True,
                                          "supportsQueryWithResultType": False, "supportsReturningGeometryCentroid": False,
                                          "supportsStatistics": True, "supportsCountDistinct": False,
                                          "supportsPaginationOnAggregatedQueries": layer.pagination},
            "objectIdField": layer.oid, "globalIdField": "", "displayField": next((f["name"] for f in layer.fields[1:] if f["type"] == "esriFieldTypeString"), layer.oid),
            "typeIdField": "", "types": [], "templates": [], "fields": layer.fields,
            "maxRecordCount": layer.max_record_count, "standardMaxRecordCount": layer.max_record_count,
            "supportedQueryFormats": "JSON", "capabilities": "Create,Delete,Query,Update,Editing", "hasAttachments": layer.attachments,
            "htmlPopupType": "esriServerHTMLPopupTypeNone", "hasM": False, "hasZ": False, "useStandardizedQueries": True,
            "dateFieldsTimeReference": {"timeZone": "UTC", "respectsDaylightSaving": False},
        }
        if not layer.is_table:
            extent = self.store.extent(layer) or {"xmin": -180, "ymin": -90, "xmax": 180, "ymax": 90, "spatialReference": {"wkid": 4326, "latestWkid": 4326}}
            info.update({"geometryType": layer.geometry_type, "extent": extent, "sourceSpatialReference": {"wkid": 4326, "latestWkid": 4326},
                         "drawingInfo": {"renderer": self._renderer(layer.geometry_type), "transparency": 0, "labelingInfo": None},
                         "minScale": 0, "maxScale": 0})
        return info

    @staticmethod
    def _renderer(geometry_type: str) -> dict:
        if geometry_type in ("esriGeometryPoint", "esriGeometryMultipoint"):
            symbol = {"type": "esriSMS", "style": "esriSMSCircle", "color": [230, 0, 0, 255], "size": 6, "angle": 0, "xoffset": 0, "yoffset": 0,
                      "outline": {"color": [255, 255, 255, 255], "width": 1}}
        elif geometry_type == "esriGeometryPolyline":
            symbol = {"type": "esriSLS", "style": "esriSLSSolid", "color": [230, 0, 0, 255], "width": 1.5}
        else:
            symbol = {"type": "esriSFS", "style": "esriSFSSolid", "color": [230, 0, 0, 40],
                      "outline": {"type": "esriSLS", "style": "esriSLSSolid", "color": [230, 0, 0, 255], "width": 1}}
        return {"type": "simple", "symbol": symbol, "label": "", "description": ""}

    def service_info(self, service: str) -> dict:
        layers = self.store.service_layers(service)
        if not layers:
            raise ServiceError("サービスなし", code=404, details=[service])
        boxes = [self.store.extent(l) for l in layers if not l.is_table]
        boxes = [b for b in boxes if b]
        full = ({"xmin": min(b["xmin"] for b in boxes), "ymin": min(b["ymin"] for b in boxes), "xmax": max(b["xmax"] for b in boxes),
                 "ymax": max(b["ymax"] for b in boxes)} if boxes else {"xmin": -180, "ymin": -90, "xmax": 180, "ymax": 90})
        full["spatialReference"] = {"wkid": 4326, "latestWkid": 4326}
        return {
            "currentVersion": VERSION, "serviceDescription": "mock_esri", "hasVersionedData": False, "supportsDisconnectedEditing": False,
            "hasStaticData": False, "maxRecordCount": max(l.max_record_count for l in layers), "supportedQueryFormats": "JSON",
            "capabilities": "Create,Delete,Query,Update,Editing", "description": "", "copyrightText": "mock_esri",
            "spatialReference": {"wkid": 4326, "latestWkid": 4326}, "initialExtent": full, "fullExtent": full,
            "allowGeometryUpdates": True, "units": "esriDecimalDegrees", "syncEnabled": False, "supportsApplyEditsWithGlobalIds": False,
            "layers": [{"id": l.id, "name": l.name, "parentLayerId": -1, "defaultVisibility": True, "subLayerIds": None,
                        "minScale": 0, "maxScale": 0, "geometryType": l.geometry_type, "type": "Feature Layer"} for l in layers if not l.is_table],
            "tables": [{"id": l.id, "name": l.name, "type": "Table"} for l in layers if l.is_table],
        }

    # --- query --------------------------------------------------------------------------------------------

    def query(self, layer: Layer, form: dict[str, str]) -> dict:
        where, args = sql_where(form.get("where"), layer.columns())
        clauses, params = [f"({where})"], list(args)
        if form.get("objectIds", "").strip():
            try:
                ids = [int(float(i)) for i in re.split(r"[,\s]+", form["objectIds"].strip()) if i]
            except ValueError:
                raise ServiceError("objectIds が数以外") from None
            clauses.append(f"oid IN ({', '.join('?' for _ in ids)})")
            params.extend(ids)
        in_sr = wkid_of(form.get("inSR") or 4326)
        if form.get("geometry", "").strip() and not layer.is_table:
            g = filter_geometry(form["geometry"], form.get("geometryType"))
            g = reproject(g, wkid_of(g.get("spatialReference")) if g.get("spatialReference") else in_sr, 4326)
            box = bbox_of(g)
            if box:
                distance = float(form.get("distance") or 0)
                if distance and (form.get("units") or "").lower() in ("esrisrunit_meter", "esrisrunit_kilometer", ""):
                    d = distance * (1000 if "kilo" in (form.get("units") or "").lower() else 1) / 111_320
                    box = (box[0] - d, box[1] - d, box[2] + d, box[3] + d)
                clauses.append("_xmin <= ? AND _xmax >= ? AND _ymin <= ? AND _ymax >= ?")
                params.extend([box[2], box[0], box[3], box[1]])
        sql = " AND ".join(clauses)
        oid = layer.oid
        if (form.get("outStatistics") or "").strip():
            return self._statistics(layer, form, sql, params)
        if _truthy(form.get("returnIdsOnly")):
            ids = [r["oid"] for r in self.store.select(layer, sql, params)]
            if _truthy(form.get("returnCountOnly")):
                return {"count": len(ids)}
            return {"objectIdFieldName": oid, "objectIds": ids}
        if _truthy(form.get("returnCountOnly")) and not _truthy(form.get("returnExtentOnly")):
            return {"count": len(self.store.select(layer, sql, params))}
        if _truthy(form.get("returnExtentOnly")):
            out_sr = wkid_of(form.get("outSR") or 4326)
            extent = self.store.extent(layer, sql, params)
            out: dict[str, Any] = {"extent": reproject(extent, 4326, out_sr) if extent else {"xmin": "NaN", "ymin": "NaN", "xmax": "NaN", "ymax": "NaN"}}
            if _truthy(form.get("returnCountOnly")):
                out["count"] = len(self.store.select(layer, sql, params))
            return out

        by_upper = {f["name"].upper(): f for f in layer.fields}
        names = (form.get("outFields") or "").strip()
        if names in ("", "*"):
            chosen = layer.fields if names == "*" else [layer.fields[0]]
        else:
            chosen = []
            for n in names.split(","):
                f = by_upper.get(n.strip().upper())
                if f is None:
                    raise ServiceError("outFields に存在しない属性", details=[n.strip()])
                if f not in chosen:
                    chosen.append(f)
        order = self._order(form.get("orderByFields"), layer)
        rows = self.store.select(layer, sql, params, order)
        distinct = _truthy(form.get("returnDistinctValues"))
        geometry = not layer.is_table and not distinct and form.get("returnGeometry", "true").strip().lower() != "false"
        out_sr = wkid_of(form.get("outSR") or 4326)
        features = []
        seen = set()
        for r in rows:
            attributes = {f["name"]: r["oid" if f["name"] == oid else f["name"]] for f in chosen}
            if distinct:
                key = tuple(attributes.values())
                if key in seen:
                    continue
                seen.add(key)
            feature: dict[str, Any] = {"attributes": attributes}
            if geometry:
                g = json.loads(r["_geom"]) if r["_geom"] else None
                feature["geometry"] = {k: v for k, v in reproject(g, 4326, out_sr).items() if k != "spatialReference"} if g and out_sr != 4326 else g
            features.append(feature)
        offset = int(float(form.get("resultOffset") or 0))
        if "resultOffset" in form and not layer.pagination:
            raise ServiceError("ページングは使用できない（supportsPagination: false）")
        size = layer.max_record_count
        if form.get("resultRecordCount", "").strip():
            size = max(1, min(size, int(float(form["resultRecordCount"]))))
        page = features[offset:offset + size]
        answer: dict[str, Any] = {"objectIdFieldName": oid, "uniqueIdField": {"name": oid, "isSystemMaintained": True},
                                  "globalIdFieldName": "", "fields": [{k: v for k, v in f.items() if k in ("name", "type", "alias", "length")} for f in chosen],
                                  "features": page}
        if not layer.is_table:
            answer["geometryType"] = layer.geometry_type
            answer["spatialReference"] = {"wkid": out_sr, "latestWkid": 3857 if out_sr in MERCATOR else out_sr}
        if offset + size < len(features):
            answer["exceededTransferLimit"] = True
        return answer

    #: outStatistics' statistic types and their SQL.
    STATISTICS = {"sum": "SUM", "count": "COUNT", "min": "MIN", "max": "MAX", "avg": "AVG"}

    def _statistics(self, layer: Layer, form: dict[str, str], sql: str, params: list) -> dict:
        """outStatistics (with groupByFieldsForStatistics): one feature per group, its fields and the statistics named."""
        stats = self._json(form, "outStatistics", [])
        if not isinstance(stats, list) or not stats or not all(isinstance(x, dict) for x in stats):
            raise ServiceError("outStatistics は読み取り不可")
        columns = layer.columns()
        by_upper = {f["name"].upper(): f for f in layer.fields}
        groups = [g.strip().strip('"') for g in (form.get("groupByFieldsForStatistics") or "").split(",") if g.strip()]
        for g in groups:
            if g.upper() not in columns:
                raise ServiceError("groupByFieldsForStatistics に存在しない属性", details=[g])
        selects = [f"{columns[g.upper()]} AS {q(by_upper[g.upper()]['name'])}" for g in groups]
        fields = [{k: v for k, v in by_upper[g.upper()].items() if k in ("name", "type", "alias", "length")} for g in groups]
        for x in stats:
            kind = str(x.get("statisticType") or "").lower()
            on = str(x.get("onStatisticField") or "")
            name = str(x.get("outStatisticFieldName") or f"{kind}_{on}")
            if kind not in self.STATISTICS:
                raise ServiceError("statisticType を使用できない", details=[kind])
            if on.upper() not in columns and not (kind == "count" and on in ("*", "1")):
                raise ServiceError("onStatisticField に存在しない属性", details=[on])
            selects.append(f"{self.STATISTICS[kind]}({columns.get(on.upper(), '*')}) AS {q(name)}")
            kind_type = ("esriFieldTypeDouble" if kind in ("sum", "avg") else "esriFieldTypeInteger" if kind == "count"
                         else by_upper[on.upper()]["type"])
            fields.append({"name": name, "type": kind_type, "alias": name})
        group = (" GROUP BY " + ", ".join(columns[g.upper()] for g in groups)) if groups else ""
        order = ", ".join(columns[g.upper()] for g in groups) or "1"
        rows = self.store.rows(f"SELECT {', '.join(selects)} FROM {layer.table} WHERE {sql}{group} ORDER BY {order}", params)
        features = [{"attributes": row} for row in rows]
        offset = int(float(form.get("resultOffset") or 0))
        if "resultOffset" in form and not layer.pagination:
            raise ServiceError("ページングは使用できない（supportsPaginationOnAggregatedQueries: false）")
        size = layer.max_record_count
        if form.get("resultRecordCount", "").strip():
            size = max(1, min(size, int(float(form["resultRecordCount"]))))
        answer: dict[str, Any] = {"displayFieldName": "", "fieldAliases": {f["name"]: f.get("alias", f["name"]) for f in fields},
                                  "fields": fields, "features": features[offset:offset + size]}
        if offset + size < len(features):
            answer["exceededTransferLimit"] = True
        return answer

    @staticmethod
    def _order(text: Optional[str], layer: Layer) -> str:
        if not text or not text.strip():
            return "oid"
        columns = layer.columns()
        parts = []
        for item in text.split(","):
            m = re.fullmatch(r"\s*\"?([A-Za-z_][A-Za-z0-9_]*)\"?\s*(ASC|DESC)?\s*", item, re.IGNORECASE)
            if not m or m.group(1).upper() not in columns:
                raise ServiceError("orderByFields に存在しない属性", details=[item.strip()])
            parts.append(f"{columns[m.group(1).upper()]} {(m.group(2) or 'ASC').upper()}")
        return ", ".join(parts + ["oid"])

    # --- edits --------------------------------------------------------------------------------------------

    @staticmethod
    def _json(form: dict[str, str], key: str, default: Any) -> Any:
        text = form.get(key)
        if text is None or not text.strip():
            return default
        try:
            return json.loads(text)
        except ValueError:
            raise ServiceError(f"{key} が JSON 以外") from None

    @staticmethod
    def _ids(value: Any) -> list[int]:
        if isinstance(value, list):
            return [int(v) for v in value]
        return [int(float(v)) for v in re.split(r"[,\s]+", str(value or "").strip()) if v]

    def edits(self, layer: Layer, adds: list, updates: list, deletes: list[int], rollback: bool, in_sr: int) -> dict:
        store = self.store
        warn: list[str] = []
        results: dict[str, list] = {"addResults": [], "updateResults": [], "deleteResults": []}
        failed = False
        with store.lock:
            store.db.execute("BEGIN")
            try:
                for f in adds:
                    try:
                        self._too_wide(layer, f)
                        oid = store.add(layer, f, in_sr, warn)
                        results["addResults"].append({"objectId": oid, "globalId": None, "success": True})
                    except ValueError as error:
                        failed = True
                        results["addResults"].append({"objectId": -1, "success": False, "error": {"code": 1000, "description": str(error)}})
                for f in updates:
                    oid = next((v for k, v in (f.get("attributes") or {}).items() if str(k).upper() == layer.oid.upper()), None)
                    try:
                        self._too_wide(layer, f)
                        store.update(layer, f, in_sr, warn)
                        results["updateResults"].append({"objectId": oid, "globalId": None, "success": True})
                    except LookupError:
                        failed = True
                        results["updateResults"].append({"objectId": oid, "success": False, "error": {"code": 1019, "description": "Object is missing."}})
                    except ValueError as error:
                        failed = True
                        results["updateResults"].append({"objectId": oid, "success": False, "error": {"code": 1000, "description": str(error)}})
                for oid in deletes:
                    ok = store.delete(layer, oid)
                    failed = failed or not ok
                    results["deleteResults"].append({"objectId": oid, "globalId": None, "success": ok,
                                                     **({} if ok else {"error": {"code": 1019, "description": "Object is missing."}})})
                if failed and rollback:
                    store.db.execute("ROLLBACK")
                    for key in results:
                        for r in results[key]:
                            if r.get("success"):
                                r["success"] = False
                                r["error"] = {"code": 1017, "description": "Rolled back（rollbackOnFailure）"}
                else:
                    store.db.execute("COMMIT")
            except BaseException:
                store.db.execute("ROLLBACK")
                raise
        if warn:
            self.log(f"  注意: {layer.service}/{layer.id} にない属性は無視: {', '.join(sorted(set(warn)))}")
        return results

    def apply_edits(self, layer: Layer, form: dict[str, str]) -> dict:
        rollback = form.get("rollbackOnFailure", "true").strip().lower() != "false"
        return self.edits(layer, self._json(form, "adds", []), self._json(form, "updates", []),
                          self._ids(form.get("deletes")), rollback, wkid_of(form.get("inSR") or 4326))

    def service_apply_edits(self, service: str, form: dict[str, str]) -> list:
        out = []
        rollback = form.get("rollbackOnFailure", "true").strip().lower() != "false"
        for edit in self._json(form, "edits", []):
            layer = self.store.layer(service, int(edit.get("id", 0)))
            r = self.edits(layer, edit.get("adds") or [], edit.get("updates") or [], self._ids(edit.get("deletes") or []), rollback, 4326)
            out.append({"id": layer.id, **r})
        return out

    def delete_features(self, layer: Layer, form: dict[str, str]) -> dict:
        ids = self._ids(form.get("objectIds"))
        if form.get("where", "").strip() or form.get("geometry", "").strip():
            ids += [i for i in self.query(layer, {"where": form.get("where") or "1=1", "geometry": form.get("geometry", ""),
                                                   "inSR": form.get("inSR", ""), "returnIdsOnly": "true"})["objectIds"] if i not in ids]
        return {"deleteResults": self.edits(layer, [], [], ids, False, 4326)["deleteResults"]}

    def files_of(self, layer: Layer, oid: int, low: list, form: dict[str, str], files: dict) -> Any:
        """`<oid>/attachments`, `<oid>/attachments/<id>` (the file itself: Raw), `<oid>/addAttachment`, `<oid>/deleteAttachments`."""
        if not layer.attachments:
            raise ServiceError("Layer does not support attachments.", code=400, details=[layer.name])
        if not self.store.select(layer, "oid = ?", [oid]):
            raise ServiceError("Feature not found.", code=404, details=[str(oid)])
        if low == ["attachments"]:
            return {"attachmentInfos": self.store.attached(layer, oid)}
        if len(low) == 2 and low[0] == "attachments" and low[1].isdigit():
            found = self.store.attachment(layer, oid, int(low[1]))
            if found is None:
                raise ServiceError("Attachment not found.", code=404, details=[low[1]])
            return Raw(found[2], found[1])
        if low == ["addattachment"]:
            given = files.get("attachment")
            if given is None:
                raise ServiceError("ファイルなし（multipart の attachment）", code=400)
            return {"addAttachmentResult": {"objectId": self.store.attach(layer, oid, *given), "globalId": None, "success": True}}
        if low == ["deleteattachments"]:
            return {"deleteAttachmentResults": [
                {"objectId": i, "globalId": None, "success": self.store.detach(layer, oid, i)} for i in self._ids(form.get("attachmentIds"))]}
        raise ServiceError("この操作は未対応", details=["/".join(low)])

    # --- tokens -------------------------------------------------------------------------------------------

    def check_token(self, form: dict[str, str], headers) -> None:
        if not self.token:
            return
        given = form.get("token")
        for h in ("X-Esri-Authorization", "Authorization"):
            v = headers.get(h)
            if v and v.lower().startswith("bearer "):
                given = given or v[7:].strip()
        if not given:
            raise ServiceError("Token Required", code=499)
        if given != self.token and given not in self.issued:
            raise ServiceError("Invalid token.", code=498)

    def generate_token(self, form: dict[str, str]) -> dict:
        if not form.get("username"):
            raise ServiceError("username と password が必要", code=400)
        token = secrets.token_urlsafe(24)
        self.issued.add(token)
        expiration = int(form.get("expiration") or 60)
        return {"token": token, "expires": now_ms() + expiration * 60_000, "ssl": False}

    # --- web tools (GPServer) -----------------------------------------------------------------------------

    #: Uploads and jobs kept (the oldest dropped).
    KEPT_UPLOADS, KEPT_JOBS = 50, 200

    def gp(self, service: str, tail: list, form: dict[str, str], files: dict) -> dict:
        """A web tool's pages: the service, uploads/upload, uploads/<id>(/delete), <task>, submitJob, jobs/<id>(/results/<p>, /cancel)."""
        low = [p.lower() for p in tail]
        tasks = {t: tool for (s, t), tool in self.gp_tools.items() if s == service.lower()}
        if not tasks:
            raise ServiceError("サービスなし", code=404, details=[f"{service}/GPServer"])
        if not low:
            return {"currentVersion": VERSION, "serviceDescription": "mock_esri", "tasks": sorted(t.name or k for k, t in tasks.items()),
                    "executionType": "esriExecutionTypeAsynchronous", "resultMapServerName": "", "maximumRecords": 1000}
        if low[0] == "uploads":
            return self._gp_upload(low[1:], files)
        tool = tasks.get(low[0])
        if tool is None:
            raise ServiceError("タスクなし", code=404, details=[tail[0]])
        if len(low) == 1:
            return {"name": tool.name or tail[0], "displayName": tool.label or tool.name or tail[0], "executionType": "esriExecutionTypeAsynchronous",
                    "parameters": [{"name": n, "dataType": "GPDataFile", "direction": "esriGPParameterDirectionInput"} for n in tool.files]}
        if low[1] == "submitjob" and len(low) == 2:
            return self._gp_submit(tool, form)
        if low[1] == "jobs" and len(low) >= 3:
            with self._gp_lock:
                job = self.jobs.get(tail[2])
            if job is None:
                raise ServiceError("ジョブなし", code=400, details=[tail[2]])
            rest = low[3:]
            if not rest:
                return {"jobId": tail[2], "jobStatus": job["status"], "messages": job["messages"], "inputs": {},
                        "results": {name: {"paramUrl": f"results/{name}"} for name in job["results"]}}
            if rest == ["cancel"]:
                return {"jobId": tail[2], "jobStatus": job["status"]}
            if rest[0] == "results" and len(rest) == 2:
                name = next((n for n in job["results"] if n.lower() == rest[1]), None)
                if name is None:
                    raise ServiceError("結果なし", code=400, details=[tail[-1]])
                return {"paramName": name, "dataType": "GPString", "value": job["results"][name]}
        raise ServiceError("この操作は未対応", details=["/".join(tail)])

    def _gp_upload(self, low: list, files: dict) -> dict:
        with self._gp_lock:
            if low == ["upload"]:
                given = next(iter(files.values()), None)
                if given is None:
                    raise ServiceError("ファイルなし（multipart の file）", code=400)
                item = "i" + secrets.token_hex(12)
                self.uploads[item] = given
                while len(self.uploads) > self.KEPT_UPLOADS:
                    self.uploads.pop(next(iter(self.uploads)))
                return {"success": True, "item": {"itemID": item, "itemName": given[0], "description": "", "date": now_ms(), "committed": True}}
            if len(low) in (1, 2) and low[1:] in ([], ["delete"]):
                found = self.uploads.get(low[0])
                if found is None:
                    raise ServiceError("アップロードなし", code=400, details=[low[0]])
                if low[1:] == ["delete"]:
                    del self.uploads[low[0]]
                    return {"success": True}
                return {"item": {"itemID": low[0], "itemName": found[0], "committed": True}}
        raise ServiceError("この操作は未対応", details=["uploads/" + "/".join(low)])

    def _gp_submit(self, tool: GpTool, form: dict[str, str]) -> dict:
        import tempfile

        params = {k: v for k, v in form.items() if k not in ("f", "token")}
        made = []
        try:
            for name in tool.files:
                try:
                    item = json.loads(params.get(name) or "{}").get("itemID")
                except (ValueError, AttributeError):
                    item = None
                with self._gp_lock:
                    found = self.uploads.get(item) if isinstance(item, str) else None
                if found is None:
                    raise ServiceError(f"{name} のアップロードなし", code=400)
                fd, path = tempfile.mkstemp(suffix=os.path.splitext(found[0])[1] or ".dat")
                with os.fdopen(fd, "wb") as f:
                    f.write(found[1])
                made.append(path)
                params[name] = path
            try:
                results, status, messages = dict(tool.run(params)), "esriJobSucceeded", []
            except Exception as error:  # noqa: BLE001 (the job fails with its reason, as a tool's AddError)
                results, status = {}, "esriJobFailed"
                messages = [{"type": "esriJobMessageTypeError", "description": str(error) or type(error).__name__}]
        finally:
            for path in made:
                try:
                    os.remove(path)
                except OSError:
                    pass
        job = "j" + secrets.token_hex(12)
        with self._gp_lock:
            self.jobs[job] = {"status": status, "messages": messages, "results": results}
            while len(self.jobs) > self.KEPT_JOBS:
                self.jobs.pop(next(iter(self.jobs)))
        return {"jobId": job, "jobStatus": status}

    # --- routing ------------------------------------------------------------------------------------------

    def answer(self, path: str, form: dict[str, str], headers, files: Optional[dict[str, tuple[str, bytes]]] = None) -> Any:
        """The answer of a request (`files`: a multipart POST's files, field → (file name, bytes))."""
        parts = [unquote(p) for p in path.strip("/").split("/") if p]
        low = [p.lower() for p in parts]
        if low[-1:] == ["generatetoken"]:
            return self.generate_token(form)
        if low[:5] == ["arcgis", "sharing", "rest", "content", "items"] and len(low) in (6, 7):
            # A Web Map item: its information or its data (the map's JSON). Nothing else of a portal.
            self.check_token(form, headers)
            item = self.web_maps.get(low[5])
            if item is None or len(low) == 7 and low[6] != "data":
                raise ServiceError("Item does not exist or is inaccessible.", code=400, details=[path])
            return item["data"] if len(low) == 7 else item["item"]
        if low == ["arcgis", "admin", "logs", "query"] and self.server_logs is not None:
            try:
                self.check_token(form, headers)
            except ServiceError as error:
                # (The administration's own form of an error.)
                return {"status": "error", "messages": [str(error)], "code": error.code}
            return self.logs(form)
        if low[:2] != ["arcgis", "rest"]:
            raise ServiceError("ページなし", code=404, details=[path])
        rest, low = parts[2:], low[2:]
        if low == ["info"]:
            return {"currentVersion": VERSION, "fullVersion": "11.1.0", "authInfo": {
                "isTokenBasedSecurity": bool(self.token), **({"tokenServicesUrl": "/arcgis/tokens/generateToken", "shortLivedTokenValidity": 60} if self.token else {})}}
        if low[:1] != ["services"]:
            raise ServiceError("ページなし", code=404, details=[path])
        rest, low = rest[1:], low[1:]
        self.check_token(form, headers)
        if not rest:
            return {"currentVersion": VERSION, "folders": [], "services": [{"name": s, "type": "FeatureServer"} for s in self.store.services()]}
        if len(rest) >= 2 and low[1] == "gpserver":
            return self.gp(rest[0], rest[2:], form, files or {})
        if len(rest) < 2 or low[1] not in ("featureserver", "mapserver"):
            raise ServiceError("サービスなし", code=404, details=["/".join(rest)])
        service = rest[0]
        tail, tail_low = rest[2:], low[2:]
        if not tail:
            return self.service_info(service)
        if tail_low == ["applyedits"]:
            return self.service_apply_edits(service, form)
        if tail_low == ["layers"]:
            return {"layers": [self.layer_info(l) for l in self.store.service_layers(service) if not l.is_table],
                    "tables": [self.layer_info(l) for l in self.store.service_layers(service) if l.is_table]}
        if not re.fullmatch(r"\d+", tail[0]):
            raise ServiceError("ページなし", code=404, details=[path])
        layer = self.store.layer(service, int(tail[0]))
        op = tail_low[1] if len(tail_low) > 1 else ""
        if not op:
            return self.layer_info(layer)
        if op.isdigit() and len(tail_low) > 2:
            return self.files_of(layer, int(op), tail_low[2:], form, files or {})
        if op == "query":
            return self.query(layer, form)
        if op == "applyedits":
            return self.apply_edits(layer, form)
        if op == "addfeatures":
            return {"addResults": self.edits(layer, self._json(form, "features", []), [], [], form.get("rollbackOnFailure", "true") != "false",
                                             wkid_of(form.get("inSR") or 4326))["addResults"]}
        if op == "updatefeatures":
            return {"updateResults": self.edits(layer, [], self._json(form, "features", []), [], form.get("rollbackOnFailure", "true") != "false",
                                                wkid_of(form.get("inSR") or 4326))["updateResults"]}
        if op == "deletefeatures":
            return self.delete_features(layer, form)
        raise ServiceError("この操作は未対応", details=[op])


# --- HTTP -------------------------------------------------------------------------------------------------


def make_handler(service: Service, files: str, quiet: bool = False):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "mock_esri/1"

        def log_message(self, fmt, *args):  # noqa: N802 - the base class's name
            pass

        def date_time_string(self, timestamp=None):
            return super().date_time_string(time.time() + service.clock_ahead if timestamp is None else timestamp)

        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
            self.send_header("Access-Control-Allow-Credentials", "true")
            self.send_header("Access-Control-Allow-Headers", "Authorization, X-Esri-Authorization, Content-Type, Range")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, HEAD, OPTIONS")
            self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges")

        def do_OPTIONS(self):  # noqa: N802
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_HEAD(self):  # noqa: N802
            self._handle("HEAD")

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

        def _form(self, files: Optional[dict] = None) -> dict[str, str]:
            url = urlsplit(self.path)
            form = dict(parse_qsl(url.query, keep_blank_values=True))
            if self.command == "POST":
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                kind = self.headers.get("Content-Type") or ""
                if "multipart/form-data" in kind.lower():
                    # The boundary as sent (a browser's has capitals).
                    form.update(_multipart(body, kind, files))
                elif body:
                    form.update(parse_qsl(body.decode("utf-8"), keep_blank_values=True))
            return form

        def _handle(self, method: str) -> None:
            path = urlsplit(self.path).path
            if path.startswith("/files/") or path == "/files":
                return self._file(unquote(path[len("/files/"):]), method)
            started = time.time()
            files: dict = {}
            try:
                form = self._form(files)
            except (ValueError, UnicodeDecodeError):
                form = {}
            try:
                value = service.answer(path, form, self.headers, files)
                status = 200
            except ServiceError as error:
                value = {"error": {"code": error.code, "message": str(error), "details": error.details}}
                status = 200  # ArcGIS answers errors with 200 and an error body
            except Exception as error:  # a bug of the mock: say it rather than drop the connection
                value = {"error": {"code": 500, "message": f"モックの内部エラー: {type(error).__name__}: {error}", "details": []}}
                status = 200
            raw = isinstance(value, Raw)
            body = value.data if raw else json.dumps(value, ensure_ascii=False, indent=2 if form.get("f") == "pjson" else None).encode("utf-8")
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", value.type if raw else "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(body)
            if not quiet:
                op = path.rsplit("/", 1)[-1]
                note = ""
                if isinstance(value, dict) and "error" in value:
                    note = f" → エラー {value['error']['code']}: {value['error']['message']} {' '.join(value['error']['details'])}"
                elif isinstance(value, dict) and "features" in value:
                    note = f" → {len(value['features'])} 件"
                elif isinstance(value, dict) and "addResults" in value:
                    note = " → " + " ".join(f"{k[:-7]} {len(v)}" for k, v in value.items() if v)
                where = f" where={form['where']}" if form.get("where") and op == "query" else ""
                print(f"{time.strftime('%H:%M:%S')} {method} {path}{where}{note} ({(time.time() - started) * 1000:.0f} ms)", flush=True)

        def _file(self, relative: str, method: str) -> None:
            full = os.path.realpath(os.path.join(files, relative))
            if not full.startswith(os.path.realpath(files) + os.sep) or not os.path.isfile(full):
                self.send_response(404)
                self._cors()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            size = os.path.getsize(full)
            start, end = 0, size - 1
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            partial = bool(m) and size > 0
            if partial:
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2) or 0))
                if start > end:
                    self.send_response(416)
                    self._cors()
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(206 if partial else 200)
            self._cors()
            self.send_header("Content-Type", mimetypes.guess_type(full)[0] or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            if method != "HEAD":
                with open(full, "rb") as f:
                    f.seek(start)
                    self.wfile.write(f.read(end - start + 1))

    return Handler


def _multipart(body: bytes, kind: str, files: Optional[dict] = None) -> dict[str, str]:
    """A multipart body's text fields; its files (field → (file name, bytes)) into `files` when given."""
    m = re.search(r'boundary="?([^";]+)"?', kind)
    if not m:
        return {}
    out = {}
    for part in body.split(b"--" + m.group(1).encode()):
        head, _, value = part.partition(b"\r\n\r\n")
        name = re.search(rb'name="([^"]+)"', head)
        if name and b"filename=" not in head:
            out[name.group(1).decode()] = value.rstrip(b"\r\n").decode("utf-8", "replace")
        elif name and files is not None:
            file_name = re.search(rb'filename="([^"]*)"', head)
            data = value[:-2] if value.endswith(b"\r\n") else value
            files[name.group(1).decode()] = ((file_name.group(1) if file_name else b"").decode("utf-8", "replace"), data)
    return out


# --- the data and the server -----------------------------------------------------------------------------


def load_services(store: Store, definition: dict, replace: bool = False, features: bool = True) -> int:
    """
    Defines the layers of `{"services": [{"name": …, "layers": [{…, "features": […]}]}]}`
    (and adds their features); the number of features added.
    """
    added = 0
    for s in definition.get("services") or []:
        for l in s.get("layers") or []:
            layer = store.define(s["name"], l, replace=replace)
            if features:
                for f in l.get("features") or []:
                    store.add(layer, f)
                    added += 1
    # Again once every layer is there (a rule's polygons may be of a service defined after its layer).
    store.calculate_all()
    return added


def open_data(data: str, base: str, reset: bool = False, empty: bool = False, log: Callable[[str], None] = print) -> Store:
    """
    The store of the folder `data` (mock.sqlite, its files under files/):
    the sample made on the first start (or `reset`, without its features
    when `empty`), else the sample's newer layers and fields added to what
    is kept (data kept as it is), and the URLs of an earlier base (another
    port) changed to `base`.
    """
    from . import sample

    os.makedirs(data, exist_ok=True)
    files = os.path.join(data, "files")
    store = Store(os.path.join(data, "mock.sqlite"))
    if reset:
        store.drop_all()
    if not store.layers:
        added = load_services(store, sample.services(files, base, with_features=not empty))
        sample.write_images(files)
        store.meta("created", str(now_ms()))
        store.meta("base", base)
        log(f"サンプルデータを作成（{added} 件）: {store.path}")
        return store
    # New layers of the sample (a newer version of the plugin) are added, kept data is left as it is.
    for s in sample.services(files, base, with_features=False)["services"]:
        for l in s["layers"]:
            old = store.layers.get((s["name"].lower(), int(l.get("id", 0))))
            if old is None:
                store.define(s["name"], l)
                log(f"レイヤーを追加: {s['name']}/FeatureServer/{l.get('id', 0)}")
                continue
            # New fields of the sample (the tracking fields …) are added as columns, new attribute rules kept.
            have = {f["name"].lower() for f in old.fields}
            missing = {n: v for n, v in l["fields"].items() if n.lower() not in have}
            rules = l.get("attributeRules") if l.get("attributeRules") and not old.rules else None
            if missing or rules:
                definition = old.definition()
                store.define(s["name"], {**definition, "fields": {**definition["fields"], **missing},
                                         **({"attributeRules": rules} if rules else {})})
                if missing:
                    log(f"属性を追加: {s['name']}/FeatureServer/{l.get('id', 0)}（{', '.join(missing)}）")
                if rules:
                    log(f"属性ルールを追加: {s['name']}/FeatureServer/{l.get('id', 0)}（{', '.join(r['field'] for r in rules)}）")
    store.calculate_all()
    rebase(store, base)
    return store


def rebase(store: Store, base: str) -> int:
    """
    The URLs the features hold (the catalog's COG_URL: `<base>/files/…`)
    moved to `base` when the server answers at another address than when
    they were written (another port); how many values changed.
    """
    old = store.meta("base")
    if old == base:
        return 0
    changed = 0
    if old:
        with store.lock:
            for layer in store.layers.values():
                for f in layer.fields:
                    if f["type"] != "esriFieldTypeString":
                        continue
                    column = q(f["name"])
                    cur = store.db.execute(f"UPDATE {layer.table} SET {column} = ? || substr({column}, ?) WHERE substr({column}, 1, ?) = ?",
                                           (base, len(old) + 1, len(old), old))
                    changed += cur.rowcount
    store.meta("base", base)
    return changed


class TrainingServer:
    """
    The server on 127.0.0.1 in a thread of its own (練習モード, inside QGIS):
    `start()` answers at the port asked for (or any free one when it is
    taken), `stop()` ends it. Never on another address: nothing outside this
    computer reaches it.
    """

    def __init__(self, data: str, token: Optional[str] = None):
        self.data = data
        self.token = token
        self.store: Optional[Store] = None
        self.httpd: Optional[LocalServer] = None
        self.thread: Optional[threading.Thread] = None
        self.base = ""

    @property
    def files(self) -> str:
        return os.path.join(self.data, "files")

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def start(self, port: int = 0, reset: bool = False, log: Callable[[str], None] = lambda _text: None) -> str:
        """Starts answering (the data made first when there is none); its base URL (http://127.0.0.1:<port>)."""
        if self.httpd is not None:
            return self.base
        # The port first (the data's URLs carry it), the data once it is known; nothing is asked before serve_forever.
        service = Service(None, self.token, log=log)  # type: ignore[arg-type]
        httpd = None
        for p in ([port] if port else []) + [0]:
            try:
                httpd = LocalServer(("127.0.0.1", p), make_handler(service, self.files, quiet=True))
                break
            except OSError:
                continue
        if httpd is None:
            raise OSError("練習用のサーバーの開始に失敗（この PC 内の通信に使用するポートを開けない）［E110］")
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        try:
            store = open_data(self.data, base, reset=reset, log=log)
        except Exception:
            httpd.server_close()
            raise
        service.store = store
        self.store, self.httpd, self.base = store, httpd, base
        self.thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, name="mikage-training", daemon=True)
        self.thread.start()
        return base

    @property
    def port(self) -> int:
        return self.httpd.server_address[1] if self.httpd is not None else 0

    def stop(self) -> None:
        httpd, thread, store = self.httpd, self.thread, self.store
        self.httpd = self.thread = self.store = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
            # QGIS keeps its connections: 練習モード begun again on this port went on with this one's data, closed.
            httpd.drop_connections()
        if thread is not None:
            thread.join(5)
        if store is not None:
            store.close()
