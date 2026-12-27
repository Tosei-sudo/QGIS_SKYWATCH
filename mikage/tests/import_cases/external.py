"""観測記録の取り込み（外部判読、core/obs/external_import.py）: a system's file, the records there, and what is saved."""
from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Optional

from mikage.core import classification
from mikage.core.obs import external_import as ei
from mikage.core.obs.class_ids import MemberIds
from mikage.core.obs.model import Observation
from mikage.core.obs.reviews import Review

from .classes import CLASSES, NAMES, T0, classification_of, records_there
from .common import Draw, answer_of, tally

SYSTEM = "判読システムA"
IDS = tuple(f"A-{i}" for i in range(1, 9))
THINGS = ("TRK-1", "TRK-2")
#: What a record's keys may hold: the sound values, and those the schema (or the plan) refuses.
VALUES: dict[str, tuple[tuple, tuple]] = {
    "id": (IDS, ("", " A-1", 5, None, "長" * 65)),
    "time": (("2026-12-01T09:12:00+09:00", "2026-12-02T00:00Z", "2026-12-03 09:12:30.5+09:00"), ("2026-12-01", "2026-02-30T00:00:00Z", 5, None)),
    "lon": ((139.7, 139.8, 139.70001, 139), (200, "139.7", None)), "lat": ((35.6, 35.7, 35), (-95, "35", None)),
    "kind": (("船舶 > 護衛艦", "船舶>護衛艦", "船舶 > 護衛艦 > 改良型", "船舶", "航空機", "船舶 > 貨物船", "航空機 > 輸送機", "船舶 > なし"), ("護衛艦", "未知", "", None, 5)),
    "classId": (("k-dd", "k-air", "k-ship", "k-cargo"), ("なし", "", " k-dd")),
    "name": ((*NAMES, None, ""), (5, "長" * 256)), "thing": ((*THINGS, *THINGS, None, ""), (5,)), "objectId": (("OBJ-T1", "OBJ-T2", "OBJ-T9", None), (5,)),
    "present": ((True, True, False, None), ("はい", 1)), "activity": (("停泊", "航行", " 航行 ", None), (5,)), "confidence": (("確定", "推定", None), ("ほぼ", 5)),
    "quantity": ((1, 3, 12, None), (0, 2.5, "3")), "length": ((120, 98.5, None), (-1, 0, "120")), "width": ((20, None), (-1,)),
    "heading": ((0, 90, 359.5, None), (360, -5, "北")), "note": (("覚え", "直した", " 前後 ", None), (5, "長" * 4001)),
    "recordedBy": (("田中", "判読システムA", None), (5,)),
    "image": (({"id": "img1", "name": "一枚目", "satellite": "WV03"}, {"id": "img2"}, {"id": "img3", "satellite": "GE01"}, None), ({}, {"id": ""}, "img1", {"id": "img1", "x": 1})),
}
#: What makes the file refused as a whole: other values of its keys, a key left out, or no object at all (None).
REFUSED = ({"system": " A"}, {"system": 5}, {"system": "長" * 256}, {"records": []}, {"records": {}}, {"version": 2}, {"format": "x"}, {"extra": 1},
           {"defaults": {"id": "A-1"}}, {"defaults": {"quantity": 0, "image": {"id": 5}}}, {"defaults": {"note": 5}}, {"defaults": []},
           "system", "records", None)
SOUND = ("id", "time", "lon", "lat")
OFTEN = {"kind": 0.85, "classId": 0.25, "name": 0.55, "thing": 0.2, "objectId": 0.12, "image": 0.6}


class _Error(Exception):
    def __init__(self, text: str, code: str):
        super().__init__(text)
        self.code = code


class _Reviews:
    """The 確認 queue of a store: a review that waits already, or none; read by image, or by its area's id."""

    config = SimpleNamespace(fields={"areaId": "AREA_ID"})

    def __init__(self, waiting: bool):
        self.waiting = waiting
        self.saved: list[Review] = []

    def of_image(self, image_id: str) -> list[Review]:
        return [Review("w1", image_id=image_id, area_id=f"system:{SYSTEM}", record_ids=("r1",))] if self.waiting else []

    def find(self, where: str) -> list[Review]:
        return [Review("w2", area_id=where.split("'")[1], record_ids=("r2",))] if self.waiting else []

    def save(self, reviews: list[Review]) -> None:
        self.saved += reviews


class _Store:
    """What `apply` uses of a store: one that may refuse some of the records."""

    def __init__(self, fails: str, reviews: Optional[_Reviews]):
        self.fails, self.reviews = fails, reviews
        self.written: list[Observation] = []
        self.new: list[str] = []

    def expect_new(self, ids: list[str]) -> None:
        self.new = list(ids)

    def save(self, rows: list[Observation]) -> None:
        self.written = list(rows)
        if self.fails:
            self.last_saved = {o.id for o in rows[::3]}
            self.last_conflicts = {o.id for o in rows[1::3]}
            raise _Error("保存に失敗", self.fails)


def _record(d: Draw, wild: float, share: float) -> Any:
    """A record of the file: each key with a sound value, now and then one that is refused."""
    if d.chance(wild / 4):
        return d.one(("記録", 5, [], None))
    out = {}
    for key, (sound, wrong) in VALUES.items():
        if d.chance(wild):
            out[key] = d.one(wrong)
        elif d.chance(1 - wild / 2 if key in SOUND else OFTEN.get(key, share)):
            out[key] = d.one(sound)
    if d.chance(wild):
        out["知らない"] = 1
    return out


def _file(d: Draw) -> Any:
    wild, share = d.one((0.0, 0.0, 0.005, 0.03)), d.one((0.1, 0.4))
    out: dict[str, Any] = {"system": SYSTEM, "records": [_record(d, wild, share) for _ in range(d.number(1, 12))]}
    if d.chance(0.35):
        out["defaults"] = {k: d.one(VALUES[k][0]) for k in d.some(ei.DEFAULT_KEYS, 0.3)}
    if d.chance(0.3):
        out.update(format="mikage-observations", version=1)
    if d.chance(0.1):
        # A file refused as a whole.
        change = d.one(REFUSED)
        if change is None:
            return d.one(([], "x", 5))
        if isinstance(change, str):
            out.pop(change)
        else:
            out.update(change)
    return out


def _sent(d: Draw, text: str, records: list[Observation], classes: ei.Classes) -> list[Observation]:
    """The records there after the file was taken in once, a day before."""
    data = ei.parse_text(text)
    before = [o.record for o in ei.plan(data, records, classes, T0 - 86_400_000)] if data.usable else []
    sent = [o for o in before if o is not None and o.ai is not None and o.ai.source == ei.EXTERNAL_READING]
    changes = ({}, {}, {}, {"note": "前の備考"}, {"length": 50.0}, {"lat": 35.61}, {"updated_by": "鈴木"}, {"deleted_at": T0}, {"kind": "車両"}, {"object_name": "前の名前"})
    now = {o.id: replace(o, object_id=o.object_id if o.object_id in ("OBJ-T1", "OBJ-T2") else f"OBJ-S{i}", **d.one(changes)) for i, o in enumerate(sent)}
    return [*(o for o in records if o.id not in now), *now.values()]


def case(seed: int) -> dict[str, Any]:
    d = Draw("external", seed)
    value = _file(d)
    text = json.dumps(value, ensure_ascii=False)
    if d.chance(0.01):
        text = text[:-1]
    ours = d.mixed([ei.record_id_of(SYSTEM, i) for i in IDS])
    records = records_there(d, 8, tuple(ours[:d.number(2, 8)]))
    again = d.chance(0.45)
    taxa = CLASSES if d.chance(0.95) else []
    classes = ei.Classes(list(taxa), MemberIds(taxa) if d.chance(0.8) else None, d.chance(0.7), d.one((["確定", "推定"], [])))
    buildings: Optional[dict] = d.maybe(0.5, ({(139.7, 35.6): "B1", (139.8, 35.7): "B2"},), None)
    levels: Optional[dict] = d.maybe(0.5, ({"img1": "3//S", "img2": "1"},), None)
    store = _Store(d.maybe(0.3, ("E305", "E301", "E302")), _Reviews(d.chance(0.5)) if d.chance(0.5) else None)
    marking = classification_of(d)
    if again:
        # The file sent before: its records are there, some changed since by a person or by the system.
        records = _sent(d, text, records, classes)
    known = [*ours, *(ei.thing_id_of(SYSTEM, t) for t in THINGS)]
    as_kept = d.chance(0.8)

    def kept(o: Observation) -> Observation:
        """A store without the columns of 読んだ種別 and 数量."""
        return replace(o, read_kind="", quantity=None)

    def work() -> dict[str, Any]:
        data = ei.parse_text(text, "file.json")
        found: dict[str, Any] = {"file": data, "usable": data.usable}
        if not data.usable:
            return {**found, "result": ei.ImportResult(problems=data.problems).text()}
        more = {} if as_kept else {"kept": kept}
        outcomes = ei.plan(data, records, classes, T0 + 5, buildings, levels=levels, **more)
        result = ei.ImportResult("file.json", SYSTEM, "共有", True, outcomes=outcomes)
        found.update(records=ei.record_query(data), things=ei.thing_query(data, taxa), points=ei.points_of(data), images=ei.image_ids(data),
                     outcomes=[dict(vars(o)) for o in outcomes], text=result.text(), json=result.as_json(), ok=result.ok)
        found["saved"] = ei.apply(store, outcomes)
        return {**found, "written": store.written, "new": store.new, "reviews": store.reviews.saved if store.reviews else [],
                "after": [(o.action, o.reason) for o in outcomes]}

    classification.use(marking)
    try:
        return answer_of(work, (value, records, taxa, buildings, levels), known)
    finally:
        classification.use(None)


def summary(answer: dict[str, Any]) -> str:
    """What the case comes to, in a few words (beside its mark)."""
    if not answer["usable"]:
        return "refused"
    return tally(o["result"] for o in answer["json"]["records"])
