"""
建物台帳 (core/buildings.py; tsudo 2026-11-29): the settings file's `buildings`
(the ledger put in 見通し's place of its footprints), the values as the change
rows keep them, the attributes edited by hand, a building saved, put back to
its source's value and deleted with its change rows, and the changes since a
time (for the notices).
"""
from dataclasses import replace

import pytest

from mikage.core import buildings as bl
from mikage.core import edit_stamp
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, EsriError
from mikage.core.training import sample
from mikage.tests.building_fakes import REST, add_building_layers, buildings_config
from mikage.tests.fake_esri import FakeEsri


def _settings(**more):
    problems = []
    s = bl.building_settings_of({**buildings_config()["buildings"], **more}, problems)
    assert problems == []
    return s


def test_the_settings_and_the_sight_reading_the_ledger():
    s = _settings(viewWidth=2000)
    assert s.ledger.url == f"{REST}/2" and s.changes.url == f"{REST}/5" and s.view_width == 2000
    assert s.ledger.fields["category"] == "CATEGORY_ID" and s.changes.fields["field"] == "FIELD_NAME"
    problems = []
    assert bl.building_settings_of(f"{REST}/2", problems).ledger.url == f"{REST}/2" and problems == []
    assert bl.building_settings_of(1, problems) is None and problems
    problems = []
    bl.building_settings_of({"url": f"{REST}/2", "uses": "x", "viewWidth": 5}, problems)
    assert len(problems) == 2 and "uses" in problems[0]
    # The whole file: 見通し's buildings, 3D, links and openings are the ledger's; its targets its own.
    config, problems = parse_config(buildings_config())
    assert problems == []
    assert config.sight.footprints is config.buildings.ledger and config.sight.buildings3d.url == f"{REST}/3"
    assert config.sight.openings.url == f"{REST}/0" and config.sight.targets.url == f"{REST}/1"
    # The tables are the ledger's only: `sight` names none.
    config, problems = parse_config({"sight": {"footprints": f"{REST}/2", "openings": f"{REST}/0"}})
    assert problems == ["sight.footprints は使用不可のキー（targets・radius）", "sight.openings は使用不可のキー（targets・radius）"]
    assert config.buildings is None and config.sight.footprints is None and config.sight.openings is None


def test_values_as_the_change_rows_keep_them():
    assert bl.value_text("height", 12.0) == "12" and bl.value_text("height", 12.345) == "12.35" and bl.value_text("eave", None) == ""
    assert bl.value_text("levels", 3.0) == "3" and bl.value_text("name", " 倉庫 ") == "倉庫"
    day = bl.day_ms("2026-11-29")
    assert bl.value_text("stateDate", day) == "2026-11-29" and bl.value_of("stateDate", "2026-11-29") == day
    assert bl.value_of("height", "1,200.5") == 1200.5 and bl.value_of("levels", "2.6") == 3 and bl.value_of("height", "") is None
    assert bl.value_of("name", "") == ""
    assert bl.manual_names("height_m, CATEGORY_ID、HEIGHT_M") == ("HEIGHT_M", "CATEGORY_ID") and bl.manual_text(["a", "A", "b"]) == "A,B"
    a = bl.LedgerBuilding("B", name="倉庫", height=10, rings=[sample._sight_ring(0, 0, 10, 10)])
    b = bl.LedgerBuilding("B", name="倉庫", height=10.001, rings=[sample._sight_ring(0, 0, 10, 10)[::-1]])
    # The same (two decimals; the ring the other way round).
    assert bl.differences(a, b) == []
    c = bl.LedgerBuilding("B", name="倉庫 A", height=12, rings=[sample._sight_ring(0, 0, 20, 10)])
    assert [d[0] for d in bl.differences(a, c)] == ["name", "height", "SHAPE"]
    assert bl.check_building(bl.LedgerBuilding("B")) == ["外形なし（地図で描く）"]
    assert "軒の高さが高さより高い" in bl.check_building(bl.LedgerBuilding("B", height=5, eave=6, rings=a.rings))


def test_a_building_saved_put_back_and_deleted(monkeypatch):
    monkeypatch.setattr(edit_stamp, "user_name", lambda: "田中")
    fake = FakeEsri()
    add_building_layers(fake)
    client, s = EsriClient(fake), _settings()
    found = bl.load_in_box(client, s, (*sample._sight_at(-100, -100), *sample._sight_at(100, 100)))
    assert [b.id for b in found] == ["BLD-0001", "BLD-0003", "BLD-0002"]
    assert [b.id for b in bl.search_buildings(client, s, "サンプル 倉庫")] == ["BLD-0001"]
    assert [b.id for b in bl.buildings_at(client, s, *sample._sight_at(0, 0))] == ["BLD-0001"]
    warehouse = found[0]
    assert warehouse.category == "WAREHOUSE" and warehouse.levels == 2 and warehouse.state == bl.IN_USE
    # Its height seen on an image: marked as edited by hand, one change row.
    saved = bl.save_building(client, s, warehouse.with_value("height", 11.0), warehouse, "画像 A", "IMG-A")
    assert saved.problem == "" and saved.building.manual == ("HEIGHT_M",)
    row = fake.layers[f"{REST}/2"].rows[0]["attributes"]
    assert row["HEIGHT_M"] == 11.0 and row["MANUAL_FIELDS"] == "HEIGHT_M"
    change = fake.layers[f"{REST}/5"].rows[-1]["attributes"]
    assert (change["FIELD_NAME"], change["OLD_VALUE"], change["NEW_VALUE"], change["CHANGE_SOURCE"], change["IMAGE_ID"]) == (
        "HEIGHT_M", "10", "11", "画像 A", "IMG-A")
    # Nothing changed: nothing written.
    assert bl.save_building(client, s, saved.building, saved.building).changes == []
    # Put back: the value before the first hand change, the mark off.
    changes = bl.load_changes(client, s, "BLD-0001")
    assert bl.source_value(changes, "HEIGHT_M").old == "10"
    back = bl.revert_value(client, s, saved.building, "HEIGHT_M")
    assert back.building.height == 10.0 and back.building.manual == () and back.changes[0].source == bl.REVERT_SOURCE
    assert bl.source_value(bl.load_changes(client, s, "BLD-0001"), "HEIGHT_M").old == "10"
    # A new one (ADDED), then deleted (DELETED keeps its outline).
    new = bl.LedgerBuilding(bl.new_building_id(), name="新館", state=bl.IN_USE, rings=[sample._sight_ring(80, 40, 110, 60)])
    added = bl.save_building(client, s, new, None, "資料 B")
    assert added.building.oid is not None and [c.field for c in added.changes] == [bl.ADDED]
    gone = bl.delete_building(client, s, added.building, "画像 C")
    assert gone.changes[0].field == bl.DELETED and fake.layers[f"{REST}/5"].rows[-1]["geometry"]["rings"]
    assert all(r["attributes"]["BUILDING_ID"] != new.id for r in fake.layers[f"{REST}/2"].rows)
    # The changes since a time (the notices of a state changed), by their attribute.
    since = bl.load_changes_since(client, s, 0, ["BUILDING_STATE"])
    assert since == []
    bl.save_building(client, s, back.building.with_value("state", bl.DEMOLISHED), back.building, "画像 D")
    since = bl.load_changes_since(client, s, 0, ["BUILDING_STATE"])
    assert [(c.building, c.new) for c in since] == [("BLD-0001", bl.DEMOLISHED)]


def test_only_what_was_changed_here_is_written(monkeypatch):
    """2026-12-28: a note saved from a list read in the morning put back the height someone had corrected since, and its mark."""
    monkeypatch.setattr(edit_stamp, "user_name", lambda: "田中")
    fake = FakeEsri()
    add_building_layers(fake)
    client, s = EsriClient(fake), _settings()
    ledger = fake.layers[f"{REST}/2"]
    old = bl.load_by_ids(client, s, ["BLD-0001"])[0]
    bl.save_building(client, s, old.with_value("height", 11.0), old, "佐藤さん")
    saved = bl.save_building(client, s, replace(old, note="メモ", state=bl.UNKNOWN), old)
    row = ledger.rows[0]["attributes"]
    assert (row["NOTE"], row["BUILDING_STATE"], row["HEIGHT_M"]) == ("メモ", bl.UNKNOWN, 11.0)
    assert row["MANUAL_FIELDS"] == "HEIGHT_M,BUILDING_STATE" and saved.building.manual == ("HEIGHT_M", "BUILDING_STATE")
    # Shown as it is in the ledger now, and the record of the changes says what was there (2026-12-28: someone else's change
    # was not on the list until it was read again, and 「高さ 12→15」 was recorded twice when two people gave the same height).
    assert saved.building.height == 11.0 and [c.field for c in saved.changes] == ["BUILDING_STATE", "NOTE"]
    again = bl.save_building(client, s, old.with_value("height", 11.0), old)
    assert again.changes == [] and again.building.note == "メモ"
    higher = bl.save_building(client, s, old.with_value("height", 14.0), old)
    assert [(c.old, c.new) for c in higher.changes] == [("11", "14")]
    bl.save_building(client, s, higher.building.with_value("height", 11.0), higher.building)
    # Put back the state: the height and its mark stay.
    bl.revert_value(client, s, replace(old, state=bl.UNKNOWN), "BUILDING_STATE")
    assert (row["BUILDING_STATE"], row["HEIGHT_M"], row["MANUAL_FIELDS"]) == (bl.IN_USE, 11.0, "HEIGHT_M")
    # A text longer than its column is said, not cut.
    ledger.lengths = {"BUILDING_NAME": 20}
    with pytest.raises(ValueError) as e:
        bl.save_building(client, s, replace(old, name="長い名前" * 6), old)
    assert str(e.value) == "建物名は 20 文字以内で入力（今は 24 文字）" and row["BUILDING_NAME"] == old.name
    # Deleted by someone since: said so.
    ledger.rows.pop(0)
    with pytest.raises(EsriError) as e:
        bl.save_building(client, s, replace(old, note="もう一度"), old)
    assert e.value.code == "E302"


def test_a_new_building_saved_again_after_a_lost_answer_is_not_added_twice():
    fake = FakeEsri()
    add_building_layers(fake)
    client, s = EsriClient(fake), _settings()
    new = bl.LedgerBuilding(bl.new_building_id(), name="新館", state=bl.IN_USE, rings=[sample._sight_ring(80, 40, 110, 60)])
    n = len(fake.layers[f"{REST}/2"].rows)
    first = bl.save_building(client, s, new)
    again = bl.save_building(client, s, replace(new, name="新館（2 回目）"))
    rows = fake.layers[f"{REST}/2"].rows
    assert len(rows) == n + 1 and rows[-1]["attributes"]["BUILDING_NAME"] == "新館（2 回目）" and again.building.oid == first.building.oid


def test_a_new_building_the_server_took_twice_is_one_at_the_next_read():
    """Qt sends a request again by itself when the connection ends before the answer (core/added_rows.py)."""
    fake = FakeEsri()
    add_building_layers(fake)
    client, s = EsriClient(fake), _settings()
    ledger = fake.layers[f"{REST}/2"]
    new = bl.LedgerBuilding(bl.new_building_id(), name="新館", state=bl.IN_USE, rings=[sample._sight_ring(80, 40, 110, 60)])
    saved = bl.save_building(client, s, new).building
    row = next(r for r in ledger.rows if r["attributes"]["OBJECTID"] == saved.oid)
    ledger.add({k: v for k, v in row["attributes"].items() if k != "OBJECTID"}, row.get("geometry"))
    assert [b.oid for b in bl.load_by_ids(client, s, [new.id])] == [saved.oid]
    assert sum(1 for r in ledger.rows if r["attributes"]["BUILDING_ID"] == new.id) == 1


def test_an_import_change_row_ends_what_put_back_goes_to():
    def row(field, old, new, source, at):
        return bl.BuildingChange("B", field, old, new, source, at=at)

    changes = [row("HEIGHT_M", "8", "9", "取り込み（OSM 2026-10-01）", 1), row("HEIGHT_M", "9", "12", "画像", 2),
               row("HEIGHT_M", "12", "13", "画像", 3)]
    assert bl.source_value(changes, "height_m").old == "9"
    assert bl.source_value(changes + [row("HEIGHT_M", "13", "14", "取り込み（OSM 2026-11-01）", 4)], "HEIGHT_M") is None
    assert bl.BuildingChange("B", "SHAPE").what(bl.DEFAULT_BUILDING_FIELDS) == "外形"
    assert bl.BuildingChange("B", "category_id").what(bl.DEFAULT_BUILDING_FIELDS) == "用途"


@pytest.mark.parametrize("box,inside", [((0, 0, 1, 1), True), ((5, 5, 6, 6), False)])
def test_in_box(box, inside):
    b = bl.LedgerBuilding("B", rings=[[(0.5, 0.5), (2, 0.5), (2, 2)]])
    assert bl.in_box(b, box) is inside


def test_the_ledger_in_the_tables_of_the_analysis_and_the_chat():
    from mikage.core import data_chat
    from mikage.core.analysis import esri_tables

    config, problems = parse_config({**buildings_config(), "namedAreas": {"url": f"{REST}/7", "categories": f"{REST}/8"}})
    assert problems == []
    tables = {t.kind: t for t in esri_tables(config)}
    assert tables["building"].name == "TBL_BUILDING" and tables["areaCategory"].name == "TBL_AREA_CATEGORY"
    change = tables["buildingChange"]
    assert change.name == "TBL_BUILDING_CHANGE" and (change.roles["at"], change.roles["by"]) == ("CREATED_DATE", "CREATED_USER")
    schema = data_chat.schema_of(data_chat.offered_tables(list(tables.values())))
    assert {"TBL_BUILDING", "TBL_BUILDING_CHANGE", "TBL_AREA_CATEGORY"} <= set(schema.names)
    rules = data_chat.rules_text(schema)
    assert "建物の用途は TBL_BUILDING.CATEGORY_ID = TBL_AREA_CATEGORY.CATEGORY_ID（用途の名前は CATEGORY_NAME）" in rules
    assert "TBL_BUILDING_CHANGE の FIELD_NAME = 'BUILDING_STATE' の行（いつは CREATED_DATE）" in rules
    assert "状態（使用中・建設中・解体済み・不明）" in data_chat.schema_text(schema)
