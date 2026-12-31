"""
A 記録の付け直し done, and taken back (docs/features/data-management.md 「記録の付け直し」), each step of which may be done again after a break
(続きから). As a line of データの点検 is put right (fix.py): what every record was and becomes is kept first, then written, some at a time and looked at
again just before. One that somebody changed since is left, and listed.

Unlike a merge the records are stamped, who and when (更新者名・修正日時): the class they had is there still, so a QGIS left open, or a PC that was
offline, would write it back without a word; so it is asked, as of any record somebody else changed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from ..esri import EsriError
from ..obs.api import (
    ACTIVITY_RELABEL, CHANGE_DONE, CHANGE_UNDONE, CLASS_RELABEL, CLASS_ROW, MEMBER_ROW, ClassIndex, ClassMark, Into, MarkQuery, NamePair, RecordReturn, RecordShift, Relabel, kind_of, large_class, rows_of, same_name, shifted, taxa_of, without,
)
from .job import CLASSES, LISTED, PASSES, Work, records_back
from .plans import Here
from .records import CHUNK, Records

#: {a record's key, or a row's of the classification: [as it was, as it becomes]}, by table.
Items = Mapping[str, Mapping[str, Sequence]]


@dataclass
class _Written:
    """How far the records are."""
    left: list[dict[str, Any]] = field(default_factory=list)
    rows: int = 0
    #: The 対象物 given the class whole, with the individuals their records are of: one recorded of them meanwhile is given it too.
    things: dict[str, set[str]] = field(default_factory=dict)


def _into(work: Work) -> Into:
    return Into(work.detail["to"]["id"], work.detail["to"]["kind"])


def _left(records: Records, i: str, m: Any) -> dict[str, Any]:
    return {"table": records.table, "id": i, "what": (m.object_name or m.kind) if m is not None else "行がない", "kind": m.kind if m is not None else ""}


# ---- made -------------------------------------------------------------------------------------------------------


def keep(work: Work, items: Items) -> None:
    """What every row was and becomes, before the first is written."""
    order = 1
    for table, rows in items.items():
        keys = list(rows)
        for n in range(0, len(keys), CHUNK):
            work.at("keep")
            order = work.managed.changes.add_items(work.change["id"], order, table, {k: rows[k] for k in keys[n:n + CHUNK]})
            work.tell()
    work.detail["prepared"] = True
    work.tell(detail=work.detail)


def write(work: Work) -> None:
    """The records given the class, from where it is."""
    kept = work.items()
    into, rows = _into(work), kept.get(CLASSES, {})
    work.at("classes")
    now = rows_of(work.classes())
    if f"{CLASS_ROW}{into.id}" not in now and f"{CLASS_ROW}{into.id}" not in rows:
        raise ValueError(f"「{into.kind}」が今の分類体系にない（「元に戻す」で取り消し）")
    done = _Written()
    if rows:
        changed = shifted(now, rows, former=work.former())
        work.managed.taxonomy.save(taxa_of(changed.rows))
        done.left += [{"table": CLASSES, "id": key, "what": rows[key][1].get("name", key)} for key in changed.left]
    here = Here(work.managed, work.config, work.classes(), work.former())
    relabel = Relabel(here.taxa, ClassIndex(here.taxa, here.former), here.member_ids, into, set(work.detail["seen"]))
    order = 1 + max((i["order"] for i in work.managed.changes.items(work.change["id"], but=("values",))), default=0)
    root = large_class(into.kind)

    def whole(m: ClassMark, was: Mapping[str, str]) -> None:
        who = relabel.who(m)
        if work.detail["rest"] or who or large_class(relabel.was(m)) != root or large_class(was.get("kind", "")) != root:
            done.things.setdefault(m.object_id, set()).add(who)

    for records in work.managed.records:
        _records(work, records, kept.get(records.table, {}), done, whole)
    for records in work.managed.records:
        order = _meanwhile(work, records, relabel, kept.get(records.table, {}), done, order)
    _done(work, done)


def write_words(work: Work) -> None:
    """The records given the 活動, from where it is."""
    kept, done = work.items(), _Written()
    for records in work.managed.records:
        _records(work, records, kept.get(records.table, {}), done)
    _done(work, done)


#: How each kind of 付け直し is written.
WRITES: dict[str, Callable[[Work], None]] = {CLASS_RELABEL: write, ACTIVITY_RELABEL: write_words}


def _done(work: Work, done: _Written) -> None:
    work.detail["left"], work.detail["leftCount"] = done.left[:LISTED], len(done.left)
    work.change["rows"] = done.rows
    work.tell(state=CHANGE_DONE, doneAt=work.now(), detail=work.detail, total=done.rows)


def _records(work: Work, records: Records, items: Mapping[str, Sequence], done: _Written, each: Callable[[ClassMark, Mapping[str, str]], None] = lambda _m, _was: None) -> None:
    """The records of a 保存先 written, some at a time (`each`: told of every one that is as it should be, with what it was)."""
    ids = list(items)
    for n in range(0, len(ids), CHUNK):
        work.at(records.table)
        part = ids[n:n + CHUNK]
        marks, todo = records.marks(part), {}
        for i in part:
            (was, to), m = items[i], marks.get(i)
            if m is not None and _says(m, to):
                done.rows += 1
            elif m is not None and _says(m, was):
                todo[i] = to
            else:
                done.left.append(_left(records, i, m))
                continue
            each(m, was)
        if todo:
            work.at(records.table + ":write")
            records.store.relabel(todo, work.stamp())
            done.rows += len(todo)
        work.tell(len(todo))


def _says(m: ClassMark, values: Mapping[str, str]) -> bool:
    return all(getattr(m, k) == v for k, v in values.items())


def _meanwhile(work: Work, records: Records, relabel: Relabel, items: Mapping[str, Sequence], done: _Written, order: int) -> int:
    """The records of the same 対象物 (and individuals) made while the others were written."""
    query, seen = MarkQuery(objects=tuple(t for t in done.things if t), members=tuple(work.detail.get("members", ()))), set(items)
    if not (query.objects or query.members):
        return order
    for _pass in range(PASSES):
        work.at(records.table + ":meanwhile")
        new = {m.id: (m, relabel.of(m)) for m in records.store.marks(query)
               if m.id not in seen and (m.member_id in query.members or relabel.who(m) in ("", *done.things.get(m.object_id, ())))}
        todo = {i: to for i, (_m, to) in new.items() if to}
        if not todo:
            break
        order = work.managed.changes.add_items(work.change["id"], order, records.table, {i: records.item(new[i][0], to) for i, to in todo.items()})
        records.store.relabel(todo, work.stamp())
        seen |= set(todo)
        done.rows += len(todo)
        work.tell(len(todo))
    return order


# ---- taken back ---------------------------------------------------------------------------------------------------


def held(work: Work, items: Items) -> str:
    """Why it is not taken back now ("" it is): something the classification was made of since."""
    if "to" not in work.detail:  # (A 活動.)
        return ""
    rows, into = rows_of(work.classes()), _into(work)
    if f"{CLASS_ROW}{into.id}" not in rows and work.former().id_now(into.id, {k[len(CLASS_ROW):] for k in rows if k.startswith(CLASS_ROW)}):
        return f"「{into.kind}」は今の分類体系にない（あとの統合を先に元に戻す）"
    for key, (was, _to) in items.get(CLASSES, {}).items():
        now = rows.get(key)
        if was is None or now is None or now["of"] == was["of"]:
            continue
        if f"{CLASS_ROW}{was['of']}" not in rows:
            return f"個体「{was['name']}」の元の分類が今の分類体系にない（あとの統合を先に元に戻す）"
        if any(k != key and k.startswith(MEMBER_ROW) and r["of"] == was["of"] and same_name(r["name"]) == same_name(now["name"]) for k, r in rows.items()):
            return f"個体「{now['name']}」が元の分類にもある（「個体の統合」で先に 1 つにする）"
    return ""


def undo(work: Work) -> None:
    """The records as they were, then the individuals where they were; the class made for them goes, unless something else is of it by now."""
    kept = work.items()
    work.at("back")
    back, left = RecordReturn(ClassIndex(work.classes(), work.former())), []
    for records in work.managed.records:
        left += records_back(work, records, back, kept.get(records.table, {}), stamped=True)
    work.at("classes")
    moved = {k: v for k, v in kept.get(CLASSES, {}).items() if k.startswith(MEMBER_ROW)}
    rows = rows_of(work.classes())
    if moved:
        done = shifted(rows, moved, back=True, former=work.former())
        left += [{"table": CLASSES, "id": key, "what": moved[key][0]["name"]} for key in done.left]
        work.managed.taxonomy.save(taxa_of(done.rows))
        rows = rows_of(work.classes())
    made = {i: kind_of(rows[f"{CLASS_ROW}{i}"]["path"]) for i in work.detail.get("made", ()) if f"{CLASS_ROW}{i}" in rows}
    used = [i for i, kind in made.items() if _used(work, Into(i, kind))]
    rest, others = without(rows, [i for i in made if i not in used])
    if len(rest) < len(rows):
        work.managed.taxonomy.save(taxa_of(rest))
    work.detail["stay"] = [*(made[i] for i in used), *others]
    work.detail["left"], work.detail["leftCount"] = left[:LISTED], len(left)
    work.tell(state=CHANGE_UNDONE, undoneBy=work.user, undoneAt=work.now(), detail=work.detail)


def _used(work: Work, made: Into) -> bool:
    """Whether a record, or a row of the other tables, is of the class (or one that names it cannot be read)."""
    index = ClassIndex(work.classes(), work.former())
    shift = RecordShift(index, index, [NamePair(made.kind, f"{made.kind}×", made.id, "-")], {})
    if any(records.find(shift).changes for records in work.managed.records):
        return True
    for reference in work.references:
        try:
            if reference.changes(reference.open(work.client), shift):
                return True
        except EsriError:
            return True
    return False


__all__ = ["Items", "WRITES", "held", "keep", "undo"]
