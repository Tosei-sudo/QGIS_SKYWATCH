"""手元用ダッシュボードの入力部品「撮像依頼（簡易）」 (core/dash_inputs/request.py): the form's values and the tree (the save: test_dash_inputs_stage3.py)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pytest

from mikage.core.dash_inputs import request as part
from mikage.core.request.model import ImagingRequest, day_bounds
from mikage.tests.test_request_pick import SATS

SQUARE = [[[139.0, 35.0], [139.1, 35.0], [139.1, 35.1], [139.0, 35.1]]]


def test_rings_are_checked_and_closed():
    assert part.rings_of(SQUARE) == [[*SQUARE[0], SQUARE[0][0]]]
    assert part.rings_of([[*SQUARE[0], SQUARE[0][0]]]) == [[*SQUARE[0], SQUARE[0][0]]]
    for bad, why in ((None, "地図のパネルで描く"), ([[[139, 35], [139.1, 35]]], "3 点以上"), ([[[139, 95], [1, 1], [2, 2]]], "範囲外"),
                     ([[["a", 35], [1, 1], [2, 2]]], "経度・緯度でない"), (["x"], "形が不正")):
        with pytest.raises(part.RequestInputError, match=why):
            part.rings_of(bad)


def test_the_tree_and_the_satellites_picked():
    tree = part.tree_of(SATS)
    assert [k["name"] for k in tree] == ["光学", "SAR"]
    optical = tree[0]["children"]
    assert [s["name"] for s in optical] == ["OPT", "WorldView"]
    opt1 = optical[0]["children"][0]
    # A satellite of several modes: a group of its modes.
    assert opt1["name"] == "OPT 1" and [m["name"] for m in opt1["children"]] == ["Spot", "Strip"]
    keys = {leaf["name"]: leaf["key"] for leaf in opt1["children"]}
    wv = {s["name"]: s["key"] for s in optical[1]["children"]}
    # A whole series: the series; a satellite: by name; one mode of two: the mode too.
    assert part.satellites_picked(SATS, list(wv.values())).series == ["WorldView"]
    p = part.satellites_picked(SATS, [wv["WorldView-3"]])
    assert (p.series, p.satellites, p.modes) == ([], ["WorldView-3"], [])
    p = part.satellites_picked(SATS, [keys["Spot"]])
    assert (p.series, p.satellites, p.modes) == (["OPT"], [], ["Spot"])


@dataclass
class Area:
    id: str = "NA-000001"
    name: str = "横須賀"
    rings: object = None
    owner_group: str = "第1チーム"
    priority: int = 300


def test_the_request_made():
    base = ImagingRequest(id="R-1", group="既定", requester="tsudo", off_nadir_max=20)
    body = {"name": " 港の様子 ", "start": "2026-12-20", "end": "2026-12-22", "kind": "光学", "level": "高",
            "area": {"rings": SQUARE}, "note": "急ぎ", "managementNo": "A-1", "group": "第2チーム"}
    r = part.request_of(body, base, SATS, today=date(2026, 12, 19))
    assert (r.name, r.kind, r.priority, r.group, r.category, r.achieve, r.note, r.management_no) == \
        ("港の様子", "光学", 300, "第2チーム", "臨時", "期間内1回", "急ぎ", "A-1")
    assert (r.start, r.end) == (day_bounds(date(2026, 12, 20))[0], day_bounds(date(2026, 12, 22))[1])
    assert r.rings == [[*SQUARE[0], SQUARE[0][0]]] and r.id == "R-1" and r.off_nadir_max == 20
    # From a 共有の関心地域: its name, shape and team; the 重要度 chosen still wins.
    area = Area(rings=[[*SQUARE[0], SQUARE[0][0]]])
    r = part.request_of({**body, "name": "", "group": ""}, base, SATS, area)
    assert (r.name, r.group, r.named_area_id, r.area_follow, r.priority) == ("横須賀", "第1チーム", "NA-000001", True, 300)
    for bad, why in (({**body, "start": "12/20"}, "日付（年-月-日）"), ({**body, "end": "2026-12-01"}, "後に"),
                     ({**body, "kind": "赤外"}, "種別は"), ({**body, "level": "特急"}, "重要度は"), ({**body, "name": ""}, "名前"),
                     ({**body, "start": "2026-12-01", "end": "2026-12-02"}, "すでに終わって")):
        with pytest.raises(part.RequestInputError, match=why):
            part.request_of(bad, base, SATS, today=date(2026, 12, 19))
