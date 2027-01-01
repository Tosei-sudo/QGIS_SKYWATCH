"""
「撮像計画ファイル出力」を Web ツール「日次の計算」で (段階 2; tsudo 2026-12-20): 設定ファイルの dailyService が
use: server なら、部品は材料を読んでツールに送り、ツールの答え（画面の中身・ファイル・出力履歴の行）を使い、
ファイルと行は MIKAGE が書く。ツールが計算できなければ同じ材料をこの PC で。ここでは模擬のツール（練習モードの
サーバーの GP の置き場 + day_tool.serve）をこのプロセスの中で答えさせる。
"""
import csv
import http.client
import io
import json
import os
import threading
import time
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

import pytest

from mikage.core.analysis_server import AnalysisServer, _upload_directly, daily_covers
from mikage.core.config import parse_config
from mikage.core.dash_inputs import Inputs
from mikage.core.dash_inputs.common import InputError
from mikage.core.esri import EsriClient
from mikage.core.job_tools import plugin_version
from mikage.core.request import day_files
from mikage.core.request.day_remote import DailyService, Remote, RemoteError, daily_service_of
from mikage.core.request.day_sample import register_daily, service_transport, service_upload
from mikage.core.request.day_tool import RESULT_VERSION
from mikage.core.request.model import jst_day
from mikage.core.training.server import Service, Store, make_handler
from mikage.tests.test_dash_inputs_plan_files import CONFIG, HISTORY, Env, call, names, world  # noqa: F401 (world: the fixture)

DAILY = "https://example.com/arcgis/rest/services/MikageDaily/GPServer"


class DailyEnv(Env):
    """MIKAGE の側に、設定ファイルの JSON と Web ツールへのアップロードを足したもの。"""

    def __init__(self, config, client, files, out, settings, upload):
        super().__init__(config, client, files, out)
        self._settings, self.upload = settings, upload

    def settings(self):
        return {"config": self._settings}


@pytest.fixture
def daily(world, tmp_path):
    """The world of test_dash_inputs_plan_files twice: as it is (this PC) and with the web tool (the mock's, in this process)."""
    inputs, env, fake, out = world
    service = Service(Store(str(tmp_path / "gp.sqlite")), log=lambda *a, **k: None)
    register_daily(service, use=False)
    tool = service.gp_tools[("mikagedaily", "dailyplan")]
    runs, inner = [], tool.run

    def counted(params):
        runs.append(dict(params))
        return tool.alter(inner(params)) if getattr(tool, "alter", None) else inner(params)

    tool.run = counted
    gp = service_transport(service)

    def transport(url, form):
        return gp(url, form) if "/GPServer" in url else fake(url, form)

    settings = {**CONFIG, "dailyService": {"url": DAILY, "use": "server", "timeoutSeconds": 30}}
    config, problems = parse_config(settings)
    assert config.daily_service is not None and not [p for p in problems if "dailyService" in p]
    denv = DailyEnv(config, EsriClient(transport), env.files, env.out, settings, service_upload(service))
    return Inputs(denv), denv, inputs, fake, out, service, tool, runs


def today():
    return jst_day(time.time() * 1000).isoformat()


def same(view):
    return {k: v for k, v in view.items() if k != "computed"}


def test_the_web_tool_works_the_day_out_as_this_pc_does(daily):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily
    part = dinputs.state()["parts"]["plan_files"]
    assert part["daily"] == {"service": DAILY, "task": DAILY + "/DailyPlan", "use": "server", "timeoutSeconds": 30, "mikage": plugin_version()}
    assert inputs.state()["parts"]["plan_files"]["daily"] is None

    here = call(inputs, "/run", {"session": "p", "day": today()})
    there = call(dinputs, "/run", {"session": "p", "day": today()})
    assert there["computed"] == {"on": "server", "why": ""} and here["computed"] == {"on": "here", "why": ""}
    assert same(there) == same(here) and names(there, "採用") == ["横須賀", "大阪湾"]
    assert len(runs) == 1 and len(service.uploads) == 1
    keys = {c["name"]: c["key"] for c in here["cards"]}

    # The same changes, here and there: the same answers; the tool is sent every change each time.
    for body in ({"op": "take", "keys": [keys["呉"]], "before": keys["横須賀"]}, {"op": "take", "keys": [keys["横須賀"]], "last": True},
                 {"op": "hold", "keys": [keys["横須賀"]]}, {"op": "move", "keys": [keys["大阪湾"]]}, {"op": "reset"},
                 {"op": "hold", "keys": [keys["横須賀"]]}, {"op": "take", "keys": [keys["呉"]], "last": True},
                 {"op": "system", "system": "SYS-A"}, {"op": "boost", "keys": [keys["呉"]], "on": True}):
        a, b = call(inputs, "/change", {"session": "p", **body}), call(dinputs, "/change", {"session": "p", **body})
        assert same(a) == same(b), body
        assert len(json.loads(runs[-1]["changes"])) == len(runs) - 1
    assert b["target"] == "SYS-A" and set(names(b, "採用")) == {"呉"}
    # Still one upload: the material is sent once.
    assert len(service.uploads) == 1

    # 書き出し: the tool makes the files and the rows, MIKAGE writes them.
    ready = call(dinputs, "/prepare", {"session": "p"})
    assert ready["ok"] and ready["files"] == 1 and ready["label"] == "A" and "（1 件）" in ready["lines"][0]
    assert "run" in json.loads(runs[-1]["write"])
    done = call(dinputs, "/write", {"session": "p", "token": ready["token"]})
    assert done["ok"] and done["text"].startswith("書き出し: ") and "出力履歴" in done["text"]
    [path] = done["paths"]
    assert os.path.dirname(path) == str(out)
    rows = list(csv.reader(io.StringIO(open(path, encoding="cp932").read())))
    assert rows[0] == ["ID", "名称", "日"] and [r[1] for r in rows[1:]] == ["呉"]
    history = [r["attributes"] for r in fake.layers[HISTORY].rows]
    assert {(h["REQ_ID"], h["RESULT"], h["SYSTEM"]) for h in history} >= {("R-2", "採用", "SYS-A")}
    assert denv.changes[-1][0] == "plan_files" and "R-2" in denv.changes[-1][1]
    # Again: the day's earlier rows are counted by MIKAGE (replaced or kept).
    ready = call(dinputs, "/prepare", {"session": "p"})
    assert ready["earlier"] == 2 and "上書きするファイル 1 件" in ready["lines"]


def test_the_material_is_what_the_calculation_reads(daily, monkeypatch):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily
    sent = []
    inner = tool.run

    def keep(params):
        with open(params["material"], "rb") as f:
            sent.append(f.read())
        return inner(params)

    tool.run = keep
    call(dinputs, "/run", {"session": "p", "day": today(), "system": "SYS-A"})
    from mikage.core.request.day_material import unpack

    material, _ = unpack(sent[0])
    assert sorted(material["settings"]) == ["cloudForecast", "requestExports", "requestStores"]
    assert "satelliteCatalogs" not in material["settings"] and "dailyService" not in material["settings"]
    # Every system's schema (the system written may change after 「計算」).
    assert material["schemas"]["sys-b.schema.json"]["schema"]["required"] == ["tasks"]
    assert material["target"] == "SYS-A"


def test_this_pc_computes_when_the_tool_cannot(daily):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily

    def broken(params):
        runs.append(params)
        raise RuntimeError("サーバーのメモリ不足")

    tool.run = broken
    here = call(inputs, "/run", {"session": "p", "day": today()})
    there = call(dinputs, "/run", {"session": "p", "day": today()})
    assert there["computed"]["on"] == "here" and "サーバーのメモリ不足" in there["computed"]["why"]
    assert there["text"] == f"{here['text']}（{there['computed']['why']}）"
    assert {k: v for k, v in same(there).items() if k != "text"} == {k: v for k, v in same(here).items() if k != "text"}
    # The panel stays on this PC (the tool is not asked again), its upload deleted.
    assert len(runs) == 1 and service.uploads == {}
    keys = {c["name"]: c["key"] for c in there["cards"]}
    view = call(dinputs, "/change", {"session": "p", "op": "take", "keys": [keys["呉"]], "last": True})
    assert set(names(view, "採用")) == {"横須賀", "呉", "大阪湾"} and len(runs) == 1
    call(dinputs, "/change", {"session": "p", "op": "system", "system": "SYS-A"})
    ready = call(dinputs, "/prepare", {"session": "p"})
    done = call(dinputs, "/write", {"session": "p", "token": ready["token"]})
    assert done["ok"] and len(done["paths"]) == 1 and len(runs) == 1
    # Another 「計算」 tries the tool again.
    tool.run = lambda params: (runs.append(params), {"result": "{}"})[1]
    there = call(dinputs, "/run", {"session": "p", "day": today()})
    assert len(runs) == 2 and there["computed"]["on"] == "here" and "日次の計算の結果でない" in there["computed"]["why"]


def test_another_mikage_on_the_server_is_not_used(daily):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily

    def older(result):
        value = json.loads(result["result"])
        value["mikage"] = "0.0.1"
        return {"result": json.dumps(value)}

    tool.alter = older
    view = call(dinputs, "/run", {"session": "p", "day": today()})
    assert view["computed"]["on"] == "here" and "Web ツールの MIKAGE（0.0.1）" in view["computed"]["why"] and "公開が必要" in view["text"]


def test_a_change_refused_is_refused_and_the_tool_kept(daily):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily
    call(dinputs, "/run", {"session": "p", "day": today()})
    with pytest.raises(InputError, match="手の変更（1 番目）"):
        call(dinputs, "/change", {"session": "p", "op": "take", "keys": ["no-such-key"]})
    view = call(dinputs, "/change", {"session": "p", "op": "reset"})
    assert view["computed"]["on"] == "server" and len(runs) == 3 and json.loads(runs[-1]["changes"]) == [{"op": "reset"}]


def test_the_pages_plan_is_checked_by_its_stamp(daily):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily
    first = call(inputs, "/run", {"session": "x", "day": today()})
    keys = {c["name"]: c["key"] for c in first["cards"]}
    changes = [{"op": "take", "keys": [keys["呉"]], "last": True}, {"op": "system", "system": "SYS-A"}]
    seen = call(inputs, "/change", {"session": "x", **changes[0]})
    seen = call(inputs, "/change", {"session": "x", **changes[1]})
    # The page's 書き出し: 「計算」 again with its changes and the stamp of what it saw.
    for parts in (inputs, dinputs):
        view = call(parts, "/run", {"session": "w", "day": today(), "changes": changes, "stamp": seen["stamp"]})
        assert view["same"] is True and view["stamp"] == seen["stamp"] and set(names(view, "採用")) == {"横須賀", "呉"}
        assert call(parts, "/run", {"session": "w", "day": today(), "changes": changes[:1], "stamp": seen["stamp"]})["same"] is False
        assert "same" not in call(parts, "/run", {"session": "w", "day": today()})
        # The data changed since the page worked the day out (a candidate gone): its changes that no longer apply are
        # skipped, said, and the plan is not the one seen (the tool refuses the whole list: dropped one by one).
        gone = {"op": "take", "keys": ["見つからない"]}
        view = call(parts, "/run", {"session": "w", "day": today(), "changes": [changes[0], gone, changes[1], gone], "stamp": seen["stamp"]})
        assert view["same"] is False and view["stamp"] == seen["stamp"]
        assert [x.split("：")[0].split(": ")[0] for x in view["skipped"]] == ["手の変更（2 番目）", "手の変更（4 番目）"]
        assert set(names(view, "採用")) == {"横須賀", "呉"}
        assert "skipped" not in call(parts, "/run", {"session": "w", "day": today(), "changes": changes, "stamp": seen["stamp"]})
    with pytest.raises(InputError, match="手の変更（1 番目）"):
        call(inputs, "/run", {"session": "w", "day": today(), "changes": [{"op": "drop"}]})
    with pytest.raises(InputError, match="手の変更（1 番目）"):
        call(dinputs, "/run", {"session": "w", "day": today(), "changes": [{"op": "take", "keys": ["見つからない"]}]})
    with pytest.raises(InputError, match="配列"):
        call(dinputs, "/run", {"session": "w", "day": today(), "changes": {"op": "reset"}})
    # The same panel run again: its earlier upload deleted.
    assert len(service.uploads) == 1


def test_a_file_not_written_is_told_to_the_tool(daily, monkeypatch):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily
    call(dinputs, "/run", {"session": "p", "day": today(), "system": "SYS-A"})
    ready = call(dinputs, "/prepare", {"session": "p"})

    def refused(w, folder):
        raise PermissionError(13, "Permission denied", os.path.join(folder, w.file_name))

    monkeypatch.setattr(day_files, "write", refused)
    done = call(dinputs, "/write", {"session": "p", "token": ready["token"]})
    asked = json.loads(runs[-1]["write"])
    assert done["ok"] is False and done["paths"] == [] and list(asked["failed"]) and "run" in asked
    history = [r["attributes"] for r in fake.layers[HISTORY].rows]
    # 横須賀's file was not written: its row is kept as 見送り (as the dock does).
    assert history and all(h["RESULT"] != "採用" for h in history)


def test_without_the_upload_or_with_use_local_this_pc_computes(daily):
    dinputs, denv, inputs, fake, out, service, tool, runs = daily
    denv.upload = None
    assert call(dinputs, "/run", {"session": "p", "day": today()})["computed"] == {"on": "here", "why": ""}
    denv.upload = service_upload(service)
    settings = {**CONFIG, "dailyService": {"url": DAILY, "use": "local"}}
    denv._config, _ = parse_config(settings)
    assert call(dinputs, "/run", {"session": "p", "day": today()})["computed"] == {"on": "here", "why": ""}
    assert runs == [] and dinputs.state()["parts"]["plan_files"]["daily"]["use"] == "local"


# ---- the settings, the calls -------------------------------------------------------------------------


def test_the_setting():
    problems = []
    s = daily_service_of(DAILY + "/DailyPlan/", problems)
    assert s == DailyService(DAILY + "/DailyPlan", "server", 180) and s.service_url == DAILY and s.task_url == DAILY + "/DailyPlan"
    assert s.covers(DAILY) and s.covers(DAILY + "/uploads/upload") and s.covers(DAILY.upper() + "/DailyPlan/jobs/j1?f=json")
    assert not s.covers(DAILY + "x") and not s.covers("https://example.com/arcgis/rest/services/Other/GPServer")
    assert daily_service_of({"url": DAILY, "use": "maybe", "timeoutSeconds": 5}, problems) == DailyService(DAILY, "local", 180)
    assert any("use" in p for p in problems) and any("timeoutSeconds" in p for p in problems)
    assert daily_service_of({"url": "https://example.com/arcgis/rest/services/X/FeatureServer/0"}, problems) is None
    assert daily_service_of(3, problems) is None


def test_the_calls_wait_for_the_job_and_cancel_a_late_one():
    asked, clock = [], [0.0]
    states = iter(["esriJobSubmitted", "esriJobExecuting", "esriJobSucceeded"])

    def ask(url, params):
        asked.append(url.rsplit("/", 2)[-2:] if "/jobs/" in url else url.rsplit("/", 1)[-1])
        if url.endswith("/submitJob"):
            return {"jobId": "j1", "jobStatus": "esriJobSubmitted"}
        if url.endswith("/results/result"):
            return {"paramName": "result", "value": json.dumps({"kind": "mikage-daily-result", "version": RESULT_VERSION, "view": {}})}
        if url.endswith("/cancel"):
            return {"jobStatus": "esriJobCancelling"}
        return {"jobId": "j1", "jobStatus": next(states)}

    def sleep(seconds):
        clock[0] += seconds

    remote = Remote(DailyService(DAILY, timeout=10), ask, lambda url, name, data: {"item": {"itemID": "i1"}}, sleep, lambda: clock[0])
    assert remote.put(b"PK") == "i1"
    assert remote.run("i1", [{"op": "reset"}])["kind"] == "mikage-daily-result"
    assert asked == ["submitJob", ["jobs", "j1"], ["jobs", "j1"], ["jobs", "j1"], ["results", "result"]]

    states = iter(["esriJobExecuting"] * 100)
    with pytest.raises(RemoteError, match="10 秒以内に未完了"):
        remote.run("i1")
    assert asked[-1] == ["j1", "cancel"]
    with pytest.raises(RemoteError, match="アップロード"):
        Remote(DailyService(DAILY), ask, lambda url, name, data: {"success": False}).put(b"PK")

    def failed(url, params):
        if url.endswith("/submitJob"):
            return {"jobId": "j2", "jobStatus": "esriJobFailed"}
        return {"jobStatus": "esriJobFailed", "messages": [{"type": "esriJobMessageTypeError", "description": "手の変更（1 番目）: 依頼なし"}]}

    with pytest.raises(RemoteError, match="手の変更（1 番目）: 依頼なし"):
        Remote(DailyService(DAILY), failed, None).run("i1")


def test_the_mock_serves_the_tool_over_http(tmp_path):
    """mock_esri.py's web tool: uploads (a browser's multipart too), submitJob, the job, its result, the upload deleted."""
    from mikage.core.request.day_material import pack
    from mikage.core.request.day_sample import sample_read

    service = Service(Store(str(tmp_path / "gp.sqlite")), log=lambda *a, **k: None)
    register_daily(service)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(service, str(tmp_path), quiet=True))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}/arcgis/rest/services/MikageDaily/GPServer"
    try:
        data = pack(sample_read().material)
        item = _upload_directly(base + "/uploads/upload", "m.zip", data)["item"]["itemID"]
        # A browser's boundary has capitals.
        boundary = "----WebKitFormBoundaryAbCdEf123"
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="f"\r\n\r\njson\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="m.zip"\r\n'
                "Content-Type: application/zip\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
        c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        c.request("POST", base.split(":" + str(server.server_address[1]), 1)[1] + "/uploads/upload", body,
                  {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        other = json.loads(c.getresponse().read())["item"]["itemID"]
        assert service.uploads[other][1] == data == service.uploads[item][1]

        def post(url, form):
            from urllib.parse import urlencode

            with urlopen(Request(url, data=urlencode({**form, "f": "json"}).encode(), method="POST"), timeout=60) as r:
                return json.loads(r.read())

        info = post(base, {})
        assert info["tasks"] == ["DailyPlan"]
        job = post(base + "/DailyPlan/submitJob", {"material": json.dumps({"itemID": item}), "changes": "[]"})
        state = post(f"{base}/DailyPlan/jobs/{job['jobId']}", {})
        assert state["jobStatus"] == "esriJobSucceeded" and "result" in state["results"]
        result = json.loads(post(f"{base}/DailyPlan/jobs/{job['jobId']}/results/result", {})["value"])
        assert result["kind"] == "mikage-daily-result" and result["view"]["cards"]
        bad = post(base + "/DailyPlan/submitJob", {"material": json.dumps({"itemID": item}), "changes": "{"})
        state = post(f"{base}/DailyPlan/jobs/{bad['jobId']}", {})
        assert state["jobStatus"] == "esriJobFailed" and "JSON 以外" in state["messages"][0]["description"]
        assert post(f"{base}/uploads/{item}/delete", {}) == {"success": True} and item not in service.uploads
    finally:
        server.shutdown()
        server.server_close()


def test_the_page_gets_a_token_for_the_tool_only_when_it_is_used():
    config = {"requestStores": [], "dailyService": {"url": DAILY, "use": "server"}}
    assert daily_covers(config, DAILY + "/uploads/upload") and daily_covers(config, DAILY + "/DailyPlan/jobs/j1/results/result")
    assert not daily_covers({**config, "dailyService": {"url": DAILY, "use": "local"}}, DAILY + "/uploads/upload")
    assert not daily_covers(config, "https://example.com/arcgis/rest/services/Other/GPServer/uploads/upload")
    assert not daily_covers({}, DAILY)

    routes = []

    def route(url, renew, referer):
        routes.append(url)
        return {"direct": True, "token": "t", "expires": 5}

    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": config, "problem": ""}, lambda url, params: {}, route=route)
    try:
        def token(url):
            c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
            c.request("POST", "/mikage/token", body=json.dumps({"url": url}),
                      headers={"Host": f"127.0.0.1:{s.port}", "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"})
            r = c.getresponse()
            return r.status, json.loads(r.read())

        assert token(DAILY + "/uploads/upload") == (200, {"direct": True, "token": "t", "expires": 5})
        assert token(DAILY + "/DailyPlan/submitJob")[0] == 200 and routes == [DAILY + "/uploads/upload", DAILY + "/DailyPlan/submitJob"]
        assert token("https://example.com/arcgis/rest/services/Other/GPServer/uploads/upload")[0] == 403
    finally:
        s.stop()
