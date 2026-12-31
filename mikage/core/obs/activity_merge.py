"""
活動の統合 (段階 2 of https://claude.ai/artifact/S9NjTL5i6uvkf4Q7X137kv, tsudo 2026-12-30): 活動 written two ways (「入航」 and 「入港」) made one, of
the classes of a 大分類 or of all of them. Nothing is asked of a server here: what it makes of the classes' lists (`plan_words`), and of the
records and the 通報の条件 (`ActivityShift`). core/data_manage does it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Collection, Optional, Sequence

from .activities import activity_names, joined_words
from .class_ids import ClassIndex, ClassMark, MarkQuery
from .class_merge import CLASS, Items, rows_of
from .former_names import WordPair
from .shift import Shift, changed_of
from .taxonomy import Taxon, kind_of, path_of

#: What parts one 活動 from another, or from its heading, in a class's list (activities.py): none has it.
_PARTS = re.compile(r"[,、，:：\n\r]")


def word_refusal(word: str) -> str:
    """Why a 活動 cannot be called so ("" it can)."""
    return f"「{word}」は活動の名前に使えない（区切りの文字 , 、 : を含む）" if _PARTS.search(word) else ""


def refusal(taxa: Sequence[Taxon], sources: Sequence[str], target: str, root: str) -> str:
    """Why 活動 cannot be put together ("" when they can)."""
    if root and not any(t.path[:1] == [root] for t in taxa):
        return f"大分類「{root}」が分類体系にない（「更新」で取得し直す）"
    if not sources or not target or target in sources:
        return "統合する活動を 2 つ以上選択"
    return word_refusal(target)


@dataclass
class WordPlan:
    """What it makes of a classification."""
    pairs: tuple[WordPair, ...] = ()
    #: The classes whose lists change, as MergePlan.items.
    items: Items = field(default_factory=dict)
    #: Those classes, as kinds.
    classes: tuple[str, ...] = ()


def plan_words(taxa: Sequence[Taxon], sources: Sequence[str], target: str, root: str = "") -> WordPlan:
    """The 活動 `sources` made `target` in the classes of the 大分類 `root` ("" all). ValueError: `refusal`."""
    why = refusal(taxa, sources, target, root)
    if why:
        raise ValueError(why)
    rows, items, classes = rows_of(taxa), {}, []
    for t in taxa:
        if (not root or t.path[0] == root) and set(activity_names(t.activities)) & set(sources):
            row = rows[f"{CLASS}{t.id}"]
            items[f"{CLASS}{t.id}"] = [row, {**row, "activities": joined_words(row["activities"], sources, target)}]
            classes.append(kind_of(t.path))
    return WordPlan(tuple(WordPair(w, target, root) for w in sources), items, tuple(classes))


class ActivityShift(Shift):
    """What it makes of the records' 活動, and of the 活動 a 通報の条件 or an answer says."""

    def __init__(self, now: ClassIndex, sources: Collection[str], target: str, root: str = ""):
        self.now, self.sources, self.target, self.root = now, frozenset(sources), target, root

    def _of(self, kind: str, class_id: str = "") -> bool:
        return not self.root or path_of(self.now.kind(kind, class_id))[:1] == [self.root]

    def word(self, word: str, kind: str) -> str:
        return self.target if word in self.sources and self._of(kind) else word

    def words(self, words: Sequence[str], kind: str) -> list[str]:
        if not self.root or path_of(kind):
            return list(dict.fromkeys(self.word(w, kind) for w in words)) if any(self.word(w, kind) != w for w in words) else list(words)
        # Of any class, and the change is of one 大分類: the others' records are called as they were.
        return [*words, *([self.target] if self.sources & set(words) and self.target not in words else [])]

    def query(self) -> MarkQuery:
        return MarkQuery(activities=tuple(sorted(self.sources)))

    def of(self, mark: ClassMark) -> dict[str, str]:
        about = mark.activity.strip() in self.sources and self._of(mark.kind, mark.class_id)
        return changed_of(mark, {"activity": self.target}) if about else {}


def merged_later(target: str, root: str, later: Sequence[Sequence[WordPair]]) -> Optional[str]:
    """What the word `target` was put into by one of the `later` changes (that one is taken back first)."""
    return next((p.after for pairs in later for p in pairs if p.before == target and (not root or not p.root or p.root == root)), None)


__all__ = ["ActivityShift", "WordPlan", "merged_later", "plan_words", "refusal", "word_refusal"]
