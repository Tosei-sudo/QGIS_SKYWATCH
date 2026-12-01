"""
建物台帳 段階 3 (tsudo 2026-11-29 「全部」): the states a building went
through (状態の移り変わり, from its BUILDING_STATE changes, each since the 確認日
saved with it), and 通知 ▸ 建物's settings (`buildings.notice`) and reading
(the buildings whose state became 建設中・解体済み lately).
"""
import time
from dataclasses import dataclass

from mikage.core import buildings as bl
from mikage.core.esri import EsriClient
from mikage.tests.building_fakes import REST, add_building_layers
from mikage.tests.fake_esri import FakeEsri

DAY = 86_400_000


@dataclass
class Fence:
    name: str
    rings: list


def square(lon, lat, half=0.0002):
    return [[[lon - half, lat - half], [lon - half, lat + half], [lon + half, lat + half], [lon + half, lat - half], [lon - half, lat - half]]]


def change(field, old, new, at, source="", image="", by="田中", oid=None):
    return bl.BuildingChange("BLD-1", field, old, new, source, image, by=by, at=at, oid=oid)


class TestTimeline:
    def test_the_states_oldest_first_each_since_its_check_day(self):
        b = bl.LedgerBuilding("BLD-1", "第1格納庫", state=bl.DEMOLISHED, state_date=bl.day_ms("2026-11-20"))
        changes = [
            change(bl.ADDED, "", "第1格納庫", bl.day_ms("2025-01-10"), source="手入力"),
            change("BUILDING_STATE", bl.BUILDING_UP, bl.IN_USE, bl.day_ms("2026-02-12") + 3_600_000, "画像 A", "IMG-A"),
            change("STATE_DATE", "", "2026-02-10", bl.day_ms("2026-02-12") + 3_600_000 + 500),
            change("HEIGHT_M", "10", "12", bl.day_ms("2026-03-01")),
            change("BUILDING_STATE", bl.IN_USE, bl.DEMOLISHED, bl.day_ms("2026-11-21"), "画像 B", by="佐藤"),
        ]
        steps = bl.state_timeline(b, list(reversed(changes)))
        assert [(s.state, bl.day_text(s.since), s.now) for s in steps] == [
            (bl.BUILDING_UP, "2025-01-10", False), (bl.IN_USE, "2026-02-10", False), (bl.DEMOLISHED, "2026-11-21", True)]
        assert (steps[1].source, steps[1].image, steps[2].by) == ("画像 A", "IMG-A", "佐藤")

    def test_without_a_state_change_the_state_now(self):
        b = bl.LedgerBuilding("BLD-1", state=bl.IN_USE, state_date=bl.day_ms("2026-10-01"), source="OSM")
        assert bl.state_timeline(b, [change("HEIGHT_M", "1", "2", 5)]) == [bl.StateStep(bl.IN_USE, bl.day_ms("2026-10-01"), "OSM", now=True)]
        assert bl.state_timeline(bl.LedgerBuilding("BLD-1"), []) == []

    def test_a_state_set_by_an_import_after_the_last_change_comes_last(self):
        b = bl.LedgerBuilding("BLD-1", state=bl.UNKNOWN)
        steps = bl.state_timeline(b, [change("BUILDING_STATE", "", bl.IN_USE, 10)])
        assert [(s.state, s.now) for s in steps] == [(bl.IN_USE, False), (bl.UNKNOWN, True)]


class TestNoticeSettings:
    def test_on_by_default_off_with_false(self):
        problems = []
        s = bl.building_settings_of({"url": f"{REST}/2", "changes": f"{REST}/5"}, problems)
        assert problems == [] and s.notice == bl.NoticeSettings(60.0, 30.0, (bl.BUILDING_UP, bl.DEMOLISHED))
        assert bl.building_settings_of({"url": f"{REST}/2", "notice": False}, problems).notice is None and problems == []

    def test_seconds_days_and_states(self):
        problems = []
        s = bl.notice_settings_of({"seconds": 5, "days": 7, "states": ["解体済み", "解体済み"]}, "buildings.notice", problems)
        assert problems == [] and s == bl.NoticeSettings(bl.MIN_NOTICE_SECONDS, 7.0, (bl.DEMOLISHED,))
        assert bl.notice_settings_of(0, "n", problems).seconds == 0 and problems == []
        bl.notice_settings_of({"states": ["壊れた"], "days": 0, "every": 3}, "buildings.notice", problems)
        assert problems == ["buildings.notice.every は使用できないキー（seconds・days・states）",
                            "buildings.notice.days は 1〜3650 の日数で指定（既定 30）",
                            "buildings.notice.states は状態（使用中・建設中・解体済み・不明）の配列で指定"]


class TestStateNotices:
    def test_the_buildings_become_under_construction_or_demolished_lately(self):
        fake = FakeEsri()
        add_building_layers(fake, rows=False, only={2, 5})
        ledger, changes = fake.layers[f"{REST}/2"], fake.layers[f"{REST}/5"]
        ledger.add({"BUILDING_ID": "BLD-1", "BUILDING_NAME": "第1格納庫", "BUILDING_STATE": bl.DEMOLISHED}, {"rings": square(139.70, 35.60)})
        ledger.add({"BUILDING_ID": "BLD-2", "BUILDING_NAME": "倉庫", "BUILDING_STATE": bl.IN_USE}, {"rings": square(139.80, 35.60)})
        ledger.add({"BUILDING_ID": "BLD-3", "BUILDING_NAME": "遠くの倉庫", "BUILDING_STATE": bl.BUILDING_UP}, {"rings": square(139.90, 35.60)})
        now = int(time.time() * 1000)
        for i, (bid, field, old, new, at) in enumerate((("BLD-1", "BUILDING_STATE", bl.IN_USE, bl.DEMOLISHED, now - DAY),
                                                         ("BLD-2", "BUILDING_STATE", bl.BUILDING_UP, bl.IN_USE, now - DAY),
                                                         ("BLD-2", "HEIGHT_M", "1", "2", now - DAY),
                                                         ("BLD-9", "BUILDING_STATE", bl.IN_USE, bl.BUILDING_UP, now - 2 * DAY),
                                                         ("BLD-1", "BUILDING_STATE", "", bl.BUILDING_UP, now - 90 * DAY),
                                                         ("BLD-3", "BUILDING_STATE", bl.IN_USE, bl.BUILDING_UP, now - 3 * DAY))):
            changes.add({"CHANGE_ID": f"C{i}", "BUILDING_ID": bid, "FIELD_NAME": field, "OLD_VALUE": old, "NEW_VALUE": new,
                         "CHANGE_SOURCE": "画像", "CREATED_DATE": at, "CREATED_USER": "田中"}, None)
        s = bl.building_settings_of({"url": f"{REST}/2", "changes": f"{REST}/5"}, [])
        client = EsriClient(fake)
        assert bl.notices_possible(client, s) == ""
        found = bl.state_notices(client, s, now - 30 * DAY)
        assert [(n.change.id, n.label, n.change.new, n.building is not None) for n in found] == [
            ("C0", "第1格納庫", bl.DEMOLISHED, True), ("C3", "BLD-9", bl.BUILDING_UP, False), ("C5", "遠くの倉庫", bl.BUILDING_UP, True)]
        # tsudo 2026-11-30 「ジオフェンスと当たったら」: those meeting a geofence of 通報 only (one gone from the ledger can't be told).
        base = Fence("第1基地", square(139.7002, 35.60, 0.0005))
        edge = Fence("港の端", [[[139.9001, 35.5], [139.95, 35.5], [139.95, 35.7], [139.9001, 35.7], [139.9001, 35.5]]])
        found = bl.state_notices(client, s, now - 30 * DAY, fences=[base, edge, Fence("海", square(140.5, 35.0))])
        assert [(n.change.id, n.fences) for n in found] == [("C0", ("第1基地",)), ("C5", ("港の端",))]
        assert bl.state_notices(client, s, now - 30 * DAY, fences=[]) == []
