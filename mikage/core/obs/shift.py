"""
What a change made in 「データ管理」 makes of the records, and of the other tables that name a class, an individual, a 対象物 or a 活動
(core/data_manage/references.py). Nothing here: each kind of merge says its own (class_merge.RecordShift, member_merge.MemberShift,
activity_merge.ActivityShift).
"""
from __future__ import annotations

from typing import Mapping, Sequence

from .candidates import apart, candidates_json, common_kind, kept_candidates
from .class_ids import ClassMark, MarkQuery, plain_kind
from .taxonomy import path_of

_NONE: Mapping[str, str] = {}


class Shift:
    """A change that is about nothing."""

    #: What became of the 分類 IDs, the 個体 IDs and the 対象物's (OBJECT_ID).
    ids: Mapping[str, str] = _NONE
    members: Mapping[str, str] = _NONE
    things: Mapping[str, str] = _NONE

    def about(self, _kind: str) -> bool:
        """Whether a kind is a class it changes, or below one."""
        return False

    def kind(self, kind: str, _class_id: str = "") -> str:
        """A kind after it."""
        return kind

    def named(self, _class_id: str) -> str:
        """What a class is called after it ("" none)."""
        return ""

    def called(self) -> str:
        """What the individual and its 対象物 are called after it ("": as they were)."""
        return ""

    def word(self, word: str, _kind: str) -> str:
        """A 活動 of a class after it."""
        return word

    def words(self, words: Sequence[str], _kind: str) -> list[str]:
        """Several 活動, any of which a class's (no kind: any class's) records are to have."""
        return list(words)

    def query(self) -> MarkQuery:
        """The records it may change."""
        return MarkQuery()

    def of(self, _mark: ClassMark) -> dict[str, str]:
        """What changes of a record ({} nothing): the attributes with what they become."""
        return {}


def changed_of(mark: ClassMark, new: Mapping[str, str]) -> dict[str, str]:
    """What of `new` is not as the record says already."""
    return {k: v for k, v in new.items() if v != getattr(mark, k)}


def settled_mark(mark: ClassMark, was: str, kind: str, moved: Sequence, open_: bool) -> dict[str, str]:
    """
    A record's 候補の種別 (`moved`: after the change), its kind (`kind`) with them: of the one left, when they are one now and it was only
    their common class (`open_`). `was`: its kind before.
    """
    kept = kept_candidates(moved)
    if kept:
        return {"candidates": candidates_json(kept), "kind": common_kind(kept) if open_ else kind}
    one = apart(moved)
    if not open_ or len(one) != 1:
        return {"candidates": "", "kind": kind}
    out = {"candidates": "", "kind": plain_kind(one[0].kind)}
    nameless = mark.object_name in ("", "対象物", *path_of(was))
    if one[0].member and not mark.member_id:
        out |= {"member_id": one[0].member_id, **({"object_name": one[0].member} if nameless else {})}
    elif mark.object_name and nameless:
        out["object_name"] = path_of(out["kind"])[-1]
    return out


__all__ = ["Shift", "changed_of", "settled_mark"]
