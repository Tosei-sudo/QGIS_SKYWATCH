"""
手元用ダッシュボードの入力の部品の 2 段目 (2026-12-19): 参考情報・イベント・撮像依頼の承認・
個人の関心地域・地点。ページから来た値を MIKAGE の保存の処理（QGIS のドックと同じ）で書くこと、
書けない値・書けない人を理由つきで断ること、書いた表を返すこと。
"""
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from mikage.core import classification, edit_stamp
from mikage.core.config import parse_config
from mikage.core.dash_inputs import Inputs, approval, events, interests, reference
from mikage.core.dash_inputs.common import Ask, InputError
from mikage.core.esri import EsriClient
from mikage.core.request.store import DEFAULT_APPROVAL_FIELDS, DEFAULT_REQUEST_FIELDS
from mikage.tests.fake_esri import FakeEsri, FakeLayer

S, T = "esriFieldTypeString", "esriFieldTypeDate"
H = "https://x/arcgis/rest/services/M/FeatureServer/"
INFOS, REF_LINKS, EVENTS, EV_LINKS, POINTS, AREAS = (H + str(n) for n in (2, 3, 10, 11, 25, 26))
LEDGER, GROUPS, LOG = H + "40", H + "41", H + "52"
CATALOG, OBS = "https://x/arcgis/rest/services/Cat/FeatureServer/0", H + "30"
TRACK = {"CREATED_USER": S, "CREATED_DATE": T, "UPDATED_USER": S, "UPDATED_DATE": T}
RING = [[139.6, 35.2], [139.8, 35.2], [139.8, 35.4], [139.6, 35.4]]
NOW = time.time() * 1000


class Env:
    """MIKAGE の側（core/dash_inputs/common.InputEnv）: 設定・サインインの client・利用者・担当の機能・書いたあとの知らせ。"""

    def __init__(self, config, client, user="tsudo", features=None):
        self._config, self._client, self.name, self.features = config, client, user, features
        self.changes = []

    def ready(self):
        return None if self._config is not None else "設定ファイルなし"

    def config(self):
        return self._config

    def client(self):
        return self._client

    def user(self):
        return self.name

    def names(self):
        return [self.name]

    def allows(self, feature):
        return self.features is None or feature in self.features

    def book(self):
        return None

    def changed(self, part, ids):
        self.changes.append((part, list(ids)))


def ask_of(env):
    return Ask(env, int(NOW))


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("USERNAME", "tsudo")
    user = {"name": "tsudo"}
    monkeypatch.setattr(edit_stamp, "user_name", lambda *a, **k: user["name"])
    fake = FakeEsri()
    fake.add_layer(INFOS, FakeLayer({n: S for n in ("INFO_ID", "TITLE", "SOURCE", "SOURCE_REF", "RELIABILITY", "SUMMARY", "KIND",
                                                    "NAMED_AREA_ID", "NOTE")} | {"INFO_TIME": T, "PUBLISHED_AT": T} | TRACK, "esriGeometryPoint"))
    fake.add_layer(REF_LINKS, FakeLayer({"INFO_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "LABEL": S} | TRACK, ""))
    fake.add_layer(EVENTS, FakeLayer({"EVENT_ID": S, "EVENT_NAME": S, "EVENT_KIND": S, "STATUS": S, "START_AT": T, "END_AT": T, "NOTE": S} | TRACK,
                                     "esriGeometryPolygon"))
    fake.add_layer(EV_LINKS, FakeLayer({"EVENT_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "ITEM_LABEL": S, "ITEM_TIME": T, "SOURCE": S, "NOTE": S} | TRACK, ""))
    fields = {"INTEREST_ID": S, "INTEREST_NAME": S, "OWNER_USER": S, "COLOR": S, "NOTE": S} | TRACK
    fake.add_layer(POINTS, FakeLayer(dict(fields), "esriGeometryPoint"))
    fake.add_layer(AREAS, FakeLayer(dict(fields), "esriGeometryPolygon"))
    types = {n: S for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: T for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT", "APPROVED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST")})
    ledger = fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    box = [[[139.8, 35.45], [139.9, 35.45], [139.9, 35.55], [139.8, 35.55], [139.8, 35.45]]]
    for rid, name, group, status in (("R-1", "東京湾", "第1課", "有効"), ("R-2", "大阪湾", "第1課", "申請中"), ("R-3", "横浜", "第1課", "申請中"),
                                     ("R-4", "呉", "総務", "申請中")):
        ledger.add({"REQ_ID": rid, "REQ_NAME": name, "PRIORITY": 500, "KIND": "光学", "CATEGORY": "臨時", "ACHIEVE": "期間内1回", "STATUS": status,
                    "START_AT": NOW - 86400000, "END_AT": NOW + 5 * 86400000, "REQUEST_GROUP": group, "REQUESTER": "yamada",
                    "UPDATED_AT": NOW - 7200000}, {"rings": box, "spatialReference": {"wkid": 4326}})
    groups = fake.add_layer(GROUPS, FakeLayer({n: S for n in ("GROUP_NAME", "MEMBERS", "NOTE", "PARENT_GROUP", "PORTAL_GROUP", "COORDINATOR_GROUP",
                                                               "COORDINATORS")} | {"SORT_ORDER": "esriFieldTypeInteger", "ACTIVE": "esriFieldTypeSmallInteger"},
                                              "esriGeometryNone"))
    for name, members, parent, coordinators, order in (("企画部", "", "", "bucho", 1), ("第1課", "yamada", "企画部", "kacho", 2), ("総務", "sato", "", "", 3)):
        groups.add({"GROUP_NAME": name, "MEMBERS": members, "PARENT_GROUP": parent, "COORDINATORS": coordinators, "SORT_ORDER": order, "ACTIVE": 1})
    fake.add_layer(LOG, FakeLayer({n: S for n in DEFAULT_APPROVAL_FIELDS.values()} | {"ACTED_AT": T}, "esriGeometryNone"))
    config, problems = parse_config({
        "referenceInfo": {"layer": INFOS, "links": REF_LINKS}, "events": {"layer": EVENTS, "links": EV_LINKS, "kinds": ["地震", "風水害"]},
        "interests": {"points": POINTS, "areas": AREAS}, "requestStores": [{"label": "撮像依頼", "url": LEDGER, "groups": GROUPS, "approvals": LOG}],
        "imageCatalogs": [{"label": "衛星画像", "url": CATALOG, "fields": {"id": "IMG_ID", "acquired": "ACQ", "source": "PATH"}}], "observationStores": [{"label": "記録", "url": OBS}],
    })
    assert problems == [], problems
    client = EsriClient(fake)

    def ask(name="tsudo", features=()):
        user["name"] = name
        return ask_of(Env(config, client, name, set(features)))

    return fake, ask


def rows(fake, url):
    return [r["attributes"] for r in fake.layers[url].rows]


# ---- 参考情報 ------------------------------------------------------------------------------------


def test_reference_level_is_chosen_from_the_tables_up(world):
    fake, ask = world
    a = ask()
    problems = []
    classification.use(classification.classification_of({"levels": ["公開", "機密性2", {"name": "機密性3", "mark": "【機3】"}], "default": "公開",
                                             "tables": {"TBL_REFERENCE_INFO": "機密性2"}}, problems))
    try:
        assert not problems
        # 列のない表では選べない（保存しても残らないため）
        assert reference.state(a)["levels"] == []
        fake.layers[INFOS].types["SECURITY_LEVEL"] = S
        a.client().layer(INFOS, refresh=True)
        assert reference.state(a)["levels"] == ["機密性2", "機密性3"]
        saved = reference.save(a, {"info": {"title": "x", "time": NOW, "level": "機密性3"}})["info"]
        assert saved["level"] == "機密性3" and rows(fake, INFOS)[-1]["SECURITY_LEVEL"] == "機密性3"
        # 送らなければそのまま、表の区分より下にはならない
        assert reference.save(a, {"info": {"id": saved["id"], "title": "y", "time": NOW}})["info"]["level"] == "機密性3"
        assert reference.save(a, {"info": {"id": saved["id"], "title": "y", "time": NOW, "level": "公開"}})["info"]["level"] == "機密性2"
    finally:
        classification.use(classification.NONE)
    assert reference.state(a)["levels"] == []


def test_reference_is_saved_linked_edited_and_deleted_by_its_creator(world):
    fake, ask = world
    a = ask()
    st = reference.state(a)
    assert st["links"] and ["thing", "対象物"] in st["linkTypes"] and st["reliabilities"] and not st["deleteAny"]
    with pytest.raises(InputError, match="題名"):
        reference.save(a, {"info": {"title": " ", "time": NOW}})
    with pytest.raises(InputError, match="1 年以上前"):
        reference.save(a, {"info": {"title": "x", "time": NOW, "published": NOW - 400 * 86400000}})
    with pytest.raises(InputError, match="経度・緯度"):
        reference.save(a, {"info": {"title": "x", "time": NOW, "lon": 200, "lat": 35}})
    out = reference.save(a, {"info": {"title": "〇〇港でクレーン設置", "time": NOW, "source": "〇〇新聞", "reliability": "推定", "lon": 139.7, "lat": 35.6},
                             "links": [{"type": "thing", "id": "OBJ-1", "label": "あおば"}, {"type": "thing", "id": "OBJ-1"},
                                       {"type": "bogus", "id": "x"}, {"type": "event", "id": ""}]})
    assert out["new"] and out["added"] == 1 and out["wrote"] == [INFOS, REF_LINKS]
    info = out["info"]
    assert a.env.changes == [("reference", [info["id"]])]
    assert info["title"] == "〇〇港でクレーン設置" and info["lon"] == 139.7 and info["createdBy"] == "tsudo" and info["mayDelete"]
    assert rows(fake, REF_LINKS)[0]["ITEM_ID"] == "OBJ-1" and rows(fake, REF_LINKS)[0]["LABEL"] == "あおば"
    # 選んだ対象物の参考情報
    of = reference.of_items(a, {"items": [{"type": "thing", "id": "OBJ-1"}]})
    assert [x["id"] for x in of["infos"]] == [info["id"]] and of["links"][0]["id"] == "OBJ-1"
    # 直す: 送らなかった値はそのまま、場所を外す
    edited = reference.save(a, {"info": {"id": info["id"], "title": "クレーン 2 基", "time": NOW, "source": "〇〇新聞", "lon": None, "lat": None}})
    assert not edited["new"] and edited["info"]["title"] == "クレーン 2 基" and edited["info"]["lon"] is None
    assert edited["info"]["reliability"] == "推定"
    assert len(fake.layers[INFOS].rows) == 1 and edited["wrote"] == [INFOS]
    # 紐付けを足す・外す
    assert reference.link(a, {"ids": [info["id"]], "items": [{"type": "event", "id": "EV-1", "label": "地震"}]})["added"] == 1
    assert reference.link(a, {"ids": [info["id"]], "items": [{"type": "event", "id": "EV-1"}], "unlink": True})["removed"] == 1
    # ほかの人は消せない、管理者は消せる
    with pytest.raises(InputError, match="作成者"):
        reference.delete(ask("sato"), {"id": info["id"]})
    gone = reference.delete(ask("admin", {reference.DELETE_ANY}), {"id": info["id"]})
    assert gone["removed"] == 1 and not fake.layers[INFOS].rows and not fake.layers[REF_LINKS].rows
    with pytest.raises(InputError, match="見つからない"):
        reference.delete(a, {"id": info["id"]})
    # 最近の参考情報
    reference.save(a, {"info": {"title": "古いもの", "time": NOW - 40 * 86400000}})
    assert reference.recent(a, {})["infos"] == [] and [x["title"] for x in reference.recent(a, {"days": 60})["infos"]] == ["古いもの"]


def test_the_parts_say_why_they_cannot_be_used():
    inputs = Inputs(Env(parse_config({})[0], None))
    parts = inputs.state()["parts"]
    assert parts["reference"] == {"label": "参考情報", "ok": False, "why": "設定ファイルに referenceInfo（参考情報の表）なし。管理者に連絡"}
    assert not parts["events"]["ok"] and not parts["interests"]["ok"] and "groups なし" in parts["approval"]["why"]
    assert inputs.handle("POST", "/reference/save", {}, {"info": {"title": "x", "time": NOW}})[0] == 400


def test_the_parts_through_the_window(world):
    fake, ask = world
    env = ask().env
    parts = Inputs(env).state()["parts"]
    assert all(parts[n]["ok"] for n in ("reference", "events", "approval", "interests")), parts
    assert parts["approval"]["canDecide"] is False and parts["interests"]["kinds"] == [["point", "地点"], ["area", "地域"]]
    status, value = Inputs(env).handle("POST", "/interests/save", {}, {"item": {"name": "x", "point": [139.7, 35.6]}})
    assert status == 200 and value["wrote"] == [POINTS] and env.changes == [("interests", [value["item"]["id"]])]
    assert Inputs(env).handle("POST", "/events/save", {}, "x") == (400, {"error": {"code": 400, "message": "名前を入力"}})


# ---- イベント ------------------------------------------------------------------------------------


def test_events_are_made_closed_and_hold_the_items_chosen(world):
    fake, ask = world
    a = ask()
    st = events.state(a)
    assert st["kinds"] == ["地震", "風水害"] and st["area"] and st["events"] == [] and ["image", "画像"] in st["types"]
    with pytest.raises(InputError, match="名前"):
        events.save(a, {"event": {"name": ""}})
    with pytest.raises(InputError, match="終了が開始より前"):
        events.save(a, {"event": {"name": "x", "start": NOW, "end": NOW - 1}})
    out = events.save(a, {"event": {"name": "〇〇沖地震", "kind": "地震", "start": NOW, "rings": [RING]},
                          "items": [{"type": "image", "id": "IMG-1", "label": "IMG-1 WV03", "time": NOW, "layer": CATALOG + "/"},
                                    {"type": "observation", "id": "OBS-9", "label": "船A", "layer": "https://other/FeatureServer/0"}]})
    ev = out["event"]
    assert out["new"] and out["added"] == 2 and ev["status"] == "対応中" and ev["rings"][0][0] == ev["rings"][0][-1]
    links = rows(fake, EV_LINKS)
    assert {(x["ITEM_TYPE"], x["SOURCE"]) for x in links} == {("image", CATALOG), ("observation", OBS)}
    assert [x["id"] for x in events.state(a)["events"]] == [ev["id"]] == [x["id"] for x in events.listed(a, {})["events"]]
    # 直す: 範囲を送らなければ今の範囲のまま
    edited = events.save(a, {"event": {"id": ev["id"], "name": "〇〇沖地震（M7）", "kind": "地震", "start": NOW}})
    assert edited["event"]["rings"] and fake.layers[EVENTS].rows[0]["geometry"]["rings"]
    assert events.save(a, {"event": {"id": ev["id"], "name": "〇〇沖地震（M7）", "rings": []}})["event"]["rings"] is None
    # 項目を足す（同じものは 1 行）・入っているイベント・外す
    more = events.link(a, {"events": [ev["id"]], "items": [{"type": "request", "id": "R-1", "label": "東京湾"}, {"type": "image", "id": "IMG-1"}]})
    assert (more["added"], more["there"]) == (1, 1) and rows(fake, EV_LINKS)[-1]["SOURCE"] == LEDGER
    assert events.of_items(a, {"items": [{"type": "image", "id": "IMG-1"}]})["items"] == {"image:IMG-1": [ev["id"]]}
    assert events.link(a, {"events": [ev["id"]], "items": [{"type": "image", "id": "IMG-1"}], "unlink": True})["removed"] == 1
    assert events.get(a, {"id": ev["id"]})["counts"] == {"observation": 1, "request": 1}
    # 終了: 終わりの日時が入る
    closed = events.status(a, {"id": ev["id"], "status": "終了"})["event"]
    assert closed["status"] == "終了" and closed["end"] == int(NOW) and events.state(a)["events"] == [] and events.state(a)["closed"] == 1


# ---- 個人の関心地域・地点 -------------------------------------------------------------------------


def test_interests_are_each_persons_own(world):
    fake, ask = world
    a = ask()
    with pytest.raises(InputError, match="地図のパネル"):
        interests.save(a, {"item": {"kind": "area", "name": "東京湾口"}})
    with pytest.raises(InputError, match="色"):
        interests.save(a, {"item": {"kind": "point", "name": "x", "point": [139, 35], "color": "red;"}})
    p = interests.save(a, {"item": {"name": "横須賀本港", "point": [139.67, 35.29], "note": "毎朝"}})["item"]
    area = interests.save(a, {"item": {"kind": "area", "name": "東京湾口", "rings": [RING], "color": "#2563eb"}})
    assert p["kind"] == "point" and p["shape"] == "地点 139.67000, 35.29000" and area["wrote"] == [AREAS]
    assert rows(fake, POINTS)[0]["OWNER_USER"] == "tsudo"
    assert interests.state(a)["kinds"] == [["point", "地点"], ["area", "地域"]]
    assert sorted(x["name"] for x in interests.listed(a, {})["items"]) == ["東京湾口", "横須賀本港"]
    # 直す: 形を送らなければそのまま
    again = interests.save(a, {"item": {"id": area["item"]["id"], "name": "東京湾口（南）"}})["item"]
    assert again["name"] == "東京湾口（南）" and again["rings"]
    # ほかの人には見えず、消せない
    assert interests.listed(ask("sato"), {})["items"] == []
    with pytest.raises(InputError, match="見つからない"):
        interests.delete(ask("sato"), {"ids": [p["id"]]})
    out = interests.delete(ask("tsudo"), {"ids": [p["id"], area["item"]["id"]]})
    assert out["ok"] and sorted(out["wrote"]) == [POINTS, AREAS] and not fake.layers[POINTS].rows and not fake.layers[AREAS].rows


# ---- 撮像依頼の承認 ------------------------------------------------------------------------------


def test_a_coordinator_approves_and_sends_back_from_the_page(world):
    fake, ask = world
    feature = {approval.FEATURE}
    # まとめ役でない人: 承認待ちなし。選んだ依頼の状態は見える
    assert approval.state(ask("yamada", feature))["canDecide"] and not approval.state(ask("yamada"))["canDecide"]
    st = approval.waiting_list(ask("yamada", feature), {})
    assert st["waiting"] == [] and st["groups"] == []
    seen = approval.of_ids(ask("yamada", feature), {"ids": ["R-2", "R-9"]})
    assert seen["requests"][0]["state"].startswith("申請中") and not seen["requests"][0]["mayDecide"] and seen["missing"] == ["R-9"]
    with pytest.raises(InputError, match="担当"):
        approval.decide(ask("kacho"), {"store": "撮像依頼", "ids": ["R-2"], "decision": "承認"})
    # まとめ役（第1課）: 第1課の申請中だけ（総務はまとめ役なし）
    k = ask("kacho", feature)
    st = approval.waiting_list(k, {})
    assert [x["id"] for x in st["waiting"]] == ["R-2", "R-3"] and st["waiting"][0]["overlaps"] == 3 and st["groups"] == ["第1課"]
    with pytest.raises(InputError, match="理由"):
        approval.decide(k, {"store": "撮像依頼", "ids": ["R-3"], "decision": "差し戻し"})
    out = approval.decide(k, {"store": "撮像依頼", "ids": ["R-2", "R-4", "R-1"], "decision": "承認"})
    assert out["saved"] == ["R-2"] and len(out["failed"]) == 2 and out["wrote"] == [LEDGER, LOG]
    led = {r["REQ_ID"]: r for r in rows(fake, LEDGER)}
    assert led["R-2"]["STATUS"] == "有効" and led["R-2"]["APPROVED_BY"] == "kacho" and led["R-4"]["STATUS"] == "申請中"
    back = approval.decide(k, {"store": "撮像依頼", "ids": ["R-3"], "decision": "差し戻し", "note": "範囲が広すぎる"})
    assert back["ok"] and led_status(fake, "R-3") == "差し戻し"
    log = rows(fake, LOG)
    assert [(x["ACTION"], x["REQ_ID"]) for x in log] == [("承認", "R-2"), ("差し戻し", "R-3")] and log[1]["NOTE"] == "範囲が広すぎる"
    assert approval.waiting_list(k, {})["waiting"] == [] and k.env.changes == [("approval", ["R-2"]), ("approval", ["R-3"])]
    mine = approval.of_ids(ask("yamada", feature), {"ids": ["R-3"]})["requests"][0]
    assert mine["state"].startswith("差し戻し") and "範囲が広すぎる" in mine["state"]


def led_status(fake, rid):
    return next(r["STATUS"] for r in rows(fake, LEDGER) if r["REQ_ID"] == rid)


def test_what_is_linked_to_an_event_keeps_its_level(world):
    """1 件ごとの機密区分 (2026-12-23): the higher of what the page says and what MIKAGE has read."""
    fake, ask = world
    fake.layers[EV_LINKS].types["SECURITY_LEVEL"] = S
    a = ask()
    a.env.book = lambda: SimpleNamespace(records=[SimpleNamespace(id="OBS-9", level="高")], images=[SimpleNamespace(id="IMG-1", level="低")])
    classification.use(parse_config({"classification": {"levels": ["低", "高"], "default": "低"}})[0].classification)
    try:
        events.save(a, {"event": {"name": "〇〇沖地震", "start": NOW}, "items": [
            {"type": "image", "id": "IMG-1", "level": "高"}, {"type": "observation", "id": "OBS-9", "level": "低"}, {"type": "image", "id": "IMG-2"}]})
    finally:
        classification.use(None)
    assert {x["ITEM_ID"]: x["SECURITY_LEVEL"] for x in rows(fake, EV_LINKS)} == {"IMG-1": "高", "OBS-9": "高", "IMG-2": None}


def test_a_catalogs_own_word_is_kept_as_the_levels_name(world):
    """外部のカタログの対比表 (tsudo 2026-12-24): the page puts the catalog's own fields into ours; one that says nothing is the catalog's `default`, an image without its row nothing."""
    fake, ask = world
    fake.layers[EV_LINKS].types["SECURITY_LEVEL"] = S
    a = ask()
    [catalog] = a.config().image_catalogs
    a.env.config = lambda c=a.config(): replace(c, image_catalogs=[replace(catalog, words=classification.Words(default="低"))])
    classification.use(parse_config({"classification": {"levels": ["低", "中", "高"], "default": "中"}})[0].classification)
    try:
        events.save(a, {"event": {"name": "〇〇沖地震", "start": NOW}, "items": [
            {"type": "image", "id": "IMG-1", "level": "高", "layer": CATALOG}, {"type": "image", "id": "IMG-2", "layer": CATALOG}, {"type": "image", "id": "IMG-3"}]})
    finally:
        classification.use(None)
    assert {x["ITEM_ID"]: x["SECURITY_LEVEL"] for x in rows(fake, EV_LINKS)} == {"IMG-1": "高", "IMG-2": "低", "IMG-3": None}
