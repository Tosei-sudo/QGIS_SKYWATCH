"""
前の名前の読み替え (tsudo 2026-12-30, the design https://claude.ai/artifact/S9NjTL5i6uvkf4Q7X137kv): a class merged into another, renamed or
moved is still called by its former name (or 分類 ID) for a while: 外部 AI の結果, the `kinds` of the settings file, a 通報の条件 nobody may
write, a record sent late from a PC that was offline. What each class became is kept (core/obs/data_changes.py), and such a name is
read as that class now.

* A name that is a class now is that class: only one that is none is looked for among the former ones.
* The changes are followed in the order they were made: 貨物 → 貨物船, then 貨物船 → 一般貨物船: 貨物 is 一般貨物船.
* The classes below go with theirs: 貨物 > コンテナ船 is 貨物船 > コンテナ船.
* A change taken back (元に戻す) does not count: its names are classes again.

活動 put together (「入航」 into 「入港」, 活動の統合) are read so too: a word none of the 大分類's classes names is what it became. And individuals
made one (個体の統合): a record of the merged one, or of its 対象物, is the kept one's (class_ids.MemberIds.settled).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Collection, Iterable, Mapping, Optional, Sequence, Union

from .taxonomy import kind_of, path_of, rewrite, within


@dataclass(frozen=True)
class NamePair:
    """A class before and after a change: its path as a kind, and its 分類 ID ("" where the change kept it)."""
    before: str
    after: str
    before_id: str = ""
    after_id: str = ""

    def to_json(self) -> dict[str, str]:
        out = {"from": self.before, "to": self.after}
        return {**out, "fromId": self.before_id, "toId": self.after_id} if self.before_id != self.after_id else out


@dataclass(frozen=True)
class WordPair:
    """A 活動 before and after a change, of the classes of a 大分類 (`root`; "" of all of them)."""
    before: str
    after: str
    root: str = ""

    def to_json(self) -> dict[str, str]:
        return {"word": self.before, "to": self.after, **({"root": self.root} if self.root else {})}


@dataclass(frozen=True)
class MemberPair:
    """An individual made one with another: their 個体 IDs, what the merged one was called (its other names too) and its class."""
    before: str
    after: str
    names: tuple[str, ...] = ()
    kind: str = ""

    def to_json(self) -> dict[str, Any]:
        return {"member": self.before, "to": self.after, "names": list(self.names), "kind": self.kind}


@dataclass(frozen=True)
class ThingPair:
    """A 対象物 (OBJECT_ID) made one with another, as individuals were."""
    before: str
    after: str

    def to_json(self) -> dict[str, str]:
        return {"thing": self.before, "to": self.after}


Pair = Union[NamePair, WordPair, MemberPair, ThingPair]


def _pair_of(v: Mapping[str, Any]) -> Optional[Pair]:
    def said(key: str) -> str:
        x = v.get(key)
        return x.strip() if isinstance(x, str) else ""

    if "word" in v:
        return WordPair(said("word"), said("to"), said("root"))
    if "member" in v:
        names = v.get("names")
        return MemberPair(said("member"), said("to"), tuple(n for n in names if isinstance(n, str) and n) if isinstance(names, list) else (), said("kind"))
    if "thing" in v:
        return ThingPair(said("thing"), said("to"))
    return NamePair(kind_of(path_of(said("from"))), kind_of(path_of(said("to"))), said("fromId"), said("toId"))


def pairs_of(value: Any) -> list[Pair]:
    """The pairs as kept (NAME_PAIRS: a JSON list, read); bad entries left out."""
    found = [_pair_of(v) for v in (value if isinstance(value, list) else []) if isinstance(v, Mapping)]
    return [p for p in found if p.before and p.after]


def _ends(changes: Sequence[Sequence[Any]]) -> dict[str, str]:
    """What each id became: by the last change that is about it, then by those made after."""
    out: dict[str, str] = {}
    for pairs in reversed(changes):
        out.update({p.before: out.get(p.after, p.after) for p in pairs if p.before not in out})
    return out


def covering(kind: str, pairs: Iterable[NamePair]) -> Optional[NamePair]:
    """The pair a kind goes by: that of its class, else of the nearest class above it."""
    return max((p for p in pairs if within(kind, path_of(p.before))), key=lambda p: len(path_of(p.before)), default=None)


def renamed(kind: str, pairs: Iterable[NamePair]) -> str:
    """A kind after one change (as it is when the change is not about it)."""
    p = covering(kind, pairs)
    return rewrite(kind, path_of(p.before), path_of(p.after)) if p is not None else kind


class FormerNames:
    """What the classes were called before, of the changes made (each one's pairs, the oldest first)."""

    def __init__(self, changes: Iterable[Sequence[Pair]] = ()):
        self._made = [tuple(pairs) for pairs in changes if pairs]
        self.changes: list[tuple[NamePair, ...]] = self._of(NamePair)
        #: The 活動 put together, each change's.
        self.words: list[tuple[WordPair, ...]] = self._of(WordPair)
        #: The individuals made one, the last merged first; what each 個体 ID and 対象物 became.
        self.members: list[MemberPair] = [p for pairs in reversed(self._of(MemberPair)) for p in pairs]
        self._members, self._things = _ends(self._of(MemberPair)), _ends(self._of(ThingPair))
        self._ids: dict[str, str] = {}
        for pairs in self.changes:
            self._ids.update({p.before_id: p.after_id for p in pairs if p.before_id and p.after_id and p.before_id != p.after_id})
        self._kinds: tuple[Any, dict[str, str]] = (None, {})

    def _of(self, what: type) -> list[tuple]:
        return [pairs for pairs in (tuple(p for p in c if isinstance(p, what)) for c in self._made) if pairs]

    def __bool__(self) -> bool:
        return bool(self._made)

    def plus(self, *pairs: Pair) -> "FormerNames":
        """With one change more."""
        return FormerNames([*self._made, pairs])

    def member_now(self, member_id: str) -> str:
        """The 個体 ID of what an individual became (itself: never made one with another)."""
        return self._members.get(member_id, member_id)

    def thing_now(self, object_id: str) -> str:
        """The 対象物 one became."""
        return self._things.get(object_id, object_id)

    def things_became(self, object_ids: Iterable[str]) -> list[str]:
        """The former 対象物 of these (a record sent late still has one)."""
        wanted = set(object_ids)
        return [i for i, now in self._things.items() if now in wanted and i not in wanted] if self._things else []

    def members_became(self, member_ids: Iterable[str]) -> list[str]:
        """The former 個体 IDs of these."""
        wanted = set(member_ids)
        return [i for i, now in self._members.items() if now in wanted and i not in wanted] if self._members else []

    def id_now(self, class_id: str, known: Collection[str]) -> str:
        """The 分類 ID a class's became (`known`: those there are now); "" when it is none's."""
        seen: set[str] = set()
        while class_id and class_id not in known and class_id not in seen:
            seen.add(class_id)
            class_id = self._ids.get(class_id, "")
        return class_id if class_id in known else ""

    def became(self, class_ids: Iterable[str], known: Collection[str]) -> list[str]:
        """The former 分類 IDs of these classes (a record sent late still has one)."""
        wanted = set(class_ids)
        return [i for i in self._ids if i not in known and self.id_now(i, known) in wanted]

    def kind_now(self, kind: str, known: Collection[str]) -> str:
        """A kind as its class is called now (`known`: the kinds that are classes); as it is when it is one, or no former name of one."""
        if not self.changes or not kind:
            return kind
        if self._kinds[0] is not known:
            self._kinds = (known, {})
        found = self._kinds[1]
        if kind not in found:
            found[kind] = self._followed(kind, known)
        return found[kind]

    def _followed(self, kind: str, known: Collection[str]) -> str:
        plain = kind_of(path_of(kind))
        if plain in known:
            return kind
        # When it was written is not known: by the last change that is about it, then by those made after.
        at = next((i for i in range(len(self.changes) - 1, -1, -1) if covering(plain, self.changes[i]) is not None), None)
        now, last = plain, ""
        while at is not None:
            now = renamed(now, self.changes[at])
            last = now if now in known else last
            at = next((i for i in range(at + 1, len(self.changes)) if covering(now, self.changes[i]) is not None), None)
        return now if now in known else last or kind

    def meant(self, said: str, known: Collection[str]) -> str:
        """
        The class a kind that is none may mean: the one it became (kind_now), else the one the only former class of its last
        names became (「貨物」 of 船舶 > 貨物, merged since); "" when there is none.
        """
        plain = kind_of(path_of(said))
        now = self.kind_now(plain, known) if plain else ""
        if now in known:
            return now
        tail = path_of(plain)
        found = {self.kind_now(p.before, known) for pairs in self.changes for p in pairs if tail and path_of(p.before)[-len(tail):] == tail}
        found &= set(known)
        return found.pop() if len(found) == 1 else ""

    def word_now(self, word: str, of: Callable[[str], bool], known: Collection[str]) -> str:
        """
        A 活動 as it is called now: itself when it is one of `known` (those the 大分類's classes name) or was never put with another.
        `of`: whether a pair's 大分類 is the one meant.
        """
        at = -1
        if word and word not in known:
            # (As a kind: by the last change that is about it, then by those made after.)
            at = next((i for i in range(len(self.words) - 1, -1, -1) if any(p.before == word and of(p.root) for p in self.words[i])), -1)
        for pairs in self.words[at:] if at >= 0 else ():
            word = next((p.after for p in pairs if p.before == word and of(p.root)), word)
        return word


#: Nothing was renamed (no table of the changes).
NO_NAMES = FormerNames()

__all__ = ["FormerNames", "MemberPair", "NO_NAMES", "NamePair", "Pair", "ThingPair", "WordPair", "covering", "pairs_of", "renamed"]
