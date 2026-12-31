"""
The kinds of merges 「データ管理」 makes, each what the desk and the job ask of it: what it makes of the classification and of the records
(worked out in core/obs: class_merge.py, member_merge.py, activity_merge.py), and what the page shows of it. A kind more is a `ChangeKind`
more in `KINDS`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from ..dashboard_text import layout_text, text_of
from ..obs.api import (
    ACTIVITY_MERGE, CLASS_MERGE, MEMBER_MERGE, VALUES_MAX, ActivityShift, ClassIndex, FormerNames, Individual, MarkQuery, MemberIds, MemberPair, MemberShift,
    NamePair, RecordShift, Shift, SpecField, Taxon, ThingPair, WordPair, activity_names, individuals_of, kind_of, merged_later, plan_members, plan_merge, plan_things, plan_words, rows_of, shifted, store_vocabulary,
    taxa_of,
)
from .records import Managed

#: The most made one at once.
MOST = 50


class PlanError(ValueError):
    """A merge that cannot be made: why."""


@dataclass
class Plan:
    """A merge worked out, nothing written."""
    #: What is asked, tidied (kept with the change: worked out again when its rows were not all kept).
    ask: dict[str, Any]
    #: What became what, in words.
    before: list[str]
    after: str
    #: The classification's rows that change ({key: [before, after]}).
    items: dict[str, list]
    shift: Shift
    #: What the shift is made of again (TBL_DATA_CHANGE.DETAIL), with `names`.
    detail: dict[str, Any]
    names: list = field(default_factory=list)
    choices: Sequence[Any] = ()
    #: What the page shows besides.
    said: dict[str, Any] = field(default_factory=dict)


@dataclass
class Here:
    """What a merge is worked out with: the classification and its records, read now."""
    managed: Managed
    config: Any
    taxa: list[Taxon]
    #: (While a change is made or taken back: without its own.)
    former: FormerNames

    @property
    def fields(self) -> list[SpecField]:
        return self.managed.taxonomy.load_fields() or self.vocabulary.spec_fields

    @property
    def vocabulary(self) -> Any:
        return store_vocabulary(self.managed.records[0].config, self.config.observation_vocabulary)

    @property
    def kept_members(self) -> set[str]:
        """The 個体 IDs that have a row in the table of the individuals."""
        return set(self.managed.taxonomy.member_oids)

    @property
    def member_ids(self) -> MemberIds:
        return MemberIds(self.taxa, self.fields, self.kept_members, self.former)


@dataclass(frozen=True)
class ChangeKind:
    """A kind of merge: `plan` what is asked worked out (PlanError: why not); `shift` its shift again, of what the change keeps."""
    key: str
    #: Its name in the 監査ログ (`…-undo` when it is taken back).
    action: str
    plan: Callable[[Here, Mapping[str, Any]], Plan]
    shift: Callable[[Here, Mapping[str, Any], Sequence[Any]], Shift]
    #: Why it is not taken back now ("" it is): something made of it since.
    held: Callable[[Mapping[str, Any], Mapping[str, Any], Sequence[Mapping[str, Any]]], str] = lambda _change, _rows, _later: ""


def ids_of(value: Any, most: int = MOST) -> list[str]:
    """What the page says as a list of ids (or words), each once; one more than `most` at the longest."""
    return list(dict.fromkeys(text_of(v).strip()[:255] for v in value if text_of(v).strip()))[:most + 1] if isinstance(value, (list, tuple)) else []


def _asked(ask: Mapping[str, Any], what: str) -> tuple[list[str], str, dict[str, str]]:
    sources, target = ids_of(ask.get("sources")), text_of(ask.get("target")).strip()[:255]
    if len(sources) > MOST:
        raise PlanError(f"一度に統合する{what}は {MOST} 個以下で指定")
    chosen = ask.get("choices")
    return sources, target, {str(k): str(v) for k, v in chosen.items()} if isinstance(chosen, dict) else {}


def _fitting(*values: Any) -> None:
    if sum(len(layout_text(v)) for v in values) > VALUES_MAX:
        raise PlanError("一度に統合する数が多すぎる（分けて統合）")


# ---- 分類 -------------------------------------------------------------------------------------------------

def _plan_classes(here: Here, ask: Mapping[str, Any]) -> Plan:
    sources, target, chosen = _asked(ask, "分類")
    keep = ask.get("keepNames") is not False
    plan = plan_merge(here.taxa, sources, target, chosen, keep, here.fields)
    # (Whether the classification of before and after can be written too: a name twice.)
    after = ClassIndex(taxa_of(shifted(rows_of(here.taxa), plan.items).rows), here.former)
    # (Individuals of one name in two of the classes are made one with them.)
    pairs = [*plan.pairs, *(_member_pair(x, plan.members[x.id]) for x in individuals_of(here.taxa, here.kept_members) if x.id in plan.members)]
    _fitting([p.to_json() for p in pairs], plan.members)
    by_id = {t.id: kind_of(t.path) for t in here.taxa}
    said = {"below": dict(zip(("joined", "moved"), plan.below)), "individuals": dict(zip(("joined", "moved"), plan.individuals))}
    return Plan({"sources": sources, "target": target, "choices": chosen, "keepNames": keep, "together": ask.get("together") is True},
                [by_id[i] for i in sources], by_id[target], plan.items, RecordShift(ClassIndex(here.taxa, here.former), after, plan.pairs, plan.members),
                {"members": plan.members, "gone": list(plan.gone)}, pairs, plan.choices, said)


def _class_shift(here: Here, detail: Mapping[str, Any], names: Sequence[Any]) -> Shift:
    """(With the classes as they are: the merged ones there still, or not.)"""
    gone = set(detail["gone"])
    after = ClassIndex([t for t in here.taxa if t.id not in gone], here.former)
    return RecordShift(ClassIndex(here.taxa, here.former), after, [p for p in names if isinstance(p, NamePair)], detail["members"])


def _class_held(change: Mapping[str, Any], rows: Mapping[str, Any], _later: Sequence[Mapping[str, Any]]) -> str:
    return "" if f"C:{change['detail']['ask']['target']}" in rows else f"「{change['after']}」は今の分類体系にない（あとの統合を先に元に戻す）"


# ---- 個体 -------------------------------------------------------------------------------------------------

def _called(x: Individual) -> str:
    return f"{x.name}（{x.kind}）"


def _member_pair(x: Individual, to: str) -> MemberPair:
    return MemberPair(x.id, to, x.names, x.kind)


def _plan_members(here: Here, ask: Mapping[str, Any]) -> Plan:
    sources, target, chosen = _asked(ask, "個体")
    keep = ask.get("keepNames") is not False
    plan = plan_members(here.taxa, sources, target, chosen, keep, here.fields, here.kept_members)
    index, ids = ClassIndex(here.taxa, here.former), here.member_ids
    whose = MemberShift(index, ids, plan.kept, plan.gone)
    things, mixed, twice = {}, [], {}
    for records in here.managed.records:
        ours = {m.object_id for m in records.store.marks(whose.query()) if m.object_id and whose.who(m)}
        found = plan_things(records.store.marks(MarkQuery(objects=tuple(sorted(ours)))) if ours else (), whose)
        things, mixed, twice = {**things, **found.things}, [*mixed, *found.mixed], {**twice, **found.twice}
    pairs = [*(_member_pair(x, target) for x in plan.gone), *(ThingPair(was, now) for was, now in things.items())]
    _fitting([p.to_json() for p in pairs])
    said = {"things": {"joined": len(things), "mixed": sorted(set(mixed))[:20]},
            "twice": {"images": len(twice), "list": [{"image": i, "names": names} for i, names in sorted(twice.items())[:20]]} if twice else None}
    return Plan({"sources": sources, "target": target, "choices": chosen, "keepNames": keep}, [_called(x) for x in plan.gone], _called(plan.kept), plan.items,
                MemberShift(index, ids, plan.kept, plan.gone, things),
                {"kept": plan.kept.to_json(), "merged": [x.to_json() for x in plan.gone]}, pairs, choices=plan.choices, said=said)


def _member_shift(here: Here, detail: Mapping[str, Any], names: Sequence[Any]) -> Shift:
    return MemberShift(ClassIndex(here.taxa, here.former), here.member_ids, Individual.of_json(detail["kept"]), [Individual.of_json(x) for x in detail["merged"]],
                       {p.before: p.after for p in names if isinstance(p, ThingPair)})


def _member_held(change: Mapping[str, Any], rows: Mapping[str, Any], _later: Sequence[Mapping[str, Any]]) -> str:
    return "" if f"M:{change['detail']['ask']['target']}" in rows else f"「{change['after']}」は今の分類体系にない（あとの統合を先に元に戻す）"


# ---- 活動 -------------------------------------------------------------------------------------------------

def _plan_words(here: Here, ask: Mapping[str, Any]) -> Plan:
    sources, target, _chosen = _asked(ask, "活動")
    root = text_of(ask.get("root")).strip()
    plan = plan_words(here.taxa, sources, target, root)
    room = min((n for n in (r.room("activity") for r in here.managed.records) if n), default=0)
    if room and len(target) > room:
        raise PlanError(f"「{target}」は長すぎる（活動は {room} 文字以内）")
    said = {"root": root, "classes": list(plan.classes), "settings": [w for w in sources if w in activity_names(here.vocabulary.activities)]}
    return Plan({"sources": sources, "target": target, "root": root}, sources, f"{target}（{root}）" if root else target, plan.items,
                ActivityShift(ClassIndex(here.taxa, here.former), sources, target, root), {}, list(plan.pairs), said=said)


def _word_shift(here: Here, detail: Mapping[str, Any], _names: Sequence[Any]) -> Shift:
    ask = detail["ask"]
    return ActivityShift(ClassIndex(here.taxa, here.former), ask["sources"], ask["target"], ask["root"])


def _word_held(change: Mapping[str, Any], _rows: Mapping[str, Any], later: Sequence[Mapping[str, Any]]) -> str:
    ask = change["detail"]["ask"]
    into = merged_later(ask["target"], ask["root"], [[p for p in c["names"] if isinstance(p, WordPair)] for c in later])
    return f"「{ask['target']}」はあとで「{into}」に統合（あとの統合を先に元に戻す）" if into else ""


KINDS: dict[str, ChangeKind] = {k.key: k for k in (
    ChangeKind(CLASS_MERGE, "class-merge", _plan_classes, _class_shift, _class_held),
    ChangeKind(MEMBER_MERGE, "member-merge", _plan_members, _member_shift, _member_held),
    ChangeKind(ACTIVITY_MERGE, "activity-merge", _plan_words, _word_shift, _word_held),
)}


__all__ = ["ChangeKind", "Here", "KINDS", "MOST", "Plan", "PlanError"]
