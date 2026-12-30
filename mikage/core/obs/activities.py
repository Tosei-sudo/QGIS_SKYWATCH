"""
活動の見出し (tsudo 2026-12-25: 「活動の候補なんだけど、あまりにも多くなりがちで、大分類で分けても…って感じ」, card 「A 見出しで分ける」):
the activities of a class under headings of its own (停止・移動・作業…), so one is looked for in its row and not in all.

A heading is written before the first of its words, in the list of activities itself: 「停止: 停泊、錨泊、移動: 航行、入港」.
The words after it are under it until the next heading; those before the first have none. So nothing is added to where the
activities are kept (TBL_TAXONOMY.ACTIVITIES, the local GeoPackage, the settings' `activities`, the tables taken in and
written), and a record's activity is the word alone, as before.
"""
from __future__ import annotations

import re
from typing import Collection, Iterable, NamedTuple, Optional

_HEADED = re.compile(r"^([^:：]*)[:：](.*)$", re.S)
_BETWEEN = re.compile(r"[,、\n\r]+")


class ActivityRow(NamedTuple):
    """Activities under one heading ("" none). `extra`: words the class does not name, used in records."""
    heading: str
    words: list[str]
    extra: bool = False


def activity_rows(entries: Optional[Iterable[str]]) -> list[ActivityRow]:
    """The activities as kept, by heading: those without one first, then the headings in the order they come (one written
    twice is one row). A word is in one row, its first."""
    rows: dict[str, list[str]] = {"": []}
    seen: set[str] = set()
    heading = ""
    for entry in entries or []:
        word = entry.strip()
        headed = _HEADED.match(word)
        if headed:
            heading, word = headed[1].strip(), headed[2].strip()
        if word and word not in seen:
            seen.add(word)
            rows.setdefault(heading, []).append(word)
    return [ActivityRow(h, words) for h, words in rows.items() if words]


def activity_names(entries: Optional[Iterable[str]]) -> list[str]:
    """The activities alone, without the headings, in the rows' order."""
    return [w for row in activity_rows(entries) for w in row.words]


def activity_entries(text: str) -> list[str]:
    """What is written in a field as the activities are kept: each heading before its first word."""
    return entries_of(activity_rows(_BETWEEN.split(text or "")))


def entries_of(rows: Iterable[ActivityRow]) -> list[str]:
    """The rows as the activities are kept; one without words is left out."""
    out: list[str] = []
    for row in rows:
        if row.words:
            out.extend([f"{row.heading}: {row.words[0]}" if row.heading else row.words[0], *row.words[1:]])
    return out


def joined_words(entries: Iterable[str], sources: Collection[str], target: str) -> list[str]:
    """A class's activities as kept (their headings too) with `sources` made `target`: at its own place, else at the first one's."""
    rows = activity_rows(entries)
    placed = any(target in r.words for r in rows)
    out = []
    for r in rows:
        words = []
        for w in r.words:
            if w not in sources:
                words.append(w)
            elif not placed:
                words.append(target)
                placed = True
        out.append(ActivityRow(r.heading, words))
    return entries_of(out)


def activity_text(entries: Optional[Iterable[str]]) -> str:
    """The activities as shown in a field: a line per heading."""
    return "\n".join((f"{r.heading}: " if r.heading else "") + "、".join(r.words) for r in activity_rows(entries))
