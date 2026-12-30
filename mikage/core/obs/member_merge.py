"""
個体の統合 (段階 2 of https://claude.ai/artifact/S9NjTL5i6uvkf4Q7X137kv, tsudo 2026-12-30): one individual registered twice (written two ways, or
under two classes) made one. Nothing is asked of a server here: what it makes of the classification (`plan_members`), of the 対象物
(`plan_things`: an individual is one 対象物), and of the records (`MemberShift`). core/data_manage does it.

* The kept individual stays where it is; what only the others say (諸元, photos, notes, 平面図) it says now; said differently, one is chosen.
  Their names may stay as its 別名.
* Their records are the kept one's: its 個体 ID, its name (where they were called by one of theirs), and its class where they were of the
  merged one's. What each record read stays its 判読の種別.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Collection, Iterable, Mapping, Optional, Sequence

from .candidates import candidates_of, common_kind
from .class_ids import ClassIndex, ClassMark, MarkQuery, MemberIds, plain_kind
from .class_merge import LABELS, MEMBER, Choice, Choosing, Items, joined_individual, once, rows_of
from .shift import Shift, changed_of, settled_mark
from .taxonomy import ALIAS_FIELD, SpecField, Taxon, kind_of, path_of, same_name, split_list


@dataclass(frozen=True)
class Individual:
    """A known individual: its id, name, other names, and its class (分類 ID, kind)."""
    id: str
    name: str
    aliases: tuple[str, ...] = ()
    class_id: str = ""
    kind: str = ""

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "aliases": list(self.aliases), "classId": self.class_id, "kind": self.kind}

    @classmethod
    def of_json(cls, v: Mapping[str, Any]) -> "Individual":
        return cls(v["id"], v["name"], tuple(v.get("aliases") or ()), v.get("classId") or "", v.get("kind") or "")


def individuals_of(taxa: Iterable[Taxon], kept: Optional[Iterable[str]] = None) -> list[Individual]:
    """The individuals of a classification, in its order (`kept`: the ids that have a row; one named without has another at each read)."""
    kept = set(kept) if kept is not None else None
    out = []
    for t in taxa:
        for name in t.members or []:
            m = t.member(name)
            if m.id and (kept is None or m.id in kept):
                out.append(Individual(m.id, name, tuple(split_list((m.specs or {}).get(ALIAS_FIELD, ""))), t.id or "", kind_of(t.path)))
    return out


def refusal(known: Mapping[str, Individual], sources: Sequence[str], target: str) -> str:
    """Why individuals (個体 IDs) cannot be made one ("" when they can)."""
    if target not in known or any(i not in known for i in sources):
        return "選んだ個体が分類体系にない（ほかの人が変更した可能性。「更新」で取得し直す）"
    if not sources or target in sources or len(set(sources)) != len(sources):
        return "統合する個体を 2 つ以上選択"
    root = path_of(known[target].kind)[0]
    other = next((known[i] for i in sources if path_of(known[i].kind)[0] != root), None)
    return f"大分類が違う個体は統合不可（「{other.name}」は{path_of(other.kind)[0]}、「{known[target].name}」は{root}）" if other else ""


@dataclass
class MemberPlan:
    """What it makes of a classification."""
    items: Items = field(default_factory=dict)
    members: dict[str, str] = field(default_factory=dict)
    choices: list[Choice] = field(default_factory=list)
    kept: Optional[Individual] = None
    gone: tuple[Individual, ...] = ()


def plan_members(taxa: Sequence[Taxon], sources: Sequence[str], target: str, chosen: Optional[Mapping[str, str]] = None, keep_names: bool = True,
                 fields: Sequence[SpecField] = (), kept: Optional[Iterable[str]] = None) -> MemberPlan:
    """The individuals `sources` made one with `target` (個体 IDs); as class_merge.plan_merge. ValueError: `refusal`."""
    known = {x.id: x for x in individuals_of(taxa, kept)}
    why = refusal(known, sources, target)
    if why:
        raise ValueError(why)
    rows, kept_one = rows_of(taxa), known[target]
    row, others = rows[f"{MEMBER}{target}"], [(known[i], rows[f"{MEMBER}{i}"]) for i in sources]
    out, choosing = row, Choosing(chosen or {})
    for _who, other in others:
        out = joined_individual(out, other)
    specs = _joined_specs(kept_one, row, others, choosing, {f.name for f in fields if f.type == "list"})
    aliases = split_list((out.get("specs") or {}).get(ALIAS_FIELD, "")) + [x.name for x, _r in others if keep_names]
    aliases = [a for a in once(aliases, same_name) if same_name(a) != same_name(kept_one.name)]
    out = {**out, "specs": {**specs, **({ALIAS_FIELD: "、".join(aliases)} if aliases else {})}}
    if not out["specs"]:
        del out["specs"]
    plan = choosing.one(f"{target}|plan", kept_one.name, LABELS["plan"], (target, kept_one.name), row.get("plan"),
                        [((x.id, x.name), r.get("plan")) for x, r in others], False)
    items = {f"{MEMBER}{target}": [row, out if plan is None else {**out, "plan": plan}], **{f"{MEMBER}{x.id}": [r, None] for x, r in others}}
    return MemberPlan(items, dict.fromkeys(sources, target), choosing.choices, kept_one, tuple(x for x, _r in others))


def _joined_specs(kept: Individual, row: Mapping[str, Any], others: Sequence[tuple[Individual, Mapping[str, Any]]], choosing: Choosing,
                  lists: Collection[str]) -> dict[str, str]:
    """The kept individual's 諸元 (別名 aside), what only the others say with them."""
    def said(r: Mapping[str, Any], name: str) -> Any:
        value = (r.get("specs") or {}).get(name)
        return split_list(value or "") if name in lists else value

    out = {k: v for k, v in (row.get("specs") or {}).items() if k != ALIAS_FIELD}
    for name in once(n for _who, r in others for n in r.get("specs") or {} if n != ALIAS_FIELD):
        value = choosing.one(f"{kept.id}|spec:{name}", kept.name, name, (kept.id, kept.name), said(row, name),
                             [((x.id, x.name), said(r, name)) for x, r in others], name in lists)
        if value is not None:
            out[name] = "、".join(value) if isinstance(value, list) else value
    return out


# ---- the 対象物 --------------------------------------------------------------------------------------------------

@dataclass
class ThingPlan:
    """The 対象物 of individuals made one."""
    #: OBJECT_ID → the one it becomes.
    things: dict[str, str] = field(default_factory=dict)
    #: The 対象物 left as they are: some of their records are of another individual.
    mixed: list[str] = field(default_factory=list)
    #: The images with records of two of them (a ship is not at two places): {IMAGE_ID: the names they were recorded by}.
    twice: dict[str, list[str]] = field(default_factory=dict)


def plan_things(marks: Iterable[ClassMark], shift: "MemberShift") -> ThingPlan:
    """The 対象物 of `marks` (every record of each) made one: the kept individual's of the most records."""
    by_thing: dict[str, list[ClassMark]] = {}
    for m in marks:
        if m.object_id:
            by_thing.setdefault(m.object_id, []).append(m)
    out = ThingPlan()
    ours: dict[str, list[ClassMark]] = {}
    for thing, rows in by_thing.items():
        whose = [shift.who(m) for m in rows]
        if not any(whose):
            continue
        if any(m.member_id and not who for m, who in zip(rows, whose)):
            out.mixed.append(next(m.object_name for m, who in zip(rows, whose) if who) or thing)
        else:
            ours[thing] = rows
    if len(ours) < 2:
        return out

    def weight(thing: str) -> tuple:
        rows = ours[thing]
        return (not any(shift.who(m) == shift.kept.id for m in rows), -sum(1 for m in rows if not m.deleted), thing)

    first = min(ours, key=weight)
    out.things = {thing: first for thing in ours if thing != first}
    at: dict[str, dict[str, str]] = {}
    for thing, rows in ours.items():
        for m in rows:
            if m.image and not m.deleted:
                at.setdefault(m.image, {})[thing] = m.object_name
    out.twice = {image: sorted(set(names.values())) for image, names in at.items() if len(names) > 1}
    return out


# ---- the records --------------------------------------------------------------------------------------------------

class MemberShift(Shift):
    """What it makes of the records: their 個体 ID, 対象物, name, class and 候補の種別."""

    def __init__(self, now: ClassIndex, ids: MemberIds, kept: Individual, gone: Sequence[Individual], things: Optional[Mapping[str, str]] = None):
        self.now, self.known, self.kept = now, ids, kept
        self.gone = {x.id: x for x in gone}
        self.members = dict.fromkeys(self.gone, kept.id)
        self.things = things or {}
        self.root = (path_of(kept.kind) or [""])[0]
        self._names = {same_name(n) for x in gone for n in x.names}
        #: The kept one's class as it is called now.
        self.class_kind = plain_kind(now.kind(kept.kind, kept.class_id))

    def called(self) -> str:
        return self.kept.name

    def who(self, mark: ClassMark) -> str:
        """Which of the individuals a record is of (by its 個体 ID; without one, by its name as when it is saved); "" none."""
        found = self.known.now(mark.member_id) or self.known.find(mark.object_name, self.now.kind(mark.kind, mark.class_id))
        return found if found in self.gone or found == self.kept.id else ""

    def query(self) -> MarkQuery:
        ours, former = (*self.gone, self.kept.id), self.known.former
        return MarkQuery(members=(*ours, *former.members_became(ours)), names=tuple(dict.fromkeys(n for x in self.gone.values() for n in x.names)),
                         candidates_of=(self.root,), objects=tuple(dict.fromkeys([*self.things, *former.things_became(self.things.values())])))

    def of(self, mark: ClassMark) -> dict[str, str]:
        who, out = self.who(mark), {}
        if mark.object_id in self.things:
            out["object_id"] = self.things[mark.object_id]
        was = plain_kind(self.now.kind(mark.kind, mark.class_id))
        if who:
            out |= {"member_id": self.kept.id}
            # (A record of the merged one's 対象物 without an individual of its own is called as the rest of it.)
            out |= {"object_name": self.kept.name} if same_name(mark.object_name) in self._names else {}
            out |= self._class(self.gone[who], was, mark) if who in self.gone else {}
        candidates = candidates_of(mark.candidates)
        if any(c.member_id in self.gone for c in candidates):
            moved = [replace(c, member_id=self.kept.id, member=self.kept.name, kind=self.class_kind, class_id=self.now.class_id(self.class_kind) if c.class_id else "")
                     if c.member_id in self.gone else c for c in candidates]
            open_ = was == common_kind([replace(c, kind=self.now.kind(c.kind, c.class_id)) for c in candidates])
            out |= settled_mark(mark, was, out.get("kind", mark.kind), moved, open_)
            out["class_id"] = self.now.class_id(out["kind"])
        return changed_of(mark, out)

    def _class(self, one: Individual, was: str, mark: ClassMark) -> dict[str, str]:
        """The class a record of a merged individual becomes: the kept one's, where it was the merged one's (or one above it)."""
        theirs = plain_kind(self.now.kind(one.kind, one.class_id))
        if not was or was == self.class_kind or path_of(theirs)[:len(path_of(was))] != path_of(was):
            return {}
        return {"kind": self.class_kind, "class_id": self.now.class_id(self.class_kind), "read_kind": mark.read_kind or was}


__all__ = ["Individual", "MemberPlan", "MemberShift", "ThingPlan", "individuals_of", "plan_members", "plan_things", "refusal"]
