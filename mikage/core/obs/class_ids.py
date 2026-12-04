"""
分類 ID と個体 ID の記録への付け方 (tsudo 2026-12-01: 「個体テーブルはIDがあるのに分類がないのはなぜ？」
「やりましょうか」; design https://claude.ai/artifact/2TiXVDMMGUUH9HmeJEcLj5).

A record keeps the id of its kind's class (CLASS_ID) beside the kind's text
(KIND), and the id of the known individual its モノの名前 names (MEMBER_ID);
a checked area keeps its kind's class id. The text stays what people and
the dashboards read, kept to the class's path now (a rename rewrites it).

- `ClassIndex.kind`: how a record is read: its kind when that is a class
  now; else (a path no longer any class's: a rename not written to it, or
  written by an older plugin) its class's path now, found by its id. An
  empty kind is never read from the id (an older plugin cleared it).
- `ClassIndex.class_id` / `MemberIds.find`: the ids a record is saved with.
- `plan_sync`: 「記録の種別をそろえる」: the records and areas whose ids
  are missing or whose kind is an old path, and what they become.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from .taxonomy import SpecField, Taxon, default_member_id, kind_of, member_names, path_of, same_name, within


@dataclass(frozen=True)
class ClassMark:
    """What a record (or a checked area) says of its class: its kind, 分類 ID, モノの名前 and 個体 ID ('' for an area)."""
    id: str
    kind: str
    class_id: str = ""
    object_name: str = ""
    member_id: str = ""
    #: 判読の種別 (READ_KIND, 2026-12-05): renamed with the kind when it was the same path (the class renamed, not re-read).
    read_kind: str = ""


def plain_kind(kind: str) -> str:
    """A kind as a class's path is written (`A>B` → `A > B`)."""
    return kind_of(path_of(kind or ""))


class ClassIndex:
    """A classification's classes by kind and by id."""

    def __init__(self, taxa: Iterable[Taxon]):
        self.by_kind: dict[str, str] = {}
        self.by_id: dict[str, str] = {}
        for t in taxa:
            if t.id:
                k = kind_of(t.path)
                self.by_kind.setdefault(k, t.id)
                self.by_id.setdefault(t.id, k)

    def class_id(self, kind: str) -> str:
        """The id of a kind's class ('' when it is no class)."""
        return self.by_kind.get(plain_kind(kind), "") if (kind or "").strip() else ""

    def kind(self, kind: str, class_id: str) -> str:
        """The kind a record (or area) is read as: its own when that is a class (or empty, or it has no id), else its id's class's now."""
        if not class_id or not (kind or "").strip() or plain_kind(kind) in self.by_kind:
            return kind
        return self.by_id.get(class_id, kind)

    def below(self, kind: str) -> list[str]:
        """The ids of a kind's class and the classes below it."""
        path = path_of(kind)
        return [i for k, i in self.by_kind.items() if within(k, path)]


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
    id has the one its class and name make (default_member_id).
    """

    def __init__(self, taxa: Iterable[Taxon], fields: Optional[Sequence[SpecField]] = None,
                 kept: Optional[Iterable[str]] = None):
        self.by_name: dict[str, list[_Hit]] = {}
        self.ids: set[str] = set()
        kept = set(kept) if kept is not None else None
        for t in taxa:
            for name in t.members or []:
                m = t.member(name)
                member_id = m.id or (default_member_id(t.path, name) if kept is None else "")
                if not member_id or (kept is not None and member_id not in kept):
                    continue
                self.ids.add(member_id)
                self.by_name.setdefault(same_name(name), []).append(_Hit(tuple(t.path), member_id, True))
                for other in member_names(t, name, list(fields) if fields is not None else None):
                    self.by_name.setdefault(same_name(other), []).append(_Hit(tuple(t.path), member_id, False))

    def find(self, name: str, kind: str, current: str = "", keep: bool = True) -> str:
        """
        The id of the individual a record's モノの名前 names: one of that
        name (else other name) of the record's class, else of a class below
        or above it (any class when the record has no kind), when only one
        does. `current` (the record's id now) is kept when it is one of them,
        and, with `keep` (the name not changed), when the name finds none
        (the individual renamed since: the id holds it). '' when none.
        """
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


@dataclass
class ClassSync:
    """「記録の種別をそろえる」: the changes ({id: {kind, class_id, member_id}}, those that change) and what they are."""
    records: dict[str, dict[str, str]] = field(default_factory=dict)
    areas: dict[str, dict[str, str]] = field(default_factory=dict)
    #: Records and areas given a 分類 ID, and their kinds written as their classes' paths now.
    filled: int = 0
    renamed: int = 0
    #: Records given (or changed) a 個体 ID.
    members: int = 0
    #: Kinds that are no class (typed freely, a class removed by hand), with how many records: left as they are.
    unknown: Counter = field(default_factory=Counter)
    #: How many records and areas were looked at.
    looked: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.records or self.areas)

    def summary(self) -> str:
        parts = [f"分類 ID を入れる {self.filled} 件", f"種別を今の名前にする {self.renamed} 件", f"個体 ID を入れる {self.members} 件"]
        text = "・".join(parts)
        if self.unknown:
            text += f"（分類体系にない種別の記録 {sum(self.unknown.values())} 件はそのまま）"
        return text


def fix_of(mark: ClassMark, index: ClassIndex, members: Optional[MemberIds] = None) -> dict[str, str]:
    """What a record (`members` given) or area changes to: its kind (an old path made the class's now), its ids."""
    out: dict[str, str] = {}
    kind = mark.kind or ""
    if not kind.strip():
        if mark.class_id:
            out["class_id"] = ""
    else:
        plain = plain_kind(kind)
        want = index.by_kind.get(plain)
        if want is None and mark.class_id in index.by_id:
            want, plain = mark.class_id, index.by_id[mark.class_id]
        if want is not None:
            if plain != kind:
                out["kind"] = plain
            if mark.class_id != want:
                out["class_id"] = want
    if members is not None:
        # Never taken off here: an individual removed (or renamed past its names) is still the one recorded.
        found = members.find(mark.object_name, out.get("kind", kind), mark.member_id)
        if found and found != mark.member_id:
            out["member_id"] = found
    return out


def plan_sync(records: Iterable[ClassMark], areas: Iterable[ClassMark], taxa: Sequence[Taxon],
              fields: Optional[Sequence[SpecField]] = None, kept_members: Optional[Iterable[str]] = None) -> ClassSync:
    """What 「記録の種別をそろえる」 changes (see the module; `kept_members` as MemberIds' `kept`)."""
    index = ClassIndex(taxa)
    members = MemberIds(taxa, fields, kept_members)
    out = ClassSync()
    for marks, changes, people in ((records, out.records, members), (areas, out.areas, None)):
        for m in marks:
            out.looked += 1
            fix = fix_of(m, index, people)
            if (m.kind or "").strip() and not index.class_id(m.kind) and "kind" not in fix and people is not None:
                out.unknown[m.kind] += 1
            if not fix:
                continue
            if "kind" in fix and m.read_kind and plain_kind(m.read_kind) == plain_kind(m.kind):
                fix = {**fix, "read_kind": fix["kind"]}
            changes[m.id] = fix
            out.filled += 1 if fix.get("class_id") and not m.class_id else 0
            out.renamed += 1 if "kind" in fix else 0
            out.members += 1 if fix.get("member_id") else 0
    return out


__all__ = ["ClassMark", "ClassIndex", "MemberIds", "ClassSync", "fix_of", "plan_sync", "plain_kind"]
