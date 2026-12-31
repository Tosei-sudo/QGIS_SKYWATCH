"""
The records 「記録の付け直し」 looks for (docs/features/data-management.md 「記録の付け直し」): what the page asks (`Conditions`: kinds of conditions, all of
which hold; the values of one, any of which does), asked of each 保存先 (`Finder`), and the 対象物 found, each with the record to show.

The server narrows them down; what it cannot say exactly (a class called by a former name, a place inside a polygon, a time in a column of
dates) is looked at again here. More than MOST are counted only: the person adds a condition.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

from ..dashboard_text import text_of
from ..esri import EsriError, contains, quote
from ..named_areas import area_of, area_sort_key, read_shapes, settings_for
from ..obs.api import (
    IN_CHUNK, ClassIndex, NamedArea, Observation, envelope, kind_condition, plain_kind, rings_box, time_condition, time_key, within, path_of, written_condition,
)
from ..shapes import esri_rings
from ..together import read_together
from ..util import is_number
from .. import errors
from .lists import added
from .plans import Here, PlanError
from .records import Records

#: The most records shown (and given another class) at once: measured on the stand-in, docs/features/data-management.md.
MOST = 20_000
#: The types of a column of numbers.
NUMBER = re.compile(r"Integer|Double|Single")
#: The most values of a condition; the areas at once; a polygon's corners sent to the server (its box, of one with more).
VALUES, AREAS, CORNERS = 1000, 50, 3000
#: The 対象物 whose records are asked for one by one (of more, all that the conditions find are read); the records asked for at a time by their IDs.
ONE_BY_ONE, BY_ID = 1000, 500

#: The conditions by a value as it is written, with the attribute's role, and what the page calls it.
WRITTEN = {"satellites": ("satellite", "衛星"), "observers": ("recordedBy", "記録者"), "confidences": ("confidence", "確度")}
#: What is read of a record to show its 対象物.
SHOWN = ("imageId", "imageName", "imageTime", "objectName", "kind", "classId", "memberId", "activity", "present", "unseen", "length", "pixelX", "pixelY", "imageFile",
         "created")
#: What is read more of a record shown by itself (`present`: 在不在 is read with it).
SHOWN_ALONE = ("recordedBy", "namedAreaObjectId")
#: What `_holds` looks at.
LOOKED = ("imageTime", "created", "kind", "classId", "activity", "present", "unseen")


@dataclass(frozen=True)
class Conditions:
    """What is looked for: a condition not used is None (the page's `where`)."""
    classes: Optional[tuple[str, ...]] = None
    below: bool = False
    activities: Optional[tuple[str, ...]] = None
    start: Optional[int] = None
    end: Optional[int] = None
    areas: Optional[tuple[int, ...]] = None
    shortest: Optional[float] = None
    longest: Optional[float] = None
    satellites: Optional[tuple[str, ...]] = None
    observers: Optional[tuple[str, ...]] = None
    confidences: Optional[tuple[str, ...]] = None
    words: tuple[str, ...] = ()
    #: These records (those of a table on another page: a result of SQL).
    records: Optional[tuple[str, ...]] = None

    @classmethod
    def of(cls, where: Any) -> "Conditions":
        """PlanError: nothing is asked, or it cannot be."""
        where = where if isinstance(where, Mapping) else {}

        def values(name: str, most: int = VALUES) -> Optional[tuple[str, ...]]:
            said = where.get(name)
            if not isinstance(said, (list, tuple)) or not said:
                return None
            if len(said) > most:
                raise PlanError(f"1 つの条件に選べるのは {most:,} 個まで")
            return tuple(dict.fromkeys(text_of(v)[:1000] for v in said))

        def number(value: Any) -> Optional[float]:
            return value if is_number(value) else None

        areas = values("areas")
        if areas and len(areas) > AREAS:
            raise PlanError(f"地域は {AREAS} か所まで選択可")
        length = where.get("length") if isinstance(where.get("length"), Mapping) else {}
        start, end = number(where.get("from")), number(where.get("to"))
        out = cls(values("classes"), where.get("below") is True, values("activities"), int(start) if start is not None else None, int(end) if end is not None else None,
                  tuple(int(a) for a in areas if a.isdigit()) if areas else None, number(length.get("min")), number(length.get("max")),
                  *(values(name) for name in WRITTEN), tuple(text_of(where.get("text"))[:200].split()), values("records", MOST))
        if out == cls(below=out.below):
            raise PlanError("条件を 1 つ以上選択")
        return out


@dataclass
class _Ask:
    """One question to a 保存先: a where, and the areas it is about, any of which (None: anywhere); the polygon of one is asked as `extra`."""
    where: str
    extra: Optional[dict[str, str]] = None
    areas: Optional[Sequence[NamedArea]] = None


class Finder:
    """The conditions with the classification as it is, asked of the 保存先 (`seen`: only of the records that saw it, neither 消失 nor 不可)."""

    def __init__(self, here: Here, conditions: Conditions, seen: bool = False):
        self.here, self.conditions, self.seen = here, conditions, seen
        self.index = ClassIndex(here.taxa, here.former)
        c = conditions
        #: The classes looked for, and those below where they are asked too.
        self.tops = [self.index.by_id[i] for i in c.classes or () if i in self.index.by_id]
        if len(self.tops) != len(c.classes or ()):
            raise PlanError("条件の分類が分類体系にない（ほかの人が変更した可能性。「更新」で取得し直す）")
        self.kinds = set(self.tops) if not c.below else {k for k in self.index.by_kind for top in self.tops if within(k, path_of(top))}
        self.areas = self._areas(c.areas) if c.areas is not None else None
        #: What the records found say by role, as it is written.
        self.said: dict[str, dict[str, Any]] = {}

    def _areas(self, oids: Sequence[int]) -> list[NamedArea]:
        settings = settings_for(self.here.config)
        if settings is None:
            raise PlanError("地域は使用不可（設定ファイルに地名のレイヤーなし）")
        client = self.here.managed.changes.client
        shapes = read_shapes(client, settings.areas, oids, oid_field=client.layer(settings.areas.url).object_id_field)
        if len(shapes) != len(set(oids)):
            raise PlanError("条件の地域がない（ほかの人が変更した可能性。「更新」で取得し直す）")
        return [NamedArea("", rings, box=rings_box(rings)) for rings in shapes.values()]

    # ---- asked of the server ----

    def _wheres(self, records: Records) -> list[str]:
        f, types, c = records.config.fields, records.client.layer(records.config.url).field_types, self.conditions
        out = []

        def need(role: str, what: str) -> str:
            if f[role] not in types:
                raise PlanError(f"「{what}」の条件は使用不可（{records.config.label}に {f[role]} の項目なし）")
            return f[role]

        if c.classes is not None:
            former = [p.before for pairs in self.here.former.changes for p in pairs if plain_kind(self.index.kind(p.before, "")) in self.kinds]
            ids = [i for k, i in self.index.by_kind.items() if k in self.kinds]
            ids = [*ids, *self.here.former.became(ids, self.index.by_id)] if f["classId"] in types else []
            out.append(f"({' OR '.join([kind_condition(f, [*self.tops, *former], ids)] if c.below else self._exactly(f, [*self.tops, *former], ids))})")
        if c.activities is not None:
            words = list(c.activities)
            for pairs in reversed(self.here.former.words):
                words += [p.before for p in pairs if p.after in words]
            out.append(written_condition(need("activity", "活動"), words))
        for name, (role, what) in WRITTEN.items():
            said = getattr(c, name)
            if said is not None:
                out.append(written_condition(need(role, what), said))
        for op, metres in ((">=", c.shortest), ("<=", c.longest)):
            if metres is not None:
                out.append(f"{need('length', '長さ')} {op} {metres:g}")
        if c.start is not None or c.end is not None:
            out.append(self._period(f, types))
        for word in c.words:
            out.append("(" + " OR ".join(contains(f[r], word, any_case=True) for r in ("objectName", "note") if f[r] in types) + ")")
        if self.seen:  # (`_holds` looks again.)
            out += [f"({f['present']} IS NULL OR {f['present']} <> 0)"] if NUMBER.search(types.get(f["present"], "")) else []
            out += [written_condition(f["unseen"], [""])] if f["unseen"] in types else []
        return out

    @staticmethod
    def _exactly(f: Mapping[str, str], kinds: Sequence[str], ids: Sequence[str]) -> list[str]:
        return [written_condition(f["kind"], kinds), *([written_condition(f["classId"], ids)] if ids else [])]

    def _period(self, f: Mapping[str, str], types: Mapping[str, str]) -> str:
        """(As RecordQuery's: a record of no 撮像日時 by when it was made. A column of dates is asked for the whole day; `_holds` looks again.)"""
        def within_(name: str) -> str:
            day = types.get(name) in ("esriFieldTypeString", "esriFieldTypeDateOnly")
            said = ((">=", self.conditions.start), ("<=" if day else "<", self.conditions.end))
            return " AND ".join(time_condition(name, types.get(name), op, t) for op, t in said if t is not None)

        image, created = f["imageTime"], f["created"]
        return f"(({within_(image)}) OR ({image} IS NULL AND {within_(created)}))"

    def _asks(self, records: Records, things: Optional[Sequence[str]] = None) -> list[_Ask]:
        f = records.config.fields
        ands, these = self._wheres(records), self.conditions.records
        if things is None and f["deleted"] in records.client.layer(records.config.url).field_types:
            ands.append(f"{f['deleted']} IS NULL")
        if these is not None:
            return [_Ask(" AND ".join([*ands, some]), None, self.areas) for some in _some(f["id"], these, BY_ID)]
        one_by_one = things is not None and len(things) <= ONE_BY_ONE
        wheres = [" AND ".join([*ands, some]) for some in _some(f["objectId"], things, IN_CHUNK)] if one_by_one else [" AND ".join(ands)]
        return [_Ask(where, _shape(area), [area]) for where in wheres for area in self.areas] if self.areas is not None else [_Ask(where) for where in wheres]

    # ---- looked at here ----

    def _holds(self, o: Observation, areas: Optional[Sequence[NamedArea]]) -> bool:
        c, t = self.conditions, time_key(o)
        kind = plain_kind(self.index.kind(o.kind, o.class_id))
        return ((c.classes is None or kind in self.kinds) and (c.activities is None or self.index.activity(o.activity, kind) in c.activities)
                and (c.start is None or t >= c.start) and (c.end is None or t < c.end) and (areas is None or any(a.contains(o.lon, o.lat) for a in areas))
                and (not self.seen or (o.present and not o.unseen)))

    def found(self, more: Sequence[str] = ()) -> tuple[int, Optional[list[Observation]]]:
        """How many records there are that are not deleted, and they (None: more than MOST). `more`: read of them too, besides SHOWN."""
        asks = [(records, ask) for records in self.here.managed.records for ask in self._asks(records)]
        if self.conditions.records is None:
            total = sum(read_together(*[lambda r=r, a=a: r.store.how_many(a.where, a.extra) for r, a in asks]))
            if total > MOST:
                return total, None
        found = self._read(asks, (*SHOWN, *more))
        return len(found), list(found.values())

    def ids(self, things: Sequence[str]) -> set[str]:
        """The records of some 対象物 that are looked for, those deleted too."""
        return set(self._read([(records, ask) for records in self.here.managed.records for ask in self._asks(records, things)], LOOKED))

    def _read(self, asks: Sequence[tuple[Records, _Ask]], roles: Sequence[str]) -> dict[str, Observation]:
        answers = read_together(*[lambda r=r, a=a: r.store.glance(a.where, roles, a.extra, self.said) for r, a in asks])
        return {o.id: o for (_records, ask), rows in zip(asks, answers) for o in rows if self._holds(o, ask.areas)}


def _some(name: str, values: Sequence[str], at_once: int) -> list[str]:
    """The wheres of the values of a list, some at a time."""
    return [f"{name} IN ({','.join(quote(v) for v in values[n:n + at_once])})" for n in range(0, len(values), at_once)]


def _shape(area: NamedArea) -> dict[str, str]:
    if sum(len(r) for r in area.rings) > CORNERS:
        return envelope(area.box)
    return {"geometry": json.dumps({"rings": esri_rings(area.rings), "spatialReference": {"wkid": 4326}}), "geometryType": "esriGeometryPolygon", "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects"}


# ---- what is found, for the page --------------------------------------------------------------------------------

def _picture(o: Observation) -> dict[str, Any]:
    return {"id": o.id, "imageId": o.image_id, "imageName": o.image_name, "imageFile": o.image_file, "pixelX": o.pixel_x, "pixelY": o.pixel_y,
            "lon": o.lon, "lat": o.lat, "time": time_key(o)}


def things_of(found: Iterable[Observation], index: ClassIndex, who: Any) -> list[dict[str, Any]]:
    """The 対象物 of the records found, the last seen first (`who`: whether a record is a registered individual's)."""
    by: dict[str, list[Observation]] = {}
    for o in found:
        by.setdefault(o.object_id, []).append(o)
    out = []
    for i, rows in by.items():
        rows.sort(key=lambda o: (time_key(o), o.created_at, o.id), reverse=True)
        last, seen = rows[0], next((o for o in rows if o.present and not o.unseen), None)
        kind = plain_kind(index.kind(last.kind, last.class_id))
        out.append({"id": i, "name": last.object_name, "kind": kind, "classId": index.class_id(kind), "member": any(who(o) for o in rows),
                    "length": next((o.length for o in rows if o.length is not None), None), "rows": len(rows), "last": time_key(last),
                    "record": _picture(seen) if seen is not None else None})
    return sorted(out, key=lambda t: (-t["last"], t["id"]))


def records_of(found: Iterable[Observation], index: ClassIndex, who: Any, places: Mapping[str, str]) -> list[dict[str, Any]]:
    """The records found one by one, the last taken first (`places`: the 地名 each is in)."""
    out = []
    for o in found:
        kind = plain_kind(index.kind(o.kind, o.class_id))
        out.append({"id": o.id, "name": o.object_name, "kind": kind, "classId": index.class_id(kind), "member": who(o), "length": o.length,
                    "activity": index.activity(o.activity, kind), "area": places.get(o.id, ""), "observer": o.recorded_by, "last": time_key(o), "record": _picture(o)})
    return sorted(out, key=lambda r: (-r["last"], r["id"]))


# ---- what there is to choose from ---------------------------------------------------------------------------------

def choices(here: Here) -> dict[str, Any]:
    """The areas, and the values the records say of WRITTEN with how many do; `why` some could not be read."""
    out: dict[str, Any] = {"most": MOST}
    whys = []
    for name, (role, _what) in WRITTEN.items():
        counts, why = added(here.managed, lambda records, role=role: ((v, (n, t)) for (v,), n, t in records.added_up((role,))))
        out[name] = [{"name": v, "rows": n} for v, (n, _t) in sorted(counts.items(), key=lambda x: (not x[0], -x[1][0], x[0]))]
        whys.append(why)
    out["areas"], why = _named(here)
    out["why"] = "。".join(dict.fromkeys(w for w in (*whys, why) if w))
    return out


def _named(here: Here) -> tuple[list[dict[str, str]], str]:
    settings = settings_for(here.config)
    if settings is None:
        return [], ""
    client, source = here.managed.changes.client, settings.areas
    try:
        oid = client.layer(source.url).object_id_field
        areas = [area_of(r.get("attributes") or {}, source.fields, oid) for r in client.query_all(source.url, source.where or "1=1", geometry=False)]
    except EsriError as error:
        return [], f"地域の取得に失敗: {errors.detailed(error)}"
    return [{"id": str(a.oid), "name": a.name or a.id, "kind": a.kind} for a in sorted(areas, key=area_sort_key)
            if a.active and a.oid is not None and (a.name or a.id)], ""


__all__ = ["Conditions", "Finder", "MOST", "ONE_BY_ONE", "SHOWN_ALONE", "choices", "records_of", "things_of"]
