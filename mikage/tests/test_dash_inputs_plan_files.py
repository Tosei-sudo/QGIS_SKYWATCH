"""
手元用ダッシュボードの入力の部品「撮像計画ファイル出力」 (2026-12-19): ドックと同じ計算（core/request/day_files.py）で
その日の候補を詰め、採用・見送り・順番・繰り上げを手で変えて詰め直し、確認のあとファイルを書き、出力履歴を保存する。
"""
import csv
import io
import json
import os
import time

import pytest

from mikage.core import edit_stamp
from mikage.core.config import parse_config
from mikage.core.dash_inputs import Inputs, plan_files
from mikage.core.dash_inputs.common import InputError
from mikage.core.esri import EsriClient
from mikage.core.request.model import ImagingRequest, jst_day, square_rings
from mikage.core.request.store import DEFAULT_HISTORY_FIELDS, DEFAULT_REQUEST_FIELDS, save_request
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_plan import LINE1, LINE2

SATS = "https://example.com/arcgis/rest/services/Sats/FeatureServer/0"
LEDGER = "https://example.com/arcgis/rest/services/Req/FeatureServer/0"
HISTORY = "https://example.com/arcgis/rest/services/Req/FeatureServer/1"
SAR1 = "1 90002U 26902A   26280.50000000  .00000100  00000-0  40000-4 0  9992"
SAR2 = "2 90002  98.1800 283.0000 0001300  90.0000 270.0000 14.59200000    16"
DAY_MS = 86400000

CONFIG = {
    "cloudForecast": False,
    "satelliteCatalogs": [{"label": "衛星", "url": SATS, "fields": {"name": "NAME", "tle": "TLE", "kind": "KIND", "series": "SERIES",
                                                                    "resolution": "RES", "system": "SYSTEM"}}],
    "requestStores": [{"label": "撮像依頼", "url": LEDGER, "history": HISTORY}],
    # 軌道なし（件数だけ）で詰める: 今日の軌道で結果が変わらないように（ドックのテストと同じ）
    "requestExports": [
        {"system": "SYS-A", "label": "A", "kind": "光学", "series": ["OPT"], "limit": {"count": 1}, "orbit": False, "format": "csv",
         "encoding": "cp932", "timeZone": "Asia/Tokyo", "dateFormat": "%Y%m%d",
         "columns": [{"key": "ID", "source": "id"}, {"key": "名称", "source": "name"}, {"key": "日", "source": "start"}]},
        {"system": "SYS-B", "label": "B", "kind": "SAR", "orbit": False, "format": "json", "schema": "sys-b.schema.json", "timeZone": "UTC"},
    ],
}
SCHEMA = {"type": "object", "required": ["tasks"], "properties": {
    "tasks": {"type": "array", "x-source": "requests", "items": {"type": "object", "required": ["id"], "properties": {
        "id": {"type": "string", "x-source": "id"}}}}}}


class Env:
    """MIKAGE の側（core/dash_inputs/common.InputEnv）の代わり: 単独のサーバーと同じく設定ファイルから（plain_tools）。"""

    def __init__(self, config, client, files, out, features=None):
        self._config, self._client, self.files, self.out, self.features = config, client, files, out, features
        self.changes, self.commands = [], []

    def ready(self):
        return None

    def config(self):
        return self._config

    def client(self):
        return self._client

    def user(self):
        return "tsudo"

    def names(self):
        return ["tsudo"]

    def allows(self, feature):
        return self.features is None or feature in self.features

    def book(self):
        return None

    def changed(self, part, ids):
        self.changes.append((part, list(ids)))

    def command(self, name, value):
        self.commands.append((name, dict(value)))
        return {"message": "フォルダを表示"}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(edit_stamp, "user_name", lambda *a, **k: "tsudo")
    (tmp_path / "sys-b.schema.json").write_text(json.dumps(SCHEMA), encoding="utf-8")
    fake = FakeEsri()
    sats = fake.add_layer(SATS, FakeLayer({n: "esriFieldTypeString" for n in ("NAME", "TLE", "KIND", "SERIES", "SYSTEM")} | {"RES": "esriFieldTypeDouble"}))
    sats.add({"NAME": "OPT 1", "TLE": f"{LINE1}\n{LINE2}", "KIND": "光学", "SERIES": "OPT", "RES": 0.5})
    sats.add({"NAME": "RADAR 1", "TLE": f"{SAR1}\n{SAR2}", "KIND": "SAR", "SERIES": "RADAR", "RES": 1, "SYSTEM": "SYS-B"})
    types = {n: "esriFieldTypeString" for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: "esriFieldTypeDate" for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST", "OFF_NADIR_MIN", "OFF_NADIR_MAX", "INCIDENCE_MIN",
                                                     "INCIDENCE_MAX", "RESOLUTION_MAX", "CLOUD_NO_GO")})
    fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    htypes = {n: "esriFieldTypeString" for n in DEFAULT_HISTORY_FIELDS.values()}
    htypes.update(RUN_DATE="esriFieldTypeDate", TARGET_DATE="esriFieldTypeDate", PLANNED_AT="esriFieldTypeDate", CLOUD="esriFieldTypeDouble",
                  SCENES="esriFieldTypeInteger", BOOST_DONE="esriFieldTypeInteger")
    fake.add_layer(HISTORY, FakeLayer(htypes, "esriGeometryNone"))
    config, problems = parse_config(CONFIG)
    assert not [p for p in problems if "requestExports" in p or "requestStores" in p], problems
    client = EsriClient(fake)
    now = time.time() * 1000
    store = config.request_stores[0]
    for rid, name, kind, prio, lon in (("R-1", "横須賀", "光学", 300, 139.67), ("R-2", "呉", "光学", 320, 132.55), ("R-3", "大阪湾", "SAR", 500, 135.2)):
        save_request(client, store, None, ImagingRequest(id=rid, name=name, kind=kind, priority=prio, start=now - DAY_MS, end=now + 30 * DAY_MS,
                                                         shape_kind="点", rings=square_rings(lon, 34.5, 0.05)), now)
    out = tmp_path / "out"
    env = Env(config, client, str(tmp_path), str(out))
    return Inputs(env), env, fake, out


def call(inputs, path, body):
    status, value = inputs.handle("POST", f"/plan_files{path}", {}, body)
    if status != 200:
        raise InputError(value["error"]["message"])
    return value


def names(view, result=None):
    return [c["name"] for c in view["cards"] if result is None or c["result"] == result]


def test_the_state_offers_the_systems_and_tomorrow(world):
    inputs, env, _, _ = world
    part = inputs.state()["parts"]["plan_files"]
    assert part["ok"] and part["canWrite"] and part["stores"] == ["撮像依頼"]
    assert [s["system"] for s in part["systems"]] == ["SYS-A", "SYS-B"]
    today = jst_day(time.time() * 1000)
    assert part["today"] == today.isoformat() and part["tomorrow"] > part["today"]
    env.features = {"観測記録"}
    assert not inputs.state()["parts"]["plan_files"]["canWrite"]
    with pytest.raises(InputError, match="担当"):
        call(inputs, "/run", {"session": "p1", "day": part["today"]})


def test_the_day_by_hand_then_the_files(world):
    inputs, env, fake, out = world
    today = jst_day(time.time() * 1000).isoformat()
    view = call(inputs, "/run", {"session": "p1", "day": today})
    # A takes one a day: 横須賀 (higher) in, 呉 held back; 大阪湾 goes to B (the catalog's system).
    assert names(view, "採用") == ["横須賀", "大阪湾"] and names(view, "見送り") == ["呉"]
    held = next(c for c in view["cards"] if c["name"] == "呉")
    assert held["reason"] == "枠超過" and held["system"] == ""
    assert view["text"].startswith(f"{today}: 候補 3 件・採用 2 件・見送り 1 件") and view["counts"] == {"all": 3, "taken": 2}
    keys = {c["name"]: c["key"] for c in view["cards"]}

    # 呉 dragged into 採用 above 横須賀: taken by hand and first in the order, so A's one goes to it and 横須賀 is pushed out.
    view = call(inputs, "/change", {"session": "p1", "op": "take", "keys": [keys["呉"]], "before": keys["横須賀"]})
    assert names(view)[0] == "呉" and set(names(view, "採用")) == {"呉", "大阪湾"}
    assert next(c for c in view["cards"] if c["name"] == "呉")["manual"] == "採用"
    assert next(c for c in view["cards"] if c["name"] == "横須賀")["reason"] == "枠超過"
    # 横須賀 dragged back into 採用 (last): over A's limit by hand.
    view = call(inputs, "/change", {"session": "p1", "op": "take", "keys": [keys["横須賀"]], "last": True})
    assert set(names(view, "採用")) == {"呉", "横須賀", "大阪湾"} and names(view)[-1] == "横須賀"
    # 横須賀 dropped into 見送り.
    view = call(inputs, "/change", {"session": "p1", "op": "hold", "keys": [keys["横須賀"]]})
    assert names(view, "見送り") == ["横須賀"]
    # 大阪湾 moved last, then everything undone.
    view = call(inputs, "/change", {"session": "p1", "op": "move", "keys": [keys["大阪湾"]]})
    assert names(view)[-1] == "大阪湾"
    view = call(inputs, "/change", {"session": "p1", "op": "reset"})
    assert names(view, "採用") == ["横須賀", "大阪湾"]
    view = call(inputs, "/change", {"session": "p1", "op": "hold", "keys": [keys["横須賀"]]})
    view = call(inputs, "/change", {"session": "p1", "op": "take", "keys": [keys["呉"]], "last": True})
    assert set(names(view, "採用")) == {"呉", "大阪湾"}

    # A chosen: only what A writes (taken by A, or held where A could take it).
    view = call(inputs, "/change", {"session": "p1", "op": "system", "system": "SYS-A"})
    assert view["target"] == "SYS-A" and set(names(view)) == {"呉", "横須賀"} and [r["system"] for r in view["rooms"]] == ["SYS-A"]

    ready = call(inputs, "/prepare", {"session": "p1"})
    assert ready["ok"] and ready["files"] == 1 and ready["earlier"] == 0 and ready["label"] == "A"
    assert ready["lines"][0].startswith("A: ") and str(out) in ready["lines"][0] and "（1 件）" in ready["lines"][0]
    assert "A の分だけ書き出し" in ready["lines"][1]
    # A change after the check: written only after asking again.
    call(inputs, "/change", {"session": "p1", "op": "boost", "keys": [keys["呉"]], "on": True})
    with pytest.raises(InputError, match="確認のあとに変更"):
        call(inputs, "/write", {"session": "p1", "token": ready["token"]})
    ready = call(inputs, "/prepare", {"session": "p1"})
    done = call(inputs, "/write", {"session": "p1", "token": ready["token"]})
    assert done["ok"] and done["text"].startswith("書き出し: ") and "出力履歴" in done["text"]
    [path] = done["paths"]
    assert os.path.dirname(path) == str(out) and done["folders"] == [str(out)]
    rows = list(csv.reader(io.StringIO(open(path, encoding="cp932").read())))
    assert rows[0] == ["ID", "名称", "日"] and [r[1] for r in rows[1:]] == ["呉"]
    history = [r["attributes"] for r in fake.layers[HISTORY].rows]
    assert {(h["REQ_ID"], h["RESULT"], h["SYSTEM"]) for h in history} >= {("R-2", "採用", "SYS-A")}
    assert LEDGER in done["wrote"] and HISTORY in done["wrote"]
    assert env.changes[-1][0] == "plan_files" and "R-2" in env.changes[-1][1]
    # The folder written opens (MIKAGE's command); no other folder.
    assert call(inputs, "/open", {"session": "p1", "folder": str(out)})["message"] == "フォルダを表示"
    assert env.commands[-1] == ("open_folder", {"path": str(out)})
    with pytest.raises(InputError, match="書き出したフォルダだけ"):
        call(inputs, "/open", {"session": "p1", "folder": "/etc"})

    # Again for A: the day's earlier rows (呉 taken, 横須賀 held back) are replaced (or kept) as the dock asks.
    ready = call(inputs, "/prepare", {"session": "p1"})
    assert ready["earlier"] == 2 and "出力履歴（未判定）がすでに 2 件" in ready["earlierLine"] and "上書きするファイル 1 件" in ready["lines"]


def test_without_a_calculation_or_a_folder(world, tmp_path):
    inputs, env, _, _ = world
    with pytest.raises(InputError, match="計算の結果なし"):
        call(inputs, "/change", {"session": "nope", "op": "reset"})
    with pytest.raises(InputError, match="日付でない"):
        call(inputs, "/run", {"session": "p2", "day": "あした"})
    env.out = ""
    today = jst_day(time.time() * 1000).isoformat()
    call(inputs, "/run", {"session": "p2", "day": today})
    with pytest.raises(InputError, match="出力先のフォルダを指定"):
        call(inputs, "/prepare", {"session": "p2"})
    with pytest.raises(InputError, match="操作が不明"):
        call(inputs, "/change", {"session": "p2", "op": "drop"})


def test_another_system_written_meanwhile_stops_the_writing(world):
    inputs, env, fake, _ = world
    today = jst_day(time.time() * 1000).isoformat()
    call(inputs, "/run", {"session": "a", "day": today, "system": "SYS-A"})
    call(inputs, "/run", {"session": "b", "day": today, "system": "SYS-B"})
    ready = call(inputs, "/prepare", {"session": "b"})
    call(inputs, "/write", {"session": "b", "token": ready["token"]})
    stopped = call(inputs, "/prepare", {"session": "a"})
    assert stopped["ok"] is False and "B の出力履歴が変わったため書き出しを取りやめ" in stopped["text"]
