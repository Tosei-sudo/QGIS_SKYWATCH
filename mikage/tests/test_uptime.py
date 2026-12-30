"""
稼働の確認 (core/uptime, scheduled_watch.py; tsudo 2026-12-30, the design https://claude.ai/artifact/2n7ShFj4DnrWkMyQcNKJxh):
what is looked at, when it is 停止 or 注意, the files it is kept in, and the mails, by whole runs against a server that
answers as ArcGIS does and one that speaks SMTP. 最後の実行 of the scheduled tools (core/job_runs.py) too.
"""
from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest

from mikage.core import job_runs
from mikage.core.config import parse_config
from mikage.core.esri import EsriError
from mikage.core.request import follow_job
from mikage.core.uptime import letters, servers, states, store, things, watch_job
from mikage.core.uptime.keys import UptimeSettings, WatchedFolder
from mikage.core.uptime.states import DAY, HOUR, MINUTE, NONE, NOTE, OK, STOP, Seen, follow, settle, work
from mikage.core.time_display import JST
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_notice_mail import FROM, exchange  # noqa: F401 (a fixture)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
#: A Wednesday, 9:00 (JST): 朝のまとめ is due.
WEDNESDAY = int(datetime(2026, 12, 30, 9, 0, tzinfo=JST).timestamp() * 1000)
#: The same day at 6:00: neither the summary nor the looks of once a day.
EARLY = WEDNESDAY - 3 * HOUR
DEV = "dev@example.local"
CATALOG_FIELDS = {"IMAGE_ID": "esriFieldTypeString", "ACQ": "esriFieldTypeDate", "REG": "esriFieldTypeDate", "URL": "esriFieldTypeString"}


# ---------------------------------------------------------------- the settings

def problems_of(value) -> list[str]:
    return parse_config({"uptime": value})[1]


def test_the_setting():
    config, problems = parse_config({"uptime": r"\\nas\mikage\uptime"})
    assert not problems and config.uptime == UptimeSettings(r"\\nas\mikage\uptime")
    config, problems = parse_config({
        "imageCatalogs": [{"label": "光学", "url": "https://gis.example/arcgis/rest/services/I/FeatureServer/0", "fields": {"id": "IMAGE_ID", "acquired": "ACQ", "source": "URL"}}],
        "uptime": {"folder": "Z:/up", "summaryAt": "7:30", "keepDays": 30, "slowSeconds": 5, "certificateDays": 60, "freePercent": 5, "tleDays": 7, "cloudHours": 12,
                   "imageHours": {"光学": 12}, "imageFolders": [r"\\nas\img", {"path": r"\\nas\sar", "label": "SAR"}],
                   "jobMinutes": {"scheduled_follow": 5, "import_observations": 0}, "mailTo": DEV}})
    assert not problems
    s = config.uptime
    assert (s.summary_at, s.keep_days, s.slow_seconds, s.certificate_days, s.free_percent, s.tle_days, s.cloud_hours) == (450, 30, 5, 60, 5, 7, 12)
    assert s.image_hours == {"光学": 12} and s.job_minutes == {"scheduled_follow": 5, "import_observations": 0} and s.mail_to == (DEV,)
    assert s.folders == (WatchedFolder(r"\\nas\img", r"\\nas\img"), WatchedFolder(r"\\nas\sar", "SAR"))


@pytest.mark.parametrize("value, said", [
    (5, "共有フォルダのパス"), ({}, "uptime.folder"), ({"folder": "https://gis.example/x"}, "uptime.folder"), ({"folder": "Z:/u", "mail": 1}, "使用不可のキー"),
    ({"folder": "Z:/u", "summaryAt": "25:00"}, "summaryAt"), ({"folder": "Z:/u", "summaryAt": 8}, "summaryAt"), ({"folder": "Z:/u", "keepDays": 1}, "keepDays"),
    ({"folder": "Z:/u", "slowSeconds": "10"}, "slowSeconds"), ({"folder": "Z:/u", "imageHours": {"ない": 5}}, "imageCatalogs にない"),
    ({"folder": "Z:/u", "imageHours": 5}, "imageHours"), ({"folder": "Z:/u", "imageFolders": "x"}, "imageFolders"), ({"folder": "Z:/u", "imageFolders": [{}]}, "imageFolders[0]"),
    ({"folder": "Z:/u", "jobMinutes": {"other": 5}}, "不明なツール"), ({"folder": "Z:/u", "mailTo": "ばしょ"}, "mailTo"), ({"folder": "Z:/u", "mailTo": []}, "mailTo"),
])
def test_what_is_wrong_in_the_setting_is_said(value, said):
    problems = problems_of(value)
    assert len(problems) == 1 and said in problems[0], problems


def test_every_service_of_the_settings_file_has_a_name():
    """USES: whoever adds a key with a service gives the mail and the page a word for what stops with it."""
    from mikage.core import health
    with open(os.path.join(ROOT, "mikage", "tests", "data", "config_builder_settings.json"), encoding="utf-8") as f:
        samples = json.load(f)["fine"]
    keys = {t.path.split(".")[0].split("[")[0] for value in samples for t in health.targets(parse_config(value)[0])}
    assert keys and keys <= set(servers.USES)


# ---------------------------------------------------------------- states and 出来事

def seen(level, key="service:A", **more) -> Seen:
    return Seen(**{"id": key, "group": "arcgis", "name": key, "level": level, "value": level, "place": "gis.example", "needs": 2, "title": f"{key}の停止", **more})


def rounds(levels, **more) -> list[dict]:
    out, item = [], None
    for k, level in enumerate(levels):
        item = settle(item, seen(level, **more), k * 5 * MINUTE)
        out.append(item)
    return out


def test_it_has_stopped_after_two_failures_and_is_back_after_two_answers():
    items = rounds([OK, STOP, OK, STOP, STOP, OK, OK])
    assert [i["level"] for i in items] == [OK, OK, OK, OK, STOP, STOP, OK]
    # Since the first of the two failures; said meanwhile that it is being looked at again.
    assert items[4]["since"] == 15 * MINUTE and "1 回目の失敗" in items[3]["waiting"] and "戻って 1 回目" in items[5]["waiting"]
    assert not items[4]["waiting"] and not items[6]["waiting"]
    # The very first look failed: not known yet.
    assert [i["level"] for i in rounds([STOP, STOP])] == [NONE, STOP]


def test_slow_three_times_is_a_note_and_failing_or_slow_in_turn_is_not_right_either():
    assert [i["level"] for i in rounds([OK, NOTE, NOTE, NOTE, NOTE, OK], needs=3)] == [OK, OK, OK, NOTE, NOTE, OK]
    item = None
    for k, (level, needs) in enumerate([(OK, 1), (STOP, 2), (NOTE, 3), (STOP, 2), (NOTE, 3)]):
        item = settle(item, seen(level, needs=needs), k)
    assert item["level"] == NOTE and item["since"] == 1


def state(*levels: tuple[str, str], now: int = 0, place: str = "gis.example", **more) -> dict:
    return {k: {**settle(None, seen(level, k, needs=1, place=place, **more), now)} for k, level in levels}


def test_what_stops_together_at_a_place_is_one():
    items = {**state(("service:A", STOP), ("service:B", STOP)), **state(("site:X", STOP), head=True), **state(("job:1", STOP), place="PC 1")}
    incidents = follow([], items, 0)
    assert [(len(i["targets"]), i["title"]) for i in incidents] == [(3, "site:Xの停止（ほか 2 件）"), (1, "job:1の停止")]
    assert all(i["id"].startswith("INC-19700101-090000-") for i in incidents) and len({i["id"] for i in incidents}) == 2
    # Another within 15 minutes joins it; later, it is one of its own.
    first = incidents[0]["id"]
    items.update(state(("service:C", STOP), now=10 * MINUTE))
    incidents = follow(incidents, items, 10 * MINUTE)
    assert len(incidents) == 2 and len(incidents[0]["targets"]) == 4 and incidents[0]["id"] == first
    items.update(state(("service:D", STOP), now=30 * MINUTE))
    incidents = follow(incidents, items, 30 * MINUTE)
    assert len(incidents) == 3 and [t["id"] for t in incidents[2]["targets"]] == ["service:D"]
    # Over when all of it is back.
    items["service:A"]["level"] = items["service:B"]["level"] = items["service:C"]["level"] = OK
    assert follow(incidents, items, 40 * MINUTE)[0]["to"] is None
    items["site:X"]["level"] = OK
    assert follow(incidents, items, 45 * MINUTE)[0]["to"] == 45 * MINUTE
    # No longer in the settings file: over, and nobody is told.
    del items["job:1"]
    gone = follow(incidents, items, 45 * MINUTE)[1]
    assert gone["to"] and gone["gone"] and gone["quiet"]


def test_a_note_is_its_own_and_ends_when_it_stops():
    items = state(("a", NOTE), ("b", NOTE))
    incidents = follow([], items, 0)
    assert [i["level"] for i in incidents] == [NOTE, NOTE] and not letters.due(incidents, 0, False)
    assert len(follow(incidents, items, MINUTE)) == 2
    items["a"]["level"] = STOP
    incidents = follow(incidents, items, 2 * MINUTE)
    assert [(i["level"], i["to"]) for i in incidents] == [(NOTE, 2 * MINUTE), (NOTE, None), (STOP, None)]


def test_what_is_mailed_when():
    items = state(("a", STOP))
    incidents = follow([], items, 0)
    assert [k for k, _ in letters.due(incidents, 0, False)] == ["stop"] and not letters.due(incidents, 0, True)
    over = {"a": {**items["a"], "level": OK}}
    # Never told it had stopped (no mail server then): both at once, for a day.
    ended = follow(incidents, over, HOUR)
    assert [k for k, _ in letters.due(ended, HOUR, False)] == ["both"] and not letters.due(ended, 2 * DAY, False)
    # Told: its recovery. Over while the mails are held back: nothing.
    incidents[0]["mail"]["stop"] = 1
    assert [k for k, _ in letters.due(follow(incidents, over, HOUR), HOUR, False)] == ["back"]
    assert not letters.due(follow(incidents, over, HOUR, muted=True), HOUR, False)


def test_planned_work_is_in_the_list():
    mute = {"id": "INC-1", "from": 0, "until": HOUR, "by": "tsudo"}
    incidents = work([], mute, MINUTE)
    assert [(i["id"], i["level"], i["to"], i["title"]) for i in incidents] == [("INC-1", "work", None, "知らせを止めて作業")]
    assert len(work(incidents, mute, 2 * MINUTE)) == 1
    assert work(incidents, None, 2 * HOUR)[0]["to"] == HOUR and work(incidents, None, 30 * MINUTE)[0]["to"] == 30 * MINUTE


def test_the_summary_is_for_weekdays():
    at = 8 * 60
    assert letters.summary_due(WEDNESDAY, at, "") and not letters.summary_due(WEDNESDAY, at, "20261230") and not letters.summary_due(EARLY, at, "")
    assert not letters.summary_due(WEDNESDAY + 3 * DAY, at, "")  # (a Saturday)


# ---------------------------------------------------------------- 最後の実行 (core/job_runs.py)

@pytest.fixture(autouse=True)
def _clean():
    yield
    job_runs.share(None)
    from mikage.core import audit, edit_stamp, sign_in
    audit.set_log(None)
    edit_stamp.set_tracking(None)
    sign_in.set_rules([])


def test_a_tool_leaves_its_last_run(tmp_path):
    shared, state_folder, path = tmp_path / "up", tmp_path / "state", tmp_path / "config.json"
    shared.mkdir()

    def once(value) -> dict:
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        assert follow_job.main(["--config", str(path), "--folder", str(state_folder), "--quiet"]) == 2
        return json.loads((state_folder / job_runs.OWN).read_text(encoding="utf-8"))

    # No shared folder: only in the tool's own.
    run = once({})
    assert (run["tool"], run["code"], run["failures"], run["running"]) == ("scheduled_follow", 2, 1, False)
    assert run["failed"].startswith("失敗: 照合する台帳なし") and run["log"].startswith("follow-") and not list(shared.iterdir())
    run = once({"uptime": str(shared)})
    assert run["failures"] == 2 and len(run["starts"]) == 2
    files = list((shared / job_runs.FOLDER).glob("*.json"))
    assert len(files) == 1 and files[0].name.startswith("scheduled_follow-")
    there = json.loads(files[0].read_text(encoding="utf-8"))
    assert there["failures"] == 2 and "shared" not in there and there["pc"] == job_runs.pc_name()
    # The settings cannot be read: left where the run before left it.
    path.write_text("{", encoding="utf-8")
    assert follow_job.main(["--config", str(path), "--folder", str(state_folder), "--quiet"]) == 2
    assert json.loads(files[0].read_text(encoding="utf-8"))["failures"] == 3
    # A folder that is not there stops nothing, and is not made.
    once({"uptime": str(tmp_path / "typo")})
    assert not (tmp_path / "typo").exists()
    assert "最後の実行の記録は書き込み不可" in next(state_folder.glob("follow-*.log")).read_text(encoding="utf-8")


def test_a_trial_by_hand_is_not_a_run(tmp_path):
    from mikage.core.tickets import ticket_job
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    assert ticket_job.main(["--config", str(path), "--folder", str(tmp_path / "s"), "--quiet", "--mail-test", DEV]) == 2
    assert not (tmp_path / "s" / job_runs.OWN).exists()


def leave_run(folder, tool="scheduled_follow", pc="GIS-PC02", every=5, last=EARLY, **more) -> None:
    starts = [last - k * every * MINUTE for k in range(6, -1, -1)]
    job_runs.write_json(os.path.join(str(folder), job_runs.FOLDER, job_runs.file_name(tool, pc)), {
        "format": 1, "tool": tool, "pc": pc, "limitMinutes": 15, "log": "follow-20261230.log", "startedAt": last, "endedAt": last + 7000, "code": 0,
        "failures": 0, "last": "終了（6.8 秒）", "failed": "", "starts": starts, "running": False, **more})


def test_the_tools_are_looked_at_by_their_last_run(tmp_path):
    s = UptimeSettings(str(tmp_path))
    assert things.check_jobs(str(tmp_path / "no"), s, EARLY) is None and things.check_jobs(str(tmp_path), s, EARLY) == []

    def one(now, settings=s, **run):
        shutil.rmtree(tmp_path / job_runs.FOLDER, ignore_errors=True)
        leave_run(tmp_path, **run)
        found = things.check_jobs(str(tmp_path), settings, now)
        return found[0] if found else None

    job = one(EARLY + 4 * MINUTE)
    assert (job.level, job.name, job.value, job.place, job.log) == (OK, "定期照合", "最後の実行 06:00（5 分おき）", "PC GIS-PC02", "終了（6.8 秒）")
    # Three of its own intervals without a run: stopped at once (no second look needed).
    assert one(EARLY + 15 * MINUTE).level == OK
    job = one(EARLY + 16 * MINUTE)
    assert (job.level, job.needs, job.title) == (STOP, 1, "定期照合が動いていない") and "15 分を過ぎても" in job.why and "GIS-PC02" in job.hints
    assert one(EARLY + 16 * MINUTE, every=60).level == OK and one(EARLY + 181 * MINUTE, every=60).level == STOP
    # As the settings say, not as it has run; 0: not looked at.
    assert one(EARLY + 61 * MINUTE, UptimeSettings(str(tmp_path), job_minutes={"scheduled_follow": 60})).level == OK
    assert one(EARLY + 9 * HOUR, UptimeSettings(str(tmp_path), job_minutes={"scheduled_follow": 0})) is None
    # Running now: as long as its time limit lets it.
    assert one(EARLY + 29 * MINUTE, running=True).level == OK and one(EARLY + 31 * MINUTE, running=True).level == STOP
    job = one(EARLY, failures=3, code=1, failed="失敗: 依頼: 応答なし")
    assert (job.level, job.log) == (NOTE, "失敗: 依頼: 応答なし") and "終了コード 1" in job.why
    # A trial by hand (too few runs to tell its interval), and one no longer registered.
    assert one(EARLY + HOUR, starts=[EARLY]).level == NONE and one(EARLY + 8 * DAY, starts=[EARLY]) is None and one(EARLY + 31 * DAY) is None
    # Registered on two PCs; one the settings expect and there is no file of.
    leave_run(tmp_path, pc="GIS-PC03")
    both = things.check_jobs(str(tmp_path), UptimeSettings(str(tmp_path), job_minutes={"scheduled_tickets": 5}), EARLY)
    assert [j.name for j in both] == ["定期照合（GIS-PC02）", "定期照合（GIS-PC03）", "チケットの定期処理"] and both[2].level == NOTE


# ---------------------------------------------------------------- folders, certificates

def test_folders(tmp_path, monkeypatch):
    s = UptimeSettings(str(tmp_path))
    monkeypatch.setattr(things.shutil, "disk_usage", lambda p: SimpleNamespace(free=2 * 2 ** 40, total=10 * 2 ** 40))
    good, bad = things.check_folders([WatchedFolder(str(tmp_path), "光学"), WatchedFolder(str(tmp_path / "no"), "SAR")], s)
    assert (good.level, good.value, good.name) == (OK, "接続可・空き 20%（2.0 TB）", "画像フォルダ（光学）")
    assert (bad.level, bad.needs, bad.title) == (STOP, 2, "画像フォルダ（SAR）に接続不可")
    monkeypatch.setattr(things.shutil, "disk_usage", lambda p: SimpleNamespace(free=9, total=100))
    assert things.check_folders([WatchedFolder(str(tmp_path), "光学")], s)[0].level == NOTE
    # Windows holds a call to a server that is not there: not waited for longer than this.
    gate = threading.Event()
    with pytest.raises(TimeoutError):
        things.in_time(gate.wait, 0.05)
    gate.set()


def test_the_folders_of_the_path_mappings():
    config = parse_config({"pathMappings": [{"prefix": r"\\nas\img\2026", "label": "光学"}, {"pattern": "^//old/(.*)", "to": "//nas2/sar/$1"},
                                            {"pattern": "x", "to": "D:/img"}, {"prefix": "Z:\\img"}, {"prefix": r"\\NAS\img\2025"}]})[0]
    assert [f.path for f in things.folders_of(config, UptimeSettings("x"))] == [r"\\nas\img", r"\\nas2\sar"]
    assert [f.path for f in things.folders_of(config, UptimeSettings("x", folders=(WatchedFolder("a", "b"),)))] == ["a"]


def test_certificates():
    s = UptimeSettings("x")
    ends = {"a.example": 212, "b.example": 12.5}

    def ends_of(host, port, context):
        if host == "c.example":
            error = ssl.SSLCertVerificationError("expired")
            error.verify_code = 10
            raise error
        if host == "d.example":
            error = ssl.SSLCertVerificationError("self-signed")
            error.verify_code, error.verify_message = 18, "self-signed certificate"
            raise error
        if host == "e.example":
            raise ConnectionRefusedError()
        return EARLY + ends[host] * DAY

    urls = ["https://a.example/portal", "https://A.example/arcgis", "http://f.example/x", *(f"https://{h}.example:6443/x" for h in "bcde")]
    looked, kept = servers.check_certificates(urls, s, EARLY, None, ends_of)
    assert [(c.name, c.level, c.value) for c in looked] == [
        ("サーバー証明書（a.example）", OK, "残り 212 日"), ("サーバー証明書（b.example:6443）", NOTE, "残り 12 日"),
        ("サーバー証明書（c.example:6443）", STOP, "期限切れ"), ("サーバー証明書（d.example:6443）", NOTE, "確認不可")]
    assert kept == {"certificate:e.example:6443"}


# ---------------------------------------------------------------- whole runs

class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):  # noqa: N802
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8"), keep_blank_values=True).items()}
        self.server.asked.append(self.path)
        status, body = 200, b""
        if any(self.path.startswith(p) for p in self.server.down):
            status = 503
        elif self.path.endswith("/rest/info"):
            body = b'{"currentVersion": 11.3}'
        else:
            try:
                body = self.server.fake(self.server.base + self.path, form)
            except EsriError:
                status = 404
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class World:
    """A settings file, its servers and folders, and runs of the tool at a time."""

    def __init__(self, httpd, tmp_path, mail, monkeypatch):
        self.httpd, self.tmp, self.mails = httpd, tmp_path, mail.mails
        self.exchange = mail
        base = f"{httpd.base}/arcgis/rest/services"
        self.shared, self.images, self.own = tmp_path / "up", tmp_path / "img", tmp_path / "watch"
        self.shared.mkdir()
        self.images.mkdir()
        catalog = f"{base}/I/FeatureServer/0"
        self.catalog = httpd.fake.add_layer(catalog, FakeLayer(CATALOG_FIELDS, "esriGeometryPolygon", ordered=True))
        notices = f"{base}/MIKAGE/FeatureServer/78"
        assign, handover = f"{base}/MIKAGE/FeatureServer/3", f"{base}/MIKAGE/FeatureServer/4"
        for url in (notices, assign, handover):
            httpd.fake.add_layer(url, FakeLayer({"X": "esriFieldTypeString"}))
        self.config = {
            "imageCatalogs": [{"label": "光学", "url": catalog, "fields": {"id": "IMAGE_ID", "acquired": "ACQ", "registered": "REG", "source": "URL"}}],
            "assignments": assign, "handover": {"table": handover},
            "notices": {"url": notices, "mail": {"server": "127.0.0.1", "port": mail.server_address[1], "from": FROM, "groupAddress": DEV}},
            "uptime": {"folder": str(self.shared), "imageHours": {"光学": 12}, "imageFolders": [str(self.images)]},
        }
        self.at = EARLY
        monkeypatch.setattr(watch_job, "_now", lambda: self.at)
        self.registered(EARLY - HOUR)

    def registered(self, *times) -> None:
        for t in times:
            self.catalog.add({"IMAGE_ID": f"I-{t}", "ACQ": t, "REG": t}, {"rings": []})

    def run(self, at=None, *options, code=0, folder=None) -> dict:
        self.at = self.at + 5 * MINUTE if at is None else at
        path = self.tmp / "config.json"
        path.write_text(json.dumps(self.config, ensure_ascii=False), encoding="utf-8")
        said = watch_job.main(["--config", str(path), "--folder", str(folder or self.own), "--quiet", *options])
        assert said == code, self.log()
        return self.items()

    def items(self, folder=None) -> dict:
        s = store.read_state(str(folder or self.shared))
        return {i["name"]: i for i in s.items.values()} if s else {}

    def incidents(self) -> list[dict]:
        return store.read_state(str(self.shared)).incidents

    def log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.own.glob("watch-*.log")))

    def told(self) -> list[str]:
        out = [f"{m['Subject'].replace(chr(0xa0), ' ').replace('[MIKAGE] ', '')} → {'・'.join(to)}" for to, m in self.mails]
        self.last = [m.get_content() for _to, m in self.mails]
        self.mails.clear()
        return out


@pytest.fixture
def world(tmp_path, exchange, monkeypatch):  # noqa: F811
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.base, httpd.fake, httpd.down, httpd.asked = f"http://127.0.0.1:{httpd.server_address[1]}", FakeEsri(), set(), []
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(things.shutil, "disk_usage", lambda p: SimpleNamespace(free=40, total=100))
    yield World(httpd, tmp_path, exchange, monkeypatch)
    httpd.shutdown()
    httpd.server_close()


def levels(items: dict) -> dict:
    return {k: i["level"] for k, i in items.items()}


def test_a_quiet_run_keeps_everything_and_tells_nobody(world):
    leave_run(world.shared)
    items = world.run()
    assert levels(items) == {
        "ArcGIS Server": OK, "画像カタログ（光学）": OK, "MIKAGE の表（MIKAGE）": OK, "結果の共有フォルダ": OK, "定期照合": OK, "画像フォルダ": OK, "光学": OK,
        "属性と編集の可否": NOTE}  # (the first run makes the looks of once a day; the made-up tables lack their columns)
    assert items["光学"]["value"] == "最後の登録 05:00（1 時間 5 分前・上限 12 時間）" and items["光学"]["extra"] == {}
    assert items["MIKAGE の表（MIKAGE）"]["affects"] == "使えなくなる機能: 分担・引き継ぎメモ・通知"
    # One row of a service, however many of its layers the settings name; the page's folder has it all.
    assert sum("/MIKAGE/FeatureServer/" in p and p.endswith("/query") for p in world.httpd.asked) == 1
    assert not world.mails and "停止 0・注意 1・正常 7" in world.log()
    status = json.loads((world.shared / store.STATUS).read_text(encoding="utf-8"))
    assert status["at"] == world.at and status["mail"] is True and status["dailyDay"] == "20261230"
    assert [i["level"] for i in world.incidents()] == [NOTE]
    world.httpd.asked.clear()
    world.run()
    # The next: once a day is once a day, and what did not change is one short line.
    assert not any(p.endswith("/MIKAGE/FeatureServer/3") for p in world.httpd.asked)
    lines = list(store.day_lines(str(world.shared), EARLY, EARLY + DAY))
    assert [set(line) - {"at"} for line in lines] == [{"all"}, {"to"}] and lines[1]["to"] == {} and lines[0]["all"]["results"] == OK


def test_the_server_stops_and_is_back(world):
    world.run()
    world.httpd.down.add("/arcgis")
    items = world.run()
    assert items["ArcGIS Server"]["level"] == OK and "1 回目の失敗" in items["ArcGIS Server"]["waiting"] and not world.told()
    stopped = world.at
    items = world.run()
    assert {k for k, i in items.items() if i["level"] == STOP} == {"ArcGIS Server", "画像カタログ（光学）", "MIKAGE の表（MIKAGE）"}
    # The services behind it are not asked, and it is one 出来事 and one mail. The catalog's date stays as it was.
    world.httpd.asked.clear()
    assert world.told() == [f"停止: ArcGIS Server の応答なし（ほか 2 件） → {DEV}"]
    assert "始まり: 06:10" in world.last[0] and "止まった対象 3 件" in world.last[0] and "INC-20261230-0" in world.last[0]
    assert items["光学"]["level"] == OK
    world.run()
    assert not world.told() and [p for p in world.httpd.asked if "FeatureServer" in p] == []
    one = [i for i in world.incidents() if i["level"] == STOP]
    assert len(one) == 1 and one[0]["from"] == stopped and one[0]["mail"]["stop"]
    world.httpd.down.clear()
    world.run()
    assert not world.told()
    world.run()
    assert world.told() == [f"復旧: ArcGIS Server の応答なし（ほか 2 件） → {DEV}"] and "06:10 から 06:30 まで（20 分）" in world.last[0]
    assert [i["to"] for i in world.incidents() if i["level"] == STOP] == [world.at]
    world.run()
    assert not world.told()


def test_the_database_alone_stops(world):
    """The server still describes its layers: the row read tells."""
    world.run()
    world.httpd.down.update(f"/arcgis/rest/services/{p}/query" for p in ("I/FeatureServer/0", "MIKAGE/FeatureServer/3"))
    world.run()
    items = world.run()
    assert items["ArcGIS Server"]["level"] == OK and items["画像カタログ（光学）"]["level"] == items["MIKAGE の表（MIKAGE）"]["level"] == STOP
    assert world.told() == [f"停止: 画像カタログ（光学）の読み取りに失敗（ほか 1 件） → {DEV}"] and "Oracle" in world.last[0]


def test_a_service_that_cannot_page_is_no_stop(world):
    world.catalog.refuse_paging = True
    fake, asked = world.httpd.fake, []
    answer = fake.answer

    def refusing(url, form):
        if "resultRecordCount" in form and url.endswith("/I/FeatureServer/0/query"):
            return {"error": {"code": 400, "message": "Pagination is not supported."}}
        asked.append(form.get("where"))
        return answer(url, form)

    fake.answer = refusing
    world.run()
    assert world.run()["画像カタログ（光学）"]["level"] == OK and "1=0" in asked


def test_the_images_stop_coming(world):
    world.run(at=EARLY + 10 * HOUR)
    world.told()
    items = world.run(at=EARLY + 12 * HOUR)
    assert items["光学"]["level"] == NOTE and "13 時間前・上限 12 時間" in items["光学"]["value"]
    assert not world.told()  # (the morning's)
    # Without a limit: the usual gap as a guide, and nothing said.
    world.config["uptime"]["imageHours"] = {}
    world.registered(*(EARLY - k * 10 * HOUR for k in range(1, 10)))
    shutil.rmtree(world.own / "state")
    shutil.rmtree(world.shared)
    world.shared.mkdir()
    items = world.run(at=EARLY + 14 * HOUR)
    assert items["光学"]["level"] == NONE and items["光学"]["extra"]["gapHours"] == 10 and "上限の目安 12 時間" in items["光学"]["value"]


def test_the_morning_summary(world):
    world.run(at=EARLY)
    world.httpd.down.add("/arcgis")
    world.run()
    world.run()
    world.httpd.down.clear()
    world.run()
    world.run()
    world.told()
    world.run(at=WEDNESDAY - HOUR - 5 * MINUTE)
    assert not world.told()
    leave_run(world.shared, last=WEDNESDAY - 6 * HOUR)
    world.run(at=WEDNESDAY - HOUR)
    stop, summary = sorted(world.told())
    assert stop.startswith("停止: 定期照合が動いていない") and summary == f"稼働状況 12/30（水）: 停止 1・注意 1 → {DEV}"
    text = next(t for t in world.last if "の稼働状況です" in t)
    assert "停止 1・注意 1・正常 6" in text and "定期処理・定期照合: 最後の実行 03:00（5 分おき）" in text and "ArcGIS Server の応答なし（ほか 2 件）（15 分で復旧）" in text
    world.run()
    assert not world.told()
    # Every weekday, also when nothing is wrong.
    leave_run(world.shared, last=WEDNESDAY + DAY - HOUR)
    world.config["handover"] = world.config["assignments"] = None
    for k in ("handover", "assignments", "notices"):
        world.config.pop(k) if k != "notices" else None
    world.run(at=WEDNESDAY + DAY - HOUR)
    assert any(t.startswith("稼働状況 12/31（木）") for t in world.told())


def test_a_mail_that_does_not_go_is_sent_the_next_time(world):
    world.run()
    port, world.config["notices"]["mail"]["port"] = world.config["notices"]["mail"]["port"], 9
    world.httpd.down.add("/arcgis")
    world.run()
    world.run(code=1)
    assert "失敗: メールサーバー" in world.log() and world.incidents()[-1]["mail"]["stop"] is None
    world.config["notices"]["mail"]["port"] = port
    world.run()
    assert len(world.told()) == 1 and world.incidents()[-1]["mail"]["stop"]
    # Back before anyone could be told: one mail that says both.
    world.httpd.down.clear()
    world.run()
    world.run()
    world.told()
    world.config["notices"]["mail"]["port"] = 9
    world.httpd.down.add("/arcgis")
    world.run()
    world.run(code=1)
    world.httpd.down.clear()
    world.run(code=1)
    world.run(code=1)
    world.config["notices"]["mail"]["port"] = port
    world.run()
    assert [t.split(":")[0] for t in world.told()] == ["停止して復旧"] and "分かったこと" in world.last[0]


def test_without_a_mail_it_is_only_kept(world):
    del world.config["notices"]["mail"]["groupAddress"]
    world.run()
    world.httpd.down.add("/arcgis")
    world.run()
    world.run()
    assert not world.mails and "知らせは記録だけ" in world.log() and world.incidents()[-1]["level"] == STOP
    world.config["uptime"]["mailTo"] = ["a@example.local", "b@example.local"]
    world.run()
    assert world.told() == ["停止: ArcGIS Server の応答なし（ほか 2 件） → a@example.local・b@example.local"]


def test_the_results_folder_goes_away_and_comes_back(world):
    leave_run(world.shared, every=60)
    world.run()
    away = world.tmp / "away"
    os.rename(world.shared, away)
    world.run()
    world.run()
    # Kept here, and mailed; the tools' last runs cannot be read: as they were.
    items = world.items(world.own / "state")
    assert items["結果の共有フォルダ"]["level"] == STOP and items["定期照合"]["level"] == OK
    assert world.told() == [f"停止: 結果の共有フォルダに接続不可 → {DEV}"]
    os.rename(away, world.shared)
    world.run()
    world.run()
    assert [t.split(":")[0] for t in world.told()] == ["復旧"]
    # The days are whole there too.
    assert len(list(store.day_lines(str(world.shared), EARLY, EARLY + DAY))) == 5


def test_a_second_pc_stands_by_and_takes_over(world, monkeypatch):
    world.run()
    world.httpd.down.add("/arcgis")
    world.run()
    world.run()
    assert len(world.told()) == 1
    monkeypatch.setattr(watch_job, "pc_name", lambda: "PC-2")
    world.run(folder=world.tmp / "second")
    assert store.read_state(str(world.shared)).pc != "PC-2"
    # The first has been silent for 15 minutes: the second goes on from there (no second mail of the same stop).
    world.run(at=world.at + 20 * MINUTE, folder=world.tmp / "second")
    s = store.read_state(str(world.shared))
    assert s.pc == "PC-2" and [i["level"] for i in s.incidents if not i["to"]] == [NOTE, STOP] and not world.told()
    assert len(list(store.day_lines(str(world.shared), EARLY, EARLY + DAY))) == 4


def test_the_settings_file_cannot_be_read(world):
    world.run()
    path = world.tmp / "config.json"
    path.unlink()
    world.at += 5 * MINUTE
    assert watch_job.main(["--config", str(path), "--folder", str(world.own), "--quiet"]) == 0
    assert "前に読んだ設定で実行" in world.log() and store.read_state(str(world.shared)).at == world.at


def test_planned_work_holds_the_mails(world):
    world.run()
    job_runs.write_json(str(world.shared / store.MUTE), {"id": "INC-WORK", "from": world.at, "until": world.at + HOUR, "by": "tsudo"})
    world.httpd.down.add("/arcgis")
    world.run()
    world.run()
    assert not world.told() and {i["level"] for i in world.incidents()} == {NOTE, STOP, "work"}
    # Still so when the hour is over: told then.
    world.run(at=world.at + HOUR)
    assert len(world.told()) == 1 and [i["to"] for i in world.incidents() if i["level"] == "work"] == [EARLY + 65 * MINUTE]


def test_dry_run_and_what_is_wrong(world):
    world.run(None, "--dry-run")
    assert "[正常] ArcGIS Server: 応答" in world.log() and not list(world.shared.iterdir()) and not (world.own / job_runs.OWN).exists()
    del world.config["uptime"]
    world.run(code=2)
    assert "uptime）なし" in world.log()


def test_old_days_are_forgotten(world):
    for name in ("20260101.jsonl", "20261229.jsonl"):
        for folder in (world.shared, world.own / "state"):
            (folder / store.DAYS).mkdir(parents=True, exist_ok=True)
            (folder / store.DAYS / name).write_text('{"at": 1, "all": {}}\n', encoding="utf-8")
    world.run()
    assert store.day_files(str(world.shared)) == ["20261229.jsonl", "20261230.jsonl"] == store.day_files(str(world.own / "state"))


def test_the_command_itself():
    run = subprocess.run([sys.executable, os.path.join(ROOT, "mikage", "scheduled_watch.py"), "--help"], capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert run.returncode == 0 and "5 分おき" in run.stdout
