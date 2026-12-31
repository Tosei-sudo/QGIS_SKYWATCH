"""
The records a merge writes: those of every 保存先 (observationStores) whose classification is the table 「データ管理」 changes.
What each becomes is worked out in core/obs (a Shift of plans.py, class_merge.RecordReturn); here they are found, counted and written.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

from ..esri import EsriClient, quote
from ..obs.api import (
    ClassIndex, ClassMark, DataChanges, EsriObservationStore, EsriTaxonomyStore, MarkQuery, Shift, kind_condition, managed_table, path_of, plain_kind,
)

#: The records written at a time (and looked at again just before): one row of what they were for each.
CHUNK = 500


def table_of(url: str) -> str:
    """How a 保存先 is called in the items of a change: its service and layer, not its server or its label (both may change)."""
    return ("records:" + "/".join(p for p in url.rstrip("/").split("/services/")[-1].split("/") if p.lower() != "featureserver"))[-64:]


@dataclass
class Found:
    """The records of a 保存先 that a merge changes: {id: what they become}, and as they are."""
    changes: dict[str, dict[str, str]] = field(default_factory=dict)
    marks: dict[str, ClassMark] = field(default_factory=dict)
    #: Records of the same 対象物 left in the 大分類 it was of (merged across 大分類), and what they become if they go too.
    others: dict[str, dict[str, str]] = field(default_factory=dict)


class Records:
    """One 保存先."""

    def __init__(self, config: Any, client: EsriClient):
        self.config, self.client = config, client
        self.store = EsriObservationStore(config, client)
        self.table = table_of(config.url)

    def find(self, shift: Shift, only: Optional[Sequence[str]] = None) -> Found:
        """What a merge changes (`only`: of these records, looked at again)."""
        kept = self.store.marks_kept()
        out = Found()
        for m in self.store.marks(shift.query() if only is None else MarkQuery(ids=tuple(only))):
            new = {k: v for k, v in shift.of(m).items() if k in kept}
            if new:
                out.changes[m.id], out.marks[m.id] = new, m
        return self._others(out, kept)

    def _others(self, found: Found, kept: set[str]) -> Found:
        to: dict[str, tuple[str, str]] = {}
        for i, new in found.changes.items():
            m = found.marks[i]
            old, now = path_of(m.kind)[:1], path_of(new.get("kind", m.kind))[:1]
            if m.object_id and old and old != now:
                to[m.object_id] = (new["kind"], new.get("class_id", ""))
        if to:
            for m in self.store.marks(MarkQuery(objects=tuple(to))):
                kind, class_id = to[m.object_id]
                if m.id in found.changes or not m.kind or path_of(m.kind)[:1] == path_of(kind)[:1]:
                    continue
                new = {"kind": kind, "class_id": class_id, "candidates": "", "read_kind": kind if m.read_kind else ""}
                found.others[m.id] = {k: v for k, v in new.items() if k in kept and v != getattr(m, k)}
                found.marks[m.id] = m
        return found

    @staticmethod
    def item(m: ClassMark, new: dict[str, str]) -> list[dict[str, str]]:
        return [{k: getattr(m, k) for k in new}, new]

    def marks(self, ids: Sequence[str]) -> dict[str, ClassMark]:
        return {m.id: m for m in self.store.marks(MarkQuery(ids=tuple(ids)))}

    def room(self, role: str) -> int:
        """The most letters an attribute takes (0: not said)."""
        return self.client.layer(self.config.url).field_lengths.get(self.config.fields[role]) or 0

    def counts(self, index: ClassIndex) -> dict[str, tuple[int, int]]:
        """{分類 ID: (its records, not those below nor the deleted; when the last was taken)}."""
        out: dict[str, tuple[int, int]] = {}
        for (kind, class_id), n, last in self.added_up(("kind", "classId")):
            i = index.by_kind.get(plain_kind(index.kind(kind, class_id)))
            if i:
                had = out.get(i, (0, 0))
                out[i] = (had[0] + n, max(had[1], last))
        return out

    def _where(self, more: str = "") -> str:
        """Of the records not deleted, those of `more`."""
        f, types = self.config.fields, self.client.layer(self.config.url).field_types
        return " AND ".join(f"({p})" for p in (self.config.where, f"{f['deleted']} IS NULL" if f["deleted"] in types else "", more) if p) or "1=1"

    def added_up(self, roles: Sequence[str], more: str = "", when: tuple[str, str] = ("max", "imageTime")) -> list[tuple[tuple[str, ...], int, int]]:
        """
        [(what they say by `roles`, how many records not deleted say so, when the last was taken)], the server adding them up
        (`more`: of these records; `when`: another time than the last taken: `("min", "created")`).
        """
        f = self.config.fields
        types = self.client.layer(self.config.url).field_types
        by = [f[r] for r in roles if f[r] in types]
        if not by:
            return []
        stats = [{"statisticType": "count", "onStatisticField": f["id"], "outStatisticFieldName": "ROW_SUM"},
                 *([{"statisticType": when[0], "onStatisticField": f[when[1]], "outStatisticFieldName": "WHEN_TIME"}] if f[when[1]] in types else [])]
        ask = {"where": self._where(more), "outStatistics": json.dumps(stats), "groupByFieldsForStatistics": ",".join(by), "orderByFields": ",".join(by)}
        out: list[tuple[tuple[str, ...], int, int]] = []
        offset, info = 0, self.client.layer(self.config.url).raw.get("advancedQueryCapabilities")
        pages = isinstance(info, dict) and bool(info.get("supportsPaginationOnAggregatedQueries"))
        while True:
            answer = self.client.ask(self.config.url + "/query", {**ask, **({"resultOffset": str(offset), "resultRecordCount": "2000"} if pages else {})})
            rows = [{k.upper(): v for k, v in (x.get("attributes") or {}).items()} for x in answer.get("features") or []]
            out += [(tuple(str(a.get(f[r].upper()) or "").strip() for r in roles), int(a.get("ROW_SUM") or 0), int(a.get("WHEN_TIME") or 0)) for a in rows]
            if not (pages and rows and answer.get("exceededTransferLimit")):
                return out
            offset += len(rows)

    def where_of(self, kinds: Sequence[str] = (), class_ids: Sequence[str] = (), **said: Sequence[str]) -> str:
        """The where of the records of some classes (with those below) that say one of `said` by each role (none where the layer has no such attribute)."""
        f, types = self.config.fields, self.client.layer(self.config.url).field_types
        if any(f[role] not in types for role in said):
            return "1=0"
        parts = [kind_condition(f, kinds, class_ids if f["classId"] in types else ())] if kinds else []
        return " AND ".join([*parts, *(f"{f[role]} IN ({','.join(quote(v) for v in values)})" for role, values in said.items())])

    def latest(self, more: str, roles: Sequence[str], count: int) -> list[dict[str, Any]]:
        """The last records taken of `more`, by role."""
        f, info = self.config.fields, self.client.layer(self.config.url)
        have = [r for r in ("id", *roles) if f[r] in info.field_types]
        found = self.client.query_all(self.config.url, self._where(more), out_fields=",".join(f[r] for r in have), geometry=False,
                                      extra={"orderByFields": f"{f['imageTime']} DESC"}, limit=count, cut=True)
        return [{r: (x.get("attributes") or {}).get(f[r]) if r in have else None for r in roles} for x in found]


@dataclass
class Managed:
    """The classification 「データ管理」 changes, its changes and the 保存先 of it."""
    taxonomy: EsriTaxonomyStore
    changes: DataChanges
    records: list[Records]

    @classmethod
    def of(cls, config: Any, client: EsriClient) -> Optional["Managed"]:
        """(None: no table of the classification, or no `dataChanges`.)"""
        stores = list(getattr(config, "observation_stores", None) or [])
        url, settings = managed_table(stores), getattr(config, "data_changes", None)
        if not url or settings is None:
            return None
        shared = [s for s in stores if s.taxonomy_table and s.taxonomy_table.url == url]
        changes = DataChanges(client, settings)
        return cls(EsriTaxonomyStore(shared[0].taxonomy_table, client, "分類体系の表", None, changes), changes,
                   [Records(s, client) for s in {s.url: s for s in shared}.values()])


__all__ = ["CHUNK", "Found", "Managed", "Records", "table_of"]
