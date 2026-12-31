"""
手元用ダッシュボードの入力部品「共有の関心地域」 (tsudo 2026-12-19: 案 8 をポリゴンで): 一覧の見直しの目印・依頼の数・
選べる値、1 つの形とつながる依頼、この地域の画像、保存（「共有」タブと同じ save_area: 付番・送った項目だけ・管理番号の
変更不可・形を変えたら依頼が地域の形に合う・観測記録の属性ルール）、書けない値を理由つきで断ること。
"""
import time

import pytest

from mikage.core import edit_stamp
from mikage.core.config import parse_config
from mikage.core.dash_inputs import Inputs, org_areas
from mikage.core.dash_inputs.common import Ask, InputError
from mikage.core.esri import EsriClient
from mikage.core.named_areas import OrgArea
from mikage.core.request.store import DEFAULT_REQUEST_FIELDS
from mikage.tests.fake_esri import FakeLayer
from mikage.tests.test_area_rules import OBS, OBS_FIELDS, RuleEsri
from mikage.tests.test_named_areas import AREAS, CATEGORIES, box, setup

S, T = "esriFieldTypeString", "esriFieldTypeDate"
LEDGER = "https://x/arcgis/rest/services/R/FeatureServer/40"
GROUPS = "https://x/arcgis/rest/services/R/FeatureServer/41"
CATALOG = "https://x/arcgis/rest/services/Cat/FeatureServer/0"
NOW = time.time() * 1000
DAY = 86_400_000
NEW_RING = [[139.70, 35.26], [139.82, 35.26], [139.82, 35.36], [139.70, 35.36]]


class Env:
    def __init__(self, config, client, user="tsudo"):
        self._config, self._client, self.name = config, client, user
        self.changes = []

    def ready(self):
        return None

    def config(self):
        return self._config

    def client(self):
        return self._client

    def user(self):
        return self.name

    def names(self):
        return [self.name]

    def allows(self, feature):
        return True

    def book(self):
        return None

    def changed(self, part, ids):
        self.changes.append((part, list(ids)))


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(edit_stamp, "user_name", lambda *a, **k: "tsudo")
    client, _settings, areas, _categories = setup(kinds=["海域", {"name": "港", "en": "Port"}])
    fake = RuleEsri()
    fake.layers.update(client.transport.layers)
    obs = fake.add_layer(OBS, FakeLayer(dict(OBS_FIELDS)))
    obs.add({"OBS_ID": "横須賀", "KIND": "船舶", "NAMED_AREA_OBJECTID": 2}, {"x": 139.72, "y": 35.27})
    obs.add({"OBS_ID": "外", "KIND": "船舶"}, {"x": 135.0, "y": 34.0})
    # 長浦港（関心地域）を古い更新に、横須賀港に依頼 2 件（形に合わせる 1）
    for r in areas.rows:
        if r["attributes"]["NAME"] == "長浦港":
            r["attributes"]["UPDATED_DATE"] = NOW - 400 * DAY
        elif r["attributes"]["NAME"] == "横須賀港":
            r["attributes"]["UPDATED_DATE"] = NOW - DAY
    types = {n: S for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: T for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT", "APPROVED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST", "AREA_FOLLOW")})
    ledger = fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    old = box(139.70, 35.26, 139.80, 35.34)
    for rid, follow, status in (("R-1", 1, "有効"), ("R-2", 0, "停止")):
        ledger.add({"REQ_ID": rid, "REQ_NAME": f"横須賀 {rid}", "PRIORITY": 500, "KIND": "光学", "CATEGORY": "定点", "ACHIEVE": "毎回",
                    "STATUS": status, "START_AT": NOW - DAY, "END_AT": NOW + 30 * DAY, "REQUEST_GROUP": "第1課", "NAMED_AREA_ID": "NA-000101",
                    "AREA_FOLLOW": follow, "SHAPE_KIND": "範囲", "UPDATED_AT": NOW - 7200000}, {**old, "spatialReference": {"wkid": 4326}})
    groups = fake.add_layer(GROUPS, FakeLayer({"GROUP_NAME": S, "MEMBERS": S, "PARENT_GROUP": S, "COORDINATORS": S,
                                               "ACTIVE": "esriFieldTypeSmallInteger", "SORT_ORDER": "esriFieldTypeInteger"}, "esriGeometryNone"))
    groups.add({"GROUP_NAME": "第1課", "ACTIVE": 1, "SORT_ORDER": 1})
    groups.add({"GROUP_NAME": "解散した班", "ACTIVE": 0, "SORT_ORDER": 2})
    cat = fake.add_layer(CATALOG, FakeLayer({"IMG_ID": S, "ACQ": T, "SENSOR": S, "PATH": S}, "esriGeometryPolygon", ordered=True))
    for iid, days, rings in (("IMG-OLD", 60, box(139.71, 35.27, 139.75, 35.30)), ("IMG-1", 10, box(139.71, 35.27, 139.75, 35.30)),
                             ("IMG-2", 2, box(139.72, 35.28, 139.76, 35.31)), ("IMG-FAR", 1, box(130.0, 30.0, 130.1, 30.1))):
        cat.add({"IMG_ID": iid, "ACQ": NOW - days * DAY, "SENSOR": "SAR-Y2"}, rings)
    config, problems = parse_config({
        "namedAreas": {"url": AREAS, "categories": CATEGORIES, "kinds": ["海域", {"name": "港", "en": "Port"}]},
        "requestStores": [{"label": "撮像依頼", "url": LEDGER, "groups": GROUPS}],
        "observationStores": [{"label": "記録", "url": OBS, "rerunRulesOnAreaChange": True}],
        "imageCatalogs": [{"label": "衛星画像", "url": CATALOG, "fields": {"id": "IMG_ID", "acquired": "ACQ", "sensor": "SENSOR", "source": "PATH"}}],
    })
    assert problems == [], problems
    env = Env(config, EsriClient(fake))
    inputs = Inputs(env, now=lambda: int(NOW))
    return fake, env, inputs


def call(inputs, path, body=None):
    status, value = inputs.handle("POST", f"/org_areas/{path}", {}, body or {})
    if status != 200:
        raise InputError(value["error"]["message"])
    return value


def by_name(value):
    return {a["name"]: a for a in value["areas"]}


def test_the_part_is_offered_with_the_kinds_and_the_uses(world):
    _fake, _env, inputs = world
    st = inputs.state()["parts"]["org_areas"]
    assert st["ok"] and st["label"] == "共有の関心地域" and st["editable"]
    assert st["kinds"] == [["海域", ""], ["港", "Port"]] and st["uses"] == ["地名", "関心地域", "両方"] and st["idExample"] == "NA-000123"


def test_the_list_holds_the_areas_of_interest_with_their_requests_marks_and_choices(world):
    _fake, _env, inputs = world
    v = call(inputs, "list")
    got = by_name(v)
    # 用途 関心地域・両方だけ（地名だけの 東京湾・旧地名 は「すべて」で）
    assert set(got) == {"横須賀港", "長浦港"} and v["all"] == 4
    assert set(by_name(call(inputs, "list", {"show": "all"}))) == {"東京湾", "横須賀港", "長浦港", "旧地名"}
    port = got["横須賀港"]
    assert port["requests"] == {"total": 2, "active": 1, "following": 1} and port["shape"].startswith("頂点") or "か所" in port["shape"]
    assert port["aliases"] == "Yokosuka, 横須賀" and port["priority"] == 300 and "rings" not in port
    # 長浦港: 管理番号・国なし、1 年以上更新なし。横須賀港は目印なし
    assert got["長浦港"]["marks"] == [org_areas.NO_ID, org_areas.NO_COUNTRY, org_areas.STALE] and port["marks"] == []
    assert got["長浦港"]["requests"]["total"] == 0
    assert [(c["id"], c["depth"]) for c in v["categories"]] == [("PORT", 0), ("PORT-NAVAL", 1), ("AIRPORT", 0)]
    assert ["NA-000001", "東京湾"] in v["parents"] and v["teams"] == ["第1課"]
    assert {"name", "id", "kana", "category", "priority", "active"} <= set(v["has"]) and v["editable"]


def test_marks_ask_only_what_the_layer_has():
    a = OrgArea(oid=1, name="x", use="関心地域", rings=[], category="GONE", parent="NA-9", updated_at=NOW - 10 * DAY)
    assert org_areas.marks_of(a, NOW, {"id", "category", "parent", "country"}, {"port"}, {"NA-1"}) == [
        org_areas.NO_SHAPE, org_areas.NO_ID, org_areas.UNKNOWN_CATEGORY, org_areas.NO_COUNTRY, org_areas.UNKNOWN_PARENT]
    assert org_areas.marks_of(a, NOW, set(), None, set()) == [org_areas.NO_SHAPE]
    assert org_areas.marks_of(OrgArea(oid=2, name="p", rings=None), NOW, set(), None, set()) == []  # a place: its shape is not read


def test_one_area_comes_with_its_shape_and_its_requests(world):
    _fake, _env, inputs = world
    port = by_name(call(inputs, "list"))["横須賀港"]
    v = call(inputs, "get", {"oid": port["oid"]})
    assert v["area"]["name"] == "横須賀港" and len(v["area"]["rings"]) == 1
    assert [(r["id"], r["status"], r["follow"]) for r in v["requests"]] == [("R-1", "有効", True), ("R-2", "停止", False)]
    with pytest.raises(InputError, match="一覧から"):
        call(inputs, "get", {})


def test_the_images_of_the_area_last_one_and_the_recent_count(world):
    _fake, _env, inputs = world
    port = by_name(call(inputs, "list"))["横須賀港"]
    v = call(inputs, "images", {"oid": port["oid"]})
    assert v["last"]["id"] == "IMG-2" and v["last"]["catalog"] == "衛星画像" and v["recent"] == 2 and v["days"] == 30
    # 描いたばかりの形でも（保存の前）
    assert call(inputs, "images", {"rings": [[[130.0, 30.0], [130.2, 30.0], [130.2, 30.2]]]})["last"]["id"] == "IMG-FAR"


def test_a_new_area_is_saved_numbered_and_said(world):
    fake, env, inputs = world
    v = call(inputs, "save", {"area": {"name": "富津", "kind": "港", "category": "PORT", "priority": 200, "color": "#22c55e"},
                              "rings": [NEW_RING]})
    assert v["new"] and v["area"]["id"].startswith("NA-") and v["said"][0].startswith("「富津」を保存（管理番号 NA-")
    row = next(r["attributes"] for r in fake.layers[AREAS].rows if r["attributes"]["NAME"] == "富津")
    assert row["AREA_USE"] == "関心地域" and row["KIND"] == "港" and row["KIND_EN"] == "Port" and row["PRIORITY"] == 200
    assert v["wrote"] == [AREAS] and ("org_areas", [v["area"]["id"]]) in env.changes
    # 新しい地域: 観測記録の属性ルールも（中の記録 1 件）
    assert any("属性ルール" in s for s in v["said"])
    assert "富津" in by_name(call(inputs, "list"))


def test_saving_changes_only_what_was_sent_and_the_requests_follow_the_shape(world):
    fake, env, inputs = world
    port = call(inputs, "get", {"oid": by_name(call(inputs, "list"))["横須賀港"]["oid"]})["area"]
    v = call(inputs, "save", {"area": {"oid": port["oid"], "note": "見直し済み"}, "seen": port["updatedAt"]})
    row = next(r["attributes"] for r in fake.layers[AREAS].rows if r["attributes"]["NAME"] == "横須賀港")
    assert row["NOTE"] == "見直し済み" and row["NAME_KANA"] == "よこすかこう" and row["PRIORITY"] == 300 and not v["new"]
    assert not any(p == "request" for p, _ in env.changes)
    # 形を変える: 形に合わせる依頼（R-1）だけ新しい形に。依頼のドックも読み直す
    v = call(inputs, "save", {"area": {"oid": port["oid"]}, "rings": [NEW_RING]})
    rings = {r["attributes"]["REQ_ID"]: r["geometry"]["rings"] for r in fake.layers[LEDGER].rows}
    xs = sorted({p[0] for p in rings["R-1"][0]})
    assert xs[-1] == pytest.approx(139.82) and max(p[0] for p in rings["R-2"][0]) == pytest.approx(139.80)
    assert any(s.startswith("地域の形状に合わせて更新した依頼 1 件") for s in v["said"]) and LEDGER in v["wrote"]
    assert ("request", ["R-1"]) in env.changes


def test_what_cannot_be_saved_is_refused_with_why(world):
    fake, _env, inputs = world
    got = by_name(call(inputs, "list"))
    port = got["横須賀港"]
    for body, why in (
        ({"area": {"name": "名なし"}}, "形が必要"),
        ({"area": {"name": " "}, "rings": [NEW_RING]}, "名前が必要"),
        ({"area": {"oid": port["oid"], "id": "NA-999999"}}, "撮像依頼 2 件と紐付いているため管理番号は変更不可"),
        ({"area": {"oid": port["oid"], "kind": "空港"}}, "種類「空港」は設定の一覧になし"),
        ({"area": {"oid": port["oid"], "category": "NOPE"}}, "カテゴリー「NOPE」はカテゴリーの表になし"),
        ({"area": {"oid": port["oid"], "color": "#12"}}, "色は #rrggbb"),
        ({"area": {"oid": port["oid"], "priority": 5000}}, "重要度は 1〜1000"),
        ({"area": {"oid": port["oid"], "use": "なんでも"}}, "用途は"),
        ({"area": {"oid": port["oid"]}, "seen": NOW - 1000 * DAY}, "先にこの地域を変更"),
        ({"area": {"oid": 9999}}, "見つからない"),
        ({"area": {"name": "外"}, "rings": [[[0, 0], [1, 0], [200, 1]]]}, "経度・緯度"),
    ):
        with pytest.raises(InputError, match=why):
            call(inputs, "save", body)
    # 長浦港（依頼なし）は管理番号を付けられる
    v = call(inputs, "save", {"area": {"oid": got["長浦港"]["oid"], "id": "NA-000777"}})
    assert v["area"]["id"] == "NA-000777"


def test_a_map_service_is_not_written(world, monkeypatch):
    _fake, env, inputs = world
    s = env._config.named_areas
    monkeypatch.setattr(org_areas, "settings_for", lambda _c: s.__class__(**{**s.__dict__, "areas": s.areas.__class__(
        **{**s.areas.__dict__, "url": AREAS.replace("FeatureServer", "MapServer")})}))
    assert inputs.state()["parts"]["org_areas"]["editable"] is False
    with pytest.raises(InputError, match="マップサービス"):
        call(inputs, "save", {"area": {"name": "x"}, "rings": [NEW_RING]})


def test_no_named_areas_in_the_settings_file(world):
    _fake, env, inputs = world
    env._config = parse_config({})[0]
    st = inputs.state()["parts"]["org_areas"]
    assert not st["ok"] and "namedAreas" in st["why"]
    a = Ask(env, int(NOW))
    with pytest.raises(InputError, match="namedAreas"):
        org_areas.listed(a, {})
