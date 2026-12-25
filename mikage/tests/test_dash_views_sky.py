"""
ダッシュボードの表示「天空図」(core/dash_views/sky.py, A3, tsudo 2026-12-20 「MIKAGE に計算させる」): the window of a
見通しの対象 made as the 見通し dock makes it (the buildings and the opening read around its point) and the passes of
the imaging plan over it, each in the window or not as the window sees its line of sight; against the Esri stand-in.
"""
from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer

import pytest

from mikage.core.analysis_server import _ask_directly
from mikage.core.config import load_jsonc
from mikage.core.dash_views import PARTS, Views, sky
from mikage.core.dash_views.plain import PlainViewEnv
from mikage.core.plan.api import load_buildings, load_openings, load_targets, opening_rect, sees, window_of, window_profile
from mikage.core.training import sample
from mikage.core.training import server as mock_esri


@pytest.fixture
def mock(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "tester")
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path),
                                                                          quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    with open(path, encoding="utf-8") as f:
        config = load_jsonc(f.read())
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield config
    httpd.shutdown()
    httpd.server_close()


def ok(views, body):
    status, answer = views.handle("POST", "/sky/sky", {}, body)
    assert status == 200, answer
    return answer


def test_the_part_is_listed_and_offered_with_the_sight_targets(mock):
    assert "sky" in PARTS
    v = Views(PlainViewEnv(lambda: {"config": mock}, _ask_directly))
    assert v.state()["parts"]["sky"] == {"label": "天空図", "ok": True, "why": "", "days": sky.DAYS, "maxDays": sky.MAX_DAYS, "capped": True}
    # Without 見通し's targets in the settings file: not offered, why told
    bare = {k: v for k, v in mock.items() if k != "sight"}
    part = Views(PlainViewEnv(lambda: {"config": bare}, _ask_directly)).state()["parts"]["sky"]
    assert part["ok"] is False and "sight.targets" in part["why"]


def test_the_window_and_the_passes_are_the_sight_docks(mock):
    env = PlainViewEnv(lambda: {"config": mock}, _ask_directly)
    v = Views(env, now=lambda: 1797724800000)
    settings = env.config().sight
    target = load_targets(env.client(), settings)[0]
    a = ok(v, {"target": target.id, "days": 14})
    assert a["target"]["id"] == target.id and a["target"]["name"] == target.name and a["target"]["height"] == target.height
    assert a["target"]["opening"].startswith("倉庫の東の軒下") and a["target"]["closed"] is False
    assert a["start"] == 1797724800000 and a["end"] == a["start"] + 14 * 86400000
    # The window: from the buildings read around the point, through the target's opening (as the dock makes it)
    at = (target.lon, target.lat)
    got = load_buildings(env.client(), settings, at)
    opening = next(o for o in load_openings(env.client(), settings, at) if o.id == target.opening)
    window = window_of(list(got.buildings), target.height, opening_rect(opening, at), got.text)
    assert a["window"]["made"] == "buildings" and a["window"]["text"] == window.text()
    assert a["window"]["rows"] == [[round(x, 2), round(lo, 2), round(hi, 2)] for x, lo, hi in window_profile(window)]
    # The passes: by time, each in the window as the window sees its line of sight
    passes = a["passes"]
    assert passes and [p["time"] for p in passes] == sorted(p["time"] for p in passes)
    def sure(az, el):
        """What the window says of a direction, None on a cell's edge (the answer's angles are rounded to 0.01°)."""
        seen = {sees(window, az + da, el + de) for da in (-0.01, 0, 0.01) for de in (-0.01, 0, 0.01)}
        return seen.pop() if len(seen) == 1 else None

    for p in passes:
        assert sure(p["azimuth"], p["elevation"]) in (p["inside"], None)
        assert p["satellite"].startswith(p["name"]) and (p["mode"] == "" or p["satellite"].endswith(f"（{p['mode']}）"))
    assert a["satellites"] == 4 and a["problems"] == []
    # Asked again (another period): the window kept, not read again
    calls = []
    real = sky.load_buildings
    sky.load_buildings = lambda *x, **k: calls.append(1) or real(*x, **k)
    try:
        again = ok(v, {"target": target.id, "days": 3})
        assert calls == []
        # 計算し直す (fresh): the buildings read again, the same window
        fresh = ok(v, {"target": target.id, "days": 3, "fresh": True})
        assert calls == [1]
    finally:
        sky.load_buildings = real
    assert again["window"] == a["window"] == fresh["window"] and again["end"] - again["start"] == 3 * 86400000


def test_the_satellites_by_kind_or_name(mock):
    env = PlainViewEnv(lambda: {"config": mock}, _ask_directly)
    v = Views(env, now=lambda: 1797724800000)
    target = load_targets(env.client(), env.config().sight)[0]
    sar = ok(v, {"target": target.id, "days": 14, "kinds": ["SAR"]})
    assert sar["passes"] and all(p["sar"] for p in sar["passes"]) and sar["satellites"] == 2
    # By another name (an alias of OPT-X1)
    one = ok(v, {"target": target.id, "days": 14, "satellites": ["OX1"]})
    assert one["passes"] and {p["name"] for p in one["passes"]} == {"OPT-X1"} and one["satellites"] == 1
    none = ok(v, {"target": target.id, "satellites": ["NO-SUCH"]})
    assert none["passes"] == [] and none["satellites"] == 0


def test_what_cannot_be_asked(mock):
    v = Views(PlainViewEnv(lambda: {"config": mock}, _ask_directly))
    for body, said in (({}, "見通しの対象を選ぶ"), ({"target": "NO-SUCH"}, "見通しの対象「NO-SUCH」なし"),
                       ({"target": "x", "days": 15}, "期間は 1〜14 日"), ({"target": "x", "days": 0}, "期間は 1〜14 日")):
        status, answer = v.handle("POST", "/sky/sky", {}, body)
        assert status == 400 and answer["error"]["message"] == said
