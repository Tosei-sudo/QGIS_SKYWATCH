"""管理番号リスト (core/area_lists.py, 2026-12-04): the lists, who sees them, their 管理番号 saved, and the ratings by area."""
from dataclasses import replace

import pytest

from mikage.core.area_lists import (
    EVERYONE, NOT_FOUND, PERSONAL, STOPPED, TEAM, AreaIdList, ListedArea, area_rating, check_list, copy_name, delete_list,
    load_lists, merged_ids, new_list, parse_ids, problems_text, resolve, save_ids, save_list, share_of, visible_where,
)
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, EsriError
from mikage.core.image_reviews import ImageReview
from mikage.core.named_areas import areas_by_id
from mikage.core.obs.alerts import DEFAULT_PLACE_FIELDS
from mikage.tests.fake_esri import FakeEsri, FakeLayer, sent_again

AREAS = "https://x/arcgis/rest/services/Alerts/FeatureServer/3"
LISTS = "https://x/arcgis/rest/services/Alerts/FeatureServer/6"
ITEMS = "https://x/arcgis/rest/services/Alerts/FeatureServer/7"
S, I, T = "esriFieldTypeString", "esriFieldTypeInteger", "esriFieldTypeDate"
EDIT = {"CREATED_USER": S, "CREATED_DATE": T, "UPDATED_USER": S, "UPDATED_DATE": T}
LIST_FIELDS = {"LIST_ID": S, "LIST_NAME": S, "SHARE_LEVEL": S, "TEAM_NAME": S, "OWNER_USER": S, "NOTE": S, **EDIT}
ITEM_FIELDS = {"LIST_ID": S, "NAMED_AREA_ID": S, "SORT_ORDER": I, **EDIT}


def box(w, s, e, n):
    return {"rings": [[[w, s], [w, n], [e, n], [e, s], [w, s]]]}


def setup():
    fake = FakeEsri()
    areas = fake.add_layer(AREAS, FakeLayer({**{v: S for v in DEFAULT_PLACE_FIELDS.values()}, "ACTIVE": "esriFieldTypeSmallInteger"},
                                            "esriGeometryPolygon"))
    lists = fake.add_layer(LISTS, FakeLayer(dict(LIST_FIELDS), None))
    items = fake.add_layer(ITEMS, FakeLayer(dict(ITEM_FIELDS), None))
    areas.add({"NAME": "横須賀港", "NAMED_AREA_ID": "NA-000101", "ACTIVE": 1}, box(139.70, 35.26, 139.80, 35.34))
    areas.add({"NAME": "横須賀本港", "NAMED_AREA_ID": "NA-000102", "ACTIVE": 1}, box(139.735, 35.285, 139.765, 35.315))
    areas.add({"NAME": "旧港", "NAMED_AREA_ID": "NA-000050", "ACTIVE": 0}, box(139.0, 35.0, 139.1, 35.1))
    config, problems = parse_config({"namedAreas": {"url": AREAS, "lists": LISTS, "listItems": ITEMS}})
    assert problems == []
    return EsriClient(fake), config.named_areas, lists, items


def test_settings_need_both_tables():
    _client, named, _lists, _items = setup()
    assert named.lists.lists.url == LISTS and named.lists.items.url == ITEMS
    c, problems = parse_config({"namedAreas": {"url": AREAS, "lists": LISTS}})
    assert c.named_areas.lists is None and any("listItems" in p for p in problems)
    c, problems = parse_config({"namedAreas": AREAS})
    assert c.named_areas.lists is None and problems == []


def test_ids_typed_or_pasted():
    assert parse_ids("NA-000101\nNA-000102, na-000101\tＮＡ－０００１０３；'NA-1'") == ["NA-000101", "NA-000102", "NA-000103", "NA-1"]
    assert parse_ids("  ") == []


def test_share_and_who_sees_a_list():
    assert share_of("") == EVERYONE and share_of(None) == EVERYONE and share_of("TEAM") == TEAM and share_of("user") == PERSONAL
    assert share_of("チーム") == TEAM
    team = AreaIdList("1", "港", TEAM, "第1班", "sato")
    assert team.seen_by("SATO", []) and team.seen_by("tanaka", ["第1班"]) and not team.seen_by("tanaka", ["第2班"])
    assert team.share_text() == "チーム（第1班）" and not team.owned_by("tanaka")
    mine = AreaIdList("2", "自分", PERSONAL, "", "sato")
    assert mine.seen_by("sato", []) and not mine.seen_by("tanaka", ["第1班"])
    assert AreaIdList("3", "全員", EVERYONE, owner="sato").seen_by("tanaka", [])
    _client, named, _lists, _items = setup()
    where = visible_where(named.lists.lists, "tanaka", ["第1班", "O'Neil"])
    assert "SHARE_LEVEL = '全員'" in where and "UPPER(OWNER_USER) = 'TANAKA'" in where and "'O''NEIL'" in where


def test_check_list():
    other = AreaIdList("1", "港の定点", EVERYONE)
    assert check_list(new_list("港の定点", "sato"), [other]) == ["「港の定点」は同じ名前のリストがある"]
    assert check_list(new_list("", "sato"), []) == ["名前が必要"]
    assert check_list(new_list("A", "sato", TEAM, "第2班"), [], ["第1班"]) == ["「第2班」は自分のチーム以外（自分が入っているチームだけ選択可能）"]
    assert check_list(new_list("A", "sato", TEAM, ""), [], ["第1班"]) == ["チームを選択"]
    assert check_list(new_list("A", "sato", TEAM, "第1班"), [], ["第1班"]) == []
    assert copy_name("港", [AreaIdList("1", "港 のコピー")]) == "港 のコピー 2"


def test_a_text_longer_than_its_column_is_said_not_cut():
    client, named, lists, _items = setup()
    lists.lengths = {"NOTE": 4}
    with pytest.raises(ValueError, match="メモは 4 文字以内で入力（今は 5 文字）"):
        save_list(client, named.lists, new_list("一覧", "sato", note="長いメモ。"), None)
    assert lists.rows == []


def test_ids_qt_sent_again_are_one_row_each():
    client, named, lists, items = setup()
    mine = save_list(client, named.lists, new_list("一覧", "sato", ids=["NA-000101"]), None)
    sent_again(client.transport, 3)
    save_ids(client, named.lists, mine, ["NA-000101", "NA-000102"], None)
    assert len(items.rows) == 4 and [x.ids for x in load_lists(client, named.lists, "sato", [])] == [("NA-000101", "NA-000102")]
    assert [r["attributes"]["NAMED_AREA_ID"] for r in items.rows] == ["NA-000101", "NA-000102"]


def test_saved_read_and_deleted():
    client, named, lists, items = setup()
    sources = named.lists
    mine = save_list(client, sources, new_list("自分の確認用", "sato", ids=["NA-000102", "NA-000101"]), None)
    team = save_list(client, sources, new_list("第1班の港", "sato", TEAM, "第1班", ids=["NA-000101"]), None)
    everyone = save_list(client, sources, new_list("全員の港", "yamada", EVERYONE, ids=["NA-000001"]), None)
    assert mine.oid is not None and len(lists.rows) == 3 and len(items.rows) == 4
    # tanaka (in 第1班) sees everyone's and the team's, not sato's own.
    seen = load_lists(client, sources, "tanaka", ["第1班"])
    assert [x.name for x in seen] == ["全員の港", "第1班の港"]
    assert [x.name for x in load_lists(client, sources, "tanaka", [])] == ["全員の港"]
    by_sato = {x.name: x for x in load_lists(client, sources, "SATO", [])}
    # sato sees the team's list they made though not (or no longer) in the team.
    assert set(by_sato) == {"全員の港", "第1班の港", "自分の確認用"} and by_sato["自分の確認用"].ids == ("NA-000102", "NA-000101")
    # The 管理番号 changed: one taken out, one added, the order turned.
    saved = save_ids(client, sources, mine, ["NA-000101", "NA-000103"], None)
    assert saved.ids == ("NA-000101", "NA-000103")
    rows = sorted((f["attributes"]["SORT_ORDER"], f["attributes"]["NAMED_AREA_ID"]) for f in items.rows
                  if f["attributes"]["LIST_ID"] == mine.id)
    assert rows == [(1, "NA-000101"), (2, "NA-000103")]
    # Renamed and shared: the row changed, not added.
    renamed = save_list(client, sources, AreaIdList(**{**saved.__dict__, "name": "確認用", "share": EVERYONE}), None)
    assert renamed.name == "確認用" and len(lists.rows) == 3
    assert "確認用" in [x.name for x in load_lists(client, sources, "tanaka", [])]
    delete_list(client, sources, team, None)
    assert len(lists.rows) == 2 and not any(f["attributes"]["LIST_ID"] == team.id for f in items.rows)
    assert everyone.ids == ("NA-000001",)


def test_what_another_person_changed_of_a_list_since_it_was_read_stays():
    # 2026-12-28: the whole row and every 管理番号 written as this PC had read them put the other's changes back.
    client, named, lists, items = setup()
    sources = named.lists
    save_list(client, sources, new_list("港", "sato", EVERYONE, ids=["NA-1", "NA-2", "NA-3"]), None)
    [sato] = load_lists(client, sources, "sato", [])
    [tanaka] = load_lists(client, sources, "tanaka", [])
    # sato, its owner, keeps it to themselves; tanaka then writes its メモ and adds a 管理番号.
    save_list(client, sources, replace(sato, share=PERSONAL), None, original=sato)
    saved = save_list(client, sources, replace(tanaka, note="確認済み"), None, original=tanaka)
    row = lists.rows[0]["attributes"]
    assert (row["SHARE_LEVEL"], row["NOTE"], row["LIST_NAME"]) == (PERSONAL, "確認済み", "港") and saved.share == PERSONAL
    assert saved.ids == ("NA-1", "NA-2", "NA-3")
    save_ids(client, sources, sato, ["NA-1", "NA-3", "NA-4"], None, was=sato.ids)
    after = save_ids(client, sources, tanaka, ["NA-1", "NA-2", "NA-3", "NA-5"], None, was=tanaka.ids)
    assert after.ids == ("NA-1", "NA-3", "NA-4", "NA-5") == load_lists(client, sources, "sato", [])[0].ids
    # Deleted meanwhile: said, no rows of a list that is not there.
    delete_list(client, sources, after, None)
    for change in (lambda: save_ids(client, sources, tanaka, ["NA-9"], None, was=tanaka.ids),
                   lambda: save_list(client, sources, replace(tanaka, note="x"), None, original=tanaka)):
        with pytest.raises(EsriError, match="リスト「港」は別の PC で削除済み"):
            change()
    assert items.rows == [] and lists.rows == []


def test_merged_ids():
    was = ["A", "B", "C"]
    assert merged_ids(was, ["C", "A", "D"], was) == ["C", "A", "D"]
    # Another PC took B out, added X and moved C first: this one's addition and removal on that.
    assert merged_ids(was, ["A", "B", "C", "D"], ["C", "A", "X"]) == ["C", "A", "X", "D"]
    assert merged_ids(was, ["B", "C"], ["C", "A", "X"]) == ["C", "X"]
    # Moved here: this order, what the other added after it.
    assert merged_ids(was, ["B", "A", "C"], ["A", "X", "C"]) == ["A", "C", "X"]
    # Both added the same (another case): once.
    assert merged_ids(was, ["A", "B", "C", "x"], ["A", "B", "C", "X"]) == ["A", "B", "C", "X"]


def test_areas_resolved():
    client, named, _lists, _items = setup()
    ids = ["NA-000101", "na-000102", "NA-000050", "NA-999999"]
    listed = resolve(ids, areas_by_id(client, named, ids, None))
    assert [(a.id, a.usable, a.problem) for a in listed] == [
        ("NA-000101", True, ""), ("na-000102", True, ""), ("NA-000050", False, STOPPED), ("NA-999999", False, NOT_FOUND)]
    assert listed[0].label == "横須賀港（NA-000101）" and listed[3].label == "NA-999999"
    assert problems_text(listed) == "停止中: NA-000050、見つからない: NA-999999"
    assert problems_text([ListedArea("A", object())]) == ""


def test_rating_by_area():
    rows = [ImageReview("IMG", "不可"), ImageReview("IMG", "可", "NA-000101", "横須賀港"), ImageReview("IMG", "一部", "", "横須賀本港")]
    assert area_rating(rows, "na-000101").rating == "可" and not area_rating(rows, "NA-000101").whole
    assert area_rating(rows, "NA-000102", "横須賀本港").rating == "一部"
    whole = area_rating(rows, "NA-000001", "東京湾")
    assert whole.rating == "不可" and whole.whole and whole.text == "不可（画像全体）"
    assert area_rating(None, "NA-000101").text == ""
