"""
観測記録の属性ルールを動かし直す (tsudo 2026-12-08: 「関心地域の形状変更のあと、観測記録の関連するレコードに属性
ルールを発動させたい」; design 「MIKAGE が動かす」 chosen on the card).

The records' attribute rules of the enterprise geodatabase (`NAMED_AREA_OBJECTID`, the smallest active place
holding the record: docs/arcgis-setup.md) are calculated when a record is added or updated, so an area whose
shape changes leaves the records around it with what the rule gave before. After MIKAGE saves areas (the 「共有」
tab's form, 取り込み and its undo, 一括編集 and its undo) whose shape, 有効 or 用途 changed, or that are new, the
records that may get another value are updated as they are: the update fires the rules' 「更新」 trigger on the
server (ArcGIS Enterprise 11.3 has no triggering fields: any update runs them, values changed or not).

Which records: those inside the area's shape before or after the change, and those whose
`NAMED_AREA_OBJECTID` is the area (records marked deleted are left). What is sent: the object id and the record's
own id as it is, nothing else, and not the tracking fields (who and when: it is nobody's edit of the record).

Only the stores whose `rerunRulesOnAreaChange` is true (a store without such rules would be updated for nothing).
Saved areas changed elsewhere (ArcGIS Pro, Portal) are run by hand: 「共有」 tab その他 ▸ 観測記録の属性ルールを動かす….
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence

from . import audit
from .esri import EsriClient, EsriError
from .shapes import esri_rings
from .util import is_number

#: Over this many records, MIKAGE asks before sending (the updates take a while: 100 to a request).
ASK_OVER = 2000
#: Records to a request (each one runs the rules on the server: a request of hundreds can take long).
BATCH = 100
#: The area's items the rules read besides its shape (`ACTIVE`, `AREA_USE` in docs/arcgis-setup.md's example).
RULE_ROLES = ("active", "use")


@dataclass(frozen=True)
class AreaChange:
    """
    An area whose change may change what the records' rules give: its rings
    now (WGS 84; None: read from the layer by `oid`) and before (a shape
    changed and known; None otherwise).
    """
    name: str
    oid: Optional[int]
    rings: Optional[list] = None
    before: Optional[list] = None

    def undone(self) -> "AreaChange":
        """The same change undone (取り込みの取り消し): the shape before is the shape now."""
        if self.before is None:
            return self
        return AreaChange(self.name, self.oid, self.before, self.rings)


@dataclass
class RerunResult:
    """What `rerun` did over the stores: records found and updated, what failed (the first reasons)."""
    found: int = 0
    done: int = 0
    failed: int = 0
    reasons: list[str] = field(default_factory=list)
    #: The stores (labels) that could not be asked at all, with why.
    problems: list[str] = field(default_factory=list)
    cancelled: bool = False

    def text(self) -> str:
        """「観測記録 12 件の属性ルールを動かした」, with what failed ("" when there was nothing to do)."""
        parts = []
        if self.done or self.failed:
            parts.append(f"観測記録 {self.done:,} 件の属性ルールを動かした")
        if self.failed:
            parts.append(f"失敗 {self.failed:,} 件（" + "、".join(self.reasons[:2]) + "）")
        if self.cancelled:
            parts.append("途中で止めた")
        parts += self.problems[:2]
        return "。".join(parts)


@dataclass
class Found:
    """The records of one store to update: object id → the record's own id (sent back as it is)."""
    store: Any
    records: dict[int, Any] = field(default_factory=dict)
    oid_field: str = "OBJECTID"
    id_field: str = ""


def rule_stores(stores: Iterable[Any]) -> list:
    """The observation stores whose records' rules are run again (`rerunRulesOnAreaChange`), each layer once."""
    out, seen = [], set()
    for s in stores or []:
        if getattr(s, "rerun_rules", False) and s.url.lower() not in seen:
            seen.add(s.url.lower())
            out.append(s)
    return out


def has_shape(rings: Optional[list]) -> bool:
    return bool(rings) and any(isinstance(r, list) and len(r) >= 3 for r in rings)


def changed(before: Any, after: Any, shape_changed: bool) -> Optional[AreaChange]:
    """
    One area saved (an OrgArea before as read, None for a new one, and after):
    the change the records' rules may see, None when there is none.
    """
    if after is None or after.oid is None:
        return None
    if before is None:
        return AreaChange(after.name, after.oid, after.rings if has_shape(after.rings) else None)
    if shape_changed:
        return AreaChange(after.name, after.oid, after.rings if has_shape(after.rings) else None,
                          before.rings if has_shape(before.rings) else None)
    if any(getattr(before, r) != getattr(after, r) for r in RULE_ROLES):
        rings = after.rings if has_shape(after.rings) else before.rings if has_shape(before.rings) else None
        return AreaChange(after.name, after.oid, rings)
    return None


def bulk_changes(result: Any) -> list[AreaChange]:
    """The areas of a 一括編集 (or its undo) whose 有効 or 用途 changed."""
    out = []
    for line in getattr(result, "saved", []) or []:
        if any(r in RULE_ROLES for r in line.roles) and line.after.oid is not None:
            rings = line.after.rings if has_shape(line.after.rings) else None
            out.append(AreaChange(line.after.name, line.after.oid, rings))
    return out


def polygon_query(rings: list) -> dict[str, str]:
    """The query's parameters for the features meeting the rings (WGS 84)."""
    geometry = {"rings": esri_rings(rings), "spatialReference": {"wkid": 4326}}
    return {"geometry": json.dumps(geometry), "geometryType": "esriGeometryPolygon", "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects"}


def _value(attributes: dict, name: str) -> Any:
    if name in attributes:
        return attributes[name]
    upper = name.upper()
    return next((v for k, v in attributes.items() if k.upper() == upper), None)


def find_records(client: EsriClient, store: Any, changes: Sequence[AreaChange], token: Optional[str] = None,
                 cancelled: Callable[[], bool] = lambda: False) -> Found:
    """
    The records of a store the changes may give other values: inside an
    area's shape now or before, or whose `NAMED_AREA_OBJECTID` is the area;
    not those marked deleted. The changes' shapes are known (`with_shapes`).
    """
    info = client.layer(store.url, token)
    types, oid = info.field_types, info.object_id_field
    f = store.fields
    id_field = f.get("id", "")
    found = Found(store, oid_field=oid, id_field=id_field if id_field in types else "")
    deleted = f.get("deleted")
    base = f"{deleted} IS NULL" if deleted and deleted in types else "1=1"
    out_fields = ",".join(dict.fromkeys(n for n in (oid, found.id_field) if n))
    place = f.get("namedAreaObjectId")

    def take(rows: list) -> None:
        for r in rows:
            a = r.get("attributes") or {}
            o = _value(a, oid)
            if is_number(o):
                found.records[int(o)] = _value(a, found.id_field) if found.id_field else None

    for c in changes:
        for rings in (c.rings, c.before):
            if cancelled():
                return found
            if has_shape(rings):
                take(client.query_all(store.url, base, token, out_fields=out_fields, geometry=False, extra=polygon_query(rings)))
        if c.oid is not None and place and place in types and not cancelled():
            where = f"{place} = {int(c.oid)}" if base == "1=1" else f"({base}) AND {place} = {int(c.oid)}"
            take(client.query_all(store.url, where, token, out_fields=out_fields, geometry=False))
    return found


def with_shapes(changes: Sequence[AreaChange], read: Callable[[list[int]], dict[int, list]]) -> list[AreaChange]:
    """The changes whose shape now is not known given it (`read`: rings by object id, from the place layer)."""
    missing = [c.oid for c in changes if c.rings is None and c.oid is not None]
    if not missing:
        return list(changes)
    shapes = read(missing)
    return [AreaChange(c.name, c.oid, shapes.get(c.oid), c.before) if c.rings is None and c.oid is not None else c
            for c in changes]


def rerun(client: EsriClient, found: Found, token: Optional[str] = None, cancelled: Callable[[], bool] = lambda: False,
          progress: Callable[[int, int], None] = lambda _done, _all: None, result: Optional[RerunResult] = None) -> RerunResult:
    """
    The records updated as they are (their object id and own id), BATCH to a
    request, without the tracking fields: the server runs their rules.
    """
    result = result if result is not None else RerunResult()
    items = sorted(found.records.items())
    result.found += len(items)
    total, done, failed = len(items), 0, 0
    for k in range(0, total, BATCH):
        if cancelled():
            result.cancelled = True
            break
        chunk = items[k:k + BATCH]
        updates = [{"attributes": {found.oid_field: o, **({found.id_field: v} if found.id_field else {})}} for o, v in chunk]
        try:
            answer = client.apply_edits(found.store.url, updates=updates, token=token, stamp=False)
        except EsriError as error:
            failed += len(chunk)
            if str(error) not in result.reasons:
                result.reasons.append(str(error))
            continue
        for r in answer.update_results:
            if r.get("success"):
                done += 1
            else:
                failed += 1
                reason = (r.get("error") or {}).get("description") or "更新不可"
                if reason not in result.reasons:
                    result.reasons.append(reason)
        progress(min(k + BATCH, total), total)
    result.done += done
    result.failed += failed
    audit.record("edit", "area-rules", getattr(found.store, "label", ""), count=done,
                 detail={"found": total, "failed": failed}, result="ok" if not failed and not result.cancelled else "partial")
    return result


def find_all(client: EsriClient, stores: Sequence[Any], changes: Sequence[AreaChange], read_shapes: Callable[[list[int]], dict[int, list]],
            token: Optional[str] = None, cancelled: Callable[[], bool] = lambda: False) -> tuple[list[Found], RerunResult]:
    """
    The records of every store to update (nothing sent yet), and what could
    not be asked (in the result): the first half of `rerun`, asked before when many.
    """
    result = RerunResult()
    if not stores or not changes:
        return [], result
    try:
        changes = with_shapes(changes, read_shapes)
    except EsriError as error:
        result.problems.append(f"地域の形は読み込み不可: {error}")
    out = []
    for s in stores:
        try:
            out.append(find_records(client, s, changes, token, cancelled))
        except EsriError as error:
            result.problems.append(f"{s.label}は読み込み不可: {error}")
    return out, result


__all__ = ["ASK_OVER", "BATCH", "RULE_ROLES", "AreaChange", "Found", "RerunResult", "bulk_changes", "changed", "find_records",
           "has_shape", "polygon_query", "rerun", "find_all", "rule_stores", "with_shapes"]
