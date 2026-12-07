"""
SAR シミュレーションをサーバーで計算 (core/sar_sim_remote.py): the tiles go to
the web tool's uploads and jobs, the results come back and add up to what this
PC computes; failures, stopping and a result elsewhere; `sarSimService`.
"""
import json

import numpy as np
import pytest

from mikage.core import sar_sim as ss
from mikage.core import sar_sim_remote as remote

URL = "https://gis.example/server/rest/services/MIKAGE/MikageSarSim/GPServer"


class FakeTool:
    """The web tool: uploads, jobs that run the tile (as the .pyt does) after `polls` looks, results, cancels."""

    def __init__(self, polls=2, fail=(), result_host="gis.example"):
        self.polls = polls
        self.fail = set(fail)
        self.result_host = result_host
        self.uploads = {}
        self.jobs = {}
        self.deleted = []
        self.cancelled = []
        self.most_at_once = 0
        self.now = 0.0

    # -- the three ways the plugin reaches the server
    def upload(self, url, name, data):
        assert url == f"{URL}/uploads/upload" and name.endswith(".zip")
        item = f"i{len(self.uploads) + 1}"
        self.uploads[item] = data
        return {"success": True, "item": {"itemID": item, "itemName": name}}

    def ask(self, url, params):
        if url == f"{URL}/{remote.TASK}/submitJob":
            item = json.loads(params[remote.JOB_PARAM])["itemID"]
            job = f"j{len(self.jobs) + 1}"
            self.jobs[job] = {"item": item, "looks": 0, "state": "esriJobSubmitted"}
            running = sum(1 for j in self.jobs.values() if j["state"] in ("esriJobSubmitted", "esriJobExecuting"))
            self.most_at_once = max(self.most_at_once, running)
            return {"jobId": job, "jobStatus": "esriJobSubmitted"}
        if url.startswith(f"{URL}/uploads/") and url.endswith("/delete"):
            self.deleted.append(url.split("/")[-2])
            return {"success": True}
        prefix = f"{URL}/{remote.TASK}/jobs/"
        assert url.startswith(prefix), url
        rest = url[len(prefix):].split("/")
        job = self.jobs[rest[0]]
        if rest[1:] == ["cancel"]:
            self.cancelled.append(rest[0])
            job["state"] = "esriJobCancelled"
            return {"jobStatus": "esriJobCancelling"}
        if rest[1:] == ["results", remote.RESULT_PARAM]:
            assert params == {"returnType": "data"}
            return {"paramName": "result", "value": {"url": f"https://{self.result_host}/server/rest/directories/arcgisjobs/{rest[0]}/result.zip"}}
        job["looks"] += 1
        number = int(job["item"][1:])
        if job["looks"] >= self.polls:
            if number in self.fail:
                job["state"] = "esriJobFailed"
                return {"jobStatus": "esriJobFailed", "messages": [{"type": "esriJobMessageTypeError", "description": "エラー: 計算できない"}]}
            job["state"] = "esriJobSucceeded"
        else:
            job["state"] = "esriJobExecuting"
        return {"jobStatus": job["state"]}

    def fetch(self, url):
        job = url.split("/")[-2]
        part = ss.run_tile(ss.unpack_job(self.uploads[self.jobs[job]["item"]]))
        return ss.pack_part(part)

    def sleep(self, seconds):
        self.now += max(seconds, 0.01)

    def clock(self):
        return self.now

    def server(self, jobs=2):
        return remote.Server(remote.ServerSettings(URL + "/SarSimulate", jobs), self.ask, self.upload, self.fetch,
                             sleep=self.sleep, clock=self.clock)


def _scene_and_plan(monkeypatch, tiles_side=30.0):
    monkeypatch.setattr(ss, "TILE", tiles_side)
    box = (-30.0, -30.0, 30.0, 30.0)
    tris, kinds = ss.box_building(-8, -8, 8, 8, 0, 20)
    scene = ss.Scene(box, ss.flat_terrain(box), tris, kinds)
    return scene, ss.plan(scene, ss.Look(35.0, 120.0), ss.Options(resolution=2.0, quality="粗い", bounces=2))


def test_the_server_computes_what_this_pc_computes(monkeypatch):
    scene, plan = _scene_and_plan(monkeypatch)
    assert len(plan.tiles) == 4
    tool = FakeTool()
    total = ss.Total(plan.slant)
    said = []
    tool.server(jobs=3).run(len(plan.tiles), lambda k: ss.pack_job(ss.tile_job(scene, plan, k)), total.add, plan.slant,
                            status=lambda f, text: said.append((f, text)))
    here = ss.run(scene, plan)
    for name in ss._SUMS:
        assert np.array_equal(total.arrays[name], here.arrays[name]), name
    assert tool.most_at_once == 3
    assert sorted(tool.deleted) == sorted(tool.uploads)  # every uploaded file is deleted from the server
    assert said[-1][0] == 1.0 and "4/4" in said[-1][1]


def test_a_failed_tile_stops_the_run_and_cancels_the_others(monkeypatch):
    scene, plan = _scene_and_plan(monkeypatch)
    tool = FakeTool(fail={1})
    with pytest.raises(remote.ServerError, match="区画 1 .*エラー: 計算できない"):
        tool.server(jobs=2).run(len(plan.tiles), lambda k: ss.pack_job(ss.tile_job(scene, plan, k)), lambda part: None, plan.slant)
    assert tool.cancelled == ["j2"]
    assert sorted(tool.deleted) == sorted(tool.uploads)


def test_stopping_cancels_the_jobs_on_the_server(monkeypatch):
    scene, plan = _scene_and_plan(monkeypatch)
    tool = FakeTool(polls=100)
    with pytest.raises(ss.Cancelled):
        tool.server(jobs=2).run(len(plan.tiles), lambda k: ss.pack_job(ss.tile_job(scene, plan, k)), lambda part: None,
                                plan.slant, cancelled=lambda: tool.now > 5)
    assert sorted(tool.cancelled) == ["j1", "j2"]
    assert sorted(tool.deleted) == ["i1", "i2"]


def test_a_result_on_another_server_is_not_fetched(monkeypatch):
    scene, plan = _scene_and_plan(monkeypatch)
    tool = FakeTool(result_host="elsewhere.example")
    fetched = []
    tool.fetch = lambda url: fetched.append(url)
    with pytest.raises(remote.ServerError, match="別のサーバー"):
        tool.server().run(len(plan.tiles), lambda k: ss.pack_job(ss.tile_job(scene, plan, k)), lambda part: None, plan.slant)
    assert fetched == []


def test_a_broken_result_is_said(monkeypatch):
    scene, plan = _scene_and_plan(monkeypatch)
    tool = FakeTool()
    tool.fetch = lambda url: b"<html>sign in</html>"
    with pytest.raises(remote.ServerError, match="区画 \\d: 結果のファイルが zip でない"):
        tool.server().run(len(plan.tiles), lambda k: ss.pack_job(ss.tile_job(scene, plan, k)), lambda part: None, plan.slant)


def test_uploads_turned_off_are_said(monkeypatch):
    scene, plan = _scene_and_plan(monkeypatch)
    tool = FakeTool()
    tool.upload = lambda url, name, data: {"error": {"code": 400, "message": "Uploads are not enabled"}}
    with pytest.raises(remote.ServerError, match="アップロード"):
        tool.server().run(1, lambda k: ss.pack_job(ss.tile_job(scene, plan, k)), lambda part: None, plan.slant)


def test_the_setting():
    problems = []
    s = remote.server_settings_of(URL, problems)
    assert problems == [] and s.jobs == remote.JOBS and s.task_url == f"{URL}/SarSimulate"
    s = remote.server_settings_of({"url": URL + "/SarSimulate/", "jobs": 8}, problems)
    assert problems == [] and s.jobs == 8 and s.service_url == URL
    assert remote.server_settings_of("https://gis.example/x/MapServer", problems) is None
    assert remote.server_settings_of({"url": URL, "jobs": 99}, problems).jobs == remote.JOBS
    assert remote.server_settings_of(12, problems) is None
    assert len(problems) == 3


def test_the_setting_is_read_from_the_settings_file():
    from mikage.core import config

    cfg, problems = config.parse_config({"sarSimService": {"url": URL, "jobs": 6}})
    assert cfg.sar_sim_service == remote.ServerSettings(URL, 6)
    cfg, _ = config.parse_config({})
    assert cfg.sar_sim_service is None
