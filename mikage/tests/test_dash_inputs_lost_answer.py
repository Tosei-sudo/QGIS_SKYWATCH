"""
ダッシュボードの入力の部品で、書き込みは通ったのに答えが届かず、同じ内容でもう一度押したとき (2026-12-28 の
ありえない操作の検証): 2 行目を足さず、先に通った行のままにすること（QGIS のドック・ダッシュボードの保存・チケットと同じ）。
内容を変えて押したもの・保存できたあとにもう一度押したものは、別の行になること。
"""
from __future__ import annotations

import pytest

from mikage.core.analysis_server import _ask_directly
from mikage.core.dash_inputs import Inputs
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.esri import UnreachableError
from mikage.core.offline import OfflineWork
from mikage.tests.test_dash_inputs import mock  # noqa: F401 (the stand-in with its settings file)
from mikage.tests.test_offline import Switch, _upload, client_of

RING = [[139.6, 35.2], [139.8, 35.2], [139.8, 35.4], [139.6, 35.4], [139.6, 35.2]]
AT = 1_797_000_000_000


class Line:
    """The way to the server: `lose` answers to edits never come back (the edits are made)."""

    def __init__(self):
        self.lose = 0

    def __call__(self, url, form):
        value = _ask_directly(url, form)
        if self.lose and url.endswith("/applyEdits"):
            self.lose -= 1
            raise UnreachableError(detail="答えが届かない")
        return value


@pytest.fixture
def window(mock):  # noqa: F811
    _base, config = mock
    line = Line()
    env = PlainInputEnv(lambda: {"config": config}, line)
    return Inputs(env), env, config, line


def press(inputs, path, body):
    """As the page's server does: every failure goes back to the page (nothing raised)."""
    try:
        return inputs.handle("POST", path, {}, body)
    except Exception as error:  # noqa: BLE001 (AnalysisServer._inputs)
        return 500, {"error": {"message": str(error)}}


def rows_of(env, url):
    return [r["attributes"] for r in env.client().query_all(url, "1=1", None, geometry=False, limit=10_000)]


def saves(config):
    """Each part's save of something new: (its address, body, table, the name to change)."""
    return {
        "events": ("/events/save", {"event": {"name": "地震", "status": "対応中", "start": AT}, "items": []}, config["events"]["layer"], ("event", "name")),
        "reference": ("/reference/save", {"info": {"title": "入港", "time": AT, "source": "新聞"}}, config["referenceInfo"]["layer"], ("info", "title")),
        "outage": ("/outage/save", {"outage": {"satellite": "OPT-X1", "start": AT, "stop": True, "reason": "点検"}}, config["satelliteOutages"], ("outage", "reason")),
        "interests": ("/interests/save", {"item": {"kind": "area", "name": "岸壁", "rings": [RING]}}, config["interests"]["areas"], ("item", "name")),
        "request": ("/request/save", {"name": "港の撮像", "kind": "任意", "level": "中", "start": "2026-12-28", "end": "2027-01-04",
                                      "area": {"rings": [RING]}, "group": ""}, config["requestStores"][0]["url"], ("name",)),
        "org_areas": ("/org_areas/save", {"area": {"name": "新しい港", "use": "関心地域"}, "rings": [RING]}, config["namedAreas"]["url"], ("area", "name")),
    }


@pytest.mark.parametrize("part", ["events", "reference", "outage", "interests", "request", "org_areas"])
def test_the_same_save_pressed_again_is_the_same_row(window, part):
    inputs, env, config, line = window
    path, body, url, name = saves(config)[part]
    before = len(rows_of(env, url))
    line.lose = 1
    status, _v = press(inputs, path, body)
    assert status != 200 and len(rows_of(env, url)) == before + 1  # 通ったが、ページには失敗と見える
    status, value = press(inputs, path, body)
    assert status == 200, value
    assert len(rows_of(env, url)) == before + 1

    # 保存できたあとの同じ内容・答えが届かないまま内容を変えたものは、新しい行
    assert press(inputs, path, body)[0] == 200 and len(rows_of(env, url)) == before + 2
    line.lose = 1
    assert press(inputs, path, body)[0] != 200
    other = {**body, name[0]: "別の名前" if len(name) == 1 else {**body[name[0]], name[1]: "別の名前"}}
    assert press(inputs, path, other)[0] == 200 and len(rows_of(env, url)) == before + 4


def test_an_area_is_numbered_once_and_its_change_is_not_someone_elses(window):
    inputs, env, config, line = window
    path, body, url, _name = saves(config)["org_areas"]
    line.lose = 1
    press(inputs, path, body)
    status, value = press(inputs, path, body)
    area = value["area"]
    assert status == 200 and area["id"].startswith("NA-") and [r["NAME"] for r in rows_of(env, url)].count("新しい港") == 1
    # 変更の答えが届かず、同じ変更をもう一度: 自分の書いたものを「ほかの人が先に変更」と断らない
    change = {"area": {"oid": area["oid"], "note": "見直し"}, "seen": (area["updatedAt"] or AT) - 60_000}
    assert press(inputs, path, change)[0] == 400  # ほんとうに先に変わっていれば断る
    change["seen"] = area["updatedAt"]
    line.lose = 1
    env_now, inputs.now = inputs.now, lambda: env_now() + 5000
    assert press(inputs, path, change)[0] != 200
    assert press(inputs, path, change)[0] == 200


def test_a_handover_memo_and_an_alert_are_kept_once(window):
    inputs, env, config, line = window
    table = config["handover"]["table"]
    body = {"start": AT - 3_600_000, "end": AT, "memo": "申し送り", "text": "引き継ぎメモ"}
    line.lose = 1
    assert press(inputs, "/handover/save", body)[0] != 200
    assert press(inputs, "/handover/save", body)[0] == 200 and len(rows_of(env, table)) == 1
    # 作成日時は秒まで（Oracle の DATE は秒より細かい時刻を落とす）: 2 回目が自分のメモを見分けられる
    assert rows_of(env, table)[0]["WRITTEN_AT"] % 1000 == 0
    # 通報: 出力はできていて、表に入ったかだけが分からない。同じ通報をもう一度で、行は 1 組
    log = config["alertReports"]["table"]
    record = str(rows_of(env, config["observationStores"][0]["url"])[0]["OBS_ID"])
    before = len(rows_of(env, log))
    line.lose = 1
    first = press(inputs, "/alert/send", {"ids": [record]})
    assert first[0] == 200 and "記録に失敗" in first[1]["said"]
    again = press(inputs, "/alert/send", {"ids": [record]})
    assert again[0] == 200 and "通報の表に 1 件" in again[1]["said"] and len(rows_of(env, log)) == before + 1


def test_moving_a_share_again_moves_it_once(window):
    inputs, env, config, line = window
    store = config["requestStores"][0]
    body = {"store": store["label"], "sensor": "SAR-Y", "mode": "スポットライト", "from": "第1班", "to": "第2班", "scenes": 5, "reason": "集中"}

    def shares():
        return {r["REQUEST_GROUP"]: r["SHARE_SCENES"] for r in rows_of(env, store["quotaShares"])}

    before, logged = shares(), len(rows_of(env, store["quotaShareLog"]))
    line.lose = 1
    assert press(inputs, "/quota/move", body)[0] != 200
    after = {**before, "第1班": before["第1班"] - 5, "第2班": before["第2班"] + 5}
    assert shares() == after  # 通ったが、ページには失敗と見える
    status, value = press(inputs, "/quota/move", body)
    assert status == 200 and value["ok"], value
    assert shares() == after and len(rows_of(env, store["quotaShareLog"])) == logged + 1
    # 通ったあとの同じ操作は、もう 5 枚
    assert press(inputs, "/quota/move", body)[0] == 200 and shares()["第1班"] == before["第1班"] - 10


@pytest.mark.parametrize("path, change", [("/approval/decide", {"decision": "差し戻し"}), ("/request_board/move", {"to": "returned"})])
def test_a_request_sent_back_keeps_its_reason(window, path, change):
    inputs, env, config, line = window
    store = config["requestStores"][0]
    team = next(r for r in rows_of(env, store["groups"]) if r["GROUP_NAME"] == "第1班")
    env.client().apply_edits(store["groups"], updates=[{"attributes": {"OBJECTID": team["OBJECTID"], "COORDINATORS": env.user()}}])
    row = next(r for r in rows_of(env, store["url"]) if r["REQUEST_GROUP"] == "第1班")
    env.client().apply_edits(store["url"], updates=[{"attributes": {"OBJECTID": row["OBJECTID"], "STATUS": "申請中"}}])
    line.lose = 1
    status, value = press(inputs, path, {"store": store["label"], "ids": [row["REQ_ID"]], "note": "範囲が広い", **change})
    now = next(r for r in rows_of(env, store["url"]) if r["REQ_ID"] == row["REQ_ID"])
    assert (status, now["STATUS"]) == (200, "差し戻し")
    # 理由は承認の記録にだけ残る。台帳だけ変わって記録がないと、申請者にわけが伝わらない
    assert [(r["ACTION"], r["NOTE"]) for r in rows_of(env, store["approvals"]) if r["REQ_ID"] == row["REQ_ID"]] == [("差し戻し", "範囲が広い")]
    assert value["ok"], value


@pytest.mark.parametrize("path, change", [("/approval/decide", {"decision": "差し戻し"}), ("/request_board/move", {"to": "returned"})])
def test_a_request_sent_back_offline_keeps_its_reason(window, tmp_path, path, change):
    """QGIS から開いたダッシュボードで、台帳につながらない間に差し戻す: 理由も依頼といっしょに待ち、送信で記録される。"""
    inputs, env, config, _line = window
    store = config["requestStores"][0]
    team = next(r for r in rows_of(env, store["groups"]) if r["GROUP_NAME"] == "第1班")
    env.client().apply_edits(store["groups"], updates=[{"attributes": {"OBJECTID": team["OBJECTID"], "COORDINATORS": env.user()}}])
    row = next(r for r in rows_of(env, store["url"]) if r["REQUEST_GROUP"] == "第1班")
    env.client().apply_edits(store["url"], updates=[{"attributes": {"OBJECTID": row["OBJECTID"], "STATUS": "申請中"}}])
    # QGIS の通信（送信待ちつき）で、一覧を読んでから切れる
    switch = Switch(env.client().transport)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    env._client = client_of(work, switch)
    assert press(inputs, "/approval/of", {"store": store["label"], "ids": [row["REQ_ID"]]})[0] == 200 and press(inputs, "/request_board/board", {})[0] == 200
    body = {"store": store["label"], "ids": [row["REQ_ID"]], "note": "範囲が広い", **change}
    switch.down = True
    status, value = press(inputs, path, body)
    assert status == 200 and value["ok"] and "保存不可" not in value["text"] and work.total() == 1, value
    switch.down = False
    work.probe(switch)
    assert _upload(work, switch, requestStores=config["requestStores"]).sent == {"request": 1} and work.total() == 0
    assert next(r for r in rows_of(env, store["url"]) if r["REQ_ID"] == row["REQ_ID"])["STATUS"] == "差し戻し"
    assert [(r["ACTION"], r["NOTE"]) for r in rows_of(env, store["approvals"]) if r["REQ_ID"] == row["REQ_ID"]] == [("差し戻し", "範囲が広い")]
