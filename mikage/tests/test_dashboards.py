"""
ダッシュボード (tsudo 2026-12-17: 「統合データ分析で作れるチャートとか、地図とかを保存して、組み合わせて、ArcGIS ダッシュボードみたいに
1画面で可視化」「URL共有」「配置や構成はSDEに保存して、localhostのURL」): TBL_DASHBOARD read and written by MIKAGE
(core/dashboards.py; the page only asks), the owner alone changes one (others 「複製」), a save over a newer one refused (E301),
and the shared link http://127.0.0.1:<analysisPort>/dashboard/<ID> (core/analysis_server.py).
"""
from __future__ import annotations

import http.client
import json
import re

import pytest

from mikage.core import dashboards as dash
from mikage.core.analysis_server import AnalysisServer
from mikage.core.analysis_direct import ANALYSIS_PORT
from mikage.core.config import parse_config
from mikage.core.esri import ConflictError, EsriClient, EsriError
from mikage.core.sources import EsriSource
from mikage.tests.fake_esri import FakeEsri, FakeLayer

URL = "https://x/arcgis/rest/services/Dashboards/FeatureServer/0"
S, I = "esriFieldTypeString", "esriFieldTypeSmallInteger"
FIELDS = {"DASHBOARD_ID": S, "TITLE": S, "DESCRIPTION": S, "LAYOUT": S, "OWNER_USER": S, "SHARED": I, "REVISION": "esriFieldTypeInteger",
          "UPDATED_DATE": "esriFieldTypeDate"}
LAYOUT = {"format": "mikage-dashboard", "version": 1, "refresh": 0, "params": [],
          "panels": [{"id": "p1", "kind": "number", "title": "件数", "x": 0, "y": 0, "w": 3, "h": 2, "text": "SELECT COUNT(*) AS n FROM T"}]}


class Env:
    def __init__(self, fake: FakeEsri, user: str, source=EsriSource(URL, dict(dash.DEFAULT_DASHBOARD_FIELDS))):
        self.fake, self.name, self.table = fake, user, source

    def source(self):
        return (self.table, "") if self.table else (None, "設定ファイルに dashboards なし")

    def client(self):
        return EsriClient(self.fake)

    def user(self):
        return self.name


@pytest.fixture
def table():
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer(dict(FIELDS), "esriGeometryNull"))
    layer.extra = {"editFieldsInfo": {"editDateField": "UPDATED_DATE"}}
    return fake, layer


def test_the_settings_entries():
    config, problems = parse_config({"dashboards": URL, "analysisPort": 47700})
    assert config.dashboards == EsriSource(URL, dict(dash.DEFAULT_DASHBOARD_FIELDS)) and config.analysis_port == 47700 and not problems
    config, problems = parse_config({"analysisPort": 80})
    assert config.dashboards is None and config.analysis_port == ANALYSIS_PORT == 47632
    assert any("analysisPort" in p for p in problems)
    assert dash.clean_id(" DB-ABC ") == "DB-ABC" and dash.clean_id("../x") == "" and dash.clean_id(None) == ""
    assert dash.new_id().startswith("DB-") and len(dash.new_id()) == 11


def test_saved_by_its_owner_and_seen_by_the_others(table):
    fake, layer = table
    suzuki = dash.Dashboards(Env(fake, "suzuki"))
    tanaka = dash.Dashboards(Env(fake, "TANAKA"))
    status, saved = suzuki.handle("POST", "/save", {}, {"title": "観測の様子", "description": "毎朝", "layout": LAYOUT})
    item = saved["item"]
    assert status == 200 and item["id"].startswith("DB-") and item["owner"] == "suzuki" and item["revision"] == 1 and item["mine"]
    assert item["layout"] == LAYOUT and item["shared"] is True
    row = layer.rows[0]["attributes"]
    assert json.loads(row["LAYOUT"]) == LAYOUT and row["SHARED"] == 1 and row["OWNER_USER"] == "suzuki"
    # Not shared: only its owner lists it (anyone with the link opens it).
    _s, private = suzuki.handle("POST", "/save", {}, {"title": "下書き", "shared": False, "layout": LAYOUT})
    assert [x["title"] for x in suzuki.handle("GET", "/list", {}, None)[1]["items"]] in (["下書き", "観測の様子"], ["観測の様子", "下書き"])
    listed = tanaka.handle("GET", "/list", {}, None)[1]
    assert listed["ready"] and listed["user"] == "TANAKA" and [(x["title"], x["mine"], "layout" in x) for x in listed["items"]] == [("観測の様子", False, False)]
    assert tanaka.handle("GET", "/one", {"id": [private["item"]["id"]]}, None)[1]["item"]["title"] == "下書き"
    # Another person: not changed, not deleted (「複製」 saves their own).
    status, refused = tanaka.handle("POST", "/save", {}, {"id": item["id"], "revision": 1, "title": "横取り", "layout": LAYOUT})
    assert status == 400 and refused["error"]["message"] == "作成者（suzuki）以外は変更不可。「複製」で自分のダッシュボードとして保存"
    assert tanaka.handle("POST", "/delete", {}, {"id": item["id"]})[0] == 400
    _s, copy = tanaka.handle("POST", "/save", {}, {"title": "観測の様子（コピー）", "shared": False, "layout": LAYOUT})
    assert copy["item"]["owner"] == "TANAKA" and copy["item"]["id"] != item["id"]
    # The owner in another case is the owner.
    status, changed = dash.Dashboards(Env(fake, "SUZUKI")).handle("POST", "/save", {}, {"id": item["id"], "revision": 1, "title": "観測", "layout": LAYOUT})
    assert status == 200 and changed["item"]["revision"] == 2 and changed["item"]["title"] == "観測"
    # Read before that save: refused, not overwritten.
    with pytest.raises(ConflictError):
        suzuki.handle("POST", "/save", {}, {"id": item["id"], "revision": 1, "title": "古い", "layout": LAYOUT})
    with pytest.raises(ConflictError):
        suzuki.handle("POST", "/delete", {}, {"id": item["id"], "revision": 1})
    assert suzuki.handle("POST", "/delete", {}, {"id": item["id"], "revision": 2}) == (200, {"deleted": item["id"]})
    assert suzuki.handle("GET", "/one", {"id": [item["id"]]}, None)[0] == 400
    assert len(layer.rows) == 2


def test_a_layout_with_a_cap_has_a_format_of_its_own(table):
    """表示の上限 (tsudo 2026-12-25): a MIKAGE (page) that knows no cap must not open it and show all; what neither writes is refused."""
    fake, layer = table
    suzuki = dash.Dashboards(Env(fake, "suzuki"))
    capped = {**LAYOUT, "format": dash.CAPPED_FORMAT, "cap": {"level": "秘密", "categories": ["営業情報"]}}
    status, saved = suzuki.handle("POST", "/save", {}, {"title": "上限つき", "layout": capped})
    assert status == 200 and saved["item"]["layout"] == capped and json.loads(layer.rows[0]["attributes"]["LAYOUT"]) == capped
    assert dash.CAPPED_FORMAT == "mikage-dashboard-capped" != dash.LAYOUT_FORMAT
    assert suzuki.handle("POST", "/save", {}, {"title": "x", "layout": {**LAYOUT, "format": "mikage-dashboard-9"}})[0] == 400


def test_every_layout_for_the_impact_of_a_change(table):
    """影響範囲 (tsudo 2026-12-23): all of them with their layouts; another person's own comes without its title."""
    fake, layer = table
    suzuki, tanaka = dash.Dashboards(Env(fake, "suzuki")), dash.Dashboards(Env(fake, "TANAKA"))
    for who, title, shared in ((suzuki, "観測の様子", True), (suzuki, "下書き", False), (tanaka, "田中の下書き", False)):
        assert who.handle("POST", "/save", {}, {"title": title, "description": "説明", "shared": shared, "layout": LAYOUT})[0] == 200
    layer.rows.append(json.loads(json.dumps(layer.rows[0])))  # The same id twice (added by hand): once.
    layer.rows[-1]["attributes"]["OBJECTID"] = 99
    status, got = tanaka.handle("GET", "/layouts", {}, None)
    assert status == 200 and got["user"] == "TANAKA"
    assert sorted((x["title"], x["description"], x["owner"], x["mine"], x.get("hidden", False)) for x in got["items"]) == [
        ("", "", "suzuki", False, True), ("田中の下書き", "説明", "TANAKA", True, False), ("観測の様子", "説明", "suzuki", False, False)]
    assert all(x["layout"] == LAYOUT and x["id"].startswith("DB-") for x in got["items"])
    status, none = dash.Dashboards(Env(fake, "suzuki", None)).handle("GET", "/layouts", {}, None)
    assert status == 400 and "dashboards" in none["error"]["message"]


def test_a_new_one_saved_again_after_a_lost_answer_is_one_row(table):
    """tsudo 2026-12-22 「保存完了まで時間かかると何度か押して重複して新規作成」: the page names a new dashboard itself (`newId`)."""
    fake, layer = table
    suzuki = dash.Dashboards(Env(fake, "suzuki"))
    ask = {"newId": "DB-0123ABCD", "title": "観測の様子", "layout": LAYOUT}
    assert suzuki.handle("POST", "/save", {}, ask)[1]["item"]["id"] == "DB-0123ABCD"
    # The page never heard of it (as when the server answers too late) and saves again, twice: the same row, as it is now.
    for title in ("直した題", "もう一度"):
        status, again = suzuki.handle("POST", "/save", {}, {**ask, "title": title})
        assert status == 200 and again["item"]["id"] == "DB-0123ABCD" and again["item"]["title"] == title
    assert len(layer.rows) == 1 and again["item"]["revision"] == 3
    # Somebody else's id, or not an id: another one, and theirs stays.
    _s, other = dash.Dashboards(Env(fake, "TANAKA")).handle("POST", "/save", {}, ask)
    assert other["item"]["id"] != "DB-0123ABCD" and other["item"]["owner"] == "TANAKA" and len(layer.rows) == 2
    for wrong in ("DB-0123ABC", "db-0123abcd", "DB-0123ABCI", "DB-' OR '1", 5, None):
        assert dash.asked_id(wrong) == ""
        assert dash.clean_id(suzuki.handle("POST", "/save", {}, {**ask, "newId": wrong})[1]["item"]["id"]).startswith("DB-")
    assert suzuki.handle("GET", "/one", {"id": ["DB-0123ABCD"]}, None)[1]["item"]["title"] == "もう一度"


#: What a dashboard is full of: SQL, a colour's rule, 式, a text with a link.
MARKED = {**LAYOUT, "panels": [{**LAYOUT["panels"][0], "text": 'SELECT a.N FROM A a JOIN B b ON a."日" <b."次の日" AND a.N<=:n AND a.S <> \'x\''},
                               {"id": "p2", "kind": "text", "title": "<b>注意</b> & メモ", "x": 0, "y": 2, "w": 3, "h": 2,
                                "text": '<a href="https://x/?a=1&b=2" onclick="go()">一覧</a>\n\\<行>\\u003c "引用"',
                                "script": "const style = (x) => x.value<script.length ? {color: \"#f00\"} : {}; // javascript:"}],
          "rules": [{"op": "<", "value": "30"}]}


class HtmlGuard(FakeEsri):
    """ArcGIS's check of what is written (xssPreventionInfo): a text with a sign of HTML refused, as a row's failure or the request's."""

    def __init__(self, signs: str, whole: bool = False):
        super().__init__()
        self.signs, self.whole, self.refused = signs, whole, 0

    def _apply(self, layer, form):
        for key, results in (("adds", "addResults"), ("updates", "updateResults")):
            for name, value in ((n, v) for row in json.loads(form.get(key) or "[]") for n, v in row["attributes"].items()):
                if isinstance(value, str) and re.search(self.signs, value):
                    self.refused += 1
                    why = f"フィールド {name} に信頼できない HTML コンテンツが検出されました"
                    if self.whole:
                        return {"error": {"code": 400, "message": "", "details": [why]}}
                    return {"addResults": [], "updateResults": [], "deleteResults": [], results: [{"success": False, "error": {"code": 1000, "description": why}}]}
        return super()._apply(layer, form)


@pytest.mark.parametrize("whole", [False, True])
@pytest.mark.parametrize("signs, refusals", [(r"[<>]", 0), (r"[<>&]|=\s*[\"\\]|javascript:", 1)])
def test_a_layout_with_signs_of_html_is_saved(signs, refusals, whole):
    """tsudo 2026-12-23 「保存するとき信頼できないHTMLコンテンツと言われ保存できなくなるときがある」."""
    fake = HtmlGuard(signs, whole)
    layer = fake.add_layer(URL, FakeLayer(dict(FIELDS), "esriGeometryNull"))
    suzuki = dash.Dashboards(Env(fake, "suzuki"))
    status, saved = suzuki.handle("POST", "/save", {}, {"title": "雲量 <30%", "description": "<b>毎朝</b>", "layout": MARKED})
    item = saved["item"]
    assert status == 200 and item["layout"] == MARKED and fake.refused == refusals and len(layer.rows) == 1
    # The page reads the table itself too: plain JSON, whichever way it was written.
    assert json.loads(layer.rows[0]["attributes"]["LAYOUT"]) == MARKED
    assert (item["title"], item["description"]) == ("雲量 ＜30%", "＜b＞毎朝＜/b＞")
    status, again = suzuki.handle("POST", "/save", {}, {"id": item["id"], "revision": 1, "title": item["title"], "layout": MARKED})
    assert status == 200 and again["item"]["layout"] == MARKED and again["item"]["revision"] == 2 and fake.refused == refusals * 2


def test_a_refusal_that_stays_is_said():
    fake = HtmlGuard("mikage-dashboard|u002d")
    layer = fake.add_layer(URL, FakeLayer(dict(FIELDS), "esriGeometryNull"))
    with pytest.raises(EsriError, match="E305") as refused:
        dash.Dashboards(Env(fake, "suzuki")).handle("POST", "/save", {}, {"title": "x", "layout": LAYOUT})
    assert "HTML" in refused.value.detail and fake.refused == 2 and not layer.rows
    # Refused for something else: asked once.
    fake.refused, fake.signs, asked = 0, "$^", len(fake.asked)
    fake._apply = lambda layer, form: {"addResults": [{"success": False, "error": {"description": "権限なし"}}]}
    with pytest.raises(EsriError, match="E305"):
        dash.Dashboards(Env(fake, "suzuki")).handle("POST", "/save", {}, {"title": "x", "layout": LAYOUT})
    assert sum(url.endswith("/applyEdits") for url, _form in fake.asked[asked:]) == 1


def test_what_is_refused(table):
    fake, layer = table
    d = dash.Dashboards(Env(fake, "suzuki"))
    assert d.handle("POST", "/save", {}, {"title": "", "layout": LAYOUT})[1]["error"]["message"] == "題名を入力"
    # 長い題・説明は、切らずに断る (2026-12-28)
    status, value = d.handle("POST", "/save", {}, {"title": "長" * 256, "description": "説" * 1001, "layout": LAYOUT})
    assert status == 400 and value["error"]["message"] == "題は 255 文字以内で入力（今は 256 文字）・説明は 1000 文字以内で入力（今は 1001 文字）"
    assert "format" in d.handle("POST", "/save", {}, {"title": "x", "layout": {"format": "other"}})[1]["error"]["message"]
    assert d.handle("GET", "/nothing", {}, None)[0] == 404
    with pytest.raises(EsriError, match="E205"):
        dash.Dashboards(Env(fake, " ")).handle("POST", "/save", {}, {"title": "x", "layout": LAYOUT})
    # Bigger than the table's column: why, before sending.
    info = layer.info
    layer.info = lambda: {**info(), "fields": [{**f, "length": 100} if f["name"] == "LAYOUT" else f for f in info()["fields"]]}
    big = {**LAYOUT, "panels": LAYOUT["panels"] * 5}
    status, value = d.handle("POST", "/save", {}, {"title": "x", "layout": big})
    assert status == 400 and value["error"]["message"].startswith("構成が過大") and not layer.rows
    # No table in the settings file: the list says why.
    nothing = dash.Dashboards(Env(fake, "suzuki", source=None)).handle("GET", "/list", {}, None)[1]
    assert nothing["ready"] is False and nothing["items"] == []
    # A table without the needed columns.
    fake.add_layer(URL + "1", FakeLayer({"TITLE": S}, "esriGeometryNull"))
    with pytest.raises(EsriError, match="E704"):
        dash.Dashboards(Env(fake, "suzuki", source=EsriSource(URL + "1", dict(dash.DEFAULT_DASHBOARD_FIELDS)))).handle("GET", "/list", {}, None)


# ---- through the server -------------------------------------------------------------------------------


@pytest.fixture
def server(table):
    fake, _layer = table
    s = AnalysisServer(lambda: b"<!doctype html><title>t</title>", lambda: {"name": "c.json", "config": {}, "problem": ""},
                       lambda url, params: {}, dashboards=dash.Dashboards(Env(fake, "suzuki")))
    yield s
    s.stop()


def request(s, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    h = {"Host": f"127.0.0.1:{s.port}", "Sec-Fetch-Site": "same-origin", **(headers or {})}
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        h["Content-Type"] = "application/json"
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.status, dict(r.getheaders()), r.read()
    c.close()
    return out


def test_the_page_asks_mikage(server):
    status, _h, body = request(server, "POST", "/mikage/dashboards/save", {"title": "観測", "layout": LAYOUT})
    item = json.loads(body)["item"]
    assert status == 200 and item["revision"] == 1
    assert json.loads(request(server, "GET", "/mikage/dashboards/list")[2])["items"][0]["id"] == item["id"]
    # A save over a newer one: the code's words.
    status, _h, body = request(server, "POST", "/mikage/dashboards/save", {"id": item["id"], "revision": 0, "title": "x", "layout": LAYOUT})
    assert status == 500 and json.loads(body)["error"]["message"] == "ほかの人が先に変更［E301］"
    # Asked or posted by another page: refused.
    assert request(server, "GET", "/mikage/dashboards/list", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert request(server, "POST", "/mikage/dashboards/save", {"title": "x", "layout": LAYOUT}, {"Origin": "https://evil.example"})[0] == 403


def test_the_shared_link_moves_to_the_page(server):
    status, headers, _b = request(server, "GET", "/dashboard/DB-ABCDEFGH?%E7%A8%AE%E9%A1%9E=%E8%88%B9", headers={"Sec-Fetch-Dest": "document"})
    assert status == 302 and headers["Location"] == f"http://127.0.0.1:{server.port}/#dashboard/DB-ABCDEFGH?%E7%A8%AE%E9%A1%9E=%E8%88%B9"
    # localhost as well (a link written so), never another name.
    assert request(server, "GET", "/dashboard/DB-ABCDEFGH", headers={"Host": f"localhost:{server.port}"})[0] == 302
    assert request(server, "GET", "/dashboard/DB-ABCDEFGH", headers={"Host": f"evil.example:{server.port}"})[0] == 403
    # Not as a picture or a frame of another page.
    assert request(server, "GET", "/dashboard/DB-ABCDEFGH", headers={"Sec-Fetch-Dest": "image"})[0] == 403
    assert request(server, "GET", "/dashboard/../x")[0] == 404


def test_without_dashboards_the_server_says_so():
    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "", "config": {}, "problem": ""}, lambda url, params: {})
    try:
        status, _h, body = request(s, "GET", "/mikage/dashboards/list")
        assert status == 404 and "ダッシュボードを扱わない" in json.loads(body)["error"]["message"]
    finally:
        s.stop()


def test_mikage_s_map_shows_a_panel_s_shapes(table):
    """「MIKAGE の地図で見る」 (第 3 弾): the plugin's map takes the shapes; the page alone (no QGIS) is told so."""
    fake, _layer = table
    alone = dash.Dashboards(Env(fake, "suzuki")).handle("POST", "/show", {}, {"title": "船", "shapes": ["POINT (139 35)"]})
    assert alone == (400, {"error": {"code": 400, "message": dash.NO_MAP}})
    env, sent = Env(fake, "suzuki"), []
    env.show_on_map = lambda title, shapes: sent.append((title, shapes)) or {"message": "ok", "shown": len(shapes)}
    d = dash.Dashboards(env)
    assert d.handle("POST", "/show", {}, {"title": "  船の\n位置 ", "shapes": ["POINT (139 35)", " ", "POINT (140 36)"]}) == (200, {"message": "ok", "shown": 2})
    assert sent == [("船の 位置", ["POINT (139 35)", "POINT (140 36)"])]
    assert d.handle("POST", "/show", {}, {"shapes": ["POINT (1 2)"]})[1]["shown"] == 1 and sent[-1][0] == "ダッシュボード"
    for body, why in (([], "JSON"), ({"shapes": "POINT (1 2)"}, "WKT"), ({"shapes": [1]}, "WKT"), ({"shapes": [""]}, "位置のある記録なし"),
                      ({"shapes": ["POINT (1 2)"] * (dash.SHOW_MAX + 1)}, "多すぎ")):
        status, value = d.handle("POST", "/show", {}, body)
        assert status == 400 and why in value["error"]["message"]
    assert len(sent) == 2
