"""
What the page 「削除データの復元」 asks (docs/features/data-management.md 「削除データの復元」, tsudo 2026-12-31: 「ソフトデリートだけ復元できればいい」): the
観測記録 and the areas (不可範囲・誤検出) that were deleted but kept (their 削除日時 set), everyone's, one line for each time 「削除」 was pressed;
and some of them brought back. What is deleted for good is not here: nothing of it is left.

A row brought back is written only its 削除日時 (none), 修正日時, 更新者 and 確認の状態: what a merge changed of it since stays.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional, Sequence

from .. import audit, errors
from ..dashboard_text import text_of
from ..edit_stamp import tracked_fields
from ..esri import EsriClient, EsriError, fit_value, quote
from ..obs.api import AI_REJECTED, IN_CHUNK, ClassIndex, plain_kind, reviews, time_condition
from ..together import read_together
from ..util import is_number, ms_of
from .check_desk import CheckError
from .plans import Here
from .records import CHUNK, Managed

#: The most rows listed, and shown or brought back at once; the names the audit log says.
MOST, AT_ONCE, NAMED = 20_000, 5000, 3
#: A 不可範囲 takes its 不可 records with it: they are deleted right after it (ms).
WITH_AREA_MS = 60_000
#: Who wrote a row last is who deleted it, unless it was written again this much later (ms): a merge's.
SAME_WRITE_MS = 300_000

RECORD, UNSEEN, WRONG = "record", "unseen", "wrong"
#: What is read of a deleted row, by role (each table: those it has).
ROLES = ("id", "imageId", "imageName", "imageTime", "objectId", "objectName", "kind", "classId", "activity", "note", "recordedBy", "created", "deleted", "unseen",
         "reviewState", "aiSource")


@dataclass(frozen=True)
class Gone:
    """A deleted row: of the 観測記録 (RECORD), or an area (UNSEEN 不可範囲, WRONG 誤検出)."""
    type: str
    id: str
    oid: int
    #: 削除日時, and who deleted it (a user name; "": not known).
    at: int
    by: str
    said: Mapping[str, Any]

    def text(self, role: str) -> str:
        return text_of(self.said.get(role)).strip()

    def time(self, role: str) -> Optional[int]:
        return ms_of(self.said.get(role))


class Table:
    """A layer whose deleted rows are kept."""

    def __init__(self, client: EsriClient, url: str, fields: Mapping[str, str], where: str, areas: bool):
        self.client, self.url, self.fields, self.only, self.areas = client, url, fields, where, areas
        info = client.layer(url)
        self.types, self.oid = info.field_types, info.object_id_field

    def has(self, role: str) -> bool:
        return self.fields.get(role, "") in self.types

    def _where(self, *more: str) -> str:
        return " AND ".join(f"({p})" for p in (self.only, *more) if p)

    def _period(self, start: Optional[int]) -> str:
        """(A column of days is asked for the whole day; `gone` looks again.)"""
        name = self.fields["deleted"]
        return f"{name} IS NOT NULL" if start is None else time_condition(name, self.types.get(name), ">=", start)

    def how_many(self, start: Optional[int]) -> int:
        return self.client.count(self.url, self._where(self._period(start)))

    def gone(self, start: Optional[int]) -> list[Gone]:
        """Those deleted since `start`."""
        return [g for g in self._read(self._where(self._period(start))) if start is None or g.at >= start]

    def of(self, ids: Sequence[str]) -> list[Gone]:
        """The rows of some IDs that are deleted now."""
        name = self.fields["id"]
        parts = [ids[n:n + IN_CHUNK] for n in range(0, len(ids), IN_CHUNK)]
        return [g for rows in read_together(*[lambda p=p: self._read(self._where(f"{name} IN ({','.join(quote(i) for i in p)})")) for p in parts]) for g in rows]

    def _read(self, where: str) -> list[Gone]:
        f, stamps = self.fields, {role: name for role, (name, _kind) in tracked_fields(self.types).items()}
        have = [r for r in ROLES if self.has(r)]
        names = dict.fromkeys([self.oid, *(f[r] for r in have), *(stamps[r] for r in ("updatedAt", "updatedBy") if r in stamps)])
        out = []
        for row in self.client.query_all(self.url, where, out_fields=",".join(names), geometry=False):
            a = row.get("attributes") or {}
            at, oid = ms_of(a.get(f["deleted"])), a.get(self.oid)
            said = {r: a.get(f[r]) for r in have}
            type_ = RECORD if not self.areas else UNSEEN if text_of(said.get("unseen")).strip() else WRONG if text_of(said.get("aiSource")).strip() == AI_REJECTED else ""
            if at is None or not type_ or not is_number(oid) or not text_of(said.get("id")):
                continue
            written = ms_of(a.get(stamps.get("updatedAt", "")))
            by = text_of(a.get(stamps.get("updatedBy", ""))).strip() if written is not None and abs(written - at) <= SAME_WRITE_MS else ""
            out.append(Gone(type_, text_of(said["id"]), int(oid), at, by, said))
        return out

    def made_since(self, things: Sequence[str], since: int) -> dict[tuple[str, str], int]:
        """{(対象物, image): when the last of its records there now was made}, of those made since a time."""
        f = self.fields
        when = time_condition(f["created"], self.types.get(f["created"]), ">=", since) if self.has("created") else ""
        parts = [things[n:n + IN_CHUNK] for n in range(0, len(things), IN_CHUNK)]
        wheres = [self._where(f"{f['objectId']} IN ({','.join(quote(t) for t in p)})", f"{f['deleted']} IS NULL", when) for p in parts]
        fields = ",".join(f[r] for r in ("objectId", "imageId", "created") if self.has(r))
        out: dict[tuple[str, str], int] = {}
        for rows in read_together(*[lambda w=w: self.client.query_all(self.url, w, out_fields=fields, geometry=False) for w in wheres]):
            for a in (r.get("attributes") or {} for r in rows):
                key = text_of(a.get(f["objectId"])), text_of(a.get(f["imageId"]))
                out[key] = max(out.get(key, 0), ms_of(a.get(f["created"])) or 0)
        return out

    def bring_back(self, rows: Sequence[Gone], who: str, now: int) -> dict[str, str]:
        """Not deleted any more: {the ID of one the server refused: why}."""
        f, types = self.fields, self.types
        set_ = {"deleted": None, "updated": now, "updatedBy": who}
        updates = []
        for g in rows:
            # One 確認待ち or 差し戻し is 作業中 again, as when it is brought back in QGIS (core/obs/review_flow.py).
            state = {"reviewState": reviews.WORKING} if not self.areas and g.text("reviewState") in (reviews.WAITING, reviews.RETURNED) else {}
            updates.append({"attributes": {self.oid: g.oid, **{f[r]: fit_value(v, types[f[r]]) for r, v in {**set_, **state}.items() if self.has(r)}}})
        results = self.client.apply_edits(self.url, updates=updates).update_results
        return {g.id: text_of((r.get("error") or {}).get("description")) or "サーバーが受け付けない" for g, r in zip(rows, results) if not r.get("success")}


@dataclass
class Tables:
    """The layers of the 保存先 「データ管理」 changes: those that keep what is deleted, and the names of those that do not."""
    records: list[Table] = field(default_factory=list)
    areas: list[Table] = field(default_factory=list)
    for_good: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, client: EsriClient, managed: Managed) -> "Tables":
        out = cls()
        for config in (r.config for r in managed.records):
            for store, into, where, label in ((config, out.records, config.where, config.label), (config.areas, out.areas, "", f"{config.label}の不可範囲・誤検出")):
                if store is None or store.url in (t.url for t in into):
                    continue
                table = Table(client, store.url, store.fields, where, into is out.areas)
                if store.soft_delete and table.has("deleted"):
                    into.append(table)
                else:
                    out.for_good.append(label)
        return out

    def __iter__(self):
        return iter((*self.records, *self.areas))


def stuck(tables: Sequence[Table], rows: Iterable[Gone]) -> set[str]:
    """
    The records not to be brought back: their 対象物 was recorded on the image again after they were deleted, so that record is there now, or
    comes back with them (as QGIS decides: core/obs/same_thing.py `restorable`).
    """
    rows = [g for g in rows if g.type == RECORD and g.text("imageId") and g.text("objectId")]
    if not rows:
        return set()
    things, since = sorted({g.text("objectId") for g in rows}), min(g.at for g in rows)
    made: dict[tuple[str, str], int] = {}
    for found in [t.made_since(things, since) for t in tables] + [{(g.text("objectId"), g.text("imageId")): g.time("created") or 0} for g in rows]:
        for key, at in found.items():
            made[key] = max(made.get(key, 0), at)
    return {g.id for g in rows if made[g.text("objectId"), g.text("imageId")] > g.at}


# ---- the lines ------------------------------------------------------------------------------------------------

@dataclass
class Line:
    """What was deleted by one press of 「削除」: rows of a type, of one 削除日時, by one person (`with_`: the 不可 records that went with a 不可範囲)."""
    rows: list[Gone]
    with_: list[Gone] = field(default_factory=list)

    @property
    def first(self) -> Gone:
        return self.rows[0]


def lines_of(rows: Iterable[Gone]) -> list[Line]:
    """The last deleted first."""
    by: dict[tuple[str, int, str], list[Gone]] = {}
    for g in rows:
        by.setdefault((g.type, g.at, g.by), []).append(g)
    lines = [Line(sorted(found, key=lambda g: (-(g.time("imageTime") or 0), g.id))) for found in by.values()]
    areas = [x for x in lines if x.first.type == UNSEEN]
    out = []
    for line in lines:
        area = _area_of(line, areas)
        if area is None:
            out.append(line)
        else:
            area.with_ += line.rows
    return sorted(out, key=lambda x: (-x.first.at, x.first.id))


def _area_of(line: Line, areas: Sequence[Line]) -> Optional[Line]:
    """The 不可範囲 some 不可 records were deleted with (None: on their own)."""
    if line.first.type != RECORD or not all(g.text("unseen") for g in line.rows):
        return None
    images = {g.text("imageId") for g in line.rows}
    near = [a for a in areas if a.first.by == line.first.by and 0 <= line.first.at - a.first.at <= WITH_AREA_MS and images <= {g.text("imageId") for g in a.rows}]
    return max(near, key=lambda a: a.first.at, default=None)


class DeletedDesk:
    """削除データの復元's part of the desk (DataManageDesk)."""

    if TYPE_CHECKING:
        client: EsriClient
        now: Callable[[], int]
        user: str
        name: Callable[[], str]
        changed: Callable[[], None]
        managed: Managed
        _here: Callable[[], Here]
        _who: Callable[[], Callable[[str], dict[str, str]]]

    def deleted(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{from}: what was deleted since (ms; all there is when left out). `over`: too many, nothing listed."""
        said = text_of(ask.get("from")).strip()
        start = int(said) if said.isdigit() else None
        tables = Tables.of(self.client, self.managed)
        total = sum(read_together(*[lambda t=t: t.how_many(start) for t in tables]))
        found = {"total": total, "over": total > MOST, "most": MOST, "lines": [], "forGood": tables.for_good}
        if total > MOST:
            return found
        rows = [g for some in read_together(*[lambda t=t: t.gone(start) for t in tables]) for g in some]
        here = self._here()
        index, who = ClassIndex(here.taxa, here.former), self._who()
        return {**found, "total": len(rows), "lines": [self._line(x, index, who) for x in lines_of(rows)]}

    @staticmethod
    def _line(line: Line, index: ClassIndex, who: Callable[[str], dict[str, str]]) -> dict[str, Any]:
        rows, first = line.rows, line.first
        things = Counter(g.text("objectId") or g.id for g in rows) if first.type == RECORD else Counter()
        names = list(dict.fromkeys(g.text("objectName") for g in rows if g.text("objectName"))) if first.type == RECORD else []
        kinds = Counter(_kind(g, index) for g in rows)
        return {"id": first.id, "type": first.type, "at": first.at, **who(first.by), "names": names, "things": len(things), "kinds": [k for k, _n in kinds.most_common() if k],
                "images": list({g.text("imageId"): g.text("imageName") for g in rows if g.text("imageId")}.values()),
                "records": [g.id for g in (rows if first.type == RECORD else line.with_)], "areas": [g.id for g in rows] if first.type != RECORD else []}

    def _wanted(self, ask: Mapping[str, Any]) -> tuple[Tables, list[tuple[Table, Gone]], list[str]]:
        """The rows asked for that are still deleted, with their layer, and the IDs of the others."""
        ids = {k: list(dict.fromkeys(i for i in map(text_of, ask.get(k) or ()) if i)) if isinstance(ask.get(k), list) else [] for k in ("records", "areas")}
        if not any(ids.values()):
            raise CheckError("復元するものを選択")
        if sum(map(len, ids.values())) > AT_ONCE:
            raise CheckError(f"一度に復元できるのは {AT_ONCE:,} 件まで（分けて復元する）")
        tables = Tables.of(self.client, self.managed)
        rows = [(t, g) for some, wanted in ((tables.records, ids["records"]), (tables.areas, ids["areas"])) if wanted for t in some for g in t.of(wanted)]
        there = {g.id for _t, g in rows}
        return tables, rows, [i for i in (*ids["records"], *ids["areas"]) if i not in there]

    def deleted_rows(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{records, areas}: these rows (IDs), each with why it cannot be brought back ("": it can); those deleted no more are left out."""
        tables, rows, _others = self._wanted(ask)
        here, held = self._here(), stuck(tables.records, (g for _t, g in rows))
        index, who = ClassIndex(here.taxa, here.former), self._who()
        found = sorted((g for _t, g in rows), key=lambda g: (g.type == RECORD, -(g.time("imageTime") or 0), g.id))
        return {"rows": [{"id": g.id, "type": g.type, "name": _name(g), "kind": _kind(g, index), "activity": g.text("activity"), "unseen": g.text("unseen"), "note": g.text("note"),
                          "imageId": g.text("imageId"), "imageName": g.text("imageName"), "time": g.time("imageTime"), "recorder": who(g.text("recordedBy"))["by"],
                          "created": g.time("created"), "why": AGAIN if g.id in held else ""} for g in found]}

    def restore(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{records, areas}: brought back: `restored` (IDs), `left` ([{id, name, why}]) and `problem`: why it stopped half way ("": it did not)."""
        tables, rows, others = self._wanted(ask)
        held = stuck(tables.records, (g for _t, g in rows))
        left = [{"id": g.id, "name": _name(g), "why": AGAIN} for _t, g in rows if g.id in held] + [{"id": i, "name": "", "why": "復元済み（ほかの人が先に復元）"} for i in others]
        now, who = self.now(), self.name() or self.user
        done: list[Gone] = []
        problem = ""
        for table in tables:
            mine = [g for t, g in rows if t is table and g.id not in held]
            for n in range(0, len(mine), CHUNK):
                try:
                    refused = table.bring_back(mine[n:n + CHUNK], who, now)
                except EsriError as error:
                    problem = errors.detailed(error)
                    break
                done += [g for g in mine[n:n + CHUNK] if g.id not in refused]
                left += [{"id": g.id, "name": _name(g), "why": refused[g.id]} for g in mine[n:n + CHUNK] if g.id in refused]
            if problem:
                break
        if done or problem:
            names = list(dict.fromkeys(_name(g) for g in done))
            audit.record("edit", "data-restore", "・".join(names[:NAMED]), result="error" if problem else "ok", count=len(done), ids=[g.id for g in done], error=problem,
                         detail={"deletedBy": sorted({g.by for g in done if g.by}), "deletedAt": sorted({g.at for g in done})[:100]})
        if done:
            self.changed()
        return {"restored": [g.id for g in done], "left": left, "problem": problem}


#: Why a record is not brought back.
AGAIN = "削除のあとに、同じ画像へ同じ対象物を記録し直してある（1 つの対象物は 1 画像に 1 件）"
_CALLED = {UNSEEN: "不可範囲", WRONG: "誤検出"}


def _name(g: Gone) -> str:
    return g.text("objectName") or "（名前なし）" if g.type == RECORD else _CALLED[g.type]


def _kind(g: Gone, index: ClassIndex) -> str:
    """A record's class as it is called now, a 不可範囲's reason."""
    return plain_kind(index.kind(g.text("kind"), g.text("classId"))) if g.type == RECORD else g.text("unseen")


__all__ = ["DeletedDesk"]
