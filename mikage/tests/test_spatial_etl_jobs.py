"""
空間 ETL の窓口 (core/spatial_etl_jobs.py・統合データ分析のサーバーの mikage/etl/…): 設定ファイル `spatialEtl`、
一覧・試し実行・.sd 作り（試し実行が通った組み立てだけ）・1 度に 1 つ・取消、ArcGIS Pro の Python を別のプロセスで
動かすところ（ここに ArcPy はないので、答えが返る道筋まで）。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

import pytest

from mikage.core import spatial_etl_jobs as jobs
from mikage.core.analysis_server import AnalysisServer
from mikage.core.config import parse_config_text
from mikage.tests.test_analysis_server import request
from mikage.tests.test_spatial_etl import SDE, _pipeline

SETTINGS = jobs.EtlSettings("C:/ArcGIS/python.exe", {"本番": SDE}, {})


def _wait(e, job_id, seconds=10):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        status, value = e.handle("GET", "/job", {"id": [job_id]}, None)
        if value["state"] != "running":
            return value
        time.sleep(0.02)
    raise AssertionError("終わらない")


@pytest.fixture
def window(tmp_path):
    e = jobs.EtlJobs(lambda: SETTINGS, jobs.fake_engine(), needs_python=False)
    yield e
    e.stop()
    for m in ("spatial_etl", "etl_pipeline", "arcpy"):
        sys.modules.pop(m, None)


def test_the_settings_file_key():
    config, problems = parse_config_text(json.dumps({"spatialEtl": {
        "python": "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\envs\\arcgispro-py3\\python.exe",
        "connections": {"本番": "\\\\gisfs\\etl\\owner.sde", "読み": "C:\\gis\\read.gdb"},
        "folders": {"共有": "\\\\gisfs\\etl\\data", "本番": "D:\\x"}, "tryLimit": 0}}, ensure_ascii=False))
    s = config.spatial_etl
    assert s.connections == {"本番": "\\\\gisfs\\etl\\owner.sde"} and s.folders == {"共有": "\\\\gisfs\\etl\\data"}
    assert s.try_limit == jobs.TRY_LIMIT
    assert problems == ["spatialEtl の connections の「読み」は .sde のファイル",
                        "spatialEtl の名前「本番」が connections と folders の両方にある",
                        "spatialEtl の tryLimit は 1〜5000 の整数（試し実行で読む行の数）"]
    assert s.places() == {"本番": {"kind": "sde", "path": "\\\\gisfs\\etl\\owner.sde"},
                          "共有": {"kind": "folder", "path": "\\\\gisfs\\etl\\data"}}
    config, problems = parse_config_text(json.dumps({"spatialEtl": {"connections": {}}}))
    assert config.spatial_etl is None and problems[0].startswith("spatialEtl の python は ArcGIS Pro の python.exe")
    assert parse_config_text("{}")[0].spatial_etl is None


def test_the_same_pipeline_wherever_its_nodes_sit():
    a, b = _pipeline(), _pipeline()
    b["nodes"][0]["pos"] = {"x": 999, "y": 1}
    assert jobs.pipeline_key(a) == jobs.pipeline_key(b)
    b["nodes"][3]["where"] = "1=1"
    assert jobs.pipeline_key(a) != jobs.pipeline_key(b)


def test_places_say_why_they_cannot_be_used(tmp_path):
    off = jobs.EtlJobs(lambda: None)
    assert off.handle("GET", "/places", {}, None)[1]["ready"] is False
    assert off.handle("POST", "/try", {}, {"pipeline": _pipeline()})[0] == 409
    missing = jobs.EtlJobs(lambda: SETTINGS)
    assert missing.handle("GET", "/places", {}, None)[1] == {
        "ready": False, "why": "ArcGIS Pro の Python がない: C:/ArcGIS/python.exe", "tryLimit": 500,
        "places": [{"name": "本番", "kind": "sde"}], "portal": "",
        "portalWhy": "公開先のポータルがない（設定ファイルの spatialEtl.portal に書く）"}


def test_try_then_stage_and_the_sd(window):
    status, value = window.handle("POST", "/check", {}, {"pipeline": _pipeline()})
    assert (status, value) == (200, {"problems": []})
    # 試し実行が通る前は .sd を作らない
    assert window.handle("POST", "/stage", {}, {"pipeline": _pipeline(), "service": {"name": "RecentObs"}})[0] == 409
    status, value = window.handle("POST", "/try", {}, {"pipeline": _pipeline(), "values": {"基準日時": "2026-12-20 09:00"}, "limit": 4})
    assert status == 200
    done = _wait(window, value["job"])
    assert done["state"] == "done", done
    assert done["answer"]["ok"] and done["answer"]["nodes"]["obs"]["count"] == 4
    assert done["answer"]["nodes"]["out"]["written"] is False
    assert ("recent", "running") in [(p.get("node"), p["state"]) for p in done["progress"]]
    # 置き場所だけ変えた組み立ては同じもの
    moved = _pipeline()
    moved["nodes"][2]["pos"] = {"x": 10, "y": 20}
    status, value = window.handle("POST", "/stage", {}, {"pipeline": moved, "service": {"name": "RecentObs", "overwrite": True}})
    assert status == 200, value
    done = _wait(window, value["job"])
    assert done["state"] == "done", done
    assert done["answer"]["name"] == "RecentObs" and done["answer"]["size"] > 0
    status, sd = window.handle("GET", "/sd", {"id": [value["job"]]}, None)
    assert status == 200 and sd.name == "RecentObs.sd" and b"esriServiceDefinitionType_Replacement" in sd.data
    # 直した組み立ては試し実行し直す
    changed = _pipeline()
    changed["nodes"][3]["where"] = "OBSERVED_AT >= {基準日時-1d}"
    status, value = window.handle("POST", "/stage", {}, {"pipeline": changed, "service": {"name": "RecentObs"}})
    assert (status, value["error"]["message"]) == (409, "この組み立ては試し実行が通っていない（直したら試し実行し直す）")


def test_a_pipeline_with_problems_is_not_started(window):
    p = _pipeline()
    p["nodes"][3]["where"] = ""
    status, value = window.handle("POST", "/try", {}, {"pipeline": p})
    assert status == 400 and value["problems"][0]["node"] == "recent"


def test_describe_lists_a_folder_here_and_a_connection_with_arcgis_pro(tmp_path):
    (tmp_path / "a.csv").write_text("x")
    (tmp_path / "b.gdb").mkdir()
    (tmp_path / "sub").mkdir()
    (tmp_path / "notes.txt").write_text("x")
    settings = jobs.EtlSettings("python.exe", {"本番": SDE}, {"共有": str(tmp_path)})
    asked = []

    def engine(s):
        def run(command, request, folder, progress, cancelled):
            asked.append(command)
            return jobs.fake_engine()(s)(command, request, folder, progress, cancelled)
        return run

    e = jobs.EtlJobs(lambda: settings, engine, needs_python=False)
    try:
        listed = _wait(e, e.handle("POST", "/describe", {}, {"place": "共有"})[1]["job"])
        assert listed["answer"] == {"items": [{"name": "a.csv", "kind": "file"}, {"name": "b.gdb", "kind": "gdb"},
                                              {"name": "sub", "kind": "folder"}]}
        assert asked == []  # フォルダは MIKAGE が見る（Pro を待たない）
        out = _wait(e, e.handle("POST", "/describe", {}, {"place": "共有", "path": "../.."})[1]["job"])
        assert out["state"] == "failed" and out["error"] == "フォルダの外は見られない"
        tables = _wait(e, e.handle("POST", "/describe", {}, {"place": "本番"})[1]["job"])
        assert {"name": "TBL_KIND", "kind": "table"} in tables["answer"]["items"]
        fields = _wait(e, e.handle("POST", "/describe", {}, {"source": {"type": "sde", "connection": "本番", "name": "TBL_AREA"}})[1]["job"])
        assert fields["answer"]["geometry"] == "Polygon" and fields["answer"]["count"] == 2
        assert [f["name"] for f in fields["answer"]["fields"]] == ["AREA_NAME"]
        assert asked == ["describe", "describe"]
        outside = _wait(e, e.handle("POST", "/describe", {}, {"source": {"type": "file", "folder": "共有", "path": "../x.csv"}})[1]["job"])
        assert outside["error"] == "ファイルはフォルダの中から選ぶ（.. や絶対パスは不可）"
    finally:
        e.stop()


def test_one_run_at_a_time_and_cancel():
    started, release = threading.Event(), threading.Event()

    def engine(s):
        def run(command, request, folder, progress, cancelled):
            started.set()
            while not cancelled() and not release.is_set():
                time.sleep(0.01)
            if cancelled():
                raise jobs.Cancelled()
            return {"ok": True, "nodes": {}}
        return run

    e = jobs.EtlJobs(lambda: SETTINGS, engine, needs_python=False)
    try:
        first = e.handle("POST", "/try", {}, {"pipeline": _pipeline()})[1]["job"]
        started.wait(5)
        status, value = e.handle("POST", "/try", {}, {"pipeline": _pipeline()})
        assert (status, value["error"]["message"]) == (409, "実行中（試し実行）。終わるか取り消してから")
        assert e.handle("POST", "/cancel", {}, {"id": first}) == (200, {"cancelled": True})
        assert _wait(e, first)["state"] == "cancelled"
        second = e.handle("POST", "/try", {}, {"pipeline": _pipeline()})[1]["job"]
        release.set()
        assert _wait(e, second)["state"] == "done"
        assert e.handle("POST", "/cancel", {}, {"id": second}) == (200, {"cancelled": False})
        assert e.handle("GET", "/job", {"id": ["nope"]}, None)[0] == 404
    finally:
        e.stop()


def test_a_failed_run_says_why():
    def engine(s):
        def run(command, request, folder, progress, cancelled):
            raise RuntimeError("arcpy が壊れた")
        return run

    e = jobs.EtlJobs(lambda: SETTINGS, engine, needs_python=False)
    try:
        done = _wait(e, e.handle("POST", "/try", {}, {"pipeline": _pipeline()})[1]["job"])
        assert (done["state"], done["error"]) == ("failed", "RuntimeError: arcpy が壊れた")
    finally:
        e.stop()


def test_arcgis_pros_python_runs_a_copy_of_the_engine_in_its_own_folder(tmp_path, monkeypatch):
    """Here the 「ArcGIS Pro の Python」 is this Python (no ArcPy): the engine answers that it has none, through the files."""
    monkeypatch.setenv("PYTHONHOME", "/qgis/apps/Python312")
    monkeypatch.setenv("GDAL_DATA", "/qgis/share/gdal")
    run = jobs.process_engine(sys.executable)
    answer = run("run", {"pipeline": _pipeline(), "places": {}, "mode": "try"}, str(tmp_path), lambda p: None, lambda: False)
    assert answer["ok"] is False and "arcpy" in answer["error"]
    assert sorted(os.listdir(tmp_path)) == ["answer.json", "request.json", "spatial_etl.py"]
    env = jobs._clean_env()
    assert "PYTHONHOME" not in env and "GDAL_DATA" not in env and env["PYTHONUTF8"] == "1"
    with pytest.raises(jobs.etl.EtlError, match="ArcGIS Pro の Python がない"):
        jobs.process_engine(str(tmp_path / "none.exe"))("run", {}, str(tmp_path), lambda p: None, lambda: False)


def test_the_command_refuses_anything_but_a_try(tmp_path, monkeypatch):
    from mikage.core import spatial_etl as etl
    from mikage.tests.fake_arcpy_etl import FakeArcpy

    monkeypatch.setitem(sys.modules, "arcpy", FakeArcpy())
    req, ans = tmp_path / "r.json", tmp_path / "a.json"
    req.write_text(json.dumps({"pipeline": _pipeline(), "mode": "full"}), encoding="utf-8")
    etl.main(["run", str(req), str(ans)])
    assert json.loads(ans.read_text(encoding="utf-8"))["error"] == "MIKAGE から動かせるのは試し実行だけ（本番は公開した Web ツールで）"


def test_the_window_on_the_pages_server(window):
    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": {}, "problem": ""}, lambda u, p: {}, etl=window)
    try:
        status, _h, body = request(s, "GET", f"/{s.token}/mikage/etl/places")
        assert status == 200 and json.loads(body)["places"] == [{"name": "本番", "kind": "sde"}]
        status, _h, body = request(s, "POST", f"/{s.token}/mikage/etl/try", {"pipeline": _pipeline()})
        job = json.loads(body)["job"]
        assert _wait(window, job)["state"] == "done"
        status, _h, body = request(s, "POST", f"/{s.token}/mikage/etl/stage", {"pipeline": _pipeline(), "service": {"name": "X"}})
        job = json.loads(body)["job"]
        assert _wait(window, job)["state"] == "done"
        status, headers, body = request(s, "GET", f"/{s.token}/mikage/etl/sd?id={job}")
        assert status == 200 and headers["Content-Type"] == "application/octet-stream" and b"SVCManifest" in body
        status, _h, _b = request(s, "POST", f"/{s.token}/mikage/etl/try", {"pipeline": _pipeline()},
                                 headers={"Origin": "http://evil.example"})
        assert status == 403
    finally:
        s.stop()
    plain = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {})
    try:
        status, _h, body = request(plain, "GET", f"/{plain.token}/mikage/etl/places")
        assert status == 404 and "空間 ETL" in json.loads(body)["error"]["message"]
    finally:
        plain.stop()


PORTAL = "https://gis.example.co.jp/portal"


def test_the_portal_web_tools_go_to():
    from mikage.core.sign_in import SignInRule

    iwa = SignInRule("iwa", PORTAL, "", ("gis.example.co.jp",), "")
    other = SignInRule("saml", "https://map.example.com/portal", "abc", ("map.example.com",), "")
    assert jobs.portal_of(SETTINGS, [iwa]) == (PORTAL, "")
    assert jobs.portal_of(SETTINGS, [iwa, other])[0] == ""
    assert jobs.portal_of(jobs.EtlSettings("p", portal="https://x.example/portal"), [iwa, other]) == ("https://x.example/portal", "")
    config, problems = parse_config_text(json.dumps({"spatialEtl": {"python": "p", "portal": "https://gis.example.co.jp/portal/home/"}}))
    assert config.spatial_etl.portal == PORTAL and problems == []
    config, problems = parse_config_text(json.dumps({"spatialEtl": {"python": "p", "portal": "http://gis.example.co.jp/portal"}}))
    assert config.spatial_etl.portal == "" and "spatialEtl の portal" in problems[0]


def test_the_pages_token_for_the_portal(monkeypatch):
    from mikage.core import sign_in
    from mikage.core.esri import EsriError
    from mikage.core.sign_in import PortalUser, SignInRule

    asked = []

    class Tokens:
        def page_token(self, rule, referer, renew=False):
            asked.append((rule.portal, referer, renew))
            if referer == "boom":
                raise EsriError(code="E203", detail="portal：401")
            return "tok", 123.0

        def user(self, rule, again=False):
            return PortalUser("tsudo", "", "org_publisher")

    monkeypatch.setattr(sign_in, "_rules", [SignInRule("iwa", PORTAL, "", ("gis.example.co.jp",), "")])
    monkeypatch.setattr(sign_in, "tokens", lambda: Tokens())
    e = jobs.EtlJobs(lambda: SETTINGS)
    page = "http://127.0.0.1:8123/"
    assert e.handle("POST", "/portal", {}, {"renew": True}, page) == (200, {
        "portal": PORTAL, "token": "tok", "expires": 123.0, "user": "tsudo", "why": ""})
    assert asked == [(PORTAL, page, True)]
    assert e.handle("GET", "/places", {}, None)[1]["portal"] == PORTAL
    assert jobs.portal_access(PORTAL, "boom", False)["why"].startswith("トークンの発行に失敗")
    monkeypatch.setattr(sign_in, "tokens", lambda: None)
    assert jobs.portal_access(PORTAL, page, False)["why"] == "統合 Windows 認証はこの PC では使用不可"
    monkeypatch.setattr(sign_in, "_rules", [SignInRule("saml", PORTAL, "abc", ("gis.example.co.jp",), "")])
    assert "SAML" in jobs.portal_access(PORTAL, page, False)["why"]
    monkeypatch.setattr(sign_in, "_rules", [])
    assert jobs.portal_access("https://elsewhere.example/portal", page, False) == {"token": "", "expires": 0, "user": "", "why": ""}
