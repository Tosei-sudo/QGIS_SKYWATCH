"""
建物台帳's state changes in 通報 (tsudo 2026-11-30 「通報の方にも入れようやっぱり」, card 「抽出に入れる＋手でも追加」):
the buildings meeting a geofence whose state became 建設中・解体済み are lines of the formats as records are, scored by
their place, and kept once in the log (OBS_ID their CHANGE_ID, ITEM_TYPE buildingChange).
"""
import json
import time

from mikage.core import buildings as bl
from mikage.core.esri import EsriClient
from mikage.core.obs.alert_buildings import change_items, pick_changes
from mikage.core.obs.alerts import (
    Geofence, Moment, alert_settings_of, build_lines, load_log, manual_items, reported_ids, score_note, write_log,
)
from mikage.core.obs.model import Observation
from mikage.tests.building_fakes import REST, add_building_layers
from mikage.tests.fake_esri import FakeEsri, FakeLayer

DAY = 86_400_000
LOG = "https://x/FeatureServer/12"
FENCES = "https://x/FeatureServer/11"
FIELDS = ["imageTime", {"source": "kind", "level": 1}, {"source": "kind", "level": -1}, "objectName", "activity", "note", "area",
          "item", "buildingId", "buildingName", "stateBefore", "stateAfter", "changeSource", "imageId", "recordedBy",
          {"source": "present", "map": {"false": "消失"}}]


def square(lon, lat, half=0.0002):
    return [[[lon - half, lat - half], [lon - half, lat + half], [lon + half, lat + half], [lon + half, lat - half], [lon - half, lat - half]]]


def ledger():
    fake = FakeEsri()
    add_building_layers(fake, rows=False, only={2, 5})
    buildings, changes = fake.layers[f"{REST}/2"], fake.layers[f"{REST}/5"]
    buildings.add({"BUILDING_ID": "BLD-1", "BUILDING_NAME": "第1格納庫", "BUILDING_STATE": bl.DEMOLISHED, "CATEGORY_ID": "C-HANGAR",
                   "STATE_DATE": bl.day_ms("2026-11-27")}, {"rings": square(139.70, 35.60)})
    buildings.add({"BUILDING_ID": "BLD-2", "BUILDING_NAME": "倉庫", "BUILDING_STATE": bl.BUILDING_UP}, {"rings": square(139.80, 35.60)})
    buildings.add({"BUILDING_ID": "BLD-3", "BUILDING_NAME": "遠くの倉庫", "BUILDING_STATE": bl.BUILDING_UP}, {"rings": square(140.50, 35.60)})
    now = int(time.time() * 1000)
    for cid, bid, old, new, at, source, image, by in (
            ("C1", "BLD-1", bl.IN_USE, bl.DEMOLISHED, now - DAY, "画像 B", "IMG-B", "佐藤"),
            ("C2", "BLD-2", "", bl.IN_USE, now - 3 * DAY, "", "", "田中"),  # not a state told of
            ("C3", "BLD-2", bl.IN_USE, bl.BUILDING_UP, now - 2 * DAY, "", "", "田中"),
            ("C4", "BLD-3", bl.IN_USE, bl.BUILDING_UP, now - DAY, "", "", "田中"),  # in no geofence
            ("C5", "BLD-1", "", bl.BUILDING_UP, now - 90 * DAY, "", "", "田中")):  # before the period
        changes.add({"CHANGE_ID": cid, "BUILDING_ID": bid, "FIELD_NAME": "BUILDING_STATE", "OLD_VALUE": old, "NEW_VALUE": new,
                     "CHANGE_SOURCE": source, "IMAGE_ID": image, "CREATED_DATE": at, "CREATED_USER": by}, None)
    return fake, bl.building_settings_of({"url": f"{REST}/2", "changes": f"{REST}/5"}, []), now


FENCE_LIST = [Geofence("第1基地", square(139.70, 35.60, 0.01), weight=1.0, name_en="Base 1"),
              Geofence("港", square(139.80, 35.60, 0.01), weight=0.5)]


def alerts(extra=None):
    problems = []
    s = alert_settings_of({"formats": [{"name": "速報", "fields": FIELDS, "timeZone": "UTC", "dateFormat": "%Y-%m-%d"}],
                           "geofences": FENCES, "table": LOG, **(extra or {})}, problems)
    assert problems == []
    return s


def test_the_changes_are_lines_of_the_formats_highest_place_first():
    fake, s, now = ledger()
    client, a = EsriClient(fake), alerts()
    items = pick_changes(client, s, a, FENCE_LIST, now - 30 * DAY, now, categories={"c-hangar": "格納庫"})
    assert [(i.record.id, i.areas, i.score, i.item_type) for i in items] == [
        ("C1", ["第1基地"], 100.0, "buildingChange"), ("C3", ["港"], 50.0, "buildingChange")]
    assert score_note(items[0]) == "場所 100"
    lines = build_lines(items, a.format(), Moment(now))
    # imageTime: the 確認日 while the building is still so; else when the change was written.
    # (The 確認日 is the start of 2026-11-27 on this PC; the format says the day in UTC, the day before east of it.)
    seen = time.strftime("%Y-%m-%d", time.gmtime(bl.day_ms("2026-11-27") / 1000))
    assert lines[0] == seen + "|建物|格納庫|第1格納庫|解体済み|使用中 → 解体済み（画像 B）|第1基地|建物の変化|BLD-1|第1格納庫|使用中|解体済み|画像 B|IMG-B|佐藤|消失"
    assert lines[1].startswith(time.strftime("%Y-%m-%d", time.gmtime((now - 2 * DAY) / 1000)) + "|建物|建物|倉庫|建設中|使用中 → 建設中|港|建物の変化|BLD-2|倉庫|")
    # The period's end, the changes reported, the least score.
    assert [i.record.id for i in pick_changes(client, s, a, FENCE_LIST, now - 30 * DAY, now - DAY - 60_000)] == ["C3"]
    assert [i.record.id for i in pick_changes(client, s, a, FENCE_LIST, now - 30 * DAY, now, reported={"C1"})] == ["C3"]
    assert [i.record.id for i in pick_changes(client, s, alerts({"score": {"minScore": 60}}), FENCE_LIST, now - 30 * DAY, now)] == ["C1"]
    # No geofences: none (as 通知 ▸ 建物).
    assert pick_changes(client, s, a, [], now - 30 * DAY, now) == []


def test_the_states_of_the_notices_or_the_default_ones():
    fake, s, now = ledger()
    client, a = EsriClient(fake), alerts()
    assert bl.alert_states(s) == (bl.BUILDING_UP, bl.DEMOLISHED)
    off = bl.building_settings_of({"url": f"{REST}/2", "changes": f"{REST}/5", "notice": False}, [])
    assert bl.alert_states(off) == (bl.BUILDING_UP, bl.DEMOLISHED)
    only = bl.building_settings_of({"url": f"{REST}/2", "changes": f"{REST}/5", "notice": {"states": ["解体済み"]}}, [])
    assert [i.record.id for i in pick_changes(client, only, a, FENCE_LIST, now - 30 * DAY, now)] == ["C1"]


def test_added_by_hand_whatever_the_geofences():
    fake, s, now = ledger()
    client, a = EsriClient(fake), alerts()
    far = bl.state_changes(client, s, now - 30 * DAY, (bl.BUILDING_UP,))
    far = [n for n in far if n.change.id == "C4"]
    items = change_items(far, FENCE_LIST, a, manual=True)
    assert [(i.record.id, i.areas, i.rules, i.manual, i.score) for i in items] == [("C4", [], ["手動"], True, 50.0)]
    assert change_items(far, FENCE_LIST, a) == []


def test_kept_once_in_the_log_with_its_item_type():
    fake, s, now = ledger()
    client, a = EsriClient(fake), alerts()
    log = fake.add_layer(LOG, FakeLayer({n: "esriFieldTypeString" for n in ("OBS_ID", "REPORT_NAME", "TEXT", "REPORTED_BY", "BATCH_ID", "ITEM_TYPE")}
                                        | {"REPORTED_AT": "esriFieldTypeDate"}, ""))
    items = pick_changes(client, s, a, FENCE_LIST, now - 30 * DAY, now)
    at = Moment(now=now, user="tsudo", count=len(items))
    assert write_log(client, a, a.format(), items[:1], build_lines(items[:1], a.format(), at), at) == 1
    adds = json.loads(next(f for u, f in fake.asked if u.endswith("/applyEdits"))["adds"])
    assert (adds[0]["attributes"]["OBS_ID"], adds[0]["attributes"]["ITEM_TYPE"]) == ("C1", "buildingChange")
    assert reported_ids(client, a) == {"C1"}
    assert [i.record.id for i in pick_changes(client, s, a, FENCE_LIST, now - 30 * DAY, now, reported=reported_ids(client, a))] == ["C3"]
    rows = load_log(client, a)
    assert [(r.obs_id, r.item_type, r.building_change) for r in rows] == [("C1", "buildingChange", True)]
    # A record's row: no ITEM_TYPE.
    o = Observation("r1", "IMG", "img", now, "OBJ", "船A", "船舶", "航行", True, "", 139.70, 35.60, now, now, building_id="BLD-1")
    mine = manual_items([o], FENCE_LIST)
    assert write_log(client, a, a.format(), mine, build_lines(mine, a.format(), at), at) == 1
    row = next(r["attributes"] for r in log.rows if r["attributes"]["OBS_ID"] == "r1")
    assert row.get("ITEM_TYPE") is None
    line = build_lines(mine, a.format(), at)[0].split("|")
    assert line[7:13] == ["観測記録", "BLD-1", "", "", "", ""]
    # The building of a change.
    assert bl.load_change(client, s, "C3").building == "BLD-2" and bl.load_change(client, s, "ZZ") is None
