"""The observations as CSV, as the viewer writes them (observations.ts `observationsCsv`)."""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Collection, Iterable, Optional

from .. import classification
from ..util import formula_safe, iso_text
from .flows import away_ids, time_key
from .geo import to_fixed
from .candidates import candidate_state, names_text
from .model import Observation, absent_word, quantity_of, unseen_label
from .taxonomy import kind_of, path_of
from .thing_title import OWN_NAMES, ClassNames


def local_time(t: Optional[float]) -> str:
    """`yyyy-mm-dd hh:mm` in local time ('' when unknown)."""
    if t is None or not math.isfinite(t):
        return ""
    return datetime.fromtimestamp(t / 1000).strftime("%Y-%m-%d %H:%M")


def _iso(t: Optional[float]) -> str:
    return "" if t is None or not math.isfinite(t) else iso_text(t)


def _cell(v) -> str:
    # Notes and names are other people's text: never a formula in Excel.
    text = "" if v is None else formula_safe(v) if isinstance(v, str) else str(v)
    return '"' + text.replace('"', '""') + '"' if re.search(r'[",\r\n]', text) else text


def depth_columns(records: Iterable[Observation], name: str = "分類") -> list[str]:
    """A column per level of the kinds (分類1 the top)."""
    depth = max([1, *(len(path_of(o.kind)) for o in records)])
    return [f"{name}{i + 1}" for i in range(depth)]


#: A part's values as columns: (what, its title after the part's name).
PART_VALUES = (("state", "状態"), ("pos", "位置（%）"), ("angle", "角度（度）"), ("value", "数値"))


def part_columns(records: Iterable[Observation]) -> list[tuple[str, str, str]]:
    """The 可動部 columns of some records: (title, part name, value), the parts in the order first met, the values said."""
    said: dict[str, set] = {}
    for o in records:
        for p in o.parts:
            have = said.setdefault(p.name, set())
            for what, _ in PART_VALUES:
                if getattr(p, what) not in (None, ""):
                    have.add(what)
    return [(f"{name}.{title}", name, what) for name, have in said.items() for what, title in PART_VALUES if what in have]


def part_cell(o: Observation, name: str, what: str) -> str:
    v = next((p for p in o.parts if p.name == name), None)
    x = getattr(v, what) if v is not None else None
    if x is None:
        return ""
    return x if isinstance(x, str) else to_fixed(x, 1)


def observations_csv(records: list[Observation], places: Optional[dict] = None, fences: Optional[dict] = None,
                     away: Optional[Collection[str]] = None, names: ClassNames = OWN_NAMES) -> str:
    """
    The CSV of observations (with a BOM, for spreadsheets), by thing and in
    flow order; with `places` (record id → its named areas, smallest first)
    the columns 地名・地名の種別・含まれる地名, with `fences` (record id →
    geofence names) ジオフェンス; 数量 (2026-11-24: the things a record stands for, empty for 消失・不可), then the AI
    result it was made from (2026-11-27: 出どころ…継続の判定, empty for a record a person made); 消失・不在 (2026-12-18:
    「消失」 or 「不在」 for a record of a thing not there, `away` the ids of the 不在 ones from the things' whole records,
    None: from these records alone, flows.away_ids); 確認の状態 while some record
    has one (2026-12-05), 候補の種別 while some record has some (their classes as `names` calls them), 機密区分 with `classification` (2026-12-23); then the 可動部
    (2026-12-01) the records say, a column a part and value (「ブーム.状態」「ブーム.角度（度）」…, those said; the angle
    from the thing's front, clockwise; a moving part's 「クレーン 1.位置（%）」 from its rail's first end).
    """
    levels = depth_columns(records)
    parts = part_columns(records)
    # 確認の状態 (2026-12-05): a column while some record has one (a store with the reviews).
    reviewed = any(o.review_state for o in records)
    # 候補の種別 (2026-12-10): their names and what became of them, while some record has some.
    candidates = any(o.candidates for o in records)
    # 機密区分 (2026-12-23): a column with `classification`, or while some record has one.
    leveled = bool(classification.current()) or any(o.level for o in records)
    level_parts = {"level": "機密区分", **({"category": "情報の種類"} if classification.current().categories or any(classification.split(o.level)[1] for o in records) else {})}
    away = set(away_ids(records) if away is None else away)
    head = ["観測ID", "対象物ID", "対象物", "種別", *levels, "活動", "有無", "確度", "撮像日時", "画像ID", "画像", "経度", "緯度", "長さ（m）", "向き（度）",
            "幅（m）", "備考", "記録者", "更新者", "登録日時", "更新日時", "削除日時",
            *(("地名", "地名の種別", "含まれる地名") if places is not None else ()), *(("ジオフェンス",) if fences is not None else ()), "数量",
            "出どころ", "AI結果のレイヤー", "AI結果ID", "AI確信度", "AIモデル", "AI検出日時", "継続の判定", "消失・不在", *(("確認の状態",) if reviewed else ()),
            *(("候補の種別", "候補の状態") if candidates else ()), *(level_parts.values() if leveled else ()), *(c[0] for c in parts)]
    rows = []
    for o in sorted(records, key=lambda o: (o.object_id, time_key(o), o.created_at)):
        path = path_of(o.kind)
        rows.append([
            o.id, o.object_id, o.object_name, kind_of(path), *(path[i] if i < len(path) else "" for i in range(len(levels))),
            o.activity, unseen_label(o.unseen) if o.unseen else "あり" if o.present else "なし", o.confidence or "", _iso(o.image_time), o.image_id, o.image_name,
            to_fixed(o.lon, 7), to_fixed(o.lat, 7), "" if o.length is None else to_fixed(o.length, 1), "" if o.heading is None else to_fixed(o.heading, 1),
            "" if o.width is None else to_fixed(o.width, 1), o.note, o.recorded_by or "", o.updated_by or "", _iso(o.created_at), _iso(o.updated_at), _iso(o.deleted_at),
        ])
        if places is not None:
            mine = places.get(o.id) or []
            rows[-1] += [mine[0].name if mine else "", mine[0].kind if mine else "", "・".join(dict.fromkeys(a.name for a in mine))]
        if fences is not None:
            rows[-1].append("・".join(fences.get(o.id) or []))
        rows[-1].append(quantity_of(o) or "")
        ai = o.ai
        rows[-1] += ["", "", "", "", "", "", ""] if ai is None else [
            ai.source, ai.layer, ai.result_id, "" if ai.score is None else f"{ai.score:.4f}".rstrip("0").rstrip("."), ai.model,
            _iso(ai.detected_at), ai.continuation]
        rows[-1].append("" if o.present or o.unseen else absent_word(o.id in away))
        if reviewed:
            rows[-1].append(o.review_state)
        if candidates:
            rows[-1] += [names_text(o.candidates, names=names), candidate_state(o)]
        if leveled:
            rows[-1] += [classification.own("TBL_OBSERVATION", o.level, part=part) for part in level_parts]
        rows[-1] += [part_cell(o, name, what) for _, name, what in parts]
    return "\ufeff" + "\r\n".join(",".join(_cell(c) for c in r) for r in [head, *rows]) + "\r\n"


def csv_file_name(now_ms: float) -> str:
    """observations_20261025.csv"""
    return f"observations_{datetime.fromtimestamp(now_ms / 1000).strftime('%Y%m%d')}.csv"
