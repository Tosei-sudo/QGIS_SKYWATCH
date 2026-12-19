"""
手元用ダッシュボードの入力の部品「撮像依頼の有効・無効」（まとめ役のドラッグのボード）と「撮像依頼の詳細」
(2026-12-19): 枠に出すもの（まとめ役のチームだけ、無効は再開できる停止だけ、却下は直近の一覧）、カードを落とした
ときの決まり（承認制の settle そのまま）、断る理由、詳細の中身。
"""
import time

import pytest

from mikage.core import edit_stamp
from mikage.core.config import parse_config
from mikage.core.dash_inputs import Inputs, request_board as board, request_detail as detail
from mikage.core.dash_inputs.common import Ask, InputError
from mikage.core.esri import EsriClient
from mikage.core.request.store import DEFAULT_APPROVAL_FIELDS, DEFAULT_REQUEST_FIELDS
from mikage.tests.fake_esri import FakeEsri, FakeLayer

S, T = "esriFieldTypeString", "esriFieldTypeDate"
H = "https://x/arcgis/rest/services/M/FeatureServer/"
LEDGER, GROUPS, LOG = H + "40", H + "41", H + "52"
NOW = time.time() * 1000
DAY = 86400000


class Env:
    """MIKAGE の側（core/dash_inputs/common.InputEnv）の代わり。"""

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


#: (ID, 名前, チーム, 状態, 期間の終わり（今から日）, 更新（今から日）)
REQUESTS = (
    ("R-1", "東京湾", "第1課", "有効", 5, -3),
    ("R-2", "大阪湾", "第1課", "申請中", 5, -2),
    ("R-3", "横浜", "第1課-1", "申請中", 9, -1),
    ("R-4", "呉", "総務", "申請中", 5, -1),
    ("S-1", "浦賀", "第1課", "停止", 10, -1),
    ("S-2", "剱崎", "第1課", "停止", -2, -1),
    ("B-1", "館山", "第1課", "差し戻し", 5, -1),
    ("X-1", "金谷", "第1課", "却下", 5, -3),
    ("X-2", "富津", "第1課", "却下", 5, -40),
    ("D-1", "観音崎", "第1課", "完了", 5, -1),
)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("USERNAME", "tsudo")
    user = {"name": "tsudo"}
    monkeypatch.setattr(edit_stamp, "user_name", lambda *a, **k: user["name"])
    fake = FakeEsri()
    types = {n: S for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: T for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT", "APPROVED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST")})
    ledger = fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    box = [[[139.8, 35.45], [139.9, 35.45], [139.9, 35.55], [139.8, 35.55], [139.8, 35.45]]]
    for rid, name, group, status, end, updated in REQUESTS:
        ledger.add({"REQ_ID": rid, "REQ_NAME": name, "PRIORITY": 500, "KIND": "SAR", "SATELLITES": "ASNARO-2,StriX-α", "CATEGORY": "臨時",
                    "ACHIEVE": "期間内1回", "STATUS": status, "START_AT": NOW - 3 * DAY, "END_AT": NOW + end * DAY, "REQUEST_GROUP": group,
                    "REQUESTER": "yamada", "UPDATED_AT": NOW + updated * DAY, "NOTE": "停泊の船"},
                   {"rings": box, "spatialReference": {"wkid": 4326}})
    groups = fake.add_layer(GROUPS, FakeLayer({n: S for n in ("GROUP_NAME", "MEMBERS", "NOTE", "PARENT_GROUP", "PORTAL_GROUP", "COORDINATOR_GROUP",
                                                               "COORDINATORS")} | {"SORT_ORDER": "esriFieldTypeInteger", "ACTIVE": "esriFieldTypeSmallInteger"},
                                              "esriGeometryNone"))
    for name, members, parent, coordinators, order in (("第1課", "yamada", "", "kacho", 1), ("第1課-1", "ito", "第1課", "", 2), ("総務", "sato", "", "", 3)):
        groups.add({"GROUP_NAME": name, "MEMBERS": members, "PARENT_GROUP": parent, "COORDINATORS": coordinators, "SORT_ORDER": order, "ACTIVE": 1})
    log = fake.add_layer(LOG, FakeLayer({n: S for n in DEFAULT_APPROVAL_FIELDS.values()} | {"ACTED_AT": T}, "esriGeometryNone"))
    f = DEFAULT_APPROVAL_FIELDS
    for rid, action, actor, days, note in (("B-1", "差し戻し", "kacho", -1, "範囲が広すぎる"), ("X-1", "却下", "kacho", -3, "重複"),
                                           ("S-1", "停止", "kacho", -1, ""), ("R-1", "承認", "kacho", -3, "")):
        log.add({f["id"]: f"L-{rid}", f["requestId"]: rid, f["action"]: action, f["actor"]: actor, f["at"]: NOW + days * DAY, f["note"]: note,
                 f["group"]: "第1課"})
    config, problems = parse_config({"requestStores": [{"label": "撮像依頼", "url": LEDGER, "groups": GROUPS, "approvals": LOG}]})
    assert problems == [], problems
    client = EsriClient(fake)

    def ask(name="tsudo", features=(board.FEATURE,)):
        user["name"] = name
        return Ask(Env(config, client, name, set(features)), int(NOW))

    return fake, ask


def rows(fake, url):
    return [r["attributes"] for r in fake.layers[url].rows]


def status(fake, rid):
    return next(r["STATUS"] for r in rows(fake, LEDGER) if r["REQ_ID"] == rid)


def updated(fake, rid):
    return next(r["UPDATED_AT"] for r in rows(fake, LEDGER) if r["REQ_ID"] == rid)


def ids(out, lane):
    return [c["id"] for c in out["lanes"][lane]]


def test_the_board_shows_a_coordinators_requests_by_lane(world):
    fake, ask = world
    assert board.state(ask("kacho"))["canMove"] and not board.state(ask("kacho", ()))["canMove"]
    # まとめ役でない人・担当のない人: 何も出さない
    assert all(not v for v in board.board(ask("yamada"), {})["lanes"].values())
    assert all(not v for v in board.board(ask("kacho", ()), {})["lanes"].values())
    out = board.board(ask("kacho"), {})
    # 第1課とその下の第1課-1。総務（まとめ役なし）は出さない
    assert out["groups"] == ["第1課", "第1課-1"] and out["teams"][0]["under"] == ["第1課", "第1課-1"]
    assert ids(out, "draft") == ["R-2", "R-3"] and ids(out, "active") == ["R-1"] and ids(out, "returned") == ["B-1"]
    # 無効: 期間の残る停止だけ（終わった停止・完了は出さない）。却下は直近 30 日だけ、理由つき
    assert ids(out, "off") == ["S-1"] and out["lanes"]["off"][0]["by"] == "kacho"
    assert [(x["id"], x["reason"]) for x in out["rejected"]] == [("X-1", "重複")] and out["rejectedDays"] == 30
    back = out["lanes"]["returned"][0]
    assert back["reason"] == "範囲が広すぎる" and back["lane"] == "returned"
    first = out["lanes"]["draft"][0]
    assert first["overlaps"] >= 1 and first["mayDecide"] and first["updated"] == updated(fake, "R-2")


def test_cards_dropped_on_a_lane_follow_the_approval_rules(world):
    fake, ask = world
    k = ask("kacho")
    with pytest.raises(InputError, match="担当"):
        board.move(ask("kacho", ()), {"store": "撮像依頼", "ids": ["R-2"], "to": "active"})
    with pytest.raises(InputError, match="差し戻しの理由"):
        board.move(k, {"store": "撮像依頼", "ids": ["R-3"], "to": "returned"})
    # 申請中 → 有効 = 承認（まとめ役のチームのものだけ）
    out = board.move(k, {"store": "撮像依頼", "ids": ["R-2", "R-4"], "to": "active", "seen": {"R-2": updated(fake, "R-2")}})
    assert out["saved"] == ["R-2"] and out["status"] == {"R-2": "有効"} and "まとめ役以外" in out["failed"][0]
    assert out["wrote"] == [LEDGER, LOG] and k.env.changes == [("request_board", ["R-2"])]
    led = {r["REQ_ID"]: r for r in rows(fake, LEDGER)}
    assert led["R-2"]["STATUS"] == "有効" and led["R-2"]["APPROVED_BY"] == "kacho"
    # 申請中 → 差し戻し（理由）、有効 → 無効 = 停止、停止 → 有効 = 再開
    assert board.move(k, {"store": "撮像依頼", "ids": ["R-3"], "to": "returned", "note": "衛星を絞って"})["ok"]
    assert board.move(k, {"store": "撮像依頼", "ids": ["R-1"], "to": "off"})["status"] == {"R-1": "停止"}
    assert board.move(k, {"store": "撮像依頼", "ids": ["S-1"], "to": "active"})["status"] == {"S-1": "有効"}
    assert (status(fake, "R-3"), status(fake, "R-1"), status(fake, "S-1")) == ("差し戻し", "停止", "有効")
    log = [(x["REQ_ID"], x["ACTION"], x["NOTE"] or "") for x in rows(fake, LOG)][4:]
    assert log == [("R-2", "承認", ""), ("R-3", "差し戻し", "衛星を絞って"), ("R-1", "停止", ""), ("S-1", "再開", "")]


def test_moves_that_the_rules_do_not_allow_are_refused_with_why(world):
    fake, ask = world
    k = ask("kacho")
    out = board.move(k, {"store": "撮像依頼", "ids": ["R-1", "B-1", "X-1"], "to": "returned", "note": "やり直し"})
    assert out["saved"] == [] and not out["ok"] and out["wrote"] == []
    why = "\n".join(out["failed"])
    assert "承認済みは差し戻し不可" in why and "却下済みは変更不可" in why
    assert "承認済みは申請中へ戻せない" in board.move(k, {"store": "撮像依頼", "ids": ["R-1"], "to": "draft"})["failed"][0]
    assert "出し直し待ち" in board.move(k, {"store": "撮像依頼", "ids": ["B-1"], "to": "active"})["failed"][0]
    # 読んだあとにほかの人が変えたものは保存しない
    late = board.move(k, {"store": "撮像依頼", "ids": ["R-2"], "to": "active", "seen": {"R-2": updated(fake, "R-2") - 5000}})
    assert "ほかの人が先に変更" in late["failed"][0] and status(fake, "R-2") == "申請中"
    # 申請中 → 無効 = 却下（理由が要る）。同じ枠へは何もしない
    with pytest.raises(InputError, match="却下の理由"):
        board.move(k, {"store": "撮像依頼", "ids": ["R-2", "R-1"], "to": "off"})
    out = board.move(k, {"store": "撮像依頼", "ids": ["R-2", "R-1"], "to": "off", "note": "重複"})
    assert out["status"] == {"R-2": "却下", "R-1": "停止"}
    assert board.move(k, {"store": "撮像依頼", "ids": ["R-1"], "to": "off"})["saved"] == []
    assert [c["id"] for c in board.board(k, {})["rejected"]][:2] == ["R-2", "X-1"]


def test_the_detail_tells_a_request_in_the_forms_words(world):
    fake, ask = world
    d = ask("yamada", ())
    assert detail.state(d)["stores"] == ["撮像依頼"]
    with pytest.raises(InputError, match="依頼を選択"):
        detail.detail(d, {})
    assert detail.detail(d, {"id": "NONE"}) == {"found": False, "id": "NONE"}
    out = detail.detail(d, {"id": "B-1"})
    assert out["found"] and out["request"]["state"].startswith("差し戻し") and "範囲が広すぎる" in out["request"]["state"]
    items = dict(out["items"])
    assert items["チーム"] == "第1課" and "〜" in items["期間"] and "ASNARO-2" in items["衛星"] and items["メモ"] == "停泊の船"
    assert "名前" not in items and out["records"][0]["action"] == "差し戻し" and out["records"][0]["note"] == "範囲が広すぎる"
    assert {x["id"] for x in out["overlaps"]} >= {"R-1", "R-2"}


def test_the_parts_through_the_window(world):
    fake, ask = world
    env = ask("kacho").env
    inputs = Inputs(env, now=lambda: int(NOW))
    parts = inputs.state()["parts"]
    assert parts["request_board"]["ok"] and parts["request_board"]["label"] == "撮像依頼の有効・無効"
    assert parts["request_detail"]["ok"] and parts["request_detail"]["label"] == "撮像依頼の詳細"
    code, out = inputs.handle("POST", "/request_board/board", {}, {})
    assert code == 200 and ids(out, "draft") == ["R-2", "R-3"]
    code, out = inputs.handle("POST", "/request_board/move", {}, {"store": "撮像依頼", "ids": ["R-2"], "to": "returned"})
    assert code == 400 and "理由" in out["error"]["message"]
    code, out = inputs.handle("POST", "/request_detail/detail", {}, {"id": "R-2"})
    assert code == 200 and out["found"]
