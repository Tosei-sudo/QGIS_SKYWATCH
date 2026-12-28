"""
組織で絞る (tsudo 2026-12-02: 「観測記録ドックのモノの選択が、分類が増えると
大変になってくるので、所属組織でフィルターする方法があってもいいかも」): what
of the classification an organisation (and the organisations under it) has at a
time, for the record form's 種別 buttons, its 個体 row and 長さからの候補
(tsudo: 「候補もそれを考慮するように」).

What an organisation has, from the ledger's links (core/organizations.py) that
hold at that time:

- its known individuals (ITEM_TYPE member) and the classes they are of;
- the classes of its things (ITEM_TYPE thing, by the thing's kind);
- the classes linked to it themselves (ITEM_TYPE class: 「使用」, a type of
  aircraft no individual of which is known), and the classes below them that
  are not linked to other organisations only.

A class is kept when the organisation has something at it or below it, or when
the nearest class with links, from it up, is linked to the organisation
(`OrgScope.keeps_class`); the classes above them are kept too, so the levels
lead down to them. A known individual is kept when it is linked to the
organisation, or when it has no link of its own at that time and its class is
kept that way. An item's own link comes first, then the nearest class's, as a
record's organisation (core/organizations.resolve): with 駆逐艦 linked to one
navy and some of its 級 to another, the first navy's list leaves those 級 out
(tsudo 2026-12-25: 「リストボックスに組織のフィルターが反映されない」).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

from ..organizations import CLASS, MEMBER, THING, OrgBook
from .taxonomy import Taxon, find, path_of


def _at_or_below(path: tuple, top: tuple) -> bool:
    """Whether `path` is `top` or below it."""
    return len(top) <= len(path) and path[:len(top)] == top


@dataclass(frozen=True)
class OrgScope:
    """What an organisation has of the classification at a time (`org_scope`)."""
    org_id: str
    #: The classes linked to it (and those under it) themselves: they and the classes below them, down to one of `apart`.
    linked: frozenset = field(default_factory=frozenset)
    #: The classes its individuals and things are of.
    holding: frozenset = field(default_factory=frozenset)
    #: Its known individuals: (class path, name).
    members: frozenset = field(default_factory=frozenset)
    #: Known individuals of its linked classes that are linked elsewhere at that time (their own link wins).
    elsewhere: frozenset = field(default_factory=frozenset)
    #: Classes below its linked ones that are linked to other organisations only at that time (their own link wins).
    apart: frozenset = field(default_factory=frozenset)

    def _uses(self, path: tuple) -> bool:
        """Whether the nearest class with links, from `path` up, is linked to the organisation."""
        for d in range(len(path), 0, -1):
            if path[:d] in self.linked:
                return True
            if path[:d] in self.apart:
                return False
        return False

    def keeps_class(self, path: Sequence[str]) -> bool:
        """Whether a class is kept: something of the organisation at it or below it, or it is of a class linked to it."""
        p = tuple(path)
        if not p:
            return True
        if any(_at_or_below(c, p) for c in self.linked) or any(_at_or_below(c, p) for c in self.holding):
            return True
        return self._uses(p)

    def keeps_member(self, path: Sequence[str], name: str) -> bool:
        """Whether a known individual is kept: linked to the organisation, or not linked at all and of a class linked to it."""
        key = (tuple(path), name)
        if key in self.members:
            return True
        if key in self.elsewhere:
            return False
        return self._uses(tuple(path))

    def keeps(self, path: Sequence[str], member: str = "") -> bool:
        """A class (`member` empty) or a known individual of the class at `path` kept."""
        return self.keeps_member(path, member) if member else self.keeps_class(path)

    def members_under(self, taxa: Iterable[Taxon], path: Sequence[str]) -> list[tuple[list[str], str]]:
        """The individuals kept at `path` or below it ([] the whole classification), in the classification's order."""
        top = tuple(path)
        out = []
        for t in taxa:
            p = tuple(t.path)
            if _at_or_below(p, top):
                out.extend((list(t.path), m) for m in t.members or [] if self.keeps_member(p, m))
        return out

    def is_empty(self) -> bool:
        """Nothing of the classification is the organisation's."""
        return not (self.linked or self.holding or self.members)


def org_scope(book: OrgBook, org_id: str, taxa: Iterable[Taxon], things: Iterable[tuple[str, str]] = (),
              at: Optional[float] = None) -> OrgScope:
    """
    What the organisation `org_id` and those under it have of the
    classification `taxa` at `at` (ms; None now), from the ledger `book`'s
    links; `things` are (OBJECT_ID, kind) of the things known.
    """
    taxa = list(taxa)
    items: dict[str, set[str]] = {}
    for x in book.links_of_org(org_id, below=True):
        if x.covers(at):
            items.setdefault(x.type, set()).add(x.item)
    member_ids, class_ids, thing_ids = items.get(MEMBER, set()), items.get(CLASS, set()), items.get(THING, set())
    linked, holding, members = set(), set(), set()
    for t in taxa:
        p = tuple(t.path)
        if t.id and t.id in class_ids:
            linked.add(p)
        for m in t.members or []:
            mid = t.member(m).id
            if mid and mid in member_ids:
                members.add((p, m))
                holding.add(p)
    elsewhere, apart = set(), set()
    if linked:
        for t in taxa:
            p = tuple(t.path)
            if not any(p[:d] in linked for d in range(1, len(p) + 1)):
                continue  # (looked up, not compared with each linked class: hundreds of them for every class, at each click)
            if p not in linked and t.id and any(x.covers(at) for x in book.links_of(CLASS, t.id)):
                apart.add(p)
            for m in t.members or []:
                mid = t.member(m).id
                if (p, m) not in members and mid and any(x.covers(at) for x in book.links_of(MEMBER, mid)):
                    elsewhere.add((p, m))
    for object_id, kind in (things if thing_ids else ()):
        p = tuple(path_of(kind))
        if object_id in thing_ids and p:
            holding.add(p)
    return OrgScope(org_id, frozenset(linked), frozenset(holding), frozenset(members), frozenset(elsewhere),
                    frozenset(apart))


def orgs_with_classes(book: OrgBook, taxa: Iterable[Taxon], things: Optional[Iterable[tuple[str, str]]] = None) -> set[str]:
    """
    The organisations (ids, casefolded) linked to a known individual, a thing
    or a class at any time, and those above them: what the form's 「組織」
    drop-down offers. `things`: (OBJECT_ID, kind) of the things known (None:
    any thing linked).
    """
    taxa = list(taxa)
    member_ids = {t.member(m).id for t in taxa for m in t.members or [] if t.member(m).id}
    class_ids = {t.id for t in taxa if t.id}
    thing_ids = None if things is None else {i for i, kind in things if i and kind}
    out: set[str] = set()
    for x in book.links or []:
        if (x.type == MEMBER and x.item in member_ids) or (x.type == CLASS and x.item in class_ids) or (
                x.type == THING and (thing_ids is None or x.item in thing_ids)):
            out.update(o.id.casefold() for o in book.chain(x.org))
    return out


def classes_up(taxa: Sequence[Taxon], path: Sequence[str]) -> list[Taxon]:
    """
    The classes at `path` and above it that are in the classification with an
    id, nearest first: a record's (and a thing's) last levels of
    core/organizations.resolve — its class's organisation (ITEM_TYPE class,
    「使用」), else the nearest class above that has one (tsudo 2026-12-03:
    「個体IDが空で、分類IDだけのときに組織が出ない？」 → 分類を 4 段目に).
    """
    taxa, out = list(taxa), []
    for d in range(len(path), 0, -1):
        t = find(taxa, list(path[:d]))
        if t is not None and t.id:
            out.append(t)
    return out
