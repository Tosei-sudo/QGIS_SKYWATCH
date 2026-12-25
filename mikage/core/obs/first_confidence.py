"""
確度の初期値 (`defaultConfidence` of `observationVocabulary` and of an `observationStores` entry; tsudo 2026-12-25:
「観測記録の確度のデフォルトってどこで決まる？」「その機能入れて」, card 「設定ファイルで全員共通」, then 「センサーの大分類ごとに
変えられるといいな」): the 確度 a new record's form starts with, the same for everyone.

One level for every image (`"推定"`), or one for each kind of sensor (`{ "光学": "確定", "SAR": "推定", "*": "不明" }`: the
names of `satelliteKinds`, `*` the others and an image whose kind is not known). None written, or a kind neither named
nor under `*`: 「確度なし」, as before, or the last record's with 「新規の記録は前回の値から始める」. One written comes before the
last record's, `""` (確度なし) too (tsudo 2026-12-25: 「前のやつよりも既定値を優先してほしい」). The image's kind is read as 通報's `sensorKind` (alert_sensors.sensor_of: its 衛星名
in the satellite catalogs, else what the name's own letters say).

Only the form of a new record starts with it: a thing carried over, a record changed and an AI result say their own.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from ..util import is_record

#: The key of the images of no kind named.
ANY = "*"


def _name(text: Any) -> str:
    return unicodedata.normalize("NFKC", text).strip() if isinstance(text, str) else ""


@dataclass(frozen=True)
class FirstConfidence:
    """The 確度 new records start with ('' : 確度なし; None: the settings do not say)."""
    #: For every image, or those of a kind not in `kinds`.
    other: Optional[str] = None
    #: By the kind of the sensor (a name of `satelliteKinds`).
    kinds: dict[str, str] = field(default_factory=dict)

    def of(self, kind: str = "") -> Optional[str]:
        """The level for an image of that kind ('' : its kind is not known), None when none is given for it."""
        return self.kinds.get(kind, self.other)

    @property
    def by_kind(self) -> bool:
        """Whether the image's kind matters (else nothing needs reading for it)."""
        return any(label != self.other for label in self.kinds.values())

    def labels(self) -> list[str]:
        """The levels it names, each once."""
        return [x for x in dict.fromkeys((*self.kinds.values(), self.other)) if x]


def first_confidence_of(value: Any, problems: list[str], at: str) -> Optional[FirstConfidence]:
    """`defaultConfidence`; None (the reason in `problems`) when it cannot be used."""
    if isinstance(value, str):
        return FirstConfidence(value.strip())
    if not is_record(value):
        problems.append(f"{at} は確度の名前か、センサーの種別ごとの {{ \"光学\": \"確定\", \"SAR\": \"推定\", \"*\": \"不明\" }} で指定")
        return None
    other, by_kind = None, {}
    for key, label in value.items():
        if not isinstance(label, str):
            problems.append(f"{at} の「{key}」は確度の名前（文字列）で指定")
        elif _name(key) == ANY:
            other = label.strip()
        elif _name(key):
            by_kind[_name(key)] = label.strip()
    return FirstConfidence(other, by_kind)


def checked(first: FirstConfidence, levels: Iterable[str], kinds: Any, problems: list[str], at: str) -> FirstConfidence:
    """
    `first` with the kinds' names as `satelliteKinds` (`kinds`) writes them, without those it does not have and the levels
    that are none of `levels`, each said in `problems`.
    """
    levels = list(dict.fromkeys(levels))

    def level(label: Optional[str]) -> bool:
        if not label or label in levels:
            return True
        problems.append(f"{at} の「{label}」は確度（confidences）になし（{'・'.join(levels)}）")
        return False

    by_kind = {}
    for name, label in first.kinds.items():
        kind = kinds.named(name)
        if kind is None:
            problems.append(f"{at} の「{name}」は衛星の種別（satelliteKinds）になし（{'・'.join(kinds.names)}。ほかは *）")
        elif level(label):
            by_kind[kind.name] = label
    return FirstConfidence(first.other if level(first.other) else None, by_kind)


def check_first_confidences(vocabulary: Any, stores: Sequence[Any], kinds: Any) -> list[str]:
    """
    The settings' `defaultConfidence`s looked over once all of the file is read (and set as they can be used): the
    vocabulary's among the levels of the vocabulary and of the stores (each store offers it when it has that level), a
    store's among its own.
    """
    problems: list[str] = []
    common = [c.label for c in vocabulary.confidences]
    own = [[c.label for c in s.confidences] if s.confidences else common for s in stores]
    vocabulary.first_confidence = checked(vocabulary.first_confidence, [*common, *(x for labels in own for x in labels)], kinds,
                                          problems, "observationVocabulary.defaultConfidence")
    for i, (store, labels) in enumerate(zip(stores, own)):
        if store.first_confidence is not None:
            store.first_confidence = checked(store.first_confidence, labels, kinds, problems, f"observationStores[{i}].defaultConfidence")
    return problems
