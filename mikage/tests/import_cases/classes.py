"""The classification the record cases are read against: individuals with other names and plans of their own, two classes of one name."""
from __future__ import annotations

from typing import Any

from mikage.core.classification import Classification
from mikage.core.config import parse_config
from mikage.core.obs.ai_origin import EXTERNAL_READING, AiOrigin
from mikage.core.obs.model import Observation
from mikage.core.obs.parts import PartValue, plan_of
from mikage.core.obs.taxonomy import Member, Taxon

from .common import Draw

#: 2026-12-01 00:00 JST, and a day (ms).
T0, DAY = 1796050800000, 86_400_000
SHIP_PLAN = plan_of({"outline": [[0, 0], [100, 0], [100, 20], [0, 20]], "parts": [
    {"id": "hatch", "name": "ハッチ", "states": ["開", "閉"], "at": [10, 5, 10, 5]},
    {"id": "gun", "name": "砲塔", "shape": "turn", "at": [80, 10, 8], "value": {"name": "仰角", "unit": "°"}},
    {"id": "crane", "name": "クレーン", "shape": "rail", "at": [0, 0, 100, 0], "states": ["稼働", "停止"]},
    {"id": "mark", "name": "居住区"}]})
OWN_PLAN = plan_of({"parts": [{"id": "hatch", "name": "ハッチ", "states": ["開", "閉", "半開"]}, {"id": "lift", "name": "昇降機", "shape": "rail",
                                                                                "arm": 10, "at": [0, 0, 50, 0]}]})
CLASSES = [
    Taxon(["船舶"], id="k-ship", plan=SHIP_PLAN), Taxon(["船舶", "護衛艦"], id="k-dd", name_label="艦名", members=["いずも", "かが", "DDH-183"], member_info={
        "いずも": Member("いずも", {"別名": "出雲、IZUMO"}, id="m-izumo"), "かが": Member("かが", id="m-kaga", plan=OWN_PLAN)}),
    Taxon(["船舶", "護衛艦", "改良型"], id="k-dd2"), Taxon(["船舶", "貨物船"], id="k-cargo", specs={"別名": "カーゴ"}),
    Taxon(["船舶", "支援船"], id="k-aid"), Taxon(["航空機"], id="k-air", name_label="機番", members=["N123", "5123"]),
    Taxon(["航空機", "支援船"], id="k-air-aid"), Taxon(["航空機", "輸送機"]), Taxon(["車両"], id="k-car"),
]
NAMES = ("いずも", "かが", "出雲", "izumo", "DDH-183", "ＤＤＨ－１８３", "ddh 183", "N123", "n-123", "5123", "新しい船", "新しい 船", "護衛艦", "対象物", "x")
LEVELS: Classification = parse_config({"classification": {
    "levels": [{"name": "機密性1", "code": "1"}, {"name": "機密性2", "code": "2", "mark": "【機2】"}, {"name": "機密性3", "code": "3"}],
    "categories": [{"name": "営業", "code": "S"}, {"name": "技術", "code": "T"}], "default": "機密性1", "tables": {"TBL_OBSERVATION": "機密性2"},
}})[0].classification


def records_there(d: Draw, most: int = 9, ids: tuple[str, ...] = ()) -> list[Observation]:
    """The records read: a few things on a few images, some deleted, some of one thing under two names."""
    out = []
    for i in range(d.number(0, most)):
        kind = d.one(("船舶 > 護衛艦", "船舶 > 護衛艦", "航空機", "船舶", "船舶 > 貨物船", "前の分類", ""))
        thing = d.number(1, 5)
        name = d.one(NAMES[:10]) if d.chance(0.6) else ("いずも", "かが", "N123", "船舶-1", "DDH-183")[thing - 1]
        by = d.one(("判読システムA", "田中", ""))
        made = T0 - d.number(1, 9) * DAY
        out.append(Observation(
            id=ids[i] if i < len(ids) else f"r{i + 1}", image_id=d.one(("img1", "img2", "img3", "")), image_name="画像", image_time=d.maybe(0.8, (made, T0, T0 + DAY), None),
            object_id=f"OBJ-T{thing}", object_name=name, kind=kind, activity=d.maybe(0.5, ("停泊", "航行")), present=d.chance(0.85),
            note=d.maybe(0.3, ("覚え",)), lon=d.one((139.7, 139.70001, 139.8)), lat=35.6, created_at=made, updated_at=made + 1000 * i,
            deleted_at=made + DAY if d.chance(0.12) else None, length=d.maybe(0.4, (120.0, 98.5), None), heading=d.maybe(0.3, (90.0,), None),
            width=d.maybe(0.2, (20.0,), None), quantity=d.maybe(0.15, (3,), None), confidence=d.maybe(0.4, ("確定", "推定")), recorded_by=by,
            updated_by=by if d.chance(0.7) else d.one(("鈴木", "")), member_id=d.maybe(0.2, ("m-izumo", "m-kaga")), level=d.maybe(0.2, ("2", "3//S", "ほか")),
            parts=tuple(d.some((PartValue("hatch", "ハッチ", "開"), PartValue("gun", "砲塔", angle=30.0), PartValue("old", "古い部品", "開")), 0.15)),
            ai=d.maybe(0.5, (AiOrigin(EXTERNAL_READING, layer="判読システムA", result_id="A-1"),), d.maybe(0.1, (AiOrigin("AI検出", layer="L"),), None)),
            building_id=d.maybe(0.2, ("B1",))))
    return out


def classification_of(d: Draw) -> Any:
    """The settings of 機密区分 a case is read with: none for most."""
    return LEVELS if d.chance(0.35) else None
