"""
統合データ分析のページが ArcGIS を直接読む (core/analysis_direct.py, core/analysis_server.py
`mikage/token`): how the page is told to read each layer of the settings (directly with
a token of its own, or through MIKAGE and why), and that only the settings' layers get one.
"""
from __future__ import annotations

import json

import pytest

from mikage.core import analysis_direct, sign_in, time_zone
from mikage.core.analysis_direct import direct_on, layer_of, route_of
from mikage.core.analysis_server import AnalysisServer
from mikage.core.sign_in import PortalTokens, sign_in_rules_of
from mikage.tests.test_analysis_server import request

PORTAL = "https://gis.example.co.jp/portal"
IWA = "https://gis.example.co.jp/server/rest/services/MIKAGE/FeatureServer/3"
OPEN = "https://open.example.org/arcgis/rest/services/A/FeatureServer/0"
SAML = "https://map.example.com/server/rest/services/B/FeatureServer/1"
OTHER = "https://other.example.net/arcgis/rest/services/C/FeatureServer/2"
PAGE = "http://127.0.0.1:47632/"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def signed():
    """signIn with an iwa portal, a saml one and a none entry; tokens counted."""
    clock, asked = Clock(), []

    def ask(url, form):
        asked.append((url, dict(form)))
        return json.dumps({"token": f"page{len(asked)}", "expires": clock.now + 60 * 60_000}).encode()

    problems: list[str] = []
    sign_in.set_rules(sign_in_rules_of([
        {"method": "iwa", "portal": PORTAL},
        {"method": "saml", "portal": "https://map.example.com/portal", "clientId": "AbC"},
        {"method": "none", "domains": ["open.example.org"]},
    ], problems))
    assert problems == []
    sign_in.set_tokens(PortalTokens(ask, clock))
    yield clock, asked
    sign_in.set_rules([])
    sign_in.set_tokens(None)


def test_an_iwa_layer_is_read_directly_with_a_token_of_the_pages_own(signed):
    clock, asked = signed
    assert route_of(IWA + "/query", PAGE) == {"direct": True, "token": "page1", "expires": clock.now + 60 * 60_000}
    assert asked[0][1]["referer"] == PAGE and asked[0][1]["client"] == "referer"
    # Another layer of the portal's servers: the same token, not asked again.
    assert route_of(IWA.replace("/3", "/5"), PAGE)["token"] == "page1" and len(asked) == 1
    # Refused by a server: a new one.
    clock.now += 60_000
    assert route_of(IWA, PAGE, renew=True)["token"] == "page2"


def test_layers_without_sign_in_are_read_directly_without_a_token(signed):
    assert route_of(OPEN, PAGE) == {"direct": True, "token": "", "expires": 0}
    assert route_of(OTHER, PAGE) == {"direct": True, "token": "", "expires": 0}


def test_what_stays_with_mikage_says_why(signed):
    assert route_of(SAML, PAGE) == {"direct": False, "why": analysis_direct.SAML}
    assert route_of(OTHER, PAGE, authcfg=lambda url: "abc1234" if "other.example.net" in url else None) == \
        {"direct": False, "why": analysis_direct.OWN}
    assert route_of(IWA, PAGE, on=False) == {"direct": False, "why": analysis_direct.OFF}
    assert route_of(IWA, PAGE, down=lambda url: url == IWA) == {"direct": False, "why": analysis_direct.DOWN}
    # The portal's own pages are asked with the Windows logon (not a layer, but say so all the same).
    assert route_of(PORTAL + "/sharing/rest/content/items/x", PAGE) == {"direct": False, "why": analysis_direct.PORTAL}
    time_zone.set_rules([time_zone.source_rule(OPEN, time_zone.parse_time_zone("Asia/Tokyo"))])
    try:
        assert route_of(OPEN + "/query", PAGE) == {"direct": False, "why": analysis_direct.ZONE}
        assert route_of(OTHER, PAGE)["direct"] is True
    finally:
        time_zone.set_rules([])


def test_without_windows_sign_in_or_a_token_the_page_reads_through_mikage(signed):
    sign_in.set_tokens(PortalTokens(lambda url, form: b'{"error": {"code": 400, "message": "Unable to generate token."}}'))
    found = route_of(IWA, PAGE)
    assert found["direct"] is False and found["why"].startswith("トークンの発行に失敗")
    sign_in.set_tokens(None)
    assert route_of(IWA, PAGE) == {"direct": False, "why": analysis_direct.NO_WINDOWS}


def test_layer_of_and_the_settings_switch():
    assert layer_of(IWA + "/query?where=1") == IWA
    assert layer_of(IWA + "/") == IWA
    assert direct_on({}) and direct_on(None) and direct_on({"analysisDirect": True})
    assert not direct_on({"analysisDirect": False})


CONFIG = {"observationStores": [{"url": IWA}], "namedAreas": {"url": OPEN}}


@pytest.fixture
def server():
    routes = []

    def route(url, renew, referer):
        routes.append((url, renew, referer))
        return {"direct": True, "token": "t", "expires": 5}

    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "c.json", "config": CONFIG, "problem": "", "direct": True},
                       lambda url, params: {}, route=route)
    s.routes = routes
    yield s
    s.stop()


def token(s, body, **kw):
    status, _h, raw = request(s, "POST", f"/{s.token}/mikage/token", body, **kw)
    return status, json.loads(raw)


def test_the_page_is_told_how_to_read_the_settings_layers_only(server):
    assert token(server, {"url": IWA + "/query"}) == (200, {"direct": True, "token": "t", "expires": 5})
    assert server.routes == [(IWA + "/query", False, f"http://127.0.0.1:{server.port}/")]
    assert token(server, {"url": OPEN, "renew": True})[0] == 200 and server.routes[-1][1] is True
    # Not a layer of the settings, an edit, another page, no word: nothing.
    assert token(server, {"url": OTHER})[0] == 403
    assert token(server, {"url": IWA + "/applyEdits"})[0] == 403
    assert token(server, {"url": IWA}, headers={"Origin": "http://evil.example"})[0] == 403
    assert request(server, "POST", "/x/mikage/token", {"url": IWA})[0] == 404
    assert token(server, {"renew": True})[0] == 400
    assert len(server.routes) == 2



def test_the_settings_background_maps_get_a_route_too():
    """背景地図も直接（2026-12-19、2 段目）: base: true は設定ファイルの baseMaps の地図だけ（表の URL・ほかの地図は断る）。"""
    routes = []

    def route(url, renew, referer):
        routes.append(url)
        return {"direct": True, "token": "t", "expires": 5}

    tiles = "https://maps.example.jp/arcgis/rest/services/Base/VectorTileServer"
    config = {**CONFIG, "baseMaps": [{"id": "in", "label": "社内", "url": tiles}]}
    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": config, "problem": ""}, lambda url, params: {}, route=route)
    try:
        assert token(s, {"url": tiles, "base": True}) == (200, {"direct": True, "token": "t", "expires": 5})
        assert token(s, {"url": tiles + "/resources/styles/root.json", "base": True})[0] == 200
        assert routes == [tiles, tiles + "/resources/styles/root.json"]
        # 表の URL は base では聞けず、地図の URL は base なしでは聞けない。ほかの地図も断る
        assert token(s, {"url": IWA, "base": True})[0] == 403
        assert token(s, {"url": tiles})[0] == 403
        assert token(s, {"url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png", "base": True})[0] == 403
        assert len(routes) == 2
    finally:
        s.stop()
    # baseMaps を書いていなければ決まった一覧（地理院など）
    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": CONFIG, "problem": ""}, lambda url, params: {}, route=route)
    try:
        assert token(s, {"url": "https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png", "base": True})[0] == 200
    finally:
        s.stop()

def test_a_route_that_fails_sends_the_page_through_mikage():
    def route(url, renew, referer):
        raise RuntimeError("壊れた")

    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": CONFIG, "problem": ""}, lambda url, params: {}, route=route)
    try:
        assert token(s, {"url": IWA}) == (200, {"direct": False, "why": "壊れた"})
    finally:
        s.stop()
    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": CONFIG, "problem": ""}, lambda url, params: {})
    try:
        status, value = token(s, {"url": IWA})
        assert status == 200 and value["direct"] is False
    finally:
        s.stop()
