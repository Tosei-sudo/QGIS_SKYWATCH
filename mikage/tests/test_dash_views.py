"""
ダッシュボードの表示の窓口 (core/dash_views, tsudo 2026-12-20 「MIKAGE本体にある表示はすべてできるようにしたい」):
the parts' addresses (state, routes, why a part cannot be used), a picture answered as its bytes and never
kept by the browser, what QGIS has now asked through the env, and the addresses on the page's server
(only from the page itself, read only). The parts themselves have their own tests.
"""
from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest

from mikage.core.analysis_server import AnalysisServer, _ask_directly
from mikage.core.dash_views import PARTS, Picture, ViewError, Views
from mikage.core.dash_views.common import Ask
from mikage.core.dash_views.plain import NO_QGIS, PlainViewEnv
from mikage.tests.test_analysis_server import CONFIG, request

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16


def _hello(ask: Ask, body) -> dict:
    return {"name": ask.arg("name"), "now": ask.now, "body": body, "open": ask.qgis("open", {"what": "image"})}


def _picture(ask: Ask, body) -> Picture:
    if ask.arg("size") == "huge":
        raise ViewError("大きすぎる")
    return Picture(PNG)


def _counted(ask: Ask, body) -> dict:
    ask.kept["n"] = ask.kept.get("n", 0) + 1
    return {"n": ask.kept["n"]}


HELLO = SimpleNamespace(LABEL="あいさつ", state=lambda ask: {"sizes": [1, 2]},
                        ROUTES={("GET", "/hello"): _hello, ("POST", "/hello"): _hello, ("GET", "/tile.png"): _picture,
                                ("GET", "/count"): _counted})


def _broken(ask):
    raise ViewError("設定ファイルに forecast なし")


BROKEN = SimpleNamespace(LABEL="壊れた部品", state=_broken, ROUTES={})


def env_of(config=CONFIG, looks=None, roles=None):
    return PlainViewEnv(lambda: {"config": config}, _ask_directly, lambda url: b"file of " + url.encode(), roles, looks)


def views_of(env=None, parts=None):
    return Views(env or env_of(looks={"open": lambda value: {"asked": value, "image": "IMG-1"}}), now=lambda: 1234,
                 parts={"hello": HELLO, "broken": BROKEN} if parts is None else parts)


def test_the_page_learns_the_parts_and_why_one_cannot_be_used():
    status, value = views_of().handle("GET", "/state", {}, None)
    assert status == 200 and value["problem"] == ""
    assert value["parts"]["hello"] == {"label": "あいさつ", "ok": True, "why": "", "sizes": [1, 2]}
    assert value["parts"]["broken"] == {"label": "壊れた部品", "ok": False, "why": "設定ファイルに forecast なし"}
    # Without a settings file: nothing can be shown, why told (and every route says it)
    views = views_of(PlainViewEnv(lambda: {"config": None}, _ask_directly), {"hello": HELLO})
    status, value = views.handle("GET", "/state", {}, None)
    assert value["problem"] == "設定ファイルなし" and value["parts"]["hello"]["ok"] is False
    assert views.handle("GET", "/hello/hello", {}, None) == (400, {"error": {"code": 400, "message": "設定ファイルなし"}})


def test_a_route_reads_the_query_the_body_and_what_qgis_has_now():
    views = views_of()
    status, value = views.handle("GET", "/hello/hello", {"name": ["衛星 1"]}, None)
    assert status == 200 and value == {"name": "衛星 1", "now": 1234, "body": None, "open": {"asked": {"what": "image"}, "image": "IMG-1"}}
    status, value = views.handle("POST", "/hello/hello", {}, {"ids": [1, 2]})
    assert status == 200 and value["body"] == {"ids": [1, 2]} and value["name"] == ""
    # What the parts keep lasts between requests
    assert [views.handle("GET", "/hello/count", {}, None)[1]["n"] for _ in range(3)] == [1, 2, 3]


def test_unknown_addresses_and_what_the_person_can_put_right():
    views = views_of()
    assert views.handle("GET", "/nothing/hello", {}, None)[0] == 404
    assert views.handle("GET", "/hello/nothing", {}, None)[0] == 404
    assert views.handle("DELETE", "/hello/hello", {}, None)[0] == 404
    assert views.handle("GET", "/hello/tile.png", {"size": ["huge"]}, None) == (400, {"error": {"code": 400, "message": "大きすぎる"}})
    # A part asking what only QGIS has, without QGIS
    status, value = views_of(env_of(looks={})).handle("GET", "/hello/hello", {}, None)
    assert status == 400 and value["error"]["message"] == NO_QGIS


def test_the_plain_env_fetches_reads_settings_and_roles():
    env = env_of(roles=["OBSERVER"])
    assert env.ready() is None and env.config() is not None and env.fetch("https://x.example/a.grb2") == b"file of https://x.example/a.grb2"
    ask = Ask(env, 0, {"n": ["1", "2"], "s": "plain"})
    assert ask.arg("n") == "1" and ask.arg("s") == "plain" and ask.arg("none") == ""
    with pytest.raises(ViewError, match="担当"):
        ask.need("撮像計画ファイル出力", "撮像計画")
    with pytest.raises(ViewError, match="ファイルを取得しない"):
        PlainViewEnv(lambda: {"config": CONFIG}, _ask_directly).fetch("https://x.example/")
    assert env_of(looks={"open": {"image": "A"}}).qgis("open", {}) == {"image": "A"}


def test_every_part_listed_is_a_module_with_its_label_state_and_routes():
    assert len(set(PARTS)) == len(PARTS)
    for name in PARTS:
        module = importlib.import_module(f"mikage.core.dash_views.{name}")
        assert isinstance(module.LABEL, str) and module.LABEL, name
        assert callable(module.state), name
        assert all(method in ("GET", "POST") and path.startswith("/") and callable(fn) for (method, path), fn in module.ROUTES.items()), name


@pytest.fixture
def server():
    views = views_of()
    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "c.json", "config": CONFIG, "problem": ""}, lambda url, params: {},
                       views=views)
    yield s
    s.stop()


def test_on_the_pages_server_json_and_pictures_never_kept(server):
    s = server
    status, headers, body = request(s, "GET", f"/{s.token}/mikage/view/state")
    assert status == 200 and json.loads(body)["parts"]["hello"]["ok"]
    status, headers, body = request(s, "GET", f"/{s.token}/mikage/view/hello/hello?name=%E8%A1%9B%E6%98%9F")
    assert status == 200 and json.loads(body)["name"] == "衛星"
    status, headers, body = request(s, "GET", f"/{s.token}/mikage/view/hello/tile.png")
    assert status == 200 and body == PNG and headers["Content-Type"] == "image/png" and headers["Cache-Control"] == "no-store"
    status, headers, body = request(s, "GET", f"/{s.token}/mikage/view/hello/tile.png?size=huge")
    assert status == 400 and json.loads(body)["error"]["message"] == "大きすぎる"
    # A POST only from the page itself; the word in the address always
    origin = {"Origin": f"http://127.0.0.1:{s.port}"}
    assert request(s, "POST", f"/{s.token}/mikage/view/hello/hello", {"ids": [1]}, {"Origin": "http://evil.example"})[0] == 403
    assert request(s, "POST", "/mikage/view/hello/hello", {"ids": [1]}, origin)[0] == 404
    status, _h, body = request(s, "POST", f"/{s.token}/mikage/view/hello/hello", {"ids": [1]}, origin)
    assert status == 200 and json.loads(body)["body"] == {"ids": [1]}


def test_a_server_without_the_window_says_why():
    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "c.json", "config": CONFIG, "problem": ""}, lambda url, params: {})
    try:
        status, _h, body = request(s, "GET", f"/{s.token}/mikage/view/state")
        assert status == 404 and "表示の部品を出さない" in json.loads(body)["error"]["message"]
    finally:
        s.stop()
