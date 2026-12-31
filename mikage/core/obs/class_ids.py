"""
分類 ID と個体 ID の記録への付け方 (tsudo 2026-12-01: 「個体テーブルはIDがあるのに分類がないのはなぜ？」
「やりましょうか」; design https://claude.ai/artifact/2TiXVDMMGUUH9HmeJEcLj5).

A record keeps the id of its kind's class (CLASS_ID) beside the kind's text
(KIND), and the id of the known individual its 対象物の名前 names (MEMBER_ID).
The text stays what people and
the dashboards read, kept to the class's path now (a rename rewrites it).

- `ClassIndex.kind`: how a record is read: its kind when that is a class
  now; else (a path no longer any class's: a rename not written to it, or
  written by an older plugin) its class's path now, found by its id; else
  what a class of that id or path became (前の名前の読み替え, former_names.py:
  merged into another, renamed before it had ids). An empty kind is never
  read from the id (an older plugin cleared it).
- `ClassIndex.class_id` / `MemberIds.find`: the ids a record is saved with.
- `plan_sync`: 「記録の種別をそろえる」: the records whose ids
  are missing or whose kind is an old path, and what they become.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Optional, Sequence

from .activities import activity_names
from .candidates import KindCandidate, candidates_json, candidates_of, resolved, with_ids
from .former_names import NO_NAMES, FormerNames, MemberPair
from .parts import PlanOf
from .taxonomy import SpecField, Taxon, default_member_id, kind_of, member_names, path_of, same_name, within


@dataclass(frozen=True)
class ClassMark:
    """What a record says of its class: its kind, 分類 ID, 対象物の名前 and 個体 ID."""
    id: str
    kind: str
    class_id: str = ""
    object_name: str = ""
    member_id: str = ""
    #: 判読の種別 (READ_KIND, 2026-12-05): renamed with the kind when it was the same path (the class renamed, not re-read).
    read_kind: str = ""
    #: 候補の種別 (KIND_CANDIDATES, 2026-12-10) as kept (JSON): their paths made the classes' now and their ids given too.
    candidates: str = ""
    #: The 対象物 it is of (another when two individuals are made one), and whether it is deleted (marked).
    object_id: str = ""
    deleted: bool = False
    activity: str = ""
    #: The image it is of, and when it was taken (when the record was made, for one of no time): told, never changed.
    image: str = ""
    time: Optional[float] = None


@dataclass(frozen=True)
class MarkQuery:
    """Which records' marks are asked (any of these): what a merge is about (class_merge.py, member_merge.py, activity_merge.py)."""
    #: Of these classes or below them: by 種別, 判読の種別 or 分類 ID.
    kinds: tuple[str, ...] = ()
    class_ids: tuple[str, ...] = ()
    #: Of these individuals.
    members: tuple[str, ...] = ()
    #: With 候補の種別, of these 大分類.
    candidates_of: tuple[str, ...] = ()
    #: Called so (対象物の名前).
    names: tuple[str, ...] = ()
    #: These records; the records of these 対象物.
    ids: tuple[str, ...] = ()
    objects: tuple[str, ...] = ()
    #: Of these 活動.
    activities: tuple[str, ...] = ()

    def matches(self, m: ClassMark) -> bool:
        kinds = [path_of(k) for k in self.kinds]
        return (any(k and within(k, p) for p in kinds for k in (m.kind, m.read_kind)) or m.class_id in self.class_ids or m.member_id in self.members
                or bool(m.candidates) and any(path_of(m.kind)[:1] == path_of(r) for r in self.candidates_of) or m.object_name in self.names
                or m.id in self.ids or m.object_id in self.objects or m.activity in self.activities)


#: What `relabel` sets of a record, as ClassMark names them, and the attribute's role in a store's `fields`.
MARK_ROLES = {"kind": "kind", "class_id": "classId", "member_id": "memberId", "read_kind": "readKind", "review_state": "reviewState",
              "candidates": "candidates", "object_name": "objectName", "object_id": "objectId", "activity": "activity"}


def plain_kind(kind: str) -> str:
    """A kind as a class's path is written (`A>B` → `A > B`)."""
    return kind_of(path_of(kind or ""))


class ClassIndex:
    """A classification's classes by kind and by id (`former`: what they were called before)."""

    def __init__(self, taxa: Iterable[Taxon], former: FormerNames = NO_NAMES):
        self.by_kind: dict[str, str] = {}
        self.by_id: dict[str, str] = {}
        self.former = former
        #: The 活動 each 大分類's classes name.
        self.words: dict[str, set[str]] = {}
        for t in taxa:
            if t.activities and t.path:
                self.words.setdefault(t.path[0], set()).update(activity_names(t.activities))
            if t.id:
                k = kind_of(t.path)
                self.by_kind.setdefault(k, t.id)
                self.by_id.setdefault(t.id, k)

    def class_id(self, kind: str) -> str:
        """The id of a kind's class ('' when it is no class, nor the former name of one)."""
        if not (kind or "").strip():
            return ""
        return self.by_kind.get(plain_kind(kind)) or self.by_kind.get(self.former.kind_now(kind, self.by_kind), "")

    def kind(self, kind: str, class_id: str) -> str:
        """The kind a record (or area) is read as: its own when that is a class (or empty, or it has no id), else its id's class's now."""
        if not (kind or "").strip() or plain_kind(kind) in self.by_kind:
            return kind
        return self.of_id(class_id) or self.former.kind_now(kind, self.by_kind)

    def of_id(self, class_id: str) -> str:
        """The kind of the class of a 分類 ID (or of the class one merged into another became); "" when there is none."""
        return (self.by_id.get(class_id) or self.by_id.get(self.former.id_now(class_id, self.by_id), "")) if class_id else ""

    def activity(self, word: str, kind: str) -> str:
        """A 活動 of a class as it is called now (「入航」 put into 「入港」 since: former_names.py)."""
        if not word or not self.former.words:
            return word
        root = (path_of(self.kind(kind, "")) or [""])[0]
        return self.former.word_now(word, lambda of: not of or (path_of(self.former.kind_now(of, self.by_kind)) or [""])[0] == root, self.words.get(root, ()))

    def activities(self, words: Iterable[str], kind: str) -> list[str]:
        """Several (a 通報の条件's), each once; with no class (any), those put together in one 大分類 only stay beside what they became."""
        if not self.former.words:
            return list(words)
        if path_of(kind):
            return list(dict.fromkeys(self.activity(w, kind) for w in words))
        named = set().union(*self.words.values()) if self.words else set()
        out: dict[str, None] = {}
        for w in words:
            now = self.former.word_now(w, lambda of: not of, named)
            out.update(dict.fromkeys([now, *(self.activity(now, root) for root in dict.fromkeys(path_of(k)[0] for k in self.by_kind))]))
        return list(out)

    def below(self, kind: str) -> list[str]:
        """The ids of a kind's class and the classes below it, and those of the classes merged into them."""
        path = path_of(kind)
        ids = [i for k, i in self.by_kind.items() if within(k, path)]
        return [*ids, *self.former.became(ids, self.by_id)] if self.former else ids


@dataclass(frozen=True)
class _Hit:
    path: tuple
    member_id: str
    #: Found by its own name (else by one of its other names).
    own: bool


class MemberIds:
    """
    The known individuals' ids by their names and other names (as
    find_member: width, case and spaces aside). With `kept` (a table of
    individuals' ids, as read), only those: one named in MEMBERS alone has
    an id made when read, another at each read until the classification is
    saved. Without (a classification on this computer), one kept without an
    id has the one its class and name make (default_member_id). `former`:
    those merged into others since (個体の統合) are the ones kept.
    """

    def __init__(self, taxa: Iterable[Taxon], fields: Optional[Sequence[SpecField]] = None,
                 kept: Optional[Iterable[str]] = None, former: FormerNames = NO_NAMES):
        taxa = list(taxa)
        self.by_name: dict[str, list[_Hit]] = {}
        #: Each one's name and class.
        self.ids: dict[str, tuple[str, str]] = {}
        self.former = former
        self._kinds = {kind_of(t.path) for t in taxa} if former.members else set()
        kept = set(kept) if kept is not None else None
        for t in taxa:
            for name in t.members or []:
                m = t.member(name)
                member_id = m.id or (default_member_id(t.path, name) if kept is None else "")
                if not member_id or (kept is not None and member_id not in kept):
                    continue
                self.ids[member_id] = (name, kind_of(t.path))
                self.by_name.setdefault(same_name(name), []).append(_Hit(tuple(t.path), member_id, True))
                for other in member_names(t, name, list(fields) if fields is not None else None):
                    self.by_name.setdefault(same_name(other), []).append(_Hit(tuple(t.path), member_id, False))
        #: The merged ones by what they were called.
        self._merged: dict[str, list[MemberPair]] = {}
        for pair in former.members:
            if self.now(pair.before) in self.ids:
                for key in {same_name(n) for n in pair.names}:
                    self._merged.setdefault(key, []).append(pair)

    def now(self, member_id: str) -> str:
        """A 個体 ID as the individual's is now: the one it was merged into, else as it is."""
        found = member_id if member_id in self.ids else self.former.member_now(member_id)
        return found if found in self.ids else member_id

    def _pair(self, mark: Any) -> Optional[MemberPair]:
        """The merged individual a record says it is of: by its 個体 ID, else by its name (one the kept one still goes by, no other's own)."""
        who = self.now(mark.member_id)
        if who != mark.member_id:
            return next(p for p in self.former.members if p.before == mark.member_id)
        key = same_name(mark.object_name)
        found = [p for p in self._merged.get(key, ()) if not who or self.now(p.before) == who]
        if found and not who:
            top = path_of(mark.kind)[:1]
            hits = [h for h in self.by_name.get(key, ()) if not top or list(h.path[:1]) == top]
            called = set() if any(h.own for h in hits) else {h.member_id for h in hits}
            found = [p for p in found if self.now(p.before) in called]
        return found[0] if len({self.now(p.before) for p in found}) == 1 else None

    def candidate(self, c: KindCandidate) -> KindCandidate:
        """One of 候補の種別, settled as a record is."""
        now = self.settled(ClassMark("", c.kind, c.class_id, c.member, c.member_id)) if c.member else {}
        # (Its 分類 ID of another class now: given when it is saved.)
        return replace(c, kind=now.get("kind", c.kind), member=now.get("object_name", c.member), member_id=now.get("member_id", c.member_id),
                       class_id="" if "kind" in now else c.class_id) if now else c

    def settled(self, mark: Any) -> dict[str, str]:
        """
        What a record (or ClassMark) of an individual merged into another since, or of its 対象物, is now: the kept one's 個体 ID, name, class
        and 対象物, as the merge made the others (member_merge.MemberShift). {}: as it is.
        """
        if not self.former.members:
            return {}
        out = {"object_id": self.former.thing_now(mark.object_id)}
        pair = self._pair(mark)
        if pair is not None:
            out["member_id"] = self.now(pair.before)
            name, kind = self.ids[out["member_id"]]
            if same_name(mark.object_name) in {same_name(n) for n in pair.names}:
                out["object_name"] = name
            if path_of(mark.kind) and within(self.former.kind_now(pair.kind, self._kinds), path_of(mark.kind)):
                out["kind"] = kind
        return {k: v for k, v in out.items() if v != getattr(mark, k)}

    def find(self, name: str, kind: str, current: str = "", keep: bool = True) -> str:
        """
        The id of the individual a record's 対象物の名前 names: one of that
        name (else other name) of the record's class, else of a class below
        or above it (any class when the record has no kind), when only one
        does. `current` (the record's id now) is kept when it is one of them,
        and, with `keep` (the name not changed), when the name finds none
        (the individual renamed since: the id holds it). '' when none.
        """
        current = self.now(current)
        hits = self.by_name.get(same_name(name), []) if (name or "").strip() else []
        if current and any(h.member_id == current for h in hits):
            return current
        path = path_of(kind)
        if path:
            hits = [h for h in hits if within(kind_of(h.path), path) or within(kind_of(path), list(h.path))]
        if any(h.own for h in hits):
            hits = [h for h in hits if h.own]
        exact = [h for h in hits if list(h.path) == path]
        ids = list(dict.fromkeys(h.member_id for h in (exact or hits)))
        if len(ids) == 1:
            return ids[0]
        return current if keep and current and current in self.ids and not ids else ""


class MemberPlans:
    """
    The known individuals' own plans (平面図, 2026-12-23), found by what a
    record says of its thing: its 対象物の名前 (the individual's name or
    another of its names) and 種別, and its 個体 ID (as MemberIds.find).
    """

    def __init__(self, taxa: Iterable[Taxon], fields: Optional[Sequence[SpecField]] = None):
        taxa = list(taxa)
        #: Each plan and whose it is, by the individual's id.
        self.plans: dict[str, PlanOf] = {}
        for t in taxa:
            for name in t.members or []:
                m = t.member(name)
                if m.plan is not None:
                    self.plans[m.id or default_member_id(t.path, name)] = PlanOf(m.plan, tuple(t.path), name)
        # Looked for among every individual (one of the same name without a plan is not one with), none having one: nothing to look for.
        self._ids = MemberIds(taxa, fields) if self.plans else None

    def find(self, name: str, kind: str, member_id: str = "") -> Optional[PlanOf]:
        """The own plan of the individual a thing is; None when it is none, or has none of its own."""
        return self.plans.get(self._ids.find(name, kind, member_id)) if self._ids is not None else None


@dataclass
class ClassSync:
    """「記録の種別をそろえる」: the changes ({id: {kind, class_id, member_id}}, those that change) and what they are."""
    records: dict[str, dict[str, str]] = field(default_factory=dict)
    #: Records given a 分類 ID, and their kinds written as their classes' paths now.
    filled: int = 0
    renamed: int = 0
    #: Records given (or changed) a 個体 ID.
    members: int = 0
    #: Records of an individual merged into another since, given its name or 対象物.
    things: int = 0
    #: Records whose 候補の種別 were given ids or their classes' paths now.
    candidates: int = 0
    #: Kinds that are no class (typed freely, a class removed by hand), with how many records: left as they are.
    unknown: Counter = field(default_factory=Counter)
    #: How many records were looked at.
    looked: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.records)

    def summary(self) -> str:
        parts = [f"分類 ID を入れる {self.filled} 件", f"種別を今の名前にする {self.renamed} 件", f"個体 ID を入れる {self.members} 件"]
        if self.things:
            parts.append(f"統合した個体の名前と対象物をそろえる {self.things} 件")
        if self.candidates:
            parts.append(f"候補の種別をそろえる {self.candidates} 件")
        text = "・".join(parts)
        if self.unknown:
            text += f"（分類体系にない種別の記録 {sum(self.unknown.values())} 件はそのまま）"
        return text


def _changed(mark: ClassMark, fix: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in fix.items() if v != getattr(mark, k)}


def class_fix(mark: ClassMark, index: ClassIndex) -> dict[str, str]:
    """What a record changes to, of its class: its kind (an old path made the class's now; 判読の種別 with it when it was the same), its 分類 ID."""
    if not (mark.kind or "").strip():
        return _changed(mark, {"class_id": ""})
    now = plain_kind(index.kind(mark.kind, mark.class_id))
    if now not in index.by_kind:
        return {}
    out = {"kind": now, "class_id": index.by_kind[now]}
    if mark.read_kind and plain_kind(mark.read_kind) == plain_kind(mark.kind):
        out["read_kind"] = now
    return _changed(mark, out)


def member_fix(mark: ClassMark, index: ClassIndex, members: MemberIds) -> dict[str, str]:
    """
    Of its individual: the 個体 ID its name says, and all the kept one's (name, class, 対象物) where it is of one merged into another since.
    Never taken off here: an individual removed (or renamed past its names) is still the one recorded.
    """
    kind = index.kind(mark.kind, mark.class_id)
    out = members.settled(replace(mark, kind=kind))
    if "kind" in out:
        out |= {"class_id": index.class_id(out["kind"]), "read_kind": index.kind(mark.read_kind, "") or kind}
    found = members.find(out.get("object_name", mark.object_name), out.get("kind", kind), mark.member_id)
    return _changed(mark, {**out, **({"member_id": found} if found else {})})


def candidates_fix(mark: ClassMark, index: ClassIndex, members: Optional[MemberIds] = None) -> dict[str, str]:
    """候補の種別: each its class's path now (by its id) and its ids."""
    if not mark.candidates:
        return {}
    was = candidates_of(mark.candidates)
    now = tuple(replace(c, kind=plain_kind(c.kind)) for c in settled_candidates(was, index, members))
    now = with_ids(now, index.class_id, lambda c: members.find(c.member, c.kind, c.member_id) if members is not None else "")
    return {"candidates": candidates_json(now)} if now != was else {}


def settled_candidates(candidates: Sequence[KindCandidate], index: ClassIndex, members: Optional[MemberIds] = None) -> tuple[KindCandidate, ...]:
    """候補の種別 as they are read: their classes' paths now, the individuals merged into others since the kept ones."""
    now = resolved(candidates, index.kind)
    return tuple(members.candidate(c) for c in now) if members is not None and members.former.members else now


def fix_of(mark: ClassMark, index: ClassIndex, members: Optional[MemberIds] = None) -> dict[str, str]:
    """What a record changes to: its kind (an old path made the class's now), its ids."""
    return {**class_fix(mark, index), **(member_fix(mark, index, members) if members is not None else {}), **candidates_fix(mark, index, members)}


def plan_sync(records: Iterable[ClassMark], taxa: Sequence[Taxon], fields: Optional[Sequence[SpecField]] = None,
              kept_members: Optional[Iterable[str]] = None, former: FormerNames = NO_NAMES) -> ClassSync:
    """What 「記録の種別をそろえる」 changes (see the module; `kept_members` as MemberIds' `kept`)."""
    index = ClassIndex(taxa, former)
    members = MemberIds(taxa, fields, kept_members, former)
    out = ClassSync()
    for m in records:
        out.looked += 1
        fix = fix_of(m, index, members)
        if (m.kind or "").strip() and not index.class_id(m.kind) and "kind" not in fix:
            out.unknown[m.kind] += 1
        if not fix:
            continue
        out.records[m.id] = fix
        out.filled += 1 if fix.get("class_id") and not m.class_id else 0
        out.renamed += 1 if "kind" in fix else 0
        out.members += 1 if fix.get("member_id") else 0
        out.things += 1 if "object_id" in fix or "object_name" in fix else 0
        out.candidates += 1 if "candidates" in fix else 0
    return out


__all__ = ["ClassMark", "ClassIndex", "MemberIds", "ClassSync", "class_fix", "candidates_fix", "fix_of", "member_fix", "plan_sync", "plain_kind"]
