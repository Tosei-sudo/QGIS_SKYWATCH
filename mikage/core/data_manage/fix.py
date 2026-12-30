"""
What a line of データの点検 is put right with, written (docs/features/data-management.md 「直す」): every row's value before is kept
(TBL_DATA_CHANGE_ITEM) first, then the rows written, some at a time. A row that says something else than at the check was changed by someone since:
it is left, and listed. A break is gone on with from the kept values (続きから); 元に戻す writes them back where the rows are still as this left them.

The rows are written as they are (core/name_links.as_written): a name with no ID beside it is put back so. An observation keeps its 修正日時
(UPDATED_AT), as in a merge: what was seen is not changed.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional, Sequence

from ..dashboard_text import SideTable
from ..name_links import as_written
from ..obs.api import CHANGE_DONE, CHANGE_UNDONE
from .checks import Values, same, text, thing_of
from .job import LISTED, Work
from .registry import NUMBER, REMOVE, Place

#: Rows written at a time (and read again just before), and kept before them at a time.
ROWS, KEPT = 200, 500
#: A row taken off, whole, in place of a role.
WHOLE = "*"

#: What each row says, and what it is to say (None: the row is taken off, or the server gives its ID).
Plan = Mapping[int, tuple[Values, Optional[Values]]]


def _in(table: SideTable, oids: Sequence[int]) -> str:
    return f"{table.info.object_id_field} IN ({','.join(map(str, oids))})"


def _now(table: SideTable, oids: Sequence[int], roles: Sequence[str]) -> dict[int, Values]:
    return dict(table.rows(_in(table, oids), roles, len(oids) + 1))


def _system(table: SideTable) -> set[str]:
    """The attributes the server writes itself."""
    raw = table.info.raw
    kept = raw.get("editFieldsInfo")
    names = {str(v) for v in kept.values()} if isinstance(kept, dict) else set()
    return names | {f["name"] for f in raw.get("fields") or [] if isinstance(f, dict) and "name" in f and (
        f.get("editable") is False or f.get("type") in ("esriFieldTypeOID", "esriFieldTypeGlobalID"))} | {table.info.object_id_field}


def _whole(table: SideTable, where: str) -> dict[int, Values]:
    """Rows with all they say, by their attributes' names."""
    out, own, oid = {}, _system(table), table.info.object_id_field
    for feature in table.client.query_all(table.source.url, where, geometry=False):
        a = feature.get("attributes") or {}
        out[int(a[oid])] = {k: v for k, v in a.items() if k not in own}
    return out


def _is(said: Mapping[str, Any], values: Mapping[str, Any]) -> bool:
    return all(same(said.get(r), v) for r, v in values.items())


def _names(table: SideTable, place: Place) -> list[str]:
    return [r for r in place.names if table.has(r)]


def _now_says(place: Place, said: Mapping[str, Any], roles: Sequence[str]) -> str:
    """A row that is left, for the person: its name, and what it says now of what would have been written."""
    name = next((n for r in place.names if (n := text(said.get(r)))), "")
    says = [v for r in roles if (v := text(said.get(r)))]
    says = [v for r in roles if (v := text(said.get(r))) and not r.upper().endswith("ID")] or says
    return f"{name or '名前なし'}（今: {'、'.join(says) or '空'}）"


def removable(table: SideTable) -> bool:
    """Whether a row can be put back as it was once taken off: it has no shape and no files."""
    return not table.info.raw.get("geometryType") and not table.info.raw.get("hasAttachments")


def _values(table: SideTable, oid: int, said: Mapping[str, Any]) -> dict[str, Any]:
    return table.attributes({r: None if v == "" else v for r, v in said.items()}, oid)


# ---- put right -------------------------------------------------------------------------------------------------


def write(work: Work, place: Place, plan: Optional[Plan] = None) -> None:
    """The fix, from where it is (`plan`: of one begun now)."""
    with as_written():
        table = SideTable(work.client, place.source, (), place.label)
        if plan is not None:
            _keep(work, table, place, plan)
        items = {int(i): v for i, v in work.items().get(place.key, {}).items()}
        left: list[dict[str, Any]] = []
        oids = sorted(items)
        for n in range(0, len(oids), ROWS):
            work.at(place.key)
            part = {o: items[o] for o in oids[n:n + ROWS]}
            how = work.detail["fix"]["how"]
            done, stay = _remove(table, part) if how == REMOVE else _number(table, place, part) if how == NUMBER else _put(table, place, part)
            left += [{"table": place.label, "id": str(o), "what": what} for o, what in stay.items()]
            work.tell(done)
        work.detail["left"], work.detail["leftCount"] = left[:LISTED], len(left)
        work.change["rows"] = len(items) - len(left)
        work.tell(state=CHANGE_DONE, doneAt=work.now(), detail=work.detail, total=work.change["rows"])


def _keep(work: Work, table: SideTable, place: Place, plan: Plan) -> None:
    order, oids = 1, sorted(plan)
    for n in range(0, len(oids), KEPT):
        work.at("keep")
        part = oids[n:n + KEPT]
        whole = _whole(table, _in(table, part)) if work.detail["fix"]["how"] == REMOVE else {}
        # (One taken off since by someone is none to take off.)
        kept = {str(o): [{WHOLE: whole[o]}, {WHOLE: None}] for o in part if o in whole} if whole else {
            str(o): [plan[o][0], plan[o][1] or {}] for o in part if work.detail["fix"]["how"] != REMOVE}
        order = work.managed.changes.add_items(work.change["id"], order, place.key, kept)
    work.detail["prepared"] = True
    work.tell(detail=work.detail)


def _put(table: SideTable, place: Place, part: Mapping[int, Sequence[Values]]) -> tuple[int, dict[int, str]]:
    roles = sorted({r for was, _to in part.values() for r in was})
    now, todo, stay = _now(table, list(part), [*roles, *_names(table, place)]), [], {}
    for oid, (was, to) in part.items():
        said = now.get(oid)
        if said is None:
            stay[oid] = "行がない"
        elif not _is(said, to):
            if _is(said, was):
                todo.append(_values(table, oid, to))
            else:
                stay[oid] = _now_says(place, said, roles)
    if todo:
        table.edit(updates=todo)
    return len(todo), stay


def _remove(table: SideTable, part: Mapping[int, Sequence[Values]]) -> tuple[int, dict[int, str]]:
    now = _whole(table, _in(table, list(part)))
    todo = [oid for oid, said in now.items() if _is(said, part[oid][0][WHOLE])]
    if todo:
        table.edit(deletes=todo)
    return len(todo), {oid: "点検のあとに変わった行" for oid in now if oid not in todo}


def _number(table: SideTable, place: Place, part: Mapping[int, Sequence[Values]]) -> tuple[int, dict[int, str]]:
    """
    An ID for the rows without one: the one made for it, or a number. The server's rule numbers a row written with none
    (tools/arcgis/assign_ids.py); without the rule it is the next number after the largest there is.
    """
    empty = [oid for oid, said in _now(table, list(part), [place.id]).items() if not text(said.get(place.id))]
    made = [oid for oid in empty if part[oid][1].get(place.id)]
    if made:
        table.edit(updates=[_values(table, oid, part[oid][1]) for oid in made])
    rest = [oid for oid in empty if oid not in made]
    if rest:
        _next(table, place, rest)
    return len(empty), {}


def _next(table: SideTable, place: Place, oids: list[int]) -> None:
    rows = dict(table.rows("1=1" if not place.source.where else "", [place.id, *place.same], 1_000_000))
    # (Rows of one thing, a 衛星 with a row a mode, have one number: its first row's.)
    first: dict[str, int] = {}
    for oid in sorted(oids):
        first.setdefault(thing_of(place, rows.get(oid, {})) or str(oid), oid)
    table.edit(updates=[_values(table, oid, {place.id: None}) for oid in first.values()])
    given = {oid: text(said.get(place.id)) for oid, said in _now(table, list(first.values()), [place.id]).items()}
    numbers = [n for said in rows.values() if (n := number_of(text(said.get(place.id)), place.given)) is not None]
    numbers += [n for i in given.values() if (n := number_of(i, place.given)) is not None]
    largest, ids = max(numbers, default=0), {}
    for thing, oid in first.items():
        if not given.get(oid):
            largest += 1
        ids[thing] = given.get(oid) or f"{place.given}{largest:0{place.digits}d}"
    todo = {oid: ids[thing_of(place, rows.get(oid, {})) or str(oid)] for oid in oids}
    updates = [_values(table, oid, {place.id: i}) for oid, i in todo.items() if given.get(oid) != i]
    if updates:
        table.edit(updates=updates)


def number_of(said: str, prefix: str) -> Optional[int]:
    """`SAT-000123` → 123; None for another form (as tools/arcgis/numbering.py)."""
    rest = said[len(prefix):] if said.upper().startswith(prefix.upper()) else ""
    return int(rest) if rest.isdigit() else None


# ---- taken back --------------------------------------------------------------------------------------------------


def undo(work: Work, place: Place) -> None:
    """The fix taken back, from where it is."""
    with as_written():
        table = SideTable(work.client, place.source, (), place.label)
        items = {int(i): v for i, v in work.items().get(place.key, {}).items()}
        left: list[dict[str, Any]] = []
        oids = sorted(items)
        removed = work.detail["fix"]["how"] == REMOVE
        there = list(_whole(table, "1=1").values()) if removed and oids else []
        for n in range(0, len(oids), ROWS):
            work.at(place.key)
            part = {o: items[o] for o in oids[n:n + ROWS]}
            if removed:
                # (Added again after a break only when it is not there.)
                adds = [{"attributes": was[WHOLE]} for was, _to in part.values() if not any(_is(said, was[WHOLE]) for said in there)]
                if adds:
                    table.edit(adds=adds, stamp=False)
            else:
                left += [{"table": place.label, "id": str(o), "what": what} for o, what in _back(table, place, part).items()]
            work.back += len(part)
            work.tell()
        work.detail["left"], work.detail["leftCount"] = left[:LISTED], len(left)
        work.tell(state=CHANGE_UNDONE, undoneBy=work.user, undoneAt=work.now(), detail=work.detail)


def _back(table: SideTable, place: Place, part: Mapping[int, Sequence[Values]]) -> dict[int, str]:
    roles = sorted({r for was, _to in part.values() for r in was})
    todo, stay = [], {}
    for oid, said in _now(table, list(part), [*roles, *_names(table, place)]).items():
        was, to = part[oid]
        if _is(said, was):
            continue
        if _is(said, to):
            todo.append(_values(table, oid, was))
        else:
            stay[oid] = _now_says(place, said, roles)
    if todo:
        table.edit(updates=todo)
    return stay


__all__ = ["Plan", "removable", "undo", "write"]
