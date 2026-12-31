"""
分類の必須化 (tsudo 2026-12-24 「入力時、分類の選択は必須にしようか」): a record made, or given another
種別, is of a class of the classification. Without it the same ship became several 対象物 (names join
the records of a thing only under a class with a `nameLabel`), and a 種別 typed freely came into the
classification with the next class edited.

* A 大分類 alone is enough (「船舶」: which one is not known; 候補の種別's common class).
* A kind typed short is the class it can only mean: 「護衛艦」 → 船舶 > 護衛艦 (its last names, another
  name or 英名 of the class), when just one class does.
* A class's former name (merged, renamed, moved: former_names.py) is the class it became.
* While the classification could not be read, whether a kind is in it is not judged (only that one is said).

One place for every way in: ObservationBook (the form, 継続, 一括編集, 見本で記録, AI 結果, scripts, the
dashboard), the CSV import (record_import.py) and the drafts (offline_stores.upload_drafts). Records kept
before are left as they are: a change that does not touch their 種別 (moved, their 備考) is saved.
"""
from __future__ import annotations

from typing import Optional, Sequence

from .former_names import NO_NAMES, FormerNames
from .taxonomy import Taxon, class_by_name, find, find_member, kind_of, path_of, same_name

#: What is said of a record without a class (the form too).
CHOOSE = "分類を選択（大分類のみでも可能）"
#: Why a draft without one waits (送信待ち).
DRAFT_WAITS = "分類なし。フォームで開いて分類を選択"


def _meant(kind: str, taxa: Sequence[Taxon]) -> list[str]:
    """The classes a kind typed short may mean, as kinds: those whose path ends with it, else the one it is another name of."""
    said = [same_name(p) for p in path_of(kind)]
    ends = [t for t in taxa if len(t.path) >= len(said) and [same_name(p) for p in t.path[-len(said):]] == said]
    if ends:
        return [kind_of(t.path) for t in ends]
    if len(said) == 1 and find_member(list(taxa), kind) is None:
        path = class_by_name(list(taxa), kind)
        return [kind_of(path)] if path else []
    return []


def settled_kind(kind: str, taxa: Sequence[Taxon], former: FormerNames = NO_NAMES) -> str:
    """
    A kind as the classification writes it: as it is when it is a class (or none's), else the class it was the name of
    before (`former`), else the one class it can only mean.
    """
    path = path_of(kind)
    if not path or not taxa or find(list(taxa), path) is not None:
        return kind_of(path)
    known = {kind_of(t.path) for t in taxa} if former else set()
    now = former.kind_now(kind_of(path), known) if former else ""
    if now in known:
        return now
    meant = _meant(kind, taxa)
    if len(meant) == 1:
        return meant[0]
    return (former.meant(kind, known) if former and not meant else "") or kind_of(path)


def kind_problem(kind: str, taxa: Optional[Sequence[Taxon]]) -> str:
    """
    Why a record may not be of `kind` ('' when it may): none said, or no class of `taxa` (None or empty: the
    classification is not known, only whether one is said is looked at).
    """
    path = path_of(kind)
    if not path:
        return CHOOSE
    if not taxa or find(list(taxa), path) is not None:
        return ""
    meant = _meant(kind, taxa)
    if len(meant) > 1:
        return f"「{kind_of(path)}」にあたる分類が {len(meant)} つ（{'、'.join(meant[:4])}）。どれかを選択"
    return f"「{kind_of(path)}」は分類体系にない。分類を選択"
