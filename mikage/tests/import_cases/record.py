"""観測記録の一括取り込み（core/obs/record_import.py）: rows of a table or a layer, the records there, and what is saved."""
from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Optional

from mikage.core import classification
from mikage.core.obs import record_import as ri
from mikage.core.obs.model import Observation
from mikage.core.obs.stores import PartsError

from .classes import CLASSES, NAMES, T0, classification_of, records_there
from .common import Draw, answer_of, tally

KINDS = ("船舶 > 護衛艦", "船舶 > 護衛艦", "船舶>護衛艦", "護衛艦", "船舶", "支援船", "カーゴ", "航空機", "航空機 > 輸送機", "車両", "未知", "船舶 > なし", "", None)
#: The columns by item: their names (as exported, usual ones), and what a cell may hold.
COLUMNS = {
    "id": (("観測ID", "OBS_ID"), ("r1", "r2", "r3", "r4", "r9", "", None)),
    "image_id": (("画像ID", "scene_id"), ("img1", "img2", "img3", "img4", "img4", "", 20261201.0)),
    "image_name": (("画像名",), ("画像の名前", "", None)),
    "image_time": (("撮像日時", "datetime"), ("2026-12-01 09:00", "2026年12月2日", "20261203", 20261204, 1796050800, 1796050800000.0, "いつか", "", None,
                                          float("inf"), True, datetime(2026, 12, 5, tzinfo=timezone.utc))),
    "object": (("対象物", "名称"), (*NAMES, "", None)),
    "kind": (("種別", "class"), KINDS),
    "activity": (("活動",), ("停泊", "航行", "", None)),
    "present": (("有無", "present"), ("あり", "なし", "○", "×", "TRUE", "消失", "?", "", None, True, False, 1, 0.0)),
    "confidence": (("確度",), ("確定", "推定", "ほぼ", "", None)),
    "level": (("機密区分",), ("機密性2", "3", "機密性3", "秘密", "", None)),
    "category": (("情報の種類",), ("営業", "S,T", "ほか", "", None)),
    "note": (("備考", "memo"), ("覚え", "直した", "", None, 5.0)),
    "length": (("長さ（m）", "length"), ("120", "1,200", 120.0, 98.5, 0, "-5", "長い", "", None, True, "nan")),
    "heading": (("向き（度）",), ("90", 450, -30.5, "北", "", None)),
    "width": (("幅（m）",), ("20", 0.0, "広い", "", None)),
    "quantity": (("数量", "台数"), ("1", "3", "×30", "12 台", 4.0, "0", "2.5", "たくさん", "", None)),
    "parts": (("可動部",), ('[{"id": "hatch", "name": "ハッチ", "state": "閉"}]', '[{"name": "砲塔", "angle": -30, "value": 12}]',
                         '[{"name": "クレーン", "pos": 40, "state": "壊れた", "angle": 5}, {"name": "ハッチ", "pos": 5}]', '[{"name": "なし", "state": "開"}]',
                         '[{"name": "クレーン", "pos": 140}]', '[{"name": "昇降機", "angle": 400, "pos": 0}]', '[]', "{", '{"a": 1}', "", None)),
    "lon": (("経度", "x"), ("139.7", 139.70001, 139.8, "139.9", "200", "東", "", None)),
    "lat": (("緯度", "y"), ("35.6", 35.6, "35.6", 35.60001, "95", "北", "", None)),
}
#: The columns of parts as 標準（CSV） writes them, in place of `parts`.
PART_CELLS = {"ハッチ.状態": ("開", "閉", "半開", "", None), "砲塔.角度（度）": ("30", -45, "上", "", None), "砲塔.仰角": ("5", ""), "砲塔.数値": ("12", "高い", ""),
              "クレーン.位置（%）": ("40", 140, "端", "", None), "クレーン.状態": ("稼働", ""), "昇降機.位置（%）": ("10", ""), "ない部品.状態": ("開", "", None)}
#: The items of a record as a table written out has them.
WRITTEN = {"id": "id", "image_id": "image_id", "object": "object_name", "kind": "kind", "activity": "activity", "present": "present", "confidence": "confidence",
           "note": "note", "length": "length", "heading": "heading", "width": "width", "quantity": "quantity", "lon": "lon", "lat": "lat"}
#: How often an item has a column (0.5: the others).
OFTEN = {"image_id": 0.97, "kind": 0.9, "object": 0.85, "lon": 0.75, "id": 0.6}


class _Book:
    """What `apply` uses of an ObservationBook: the records read, and a store that may refuse some."""

    def __init__(self, records: list[Observation], fails: str, reviews: bool, whole: bool):
        self.records, self.fails, self.whole = list(records), fails, whole
        self.lock, self.store, self.said = threading.Lock(), self, []
        self.last_saved: set[str] = set()
        self.last_conflicts: set[str] = set()
        self.written: list[Observation] = []
        if reviews:
            self._reviewed = lambda rows, ask, mine: [replace(o, review_state="作業中" if mine(o.image_id) and ask else "") for o in rows]
            self._leveled = lambda rows, ask: [replace(o, level=o.level or "1") for o in rows]

    def observer(self) -> str:
        return "田中"

    def read_whole(self, things: Any) -> bool:
        return self.whole

    def _say(self, text: str) -> None:
        self.said.append(text)

    def save(self, rows: list[Observation]) -> None:
        self.written = list(rows)
        if self.fails == "parts":
            raise PartsError("可動部の表なし")
        if self.fails:
            self.last_saved = {o.id for o in rows[::2]}
            self.last_conflicts = {o.id for o in rows[1::4]}
            raise RuntimeError("" if self.fails == "silent" else "通信に失敗")


def _columns(d: Draw) -> tuple[dict[str, str], dict[str, tuple]]:
    """The columns chosen (item → column) and what the cells of each may hold."""
    chosen, cells = {}, {}
    share = d.one((0.2, 0.5, 0.8))
    for key, (names, values) in COLUMNS.items():
        if key == "lat" and "lon" not in chosen and d.chance(0.95) or not d.chance(OFTEN.get(key, share) if key != "lat" else 0.97):
            continue
        chosen[key] = d.one(names)
        cells[chosen[key]] = values
    if "parts" in chosen and d.chance(0.6):
        cells.pop(chosen["parts"])
        chosen["parts"] = ri.PART_COLUMNS
        cells.update((c, PART_CELLS[c]) for c in d.some(PART_CELLS, 0.6))
    return chosen, cells


def _rows(d: Draw, chosen: dict[str, str], cells: dict[str, tuple], records: list[Observation]) -> list[ri.SourceRow]:
    """
    The rows; most cells of the sound values (the first of each), so that not every row is an error. `records`: rows
    of a table written out from them, some cells changed.
    """
    sound = {"id": 6, "image_id": 5, "image_time": 6, "kind": 10, "present": 6, "confidence": 2, "length": 6, "heading": 3, "width": 2, "quantity": 5,
             "lon": 4, "lat": 4, "parts": 4}
    limits = {c: sound.get(key, len(cells[c])) for key, c in chosen.items() if c in cells}
    wild = d.one((0.0, 0.03, 0.12))
    out = []
    for n in range(2, 2 + d.number(1, 12)):
        values = {}
        for c, held in cells.items():
            values[c] = d.one(held) if d.chance(wild) or c not in limits else d.one(held[:limits[c]])
            if c == chosen.get("id") and d.chance(0.5):
                values[c] = ""
        if records and d.chance(0.8):
            was = d.one(records)
            values.update({chosen[k]: getattr(was, a) for k, a in WRITTEN.items() if k in chosen and (k == "id" or d.chance(0.7))})
        at = d.one(((139.7, 35.6), (139.8, 35.7), (139.9, 35.6), (139.70001, 35.6))) if d.chance(0.9 if "lon" not in chosen else 0.3) else (None, None)
        out.append(ri.SourceRow(n, values, *at))
        if d.chance(0.15):
            out.append(ri.SourceRow(n, dict(values), *at))
    return out


def case(seed: int) -> dict[str, Any]:
    d = Draw("record", seed)
    records = records_there(d)
    chosen, cells = _columns(d)
    sent_back = d.chance(0.3) and "id" in chosen
    rows = _rows(d, chosen, cells, records if sent_back else [])
    names = d.mixed([*cells, *d.maybe(0.3, (["fid"], ["メモ", "x"]), [])])
    guessed = ri.guess_mapping(names)
    mapping = guessed if d.chance(0.4) else chosen
    taxonomy = CLASSES if d.chance(0.93) else []
    levels = d.one((("確定", "推定"), ("確定", "推定", ""), ()))
    update = sent_back or d.chance(0.6)
    times: Optional[dict[str, int]] = d.maybe(0.6, ({"img1": T0, "img4": T0 + 5},), None)
    images: Optional[dict[str, str]] = d.maybe(0.5, ({"img1": "一枚目"},), None)
    marking = classification_of(d)
    book = _Book(records, d.maybe(0.25, ("parts", "some", "silent")), d.chance(0.3), d.chance(0.8))

    def work() -> dict[str, Any]:
        planned = ri.plan(rows, mapping, records, levels, taxonomy, update, times, images)
        found = {"guessed": guessed, "query": ri.query_for(rows, mapping, taxonomy), "planned": plain_plan(planned),
                 "summary": ri.summary(planned), "counts": ri.counts(planned)}
        outcome = ri.apply(book, planned)
        return {**found, "outcome": outcome, "text": outcome.text(), "said": book.said, "written": book.written,
                "after": sorted(o.id for o in book.records if o.id.startswith("r"))}

    classification.use(marking)
    try:
        return answer_of(work, (rows, mapping, records, taxonomy, levels, times, images))
    finally:
        classification.use(None)


def plain_plan(planned: list[ri.Planned]) -> list[dict[str, Any]]:
    return [{"row": p.number, "action": p.action, "label": p.label, "reason": p.reason, "warnings": p.warnings, "record": p.record,
             "changes": p.changes} for p in planned]


def summary(answer: dict[str, Any]) -> str:
    """What the case comes to, in a few words (beside its mark)."""
    return tally(p["action"] for p in answer["planned"])
