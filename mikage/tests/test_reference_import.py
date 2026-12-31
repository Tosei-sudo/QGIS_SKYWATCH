"""
参考情報の JSON 取り込み (tsudo, 2026-11-25): the schema (the sample fits it;
its lengths and link types are the plugin's), the file checked with it, the
dry run (新規・更新・変更なし・重複・エラー, the place from lon/lat or a named
area, warnings) and the import (infos added and updated, links added once).
"""
import json
import os

from mikage.core import reference_import as ri
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.json_schema import validate
from mikage.core.named_areas import OrgArea
from mikage.core.reference_info import ITEM_TYPES, LinkTarget, add_links, load_infos, load_links
from mikage.core.shapes import circle_around, in_rings
from mikage.core.time_text import parse_time
from mikage.tests.fake_esri import FakeEsri, FakeLayer, sent_again

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAMPLE = os.path.join(ROOT, "docs", "reference-info", "sample.json")
INFOS = "https://x/arcgis/rest/services/Events/FeatureServer/2"
LINKS = "https://x/arcgis/rest/services/Events/FeatureServer/3"
S, T = "esriFieldTypeString", "esriFieldTypeDate"
INFO_TYPES = {"INFO_ID": S, "TITLE": S, "INFO_TIME": T, "PUBLISHED_AT": T, "SOURCE": S, "SOURCE_REF": S, "RELIABILITY": S, "SUMMARY": S,
              "KIND": S, "NAMED_AREA_ID": S, "NOTE": S, "CREATED_USER": S, "CREATED_DATE": T, "UPDATED_USER": S, "UPDATED_DATE": T}
#: The default table's lengths (docs/admin/esri-tables.md).
LENGTHS = {"INFO_ID": 64, "TITLE": 255, "SOURCE": 255, "SOURCE_REF": 1000, "RELIABILITY": 64, "SUMMARY": 4000, "KIND": 1000,
           "NAMED_AREA_ID": 255, "NOTE": 2000}
BAY = [[[139.65, 35.3], [140.1, 35.3], [140.1, 35.65], [139.65, 35.65], [139.65, 35.3]]]
AREAS = [OrgArea(oid=1, id="NA-000001", name="東京湾", aliases=("江戸湾",), rings=None),
         OrgArea(oid=2, id="NA-000002", name="相模湾"), OrgArea(oid=3, id="NA-000003", name="大島"), OrgArea(oid=4, id="NA-000004", name="大島")]


def setup(links=True, lengths=None):
    fake = FakeEsri()
    infos = fake.add_layer(INFOS, FakeLayer(dict(INFO_TYPES), "esriGeometryPoint"))
    infos.extra["fields"] = [{"name": "OBJECTID", "type": "esriFieldTypeOID"}] + [
        {"name": n, "type": t, **({"length": (lengths or LENGTHS)[n]} if n in (lengths or LENGTHS) else {})} for n, t in INFO_TYPES.items()]
    table = fake.add_layer(LINKS, FakeLayer({"INFO_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "LABEL": S, "CREATED_USER": S, "CREATED_DATE": T}, ""))
    config, problems = parse_config({"referenceInfo": {"layer": INFOS, **({"links": LINKS} if links else {})}})
    assert problems == []
    return EsriClient(fake), config.reference_info, infos, table


def known(**more):
    asked = []

    def shapes(areas):
        asked.append([a.oid for a in areas])
        return {1: BAY}

    return ri.Known(areas=AREAS, shapes=shapes, reliabilities=("確定", "推定", "不明"), kinds=("船舶", "船舶 > 支援船"), **more), asked


def file(*infos, **top):
    return ri.parse_text(json.dumps({"infos": list(infos), **top}, ensure_ascii=False), "test.json")


def test_the_sample_fits_the_schema_and_the_schema_the_plugin():
    schema = ri.schema()
    with open(SAMPLE, encoding="utf-8") as f:
        sample = json.load(f)
    assert validate(sample, schema) == []
    data = ri.read_file(SAMPLE)
    assert data.usable and data.row_problems == {} and len(data.rows) == 3
    # The defaults go into the rows without those keys only.
    assert [r.get("source") for r in data.rows] == ["海上保安庁", "〇〇新聞", "海上保安庁"]
    info = schema["$defs"]["info"]["properties"]
    defs = schema["$defs"]
    lengths = {"id": info["id"]["maxLength"], "title": info["title"]["maxLength"],
               **{k: defs[k]["maxLength"] for k in ("source", "sourceRef", "reliability", "summary", "kind", "note", "area")}}
    assert lengths == {"id": 64, "title": 255, "source": 255, "sourceRef": 1000, "reliability": 64, "summary": 4000, "kind": 1000,
                       "note": 2000, "area": 255}
    assert tuple(defs["link"]["properties"]["type"]["enum"]) == ITEM_TYPES
    assert set(schema["properties"]["defaults"]["properties"]) == set(ri.DEFAULT_KEYS)
    assert set(info) == set(ri.KEY_LABELS) - {"place"}
    assert schema["properties"]["format"]["const"] == ri.FORMAT and schema["properties"]["version"]["const"] == ri.VERSION
    # Every time the pattern takes, the plugin reads.
    for t in ("2026-11-24", "2026-11-24T10:30", "2026-11-24 10:30:15", "2026-11-24T10:30:00.5+09:00", "2026-11-24T01:30:00Z"):
        assert validate(t, defs["time"]) == [] and parse_time(t) is not None, t
    for t in ("2026/11/24", "2026-11-24T10", "24-11-2026", "2026-11-24Z"):
        assert validate(t, defs["time"]) != [], t


def test_a_file_is_refused_as_a_whole_or_row_by_row():
    assert ri.parse_text("{ infos: [] }").problems[0].startswith("JSON として読み込み不可（1 行 3 文字目")
    assert ri.parse_text("[]").problems == ['全体が { "infos": [ … ] } の形のオブジェクト以外']
    assert ri.parse_text('{"infos": []}').problems == ["infos: 参考情報が 1 件未満"]
    assert ri.parse_text('{"infos": [{"title": "a", "time": "2026-01-01"}], "version": 2, "extra": 1}').problems == [
        "version: 1 以外の値", "未対応のキー「extra」"]
    assert ri.parse_text('{"infos": [{"title": "a", "time": "2026-01-01"}], "defaults": {"title": "x"}}').problems == [
        "defaults に書き込み不可のキー「title」"]
    data = file({"title": " ", "time": "2026/01/01"}, {"title": "a", "time": "2026-01-01", "lon": "139", "sumary": "x"},
                {"title": "b", "time": "2026-01-01", "links": [{"type": "events", "id": ""}, {"id": "x"}]}, 3)
    assert data.usable
    assert data.row_problems == {
        0: ["題名: 空", "出来事の日時: " + ri.TIME_WORDS],
        1: ["経度と緯度は両方を記入", "経度: 数以外", "未対応のキー「sumary」"],
        2: ["紐付け 1 番目の種類: event・thing・observation のどれか", "紐付け 1 番目の ID: 空", "紐付け 2 番目: type なし"],
        3: ["オブジェクト以外"],
    }


def test_new_rows_their_places_and_what_is_wrong(monkeypatch):
    monkeypatch.setenv("USERNAME", "佐藤")
    client, s, infos, links = setup()
    k, asked = known()
    data = file(
        {"id": "NAV-1", "title": "射撃訓練", "time": "2026-11-28T09:00:00+09:00", "source": "海上保安庁", "lon": 139.7, "lat": 35.6,
         "kind": "船舶>支援船", "reliability": "確定", "links": [{"type": "event", "id": "EV-1", "label": "演習"}]},
        {"title": "湾内の工事", "time": "2026-11-20", "area": "江戸湾"},
        {"title": "大島の発表", "time": "2026-11-20", "area": "大島"},
        {"title": "ない地名", "time": "2026-11-20", "area": "NA-999"},
        {"title": "2 月 30 日", "time": "2026-02-30"},
        {"title": "片方だけ消す", "time": "2026-11-20", "lon": None, "lat": 35.0},
        {"id": "NAV-1", "title": "同じ ID", "time": "2026-11-20"},
        {"title": "x" * 10, "time": "2026-11-20", "reliability": "たぶん", "kind": "航空機"},
    )
    plan = ri.plan_import(client, s, data, k)
    actions = [p.action for p in plan.rows]
    assert actions == [ri.NEW, ri.NEW, ri.NEW, ri.NEW, ri.ERROR, ri.ERROR, ri.ERROR, ri.NEW]
    first, bay = plan.rows[0].info, plan.rows[1].info
    assert first.id == "NAV-1" and (first.lon, first.lat) == (139.7, 35.6) and first.kind == "船舶 > 支援船"
    assert first.time == parse_time("2026-11-28T09:00:00+09:00") and plan.rows[0].links == [LinkTarget("event", "EV-1", "演習")]
    # A named area by an alias: its 管理番号, and a point inside it (its shape read once, the others' not asked).
    assert bay.area_id == "NA-000001" and bay.has_place and in_rings(BAY, bay.lon, bay.lat) and asked == [[1]]
    assert bay.id.startswith("REF-")
    # An area found twice or nowhere: no area (a warning), the text kept in メモ (tsudo 2026-12-07 「地名なしでもOK」).
    assert plan.rows[2].warnings == ["「大島」という地名が 2 つあるため地名なし"]
    assert plan.rows[3].warnings == ["地名「NA-999」が見つからないため地名なし"]
    assert [(r.info.area_id, r.info.note, r.info.has_place, r.area_how) for r in plan.rows[2:4]] == [
        ("", "地名（未紐付け）: 大島", False, ri.NO_AREA), ("", "地名（未紐付け）: NA-999", False, ri.NO_AREA)]
    assert plan.rows[4].problems == ["出来事の日時: 2026-02-30 は日時として読み込み不可"]
    assert plan.rows[5].problems == ["経度と緯度の片方のみ（消去する場合は両方 null）"]
    assert plan.rows[6].problems == ["同じ情報ID「NAV-1」がファイルの前の行にもある"]
    assert plan.rows[7].warnings == ["確度「たぶん」は確度の段階（確定・推定・不明）になし", "分類「航空機」は分類体系になし"]
    assert plan.summary() == "新規 5・エラー 3（注意 3 件）"
    assert infos.rows == []

    result = ri.apply_import(client, s, data, k)
    assert (result.added, result.updated, result.links, result.failures) == (5, 0, 1, [])
    saved = {x.id: x for x in load_infos(client, s)}
    assert set(saved) == {x.id for x in result.saved} and len(saved) == 5
    assert sorted(x.note for x in saved.values() if x.note) == ["地名（未紐付け）: NA-999", "地名（未紐付け）: 大島"]
    assert saved["NAV-1"].created_by == "佐藤" and saved["NAV-1"].source == "海上保安庁"
    assert [(x.type, x.item_id, x.label) for x in load_links(client, s, ["NAV-1"])] == [("event", "EV-1", "演習")]


def test_updates_change_only_what_is_written_and_duplicates_are_skipped():
    client, s, infos, links = setup()
    k, _asked = known()
    first = file({"id": "NAV-1", "title": "射撃訓練", "time": "2026-11-28T09:00", "source": "海上保安庁", "summary": "要旨", "lon": 139.7,
                  "lat": 35.6, "area": "NA-000002", "links": [{"type": "event", "id": "EV-1"}]},
                 {"title": "報道", "time": "2026-11-20T10:30:00", "source": "〇〇新聞"})
    assert ri.apply_import(client, s, first, k).added == 2
    # The same file again: nothing changes, nothing is added.
    plan = ri.plan_import(client, s, first, k)
    assert [p.action for p in plan.rows] == [ri.SAME, ri.DUPLICATE] and plan.rows[1].was.title == "報道"
    assert "同じ題名・日時・出典の参考情報がある（REF-" in plan.rows[1].text
    # A duplicate: the same title (width and case aside), minute and source; another source is another info.
    plan = ri.plan_import(client, s, file({"title": "報道 ", "time": "2026-11-20T10:30:40", "source": "〇〇新聞"},
                                          {"title": "報道", "time": "2026-11-20T10:30", "source": "△△新聞"},
                                          {"title": "報道", "time": "2026-11-20T10:30", "source": "△△新聞"}), k)
    assert [p.action for p in plan.rows] == [ri.DUPLICATE, ri.NEW, ri.DUPLICATE]
    # An update: only the keys written; "" and null clear; a new link added, the one there not twice.
    second = file({"id": "NAV-1", "title": "射撃訓練（延期）", "time": "2026-11-28T09:00", "summary": "", "lon": None, "lat": None,
                   "links": [{"type": "event", "id": "EV-1"}, {"type": "thing", "id": "OBJ-1", "label": "あおば"}]})
    plan = ri.plan_import(client, s, second, k)
    p = plan.rows[0]
    assert p.action == ri.UPDATE and p.changes == ["題名", "要旨", "地点", "紐付け +1"] and p.links == [LinkTarget("thing", "OBJ-1", "あおば")]
    result = ri.apply_import(client, s, second, k)
    assert (result.added, result.updated, result.links) == (0, 1, 1)
    got = load_infos(client, s, ids=["NAV-1"])[0]
    assert (got.title, got.summary, got.source, got.area_id, got.has_place) == ("射撃訓練（延期）", "", "海上保安庁", "NA-000002", False)
    assert len(infos.rows) == 2 and len(links.rows) == 2
    # A named area written without lon/lat: the point inside it; links only: an update that writes no info.
    plan = ri.plan_import(client, s, file({"id": "NAV-1", "title": "射撃訓練（延期）", "time": "2026-11-28T09:00", "area": "東京湾"},
                                          {"id": "NAV-1x", "title": "射撃訓練（延期）", "time": "2026-11-28T09:00", "source": "海上保安庁"}), k)
    assert plan.rows[0].changes == ["地名", "地点"] and in_rings(BAY, plan.rows[0].info.lon, plan.rows[0].info.lat)
    assert plan.rows[1].action == ri.NEW and plan.rows[1].warnings == ["同じ題名・日時・出典の参考情報がある（NAV-1）"]
    only_links = file({"id": "NAV-1", "title": "射撃訓練（延期）", "time": "2026-11-28T09:00", "links": [{"type": "observation", "id": "OBS-9"}]})
    p = ri.plan_import(client, s, only_links, k).rows[0]
    assert p.action == ri.UPDATE and not p.write and p.changes == ["紐付け +1"]
    result = ri.apply_import(client, s, only_links, k)
    assert (result.updated, result.links, [x.id for x in result.saved]) == (0, 1, ["NAV-1"])


def test_without_the_link_table_or_the_named_areas_and_with_shorter_attributes():
    client, s, infos, _links = setup(links=False, lengths={**LENGTHS, "TITLE": 20, "SUMMARY": 5})
    data = file({"title": "紐付けつき", "time": "2026-11-20", "area": "NA-123", "links": [{"type": "event", "id": "EV-1"}]},
                {"title": "長い要旨", "time": "2026-11-20", "summary": "123456"},
                {"title": "あ" * 21, "time": "2026-11-20"})
    plan = ri.plan_import(client, s, data, ri.Known())
    assert plan.notes == ["紐付けは使用不可の設定のため、links は取り込み対象外（管理者に連絡: referenceInfo.links）",
                          "地名のレイヤーがないため、area は確認せずに管理番号として保存"]
    assert plan.rows[0].action == ri.NEW and plan.rows[0].info.area_id == "NA-123" and plan.rows[0].links == []
    assert plan.rows[0].warnings == ["紐付けは使用不可の設定のため links はスキップ"]
    # Longer than the layer's attribute: an error, never cut.
    assert plan.rows[1].problems == ["要旨が 5 文字を超える（6 文字）"] and plan.rows[2].problems == ["題名が 20 文字を超える（21 文字）"]
    result = ri.apply_import(client, s, data, ri.Known())
    assert (result.added, result.links) == (1, 0) and len(infos.rows) == 1


def test_a_row_the_server_refuses_is_told_and_the_others_stay(monkeypatch):
    client, s, infos, links = setup()
    data = file({"id": "A", "title": "通る", "time": "2026-11-20", "links": [{"type": "event", "id": "EV-1"}]},
                {"id": "B", "title": "通らない", "time": "2026-11-20", "links": [{"type": "event", "id": "EV-2"}]})
    real = client.apply_edits

    def refusing(url, adds=(), updates=(), deletes=(), token=None, **more):
        answer = real(url, adds, updates, deletes, token, **more)
        if url == INFOS:
            answer.add_results[1] = {"success": False, "error": {"description": "拒否"}}
        return answer

    monkeypatch.setattr(client, "apply_edits", refusing)
    result = ri.apply_import(client, s, data, ri.Known())
    assert (result.added, result.failures, result.links) == (1, [(2, "拒否")], 1)
    assert [x.item_id for x in load_links(client, s, ["A", "B"])] == ["EV-1"]
    assert "保存不可 1" in result.summary()


def test_infos_qt_sent_again_are_one_row_each():
    client, s, infos, _links = setup()
    sent_again(client.transport, 3)
    result = ri.apply_import(client, s, file({"id": "A", "title": "一つ目", "time": "2026-11-20"}, {"id": "B", "title": "二つ目", "time": "2026-11-20"}),
                             ri.Known())
    assert result.added == 2 and len(infos.rows) == 6
    assert sorted(x.id for x in load_infos(client, s, None, None)) == ["A", "B"] and len(infos.rows) == 2


def test_add_links_still_links_every_info_to_every_item():
    client, s, infos, links = setup()
    for i in ("A", "B"):
        infos.add({"INFO_ID": i, "TITLE": i, "INFO_TIME": 0}, {"x": 139.7, "y": 35.6})
    assert add_links(client, s, ["A", "B"], [LinkTarget("event", "E1"), LinkTarget("thing", "T1")]) == (4, 0)
    assert add_links(client, s, ["A"], [LinkTarget("event", "E1")]) == (0, 1)
    assert len(links.rows) == 4


def test_find_area():
    assert ri.find_area("na-000002", AREAS)[0].name == "相模湾"
    assert ri.find_area("ＥＤＯ湾", AREAS)[0] is None
    assert ri.find_area("江戸湾", AREAS)[0].id == "NA-000001"
    inactive = [OrgArea(oid=5, id="NA-5", name="大島", active=False), OrgArea(oid=6, id="NA-6", name="大島")]
    assert ri.find_area("大島", inactive)[0].id == "NA-6"


# ---- 地名の対応 (tsudo, 2026-11-30: 「一致する地名がないときに新規で作ったり、既存と繋ぎ変えたりしたいな〜」) ----------------

NAMED = "https://x/arcgis/rest/services/Alerts/FeatureServer/1"
YOKOSUKA = [[[139.62, 35.27], [139.70, 35.27], [139.70, 35.33], [139.62, 35.33], [139.62, 35.27]]]


def setup_areas(alias=True):
    """The info layer and a named area layer (横須賀港, 横須賀市, 大湊 twice) with the dock's callbacks."""
    from mikage.core.named_areas import add_alias, load_areas, make_area, named_area_settings_of, read_shapes

    client, s, infos, links = setup()
    fields = {"NAME": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger", "AREA_USE": S, "KIND": S, "NOTE": S,
              **({"NAME_ALIAS": S} if alias else {})}
    layer = FakeLayer(fields, "esriGeometryPolygon")
    client.transport.add_layer(NAMED, layer)
    layer.add({"NAME": "横須賀港", "NAMED_AREA_ID": "NA-000001", "ACTIVE": 1, "AREA_USE": "地名"}, {"rings": YOKOSUKA})
    layer.add({"NAME": "横須賀市", "NAMED_AREA_ID": "NA-000002", "ACTIVE": 1, "AREA_USE": "地名"}, {"rings": BAY})
    layer.add({"NAME": "大湊", "NAMED_AREA_ID": "NA-000003", "ACTIVE": 1, "AREA_USE": "地名"}, {"rings": BAY})
    layer.add({"NAME": "大湊", "NAMED_AREA_ID": "NA-000004", "ACTIVE": 1, "AREA_USE": "地名"}, {"rings": BAY})
    problems = []
    named = named_area_settings_of(NAMED, problems)
    assert problems == []

    def known(choices=None, add_aliases=True):
        listed = load_areas(client, named)
        return ri.Known(areas=listed.areas, choices=dict(choices or {}), add_aliases=add_aliases,
                        shapes=lambda wanted: read_shapes(client, named.areas, [a.oid for a in wanted], None, listed.oid_field),
                        can_alias=alias, id_prefix=named.id_prefix,
                        make_area=lambda draft: make_area(client, named, draft), add_alias=lambda a, t: add_alias(client, named, a, t))

    return client, s, infos, layer, known


def test_area_lines_say_what_each_text_comes_to_with_similar_names():
    client, s, _infos, _layer, known = setup_areas()
    data = file({"title": "a", "time": "2026-11-20", "area": "横須賀新港", "lon": 139.66, "lat": 35.29},
                {"title": "b", "time": "2026-11-20", "area": "大湊"},
                {"title": "c", "time": "2026-11-20", "area": "横須賀港"},
                {"title": "d", "time": "2026-11-21", "area": "横須賀新港 ", "lon": 139.67, "lat": 35.30})
    plan = ri.plan_import(client, s, data, known())
    assert [(a.text, a.rows, a.state) for a in plan.areas] == [("横須賀新港", [1, 4], ri.MISSING), ("大湊", [2], ri.AMBIGUOUS),
                                                             ("横須賀港", [3], ri.FOUND)]
    missing, twice, found = plan.areas
    # Similar names (the pairs of letters they share), the likeliest first; the two of the same name; the rows' points.
    assert [a.name for a in missing.candidates] == ["横須賀港", "横須賀市"] and missing.points == [(139.66, 35.29), (139.67, 35.30)]
    assert missing.text_of_state == "✕ 見つからない → 地名なし（候補: 横須賀港 NA-000001・横須賀市 NA-000002）"
    assert [a.id for a in twice.candidates] == ["NA-000003", "NA-000004"] and twice.text_of_state.startswith("✕ 2 つ以上ある → 地名なし（大湊 NA-000003")
    assert found.text_of_state == "横須賀港（NA-000001）" and [a.text for a in plan.unsettled] == ["横須賀新港", "大湊"]
    # Not settled: the rows go in without an area (tsudo 2026-12-07), the text in メモ once per row.
    assert [p.action for p in plan.rows] == [ri.NEW] * 4 and [p.area_how for p in plan.rows] == [ri.NO_AREA, ri.NO_AREA, "", ri.NO_AREA]
    assert [p.info.note for p in plan.rows] == ["地名（未紐付け）: 横須賀新港", "地名（未紐付け）: 大湊", "", "地名（未紐付け）: 横須賀新港"]
    assert [p.warnings for p in plan.rows] == [["地名「横須賀新港」が見つからないため地名なし"], ["「大湊」という地名が 2 つあるため地名なし"], [],
                                               ["地名「横須賀新港」が見つからないため地名なし"]]
    assert ri.NameIndex([OrgArea(oid=1, name="東京湾"), OrgArea(oid=2, name="伊勢湾")]).similar("東京湾口") == [OrgArea(oid=1, name="東京湾")]


def test_texts_linked_made_or_left_without_an_area_by_hand(monkeypatch):
    monkeypatch.setenv("USERNAME", "佐藤")
    client, s, infos, layer, known = setup_areas()
    by_id = {a.id: a for a in known().areas}
    rows = ({"title": "a", "time": "2026-11-20", "area": "横須賀新港", "lon": 139.66, "lat": 35.29},
            {"title": "b", "time": "2026-11-20", "area": "大湊"},
            {"title": "c", "time": "2026-11-20", "area": "横須賀港"},
            {"title": "d", "time": "2026-11-21", "area": "長浦港", "lon": 139.64, "lat": 35.31},
            {"title": "e", "time": "2026-11-21", "area": "どこか", "lon": 139.6, "lat": 35.2})
    draft = OrgArea(name="長浦港", use="地名", rings=circle_around([(139.64, 35.31)], 1000), note="参考情報の取り込みで作成")
    choices = {ri.area_key("横須賀新港"): ri.AreaChoice(ri.LINK, by_id["NA-000001"]),
               ri.area_key("大湊"): ri.AreaChoice(ri.LINK, by_id["NA-000004"]),
               # 繋ぎ変え of a text found: no 別名 (it would then be found twice).
               ri.area_key("横須賀港"): ri.AreaChoice(ri.LINK, by_id["NA-000002"]),
               ri.area_key("長浦港"): ri.AreaChoice(ri.MAKE, draft),
               ri.area_key("どこか"): ri.AreaChoice(ri.NONE)}
    plan = ri.plan_import(client, s, file(*rows), known(choices))
    assert [(a.state, a.alias) for a in plan.areas] == [(ri.LINKED, True), (ri.LINKED, False), (ri.LINKED, False), (ri.MADE, False),
                                                        (ri.NO_AREA, False)]
    assert [p.action for p in plan.rows] == [ri.NEW] * 5
    assert [p.info.area_id for p in plan.rows] == ["NA-000001", "NA-000004", "NA-000002", "", ""]
    assert [p.area_how for p in plan.rows] == [ri.LINKED, ri.LINKED, ri.LINKED, ri.MADE, ri.NO_AREA]
    assert plan.areas[0].text_of_state == "→ 横須賀港（NA-000001）　別名に追加" and plan.areas[3].text_of_state == "＋ 長浦港（取り込みで作成）"
    # The dry run wrote nothing.
    assert len(layer.rows) == 4 and infos.rows == []

    result = ri.apply_import(client, s, file(*rows), known(choices))
    assert (result.added, result.failures, result.notes) == (5, [], [])
    assert [(t, a.name, there) for t, a, there in result.areas_made] == [("長浦港", "長浦港", False)]
    assert [(t, a.id) for t, a in result.aliases] == [("横須賀新港", "NA-000001")]
    assert "地名を作成 1・別名を追加 1" in result.summary()
    made = layer.rows[4]["attributes"]
    assert (made["NAME"], made["NAMED_AREA_ID"], made["AREA_USE"], made["NOTE"]) == ("長浦港", "NA-000005", "地名", "参考情報の取り込みで作成")
    assert layer.rows[0]["attributes"]["NAME_ALIAS"] == "横須賀新港"
    saved = {x.title: x for x in load_infos(client, s)}
    assert saved["d"].area_id == "NA-000005" and (saved["d"].lon, saved["d"].lat) == (139.64, 35.31)
    assert saved["e"].area_id == "" and saved["a"].area_id == "NA-000001" and (saved["a"].lon, saved["a"].lat) == (139.66, 35.29)
    # 地名なし by hand keeps the text in メモ too; the others' メモ stay empty.
    assert saved["e"].note == "地名（未紐付け）: どこか" and not any(saved[t].note for t in "abcd")
    # Next time the file is found by itself: 横須賀新港 by its 別名, 長浦港 by its name.
    plan = ri.plan_import(client, s, file(*rows), known())
    assert [a.state for a in plan.areas] == [ri.FOUND, ri.AMBIGUOUS, ri.FOUND, ri.FOUND, ri.MISSING]
    assert plan.areas[3].area.id == "NA-000005"


def test_a_new_area_named_otherwise_keeps_the_text_and_one_made_meanwhile_is_used(monkeypatch):
    client, s, infos, layer, known = setup_areas()
    rings = [[[139.6, 35.2], [139.7, 35.2], [139.7, 35.3], [139.6, 35.2]]]
    # Named otherwise than the file: the text becomes its 別名; no lon/lat: the point inside the new shape.
    choices = {ri.area_key("新岸壁"): ri.AreaChoice(ri.MAKE, OrgArea(name="横須賀新岸壁", use="地名", rings=rings))}
    data = file({"title": "a", "time": "2026-11-20", "area": "新岸壁"})
    plan = ri.plan_import(client, s, data, known(choices))
    assert plan.areas[0].area.aliases == ("新岸壁",) and in_rings(rings, plan.rows[0].info.lon, plan.rows[0].info.lat)
    # Someone made 横須賀新岸壁 meanwhile: that one is used, none is made.
    layer.add({"NAME": "横須賀新岸壁", "NAMED_AREA_ID": "NA-000777", "ACTIVE": 1, "AREA_USE": "地名"}, {"rings": rings})
    result = ri.apply_import(client, s, data, known(choices))
    assert [(a.id, there) for _t, a, there in result.areas_made] == [("NA-000777", True)] and len(layer.rows) == 5
    assert "地名を作成" not in result.summary() and load_infos(client, s)[0].area_id == "NA-000777"


def test_an_area_that_cannot_be_made_stops_its_rows_only_and_an_update_takes_the_new_area(monkeypatch):
    client, s, infos, layer, known = setup_areas(alias=False)
    assert ri.apply_import(client, s, file({"id": "N-1", "title": "前から", "time": "2026-11-20"}), known()).added == 1
    rings = circle_around([(139.6, 35.2), (139.61, 35.2)], 500)
    assert len(rings[0]) == 49 and rings[0][0] == rings[0][-1] and all(in_rings(rings, x, 35.2) for x in (139.6, 139.61))
    assert not in_rings(rings, 139.62, 35.2) and circle_around([], 500) is None
    choices = {ri.area_key("新しい場所"): ri.AreaChoice(ri.MAKE, OrgArea(name="新しい場所", use="地名", rings=rings)),
               ri.area_key("作れない"): ri.AreaChoice(ri.MAKE, OrgArea(name="作れない", use="地名", rings=None))}
    data = file({"id": "N-1", "title": "前から", "time": "2026-11-20", "area": "新しい場所"},
                {"title": "x", "time": "2026-11-22", "area": "作れない"}, {"title": "y", "time": "2026-11-22"})
    plan = ri.plan_import(client, s, data, known(choices))
    # An update: the area changes even though both 管理番号 are empty until it is made; no alias column: no 別名.
    assert plan.rows[0].action == ri.UPDATE and plan.rows[0].changes == ["地名", "地点"] and plan.areas[0].area.aliases == ()
    result = ri.apply_import(client, s, data, known(choices))
    assert (result.added, result.updated) == (1, 1)
    assert result.failures == [(2, "地名「作れない」は作成不可: 形状が必要（地図に描くか、選択した地物から取得）")]
    assert load_infos(client, s, ids=["N-1"])[0].area_id == "NA-000005" and len(infos.rows) == 2
    # A text linked by hand to a 管理番号 or a name (the Python API) that is not there: the text as it was (no area, why told).
    plan = ri.plan_import(client, s, file({"title": "z", "time": "2026-11-23", "area": "どこにも"}),
                          known({ri.area_key("どこにも"): ri.AreaChoice(ri.LINK, OrgArea(id="NA-999"))}))
    assert plan.rows[0].warnings == ["地名「どこにも」が見つからない（対応の「NA-999」: 地名「NA-999」が見つからない）ため地名なし"]
    assert plan.rows[0].action == ri.NEW and plan.rows[0].info.area_id == ""


# ---- 地名なしでも取り込む (tsudo, 2026-12-07: 「参考情報の取り込み、地名なしでもOKにできないかな」) --------------------------


def test_an_area_found_nowhere_goes_in_without_an_area_and_its_text_stays_in_the_note_once(monkeypatch):
    monkeypatch.setenv("USERNAME", "佐藤")
    client, s, infos, layer, known = setup_areas()
    first = file({"id": "N-1", "title": "前から", "time": "2026-11-20", "area": "横須賀港", "note": "一行目"},
                 {"id": "N-2", "title": "もう一つ", "time": "2026-11-20"})
    assert ri.apply_import(client, s, first, known()).added == 2
    rows = ({"id": "N-1", "title": "前から", "time": "2026-11-20", "area": "沖合"},
            {"id": "N-2", "title": "もう一つ", "time": "2026-11-20", "area": "沖合", "note": "ファイルのメモ"},
            {"title": "新しい", "time": "2026-11-21", "area": "沖合", "lon": 139.6, "lat": 35.2})
    plan = ri.plan_import(client, s, file(*rows), known())
    # An update keeps its area and adds the line under its メモ (or under the file's メモ when the file writes one).
    assert [p.action for p in plan.rows] == [ri.UPDATE, ri.UPDATE, ri.NEW] and plan.unsettled == plan.areas
    assert [p.changes for p in plan.rows[:2]] == [["メモ"], ["メモ"]]
    assert [(p.info.area_id, p.info.note) for p in plan.rows] == [
        ("NA-000001", "一行目\n地名（未紐付け）: 沖合"), ("", "ファイルのメモ\n地名（未紐付け）: 沖合"), ("", "地名（未紐付け）: 沖合")]
    assert (plan.rows[2].info.lon, plan.rows[2].info.lat) == (139.6, 35.2)
    assert ri.plan_lines(plan)[0]["area"] == {"text": "沖合", "how": ri.NO_AREA, "id": ""}
    result = ri.apply_import(client, s, file(*rows), known())
    assert (result.added, result.updated, result.failures) == (1, 2, [])
    # The same file again: the line is there already, nothing changes (the new one is a duplicate).
    again = ri.plan_import(client, s, file(*rows), known())
    assert [p.action for p in again.rows] == [ri.SAME, ri.SAME, ri.DUPLICATE]
    # Linked by hand later: the area is set; the line in メモ stays, unless the file writes the メモ (then it is the file's).
    by_id = {a.id: a for a in known().areas}
    linked = ri.plan_import(client, s, file(*rows[:2]), known({ri.area_key("沖合"): ri.AreaChoice(ri.LINK, by_id["NA-000002"])}))
    assert [p.changes for p in linked.rows] == [["地名", "地点"], ["メモ", "地名", "地点"]] and linked.rows[0].warnings == []
    assert [p.info.note for p in linked.rows] == ["一行目\n地名（未紐付け）: 沖合", "ファイルのメモ"]
    # A メモ that would grow past its length: left as it is, with a warning.
    full = ri.plan_import(client, s, file({"title": "長い", "time": "2026-11-22", "area": "沖合", "note": "x" * 1990}), known())
    assert full.rows[0].action == ri.NEW and full.rows[0].info.note == "x" * 1990
    assert full.rows[0].warnings == ["地名「沖合」が見つからないため地名なし", "メモが 2000 文字を超えるため、地名「沖合」はメモに残さない"]
