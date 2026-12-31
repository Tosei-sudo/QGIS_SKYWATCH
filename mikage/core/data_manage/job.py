"""
A merge (of classes, individuals or 活動: plans.py) done, and taken back: the work itself, each step of which may be done again after a break (続きから), as what is
already so is left. The tables have no transaction over them all, so the order is what keeps them readable half way:

1. what each class and individual was is kept (TBL_DATA_CHANGE_ITEM), then the classification written: what the merged classes had is the
   kept class's now; they stay, empty (merged individuals go at once);
2. the records, some at a time: what they were kept first, then written;
3. the other tables that name them;
4. the merged classes taken off, once no record is theirs.

Someone who reads in between sees each record of the merged class or of the kept one. 元に戻す goes the other way: the classification, then
the records and the tables that are still as the merge left them; those changed since are left, and listed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from .. import errors
from ..esri import EsriClient, EsriError
from ..obs.api import (
    CHANGE_DONE, CHANGE_RUNNING, CHANGE_UNDONE, ClassIndex, FormerNames, RecordReturn, Shift, rows_of, shifted, taxa_of, without,
)
from .plans import KINDS, ChangeKind, Here
from .records import CHUNK, Managed, Records
from .references import Reference

#: TABLE_NAME of what the classes and individuals were.
CLASSES = "taxonomy"
#: How many times the records are looked for again (someone may record of a merged class while it is done).
PASSES = 5
#: Rows of the other tables written at a time; of what could not be taken back, listed at most.
ROWS, LISTED = 200, 200


class Stopped(Exception):
    """QGIS is closing: the rest waits for 続きから."""


@dataclass
class Work:
    """What a merge or its undo is done with."""
    client: EsriClient
    config: Any
    managed: Managed
    references: Sequence[Reference]
    #: The change (its row by role), kept up to date.
    change: dict[str, Any]
    now: Callable[[], int]
    user: str = ""
    #: The 記録者 name of the user.
    name: str = ""
    stopped: Callable[[], bool] = lambda: False
    #: How many rows have been gone through while it is taken back.
    back: int = 0
    #: A break for the tests: called before each step with its name.
    step: Callable[[str], None] = field(default=lambda _name: None)

    @property
    def detail(self) -> dict[str, Any]:
        return self.change["detail"]

    @property
    def kind(self) -> ChangeKind:
        return KINDS[self.change["kind"]]

    def tell(self, rows: int = 0, **values: Any) -> None:
        """How far it is (the page reads it there, others' too)."""
        done = {"rows": self.change["rows"] + rows, "beat": self.now(), **values}
        done["total"] = max(done["rows"], values.get("total", self.change["total"]))
        self.managed.changes.update(self.change["oid"], done)
        self.change.update(done)

    def at(self, name: str) -> None:
        if self.stopped():
            raise Stopped()
        self.step(name)

    def stamp(self) -> tuple[str, int]:
        """Who changes the records, as they say it (更新者名), and when."""
        return self.name or self.user, self.now()

    # ---- the classification ----------------------------------------------------------------------------

    def classes(self) -> list:
        return self.managed.taxonomy.load() or []

    def former(self) -> FormerNames:
        """The former names without this change's."""
        return self.managed.changes.former(but=self.change["id"])

    def items(self) -> dict[str, dict[str, list]]:
        """What the rows were and became, by table (written twice after a break: the last, what each said besides kept)."""
        out: dict[str, dict[str, list]] = {}
        for item in self.managed.changes.items(self.change["id"]):
            rows = out.setdefault(item["table"], {})
            for key, (was, to) in item["values"].items():
                had = rows.get(key)
                rows[key] = [{**had[0], **was}, {**had[1], **to}] if had and item["table"] != CLASSES else [was, to]
        return out


# ---- made -----------------------------------------------------------------------------------------------


def merge(work: Work) -> None:
    """The merge, from where it is."""
    kept = work.items()
    order = 1 + max((i["order"] for i in work.managed.changes.items(work.change["id"], but=("values",))), default=0)
    work.at("classes")
    former = work.former()
    taxonomy = work.managed.taxonomy
    changed = shifted(rows_of(work.classes()), kept.get(CLASSES, {}), keep_gone=True, former=former)
    taxonomy.save(taxa_of(changed.rows))
    shift = work.kind.shift(Here(work.managed, work.config, work.classes(), former), work.detail, work.change["names"])
    for records in work.managed.records:
        order = _records(work, records, shift, order)
    for reference in work.references:
        order = _reference(work, reference, shift, order)
    for records in work.managed.records:  # (Recorded while the others were written.)
        order = _records(work, records, shift, order)
    work.at("gone")
    if work.detail.get("gone"):
        rows, work.detail["stay"] = without(rows_of(work.classes()), work.detail["gone"])
        taxonomy.save(taxa_of(rows))
    work.tell(state=CHANGE_DONE, doneAt=work.now(), detail=work.detail, total=work.change["rows"])


def _records(work: Work, records: Records, shift: Shift, order: int) -> int:
    together = bool(work.detail.get("together"))
    for _pass in range(PASSES):
        found = records.find(shift)
        ids = list(found.changes)
        if not ids:
            break
        for n in range(0, len(ids), CHUNK):
            work.at(records.table)
            part = records.find(shift, ids[n:n + CHUNK])  # (As they are now: someone may have changed one since.)
            # (Those of the same 対象物 first: after a break they are found by the records not written yet.)
            todo = {**(part.others if together else {}), **part.changes}
            if not todo:
                continue
            order = work.managed.changes.add_items(work.change["id"], order, records.table, {i: records.item(part.marks[i], new) for i, new in todo.items()})
            work.at(records.table + ":write")
            records.store.relabel(todo)
            work.tell(len(todo))
    return order


def _reference(work: Work, reference: Reference, shift: Shift, order: int) -> int:
    """A table of the others: one that cannot be read or written is told, and left to be read by the former names."""
    work.at(reference.key)
    try:
        table = reference.open(work.client)
        changes = reference.changes(table, shift)
        if changes and not reference.writable(table):
            return order
        ids = list(changes)
        for n in range(0, len(ids), ROWS):
            part = {i: changes[i] for i in ids[n:n + ROWS]}
            order = work.managed.changes.add_items(work.change["id"], order, reference.key, {str(i): v for i, v in part.items()})
            table.edit(updates=[table.attributes(new, i) for i, (_was, new) in part.items()])
            work.tell(len(part))
        work.detail["failed"] = [x for x in work.detail.get("failed", []) if x["key"] != reference.key]
    except EsriError as error:
        failed = [x for x in work.detail.get("failed", []) if x["key"] != reference.key]
        work.detail["failed"] = [*failed, {"key": reference.key, "label": reference.label, "why": errors.detailed(error)}]
    return order


# ---- taken back ------------------------------------------------------------------------------------------


def back_rows(work: Work, items: Mapping[str, Sequence]) -> Any:
    """The classification as it was before the merge (`Shifted`); ValueError when a name is another class's now, or it was merged on since."""
    rows, changes = rows_of(work.classes()), work.managed.changes
    since = [c for c in changes.changes(changes.of_data) if c["state"] in (CHANGE_DONE, CHANGE_RUNNING) and (c["at"] or 0, c["oid"]) > (work.change["at"] or 0, work.change["oid"])]
    held = work.kind.held(work.change, rows, since) if items else ""
    if held:
        raise ValueError(held)
    return shifted(rows, items, back=True, former=work.former())


def undo(work: Work) -> None:
    """The merge taken back, from where it is."""
    kept = work.items()
    work.at("classes")
    classes = kept.get(CLASSES, {})
    left: list[dict[str, Any]] = []
    done = back_rows(work, classes)
    work.managed.taxonomy.save(taxa_of(done.rows))
    for key, names in done.left.items():
        left.append({"table": CLASSES, "id": key, "what": "、".join(names)})
    back = RecordReturn(ClassIndex(work.classes(), work.former()))
    for records in work.managed.records:
        left += records_back(work, records, back, kept.get(records.table, {}))
    for reference in work.references:
        left += _reference_back(work, reference, kept.get(reference.key, {}))
    work.detail["left"], work.detail["leftCount"] = left[:LISTED], len(left)
    work.tell(state=CHANGE_UNDONE, undoneBy=work.user, undoneAt=work.now(), detail=work.detail)


def records_back(work: Work, records: Records, back: RecordReturn, items: Mapping[str, Sequence], stamped: bool = False) -> list[dict[str, Any]]:
    """The records as they were (`stamped`: who did it and when is written, as it was when they were changed); those left, changed since."""
    left, ids = [], list(items)
    for n in range(0, len(ids), CHUNK):
        work.at(records.table)
        marks, todo = records.marks(ids[n:n + CHUNK]), {}
        for i, m in marks.items():
            new = back.of(m, *items[i])
            if new is None:
                left.append({"table": records.table, "id": i, "what": m.object_name or m.kind, "kind": m.kind})
            elif new:
                todo[i] = new
        if todo:
            records.store.relabel(todo, work.stamp() if stamped else None)
        work.back += len(marks)
        work.tell()
    return left


def _reference_back(work: Work, reference: Reference, items: Mapping[str, Sequence]) -> list[dict[str, Any]]:
    left, ids = [], [int(i) for i in items]
    if not ids:
        return []
    work.at(reference.key)
    try:
        table = reference.open(work.client)
        for n in range(0, len(ids), ROWS):
            updates = []
            for oid, said in reference.now(table, ids[n:n + ROWS]).items():
                was, to = items[str(oid)]
                if all((said.get(r) or None) == (v or None) for r, v in to.items()):
                    updates.append(table.attributes(was, oid))
                elif any((said.get(r) or None) != (v or None) for r, v in was.items()):
                    left.append({"table": reference.key, "id": str(oid), "what": reference.label})
            if updates:
                table.edit(updates=updates)
            work.back += len(ids[n:n + ROWS])
            work.tell()
    except EsriError as error:
        left.append({"table": reference.key, "id": "", "what": f"{reference.label}: {errors.detailed(error)}"})
    return left


__all__ = ["CLASSES", "Stopped", "Work", "back_rows", "merge", "records_back", "undo"]
