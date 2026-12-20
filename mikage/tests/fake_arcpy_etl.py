"""
ArcPy の、空間 ETL の実行部 (core/spatial_etl.py) が使うところだけ。データは辞書で持つ:
path → {"shape": "Point"|"Polygon"|None, "fields": [Field], "rows": [dict], "wkid": int}.

形は点と四角だけ (Geom): 交差・内側・距離はそれで足りる。座標はそのまま m とみなす。
編集のセッション (da.Editor) は、例外で抜けるとそのワークスペースの表を入る前に戻す。
"""
from __future__ import annotations

import contextlib
import copy
import csv
import datetime as dt
import importlib.machinery
import importlib.util
import json
import math
import os
import re
import sys
from types import SimpleNamespace

SHAPES = {"POINT": "Point", "POLYGON": "Polygon", "POLYLINE": "Polyline", "MULTIPOINT": "Multipoint"}
ADD_TYPES = {"TEXT": "String", "LONG": "Integer", "SHORT": "SmallInteger", "DOUBLE": "Double", "FLOAT": "Single",
             "DATE": "Date", "BIGINTEGER": "BigInteger"}


def field(name, type_="String", length=None, alias=None):
    return SimpleNamespace(name=name, type=type_, aliasName=alias or name, length=length or (255 if type_ == "String" else 8),
                           editable=type_ not in ("OID", "Geometry"))


class Geom:
    """A point (x, y) or a box (x0, y0, x1, y1)."""

    def __init__(self, kind, coords):
        self.kind, self.coords = kind, tuple(float(c) for c in coords)

    @classmethod
    def point(cls, x, y):
        return cls("point", (x, y))

    @classmethod
    def box(cls, x0, y0, x1, y1):
        return cls("box", (x0, y0, x1, y1))

    @property
    def bbox(self):
        c = self.coords
        return c + c if self.kind == "point" else c

    @property
    def centroid(self):
        x0, y0, x1, y1 = self.bbox
        return SimpleNamespace(X=(x0 + x1) / 2, Y=(y0 + y1) / 2)

    labelPoint = centroid  # noqa: N815 (ArcPy's name)

    @property
    def WKT(self):  # noqa: N802
        return f"{self.kind.upper()} {self.coords}"

    def projectAs(self, sr):  # noqa: N802
        return self

    @property
    def __geo_interface__(self):
        if self.kind == "point":
            return {"type": "Point", "coordinates": list(self.coords)}
        x0, y0, x1, y1 = self.coords
        return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}

    def distance(self, other):
        a, b = self.bbox, other.bbox
        dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
        dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
        return math.hypot(dx, dy)

    def within(self, other):
        a, b = self.bbox, other.bbox
        return b[0] <= a[0] and b[1] <= a[1] and a[2] <= b[2] and a[3] <= b[3]

    def __eq__(self, other):
        return isinstance(other, Geom) and (self.kind, self.coords) == (other.kind, other.coords)

    def __hash__(self):
        return hash((self.kind, self.coords))


class Parameter:
    def __init__(self, displayName, name, datatype, parameterType, direction):  # noqa: N803
        self.displayName, self.name, self.datatype = displayName, name, datatype
        self.parameterType, self.direction = parameterType, direction
        self.value = None
        self.filter = SimpleNamespace(type=None, list=[])


class FieldMap:
    def __init__(self, arcpy):
        self._a = arcpy
        self.inputs = []
        self._out = None
        self.mergeRule = "First"
        self.joinDelimiter = ""

    def addInputField(self, path, name):  # noqa: N802
        f = self._a._field(path, name)
        self.inputs.append((path, f.name))
        if self._out is None:
            self._out = copy.copy(f)

    @property
    def outputField(self):  # noqa: N802
        return copy.copy(self._out)

    @outputField.setter
    def outputField(self, f):  # noqa: N802
        self._out = copy.copy(f)


class FieldMappings:
    def __init__(self, arcpy):
        self._a = arcpy
        self.maps = []

    def addTable(self, path):  # noqa: N802
        for f in self._a.ListFields(path):
            if f.type not in ("OID", "Geometry"):
                fm = FieldMap(self._a)
                fm.addInputField(path, f.name)
                self.maps.append(fm)

    def addFieldMap(self, fm):  # noqa: N802
        self.maps.append(fm)


class ExecuteError(Exception):
    pass


class FakeArcpy:
    ExecuteError = ExecuteError

    def __init__(self):
        self.data: dict = {}
        self.calls: list = []
        self.messages: list = []
        self.versioned: set = set()
        self.env = SimpleNamespace(overwriteOutput=False, scratchFolder=None, outputCoordinateSystem=None, workspace=None)
        #: (path, after n rows) → an InsertCursor on that path fails after n rows (to see an edit undone).
        self.fail_insert: dict = {}
        self.analysis_result = {"messages": {}, "warnings": {}, "errors": {}}
        self.edits: list = []
        self.dry_seen = None
        self.management = SimpleNamespace(
            GetCount=self._count, CreateFeatureclass=self._create_fc, CreateTable=self._create_table, AddField=self._add_field,
            CalculateField=self._calculate, DeleteField=self._delete_field, Merge=self._merge, Delete=self._delete,
            XYTableToPoint=self._xy, CreateFileGDB=self._create_gdb)
        self.conversion = SimpleNamespace(
            ExportFeatures=self._export, ExportTable=self._export, TableToExcel=self._to_file, FeaturesToJSON=self._to_json,
            ExcelToTable=self._from_excel, JSONToFeatures=self._from_json)
        self.analysis = SimpleNamespace(PairwiseBuffer=self._buffer, PairwiseClip=self._clip, PairwiseDissolve=self._dissolve,
                                        Statistics=self._statistics, SpatialJoin=self._spatial_join)
        self.da = SimpleNamespace(SearchCursor=self._search, InsertCursor=self._insert, UpdateCursor=self._update,
                                  Editor=self._editor)
        self.server = SimpleNamespace(StageService=self._stage)

    # data

    def add(self, path, shape, fields, rows, wkid=4326):
        self.data[path] = {"shape": shape, "wkid": wkid if shape else None,
                           "fields": [field("OBJECTID", "OID")] + ([field("SHAPE", "Geometry")] if shape else []) + list(fields),
                           "rows": []}
        for r in rows:
            self._new_row(path, r)

    def rows(self, path, *names):
        return [tuple(r.get(n) for n in names) if names else dict(r) for r in self.data[path]["rows"]]

    def _new_row(self, path, values):
        t = self.data[path]
        row = {"OBJECTID": max([r["OBJECTID"] for r in t["rows"]] or [0]) + 1}
        names = {f.name.upper(): f.name for f in t["fields"]}
        for k, v in values.items():
            if k.upper() not in names:
                raise RuntimeError(f"Cannot find field '{k}'")
            row[names[k.upper()]] = v
        t["rows"].append(row)
        return row

    def _t(self, path):
        if path not in self.data:
            raise RuntimeError(f"ERROR 000732: Dataset {path} does not exist or is not supported")
        return self.data[path]

    def _field(self, path, name):
        for f in self._t(path)["fields"]:
            if f.name.upper() == str(name).upper():
                return f
        raise RuntimeError(f"Cannot find field '{name}'")

    def _join(self, ws, name):
        return ws + "\\" + name if ws == "memory" else os.path.join(ws, name)

    # ArcPy

    def Exists(self, path):  # noqa: N802
        return path in self.data or os.path.exists(path)

    def Describe(self, path):  # noqa: N802
        t = self._t(path)
        return SimpleNamespace(shapeType=t["shape"], spatialReference=self.SpatialReference(t["wkid"]) if t["shape"] else None,
                               isVersioned=path in self.versioned, hasZ=False, hasM=False,
                               dataType="FeatureClass" if t["shape"] else "Table")

    def ListFields(self, path):  # noqa: N802
        return list(self._t(path)["fields"])

    def SpatialReference(self, wkid):  # noqa: N802
        return SimpleNamespace(factoryCode=wkid)

    def PointGeometry(self, point, sr=None):  # noqa: N802
        return Geom.point(point.X, point.Y)

    def FieldMappings(self):  # noqa: N802
        return FieldMappings(self)

    def FieldMap(self):  # noqa: N802
        return FieldMap(self)

    def GetMessages(self, severity=0):  # noqa: N802
        return ""

    def AddMessage(self, m):  # noqa: N802
        self.messages.append(m)

    def AddError(self, m):  # noqa: N802
        self.messages.append("ERROR " + m)

    def Parameter(self, **kw):  # noqa: N802
        return Parameter(**kw)

    @contextlib.contextmanager
    def EnvManager(self, **kw):  # noqa: N802
        old = {k: getattr(self.env, k, None) for k in kw}
        for k, v in kw.items():
            setattr(self.env, k, v)
        try:
            yield
        finally:
            for k, v in old.items():
                setattr(self.env, k, v)

    def ListFeatureClasses(self, feature_dataset=None):  # noqa: N802
        ws = self.env.workspace if not feature_dataset else os.path.join(self.env.workspace, feature_dataset)
        return [os.path.basename(p) for p, t in self.data.items() if os.path.dirname(p) == ws and t["shape"]]

    def ListTables(self):  # noqa: N802
        return [os.path.basename(p) for p, t in self.data.items() if os.path.dirname(p) == self.env.workspace and not t["shape"]]

    def ListDatasets(self, feature_type=None):  # noqa: N802
        return []

    # management

    def _count(self, path):
        return [str(len(self._t(path)["rows"]))]

    def _template_fields(self, template):
        if not template:
            return []
        return [copy.copy(f) for f in self._t(template)["fields"] if f.type not in ("OID", "Geometry")]

    def _create_fc(self, ws, name, geometry_type, template=None, spatial_reference=None, has_m=None, has_z=None):
        self.calls.append(("CreateFeatureclass", name, geometry_type))
        self.add(self._join(ws, name), SHAPES[geometry_type], self._template_fields(template), [],
                 spatial_reference.factoryCode if spatial_reference else 4326)

    def _create_table(self, ws, name, template=None):
        self.calls.append(("CreateTable", name))
        self.add(self._join(ws, name), None, self._template_fields(template), [])

    def _add_field(self, path, name, type_, field_length=None, field_alias=None):
        self.calls.append(("AddField", path, name, type_))
        self._t(path)["fields"].append(field(name, ADD_TYPES.get(type_, type_), field_length, field_alias))

    def _calculate(self, path, name, expression, expression_type, field_type=None):
        self.calls.append(("CalculateField", path, name, expression, expression_type, field_type))
        assert expression_type == "ARCADE"
        if not any(f.name.upper() == name.upper() for f in self._t(path)["fields"]):
            self._add_field(path, name, field_type)
        py = re.sub(r"\$feature\.(\w+)", r'_r.get("\1")', expression)
        py = re.sub(r"Date\((\d+), (\d+), (\d+), (\d+), (\d+), (\d+)\)",
                    lambda m: f"_dt({m[1]}, {int(m[2]) + 1}, {m[3]}, {m[4]}, {m[5]}, {m[6]})", py)
        for r in self._t(path)["rows"]:
            r[self._field(path, name).name] = eval(py, {"_dt": dt.datetime, "__builtins__": {}}, {"_r": r})  # noqa: S307

    def _delete_field(self, path, names):
        drop = {n.upper() for n in (names if isinstance(names, list) else [names])}
        t = self._t(path)
        t["fields"] = [f for f in t["fields"] if f.name.upper() not in drop]
        for r in t["rows"]:
            for k in [k for k in r if k.upper() in drop]:
                del r[k]

    def _merge(self, inputs, out):
        self.calls.append(("Merge", tuple(inputs), out))
        first = self._t(inputs[0])
        fields, seen = [], set()
        for p in inputs:
            for f in self._t(p)["fields"]:
                if f.type not in ("OID", "Geometry") and f.name.upper() not in seen:
                    seen.add(f.name.upper())
                    fields.append(copy.copy(f))
        self.add(out, first["shape"], fields, [], first["wkid"])
        for p in inputs:
            for r in self._t(p)["rows"]:
                self._new_row(out, {k: v for k, v in r.items() if k != "OBJECTID"})

    def _delete(self, path):
        self.data.pop(path, None)

    def _xy(self, src, out, x, y, z=None, sr=None):
        self.calls.append(("XYTableToPoint", src, out, x, y, z, sr.factoryCode))
        self.add(out, "Point", self._template_fields(src), [], sr.factoryCode)
        for r in self._t(src)["rows"]:
            v = {k: val for k, val in r.items() if k != "OBJECTID"}
            v["SHAPE"] = Geom.point(float(r[x]), float(r[y]))
            self._new_row(out, v)

    def _create_gdb(self, folder, name):
        self.calls.append(("CreateFileGDB", folder, name))
        os.makedirs(os.path.join(folder, name), exist_ok=True)

    # conversion

    def _where(self, clause):
        if not clause:
            return lambda r: True
        expr = re.sub(r"TIMESTAMP\s+'([^']*)'", lambda m: f"_ts('{m.group(1)}')", clause)
        parts = re.split(r"('(?:[^']|'')*')", expr)
        out = []
        for k, part in enumerate(parts):
            if k % 2:
                out.append(repr(part[1:-1].replace("''", "'")))
                continue
            part = part.replace("<>", "!=")
            part = re.sub(r"(?<![<>!=])=(?!=)", "==", part)
            part = re.sub(r"\bIS\s+NOT\s+NULL\b", " is not None", part, flags=re.I)
            part = re.sub(r"\bIS\s+NULL\b", " is None", part, flags=re.I)
            part = re.sub(r"\b(AND|OR|NOT)\b", lambda m: " " + m.group(1).lower() + " ", part)
            part = re.sub(r"\b([A-Za-z_][A-Za-z0-9_]*)\b(?!\s*\()",
                          lambda m: m.group(1) if m.group(1) in ("and", "or", "not", "is", "None") else f'_r.get("{m.group(1)}")', part)
            out.append(part)
        code = "".join(out)

        def ok(r):
            try:
                return bool(eval(code, {"_ts": lambda s: dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S"),  # noqa: S307
                                        "__builtins__": {}}, {"_r": r}))
            except TypeError:
                return False
        return ok

    def _export(self, src, out, where_clause=None, field_mapping=None, **kw):
        self.calls.append(("Export", src, out, where_clause))
        t = self._t(src)
        keep = self._where(where_clause)
        rows = [r for r in t["rows"] if keep(r)]
        if os.path.splitext(out)[1].lower() in (".csv", ".shp", ".xlsx"):
            return self._write_file(out, t, rows)
        if field_mapping is not None:
            fields, getters = [], []
            for fm in field_mapping.maps:
                o = fm.outputField
                fields.append(field(o.name, o.type, getattr(o, "length", None), o.aliasName))
                path, name = fm.inputs[0]
                conv = {"Integer": int, "SmallInteger": int, "Double": float, "Single": float, "String": str}.get(o.type)
                getters.append((o.name, name, conv))
        else:
            fields = [copy.copy(f) for f in t["fields"] if f.type not in ("OID", "Geometry")]
            getters = [(f.name, f.name, None) for f in fields]
        wkid = self.env.outputCoordinateSystem.factoryCode if self.env.outputCoordinateSystem and t["shape"] else t["wkid"]
        self.add(out, t["shape"], fields, [], wkid)
        for r in rows:
            v = {o: (conv(r.get(i)) if conv and r.get(i) is not None else r.get(i)) for o, i, conv in getters}
            if t["shape"]:
                v["SHAPE"] = r.get("SHAPE")
            self._new_row(out, v)

    def _write_file(self, out, t, rows):
        names = [f.name for f in t["fields"] if f.type not in ("OID", "Geometry")]
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(names)
            for r in rows:
                w.writerow([r.get(n) for n in names])
        if out.lower().endswith(".shp"):
            for ext in (".shx", ".dbf", ".prj"):
                with open(out[:-4] + ext, "w") as f:
                    f.write("x")

    def _to_file(self, src, out):
        self.calls.append(("TableToExcel", src, out))
        self._write_file(out, self._t(src), self._t(src)["rows"])

    def _to_json(self, src, out, geoJSON=None, outputToWGS84=None):  # noqa: N803
        self.calls.append(("FeaturesToJSON", src, out, geoJSON, outputToWGS84))
        t = self._t(src)
        feats = [{"type": "Feature", "geometry": r["SHAPE"].__geo_interface__ if r.get("SHAPE") else None,
                  "properties": {k: v for k, v in r.items() if k not in ("SHAPE",)}} for r in t["rows"]]
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"type": "FeatureCollection", "features": feats}, f, default=str)

    def _from_excel(self, path, out, sheet=None):
        self.calls.append(("ExcelToTable", path, out, sheet))
        with open(path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        self.add(out, None, [field(n) for n in (rows[0] if rows else [])], [])
        for r in rows:
            self._new_row(out, r)

    def _from_json(self, path, out, geometry_type="POINT"):
        self.calls.append(("JSONToFeatures", path, out, geometry_type))
        with open(path, encoding="utf-8") as f:
            feats = json.load(f)["features"]
        names = list(feats[0]["properties"]) if feats else []
        self.add(out, SHAPES[geometry_type], [field(n) for n in names], [])
        for ft in feats:
            self._new_row(out, dict(ft["properties"], SHAPE=Geom.point(*ft["geometry"]["coordinates"])))

    # analysis

    def _copy_rows(self, src, out, shape=None, fields=None):
        t = self._t(src)
        self.add(out, shape or t["shape"], fields if fields is not None else self._template_fields(src), [], t["wkid"])
        return t

    def _buffer(self, src, out, distance, dissolve_option="NONE"):
        self.calls.append(("PairwiseBuffer", src, out, distance, dissolve_option))
        d = float(distance.split()[0])
        t = self._copy_rows(src, out, "Polygon")
        for r in t["rows"]:
            x0, y0, x1, y1 = r["SHAPE"].bbox
            self._new_row(out, dict({k: v for k, v in r.items() if k != "OBJECTID"}, SHAPE=Geom.box(x0 - d, y0 - d, x1 + d, y1 + d)))

    def _clip(self, src, clip, out):
        self.calls.append(("PairwiseClip", src, clip, out))
        t = self._copy_rows(src, out)
        shapes = [r["SHAPE"] for r in self._t(clip)["rows"]]
        for r in t["rows"]:
            if any(r["SHAPE"].distance(s) == 0 for s in shapes):
                self._new_row(out, {k: v for k, v in r.items() if k != "OBJECTID"})

    def _groups(self, rows, keys):
        groups: dict = {}
        for r in rows:
            groups.setdefault(tuple(r.get(k) for k in keys), []).append(r)
        return groups

    def _stat(self, stat, values):
        vals = [v for v in values if v is not None]
        return {"SUM": lambda: sum(vals), "COUNT": lambda: len(vals), "MEAN": lambda: sum(vals) / len(vals) if vals else None,
                "MIN": lambda: min(vals) if vals else None, "MAX": lambda: max(vals) if vals else None,
                "FIRST": lambda: values[0] if values else None, "LAST": lambda: values[-1] if values else None}[stat]()

    def _dissolve(self, src, out, fields=None, stats=None, multi_part="MULTI_PART"):
        self.calls.append(("PairwiseDissolve", src, out, fields, stats))
        t = self._t(src)
        keys = fields or []
        self.add(out, "Polygon", [copy.copy(self._field(src, k)) for k in keys]
                 + [field(f"{s}_{f}", "Double") for f, s in stats or []], [], t["wkid"])
        for key, rows in self._groups(t["rows"], keys).items():
            boxes = [r["SHAPE"].bbox for r in rows]
            shape = Geom.box(min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
            v = dict(zip(keys, key), SHAPE=shape)
            for f, s in stats or []:
                v[f"{s}_{f}"] = self._stat(s, [r.get(f) for r in rows])
            self._new_row(out, v)

    def _statistics(self, src, out, stats=None, case=None):
        self.calls.append(("Statistics", src, out, stats, case))
        t = self._t(src)
        keys = case or []
        self.add(out, None, [copy.copy(self._field(src, k)) for k in keys] + [field("FREQUENCY", "Integer")]
                 + [field(f"{s}_{f}", "Double") for f, s in stats or []], [])
        for key, rows in self._groups(t["rows"], keys).items():
            v = dict(zip(keys, key), FREQUENCY=len(rows))
            for f, s in stats or []:
                v[f"{s}_{f}"] = self._stat(s, [r.get(f) for r in rows])
            self._new_row(out, v)

    def _spatial_join(self, target, join, out, join_operation="JOIN_ONE_TO_ONE", join_type="KEEP_ALL", field_mapping=None,
                      match_option="INTERSECT", search_radius=None, distance_field_name=None):
        self.calls.append(("SpatialJoin", target, join, out, join_operation, join_type, match_option, search_radius,
                           distance_field_name))
        t, j = self._t(target), self._t(join)
        r = float(search_radius.split()[0]) if search_radius else None
        many = join_operation == "JOIN_ONE_TO_MANY"
        fields = [field("Join_Count", "Integer"), field("TARGET_FID", "Integer")] + ([field("JOIN_FID", "Integer")] if many else [])
        maps = field_mapping.maps if field_mapping else []
        for fm in maps:
            o = fm.outputField
            fields.append(field(o.name, o.type, getattr(o, "length", None)))
        if distance_field_name:
            fields.append(field(distance_field_name, "Double"))
        self.add(out, t["shape"], fields, [], t["wkid"])

        def hit(a, b):
            if match_option == "INTERSECT":
                return a.distance(b) <= (r or 0)
            if match_option == "WITHIN":
                return a.within(b)
            if match_option == "CONTAINS":
                return b.within(a)
            if match_option == "WITHIN_A_DISTANCE":
                return a.distance(b) <= r
            raise AssertionError(match_option)

        for tr in t["rows"]:
            if match_option == "CLOSEST":
                cands = sorted(j["rows"], key=lambda jr: tr["SHAPE"].distance(jr["SHAPE"]))
                found = [c for c in cands[:1] if r is None or tr["SHAPE"].distance(c["SHAPE"]) <= r]
            else:
                found = [jr for jr in j["rows"] if hit(tr["SHAPE"], jr["SHAPE"])]
            if not found and join_type == "KEEP_COMMON":
                continue

            def values(rows):
                v = {}
                for fm in maps:
                    path, name = fm.inputs[0]
                    o = fm.outputField
                    if path == target:
                        v[o.name] = tr.get(name)
                    elif fm.mergeRule == "Count":
                        v[o.name] = len([x for x in rows if x.get(name) is not None])
                    elif fm.mergeRule == "Join":
                        v[o.name] = fm.joinDelimiter.join(str(x.get(name)) for x in rows if x.get(name) is not None)
                    elif fm.mergeRule in ("Sum", "Mean", "Min", "Max", "First", "Last"):
                        v[o.name] = self._stat(fm.mergeRule.upper(), [x.get(name) for x in rows]) if rows else None
                    else:
                        raise AssertionError(fm.mergeRule)
                return v

            base = {"TARGET_FID": tr["OBJECTID"], "SHAPE": tr["SHAPE"]}
            if many:
                for jr in found or [None]:
                    v = dict(base, Join_Count=1 if jr else 0, JOIN_FID=jr["OBJECTID"] if jr else -1, **values([jr] if jr else []))
                    self._new_row(out, v)
            else:
                v = dict(base, Join_Count=len(found), **values(found))
                if distance_field_name:
                    v[distance_field_name] = tr["SHAPE"].distance(found[0]["SHAPE"]) if found else -1
                self._new_row(out, v)

    # cursors

    def _getter(self, path, col):
        if col == "SHAPE@":
            return lambda r: r.get("SHAPE")
        if col == "SHAPE@WKT":
            return lambda r: r["SHAPE"].WKT if r.get("SHAPE") else None
        if col == "OID@":
            return lambda r: r["OBJECTID"]
        name = self._field(path, col).name
        return lambda r: r.get(name)

    def _key_of(self, path, col):
        return "SHAPE" if col.startswith("SHAPE@") else "OBJECTID" if col == "OID@" else self._field(path, col).name

    def _search(self, path, cols, where=None):
        t = self._t(path)
        getters = [self._getter(path, c) for c in cols]
        keep = self._where(where)
        rows = [tuple(g(r) for g in getters) for r in t["rows"] if keep(r)]
        return _Cursor(iter(rows))

    def _insert(self, path, cols):
        keys = [self._key_of(path, c) for c in cols]
        fail_after = self.fail_insert.get(path)
        arcpy = self

        class Ins(_Cursor):
            n = 0

            def insertRow(self, values):  # noqa: N802
                if fail_after is not None and Ins.n >= fail_after:
                    raise RuntimeError("ERROR 999999: insert failed (test)")
                assert len(values) == len(keys), (values, keys)
                arcpy._new_row(path, dict(zip(keys, values)))
                Ins.n += 1
        return Ins(iter(()))

    def _update(self, path, cols, where=None):
        t = self._t(path)
        keys = [self._key_of(path, c) for c in cols]
        getters = [self._getter(path, c) for c in cols]
        keep = self._where(where)
        rows = [r for r in t["rows"] if keep(r)]
        state = {"row": None}

        def gen():
            for r in rows:
                state["row"] = r
                yield [g(r) for g in getters]

        class Upd(_Cursor):
            def updateRow(self, values):  # noqa: N802
                for k, v in zip(keys, values):
                    state["row"][k] = v

            def deleteRow(self):  # noqa: N802
                t["rows"].remove(state["row"])
        return Upd(gen())

    @contextlib.contextmanager
    def _editor(self, ws, multiuser_mode=False):
        self.edits.append((ws, multiuser_mode))
        saved = {p: copy.deepcopy(t) for p, t in self.data.items() if p.startswith(ws)}
        try:
            yield SimpleNamespace()
        except Exception:
            for p, t in saved.items():
                self.data[p] = t
            raise

    # publishing

    def ImportToolbox(self, path):  # noqa: N802
        """Loads the .pyt with this ArcPy and gives back its tool (run as a geoprocessing tool: parameters, then execute)."""
        here = os.path.dirname(path)
        for m in ("spatial_etl", "etl_pipeline"):
            sys.modules.pop(m, None)
        old_arcpy = sys.modules.get("arcpy")
        sys.modules["arcpy"] = self
        try:
            loader = importlib.machinery.SourceFileLoader("mikage_etl_pyt", path)
            spec = importlib.util.spec_from_loader("mikage_etl_pyt", loader)
            mod = importlib.util.module_from_spec(spec)
            loader.exec_module(mod)
        finally:
            if old_arcpy is None:
                sys.modules.pop("arcpy", None)
            else:
                sys.modules["arcpy"] = old_arcpy
        self.toolbox = mod.Toolbox()
        arcpy = self

        def run(**given):
            tool = mod.Run()
            params = tool.getParameterInfo()
            for p in params:
                if p.name in given:
                    p.value = given[p.name]
            arcpy.dry_seen = os.environ.get("MIKAGE_ETL_DRY")
            old = sys.modules.get("arcpy")
            sys.modules["arcpy"] = arcpy
            try:
                tool.execute(params, None)
            finally:
                if old is None:
                    sys.modules.pop("arcpy", None)
                else:
                    sys.modules["arcpy"] = old
                if here in sys.path:
                    sys.path.remove(here)
                for m in ("spatial_etl", "etl_pipeline"):
                    sys.modules.pop(m, None)
            return SimpleNamespace(tool=tool, params=params)
        return SimpleNamespace(Run=run)

    def CreateGPSDDraft(self, result, out_sddraft, service_name, **kw):  # noqa: N802
        self.calls.append(("CreateGPSDDraft", service_name, kw))
        self.gp_result = result
        with open(out_sddraft, "w", encoding="utf-8") as f:
            f.write("<?xml version=\"1.0\" encoding=\"utf-8\"?><SVCManifest><Name>" + service_name + "</Name>"
                    "<Type>esriServiceDefinitionType_New</Type><State>esriSDState_Draft</State>"
                    "<Resources><SVCResource><Type>esriServiceDefinitionType_New</Type></SVCResource></Resources></SVCManifest>")
        return self.analysis_result

    def _stage(self, sddraft, sd):
        self.calls.append(("StageService", sddraft, sd))
        with open(sddraft, encoding="utf-8") as f, open(sd, "w", encoding="utf-8") as out:
            out.write(f.read())


class _Cursor:
    def __init__(self, it):
        self._it = it

    def __iter__(self):
        return self._it

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def sample_data(arcpy, sde="C:/gis/owner.sde"):
    """観測の点 6 つ（1 つは同じ OBS_ID の重複）、地域の四角 2 つ、種類の表、書く先の表 (TBL_OUT, 古い行 2 つ)."""
    j = lambda n: os.path.join(sde, n)  # noqa: E731
    at = dt.datetime(2026, 12, 20, 9, 0)
    arcpy.add(j("TBL_OBSERVATION"), "Point",
              [field("OBS_ID"), field("KIND"), field("OBSERVED_AT", "Date"), field("COUNT_N", "Integer")],
              [{"OBS_ID": "A1", "KIND": "SHIP", "OBSERVED_AT": at - dt.timedelta(days=1), "COUNT_N": 2, "SHAPE": Geom.point(5, 5)},
               {"OBS_ID": "A2", "KIND": "CAR", "OBSERVED_AT": at - dt.timedelta(days=2), "COUNT_N": 3, "SHAPE": Geom.point(15, 5)},
               {"OBS_ID": "A2", "KIND": "CAR", "OBSERVED_AT": at - dt.timedelta(days=2), "COUNT_N": 3, "SHAPE": Geom.point(15, 5)},
               {"OBS_ID": "A3", "KIND": "SHIP", "OBSERVED_AT": at - dt.timedelta(days=3), "COUNT_N": 1, "SHAPE": Geom.point(50, 50)},
               {"OBS_ID": "A4", "KIND": "PLANE", "OBSERVED_AT": at - dt.timedelta(days=30), "COUNT_N": 9, "SHAPE": Geom.point(6, 6)},
               {"OBS_ID": "A5", "KIND": "UNKNOWN", "OBSERVED_AT": at - dt.timedelta(hours=5), "COUNT_N": 4, "SHAPE": Geom.point(8, 2)}])
    arcpy.add(j("TBL_AREA"), "Polygon", [field("AREA_NAME")],
              [{"AREA_NAME": "北", "SHAPE": Geom.box(0, 0, 10, 10)}, {"AREA_NAME": "南", "SHAPE": Geom.box(10, 0, 20, 10)}])
    arcpy.add(j("TBL_KIND"), None, [field("KIND"), field("KIND_NAME")],
              [{"KIND": "SHIP", "KIND_NAME": "船"}, {"KIND": "CAR", "KIND_NAME": "車"}, {"KIND": "PLANE", "KIND_NAME": "航空機"}])
    arcpy.add(j("TBL_OUT"), "Point", [field("OBS_ID"), field("KIND_NAME"), field("AREA_NAME")],
              [{"OBS_ID": "OLD1", "KIND_NAME": "古い", "SHAPE": Geom.point(0, 0)},
               {"OBS_ID": "A1", "KIND_NAME": "古い", "SHAPE": Geom.point(0, 0)}])
    return at
