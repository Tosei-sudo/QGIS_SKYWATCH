"""
見通しの Esri テーブル (tsudo, 2026-11-29: 「すべて作業して」; the 見通し design's
tables): where the settings file's `sight` points, and the rows read and
written.

- TBL_BUILDING_OPENING (lines, written): the openings (口) — a door, a window,
  the gap under the eaves — on a wall: a line of two points along it (its
  width), the azimuth it faces out, its bottom and top above the ground, and
  whether it is open (開・閉・不明, with when and how that was seen).
- TBL_SIGHT_TARGET (points, written): the points to see inside, their height,
  the opening they are seen through, and the obstacle typed in where there
  are no buildings.
- TBL_BUILDING (polygons, read here; the building ledger, core/buildings.py):
  footprints and heights, raised to boxes where there is no 3D. A building whose state is
  解体済み is left out, its 3D too; a 3D building whose height in the ledger
  is not the 3D's own has its eaves and roof moved up or down by the
  difference (tsudo 2026-11-29: 軒と屋根を上げ下げする), its roof's shape and
  the holes in its walls kept.
- TBL_BUILDING_3D (multipatch, read): the buildings' own faces (LOD1–3; an
  LOD3's doors and windows are holes in its walls, openings without a row).
- A building whose roof's shape is in the ledger (ROOF_SHAPE; tsudo
  2026-11-30 「じゃおすすめで」: 数値で形を作る) is made from its numbers
  (core/building_shape.py) in the place of its 3D row: its roof, its walls up
  to it and its openings' rows as holes in them, so that what was put right
  counts at once.
- TBL_BUILDING_AREA_LINK (table, read): which named areas (TBL_NAMED_AREA)
  each building is linked to, and how (所属・隣接・関連): a building may be in
  several (a base in a port), a row each (tsudo 2026-11-29).

The settings file's `buildings` (the ledger) gives the footprints, the 3D,
the links and the openings (core/config.py), `sight` the targets and the
radius.

Both openings and targets are written by those who plan and those who read
the images (tsudo 2026-11-29: 計画担当と判読担当の両方; core/roles.py
`sight.edit`). Without `sight` the dock still works from what is typed in.

The multipatch's JSON was not checked on the real server (tsudo 2026-11-29:
確かめずに進める): its faces are read from `rings` (each a flat ring, a hole
following its outer ring in the same plane) and from `parts` (the triangle
strips and fans, triangles and the outer, inner, first and other rings of a
multipatch), whichever comes.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import struct
import uuid
import zlib
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional, Sequence

import numpy as np

from .. import building_shape as bs
from ..esri import EsriClient, EsriError, changed_only, fit_value, quote, too_long
from ..sources import EsriSource, esri_source_of
from ..util import is_number, is_record, js_string, ms_of
from . import sight_sky as sky

DEFAULT_OPENING_FIELDS = {
    "id": "OPENING_ID", "name": "OPENING_NAME", "kind": "OPENING_KIND", "building": "BUILDING_ID", "facing": "FACING_AZIMUTH",
    "bottom": "BOTTOM_HEIGHT_M", "top": "TOP_HEIGHT_M", "state": "OPEN_STATE", "stateDate": "STATE_DATE", "stateSource": "STATE_SOURCE",
    "note": "NOTE",
}
DEFAULT_TARGET_FIELDS = {
    "id": "TARGET_ID", "name": "TARGET_NAME", "height": "TARGET_HEIGHT_M", "opening": "OPENING_ID", "blockDistance": "BLOCK_DISTANCE_M",
    "blockHeight": "BLOCK_HEIGHT_M", "namedArea": "NAMED_AREA_ID", "note": "NOTE",
}
DEFAULT_BUILDING3D_FIELDS = {
    "id": "BUILDING_ID", "name": "BUILDING_NAME", "lod": "LOD", "base": "BASE_ELEVATION", "source": "SOURCE", "sourceDate": "SOURCE_DATE",
}
#: TBL_BUILDING_AREA_LINK: a building and a named area it is linked to, one row each (tsudo 2026-11-29: 1 棟が複数の地名に入る).
DEFAULT_AREA_LINK_FIELDS = {"building": "BUILDING_ID", "namedArea": "NAMED_AREA_ID", "kind": "LINK_KIND", "source": "SOURCE", "note": "NOTE"}
#: The ledger's state of a building pulled down (core/buildings.py DEMOLISHED): left out of the window.
DEMOLISHED_STATE = "解体済み"
#: A 3D building's height differing from the ledger's by this much (m) or more is moved to it.
LIFT_MIN = 0.1
#: How a building is linked to a named area (LINK_KIND): in it, next to it, otherwise.
LINK_KINDS = ("所属", "隣接", "関連")
#: LINK_KIND of a link taken off by hand that the import had made (core/building_areas.py, 2026-12-03): kept as a row so that the
#: import does not make it again, never read as a link. Stored: not a word of the screen.
REMOVED_KIND = "外した"
NEEDED_OPENING = ("id", "facing", "top")
NEEDED_TARGET = ("id", "name")
NEEDED_FOOTPRINT = ("id", "height")
NEEDED_BUILDING3D = ("id",)
NEEDED_AREA_LINK = ("building", "namedArea")
#: Buildings asked for their links at once.
LINK_BATCH = 200
#: Metres around the point whose buildings are read (`sight.radius`).
RADIUS = 300.0
MAX_RADIUS = 2000.0
#: The kinds of opening and whether it is open.
OPENING_KINDS = ("扉", "窓", "軒下", "すき間", "その他")
OPEN, CLOSED, UNKNOWN = "開", "閉", "不明"
OPEN_STATES = (OPEN, CLOSED, UNKNOWN)
#: The roles' feature (core/roles.py): saving and deleting openings and targets.
EDIT = "sight.edit"
#: Buildings read at most around a point.
MOST_BUILDINGS = 5000
#: Rows of targets read at most.
MOST_TARGETS = 10000


@dataclass
class SightSettings:
    """`sight`: its four tables (each None when not set) and the radius whose buildings are read."""
    openings: Optional[EsriSource] = None
    targets: Optional[EsriSource] = None
    footprints: Optional[EsriSource] = None
    buildings3d: Optional[EsriSource] = None
    #: TBL_BUILDING_AREA_LINK (the buildings' named areas); None: not linked.
    area_links: Optional[EsriSource] = None
    radius: float = RADIUS

    @property
    def has_buildings(self) -> bool:
        return self.footprints is not None or self.buildings3d is not None


def sight_settings_of(value: Any, problems: list[str]) -> Optional[SightSettings]:
    """`sight`: `{ "targets", "radius" }` (the buildings' tables come from `buildings`, core/buildings.sight_with_buildings)."""
    at = "sight"
    keys = ("targets", "radius")
    if not is_record(value):
        problems.append(f"{at} はオブジェクト（{'・'.join(keys)}）で指定")
        return None
    for k in value:
        if k not in keys:
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(keys)}）")
    out = SightSettings()
    if value.get("targets") is not None:
        out.targets = esri_source_of(value["targets"], f"{at}.targets", DEFAULT_TARGET_FIELDS, problems, editable=True)
    if "radius" in value:
        raw = value["radius"]
        if is_number(raw) and 10 <= float(raw) <= MAX_RADIUS:
            out.radius = float(raw)
        else:
            problems.append(f"{at}.radius は 10〜{MAX_RADIUS:g} の m で指定（既定 {RADIUS:g}）")
    return out


def new_sight_id() -> str:
    """An opening's or a target's id (UUID, as the design says)."""
    return str(uuid.uuid4()).upper()


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def _number(v: Any) -> Optional[float]:
    if is_number(v) and math.isfinite(float(v)):
        return float(v)
    if isinstance(v, str):
        try:
            x = float(v.strip())
        except ValueError:
            return None
        return x if math.isfinite(x) else None
    return None


def _oid(a: dict, oid_field: str) -> Optional[int]:
    v = a.get(oid_field)
    if is_number(v):
        return int(v)
    return next((int(x) for k, x in a.items() if k.upper() in ("OBJECTID", "FID", "OID") and is_number(x)), None)


def _need(types: dict, fields: dict, roles: Sequence[str], what: str) -> None:
    missing = [fields[r] for r in roles if fields[r] not in types]
    if missing:
        raise EsriError(f"{what}に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")


def _attributes(values: dict, fields: dict, types: dict, lengths: dict) -> dict:
    out = {}
    for role, v in values.items():
        name = fields.get(role)
        if not name or name not in types:
            continue
        if isinstance(v, str) and lengths.get(name):
            v = v[:lengths[name]]
        out[name] = fit_value(v, types[name])
    return out


def _near(lon_lat: Sequence[float], radius: float) -> dict:
    return {"geometry": json.dumps({"x": float(lon_lat[0]), "y": float(lon_lat[1]), "spatialReference": {"wkid": 4326}}),
            "geometryType": "esriGeometryPoint", "inSR": "4326", "spatialRel": "esriSpatialRelIntersects",
            "distance": str(float(radius)), "units": "esriSRUnit_Meter"}


def _where(source: EsriSource, *clauses: str) -> str:
    parts = [c for c in (source.where, *clauses) if c]
    return " AND ".join(f"({c})" for c in parts) or "1=1"


def _check(result, what: str, adding: bool) -> dict:
    r = ((result.add_results if adding else result.update_results) or [{}])[0]
    if not r.get("success"):
        raise EsriError(code="E305", detail=f"{what}の{'追加' if adding else '更新'}: " + ((r.get("error") or {}).get("description") or ""))
    return r


# --- Openings -------------------------------------------------------------------------------------


@dataclass
class Opening:
    """An opening on a wall (TBL_BUILDING_OPENING): its line (lon, lat at both ends), the way it faces, its bottom and top."""
    id: str
    facing: float
    top: float
    bottom: float = 0.0
    line: Optional[tuple] = None
    name: str = ""
    kind: str = "その他"
    building: str = ""
    state: str = UNKNOWN
    state_date: Optional[int] = None
    state_source: str = ""
    note: str = ""
    oid: Optional[int] = None
    created_by: str = ""

    @property
    def width(self) -> float:
        """The length of its line (m); 0 without one."""
        if not self.line:
            return 0.0
        to_local = sky.local_of(self.line[0])
        x, y = to_local(*self.line[1])
        return math.hypot(x, y)

    @property
    def middle(self) -> Optional[tuple]:
        if not self.line:
            return None
        (a, b), (c, d) = self.line
        return (a + c) / 2, (b + d) / 2

    def label(self) -> str:
        head = self.name or self.kind or "開口部"
        state = f"・{self.state}" if self.state and self.state != UNKNOWN else ""
        return f"{head}（{self.kind}・幅 {self.width:.1f} m・高さ {self.bottom:g}〜{self.top:g} m{state}）"


def opening_of(feature: dict, fields: dict, oid_field: str = "OBJECTID") -> Optional[Opening]:
    """A row as an opening; None without its id, facing or top."""
    a = feature.get("attributes") or {}

    def get(role: str) -> Any:
        name = fields.get(role)
        return a.get(name) if name else None

    oid_text = _text(get("id"))
    facing, top = _number(get("facing")), _number(get("top"))
    if not oid_text or facing is None or top is None:
        return None
    line = None
    paths = (feature.get("geometry") or {}).get("paths") or []
    pts = [p for path in paths for p in path if isinstance(p, (list, tuple)) and len(p) >= 2 and is_number(p[0]) and is_number(p[1])]
    if len(pts) >= 2:
        line = ((float(pts[0][0]), float(pts[0][1])), (float(pts[-1][0]), float(pts[-1][1])))
    state = _text(get("state"))
    kind = _text(get("kind"))
    return Opening(
        id=oid_text, facing=facing % 360, top=top, bottom=_number(get("bottom")) or 0.0, line=line, name=_text(get("name")),
        kind=kind if kind else "その他", building=_text(get("building")), state=state if state in OPEN_STATES else UNKNOWN,
        state_date=ms_of(get("stateDate")), state_source=_text(get("stateSource")), note=_text(get("note")), oid=_oid(a, oid_field),
    )


def opening_feature(opening: Opening, fields: dict, layer) -> dict:
    values = {"id": opening.id, "name": opening.name or None, "kind": opening.kind or None, "building": opening.building or None,
              "facing": opening.facing % 360, "bottom": opening.bottom, "top": opening.top, "state": opening.state or None,
              "stateDate": opening.state_date, "stateSource": opening.state_source or None, "note": opening.note or None}
    feature: dict[str, Any] = {"attributes": _attributes(values, fields, layer.field_types, layer.field_lengths)}
    if opening.line and layer.geometry_type == "esriGeometryPolyline":
        feature["geometry"] = {"paths": [[list(opening.line[0]), list(opening.line[1])]], "spatialReference": {"wkid": 4326}}
    if opening.oid is not None:
        feature["attributes"][layer.object_id_field] = opening.oid
    return feature


def _layer(client: EsriClient, source: Optional[EsriSource], needed: Sequence[str], what: str, token: Optional[str]):
    if source is None:
        raise EsriError(f"{what}は使用不可（管理者に連絡: sight）", code="E703")
    info = client.layer(source.url, token, refresh=True)
    _need(info.field_types, source.fields, needed, what)
    return info


def load_openings(client: EsriClient, settings: SightSettings, lon_lat: Sequence[float], radius: Optional[float] = None,
                  token: Optional[str] = None) -> list[Opening]:
    """The openings within `radius` (m) of a point, nearest first."""
    s = settings.openings
    if s is None:
        return []
    info = _layer(client, s, NEEDED_OPENING, "開口部のテーブル", token)
    rows = client.query_all(s.url, _where(s), token, geometry=True, extra=_near(lon_lat, radius or settings.radius), limit=MOST_BUILDINGS)
    out = [o for o in (opening_of(r, s.fields, info.object_id_field) for r in rows) if o is not None]
    to_local = sky.local_of(lon_lat)

    def distance(o: Opening) -> float:
        m = o.middle
        return math.hypot(*to_local(*m)) if m else math.inf

    return sorted(out, key=lambda o: (distance(o), o.name))


def _update(client: EsriClient, url: str, feature: dict, original: Optional[dict], layer, what: str, token: Optional[str]) -> None:
    """
    Updates a row; with `original` (the row as it was read) only what differs from it: what someone else changed of it
    since stays (ありえない操作の検証, 2026-12-28).
    """
    if original is not None:
        feature = changed_only(feature, original, layer.object_id_field)
        if not feature:
            return
    _check(client.apply_edits(url, updates=[feature], token=token), what, False)


def _fits(value: Any, texts: dict[str, str], fields: dict, layer) -> None:
    """ValueError for a text typed longer than its column (said, not cut)."""
    problem = too_long({fields[r]: (label, getattr(value, r)) for r, label in texts.items() if fields.get(r) in layer.field_types},
                       layer.field_lengths)
    if problem:
        raise ValueError(problem)


def save_opening(client: EsriClient, settings: SightSettings, opening: Opening, token: Optional[str] = None,
                 original: Optional[Opening] = None) -> Opening:
    """Adds the opening (no oid yet) or updates it (with `original`, as it was read, only what was changed); the opening as saved."""
    s = settings.openings
    layer = _layer(client, s, NEEDED_OPENING, "開口部のテーブル", token)
    if opening.top <= opening.bottom:
        raise ValueError("開口部の上端が下端以下")
    _fits(opening, {"name": "名前", "note": "メモ"}, s.fields, layer)
    feature = opening_feature(opening, s.fields, layer)
    if opening.oid is None:
        r = _check(client.apply_edits(s.url, adds=[feature], token=token, key=s.fields["id"]), "開口部", True)
        return replace(opening, oid=int(r["objectId"]) if is_number(r.get("objectId")) else None)
    _update(client, s.url, feature, opening_feature(original, s.fields, layer) if original is not None else None, layer, "開口部", token)
    return opening


def delete_opening(client: EsriClient, settings: SightSettings, opening: Opening, token: Optional[str] = None) -> None:
    if opening.oid is None or settings.openings is None:
        return
    results = client.delete_features(settings.openings.url, [opening.oid], token)
    if results and not all(r.get("success") for r in results):
        raise EsriError(code="E305", detail="開口部の削除: " + ((results[0].get("error") or {}).get("description") or ""))


# --- Targets --------------------------------------------------------------------------------------


@dataclass
class SightTarget:
    """A point to see inside (TBL_SIGHT_TARGET)."""
    id: str
    name: str
    lon: float
    lat: float
    height: float = 0.0
    opening: str = ""
    block_distance: Optional[float] = None
    block_height: Optional[float] = None
    named_area: str = ""
    note: str = ""
    oid: Optional[int] = None
    #: Kept on this PC only (no table).
    local: bool = False

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "lon": self.lon, "lat": self.lat, "height": self.height, "opening": self.opening,
                "blockDistance": self.block_distance, "blockHeight": self.block_height, "note": self.note}


def target_from_dict(d: Any) -> Optional[SightTarget]:
    """A target kept on this PC (to_dict); None when it does not read."""
    if not is_record(d) or not isinstance(d.get("id"), str) or not is_number(d.get("lon")) or not is_number(d.get("lat")):
        return None
    return SightTarget(id=d["id"], name=_text(d.get("name")) or d["id"], lon=float(d["lon"]), lat=float(d["lat"]),
                       height=_number(d.get("height")) or 0.0, opening=_text(d.get("opening")),
                       block_distance=_number(d.get("blockDistance")), block_height=_number(d.get("blockHeight")),
                       note=_text(d.get("note")), local=True)


def target_of(feature: dict, fields: dict, oid_field: str = "OBJECTID") -> Optional[SightTarget]:
    a = feature.get("attributes") or {}

    def get(role: str) -> Any:
        name = fields.get(role)
        return a.get(name) if name else None

    tid = _text(get("id"))
    g = feature.get("geometry") or {}
    x, y = g.get("x"), g.get("y")
    if not tid or not is_number(x) or not is_number(y):
        return None
    return SightTarget(id=tid, name=_text(get("name")) or tid, lon=float(x), lat=float(y), height=_number(get("height")) or 0.0,
                       opening=_text(get("opening")), block_distance=_number(get("blockDistance")),
                       block_height=_number(get("blockHeight")), named_area=_text(get("namedArea")), note=_text(get("note")),
                       oid=_oid(a, oid_field))


def target_feature(target: SightTarget, fields: dict, layer) -> dict:
    values = {"id": target.id, "name": target.name, "height": target.height, "opening": target.opening or None,
              "blockDistance": target.block_distance, "blockHeight": target.block_height, "namedArea": target.named_area or None,
              "note": target.note or None}
    feature: dict[str, Any] = {"attributes": _attributes(values, fields, layer.field_types, layer.field_lengths)}
    if layer.geometry_type == "esriGeometryPoint":
        feature["geometry"] = {"x": target.lon, "y": target.lat, "spatialReference": {"wkid": 4326}}
    if target.oid is not None:
        feature["attributes"][layer.object_id_field] = target.oid
    return feature


def load_targets(client: EsriClient, settings: SightSettings, token: Optional[str] = None) -> list[SightTarget]:
    """Every saved target, by name."""
    s = settings.targets
    if s is None:
        return []
    info = _layer(client, s, NEEDED_TARGET, "見通しの対象のテーブル", token)
    rows = client.query_all(s.url, _where(s), token, geometry=True, limit=MOST_TARGETS)
    out = [t for t in (target_of(r, s.fields, info.object_id_field) for r in rows) if t is not None]
    return sorted(out, key=lambda t: (t.name, t.id))


def save_target(client: EsriClient, settings: SightSettings, target: SightTarget, token: Optional[str] = None,
                original: Optional[SightTarget] = None) -> SightTarget:
    """Adds the target (no oid yet) or updates it (with `original`, as it was read, only what was changed); the target as saved."""
    s = settings.targets
    layer = _layer(client, s, NEEDED_TARGET, "見通しの対象のテーブル", token)
    if not target.name.strip():
        raise ValueError("対象の名前なし")
    _fits(target, {"name": "名前", "note": "メモ"}, s.fields, layer)
    feature = target_feature(target, s.fields, layer)
    if target.oid is None:
        r = _check(client.apply_edits(s.url, adds=[feature], token=token, key=s.fields["id"]), "見通しの対象", True)
        return replace(target, oid=int(r["objectId"]) if is_number(r.get("objectId")) else None, local=False)
    _update(client, s.url, feature, target_feature(original, s.fields, layer) if original is not None else None, layer, "見通しの対象", token)
    return target


def delete_target(client: EsriClient, settings: SightSettings, target: SightTarget, token: Optional[str] = None) -> None:
    if target.oid is None or settings.targets is None:
        return
    results = client.delete_features(settings.targets.url, [target.oid], token)
    if results and not all(r.get("success") for r in results):
        raise EsriError(code="E305", detail="見通しの対象の削除: " + ((results[0].get("error") or {}).get("description") or ""))


def targets_through(client: EsriClient, settings: SightSettings, opening_id: str, token: Optional[str] = None) -> list[str]:
    """The names of the saved targets seen through an opening (before deleting it)."""
    s = settings.targets
    if s is None or not opening_id:
        return []
    info = client.layer(s.url, token, refresh=True)
    if s.fields["opening"] not in info.field_types:
        return []
    rows = client.query_all(s.url, _where(s, f"{s.fields['opening']} = {quote(opening_id)}"), token, geometry=False, limit=MOST_TARGETS)
    return [_text((r.get("attributes") or {}).get(s.fields["name"])) or "?" for r in rows]


# --- Buildings ------------------------------------------------------------------------------------


_STRIP, _FAN, _TRIANGLES, _OUTER, _INNER, _FIRST, _RING = range(7)
_PART_NAMES = (("trianglestrip", _STRIP), ("trianglefan", _FAN), ("triangles", _TRIANGLES), ("outerring", _OUTER),
               ("innerring", _INNER), ("firstring", _FIRST), ("ring", _RING))
#: The shapefile's numbers of the multipatch's part types (6: triangles, in Esri's own shapes).
_PART_NUMBERS = {0: _STRIP, 1: _FAN, 2: _OUTER, 3: _INNER, 4: _FIRST, 5: _RING, 6: _TRIANGLES}
#: Esri's shape buffer: multipatch types (shapefile's 31, general 54), its flags.
_SHAPE_MULTIPATCH = (31, 54)
_SHAPE_HAS_Z = 0x80000000
_SHAPE_COMPRESSED = 0x00800000
#: Most points read from one multipatch (a bigger one is cut there).
MOST_PATCH_POINTS = 2_000_000


def binary_patches(raw: Any) -> list[dict]:
    """
    The parts ({"type": number, "points": [[x, y, z]…]}) of a multipatch
    sent as `binaryPatches`: base64 of Esri's shape buffer, zlib-compressed
    when its flag says so. ArcGIS Server and ArcGIS Online answer a query
    with `multipatchOption=stripMaterials` this way (checked 2026-12-06 on
    public feature services; without the option they send the flat
    footprint as `rings`, z 0). [] when it cannot be read.
    """
    if isinstance(raw, list):
        return [p for item in raw for p in binary_patches(item)]
    if not isinstance(raw, str) or not raw:
        return []
    try:
        data = base64.b64decode(raw)
    except (binascii.Error, ValueError):
        return []
    return _shape_parts(data)


def _shape_parts(data: bytes) -> list[dict]:
    if len(data) < 4:
        return []
    kind = struct.unpack_from("<I", data, 0)[0]
    if kind & _SHAPE_COMPRESSED:
        if len(data) < 12:
            return []
        size, packed = struct.unpack_from("<II", data, 4)
        for body in (data[12:12 + packed], data[12:]):
            for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
                try:
                    inner = zlib.decompress(body, wbits)
                except zlib.error:
                    continue
                return _shape_parts(inner) if inner[:4] != data[:4] else []
        return []
    if kind & 0xFF not in _SHAPE_MULTIPATCH:
        return []
    try:
        parts, points = struct.unpack_from("<II", data, 36)
        if parts <= 0 or points <= 0 or points > MOST_PATCH_POINTS or parts > points:
            return []
        at = 44
        starts = struct.unpack_from(f"<{parts}I", data, at)
        at += 4 * parts
        kinds = struct.unpack_from(f"<{parts}I", data, at)
        at += 4 * parts
        xy = np.frombuffer(data, dtype="<f8", count=2 * points, offset=at).reshape(points, 2)
        at += 16 * points
        has_z = (kind & 0xFF) == 31 or bool(kind & _SHAPE_HAS_Z)
        z = np.frombuffer(data, dtype="<f8", count=points, offset=at + 16) if has_z else np.zeros(points)
    except (struct.error, ValueError):
        return []
    xyz = np.column_stack([xy, z]).tolist()
    ends = list(starts[1:]) + [points]
    return [{"type": kinds[i] & 0xF, "points": xyz[starts[i]:ends[i]]} for i in range(parts) if 0 <= starts[i] < ends[i] <= points]


def _points(raw: Any, to_xy: Optional[Callable] = None) -> list[tuple[float, float, float]]:
    """The points (x, y, z; z 0 when missing) of a list of positions (curves' entries skipped), through `to_xy` when given."""
    out = []
    for p in raw or []:
        if isinstance(p, (list, tuple)) and len(p) >= 2 and is_number(p[0]) and is_number(p[1]):
            x, y = (float(p[0]), float(p[1])) if to_xy is None else to_xy(float(p[0]), float(p[1]))
            out.append((float(x), float(y), float(p[2]) if len(p) >= 3 and is_number(p[2]) else 0.0))
    if len(out) > 1 and out[0] == out[-1]:
        out = out[:-1]
    return out


def _part_type(part: dict) -> Optional[int]:
    raw = next((part.get(k) for k in ("type", "partType", "patchType", "part_type") if part.get(k) is not None), None)
    if is_number(raw):
        return _PART_NUMBERS.get(int(raw))
    if isinstance(raw, str):
        name = raw.lower().replace("_", "").replace("esripatchtype", "").replace("esri", "")
        return next((code for key, code in _PART_NAMES if name.endswith(key)), None)
    return None


#: Points this close (m) to a ring's plane are in it.
FLAT = 0.05


def _plane(ring: Sequence) -> tuple:
    n = sky.newell(np.asarray(ring))
    return n, float(np.dot(n, ring[0]))


def _flat(ring: Sequence, plane: tuple, tolerance: float = FLAT) -> bool:
    normal, offset = plane
    return all(abs(float(np.dot(normal, p)) - offset) <= tolerance for p in ring)


def _axes(normal) -> list[int]:
    """The two axes a flat ring is looked at along (its normal's largest one dropped)."""
    drop = int(np.argmax(np.abs(normal)))
    return [i for i in range(3) if i != drop]


def _in_ring(inner: Sequence, outer: Sequence, normal) -> bool:
    axes = _axes(normal)
    o = np.asarray(outer)[:, axes]
    pts = np.asarray(inner)[:, axes]
    return bool(sky.inside_rings(pts[:, 0], pts[:, 1], [o]).all())


def _area(ring2d: np.ndarray) -> float:
    x, y = ring2d[:, 0], ring2d[:, 1]
    return abs(float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum())) / 2


#: Most triangles of one multipatch put back into polygons (past it, drawn as triangles).
MOST_MERGED = 60_000
#: A slanted direction the planes' normals are turned towards (no wall or roof faces across it).
_SIDE = np.array([0.31, 0.53, 0.79])


def merge_triangles(polygons: list) -> list:
    """
    The triangles of a multipatch put back into the flat polygons they cut
    (the edges used once, chained into rings; a ring inside another is its
    hole), so that an LOD3 wall's windows and doors come back as holes
    (openings). Triangles that do not chain are kept as they are, and so
    are all of them past MOST_MERGED (a model that big takes too long).
    """
    singles = [i for i, poly in enumerate(polygons) if len(poly) == 1 and len(poly[0]) == 3]
    if len(singles) < 2 or len(singles) > MOST_MERGED:
        return polygons
    tri = np.asarray([polygons[i][0] for i in singles], dtype=float)
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    size = np.linalg.norm(normal, axis=1)
    ok = size >= 1e-6
    index = np.asarray(singles)[ok]
    normal = normal[ok] / size[ok, None]
    # Either way round: each normal turned to the same side of a slanted direction, so that one plane has one offset.
    normal *= np.where(normal @ _SIDE < 0, -1.0, 1.0)[:, None]
    offset = np.einsum("ij,ij->i", normal, tri[ok][:, 0])
    # The triangles in one plane: by their offsets, each with the first of them still left.
    order = np.argsort(offset, kind="stable")
    ranked = offset[order]
    taken = np.zeros(len(index), dtype=bool)
    groups: list[tuple[np.ndarray, float, list[int]]] = []
    for k in order:
        if taken[k]:
            continue
        near = order[np.searchsorted(ranked, offset[k] - FLAT):np.searchsorted(ranked, offset[k] + FLAT, side="right")]
        near = near[~taken[near]]
        near = near[normal[near] @ normal[k] > 0.999]
        taken[near] = True
        groups.append((normal[k], float(offset[k]), [int(i) for i in index[near]]))
    used: set[int] = set()
    merged: list = []
    for n, _d, items in groups:
        if len(items) < 2:
            continue
        rings = _chain([polygons[i][0] for i in items])
        if rings is None:
            continue
        axes = _axes(n)
        flat = [np.asarray(r)[:, axes] for r in rings]
        order = sorted(range(len(rings)), key=lambda k: -_area(flat[k]))
        outers: list[int] = []
        holes: dict[int, list[int]] = {}
        for k in order:
            probe = flat[k][0]
            holders = [o for o in outers if sky.inside_rings(np.array([probe[0]]), np.array([probe[1]]), [flat[o]])[0]]
            if holders:
                holes.setdefault(holders[-1], []).append(k)
            else:
                outers.append(k)
        merged += [[rings[o]] + [rings[h] for h in holes.get(o, [])] for o in outers]
        used.update(items)
    return [p for i, p in enumerate(polygons) if i not in used] + merged


def _chain(triangles: Sequence[Sequence]) -> Optional[list]:
    """The rings of the edges used by one triangle only; None when they do not close."""
    def key(p):
        return round(p[0], 3), round(p[1], 3), round(p[2], 3)

    count: dict = {}
    for t in triangles:
        ks = [key(p) for p in t]
        for a, b in ((ks[0], ks[1]), (ks[1], ks[2]), (ks[2], ks[0])):
            if a != b:
                e = (a, b) if a < b else (b, a)
                count[e] = count.get(e, 0) + 1
    nexts: dict = {}
    for (a, b), c in count.items():
        if c % 2:
            nexts.setdefault(a, []).append(b)
            nexts.setdefault(b, []).append(a)
    if not nexts or any(len(v) % 2 for v in nexts.values()):
        return None
    rings = []
    while nexts:
        start = next(iter(nexts))
        ring = [start]
        prev, cur = None, start
        while True:
            options = nexts.get(cur) or []
            step = next((o for o in options if o != prev), options[0] if options else None)
            if step is None:
                return None
            options.remove(step)
            nexts[step].remove(cur)
            for k in (cur, step):
                if not nexts.get(k):
                    nexts.pop(k, None)
            if step == start:
                break
            ring.append(step)
            prev, cur = cur, step
            if len(ring) > len(count) + 1:
                return None
        if len(ring) >= 3:
            rings.append(ring)
    return rings or None


def multipatch_polygons(geometry: Any, to_xy: Optional[Callable] = None) -> list[list[list[tuple]]]:
    """
    The flat polygons (an outer ring, then its holes) of a multipatch's JSON,
    x, y through `to_xy` (lon, lat → local metres) when given: from
    `binaryPatches` (Esri's shape buffer, what ArcGIS sends) or `parts`
    (triangle strips, fans and triangles; outer / first rings followed by
    their inner / other rings) or from `rings` / `curveRings` (a ring in the
    plane of the ring before it and inside it is its hole). Triangles are put
    back into the polygons they cut (merge_triangles).
    """
    if not is_record(geometry):
        return []
    polygons: list[list[list[tuple]]] = []
    parts = geometry.get("parts")
    if not parts and geometry.get("binaryPatches"):
        parts = binary_patches(geometry.get("binaryPatches"))
    if isinstance(parts, list) and parts:
        current: Optional[list] = None
        for part in parts:
            if not is_record(part):
                continue
            kind = _part_type(part)
            pts = _points(next((part.get(k) for k in ("coords", "points", "coordinates", "ring") if part.get(k) is not None), None), to_xy)
            if kind in (_STRIP, _FAN, _TRIANGLES):
                current = None
                if kind == _TRIANGLES:
                    tris = [pts[i:i + 3] for i in range(0, len(pts) - 2, 3)]
                elif kind == _STRIP:
                    tris = [pts[i:i + 3] for i in range(len(pts) - 2)]
                else:
                    tris = [[pts[0], pts[i], pts[i + 1]] for i in range(1, len(pts) - 1)]
                polygons += [[t] for t in tris if len(set(t)) == 3]
            elif kind in (_OUTER, _FIRST) or (kind is None and len(pts) >= 3):
                current = [pts] if len(pts) >= 3 else None
                if current:
                    polygons.append(current)
            elif kind in (_INNER, _RING) and len(pts) >= 3:
                if current is not None:
                    current.append(pts)
                else:
                    current = [pts]
                    polygons.append(current)
        return merge_triangles(polygons)
    rings = geometry.get("rings") or geometry.get("curveRings") or []
    current = None
    plane = None
    for raw in rings:
        pts = _points(raw, to_xy)
        if len(pts) < 3:
            continue
        if current is not None and len(pts) >= 3 and _flat(pts, plane) and _in_ring(pts, current[0], plane[0]):
            current.append(pts)
            continue
        current = [pts]
        plane = _plane(pts)
        polygons.append(current)
    return merge_triangles(polygons)


@dataclass
class BuildingsRead:
    """The buildings read around a point (local metres, z up from the ground at the point) and what came of it."""
    buildings: list = field(default_factory=list)
    holes: list = field(default_factory=list)
    #: 「3D で 12 棟・平面形と高さで 3 棟」; "" for none.
    text: str = ""
    problems: list = field(default_factory=list)
    #: The point's ground in the tables' own heights (BASE_ELEVATION's).
    ground: float = 0.0
    #: The named areas' names by id (upper case), when they were read (TBL_NAMED_AREA).
    area_names: dict = field(default_factory=dict)

    def name_of(self, area: str) -> str:
        return self.area_names.get(area.upper(), area)

    def areas(self) -> list[tuple[str, int]]:
        """The named areas the buildings are linked to (their names when read, else ids) and how many buildings each, most first."""
        count: dict[str, int] = {}
        for b in self.buildings:
            for a in dict.fromkeys(a for a, _kind in b.areas):
                count[a] = count.get(a, 0) + 1
        return sorted(((self.name_of(a), n) for a, n in count.items()), key=lambda x: (-x[1], x[0]))

    def area_ids(self) -> list[str]:
        return sorted({a for b in self.buildings for a, _kind in b.areas})

    def area_at(self, x: float, y: float) -> str:
        """The named area of the building holding a point (local m; its 所属 first); "" when none is."""
        return next((b.areas[0][0] for b in self.buildings if b.areas and sky.inside_outline(x, y, b.outline)), "")

    def building_text(self, building) -> str:
        """「倉庫（横須賀本港・所属、横須賀港・所属）」."""
        name = building.name or building.id
        links = "、".join(f"{self.name_of(a)}・{k}" for a, k in building.areas)
        return f"{name}（{links}）" if links else name


def load_area_links(client: EsriClient, settings: SightSettings, building_ids: Sequence[str], token: Optional[str] = None,
                    cancelled: Optional[Callable[[], bool]] = None) -> dict[str, list[tuple[str, str]]]:
    """
    Each building's named areas and how it is linked to them
    (TBL_BUILDING_AREA_LINK): id → [(area id, 所属・隣接・関連)], 所属 first,
    then in the table's order (the rows 外した left out).
    """
    s = settings.area_links
    out: dict[str, list[tuple[str, str]]] = {}
    if s is None:
        return out
    _layer(client, s, NEEDED_AREA_LINK, "建物と地名の紐付けのテーブル", token)
    ids = sorted({i for i in building_ids if i})
    f = s.fields
    order = {k: i for i, k in enumerate(LINK_KINDS)}
    for k in range(0, len(ids), LINK_BATCH):
        chunk = ids[k:k + LINK_BATCH]
        where = _where(s, f"{f['building']} IN ({','.join(quote(i) for i in chunk)})")
        for r in client.query_all(s.url, where, token, geometry=False, limit=len(chunk) * 50 + 10, cancelled=cancelled):
            a = r.get("attributes") or {}
            bid, area = _text(a.get(f["building"])), _text(a.get(f["namedArea"]))
            if bid and area:
                kind = _text(a.get(f.get("kind", ""))) if f.get("kind") else ""
                if kind == REMOVED_KIND:
                    continue
                out.setdefault(bid, []).append((area, kind if kind in LINK_KINDS else "関連"))
    for bid, links in out.items():
        out[bid] = sorted(dict.fromkeys(links), key=lambda x: order.get(x[1], 9))
    return out


def _footprint_rings(geometry: dict) -> list[list[tuple]]:
    return [[(float(p[0]), float(p[1])) for p in ring if isinstance(p, (list, tuple)) and len(p) >= 2 and is_number(p[0]) and is_number(p[1])]
            for ring in (geometry or {}).get("rings") or []]


def _query(client: EsriClient, source: EsriSource, lon_lat, radius: float, token: Optional[str], extra: dict,
           cancelled: Optional[Callable[[], bool]]) -> list[dict]:
    return client.query_all(source.url, _where(source), token, geometry=True, extra={**_near(lon_lat, radius), **extra},
                            limit=MOST_BUILDINGS, cancelled=cancelled)


def _read_buildings3d(client: EsriClient, settings: SightSettings, lon_lat: Sequence[float], token: Optional[str],
                      cancelled: Optional[Callable[[], bool]], out: BuildingsRead, to_local: Callable,
                      raw3d: list[tuple[str, str, int, Optional[float], list]]) -> None:
    """The 3D buildings (TBL_BUILDING_3D) as read, into `raw3d`; what could not be read into out.problems."""
    s = settings.buildings3d
    try:
        info = _layer(client, s, NEEDED_BUILDING3D, "建物の 3D のテーブル", token)
        try:
            rows = _query(client, s, lon_lat, settings.radius, token, {"returnZ": "true", "multipatchOption": "stripMaterials"}, cancelled)
        except EsriError as error:
            if "取消" in str(error):
                raise
            # A server that does not know the option: asked without it.
            rows = _query(client, s, lon_lat, settings.radius, token, {"returnZ": "true"}, cancelled)
        no_z = 0
        for r in rows:
            a = r.get("attributes") or {}
            bid = _text(a.get(s.fields["id"])) or f"3D-{_oid(a, info.object_id_field)}"
            polygons = multipatch_polygons(r.get("geometry"), to_local)
            if not polygons:
                continue
            if all(p[2] == 0.0 for poly in polygons for ring in poly for p in ring):
                no_z += 1
            lod = _number(a.get(s.fields.get("lod", ""))) if s.fields.get("lod") else None
            base = _number(a.get(s.fields.get("base", ""))) if s.fields.get("base") else None
            raw3d.append((bid, _text(a.get(s.fields.get("name", ""))), int(lod) if lod else 1, base, polygons, ()))
        if no_z:
            out.problems.append(f"建物の 3D のうち {no_z} 棟に高さ（Z）なし（returnZ に非対応のサーバーの可能性）")
    except EsriError as error:
        if "取消" in str(error):
            raise
        out.problems.append(f"建物の 3D は読み込み不可: {error}")


def _read_footprints(client: EsriClient, settings: SightSettings, lon_lat: Sequence[float], token: Optional[str],
                     cancelled: Optional[Callable[[], bool]], out: BuildingsRead,
                     raw_fp: list[tuple[str, str, float, Optional[float], list]], heights: dict[str, float], gone: set[str],
                     numbers: dict[str, tuple]) -> None:
    """The ledger's footprints into `raw_fp`, their heights, the buildings pulled down and those made from their numbers."""
    s = settings.footprints
    try:
        info = _layer(client, s, NEEDED_FOOTPRINT, "建物台帳", token)
        state = s.fields.get("state")
        for r in _query(client, s, lon_lat, settings.radius, token, {}, cancelled):
            a = r.get("attributes") or {}
            bid = _text(a.get(s.fields["id"])) or f"FP-{_oid(a, info.object_id_field)}"
            if state and _text(a.get(state)) == DEMOLISHED_STATE:
                gone.add(bid)
                continue
            height = _number(a.get(s.fields["height"]))
            rings = [ring for ring in _footprint_rings(r.get("geometry")) if len(ring) >= 3]
            if height is None or height <= 0:
                continue
            heights[bid] = height
            if not rings:
                continue
            base = _number(a.get(s.fields.get("base", ""))) if s.fields.get("base") else None
            roof = bs.shape_key(a.get(s.fields["roofShape"])) if s.fields.get("roofShape") else None
            if roof is not None:
                way = _number(a.get(s.fields["roofDirection"])) if s.fields.get("roofDirection") else None
                eave = _number(a.get(s.fields["eave"])) if s.fields.get("eave") else None
                numbers[bid] = (roof, None if way is None else way % 360, eave)
            raw_fp.append((bid, _text(a.get(s.fields.get("name", ""))), height, base, rings, ()))
    except EsriError as error:
        if "取消" in str(error):
            raise
        out.problems.append(f"建物台帳は読み込み不可: {error}")


def _lifted_buildings3d(raw3d: list[tuple[str, str, int, Optional[float], list]], heights: dict[str, float], gone: set[str],
                        numbers: dict[str, tuple]) -> tuple:
    """
    The 3D buildings in local metres (heights as read), their outline the hull of their points; how many roofs were moved to the ledger's height.
    """
    # The 3D buildings in local metres (heights as read), their outline the hull of their points.
    made3d = []
    lifted = 0
    for bid, name, lod, base, local, areas in raw3d:
        if bid in gone or bid in numbers:
            continue
        pts = [p for poly in local for ring in poly for p in ring]
        low = min(p[2] for p in pts)
        if base is not None and abs(low) < 0.5 and abs(base - low) > 1.0:
            # Heights from its own foot (0) while BASE_ELEVATION is the ground's: put it on its base.
            local = [[[(x, y, z + base) for x, y, z in ring] for ring in poly] for poly in local]
            pts = [p for poly in local for ring in poly for p in ring]
            low = base
        if bid in heights:
            # From its foot: its base (a canopy's roof stands above it), else its lowest point.
            foot = base if base is not None and base <= low + 0.05 else low
            local, moved = lift_roof(local, foot, heights[bid])
            if moved:
                lifted += 1
                pts = [p for poly in local for ring in poly for p in ring]
        made3d.append((bid, name, lod, base if base is not None else low, local, sky.convex_hull(pts), max(p[2] for p in pts), areas))
    return made3d, lifted


def _other_footprints(to_local: Callable, raw_fp: list[tuple[str, str, float, Optional[float], list]], made3d: list) -> list:
    """The footprints in local metres of the buildings that no 3D one stands for."""
    fp_local = []
    ids3d = {m[0] for m in made3d}
    for bid, name, height, base, rings, areas in raw_fp:
        local = [[to_local(x, y) for x, y in ring] for ring in rings]
        if bid in ids3d:
            continue
        cx, cy = np.mean(np.asarray(local[0]), axis=0)
        if any(sky.inside_outline(cx, cy, m[5]) for m in made3d):
            continue
        fp_local.append((bid, name, height, base, local, areas))
    return fp_local


def _ground_height(made3d: list, fp_local: list):
    """The ground at the point: the base of the building holding it, else the lowest around."""
    # The ground at the point: the base of the building holding it, else the lowest around.
    holding = [m[3] for m in made3d if sky.inside_outline(0.0, 0.0, m[5])]
    holding += [f[3] for f in fp_local if f[3] is not None and sky.inside_outline(0.0, 0.0, f[4][0])]
    bases = [m[3] for m in made3d] + [f[3] for f in fp_local if f[3] is not None]
    ground = holding[0] if holding else (min(bases) if bases else 0.0)
    return ground


def _add_buildings3d(out: BuildingsRead, made3d: list, ground: float) -> None:
    """The 3D buildings into out.buildings, their faces turned outwards."""
    for bid, name, lod, base, local, outline, top, areas in made3d:
        faces = []
        centre = np.mean(np.asarray(outline), axis=0) if outline else np.zeros(2)
        for poly in local:
            face = sky.Face([[(x, y, z - ground) for x, y, z in ring] for ring in poly], bid)
            if face.rings:
                sky.orient(face, centre)
                faces.append(face)
        out.buildings.append(sky.Building(bid, faces, outline, base - ground, top - ground, name, lod, "3d", areas))


def _add_footprints(client: EsriClient, settings: SightSettings, lon_lat: Sequence[float], token: Optional[str],
                    out: BuildingsRead, to_local: Callable, numbers: dict[str, tuple], fp_local: list, ground: float) -> None:
    """The footprints into out.buildings: from their numbers (roof, eaves, doors), else a box."""
    doors = _doors_of(client, settings, lon_lat, to_local, {f[0]: f[4] for f in fp_local if f[0] in numbers}, token, out.problems)
    for bid, name, height, base, local, areas in fp_local:
        b0 = (base if base is not None else ground) - ground
        made = _from_numbers(bid, local, b0, height, numbers[bid], doors.get(bid, ())) if bid in numbers else None
        if made is not None:
            out.buildings.append(sky.Building(bid, made[0], made[1], b0, b0 + height, name, made[2], "numbers", areas))
            continue
        faces = sky.box_faces(local, b0, b0 + height, bid)
        out.buildings.append(sky.Building(bid, faces, local[0], b0, b0 + height, name, 1, "footprint", areas))


def _link_areas(client: EsriClient, settings: SightSettings, token: Optional[str], cancelled: Optional[Callable[[], bool]],
                out: BuildingsRead) -> None:
    """The places linked with the buildings (建物と地名の紐付け)."""
    try:
        links = load_area_links(client, settings, [b.id for b in out.buildings], token, cancelled)
        for b in out.buildings:
            b.areas = tuple(links.get(b.id, ()))
    except EsriError as error:
        if "取消" in str(error):
            raise
        out.problems.append(f"建物と地名の紐付けは読み込み不可: {error}")


def _told_buildings(out: BuildingsRead, gone: set[str], lifted: int) -> None:
    """What was read, in one line (out.text)."""
    n3d = sum(1 for b in out.buildings if b.kind == "3d")
    nnum = sum(1 for b in out.buildings if b.kind == "numbers")
    nfp = len(out.buildings) - n3d - nnum
    parts = []
    if n3d:
        parts.append(f"3D で {n3d} 棟")
    if nnum:
        parts.append(f"屋根の形と高さで {nnum} 棟")
    if nfp:
        parts.append(f"平面形と高さで {nfp} 棟")
    if lifted:
        parts.append(f"台帳の高さで屋根を上げ下げ {lifted} 棟")
    if gone:
        parts.append(f"解体済み {len(gone)} 棟は除いた")
    out.text = "・".join(parts)


def load_buildings(client: EsriClient, settings: SightSettings, lon_lat: Sequence[float], token: Optional[str] = None,
                   cancelled: Optional[Callable[[], bool]] = None) -> BuildingsRead:
    """
    The buildings within the radius of a point: the 3D ones (TBL_BUILDING_3D)
    as their faces (their roofs moved to the ledger's heights, lift_roof),
    then the footprints (TBL_BUILDING, the ledger) of the others raised to
    their heights; those 解体済み left out. Heights are put on the ground at
    the point: the base of the building holding it, else the lowest base
    around.
    """
    out = BuildingsRead()
    to_local = sky.local_of(lon_lat)
    raw3d: list[tuple[str, str, int, Optional[float], list]] = []
    if settings.buildings3d is not None:
        _read_buildings3d(client, settings, lon_lat, token, cancelled, out, to_local, raw3d)
    raw_fp: list[tuple[str, str, float, Optional[float], list]] = []
    #: The ledger's heights (a 3D building's moved to it) and the buildings pulled down (left out).
    heights: dict[str, float] = {}
    gone: set[str] = set()
    #: The buildings made from their numbers: (roof's shape, the way its ridge runs, eaves).
    numbers: dict[str, tuple] = {}
    if settings.footprints is not None:
        _read_footprints(client, settings, lon_lat, token, cancelled, out, raw_fp, heights, gone, numbers)
    made3d, lifted = _lifted_buildings3d(raw3d, heights, gone, numbers)
    fp_local = _other_footprints(to_local, raw_fp, made3d)
    ground = _ground_height(made3d, fp_local)
    out.ground = ground
    _add_buildings3d(out, made3d, ground)
    _add_footprints(client, settings, lon_lat, token, out, to_local, numbers, fp_local, ground)
    if settings.area_links is not None and out.buildings:
        _link_areas(client, settings, token, cancelled, out)
    out.holes = sky.holes_of(out.buildings)
    _told_buildings(out, gone, lifted)
    return out


def _doors_of(client: EsriClient, settings: SightSettings, lon_lat: Sequence[float], to_local: Callable, outlines: dict,
              token: Optional[str], problems: list) -> dict[str, list]:
    """
    The openings' rows on the walls of the buildings made from their numbers
    (`outlines`: id → local rings) as their doors: an opening goes to its
    building (BUILDING_ID), else to the one whose wall it lies on.
    """
    out: dict[str, list] = {}
    if not outlines or settings.openings is None:
        return out
    try:
        openings = load_openings(client, settings, lon_lat, settings.radius + 100.0, token)
    except EsriError as error:
        if "取消" in str(error):
            raise
        problems.append(f"開口部は読み込み不可（屋根の形のある建物の扉・窓は開口に反映しない）: {error}")
        return out
    outers = {bid: bs.outline_rings(rings)[0] for bid, rings in outlines.items()}
    for o in openings:
        if not o.line:
            continue
        a, b = to_local(*o.line[0]), to_local(*o.line[1])
        for bid in ([o.building] if o.building else list(outers)):
            outer = outers.get(bid)
            hit = bs.on_wall(outer, a, b) if outer else None
            if hit is not None:
                out.setdefault(bid, []).append(bs.Door(o.id, hit[0], hit[1], hit[2], o.top, o.bottom, o.name or o.kind))
                break
    return out


def _from_numbers(bid: str, local: list, bottom: float, height: float, numbers: tuple, doors: Sequence) -> Optional[tuple]:
    """A building's faces made from its numbers (sight_sky's faces, its outline and LOD); None without an outline."""
    roof, way, eave = numbers
    outer, inners = bs.outline_rings(local)
    if not outer:
        return None
    eave = height if eave is None or roof == "flat" else min(max(eave, 0.0), height)
    made = bs.volume_faces(outer, inners, bottom, bottom + eave, bottom + height, roof, way, doors)
    centre = np.mean(np.asarray(outer), axis=0)
    faces = []
    for f in made.faces:
        if f["kind"] == "floor":
            continue
        face = sky.Face(f["rings"], bid)
        if face.rings:
            sky.orient(face, centre)
            faces.append(face)
    return faces, outer, made.lod


def lift_roof(polygons: list, low: float, height: float) -> tuple[list, float]:
    """
    A 3D building's faces (local x, y, z) with its eaves and roof moved up or
    down so that its top is `height` above its foot `low` (tsudo 2026-11-29:
    軒と屋根を上げ下げする): every point from the lowest of its roofs (the faces
    facing up, off the ground) up moves by the difference, the points below
    (the walls' feet, the doors and windows) stay. The eaves stay 0.3 m
    above the highest point left. The faces and how far they moved (0 when
    the heights are within LIFT_MIN).
    """
    pts = [p for poly in polygons for ring in poly for p in ring]
    if not pts:
        return polygons, 0.0
    top = max(p[2] for p in pts)
    delta = height - (top - low)
    if abs(delta) < LIFT_MIN:
        return polygons, 0.0
    roofs = [p[2] for poly in polygons if poly and len(poly[0]) >= 3 and abs(float(sky.newell(np.asarray(poly[0]))[2])) > 0.3
             and min(q[2] for q in poly[0]) > low + 0.3 for p in poly[0]]
    eave = min(roofs) if roofs else top
    cut = eave - 0.05
    below = [p[2] for p in pts if p[2] < cut]
    floor = max([low] + [z for z in below if z > low + 0.05]) + 0.3
    delta = max(delta, floor - eave)
    if abs(delta) < LIFT_MIN:
        return polygons, 0.0
    moved = [[[(x, y, z + delta if z >= cut else z) for x, y, z in ring] for ring in poly] for poly in polygons]
    return moved, delta


def opening_rect(opening: Opening, origin: Sequence[float]) -> Optional[sky.OpeningRect]:
    """An opening of the table as a rectangle in the local metres about `origin` (lon, lat); None without its line."""
    if not opening.line:
        return None
    to_local = sky.local_of(origin)
    return sky.OpeningRect(to_local(*opening.line[0]), to_local(*opening.line[1]), opening.bottom, opening.top, opening.facing,
                           opening.building)


def unsaved_holes(holes: Sequence[sky.Hole], openings: Sequence[Opening], origin: Sequence[float]) -> list[sky.Hole]:
    """
    The holes in the 3D with no saved opening at the same place: a door the
    building import (tools/arcgis/import_buildings.py) put both in the 3D and
    in the openings' table is listed once, as the opening (it has its 開閉).
    The same place: the same building (when both say), the middles within
    1 m, the widths and the tops within 0.6 m.
    """
    rects = [r for r in (opening_rect(o, origin) for o in openings) if r is not None]
    out = []
    for h in holes:
        r0 = h.rect
        mx, my = (r0.a[0] + r0.b[0]) / 2, (r0.a[1] + r0.b[1]) / 2
        if not any((not r.building or not h.building or r.building == h.building)
                   and math.hypot(mx - (r.a[0] + r.b[0]) / 2, my - (r.a[1] + r.b[1]) / 2) <= 1.0
                   and abs(r.width - r0.width) <= 0.6 and abs(r.top - r0.top) <= 0.6 for r in rects):
            out.append(h)
    return out


def line_of_rect(rect: sky.OpeningRect, origin: Sequence[float]) -> tuple:
    """A rectangle's line (local metres about `origin`) as lon, lat at both ends."""
    return sky.lon_lat_of(origin, *rect.a), sky.lon_lat_of(origin, *rect.b)
