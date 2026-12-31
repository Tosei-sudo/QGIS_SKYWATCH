"""
記録の付け直し (tsudo 2026-12-31, the design https://claude.ai/artifact/BcW2ZRJLjSYpAhVxZacmaW): the 対象物 chosen given another class, the class
they had staying as it is (a merge does away with it: class_merge.py). Nothing is asked of a server here: which records change (`plan_relabel`), what
each becomes (`Relabel.of`), the new class made of the one they had (`made_class`). core/data_manage finds the records, and writes.

* A 対象物 is given a class whole: its records that were not looked for too, unless it is said not to. Always whole where the 大分類 changes
  (one 対象物 is of one), and where it is a registered individual, which moves to the class with all its records.
* A 対象物 with the records of two individuals is left: which of them it is, is to be said first.
* What each record read stays its 判読の種別, where it was read as another class than the one it was of.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Collection, Iterable, Mapping, Optional, Sequence

from .class_ids import ClassIndex, ClassMark, MarkQuery, MemberIds, plain_kind
from .class_merge import MEMBER
from .parts import plan_at
from .same_thing import root_of
from .shift import changed_of
from .taxonomy import SpecField, Taxon, activities_at, inherited_fields, kind_of, name_label_of, new_class_id, path_of, same_name, segment_name
from .thing_title import NAMELESS


@dataclass(frozen=True)
class Into:
    """The class they are given (`kind`: its path)."""
    id: str
    kind: str


class Relabel:
    """What a record becomes. `seen`: the classes of the records that were looked for (None: any)."""

    def __init__(self, taxa: Iterable[Taxon], index: ClassIndex, members: MemberIds, into: Into, seen: Optional[Collection[str]] = None):
        self.index, self.members, self.into, self.seen = index, members, into, seen
        self._called = {(t.path[0], t.path[-1]) for t in taxa if t.path}

    def was(self, m: ClassMark) -> str:
        """The class a record is of now, as it is read."""
        return plain_kind(self.index.kind(m.kind, m.class_id))

    def who(self, m: ClassMark) -> str:
        """The 個体 ID of the individual a record is of ("" none that is registered)."""
        return self.members.find(m.object_name, self.was(m), m.member_id)

    def after_class(self, name: str, kind: str) -> bool:
        """Whether a 対象物 is called after its class (same_thing.after_class)."""
        path = path_of(kind)
        return name == NAMELESS or name in path or bool(path) and (path[0], name) in self._called and not self.members.find(name, kind)

    def of(self, m: ClassMark) -> dict[str, str]:
        """What changes of a record ({}: it is of the class already)."""
        was = self.was(m)
        if was == self.into.kind:
            return {}
        out = {"kind": self.into.kind, "class_id": self.into.id, "candidates": "", "read_kind": m.read_kind, "object_name": m.object_name}
        if self.seen is not None and was not in self.seen:
            # (Read as another class than those that are given one now, as a ship in SAR is 「船舶」: that is still what was read. Without a
            # 判読の種別 a record was read as the class it is of.)
            out["read_kind"] = m.read_kind or was
        elif m.read_kind and plain_kind(self.index.kind(m.read_kind, "")) == was:
            out["read_kind"] = self.into.kind
        if m.object_name and self.after_class(m.object_name, was):
            out["object_name"] = path_of(self.into.kind)[-1]
        return changed_of(m, out)


# ---- which of them --------------------------------------------------------------------------------------------

@dataclass
class RelabelPlan:
    """What a 付け直し changes."""
    #: {record id: what changes of it}, and the records as they are.
    changes: dict[str, dict[str, str]] = field(default_factory=dict)
    marks: dict[str, ClassMark] = field(default_factory=dict)
    #: Of these, those that were not looked for.
    outside: set[str] = field(default_factory=set)
    #: How many records that were not looked for are left as they are.
    left: int = 0
    #: The 対象物 chosen that change, those of the class already, those with no record that is looked for (any more: somebody gave them another class since
    #: they were listed, and they are left), those given it whole though only what was looked for was asked.
    things: list[str] = field(default_factory=list)
    same: int = 0
    gone: int = 0
    forced: int = 0
    #: 対象物 of an individual chosen that were not chosen themselves.
    others: int = 0
    #: The names of the 対象物 left as they have two individuals' records.
    mixed: list[str] = field(default_factory=list)
    #: The individuals (個体 IDs) of those that change.
    members: list[str] = field(default_factory=list)

    def before(self, relabel: Relabel) -> Counter:
        """The classes they had, with how many records."""
        return Counter(relabel.was(self.marks[i]) for i in self.changes)


class ThingsOf:
    """The 対象物 of the records read, and the individuals they are of."""

    def __init__(self, relabel: Relabel, marks: Iterable[ClassMark]):
        self.relabel = relabel
        self.things: dict[str, list[ClassMark]] = {}
        for m in {m.id: m for m in marks}.values():
            if m.object_id:
                self.things.setdefault(m.object_id, []).append(m)
        self.who = {m.id: relabel.who(m) for marks in self.things.values() for m in marks}
        self.individuals = {i: self._individuals(marks) for i, marks in self.things.items()}
        self.of_member: dict[str, list[str]] = {}
        for i, members in self.individuals.items():
            for w in members:
                self.of_member.setdefault(w, []).append(i)

    def _individuals(self, marks: Sequence[ClassMark]) -> set[str]:
        # (A record deleted as it was another's says nothing, beside those there are.)
        there = [m for m in marks if not m.deleted] or marks
        return {w for m in there if (w := self.who[m.id])}

    def name(self, thing: str) -> str:
        marks = self.things[thing]
        return next((m.object_name for m in marks if self.who[m.id]), "") or marks[0].object_name or marks[0].kind


def members_query(things: ThingsOf, chosen: Iterable[str], members: MemberIds, names: Mapping[str, Sequence[str]]) -> MarkQuery:
    """The records of the individuals the chosen 対象物 are of, wherever they are (`names`: what each individual goes by)."""
    ids = list(dict.fromkeys(w for i in chosen for w in sorted(things.individuals.get(i, ()))))
    return MarkQuery(members=tuple([*ids, *members.former.members_became(ids)]), names=tuple(dict.fromkeys(n for w in ids for n in names.get(w, ()))))


def plan_relabel(relabel: Relabel, marks: Iterable[ClassMark], chosen: Sequence[str], found: Collection[str], rest: bool = True) -> RelabelPlan:
    """
    The 対象物 `chosen` given the class. `marks`: all the records of these, and of the 対象物 of the individuals they are of; `found`: the records that
    were looked for; `rest`: the others too.
    """
    things, out = ThingsOf(relabel, marks), RelabelPlan()
    root = root_of(relabel.into.kind)
    done: set[str] = set()

    def change(ms: Iterable[ClassMark], whole: bool) -> bool:
        any_ = False
        for m in ms:
            new = relabel.of(m)
            if not new:
                continue
            if m.id not in found and not whole:
                out.left += 1
                continue
            out.changes[m.id], out.marks[m.id], any_ = new, m, True
            if m.id not in found:
                out.outside.add(m.id)
        return any_

    chosen = list(dict.fromkeys(chosen))
    wanted = [i for i in chosen if any(m.id in found for m in things.things.get(i, ()))]
    out.gone = len(chosen) - len(wanted)
    for i in wanted:
        members = things.individuals[i]
        if len(members) > 1 or any(len(things.individuals[t]) > 1 for w in members for t in things.of_member[w]):
            out.mixed.append(things.name(i))
            continue
        who = next(iter(members), "")
        ms = [m for m in things.things[i] if things.who[m.id] in ("", who)]
        whole = bool(who) or any(was and root_of(was) != root for was in map(relabel.was, ms))
        changed = moved = change(ms, rest or whole)
        for t in things.of_member.get(who, ()):
            if t not in wanted and t not in done and change((m for m in things.things[t] if things.who[m.id] in ("", who)), True):
                out.others += 1
                moved = True
            done.add(t)
        if who and moved and who not in out.members:
            out.members.append(who)
        if not changed:
            out.same += 1
            continue
        out.things.append(i)
        out.forced += whole and any(m.id in out.outside for m in ms)
    return out


def own_names(relabel: Relabel, plan: RelabelPlan) -> dict[str, set[str]]:
    """The names of their own of the 対象物 given another 大分類 (no individual's), with whose they are: a name is one 対象物's in a 大分類."""
    root, out = root_of(relabel.into.kind), {}
    for i in plan.changes:
        m, was = plan.marks[i], relabel.was(plan.marks[i])
        if m.object_name and not m.deleted and root_of(was) != root and not relabel.after_class(m.object_name, was) and not relabel.who(m):
            out.setdefault(m.object_name, set()).add(m.object_id)
    return out


def name_taken(relabel: Relabel, names: Mapping[str, Collection[str]], marks: Iterable[ClassMark]) -> str:
    """A name of `names` (own_names) that another 対象物 of the 大分類 has, of the records `marks` called so; "" none."""
    root = root_of(relabel.into.kind)
    taken = {m.object_name for m in marks if not m.deleted and m.object_id not in names.get(m.object_name, ()) and root_of(relabel.was(m)) == root}
    return next((n for n, things in names.items() if len(things) > 1 or n in taken), "")


def moved_members(taxa: Sequence[Taxon], members: Iterable[str], rows: Mapping[str, Mapping[str, Any]], into: Into) -> dict[str, list]:
    """The rows (class_merge.rows_of) of the individuals that move to the class. ValueError: it has one of that name, or two of them have one name."""
    there = next((t for t in taxa if t.id == into.id), None)
    named = {same_name(n): n for n in (there.members or [] if there is not None else ())}
    at, out = len(named), {}
    for i in members:
        key = f"{MEMBER}{i}"
        row = rows.get(key)
        if row is None or row["of"] == into.id:
            continue
        if same_name(row["name"]) in named:
            raise ValueError(f"個体「{row['name']}」が「{into.kind}」に 2 つになる（先に「個体の統合」で 1 つにするか、選択から外す）")
        named[same_name(row["name"])] = row["name"]
        at += 1
        out[key] = [dict(row), {**row, "of": into.id, "at": at}]
    return out


# ---- the class made -------------------------------------------------------------------------------------------

@dataclass
class MadeClass:
    """A class made for them, with what the class most of them had says and its new place does not."""
    taxon: Taxon
    #: Its place among the rows (class_merge.rows_of).
    at: float
    #: The class it is made of ("" none).
    source: str = ""

    @property
    def into(self) -> Into:
        return Into(self.taxon.id or "", kind_of(self.taxon.path))

    def row(self) -> dict[str, Any]:
        return {**{k: v for k, v in self.taxon.to_json().items() if k not in ("id", "members")}, "at": self.at}


def new_path(taxa: Sequence[Taxon], name: str, parent: str) -> list[str]:
    """The path of a class of a name under another (分類 ID; "": a 大分類). ValueError: why there cannot be one."""
    above = next((t for t in taxa if t.id == parent), None)
    if parent and above is None:
        raise ValueError("上の分類が分類体系にない（ほかの人が変更した可能性。「更新」で取得し直す）")
    name = segment_name(name)
    if not name:
        raise ValueError("新しい分類の名前を入力")
    path = [*(above.path if above is not None else ()), name]
    twin = next((t for t in taxa if t.path[:-1] == path[:-1] and same_name(t.path[-1]) == same_name(name)), None)
    if twin is not None:
        raise ValueError(f"「{kind_of(twin.path)}」はもうある（「今ある分類から選ぶ」で選択）")
    return path


def made_class(taxa: Sequence[Taxon], path: Sequence[str], source: str, base: Sequence[SpecField] = ()) -> MadeClass:
    """
    A class at `path`, made of the class `source` (a kind; "" none): its 活動, what its individuals' names are called, its 平面図 and its 諸元の項目, where
    the class above does not say the same. Not what is that class's own: its 諸元, 別名 and photos. It comes just after `source` beside it, else last.
    """
    out = MadeClass(Taxon(list(path), id=new_class_id()), len(taxa))
    of = next((t for t in taxa if source and kind_of(t.path) == source), None)
    if of is None:
        return out
    taxa, above, t = list(taxa), list(path[:-1]), out.taxon
    beside = of.path[:-1] == above
    words, label, plan = activities_at(taxa, of.path)[0], name_label_of(taxa, of.path), plan_at(taxa, of.path)[0]
    t.activities = words if words and words != activities_at(taxa, above)[0] else None
    t.name_label = label if label and label != name_label_of(taxa, above) else None
    t.plan = plan if plan is not None and plan != plan_at(taxa, above)[0] else None
    had = {x.field.name: x.field for x in inherited_fields(base, taxa, [*of.path, ""])}
    gets = {x.field.name: x.field for x in inherited_fields(base, taxa, list(path))}
    fields = [f for name, f in had.items() if gets.get(name) != f]
    fields += [SpecField(name, off=True) for name in gets if name not in had] if beside else []
    t.fields = [replace(f) for f in fields] or None
    return MadeClass(t, taxa.index(of) + 1 if beside else len(taxa), source)


__all__ = ["Into", "MadeClass", "Relabel", "RelabelPlan", "ThingsOf", "made_class", "members_query", "moved_members", "name_taken", "new_path", "own_names", "plan_relabel"]
