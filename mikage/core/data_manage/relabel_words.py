"""
活動の付け直し (docs/features/data-management.md 「記録の付け直し」): some records given another 活動, each by itself, for what a thing does is another matter on
every image. Worked out here, nothing written; asked by relabel_desk.py, written by relabel_job.write_words.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from ..obs.api import ClassIndex, Observation, activities_at, activity_names, path_of, plain_kind, word_refusal
from .conditions import MOST, ONE_BY_ONE, Conditions, Finder
from .plans import Here, PlanError

#: What a record that says no 活動 is said to say (「活動なし」 is a 活動 of its own: model.DEFAULT_ACTIVITIES).
NO_WORD = "記入なし"


@dataclass
class WordsPlan:
    """What giving some records the 活動 `word` ("" none) makes of them."""
    word: str
    index: ClassIndex
    #: The records that change, as they are.
    records: dict[str, Observation] = field(default_factory=dict)
    #: The records chosen that say it already; those that are not looked for (any more).
    same: int = 0
    gone: int = 0

    def said(self, o: Observation) -> tuple[str, str]:
        """A record's class and 活動, as they are called now."""
        kind = plain_kind(self.index.kind(o.kind, o.class_id))
        return kind, self.index.activity(o.activity, kind)

    def before(self) -> Counter:
        """{(a class, a 活動): how many of its records that say it change}."""
        return Counter(self.said(o) for o in self.records.values())

    def changes(self) -> dict[str, dict[str, str]]:
        return {i: {"activity": self.word} for i in self.records}


def planned(here: Here, conditions: Conditions, chosen: Sequence[str], word: str) -> WordsPlan:
    """PlanError: why not."""
    why = word_refusal(word) if word else ""
    if why:
        raise PlanError(why)
    for records in here.managed.records:
        room = records.room("activity")
        if room and len(word) > room:
            raise PlanError(f"「{word}」は長すぎる（{room} 文字以内）")
    wanted = set(chosen)
    if conditions.records is not None:
        conditions = replace(conditions, records=tuple(i for i in conditions.records if i in wanted))
    elif len(chosen) <= ONE_BY_ONE:
        conditions = replace(conditions, records=tuple(chosen))
    finder = Finder(here, conditions, seen=True)
    _total, found = finder.found()
    if found is None:
        raise PlanError(f"条件に合う記録が {MOST:,} 件を超過（条件の追加が必要）")
    out = WordsPlan(word, finder.index)
    theirs = [o for o in found if o.id in wanted]
    out.gone = len(wanted) - len(theirs)
    out.records = {o.id: o for o in theirs if out.said(o)[1] != word}
    out.same = len(theirs) - len(out.records)
    return out


def unlisted(here: Here, plan: WordsPlan) -> list[dict[str, Any]]:
    """The classes that do not offer the 活動, with how many of the records are theirs, the most first."""
    if not plan.word:
        return []
    given, rows = activity_names(here.vocabulary.activities), Counter()
    for (kind, _word), n in plan.before().items():
        rows[kind] += n
    offered = {kind: activity_names(activities_at(here.taxa, path_of(kind))[0]) or given for kind in rows}
    return [{"kind": kind, "rows": n} for kind, n in rows.most_common() if plan.word not in offered[kind]]


def words_of(before: Mapping[tuple[str, str], int]) -> list[str]:
    """The 活動 that change, the most first."""
    words: Counter = Counter()
    for (_kind, word), n in before.items():
        words[word] += n
    return [w or NO_WORD for w, _n in words.most_common()]


__all__ = ["NO_WORD", "WordsPlan", "planned", "unlisted", "words_of"]
