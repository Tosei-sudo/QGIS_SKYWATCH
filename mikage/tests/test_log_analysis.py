"""
ログ分析 (tsudo 2026-12-24: 「ログ確認するの大変だから、簡易ログ分析ツールを組み込めない？ついでにアークサーバーのログも
時間的整合と引っ張る感じで」): the 監査ログ read back (core/audit_read.py), what a refused save leaves in it (tsudo's card
「列名と値を残す」), ArcGIS Server's logs (core/server_logs.py), the servers' clocks (core/server_clock.py), and the page's
addresses (core/dash_views/logs.py). Pure Python, against a fake server and 練習モード's.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from http.server import ThreadingHTTPServer

import pytest

from mikage.core import audit, audit_read, server_clock, server_logs, sign_in
from mikage.core.analysis_server import _ask_directly
from mikage.core.audit import AuditLog, AuditSettings
from mikage.core.config import load_jsonc
from mikage.core.dash_views import Views
from mikage.core.dash_views.plain import PlainViewEnv
from mikage.core.esri import BusyError, EsriClient, EsriError
from mikage.core.training import sample
from mikage.core.training.server import Service, make_handler, open_data

URL = "https://gis.example/arcgis/rest/services/R/FeatureServer/1"
SITE = server_logs.Site("https://gis.example/arcgis")
CONFIG = {"observationStores": [{"id": "o", "label": "観測記録", "url": URL}],
          "baseMaps": [{"id": "b", "label": "ArcGIS Online", "url": "https://services.arcgisonline.com/arcgis/rest/services/W/MapServer"}]}


@pytest.fixture(autouse=True)
def _clean():
    server_clock.forget()
    yield
    audit.set_log(None)
    server_clock.forget()
    sign_in.set_rules([])
    sign_in.set_tokens(None)


def make_log(here, session="s1", user="tsudo", computer="PC-01", **settings) -> AuditLog:
    log = AuditLog(str(here), AuditSettings(**settings), session=session, user=user, computer=computer)
    audit.set_log(log)
    return log


def lines(folder) -> list[dict]:
    out = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".jsonl"):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                out.extend(json.loads(x) for x in f.read().splitlines())
    return out


# ---- what a refused save leaves in the 監査ログ ----------------------------------------------------------

def test_a_refused_row_keeps_its_numbers_by_column_and_only_the_length_of_its_texts(tmp_path):
    log = make_log(tmp_path)

    def server(url, form):
        return json.dumps({"addResults": [
            {"objectId": 5, "success": True},
            {"objectId": -1, "success": False, "error": {"code": 1000, "description": "Unable to complete operation."}},
            {"objectId": -1, "success": False, "error": {"code": 1000, "description": "Other."}}]}).encode()

    EsriClient(server).apply_edits(URL, adds=[
        {"attributes": {"NOTE": "saved", "PIXEL_X": 1.5}},
        {"attributes": {"OBJECTID": 9, "NOTE": "秘密のメモ", "PIXEL_X": 23.25, "PIXEL_Y": 157587.99, "ACTIVE": True, "KIND": None}},
        {"attributes": {"PIXEL_Y": 8}}])
    log.write_queued()
    text = json.dumps(lines(tmp_path), ensure_ascii=False)
    (line,) = lines(tmp_path)
    assert (line["result"], line["error"], line["detail"]["failed"]) == ("partial", "Unable to complete operation.", 2)
    assert line["detail"]["refused"] == [
        {"id": 9, "columns": {"PIXEL_X": 23.25, "PIXEL_Y": 157587.99}, "chars": {"NOTE": 5}},
        {"columns": {"PIXEL_Y": 8}, "why": "Other."}]
    assert line["detail"]["ms"] >= 0
    # The row that was saved, and the words written, stay out (auditLog.values is off).
    assert "saved" not in text and "秘密" not in text and "values" not in line["detail"]


def test_a_request_refused_whole_says_why_and_one_not_answered_keeps_no_values(tmp_path):
    log = make_log(tmp_path)

    def refused(url, form):
        return json.dumps({"error": {"code": 500, "message": "ORA-01438", "details": ["token=abcdef"]}}).encode()

    def silent(url, form):
        raise BusyError(detail="https://gis.example：60 秒待っても応答なし")

    for transport in (refused, silent):
        with pytest.raises(EsriError):
            EsriClient(transport).apply_edits(URL, updates=[{"attributes": {"OBJECTID": 3, "PIXEL_Y": 12.0}}])
    log.write_queued()
    first, second = lines(tmp_path)
    assert first["result"] == "error" and "［E104］" in first["error"] and "ORA-01438" in first["error"] and "abcdef" not in first["error"]
    assert first["detail"]["refused"] == [{"id": 3, "columns": {"PIXEL_Y": 12.0}}]
    assert "refused" not in second["detail"] and "60 秒" in second["error"]


def test_many_refused_rows_are_cut_and_a_save_that_went_well_stays_as_it_was(tmp_path):
    log = make_log(tmp_path)
    n = audit.MAX_REFUSED + 7
    audit.esri_request(f"{URL}/applyEdits", {"adds": json.dumps([{"attributes": {"A": i}} for i in range(n)])},
                       {"addResults": [{"success": False}] * n}, seconds=0.25)
    audit.esri_request(f"{URL}/applyEdits", {"adds": json.dumps([{"attributes": {"A": 1}}])}, {"addResults": [{"objectId": 1, "success": True}]},
                       layer="TBL_OBSERVATION", seconds=0.25)
    log.write_queued()
    failed, well = lines(tmp_path)
    assert len(failed["detail"]["refused"]) == audit.MAX_REFUSED and failed["detail"]["refusedCut"] == 7 and failed["detail"]["ms"] == 250
    assert well["detail"] == {"layer": "TBL_OBSERVATION"}


# ---- reading it back -------------------------------------------------------------------------------------

NOON = datetime(2026, 12, 24, 12, 0).timestamp()


def put(log, when, kind="edit", action="add", **fields):
    log.write([(when, kind, action, {"result": "failed", "error": "だめ", **fields})])


def test_the_lines_of_a_period_only_failures_unless_asked(tmp_path):
    log = make_log(tmp_path)
    put(log, NOON - 7200, target="早い")
    put(log, NOON, target="失敗")
    put(log, NOON + 1, target="成功", result="ok", error="")
    put(log, NOON - 7000, "session", "clock", result="ok", error="", detail={"offsets": {"gis.example": 42.0}})
    start, end = int((NOON - 60) * 1000), int((NOON + 60) * 1000)
    found = audit_read.read([str(tmp_path)], start, end)
    assert [r["target"] for r in found.rows] == ["失敗"] and found.rows[0]["ms"] == NOON * 1000 and "prev" not in found.rows[0]
    # A clock recorded in the morning is known in the afternoon.
    assert [c["detail"]["offsets"] for c in found.clocks] == [{"gis.example": 42.0}]
    assert [r["target"] for r in audit_read.read([str(tmp_path)], start, end, failures=False).rows] == ["失敗", "成功"]
    assert audit_read.read([str(tmp_path)], start, end, failures=False, most=1).cut is True


def test_everyones_folder_with_its_placeholders_each_line_once(tmp_path):
    share = tmp_path / "share"
    pattern = str(share / "{yyyy}{mm}" / "{computer}")
    for session, computer, fmt, encoding in (("s1", "PC-01", "jsonl", ""), ("s2", "PC-02", "csv", "cp932")):
        log = make_log(tmp_path / computer, session, f"user-{computer}", computer, folder=pattern, format=fmt, encoding=encoding)
        put(log, NOON, target="表", detail={"refused": [{"columns": {"PIXEL_Y": 157587.99}}]})
        assert not log.send(NOON + 60).error
        put(log, NOON - 86400 * 40, target="ずっと前")
        # Sent again by a profile that lost its state: the same lines twice.
        os.remove(tmp_path / computer / audit.STATE)
        assert not log.send(NOON + 120).error
    start, end = int((NOON - 60) * 1000), int((NOON + 60) * 1000)
    folders = audit_read.folders_of(pattern, audit_read.days_of(start, end))
    assert sorted(os.path.basename(f) for f in folders) == ["PC-01", "PC-02"]
    found = audit_read.read(folders, start, end)
    assert [(r["computer"], r["user"], r["error"], r["seq"]) for r in found.rows] == [("PC-01", "user-PC-01", "だめ", 1), ("PC-02", "user-PC-02", "だめ", 1)]
    assert all(r["detail"]["refused"][0]["columns"]["PIXEL_Y"] == 157587.99 for r in found.rows)
    # The file of forty days ago is not even opened.
    assert found.files == 4 and not found.problems


def test_a_folder_that_is_not_there_is_said(tmp_path):
    assert audit_read.folders_of(str(tmp_path / "ない" / "{user}"), ["20261224"]) == []
    found = audit_read.read([str(tmp_path / "ない")], 0, 1000)
    assert found.rows == [] and "ない" in found.problems[0]


# ---- who uses which version (MIKAGE のバージョン) -----------------------------------------------------------

def used(folder, pattern, session, who, version, at, *more, tool="", fmt="jsonl", encoding="", sends=1):
    """A session of `who` (user, computer) started at `at` (`version` None: its start not recorded) and used at `more`, sent in `sends` files."""
    log = AuditLog(str(folder), AuditSettings(folder=pattern, format=fmt, encoding=encoding), session=session, user=who[0], computer=who[1])
    if version is not None:
        detail = {"tool": tool, "plugin": version} if tool else {"plugin": version, "qgis": "3.34.4"}
        log.write([(at, "session", "start", {"result": "ok", "detail": detail})])
    for i, when in enumerate(more):
        if i < sends - 1 or version is not None and not i:
            assert not log.send(when - 1).error
        log.write([(when, "open", "image", {"target": "IMG", "result": "ok"})])
    assert not log.send((more or (at,))[-1] + 60).error


def test_each_ones_last_start_says_the_version_they_use(tmp_path):
    share = tmp_path / "share"
    pattern = str(share / "{yyyy}{mm}" / "{user}")
    day = 86400
    # Two starts, the newer version last; sent in several files, one of them CSV in Shift_JIS.
    used(tmp_path / "a1", pattern, "a1", ("佐藤", "PC-01"), "0.4.0", NOON - 5 * day, NOON - 5 * day + 60)
    used(tmp_path / "a2", pattern, "a2", ("佐藤", "PC-01"), "0.4.0.20261224093000", NOON, NOON + 60, NOON + 900, NOON + 1800, fmt="csv", encoding="cp932", sends=3)
    # The same person's other computer; QGIS left open since before the period; a start nobody has; not used in the period.
    used(tmp_path / "b", pattern, "b", ("佐藤", "PC-11"), "0.4.0", NOON - 9 * day, NOON - 9 * day + 60, NOON - day)
    used(tmp_path / "c", pattern, "c", ("suzuki", "PC-02"), None, NOON - 2 * day, NOON - 2 * day)
    used(tmp_path / "d", pattern, "d", ("tanaka", "PC-03"), "0.3.0", NOON - 20 * day, NOON - 20 * day + 60)
    since, now = int((NOON - 7 * day) * 1000), int((NOON + 3600) * 1000)
    folders = audit_read.folders_of(pattern, audit_read.days_of(since - audit_read.OPEN_DAYS * 86_400_000, now))
    found = audit_read.versions(folders, since, now=now)
    assert [(u.user, u.computer, u.version, u.qgis, u.started, u.last) for u in found.rows] == [
        ("佐藤", "PC-01", "0.4.0.20261224093000", "3.34.4", NOON * 1000, (NOON + 1800) * 1000),
        ("佐藤", "PC-11", "0.4.0", "3.34.4", (NOON - 9 * day) * 1000, (NOON - day) * 1000),
        ("suzuki", "PC-02", "", "", None, (NOON - 2 * day) * 1000)]
    # 佐藤's five days old files on PC-01 are not opened (today's three tell the start), nor tanaka's.
    assert found.files == 3 + 3 + 1 and not found.problems


def test_a_tools_runs_are_rows_of_their_own_and_do_not_hide_the_person(tmp_path):
    pattern = str(tmp_path / "share")
    used(tmp_path / "a", pattern, "a", ("sato", "PC-01"), "0.4.1", NOON - 7200, NOON - 7100)
    for i in range(3):
        used(tmp_path / f"t{i}", pattern, f"t{i}", ("sato", "PC-01"), "0.4.0", NOON + i * 600, NOON + i * 600 + 5, tool="scheduled_follow")
    since, now = int((NOON - 86400) * 1000), int((NOON + 7200) * 1000)
    rows = audit_read.versions([pattern], since, now=now).rows
    assert [(u.tool, u.version, u.last) for u in rows] == [("scheduled_follow", "0.4.0", (NOON + 1205) * 1000), ("", "0.4.1", (NOON - 7100) * 1000)]


def test_two_people_in_one_folder_keep_their_own_versions(tmp_path):
    """A computer's `localFolder` two people share: the one whose start is not there does not take the other's version."""
    for session, user, action, at in (("a", "sato", "start", NOON), ("b", "ito", "image", NOON + 60)):
        log = AuditLog(str(tmp_path), AuditSettings(), session=session, user=user, computer="PC-01")
        log.write([(at, "session" if action == "start" else "open", action, {"result": "ok", "detail": {"plugin": "0.4.1"} if action == "start" else {}})])
    rows = audit_read.versions([str(tmp_path)], int((NOON - 60) * 1000), now=int((NOON + 600) * 1000)).rows
    assert [(u.user, u.version) for u in rows] == [("ito", ""), ("sato", "0.4.1")]


def test_this_computers_own_files_and_those_it_sent_are_one_row(tmp_path):
    pattern = str(tmp_path / "share")
    now = int(time.time())
    used(tmp_path / "here", pattern, "a", ("sato", "PC-01"), "0.4.0", now - 7200, now - 7000)
    log = make_log(tmp_path / "here", "b", "sato", "PC-01", folder=pattern)
    log.write([(now - 600, "session", "start", {"result": "ok", "detail": {"plugin": "0.4.1", "qgis": "3.34.4"}})])  # not sent yet
    used(tmp_path / "other", pattern, "c", ("ito", "PC-04"), "0.4.0", now - 3600, now - 3500)
    views = views_of({**CONFIG, "auditLog": {"folder": pattern}}, ["DEVELOPER"])
    asked = {"from": [str(int((now - 86400) * 1000))], "here": ["1"], "shared": ["1"]}
    status, value = views.handle("GET", "/logs/versions", asked, None)
    assert status == 200 and [(r["user"], r["version"]) for r in value["rows"]] == [("sato", "0.4.1"), ("ito", "0.4.0")]
    assert value["rows"][0]["last"] == value["rows"][0]["started"] == (now - 600) * 1000 and value["problems"] == []
    status, value = views.handle("GET", "/logs/versions", {**asked, "here": ["0"]}, None)
    assert [(r["user"], r["version"]) for r in value["rows"]] == [("ito", "0.4.0"), ("sato", "0.4.0")]
    # The developers only; a period that makes no sense; a folder that is not there.
    assert views_of(CONFIG, ["OBSERVER"]).handle("GET", "/logs/versions", asked, None)[0] == 400
    for since in ("", "0", str(int((now + 9999) * 1000)), "1000"):
        assert views.handle("GET", "/logs/versions", {"from": [since], "here": ["1"]}, None)[0] == 400
    gone = views_of({**CONFIG, "auditLog": {"folder": str(tmp_path / "ない")}}, ["DEVELOPER"])
    status, value = gone.handle("GET", "/logs/versions", asked, None)
    assert status == 200 and "フォルダなし" in value["problems"][0] and len(value["rows"]) == 1


# ---- the servers' clocks ---------------------------------------------------------------------------------

def dated(when: float) -> bytes:
    return format_datetime(datetime.fromtimestamp(int(when), timezone.utc), usegmt=True).encode()


def test_the_offset_narrows_with_each_answer_and_starts_again_when_a_clock_is_set():
    ahead = 42.3
    assert server_clock.offset(URL) is None
    for at in (1000.0, 1007.35, 1020.8, 1031.55):
        server_clock.note(URL, dated(at + 0.05 + ahead), at, at + 0.1)
    o = server_clock.offset("https://GIS.example/arcgis")
    assert abs(o.seconds - ahead) <= o.within <= 0.35 and o.answers == 4
    server_clock.note(URL, dated(1040.05), 1040.0, 1040.1)  # the server's clock was put right
    o = server_clock.offset(URL)
    assert abs(o.seconds) <= o.within <= 0.55 and o.answers == 1
    # Not dated, dated oddly, or an answer that took too long: nothing learned.
    for date, got in ((b"", 1.0), (b"yesterday", 1.0), (dated(99.0), 100.0)):
        server_clock.note("https://other.example/x", date, 0.0, got)
    assert set(server_clock.offsets()) == {"gis.example"}


# ---- ArcGIS Server's logs --------------------------------------------------------------------------------

def message(at, text="Error ORA-01438", **more):
    return {"type": "SEVERE", "message": text, "time": at, "source": "R.MapServer", "machine": "GIS", "user": "", "code": 10837,
            "elapsed": "0.25", "process": "1", "thread": "1", "methodName": "ApplyEdits", "requestID": f"r{at}", **more}


def test_the_newest_pages_until_the_period_is_read():
    log = [message(1_700_000_000_000 + i * 10) for i in range(25)]
    asked = []

    def server(url, form):
        assert url == "https://gis.example/arcgis/admin/logs/query" and form["filterType"] == "json"
        asked.append(form)
        found = [m for m in reversed(log) if int(form["endTime"]) <= m["time"] <= int(form["startTime"])]
        return json.dumps({"hasMore": len(found) > 10, "logMessages": found[:10], "endTime": found[:10][-1]["time"]}).encode()

    lines_ = server_logs.read(EsriClient(server), SITE, log[2]["time"], log[-1]["time"])
    assert [r["ms"] for r in lines_.rows] == [m["time"] for m in log[2:]] and not lines_.cut and not lines_.problem
    assert len(asked) == 3 and asked[0]["level"] == "WARNING"
    assert lines_.rows[0]["elapsed"] == 250 and lines_.rows[0]["code"] == "10837" and "user" not in lines_.rows[0]
    cut = server_logs.read(EsriClient(server), SITE, log[0]["time"], log[-1]["time"], most=5)
    assert cut.cut and [r["ms"] for r in cut.rows] == [m["time"] for m in log[-5:]]


def test_secrets_in_the_servers_words_are_masked():
    def server(url, form):
        return json.dumps({"hasMore": False, "logMessages": [message(1000, "GET https://u:pw@h/x?token=SECRET1"), {"time": "?"}, 3]}).encode()

    (row,) = server_logs.read(EsriClient(server), SITE, 0, 2000).rows
    assert "SECRET1" not in row["message"] and "pw@" not in row["message"]


@pytest.mark.parametrize("answer, said", [
    ({"status": "error", "messages": ["Unauthorized access. Token not found."], "code": 499}, "公開者の権限"),
    ({"error": {"code": 403, "message": "Forbidden"}}, "公開者の権限"),
    ({"error": {"code": 404, "message": "Not Found"}}, "管理用アクセス"),
    ({"unknown": 1}, "ログの形でない応答"),
])
def test_a_server_that_gives_none_says_why_and_what_to_do(answer, said):
    lines_ = server_logs.read(EsriClient(lambda url, form: json.dumps(answer).encode()), SITE, 0, 1)
    assert lines_.rows == [] and said in lines_.problem and "ファイルを追加" in lines_.problem


def test_the_administrations_address_the_portal_knows_only_under_the_same_sign_in():
    sign_in.set_rules(sign_in.sign_in_rules_of([{"method": "iwa", "portal": "https://portal.example/portal", "domains": ["*.example"]}], []))

    class Tokens:
        def token(self, rule):
            return "PORTAL-TOKEN"

    sign_in.set_tokens(Tokens())
    asked = []

    def server_with(admin):
        def server(url, form):
            asked.append((url, form.get("token")))
            if url.endswith("/portals/self/servers"):
                return json.dumps({"servers": [{"url": "https://gis.example/arcgis", "adminUrl": admin}]}).encode()
            if url.startswith("https://gis.example/"):
                return json.dumps({"error": {"code": 404, "message": "Not Found"}}).encode()
            return json.dumps({"hasMore": False, "logMessages": [message(1000)]}).encode()
        return server

    found = server_logs.read(EsriClient(server_with("https://gis01.example:6443/arcgis")), SITE, 0, 2000)
    assert len(found.rows) == 1 and not found.problem
    assert asked[0] == ("https://gis.example/arcgis/admin/logs/query", "PORTAL-TOKEN")
    assert asked[-1] == ("https://gis01.example:6443/arcgis/admin/logs/query", "PORTAL-TOKEN")
    asked.clear()
    # Another domain than the settings file's: the token does not go there.
    found = server_logs.read(EsriClient(server_with("https://elsewhere.test:6443/arcgis")), SITE, 0, 2000)
    assert found.problem and not any("elsewhere" in url for url, _ in asked)


# ---- the page's addresses --------------------------------------------------------------------------------

def views_of(config, roles=None):
    return Views(PlainViewEnv(lambda: {"config": config}, _ask_directly, roles=roles))


def test_only_the_developers_and_only_the_settings_files_servers(tmp_path):
    make_log(tmp_path)
    path = "/logs/start"
    for roles in (["OBSERVER"], ["ADMIN"], []):
        status, value = views_of(CONFIG, roles).handle("GET", path, {}, None)
        assert status == 400 and "開発者グループ" in value["error"]["message"]
        assert views_of(CONFIG, roles).state()["parts"]["logs"]["ok"] is False
    status, value = views_of(CONFIG, ["DEVELOPER"]).handle("GET", path, {}, None)
    assert status == 200 and value["sites"] == [{"url": "https://gis.example/arcgis", "name": "gis.example/arcgis"}]
    assert value["here"] is True and value["shared"] == "" and {"E305", "E104"} <= {c["code"] for c in value["codes"]}
    period = {"from": ["1000"], "to": ["2000"]}
    status, value = views_of(CONFIG).handle("GET", "/logs/server", {**period, "site": ["https://elsewhere.test/arcgis"]}, None)
    assert (status, value["error"]["message"]) == (400, "設定ファイルにないサーバー")
    status, value = views_of(CONFIG).handle("GET", "/logs/audit", {**period, "where": ["shared"]}, None)
    assert status == 400 and "auditLog.folder" in value["error"]["message"]
    for bad in ({}, {"from": ["5"], "to": ["1"]}, {"from": ["1"], "to": [str(10 ** 12)]}):
        assert views_of(CONFIG).handle("GET", "/logs/audit", bad, None)[0] == 400


def test_a_save_refused_by_the_database_from_the_save_to_the_page(tmp_path):
    """The whole way against 練習モード's server, its clock 42 s ahead: refused, logged on both sides, read back in one time."""
    data = tmp_path / "server"
    server = ThreadingHTTPServer(("127.0.0.1", 0), None)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    service = Service(open_data(str(data), base, reset=True, log=lambda _text: None), log=lambda _text: None)
    service.server_logs, service.clock_ahead, service.whole_digits = [], 42.0, {"PIXEL_Y": 5}
    server.RequestHandlerClass = make_handler(service, str(data / "files"), True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        log = make_log(tmp_path / "audit")
        table = f"{base}/arcgis/rest/services/Observations/FeatureServer/0"
        client = EsriClient(lambda url, form: json.dumps(_ask_directly(url, form)).encode())
        for y in (157587.99, 99.5):
            client.ask(f"{table}/applyEdits", {"adds": json.dumps([{"attributes": {"OBS_ID": f"o{y}", "PIXEL_X": 10.0, "PIXEL_Y": y}}])})
        log.write_queued()
        sample.write_config(str(tmp_path / "config.jsonc"), base, str(data / "files"))
        config = load_jsonc((tmp_path / "config.jsonc").read_text(encoding="utf-8"))
        now = int(time.time() * 1000)
        period = {"from": [str(now - 600_000)], "to": [str(now + 60_000)]}
        views = views_of(config)
        status, mine = views.handle("GET", "/logs/audit", {**period, "where": ["here"]}, None)
        assert status == 200 and len(mine["rows"]) == 1
        refused = mine["rows"][0]
        assert refused["detail"]["refused"][0]["columns"] == {"PIXEL_X": 10.0, "PIXEL_Y": 157587.99}
        status, theirs = views.handle("GET", "/logs/server", {**period, "site": [f"{base}/arcgis"]}, None)
        assert status == 200 and not theirs["problem"]
        (said,) = [r for r in theirs["rows"] if "ORA-01438" in r["message"]]
        assert abs(theirs["offset"]["seconds"] - 42) <= theirs["offset"]["within"] + 0.01
        assert abs(said["ms"] - theirs["offset"]["seconds"] * 1000 - refused["ms"]) < 2000
        # A server without its administration: the page is told, nothing raised.
        service.server_logs = None
        status, none = views.handle("GET", "/logs/server", {**period, "site": [f"{base}/arcgis"]}, None)
        assert status == 200 and none["rows"] == [] and "管理用アクセス" in none["problem"]
    finally:
        server.shutdown()
        server.server_close()
