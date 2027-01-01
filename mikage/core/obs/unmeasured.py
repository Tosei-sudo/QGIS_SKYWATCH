"""
The records without a width, for 「外形の入力」 (tsudo 2027-01-01 「観測記録が、1または2点の時、3点に加工するツール」; core/dash_inputs/outline.py):
those made by one point (the place only) or two (length and heading too), to be measured by a third.

Asked of the layer as much as it can say (`Unmeasured.where`), some at a time in the order they are worked through (the
last image first, an image's records together), and looked at again here (`matches`). Left out: what is not on the image
(消失・不在・不可), several things in one record (数量), a record of no image, and those deleted.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping, Optional, Sequence

from ..esri import quote
from .model import Observation
from .scope import IN_CHUNK, RecordQuery, written_condition

#: What is read of a record to work on it (and what `matches` looks at).
ROLES = ("imageId", "imageName", "imageTime", "satellite", "objectName", "kind", "classId", "activity", "confidence", "present", "unseen", "quantity", "length",
         "width", "heading", "pixelX", "pixelY", "imageFile", "recordedBy", "created", "updated", "updatedBy", "deleted",
         "securityLevel", "securityCategory")
#: What is read of the other records of the same 対象物 (`measured_before`).
SHAPE_ROLES = ("imageId", "imageName", "imageTime", "kind", "present", "unseen", "length", "width", "heading", "pixelX", "pixelY", "imageFile", "created", "deleted",
               "securityLevel", "securityCategory")
#: The types of a column of numbers.
NUMBERS = ("Integer", "Double", "Single")


def points_of(o: Observation) -> int:
    """How many points a record was made by: 1 (its place), 2 (length and heading) or 3 (width too)."""
    if o.length is None or o.heading is None or not o.length > 0:
        return 1
    return 2 if o.width is None else 3


@dataclass(frozen=True)
class Unmeasured:
    """Which of them (`query`: the classes, the period, the 記録者)."""
    query: RecordQuery = RecordQuery(living=True)
    #: Those of one point, those of two.
    one: bool = True
    two: bool = True
    #: 衛星名 as written ('' none); empty: any.
    satellites: tuple = ()
    #: Left out: these records (put off), and those of these images (not readable here).
    records_out: tuple = ()
    images_out: tuple = ()

    def where(self, fields: Mapping[str, str], types: Mapping[str, Any], off: bool = False) -> str:
        """The layer's where (`off`: of the records put off instead). An attribute the layer lacks is left out (`matches` looks at it)."""
        f = fields
        ands = [w for w in self.query.wheres(dict(f), dict(types)) if w != "1=1"]
        ands += [f"{f['width']} IS NULL", f"{f['imageId']} IS NOT NULL"]
        if self.one != self.two:
            ands.append(f"({f['length']} IS NULL OR {f['heading']} IS NULL)" if self.one else f"{f['length']} IS NOT NULL AND {f['heading']} IS NOT NULL")
        if any(n in str(types.get(f["present"], "")) for n in NUMBERS):
            ands.append(f"({f['present']} IS NULL OR {f['present']} <> 0)")
        if f["unseen"] in types:
            ands.append(written_condition(f["unseen"], [""]))
        if f["quantity"] in types:
            ands.append(f"({f['quantity']} IS NULL OR {f['quantity']} <= 1)")
        if self.satellites and f["satellite"] in types:
            ands.append(written_condition(f["satellite"], self.satellites))
        ands += _none_of(f["imageId"], self.images_out)
        if off:
            ands.append("(" + " OR ".join(_some_of(f["id"], self.records_out)) + ")" if self.records_out else "1=0")
        else:
            ands += _none_of(f["id"], self.records_out)
        return " AND ".join(ands)

    def matches(self, o: Observation) -> bool:
        return (self.query.matches(o) and bool(o.image_id) and o.present and not o.unseen and (o.quantity or 1) <= 1
                and points_of(o) in ((1,) if self.one else ()) + ((2,) if self.two else ()) and o.width is None
                and (not self.satellites or (o.satellite or "") in self.satellites)
                and o.id not in self.records_out and o.image_id not in self.images_out)


def _some_of(field: str, values: Sequence[str]) -> list[str]:
    return [f"{field} IN ({','.join(quote(v) for v in values[i:i + IN_CHUNK])})" for i in range(0, len(values), IN_CHUNK)]


def _none_of(field: str, values: Sequence[str]) -> list[str]:
    return [f"{field} NOT IN ({','.join(quote(v) for v in values[i:i + IN_CHUNK])})" for i in range(0, len(values), IN_CHUNK)]


def in_order(records: Iterable[Observation]) -> list[Observation]:
    """As they are worked through: the last image first, an image's together, those of a row of the image from the west."""
    return sorted(records, key=lambda o: (-(o.image_time or 0), o.image_id, -round(o.lat, 3), o.lon, o.id))


def find_unmeasured(store: Any, asked: Unmeasured, most: int, extra: Optional[dict[str, str]] = None) -> tuple[list[Observation], int, int]:
    """
    (The first `most` records, how many there are, how many of them are put off.) `store`: an EsriObservationStore (`extra`: the
    query's own, an area), or a list of records (a store on this computer: read whole already).
    """
    if isinstance(store, (list, tuple)):
        found = in_order(o for o in store if asked.matches(o))
        whole = replace(asked, records_out=())
        return found[:most], len(found), sum(1 for o in store if whole.matches(o)) - len(found)
    fields, types = store.config.fields, store.client.layer(store.config.url).field_types
    if fields["width"] not in types:
        return [], 0, 0
    where = asked.where(fields, types)
    total = store.how_many(where, extra)
    off = store.how_many(asked.where(fields, types, off=True), extra) if asked.records_out else 0
    order = ",".join([*([f"{fields['imageTime']} DESC"] if fields["imageTime"] in types else []), fields["imageId"]])
    rows = store.glance(where, ROLES, extra, most=most, order=order) if total else []
    return in_order(o for o in rows if asked.matches(o)), total, off


def count_by(store: Any, asked: Unmeasured, role: str) -> dict[str, int]:
    """{what they say by `role` ('' nothing): how many do}, the server adding them up (an attribute the layer lacks: {})."""
    if isinstance(store, (list, tuple)):
        name = {"kind": "kind", "satellite": "satellite", "recordedBy": "recorded_by"}[role]
        return dict(Counter((getattr(o, name) or "").strip() for o in store if asked.matches(o)))
    f, types = store.config.fields, store.client.layer(store.config.url).field_types
    if f[role] not in types or f["width"] not in types:
        return {}
    whole = " AND ".join(f"({p})" for p in (store.config.where, asked.where(f, types)) if p)
    answer = store.client.ask(store.config.url + "/query", {
        "where": whole, "groupByFieldsForStatistics": f[role], "orderByFields": f[role],
        "outStatistics": json.dumps([{"statisticType": "count", "onStatisticField": f["id"], "outStatisticFieldName": "ROW_SUM"}])})
    out: dict[str, int] = {}
    for x in answer.get("features") or []:
        a = {k.upper(): v for k, v in (x.get("attributes") or {}).items()}
        said = str(a.get(f[role].upper()) or "").strip()
        out[said] = out.get(said, 0) + int(a.get("ROW_SUM") or 0)
    return out


def measured_before(store: Any, records: Sequence[Observation]) -> dict[str, Observation]:
    """{record id: the record of the same 対象物 measured by three points, on the image nearest in time}, those that have one."""
    things = list(dict.fromkeys(o.object_id for o in records if o.object_id))
    if not things:
        return {}
    if isinstance(store, (list, tuple)):
        wanted = set(things)
        found = [o for o in store if o.object_id in wanted]
    else:
        f, types = store.config.fields, store.client.layer(store.config.url).field_types
        if any(f[r] not in types for r in ("width", "length", "heading")):
            return {}
        whole = " AND ".join([*(f"{f[r]} IS NOT NULL" for r in ("width", "length", "heading")), *([f"{f['deleted']} IS NULL"] if f["deleted"] in types else [])])
        found = [o for some in _some_of(f["objectId"], things) for o in store.glance(f"{some} AND {whole}", SHAPE_ROLES)]
    by_thing: dict[str, list[Observation]] = {}
    for o in found:
        if o.deleted_at is None and o.present and not o.unseen and points_of(o) == 3 and o.width > 0:
            by_thing.setdefault(o.object_id, []).append(o)
    out = {}
    for o in records:
        others = [x for x in by_thing.get(o.object_id, ()) if x.id != o.id]
        if others:
            out[o.id] = min(others, key=lambda x: (abs((x.image_time or 0) - (o.image_time or 0)), x.id))
    return out


__all__ = ["ROLES", "Unmeasured", "count_by", "find_unmeasured", "in_order", "measured_before", "points_of"]
