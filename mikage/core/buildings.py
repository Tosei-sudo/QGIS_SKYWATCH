"""
建物台帳 (tsudo 2026-11-29: 「今の見通しに限った建物じゃなくて、ミカゲとして
汎用的に建物を管理したい」; the design doc 「MIKAGE の建物台帳（設計案）」):
one row a building in TBL_BUILDING (its outline and what it is), which the
other features point at by its BUILDING_ID.

- TBL_BUILDING (polygons, written): the ledger. Its name, use (用途: a
  category of TBL_AREA_CATEGORY, the same source as the named areas' — tsudo
  2026-11-29 「ネームドエリアの分類と同じソース」), state (使用中・建設中・
  解体済み・不明) and when that was seen, heights, levels, where its height
  came from, the attributes edited by hand (MANUAL_FIELDS: an import leaves
  them as they are) and its source. The shape of its roof (ROOF_SHAPE: 陸屋根・
  切妻・寄棟・方形・片流れ・かまぼこ) and the way its ridge runs
  (ROOF_DIRECTION, degrees) make its 3D from the numbers
  (core/building_shape.py; tsudo 2026-11-30 「じゃおすすめで」: 数値で形を作る).
- TBL_BUILDING_CHANGE (polygons, rows added only): each change, one row an
  attribute — the attribute, the value before and after, where it was seen
  (an image's name or a document) and the image. Who and when are the edit
  tracking fields. A change of the outline (FIELD_NAME SHAPE) keeps the
  outline before it as its shape, so that it can be put back; so does a
  building deleted (DELETED).
- TBL_BUILDING_3D, TBL_BUILDING_AREA_LINK and TBL_BUILDING_OPENING point at
  the ledger by BUILDING_ID (core/plan/sight_data.py reads them).

Hand edits are kept as current values plus the change rows (tsudo
2026-11-29: 今の値と変更の記録): a dashboard or SQL reads one table. The
outline is edited in QGIS too (tsudo 2026-11-29: 外形も足す・直す). Those
who plan and those who read the images edit (core/roles.py `building.edit`,
as 見通し's openings).
"""
from __future__ import annotations

import json
import math
import time
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Callable, Iterable, Optional, Sequence

from . import edit_stamp
from .building_shape import ROOF_NAMES, ROOF_SHAPES
from .esri import EsriClient, EsriError, fit_value, like_text, quote, too_long
from .plan.api import (
    DEFAULT_AREA_LINK_FIELDS, DEFAULT_BUILDING3D_FIELDS, DEFAULT_OPENING_FIELDS, opening_of, Opening, SightSettings,
)
from .setting import setting
from .shapes import esri_rings, in_rings, polygons_of, rings_overlap
from .sources import EsriSource, esri_source_of
from .sql import timestamp
from .util import is_number, is_record, js_string, ms_of

#: TBL_BUILDING's attributes by role (the 見通し reads id, name, height, eave, base, source, sourceDate).
DEFAULT_BUILDING_FIELDS = {
    "id": "BUILDING_ID", "name": "BUILDING_NAME", "category": "CATEGORY_ID", "state": "BUILDING_STATE", "stateDate": "STATE_DATE",
    "height": "HEIGHT_M", "eave": "EAVE_HEIGHT_M", "levels": "LEVELS", "base": "BASE_ELEVATION", "heightSource": "HEIGHT_SOURCE",
    "manual": "MANUAL_FIELDS", "source": "SOURCE", "sourceDate": "SOURCE_DATE", "note": "NOTE", "roofShape": "ROOF_SHAPE",
    "roofDirection": "ROOF_DIRECTION",
}
#: TBL_BUILDING_CHANGE's attributes by role.
DEFAULT_CHANGE_FIELDS = {
    "id": "CHANGE_ID", "building": "BUILDING_ID", "field": "FIELD_NAME", "old": "OLD_VALUE", "new": "NEW_VALUE", "source": "CHANGE_SOURCE",
    "image": "IMAGE_ID",
}
NEEDED_BUILDING = ("id",)
NEEDED_CHANGE = ("building", "field")
#: The states (BUILDING_STATE); "" is not set.
IN_USE, BUILDING_UP, DEMOLISHED, UNKNOWN = "使用中", "建設中", "解体済み", "不明"
STATES = (IN_USE, BUILDING_UP, DEMOLISHED, UNKNOWN)
#: The roles edited by hand, in the form's order, and how their values are kept (text, number, whole number, day).
EDITABLE = (
    ("name", "text"), ("category", "text"), ("state", "text"), ("stateDate", "day"), ("height", "number"), ("eave", "number"),
    ("levels", "count"), ("base", "number"), ("heightSource", "text"), ("note", "text"), ("roofShape", "text"),
    ("roofDirection", "number"),
)
KINDS = dict(EDITABLE)
#: What the roles are called on screen.
LABELS = {
    "name": "建物名", "category": "用途", "state": "状態", "stateDate": "状態の確認日", "height": "高さ", "eave": "軒の高さ",
    "levels": "階数", "base": "地面の標高", "heightSource": "高さのもと", "note": "メモ", "source": "出典", "sourceDate": "出典の日付",
    "roofShape": "屋根の形", "roofDirection": "棟の向き",
}
#: FIELD_NAME of a change of the outline, of a building added and of one deleted.
SHAPE, ADDED, DELETED = "SHAPE", "ADDED", "DELETED"
#: CHANGE_SOURCE of the rows tools/arcgis/import_buildings.py writes starts with this; of a value put back, this.
IMPORT_SOURCE = "取り込み"
REVERT_SOURCE = "出典の値に戻す"
#: The roles' feature (core/roles.py): adding, editing and deleting buildings.
EDIT = "building.edit"
#: New buildings' ids (an import's are OSM-w…).
ID_PREFIX = "BLD-"
#: The map's width (m) up to which the buildings in view are read (`buildings.viewWidth`).
VIEW_WIDTH = 5000.0
MAX_VIEW_WIDTH = 50_000.0
#: Buildings read at most in view, by a search, and changes of one building.
MOST = 20_000
MOST_FOUND = 500
MOST_CHANGES = 5000
#: Ids asked at once.
BATCH = 200
#: Values of text kept at most in a change row (OLD_VALUE / NEW_VALUE).
VALUE_LENGTH = 2000


# ---- settings -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class NoticeSettings:
    """
    `buildings.notice` (段階 3): 通知 ▸ 建物, the buildings meeting a geofence of 通報 (`alertReports.geofences`; tsudo
    2026-11-30 「通報は、ジオフェンスと当たったら通知ドックをつかおう」) whose state became one of `states` in the last
    `days` days, read again every `seconds` while the dock is shown (0: by hand only).
    """
    seconds: float = 60.0
    days: float = 30.0
    states: tuple = (BUILDING_UP, DEMOLISHED)


#: The shortest interval of 通知 ▸ 建物 (s).
MIN_NOTICE_SECONDS = 10.0


def notice_settings_of(value: Any, at: str, problems: list[str]) -> Optional[NoticeSettings]:
    """`buildings.notice`: false (no tab), seconds, or { seconds, days, states }; None when off."""
    base = NoticeSettings()
    if value is False:
        return None
    if value is True or value is None:
        return base
    if is_number(value):
        value = {"seconds": value}
    if not is_record(value):
        problems.append(f"{at} は false か秒数か {{ seconds, days, states }} で指定")
        return base
    out: dict[str, Any] = {}
    for k in value:
        if k not in ("seconds", "days", "states"):
            problems.append(f"{at}.{k} は使用不可のキー（seconds・days・states）")
    if "seconds" in value:
        raw = value["seconds"]
        if is_number(raw) and float(raw) >= 0:
            out["seconds"] = 0.0 if float(raw) == 0 else max(MIN_NOTICE_SECONDS, float(raw))
        else:
            problems.append(f"{at}.seconds は 0 以上の秒数で指定（0 は手動のみ。既定 {base.seconds:g}）")
    if "days" in value:
        raw = value["days"]
        if is_number(raw) and 0 < float(raw) <= 3650:
            out["days"] = float(raw)
        else:
            problems.append(f"{at}.days は 1〜3650 の日数で指定（既定 {base.days:g}）")
    if "states" in value:
        raw = value["states"]
        if isinstance(raw, list) and raw and all(isinstance(x, str) and x in STATES for x in raw):
            out["states"] = tuple(dict.fromkeys(raw))
        else:
            problems.append(f"{at}.states は状態（{'・'.join(STATES)}）の配列で指定")
    return replace(base, **out)


@dataclass(frozen=True)
class BuildingSettings:
    """`buildings`: the ledger and the tables that point at it (each None when not set)."""
    ledger: EsriSource
    three_d: Optional[EsriSource] = None
    area_links: Optional[EsriSource] = None
    changes: Optional[EsriSource] = None
    openings: Optional[EsriSource] = None
    view_width: float = VIEW_WIDTH
    #: 通知 ▸ 建物 (with `changes`); None when `notice` is false.
    notice: Optional[NoticeSettings] = NoticeSettings()

    def sight(self) -> SightSettings:
        """The tables as 見通し reads them (core/plan/sight_data.py)."""
        return SightSettings(openings=self.openings, footprints=self.ledger, buildings3d=self.three_d, area_links=self.area_links)


_KEYS = ("url", "fields", "where", "threeD", "areaLinks", "changes", "openings", "viewWidth", "notice")


def building_settings_of(value: Any, problems: list[str]) -> Optional[BuildingSettings]:
    """
    `buildings`: the ledger's URL, or `{ "url", "fields", "where", "threeD",
    "areaLinks", "changes", "openings", "viewWidth", "notice" }`; None when it cannot
    be used.
    """
    at = "buildings"
    if isinstance(value, str):
        value = {"url": value}
    if not is_record(value):
        problems.append(f'{at} は建物台帳（TBL_BUILDING）の URL か {{ "url", "threeD", "areaLinks", "changes", "openings" }} で指定')
        return None
    for k in value:
        if k not in _KEYS and k != "token":  # (a token: said once for the whole file, config.token_problem)
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(_KEYS)}）")
    ledger = esri_source_of({k: v for k, v in value.items() if k in ("url", "fields", "where")}, at, DEFAULT_BUILDING_FIELDS, problems,
                            editable=True)
    if ledger is None:
        return None
    out: dict[str, Any] = {}
    for key, attr, defaults, editable in (("threeD", "three_d", DEFAULT_BUILDING3D_FIELDS, False),
                                          ("areaLinks", "area_links", DEFAULT_AREA_LINK_FIELDS, False),
                                          ("changes", "changes", DEFAULT_CHANGE_FIELDS, True),
                                          ("openings", "openings", DEFAULT_OPENING_FIELDS, True)):
        if value.get(key) not in (None, False, ""):
            out[attr] = esri_source_of(value[key], f"{at}.{key}", defaults, problems, editable=editable)
    width = VIEW_WIDTH
    if "viewWidth" in value:
        raw = value["viewWidth"]
        if is_number(raw) and 100 <= float(raw) <= MAX_VIEW_WIDTH:
            width = float(raw)
        else:
            problems.append(f"{at}.viewWidth は 100〜{MAX_VIEW_WIDTH:g} の m で指定（既定 {VIEW_WIDTH:g}）")
    out["notice"] = notice_settings_of(value.get("notice"), f"{at}.notice", problems)
    return BuildingSettings(ledger=ledger, view_width=width, **out)


class BuildingKeys:
    #: `buildings`: the building ledger (TBL_BUILDING) and the tables pointing at it (3D, links, changes, openings;
    #: core/buildings.py); None: no ledger.
    buildings: Optional[BuildingSettings] = setting("buildings", building_settings_of)


def sight_with_buildings(sight: Optional[SightSettings], buildings: Optional[BuildingSettings]) -> Optional[SightSettings]:
    """`sight` with the building ledger's tables (`buildings`: footprints, 3D, links and openings); as it is without a ledger."""
    if buildings is None:
        return sight
    base = sight if sight is not None else SightSettings()
    return replace(base, footprints=buildings.ledger, buildings3d=buildings.three_d, area_links=buildings.area_links,
                   openings=buildings.openings)


# ---- values -------------------------------------------------------------------------------------


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if is_number(v) and math.isfinite(float(v)):
        return float(v)
    if isinstance(v, str) and v.strip():
        try:
            x = float(v.strip().replace(",", ""))
        except ValueError:
            return None
        return x if math.isfinite(x) else None
    return None


def day_text(ms: Optional[float]) -> str:
    """「2026-11-29」 of a time (this PC's day); "" for None."""
    if ms is None:
        return ""
    return datetime.fromtimestamp(float(ms) / 1000.0).strftime("%Y-%m-%d")


def day_ms(text: str) -> Optional[int]:
    """The start of a day 「2026-11-29」 (this PC's time) in ms; None when it is not one."""
    try:
        d = datetime.strptime(text.strip()[:10], "%Y-%m-%d")
    except (ValueError, AttributeError):
        return None
    return int(d.timestamp() * 1000)


def number_text(x: Optional[float]) -> str:
    """A number as the change rows keep it (two decimals at most, no trailing zeros); "" for None."""
    if x is None:
        return ""
    text = f"{float(x):.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def value_text(role: str, value: Any) -> str:
    """A value of a role as a change row keeps it (OLD_VALUE, NEW_VALUE); "" when empty."""
    kind = KINDS.get(role, "text")
    if value is None or value == "":
        return ""
    if kind == "day":
        return day_text(value)
    if kind == "number":
        return number_text(_number(value))
    if kind == "count":
        n = _number(value)
        return "" if n is None else str(int(round(n)))
    return _text(value)[:VALUE_LENGTH]


def value_of(role: str, text: str) -> Any:
    """A value of a role from its change row's text (value_text's other way); None when empty."""
    kind = KINDS.get(role, "text")
    t = (text or "").strip()
    if not t:
        return None if kind != "text" else ""
    if kind == "day":
        return day_ms(t)
    if kind == "number":
        return _number(t)
    if kind == "count":
        n = _number(t)
        return None if n is None else int(round(n))
    return t


def manual_names(value: Any) -> tuple[str, ...]:
    """The attribute names of MANUAL_FIELDS (「HEIGHT_M,CATEGORY_ID」), upper case, each once."""
    names = [n.strip().upper() for n in _text(value).replace("、", ",").replace(" ", ",").split(",")]
    return tuple(dict.fromkeys(n for n in names if n))


def manual_text(names: Iterable[str]) -> str:
    return ",".join(dict.fromkeys(n.strip().upper() for n in names if n and n.strip()))


def new_building_id() -> str:
    """A building's id made here (BLD- and ten letters and digits)."""
    return ID_PREFIX + uuid.uuid4().hex[:10].upper()


def new_change_id() -> str:
    return str(uuid.uuid4()).upper()


# ---- outlines -----------------------------------------------------------------------------------


def _local(lon0: float, lat0: float) -> Callable[[float, float], tuple[float, float]]:
    k = math.cos(math.radians(lat0))
    m = 111_320.0

    def to(lon: float, lat: float) -> tuple[float, float]:
        return (lon - lon0) * m * k, (lat - lat0) * m

    return to


def clean_rings(rings: Any) -> list[list[tuple[float, float]]]:
    """Rings of (lon, lat), unclosed, of three points or more."""
    out = []
    for ring in rings or []:
        pts = [(float(p[0]), float(p[1])) for p in ring or [] if isinstance(p, (list, tuple)) and len(p) >= 2
               and is_number(p[0]) and is_number(p[1])]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) >= 3:
            out.append(pts)
    return out


def outline_area(rings: Sequence) -> float:
    """The area of an outline (m², its holes taken out)."""
    rs = clean_rings(rings)
    if not rs:
        return 0.0
    to = _local(*rs[0][0])
    total = 0.0
    for polygon in polygons_of(rs):
        for i, ring in enumerate(polygon):
            pts = [to(x, y) for x, y in ring]
            a = abs(sum(pts[j - 1][0] * pts[j][1] - pts[j][0] * pts[j - 1][1] for j in range(len(pts)))) / 2
            total += a if i == 0 else -a
    return max(0.0, total)


def outline_centre(rings: Sequence) -> Optional[tuple[float, float]]:
    """The middle of an outline's outer rings (the mean of their points, as seen about the first point); None without one."""
    rs = clean_rings(rings)
    if not rs:
        return None
    lon0, lat0 = rs[0][0]
    pts = [p for polygon in polygons_of(rs) for p in polygon[0]]
    return lon0 + sum(p[0] - lon0 for p in pts) / len(pts), lat0 + sum(p[1] - lat0 for p in pts) / len(pts)


def outline_text(rings: Sequence) -> str:
    """「面積 1,234 m²・頂点 12」; "" without an outline."""
    rs = clean_rings(rings)
    if not rs:
        return ""
    return f"面積 {outline_area(rs):,.0f} m²・頂点 {sum(len(r) for r in rs)}"


def same_outline(a: Sequence, b: Sequence, tolerance: float = 1e-6) -> bool:
    """Whether two outlines are the same (the same rings, their points within `tolerance` degrees, about 0.1 m)."""
    ra, rb = clean_rings(a), clean_rings(b)
    if len(ra) != len(rb):
        return False
    for x, y in zip(ra, rb):
        if len(x) != len(y):
            return False
        # The same ring may start at another point.
        start = next((k for k, p in enumerate(y) if abs(p[0] - x[0][0]) <= tolerance and abs(p[1] - x[0][1]) <= tolerance), None)
        if start is None:
            return False
        y2 = y[start:] + y[:start]
        if not all(abs(p[0] - q[0]) <= tolerance and abs(p[1] - q[1]) <= tolerance for p, q in zip(x, y2)):
            y3 = [y2[0]] + list(reversed(y2[1:]))
            if not all(abs(p[0] - q[0]) <= tolerance and abs(p[1] - q[1]) <= tolerance for p, q in zip(x, y3)):
                return False
    return True


def holds(rings: Sequence, lon: float, lat: float) -> bool:
    """Whether a point is inside an outline."""
    rs = clean_rings(rings)
    return bool(rs) and in_rings(rs, lon, lat)


def _box_of(rings: Sequence) -> Optional[tuple[float, float, float, float]]:
    pts = [p for r in clean_rings(rings) for p in r]
    if not pts:
        return None
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


# ---- buildings ----------------------------------------------------------------------------------


@dataclass
class LedgerBuilding:
    """One row of TBL_BUILDING."""
    id: str
    name: str = ""
    category: str = ""
    state: str = ""
    state_date: Optional[int] = None
    height: Optional[float] = None
    eave: Optional[float] = None
    levels: Optional[int] = None
    base: Optional[float] = None
    height_source: str = ""
    #: MANUAL_FIELDS: the attribute names edited by hand (upper case).
    manual: tuple = ()
    source: str = ""
    source_date: Optional[int] = None
    note: str = ""
    #: ROOF_SHAPE (building_shape.ROOF_SHAPES' names; "" not set: its 3D row, else a box) and ROOF_DIRECTION (degrees from north).
    roof_shape: str = ""
    roof_direction: Optional[float] = None
    #: The outline: rings of (lon, lat).
    rings: list = field(default_factory=list)
    oid: Optional[int] = None
    #: The edit tracking fields as read ("" / None when the table has none).
    created_by: str = ""
    created_at: Optional[int] = None
    updated_by: str = ""
    updated_at: Optional[int] = None

    def get(self, role: str) -> Any:
        return getattr(self, _ATTRS.get(role, role))

    def with_value(self, role: str, value: Any) -> "LedgerBuilding":
        return replace(self, **{_ATTRS.get(role, role): value})

    @property
    def label(self) -> str:
        return self.name or self.id

    @property
    def centre(self) -> Optional[tuple[float, float]]:
        return outline_centre(self.rings)

    @property
    def demolished(self) -> bool:
        return self.state == DEMOLISHED

    def height_text(self) -> str:
        """「12 m（軒 9 m）」; "" without a height."""
        if self.height is None:
            return ""
        eave = f"（軒 {number_text(self.eave)} m）" if self.eave is not None and abs(self.eave - self.height) >= 0.05 else ""
        return f"{number_text(self.height)} m{eave}"


#: The roles whose attribute on LedgerBuilding is named otherwise.
_ATTRS = {"stateDate": "state_date", "heightSource": "height_source", "sourceDate": "source_date", "roofShape": "roof_shape",
          "roofDirection": "roof_direction"}


def building_of(feature: dict, fields: dict, oid_field: str = "OBJECTID") -> Optional[LedgerBuilding]:
    """A row as a building; None without its id."""
    a = feature.get("attributes") or {}
    upper = {k.upper(): v for k, v in a.items()}

    def get(role: str) -> Any:
        name = fields.get(role)
        if not name:
            return None
        return a[name] if name in a else upper.get(name.upper())

    bid = _text(get("id"))
    if not bid:
        return None
    levels = _number(get("levels"))
    state = _text(get("state"))
    oid = a.get(oid_field)
    if not is_number(oid):
        oid = next((x for k, x in a.items() if k.upper() in ("OBJECTID", "FID", "OID") and is_number(x)), None)
    tracked = edit_stamp.tracking().fields

    def stamp(role: str) -> Any:
        name = (tracked.get(role) or "").upper()
        return upper.get(name) if name else None

    return LedgerBuilding(
        id=bid, name=_text(get("name")), category=_text(get("category")), state=state if state in STATES else (state and UNKNOWN),
        state_date=ms_of(get("stateDate")) if get("stateDate") is not None else None, height=_number(get("height")),
        eave=_number(get("eave")), levels=int(round(levels)) if levels is not None else None, base=_number(get("base")),
        height_source=_text(get("heightSource")), manual=manual_names(get("manual")), source=_text(get("source")),
        source_date=ms_of(get("sourceDate")) if get("sourceDate") is not None else None, note=_text(get("note")),
        roof_shape=_text(get("roofShape")), roof_direction=_direction(get("roofDirection")),
        rings=clean_rings((feature.get("geometry") or {}).get("rings")), oid=int(oid) if is_number(oid) else None,
        created_by=_text(stamp("createdBy")), created_at=ms_of(stamp("createdAt")) if stamp("createdAt") is not None else None,
        updated_by=_text(stamp("updatedBy")), updated_at=ms_of(stamp("updatedAt")) if stamp("updatedAt") is not None else None,
    )


def _direction(v: Any) -> Optional[float]:
    """ROOF_DIRECTION as degrees from 0 up to 360; None when empty."""
    n = _number(v)
    return None if n is None else n % 360


def _attributes(values: dict, fields: dict, types: dict, lengths: dict) -> dict:
    out = {}
    for role, v in values.items():
        name = fields.get(role)
        if not name or name not in types:
            continue
        if isinstance(v, str):
            v = v[:lengths[name]] if lengths.get(name) else v
            v = v or None
        out[name] = fit_value(v, types[name])
    return out


def _polygon(rings: Sequence) -> dict:
    return {"rings": [[list(p) for p in r] + [list(r[0])] for r in esri_rings(clean_rings(rings))], "spatialReference": {"wkid": 4326}}


def building_feature(b: LedgerBuilding, fields: dict, layer, shape: bool = True, roles: Optional[Iterable[str]] = None) -> dict:
    """
    A building as a feature to add or update (its outline when `shape`), with
    `roles` only those attributes; ValueError for a text typed longer than its column.
    """
    values = {"id": b.id, "name": b.name, "category": b.category, "state": b.state, "stateDate": b.state_date, "height": b.height,
              "eave": b.eave, "levels": b.levels, "base": b.base, "heightSource": b.height_source, "manual": manual_text(b.manual),
              "source": b.source, "sourceDate": b.source_date, "note": b.note, "roofShape": b.roof_shape,
              "roofDirection": b.roof_direction}
    if roles is not None:
        roles = set(roles)
        values = {r: v for r, v in values.items() if r in roles}
    problem = too_long({fields.get(r, ""): (LABELS[r], values.get(r)) for r in ("name", "heightSource", "note")}, layer.field_lengths)
    if problem:
        raise ValueError(problem)
    feature: dict[str, Any] = {"attributes": _attributes(values, fields, layer.field_types, layer.field_lengths)}
    if shape and b.rings:
        feature["geometry"] = _polygon(b.rings)
    if b.oid is not None:
        feature["attributes"][layer.object_id_field] = b.oid
    return feature


def check_building(b: LedgerBuilding) -> list[str]:
    """What is wrong with a building before it is saved (empty: nothing)."""
    out = []
    if not b.id.strip():
        out.append("建物 ID なし")
    if not clean_rings(b.rings):
        out.append("外形なし（地図で描く）")
    elif outline_area(b.rings) < 1.0:
        out.append("外形が過小（1 m² 未満）")
    if b.height is not None and not 0 < b.height <= 1000:
        out.append("高さは 0 より大きく 1000 m まで")
    if b.eave is not None and not 0 < b.eave <= 1000:
        out.append("軒の高さは 0 より大きく 1000 m まで")
    if b.height is not None and b.eave is not None and b.eave > b.height + 0.005:
        out.append("軒の高さが高さより高い")
    if b.levels is not None and not 0 <= b.levels <= 300:
        out.append("階数は 0〜300")
    if b.state and b.state not in STATES:
        out.append(f"状態は {'・'.join(STATES)} のどれか")
    if b.roof_shape and b.roof_shape not in ROOF_SHAPES:
        out.append(f"屋根の形は {'・'.join(ROOF_SHAPES)} のどれか")
    if b.roof_direction is not None and not 0 <= b.roof_direction < 360:
        out.append("棟の向きは 0 以上 360 未満（度。北 0・東 90）")
    if b.roof_shape and b.roof_shape != ROOF_NAMES["flat"] and b.height is None:
        out.append("屋根の形には高さが必要")
    return out


def differences(before: Optional[LedgerBuilding], after: LedgerBuilding) -> list[tuple[str, str, str]]:
    """The roles changed (EDITABLE, and SHAPE for the outline) as (role, old text, new text), in the form's order."""
    out = []
    for role, _kind in EDITABLE:
        old = value_text(role, before.get(role)) if before is not None else ""
        new = value_text(role, after.get(role))
        if old != new:
            out.append((role, old, new))
    if before is not None and not same_outline(before.rings, after.rings):
        out.append((SHAPE, outline_text(before.rings), outline_text(after.rings)))
    return out


# ---- reading ------------------------------------------------------------------------------------


def _layer(client: EsriClient, source: Optional[EsriSource], needed: Sequence[str], what: str, token: Optional[str]):
    if source is None:
        raise EsriError(f"{what}は使用不可（管理者に連絡: buildings）", code="E703")
    info = client.layer(source.url, token, refresh=True)
    missing = [source.fields[r] for r in needed if source.fields[r] not in info.field_types]
    if missing:
        raise EsriError(f"{what}に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return info


def _where(source: EsriSource, *clauses: str) -> str:
    parts = [c for c in (source.where, *clauses) if c]
    return " AND ".join(f"({c})" for c in parts) or "1=1"


def _read(client: EsriClient, s: BuildingSettings, where: str, token: Optional[str], extra: Optional[dict] = None,
          limit: int = MOST, cut: bool = False, cancelled: Optional[Callable[[], bool]] = None) -> list[LedgerBuilding]:
    info = _layer(client, s.ledger, NEEDED_BUILDING, "建物台帳", token)
    rows = client.query_all(s.ledger.url, _where(s.ledger, where), token, geometry=True, extra=extra, limit=limit, cut=cut,
                            cancelled=cancelled)
    out = [b for b in (building_of(r, s.ledger.fields, info.object_id_field) for r in rows) if b is not None]
    return sorted(out, key=lambda b: (b.name.casefold() if b.name else "￿", b.id))


def box_query(box: Sequence[float]) -> dict:
    """The query's parameters for the buildings meeting a box (west, south, east, north in degrees)."""
    w, s, e, n = (float(v) for v in box)
    envelope = {"xmin": w, "ymin": s, "xmax": e, "ymax": n, "spatialReference": {"wkid": 4326}}
    return {"geometry": json.dumps(envelope), "geometryType": "esriGeometryEnvelope", "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects"}


def load_in_box(client: EsriClient, s: BuildingSettings, box: Sequence[float], token: Optional[str] = None,
                cancelled: Optional[Callable[[], bool]] = None) -> list[LedgerBuilding]:
    """The buildings meeting a box (west, south, east, north), by name."""
    return _read(client, s, "", token, box_query(box), cancelled=cancelled)


def search_buildings(client: EsriClient, s: BuildingSettings, text: str, token: Optional[str] = None,
                     limit: int = MOST_FOUND) -> list[LedgerBuilding]:
    """The buildings whose name or id holds the words (each of them, case aside), `limit` at most."""
    f = s.ledger.fields
    clauses = []
    for word in text.split():
        w = like_text(word.upper())
        clauses.append(f"(UPPER({f['id']}) LIKE '%{w}%' ESCAPE '\\'" + (f" OR UPPER({f['name']}) LIKE '%{w}%' ESCAPE '\\'" if f.get("name")
                                                                       else "") + ")")
    if not clauses:
        return []
    return _read(client, s, " AND ".join(clauses), token, limit=limit, cut=True)


def load_by_ids(client: EsriClient, s: BuildingSettings, ids: Iterable[str], token: Optional[str] = None,
                cancelled: Optional[Callable[[], bool]] = None) -> list[LedgerBuilding]:
    """The buildings of these ids (those not there left out)."""
    wanted = sorted({i for i in ids if i})
    out: list[LedgerBuilding] = []
    f = s.ledger.fields
    for k in range(0, len(wanted), BATCH):
        chunk = wanted[k:k + BATCH]
        out += _read(client, s, f"{f['id']} IN ({','.join(quote(i) for i in chunk)})", token, limit=len(chunk) * 4 + 10,
                     cancelled=cancelled)
    return out


def buildings_at(client: EsriClient, s: BuildingSettings, lon: float, lat: float, token: Optional[str] = None) -> list[LedgerBuilding]:
    """The buildings holding a point (the smallest first: a building inside a site's outline before the site)."""
    extra = {"geometry": json.dumps({"x": float(lon), "y": float(lat), "spatialReference": {"wkid": 4326}}),
             "geometryType": "esriGeometryPoint", "inSR": "4326", "spatialRel": "esriSpatialRelIntersects"}
    found = [b for b in _read(client, s, "", token, extra, limit=100, cut=True) if holds(b.rings, lon, lat) or not b.rings]
    return sorted(found, key=lambda b: outline_area(b.rings))


def holding(buildings: Iterable[LedgerBuilding], lon: float, lat: float, skip_demolished: bool = False) -> Optional[LedgerBuilding]:
    """The smallest of the buildings holding a point; None when none does."""
    found = [b for b in buildings if holds(b.rings, lon, lat) and not (skip_demolished and b.demolished)]
    return min(found, key=lambda b: outline_area(b.rings)) if found else None


#: The points asked of the ledger in one query (buildings_holding).
POINTS_AT_ONCE = 200


def buildings_holding(client: EsriClient, s: BuildingSettings, points: Sequence[tuple[float, float]], token: Optional[str] = None,
                      cancelled: Optional[Callable[[], bool]] = None) -> list[Optional[LedgerBuilding]]:
    """
    For each point (lon, lat), the building it is in: the smallest holding it, not demolished; None when none does
    (段階 3: AI の検出が外形の中に入ったら建物名). Asked as multipoints, POINTS_AT_ONCE at a time.
    """
    out: list[Optional[LedgerBuilding]] = [None] * len(points)
    for k in range(0, len(points), POINTS_AT_ONCE):
        chunk = [(float(x), float(y)) for x, y in points[k:k + POINTS_AT_ONCE]]
        multipoint = {"points": [list(p) for p in chunk], "spatialReference": {"wkid": 4326}}
        extra = {"geometry": json.dumps(multipoint), "geometryType": "esriGeometryMultipoint", "inSR": "4326",
                 "spatialRel": "esriSpatialRelIntersects"}
        found = _read(client, s, "", token, extra, cancelled=cancelled)
        for i, (x, y) in enumerate(chunk):
            out[k + i] = holding(found, x, y, skip_demolished=True)
    return out


#: How far from a record's point the buildings are offered in 観測記録's form (m): the aircraft in front of a hangar.
NEAR_M = 100.0


def distance_to(rings: Sequence, lon: float, lat: float) -> float:
    """How far a point is from an outline (m): 0 inside it, else to its nearest edge; inf without an outline."""
    rs = clean_rings(rings)
    if not rs:
        return math.inf
    if in_rings(rs, lon, lat):
        return 0.0
    to = _local(lon, lat)
    best = math.inf
    for ring in rs:
        pts = [to(x, y) for x, y in ring]
        for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
            dx, dy = bx - ax, by - ay
            t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
            best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


def near_box(lon: float, lat: float, metres: float = NEAR_M) -> tuple[float, float, float, float]:
    """The box (west, south, east, north) `metres` around a point."""
    dy = metres / 111_320.0
    dx = metres / (111_320.0 * max(0.01, math.cos(math.radians(lat))))
    return lon - dx, lat - dy, lon + dx, lat + dy


def nearest(buildings: Iterable[LedgerBuilding], lon: float, lat: float, metres: float = NEAR_M) -> list[tuple[LedgerBuilding, float]]:
    """
    The buildings within `metres` of a point with their distance (0 inside), nearest first (those holding it: the
    smallest first); demolished ones after the rest.
    """
    out = [(b, distance_to(b.rings, lon, lat)) for b in buildings]
    out = [(b, d) for b, d in out if d <= metres]
    return sorted(out, key=lambda bd: (bd[0].demolished, bd[1], outline_area(bd[0].rings)))


def in_box(b: LedgerBuilding, box: Sequence[float]) -> bool:
    """Whether a building's outline meets a box (west, south, east, north): their boxes overlap."""
    bb = _box_of(b.rings)
    if bb is None:
        return False
    w, s, e, n = box
    return bb[0] <= e and bb[2] >= w and bb[1] <= n and bb[3] >= s


def matches(b: LedgerBuilding, words: str, category_names: Optional[dict] = None) -> bool:
    """Whether every word is in the building's name, id, use (its category's name), state, height source or note."""
    use = (category_names or {}).get(b.category.casefold(), b.category)
    hay = " ".join((b.name, b.id, use, b.category, b.state, b.height_source, b.note, b.source)).casefold()
    return all(w.casefold() in hay for w in words.split())


# ---- changes ------------------------------------------------------------------------------------


@dataclass
class BuildingChange:
    """One row of TBL_BUILDING_CHANGE."""
    building: str
    field: str
    old: str = ""
    new: str = ""
    source: str = ""
    image: str = ""
    id: str = ""
    #: The outline before the change (a SHAPE or DELETED row): rings of (lon, lat).
    rings: list = field(default_factory=list)
    by: str = ""
    at: Optional[int] = None
    oid: Optional[int] = None

    @property
    def imported(self) -> bool:
        return self.source.startswith(IMPORT_SOURCE)

    def role(self, fields: dict) -> str:
        """The role of its attribute (by the ledger's names), or the attribute itself (SHAPE, ADDED, DELETED, or one unknown)."""
        upper = self.field.upper()
        return next((r for r, name in fields.items() if name.upper() == upper), self.field)

    def what(self, fields: dict) -> str:
        """「高さ」「外形」「追加」「削除」."""
        if self.field.upper() == SHAPE:
            return "外形"
        if self.field.upper() == ADDED:
            return "追加"
        if self.field.upper() == DELETED:
            return "削除"
        return LABELS.get(self.role(fields), self.field)


def change_of(feature: dict, fields: dict, oid_field: str = "OBJECTID") -> Optional[BuildingChange]:
    a = feature.get("attributes") or {}
    upper = {k.upper(): v for k, v in a.items()}

    def get(role: str) -> Any:
        name = fields.get(role)
        return upper.get(name.upper()) if name else None

    building, what = _text(get("building")), _text(get("field"))
    if not building or not what:
        return None
    tracked = edit_stamp.tracking().fields
    by = upper.get((tracked.get("createdBy") or "").upper())
    at = upper.get((tracked.get("createdAt") or "").upper())
    oid = a.get(oid_field)
    return BuildingChange(building=building, field=what, old=_text(get("old")), new=_text(get("new")), source=_text(get("source")),
                          image=_text(get("image")), id=_text(get("id")), rings=clean_rings((feature.get("geometry") or {}).get("rings")),
                          by=_text(by), at=ms_of(at) if at is not None else None, oid=int(oid) if is_number(oid) else None)


def change_feature(c: BuildingChange, fields: dict, layer) -> dict:
    values = {"id": c.id or new_change_id(), "building": c.building, "field": c.field, "old": c.old[:VALUE_LENGTH],
              "new": c.new[:VALUE_LENGTH], "source": c.source, "image": c.image}
    feature: dict[str, Any] = {"attributes": _attributes(values, fields, layer.field_types, layer.field_lengths)}
    if c.rings and layer.geometry_type == "esriGeometryPolygon":
        feature["geometry"] = _polygon(c.rings)
    return feature


def load_changes(client: EsriClient, s: BuildingSettings, building_id: str, token: Optional[str] = None) -> list[BuildingChange]:
    """A building's changes, the newest first (by when they were written, else by the order they were added)."""
    c = s.changes
    if c is None or not building_id:
        return []
    info = _layer(client, c, NEEDED_CHANGE, "建物の変更記録", token)
    rows = client.query_all(c.url, _where(c, f"{c.fields['building']} = {quote(building_id)}"), token, geometry=True,
                            limit=MOST_CHANGES, cut=True)
    out = [x for x in (change_of(r, c.fields, info.object_id_field) for r in rows) if x is not None]
    return sorted(out, key=lambda x: (x.at or 0, x.oid or 0), reverse=True)


def load_changes_since(client: EsriClient, s: BuildingSettings, since: int, fields: Sequence[str] = (), token: Optional[str] = None,
                       limit: int = MOST_CHANGES) -> list[BuildingChange]:
    """The changes written since a time (ms; by the edit tracking's 作成日時), of these attributes when given, the newest first."""
    c = s.changes
    created = (edit_stamp.tracking().fields.get("createdAt") or "").strip()
    if c is None or not created:
        return []
    info = _layer(client, c, NEEDED_CHANGE, "建物の変更記録", token)
    if created.upper() not in {n.upper() for n in info.field_types}:
        return []
    clauses = [f"{created} >= {timestamp(since)}"]
    if fields:
        clauses.append(f"UPPER({c.fields['field']}) IN ({','.join(quote(f.upper()) for f in fields)})")
    rows = client.query_all(c.url, _where(c, *clauses), token, geometry=False, limit=limit, cut=True)
    out = [x for x in (change_of(r, c.fields, info.object_id_field) for r in rows) if x is not None]
    return sorted(out, key=lambda x: (x.at or 0, x.oid or 0), reverse=True)


@dataclass(frozen=True)
class StateNotice:
    """A building whose state became one told of (通知 ▸ 建物): its change row and the building as the ledger has it now."""
    change: BuildingChange
    #: None when it is no longer in the ledger (deleted since).
    building: Optional[LedgerBuilding] = None
    #: The names of the geofences its outline meets.
    fences: tuple = ()

    @property
    def label(self) -> str:
        return self.building.label if self.building is not None else self.change.building


def state_notices(client: EsriClient, s: BuildingSettings, since: int, token: Optional[str] = None,
                  fences: Optional[Sequence[Any]] = None) -> list[StateNotice]:
    """
    The state changes written since a time to a state told of (`notice.states`), the newest first, with their buildings
    (段階 3: 建設中・解体済みになったら知らせる). `fences` (each with `name` and `rings`, 通報's geofences): only the
    buildings whose outline meets one (a building gone from the ledger, or without an outline, is left out then).
    Needs the changes table's edit tracking (作成日時); [] without it.
    """
    if s.notice is None:
        return []
    return state_changes(client, s, since, s.notice.states, token, fences)


def alert_states(s: BuildingSettings) -> tuple:
    """
    The states whose changes go to 通報 too (tsudo 2026-11-30 「通報の方にも入れようやっぱり」): those of 通知 ▸ 建物
    (`notice.states`), the default ones (建設中・解体済み) when the notices are off (`notice` false).
    """
    return s.notice.states if s.notice is not None else NoticeSettings().states


def state_changes(client: EsriClient, s: BuildingSettings, since: int, states: Sequence[str], token: Optional[str] = None,
                  fences: Optional[Sequence[Any]] = None, end: Optional[float] = None) -> list[StateNotice]:
    """
    The BUILDING_STATE changes written between `since` and `end` (ms; by the edit tracking's 作成日時) to one of
    `states`, the newest first, with their buildings; with `fences`, only those whose outline meets one (state_notices).
    """
    if s.changes is None or not states:
        return []
    state_name = s.ledger.fields.get("state", "BUILDING_STATE")
    found = [c for c in load_changes_since(client, s, since, (state_name,), token)
             if c.new in states and (end is None or c.at is None or c.at <= end)]
    ledger = {b.id: b for b in load_by_ids(client, s, {c.building for c in found}, token)} if found else {}
    if fences is None:
        return [StateNotice(c, ledger.get(c.building)) for c in found]
    out = []
    for c in found:
        b = ledger.get(c.building)
        if b is None or not b.rings:
            continue
        met = tuple(dict.fromkeys(f.name for f in fences if rings_overlap(b.rings, f.rings)))
        if met:
            out.append(StateNotice(c, b, met))
    return out


def load_change(client: EsriClient, s: BuildingSettings, change_id: str, token: Optional[str] = None) -> Optional[BuildingChange]:
    """The change of a CHANGE_ID (通報記録's row of a building's change: its building opened); None when not there."""
    c = s.changes
    if c is None or not change_id or not c.fields.get("id"):
        return None
    info = _layer(client, c, NEEDED_CHANGE, "建物の変更記録", token)
    rows = client.query_all(c.url, _where(c, f"{c.fields['id']} = {quote(change_id)}"), token, geometry=False, limit=5)
    found = [x for x in (change_of(r, c.fields, info.object_id_field) for r in rows) if x is not None]
    return found[0] if found else None


def notices_possible(client: EsriClient, s: BuildingSettings, token: Optional[str] = None) -> str:
    """Why 通知 ▸ 建物 cannot read the changes ("" when it can): no table, or no edit tracking's 作成日時 there."""
    if s.changes is None:
        return "建物の変更記録（buildings.changes）が未設定"
    created = (edit_stamp.tracking().fields.get("createdAt") or "").strip()
    if not created:
        return "編集の記録（editTracking）の作成日時が未設定"
    info = _layer(client, s.changes, NEEDED_CHANGE, "建物の変更記録", token)
    if created.upper() not in {n.upper() for n in info.field_types}:
        return f"建物の変更記録に作成日時（{created}）なし（エディター トラッキングを有効に）"
    return ""


@dataclass(frozen=True)
class StateStep:
    """One state a building was in (段階 3: 状態の移り変わり)."""
    state: str
    #: Since when: the 確認日 (STATE_DATE) saved with it, else when the change was written; None unknown.
    since: Optional[int] = None
    #: What it was seen on (確認のもと) and the image, and who wrote it.
    source: str = ""
    image: str = ""
    by: str = ""
    #: The state the ledger has now.
    now: bool = False


#: A STATE_DATE change this near a BUILDING_STATE change (ms) was saved with it (one save writes both).
SAME_SAVE_MS = 120_000


def state_timeline(b: LedgerBuilding, changes: Sequence[BuildingChange], fields: Optional[dict] = None) -> list[StateStep]:
    """
    The states a building went through, the oldest first (its BUILDING_STATE changes; the one before the first change,
    and the ledger's state now when no change says it), each since its 確認日 when one was saved with it.
    """
    f = fields or DEFAULT_BUILDING_FIELDS
    state_name, date_name = f.get("state", "BUILDING_STATE").upper(), f.get("stateDate", "STATE_DATE").upper()
    rows = sorted((c for c in changes if c.building == b.id), key=lambda c: (c.at or 0, c.oid or 0))
    states = [c for c in rows if c.field.upper() == state_name and c.new]
    dates = [c for c in rows if c.field.upper() == date_name and c.new]
    added = next((c for c in rows if c.field.upper() == ADDED), None)
    steps: list[StateStep] = []
    if states and states[0].old:
        steps.append(StateStep(states[0].old, added.at if added is not None else b.source_date,
                               added.source if added is not None else b.source, added.image if added is not None else "",
                               added.by if added is not None else ""))
    for c in states:
        date = next((d for d in dates if abs((d.at or 0) - (c.at or 0)) <= SAME_SAVE_MS), None)
        since = day_ms(date.new) if date is not None else None
        steps.append(StateStep(c.new, since if since is not None else c.at, c.source, c.image, c.by))
    if b.state and (not steps or steps[-1].state != b.state):
        steps.append(StateStep(b.state, b.state_date, "" if states else b.source))
    if steps and steps[-1].state == b.state:
        steps[-1] = replace(steps[-1], now=True)
    return steps


def source_value(changes: Sequence[BuildingChange], attribute: str) -> Optional[BuildingChange]:
    """
    The change that holds an attribute's value from its source (「出典の値に
    戻す」): the first hand change of it after its last change by an import
    (its OLD_VALUE, or its shape before); None when there is none.
    """
    rows = sorted((c for c in changes if c.field.upper() == attribute.upper()), key=lambda c: (c.at or 0, c.oid or 0))
    last_import = max((i for i, c in enumerate(rows) if c.imported), default=-1)
    return next((c for c in rows[last_import + 1:] if not c.imported and c.source != REVERT_SOURCE), None)


# ---- writing ------------------------------------------------------------------------------------


@dataclass
class Saved:
    """A building as saved and the changes written for it."""
    building: LedgerBuilding
    changes: list = field(default_factory=list)
    #: Change rows that could not be written (the table missing, or refused): what to tell.
    problem: str = ""


def _check_result(result, what: str, adding: bool) -> dict:
    r = ((result.add_results if adding else result.update_results) or [{}])[0]
    if not r.get("success"):
        raise EsriError(code="E305", detail=f"{what}の{'追加' if adding else '更新'}: " + ((r.get("error") or {}).get("description") or ""))
    return r


def _attribute(s: BuildingSettings, role: str) -> str:
    """The attribute name of a role as the change rows and MANUAL_FIELDS keep it (SHAPE for the outline)."""
    return SHAPE if role == SHAPE else (s.ledger.fields.get(role) or role).upper()


def _as_now(client: EsriClient, s: BuildingSettings, layer, building: LedgerBuilding, token: Optional[str]) -> LedgerBuilding:
    """The building as the ledger has it now (someone may have edited it since it was read); E302 when its row is gone."""
    oid = layer.object_id_field
    rows = client.query_all(s.ledger.url, f"{oid} = {int(building.oid)}", token, geometry=True, limit=10)
    now = next((b for b in (building_of(r, s.ledger.fields, oid) for r in rows) if b is not None), None)
    if now is None:
        raise EsriError(code="E302", detail=f"建物台帳 {building.id}")
    return now


def _update(client: EsriClient, s: BuildingSettings, layer, building: LedgerBuilding, changed: Sequence[tuple], token: Optional[str]) -> None:
    """Writes the roles changed and MANUAL_FIELDS of a building's row: what someone else changed of it since stays."""
    roles = [r for r, _o, _n in changed]
    feature = building_feature(building, s.ledger.fields, layer, shape=SHAPE in roles, roles=[*roles, "manual"])
    _check_result(client.apply_edits(s.ledger.url, updates=[feature], token=token), "建物台帳", False)


def write_changes(client: EsriClient, s: BuildingSettings, changes: Sequence[BuildingChange], token: Optional[str] = None) -> str:
    """Adds change rows; what went wrong ("" when all were written or there is no table to write them to)."""
    c = s.changes
    if c is None or not changes:
        return ""
    try:
        layer = _layer(client, c, NEEDED_CHANGE, "建物の変更記録", token)
        result = client.apply_edits(c.url, adds=[change_feature(x, c.fields, layer) for x in changes], token=token,
                                    key=c.fields["id"])
    except EsriError as error:
        return f"変更記録の書き込みに失敗: {error}"
    bad = [r for r in result.add_results if not r.get("success")]
    return f"変更記録 {len(bad)} 件の書き込みに失敗" if bad else ""


def save_building(client: EsriClient, s: BuildingSettings, building: LedgerBuilding, before: Optional[LedgerBuilding] = None,
                  source: str = "", image: str = "", token: Optional[str] = None, mark: bool = True) -> Saved:
    """
    Adds a building (`before` None) or updates it from `before`: the
    attributes changed are marked as edited by hand (MANUAL_FIELDS, unless
    `mark` is False) and each change is written to TBL_BUILDING_CHANGE
    (`source`: where it was seen, `image`: the image's id).
    """
    problems = check_building(building)
    if problems:
        raise ValueError("・".join(problems))
    layer = _layer(client, s.ledger, NEEDED_BUILDING, "建物台帳", token)
    changed = differences(before, building)
    if before is not None and not changed:
        return Saved(before)
    adding = before is None or building.oid is None
    if adding:
        # Saved already (an answer lost on the way, then 保存 again): updated, not added twice.
        there = client.find(s.ledger.url, s.ledger.fields["id"], [building.id], token,
                            out_fields=f"{layer.object_id_field},{s.ledger.fields['id']}").get(building.id)
        oid = there.get(layer.object_id_field) if there is not None else None
        building = replace(building, oid=int(oid) if is_number(oid) else None, manual=tuple(n.upper() for n in building.manual))
        feature = building_feature(building, s.ledger.fields, layer)
        if building.oid is not None:
            _check_result(client.apply_edits(s.ledger.url, updates=[feature], token=token), "建物台帳", False)
        else:
            r = _check_result(client.apply_edits(s.ledger.url, adds=[feature], token=token, key=s.ledger.fields["id"]), "建物台帳", True)
            building = replace(building, oid=int(r["objectId"]) if is_number(r.get("objectId")) else None)
        rows = [BuildingChange(building.id, ADDED, "", building.label, source, image)]
    else:
        # Only what was changed here, on what is there now: someone else's changes stay, shown once saved, and the record of
        # the changes says what each value was in the ledger (「12→15」 twice when two people gave the same height).
        now, edited = _as_now(client, s, layer, building, token), building
        names = list(now.manual)
        if mark:
            names += [_attribute(s, role) for role, _o, _n in changed if role != "note"]
        building = replace(now, manual=tuple(dict.fromkeys(n.upper() for n in names)))
        for role, _old, _new in changed:
            building = replace(building, rings=edited.rings) if role == SHAPE else building.with_value(role, edited.get(role))
        changed = differences(now, building)
        if changed or building.manual != now.manual:
            _update(client, s, layer, building, changed, token)
        rows = [BuildingChange(building.id, _attribute(s, role), old, new, source, image, rings=now.rings if role == SHAPE else [])
                for role, old, new in changed]
    return Saved(building, rows, write_changes(client, s, rows, token))


def revert_value(client: EsriClient, s: BuildingSettings, building: LedgerBuilding, attribute: str,
                 changes: Optional[Sequence[BuildingChange]] = None, token: Optional[str] = None) -> Saved:
    """
    「出典の値に戻す」: an attribute (or SHAPE) back to its value before the
    first hand change (source_value), and no longer marked as edited by hand,
    so that the next import writes it. Without a change row to go back to,
    only the mark is taken off.
    """
    attribute = attribute.upper()
    if changes is None:
        changes = load_changes(client, s, building.id, token)
    found = source_value(changes, attribute)
    layer = _layer(client, s.ledger, NEEDED_BUILDING, "建物台帳", token)
    building = _as_now(client, s, layer, building, token)
    after = replace(building, manual=tuple(n for n in building.manual if n != attribute))
    if found is not None:
        if attribute == SHAPE:
            if found.rings:
                after = replace(after, rings=found.rings)
        else:
            role = next((r for r, name in s.ledger.fields.items() if name.upper() == attribute), "")
            if role in KINDS:
                after = after.with_value(role, value_of(role, found.old))
    changed = differences(building, after)
    _update(client, s, layer, after, changed, token)
    rows = [BuildingChange(after.id, _attribute(s, role), old, new, REVERT_SOURCE, rings=building.rings if role == SHAPE else [])
            for role, old, new in changed]
    return Saved(after, rows, write_changes(client, s, rows, token))


def delete_building(client: EsriClient, s: BuildingSettings, building: LedgerBuilding, source: str = "",
                    token: Optional[str] = None) -> Saved:
    """Deletes a building (a DELETED row keeps its name and outline)."""
    if building.oid is None:
        raise ValueError("保存していない建物は削除不可")
    # (its name and outline as they are now, which its row of the changes keeps; E302 when someone deleted it already)
    building = _as_now(client, s, _layer(client, s.ledger, NEEDED_BUILDING, "建物台帳", token), building, token)
    results = client.delete_features(s.ledger.url, [building.oid], token)
    if results and not all(r.get("success") for r in results):
        raise EsriError(code="E305", detail="建物台帳の削除: " + ((results[0].get("error") or {}).get("description") or ""))
    rows = [BuildingChange(building.id, DELETED, building.label, "", source, rings=building.rings)]
    return Saved(building, rows, write_changes(client, s, rows, token))


# ---- what points at a building ------------------------------------------------------------------


def load_openings_of(client: EsriClient, s: BuildingSettings, building_id: str, token: Optional[str] = None) -> list[Opening]:
    """The openings (TBL_BUILDING_OPENING) of a building, by name."""
    o = s.openings
    if o is None or not building_id:
        return []
    info = client.layer(o.url, token, refresh=True)
    if o.fields.get("building") not in info.field_types:
        return []
    rows = client.query_all(o.url, _where(o, f"{o.fields['building']} = {quote(building_id)}"), token, geometry=True, limit=2000, cut=True)
    out = [x for x in (opening_of(r, o.fields, info.object_id_field) for r in rows) if x is not None]
    return sorted(out, key=lambda x: (x.name, x.kind, x.id))


def ids_text(buildings: Iterable[LedgerBuilding]) -> str:
    return "、".join(b.label for b in buildings)


def now_ms() -> int:
    return int(time.time() * 1000)
