"""
What the page 「記録の付け直し」 asks (docs/features/data-management.md 「窓口」): what there is to narrow down by, the 対象物 found, what giving some of
them another class would write, and that begun (a change like a merge: kept, gone on with, taken back); so too some records and another 活動. Which records
change is worked out in core/obs/relabel.py (the 活動: relabel_words.py), found by conditions.py, written by relabel_job.py.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence

from .. import errors
from ..dashboard_text import layout_text, text_of
from ..esri import EsriError
from ..obs.api import (
    ACTIVITY_RELABEL, CHANGE_RUNNING, CHANGE_UNDOING, CHANGE_UNDONE, CLASS_RELABEL, CLASS_ROW, ClassIndex, ClassMark, Into, MadeClass, MarkQuery, Observation, Relabel, RelabelPlan,
    ThingsOf, activities_at, activity_names, individuals_of, kind_of, load_rules, made_class, members_query, moved_members, name_taken, new_path, own_names, path_of,
    plan_at, plan_relabel, rows_of, within,
)
from . import lists, relabel_job, relabel_words
from .check_desk import CheckDesk, CheckError
from .conditions import MOST, SHOWN_ALONE, Conditions, Finder, choices, records_of, things_of
from .job import CLASSES, Work
from .plans import Here, PlanError, ids_of

#: The kinds of a 付け直し (CHANGE_KIND), each with its name in the 監査ログ.
RELABELS = {CLASS_RELABEL: "class-relabel", ACTIVITY_RELABEL: "activity-relabel"}
#: What is listed of a kind on the page, and the classes named in the change's row.
LISTED, NAMED = 20, 20
#: The letters of DETAIL as it is begun: what could not be written is put in it at the end (TBL_DATA_CHANGE.DETAIL takes 100,000).
DETAIL = 60_000
#: What a record with no 種別 is said to be of.
NO_KIND = "分類なし"


@dataclass
class _Planned:
    """A 付け直し worked out, nothing written."""
    here: Here
    relabel: Relabel
    plan: RelabelPlan
    made: Optional[MadeClass]
    #: The classification's rows that change.
    rows: dict[str, list]
    #: What is asked, tidied, without the 対象物 (there may be many).
    ask: dict[str, Any]

    @property
    def into(self) -> Into:
        return self.relabel.into


@dataclass
class _Ready:
    """A 付け直し as it is shown, and what it would be begun with: every record (and row of the classification) as it was and becomes, by table."""
    shown: dict[str, Any]
    items: Callable[[], dict[str, dict[str, list]]]
    #: The change's row: what it was, what it becomes, its DETAIL.
    before: Sequence[str]
    after: str
    detail: dict[str, Any]


class RelabelDesk(CheckDesk):
    """The part of the desk (desk.DataManageDesk) that gives records another class, or another 活動."""

    if TYPE_CHECKING:
        _here: Callable[[], Here]
        _work: Callable[[dict[str, Any]], Work]

    def conditions(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """What there is to choose from to narrow the records down."""
        return choices(self._here())

    def records(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{kind, where}: the 対象物 with records of these conditions; for the 活動 the records themselves."""
        alone, here = _kind_of(ask) == ACTIVITY_RELABEL, self._here()
        try:
            total, found = (finder := Finder(here, Conditions.of(ask.get("where")), seen=alone)).found(SHOWN_ALONE if alone else ())
        except PlanError as error:
            raise CheckError(str(error)) from None
        members, index = here.member_ids, finder.index

        def who(o: Observation) -> bool:
            return bool(members.find(o.object_name, index.kind(o.kind, o.class_id), o.member_id))

        said = {"total": total, "over": found is None}
        if not alone:
            return {"found": {**said, "things": things_of(found or (), index, who)}}
        areas = {o.id: int(oid) for o in found or () if (oid := finder.said[o.id]["namedAreaObjectId"])}
        names = lists.places(self.client, self.config, areas.values())
        return {"found": {**said, "records": records_of(found or (), index, who, {i: names.get(oid, "") for i, oid in areas.items()})}}

    # ---- worked out ----

    def _relabeled(self, ask: Mapping[str, Any]) -> _Planned:
        here, things = self._here(), ids_of(ask.get("things"), MOST)
        try:
            if not things:
                raise PlanError("付け直す対象物を選択")
            if len(things) > MOST:
                raise PlanError(f"一度に付け直す対象物は {MOST:,} 個まで")
            finder = Finder(here, Conditions.of(ask.get("where")))
            return self._planned(here, finder, things, ask)
        except ValueError as error:
            raise CheckError(str(error)) from None

    def _planned(self, here: Here, finder: Finder, things: Sequence[str], ask: Mapping[str, Any]) -> _Planned:
        index, members, target = finder.index, here.member_ids, text_of(ask.get("target"))[:255]
        make = ask.get("make") if isinstance(ask.get("make"), Mapping) else None
        if bool(target) == bool(make):
            raise PlanError("付け直す先の分類を選択")
        path = new_path(here.taxa, text_of(make.get("name")), text_of(make.get("parent"))[:255]) if make else path_of(index.by_id.get(target, ""))
        if not path:
            raise PlanError("付け直す先の分類が分類体系にない（ほかの人が変更した可能性。「更新」で取得し直す）")
        self._fits(here, path)
        found = finder.ids(things)
        looking = Relabel(here.taxa, index, members, Into(target, kind_of(path)))
        marks = self._marks(here, looking, things)
        relabel = Relabel(here.taxa, index, members, looking.into, {looking.was(m) for m in marks if m.id in found})
        plan = plan_relabel(relabel, marks, things, found, ask.get("rest") is not False)
        made = None
        if make:
            made = made_class(here.taxa, path, next((k for k, _n in plan.before(relabel).most_common(1)), ""), here.fields)
            relabel.into = made.into
            for new in plan.changes.values():
                new["class_id"] = made.into.id
        names = own_names(relabel, plan)
        taken = name_taken(relabel, names, self._read(here, MarkQuery(names=tuple(names)))) if names else ""
        if taken:
            raise PlanError(f"対象物「{taken}」が大分類「{path[0]}」に 2 つになる（選択から外すか、QGIS で先に名前を変更）")
        rows = moved_members(here.taxa, plan.members, rows_of(here.taxa), relabel.into)
        if made is not None and plan.changes:
            rows = {f"{CLASS_ROW}{made.into.id}": [None, made.row()], **rows}
        tidied = {"where": _kept(ask["where"]), "rest": ask.get("rest") is not False, "count": len(things),
                  **({"make": {"name": path[-1], "parent": text_of(make.get("parent"))[:255]}} if make else {"target": target})}
        return _Planned(here, relabel, plan, made, rows, tidied)

    @staticmethod
    def _fits(here: Here, path: Sequence[str]) -> None:
        """(A name longer than its column would be refused by the server, half way.)"""
        for records in here.managed.records:
            for role, value in (("kind", kind_of(path)), ("objectName", path[-1])):
                room = records.room(role)
                if room and len(value) > room:
                    raise PlanError(f"「{value}」は長すぎる（{room} 文字以内）")

    @staticmethod
    def _read(here: Here, query: MarkQuery) -> list[ClassMark]:
        return [m for records in here.managed.records for m in records.store.marks(query)]

    def _marks(self, here: Here, relabel: Relabel, things: Sequence[str]) -> list[ClassMark]:
        """All the records of the 対象物, and of the others of the individuals they are of."""
        marks = {m.id: m for m in self._read(here, MarkQuery(objects=tuple(things)))}
        known = {x.id: x.names for x in individuals_of(here.taxa, here.kept_members)}
        query = members_query(ThingsOf(relabel, marks.values()), things, relabel.members, known)
        if query.members:
            theirs = {m.object_id for m in self._read(here, query) if m.object_id and relabel.who(m) in query.members}
            marks.update({m.id: m for m in self._read(here, MarkQuery(objects=tuple(sorted(theirs - set(things)))))})
        return list(marks.values())

    # ---- shown before it is made ----

    def relabel_preview(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{kind, where, things, target | make, rest} (the 活動: {kind, where, records, activity}): what it would write."""
        return {"preview": self._ready(ask).shown}

    def _ready(self, ask: Mapping[str, Any]) -> _Ready:
        return self._words(ask) if _kind_of(ask) == ACTIVITY_RELABEL else self._class(ask)

    def _class(self, ask: Mapping[str, Any]) -> _Ready:
        work = self._relabeled(ask)
        shown = self._shown(work)
        said = {"things": len(work.plan.things), "moved": shown["individuals"]["moved"], "made": work.made is not None}
        detail = {"ask": work.ask, "to": {"id": work.into.id, "kind": work.into.kind}, "rest": work.ask["rest"], "seen": sorted(work.relabel.seen or ()), "members": work.plan.members,
                  "counts": shown["counts"], "made": [work.into.id] if work.made is not None else [], "said": {"relabel": said}}
        return _Ready(shown, lambda: {**({CLASSES: work.rows} if work.rows else {}), **_items(work.here, work.plan.changes, work.plan.marks)},
                      _named(shown["before"], "分類"), work.into.kind, detail)

    def _words(self, ask: Mapping[str, Any]) -> _Ready:
        """What giving some records another 活動 would write."""
        here, chosen, word = self._here(), ids_of(ask.get("records"), MOST), text_of(ask.get("activity")).strip()
        try:
            if not chosen:
                raise PlanError("付け直す記録を選択")
            if len(chosen) > MOST:
                raise PlanError(f"一度に付け直す記録は {MOST:,} 件まで")
            plan = relabel_words.planned(here, Conditions.of(ask.get("where")), chosen, word)
        except PlanError as error:
            raise CheckError(str(error)) from None
        before, changes, after = plan.before(), plan.changes(), word or relabel_words.NO_WORD
        things = len({o.object_id for o in plan.records.values()})
        shown = {"kind": ACTIVITY_RELABEL, "before": relabel_words.words_of(before), "after": after, "things": things, "same": plan.same, "gone": plan.gone,
                 "counts": _counted(len(changes)), "total": len(changes), "unlisted": relabel_words.unlisted(here, plan)[:LISTED],
                 "rules": self._rules(plan.index, lambda r: not r.activities or word in r.activities,
                                      lambda r: any(w in r.activities and (not r.kind or within(k, r.kind)) for k, w in before))}
        shown["expect"] = _expect([word, sorted((i, o.activity) for i, o in plan.records.items())])
        detail = {"ask": {"where": _kept(ask["where"]), "count": len(chosen), "activity": word}, "counts": shown["counts"],
                  "said": {"relabel": {"things": things, "moved": 0, "made": False}}}
        return _Ready(shown, lambda: _items(here, changes, plan.records), _named(shown["before"], "活動"), after, detail)

    def _shown(self, work: _Planned) -> dict[str, Any]:
        plan, relabel, taxa = work.plan, work.relabel, work.here.taxa
        before = plan.before(relabel)
        times = [t for i in plan.outside if (t := plan.marks[i].time) is not None]
        moved = {key: was["name"] for key, (was, _to) in work.rows.items() if was is not None}
        made = work.made
        words = activity_names(activities_at(taxa, path_of(made.source))[0]) if made is not None else []
        shown = {
            "kind": CLASS_RELABEL, "before": [k or NO_KIND for k, _n in before.most_common()], "after": relabel.into.kind, "things": len(plan.things), "same": plan.same, "gone": plan.gone,
            "counts": _counted(len(plan.changes)), "total": len(plan.changes),
            "deleted": sum(plan.marks[i].deleted for i in plan.changes),
            "rest": {"rows": len(plan.outside), "from": min(times, default=None), "to": max(times, default=None), "forced": plan.forced, "left": plan.left},
            "individuals": {"moved": len(moved), "names": sorted(moved.values())[:LISTED], "things": plan.others},
            "mixed": sorted(set(plan.mixed))[:LISTED],
            "made": {"name": path_of(made.into.kind)[-1], "from": made.source, "activities": words, "plan": plan_at(taxa, path_of(made.source))[0] is not None} if made else None,
        }
        new = "new" if made else relabel.into.id
        said = [shown[k] for k in ("kind", "after", "before", "things", "mixed", "made")]
        said += [sorted(moved), sorted([i, *sorted({**to, "class_id": new}.items())] for i, to in plan.changes.items())]
        rules = self._rules(relabel.index, lambda r: within(relabel.into.kind, r.kind), lambda r: bool(r.kind) and any(within(k, r.kind) for k in before))
        return {**shown, "rules": rules, "expect": _expect(said)}

    def _rules(self, index: ClassIndex, still: Callable[[Any], bool], was: Callable[[Any], bool]) -> dict[str, Any]:
        """The 通報の条件 the records met by their class (`was`) and meet no more (not `still`)."""
        source = getattr(getattr(self.config, "alert_reports", None), "rules", None)
        if source is None:
            return {"count": 0, "list": [], "why": ""}
        try:
            rules = load_rules(self.client, source, now=lambda kind, words: (index.kind(kind, ""), index.activities(words, kind)))
        except EsriError as error:
            return {"count": 0, "list": [], "why": errors.detailed(error)}
        lost = [r for r in rules if was(r) and not still(r)]
        return {"count": len(lost), "why": "",
                "list": [{"kind": kind_of(r.kind), "activities": "・".join(r.activities), "area": r.area, "note": r.note} for r in lost[:LISTED]]}

    # ---- made, carried on with, taken back ----

    def relabel(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{…preview's, reason, expect}: begun ({change}); when it would write something else than was shown, that is answered ({preview, changed})."""
        reason = self._reason(ask)
        self._free()
        ready = self._ready(ask)
        if text_of(ask.get("expect")) != ready.shown["expect"]:
            return {"preview": ready.shown, "changed": True}
        if not ready.shown["total"]:
            raise CheckError("付け直す記録なし")
        if len(layout_text(ready.detail)) > DETAIL:
            raise CheckError("一度に付け直す個体か、条件の値が多すぎる（分けて付け直す）")
        items, kind = ready.items(), ready.shown["kind"]
        change = self._made({"kind": kind, "state": CHANGE_RUNNING, "before": "\n".join(ready.before), "after": ready.after, "names": [],
                             "detail": ready.detail, "reason": reason, "rows": 0, "total": ready.shown["total"], "by": self.user, "at": self.now(), "beat": self.now()})

        def do(job: Work) -> None:
            relabel_job.keep(job, items)
            relabel_job.WRITES[kind](job)

        return self._begun(change, do, RELABELS[kind])

    def relabel_again(self, change: dict[str, Any]) -> dict[str, Any]:
        """One (or its undo) left half way gone on with."""
        action = RELABELS[change["kind"]]
        if change["state"] == CHANGE_UNDOING:
            return self._begun(change, relabel_job.undo, f"{action}-undo")
        if not change["detail"].get("prepared"):
            # (Broken off before the first row was written: what was to be done is not all kept, so it is ended here.)
            ended = {"state": CHANGE_UNDONE, "undoneBy": self.user, "undoneAt": self.now(), "total": 0}
            self.managed.changes.update(change["oid"], ended)
            return {"change": self._value({**change, **ended}, None)}
        return self._begun(change, relabel_job.WRITES[change["kind"]], action)

    def relabel_back(self, change: dict[str, Any]) -> dict[str, Any]:
        work = self._work(change)
        why = relabel_job.held(work, work.items()) if change["detail"].get("prepared") else ""
        if why:
            raise CheckError(f"元に戻すのは不可: {why}")
        change["state"] = CHANGE_UNDOING
        self.managed.changes.update(change["oid"], {"state": CHANGE_UNDOING, "beat": self.now()})
        return self._begun(change, relabel_job.undo, f"{RELABELS[change['kind']]}-undo")


def _kind_of(ask: Mapping[str, Any]) -> str:
    kind = text_of(ask.get("kind")) or CLASS_RELABEL
    if kind not in RELABELS:
        raise CheckError("その種類の付け直しは使用不可")
    return kind


def _named(names: Sequence[str], what: str) -> list[str]:
    """The classes (or the 活動) in the change's row, as many as it has room for."""
    return [*names[:NAMED], f"ほか {len(names) - NAMED} 個の{what}"] if len(names) > NAMED else list(names)


def _kept(where: Mapping[str, Any]) -> dict[str, Any]:
    """The conditions as the change keeps them (of the records asked for one by one, how many: they are its items)."""
    return {**where, **({"records": len(where["records"])} if where.get("records") else {})}


def _counted(rows: int) -> list[dict[str, Any]]:
    return [{"key": "records", "label": "観測記録", "rows": rows, "writable": True, "why": ""}]


def _expect(said: Any) -> str:
    """What it would write, in short: the page sends it back, and one that would write something else now is shown again first."""
    return hashlib.sha256(json.dumps(said, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _items(here: Here, changes: Mapping[str, Mapping[str, str]], were: Mapping[str, Any]) -> dict[str, dict[str, list]]:
    """What each record was and becomes, by 保存先."""
    out = {}
    for records in here.managed.records:
        kept = records.store.marks_kept()
        theirs = {i: {k: v for k, v in new.items() if k in kept} for i, new in changes.items() if i in records.store.oids}
        out[records.table] = {i: records.item(were[i], new) for i, new in theirs.items() if new}
    return out


__all__ = ["RELABELS", "RelabelDesk"]
