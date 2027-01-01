"""
「統合データ分析（ブラウザ）」's web server (core/analysis_server.py): this PC
only, the word in the address, read only (a layer's information and its
query, of the settings file's layers), errors as the page reads them; and the
bundled page (web/analysis/) is all in the plugin, with its licenses, its parts given to it only; the
background maps of the settings (and only those) through MIKAGE.
"""
from __future__ import annotations

import http.client
import importlib.util
import http.server
import json
import os
import re

import pytest

import gzip
from urllib.error import HTTPError
from urllib.parse import quote

from mikage.core.analysis_server import (
    BASE_ONLY, AnalysisServer, PageFolder, _fetch_directly, base_map_roots, clean_url, error_value, kind_of, layer_urls, map_data_url, refusal, style_addresses,
    web_map_hosts, web_map_layers, not_there,
)
from mikage.core.esri import EsriError, UnreachableError

LAYER = "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/3"
CONFIG = {
    "observationStores": [{"url": LAYER + "?token=x", "fields": {"objectId": "OBJECT_ID"}}],
    "namedAreas": {"url": "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/7/"},
    "baseMaps": [{"url": "https://tiles.example.jp/{z}/{x}/{y}.png"}],
    "label": "not a URL",
}
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
ROOT = os.path.dirname(os.path.dirname(WEB))


@pytest.fixture
def server():
    asked = []

    def ask(url, params):
        asked.append((url, params))
        if params.get("where") == "boom":
            raise EsriError(code="E104", detail="gis.example.jp/…/query：400 Unable to complete operation.")
        if params.get("where") == "down":
            raise UnreachableError(detail="gis.example.jp：接続不可")
        return {"features": [{"attributes": {"OBJECTID": 1}}], "asked": url}

    s = AnalysisServer(lambda: b"<!doctype html><title>t</title>", lambda: {"name": "config.json", "config": CONFIG, "problem": ""}, ask)
    s.asked = asked
    yield s
    s.stop()


def request(s, method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    # As the page asks (the browser says so itself).
    h = {"Host": host or f"127.0.0.1:{s.port}", "Sec-Fetch-Site": "same-origin", **(headers or {})}
    h = {k: v for k, v in h.items() if v is not None}
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    if data is not None:
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.status, dict(r.getheaders()), r.read()
    c.close()
    return out


def esri(s, url, params=None, **kw):
    status, _h, body = request(s, "POST", "/mikage/esri", {"url": url, "params": params or {}}, **kw)
    return status, json.loads(body)


def test_the_page_is_always_at_the_same_address(server):
    assert server.url == f"http://127.0.0.1:{server.port}/"
    # A bookmark, an address typed, a link: the page.
    for site in ("none", "cross-site", "same-origin", None):
        status, headers, body = request(server, "GET", "/", headers={"Sec-Fetch-Site": site, "Sec-Fetch-Dest": "document"})
        assert status == 200 and body.startswith(b"<!doctype html>")
    assert headers["Content-Type"].startswith("text/html") and headers["Referrer-Policy"] == "no-referrer"
    assert headers["Cache-Control"] == "no-store" and headers["Content-Security-Policy"] == "frame-ancestors 'none'"
    status, _h, body = request(server, "GET", "/mikage/config")
    assert status == 200 and json.loads(body)["config"] == CONFIG and json.loads(body)["server"] == server.id
    # An address of the days of the word: nothing there.
    assert request(server, "GET", "/Zm9vYmFyYmF6cXV4/")[0] == 404


@pytest.mark.parametrize("site", ["cross-site", "same-site", "none", None])
@pytest.mark.parametrize("method, path", [
    ("GET", "/mikage/config"), ("GET", "/mikage/alive"), ("GET", "/mikage/feed/state"), ("GET", "/mikage/dashboards/list"), ("GET", "/mikage/view/state"),
    ("GET", "/mikage/history/list"), ("POST", "/mikage/history/add"),
    ("GET", "/mikage/base?u=x"), ("HEAD", "/mikage/config"), ("POST", "/mikage/esri"), ("POST", "/mikage/token"), ("POST", "/mikage/input/work/done"),
])
def test_only_the_page_itself_is_answered(server, site, method, path):
    """Another site's page (cross-site), another port of this PC (same-site), an address typed (none), or no browser of ours."""
    status, _h, body = request(server, method, path, {"url": LAYER, "params": {}} if method == "POST" else None, {"Sec-Fetch-Site": site})
    assert status == 403 and not server.asked
    assert method == "HEAD" or "統合データ分析のページ" in json.loads(body)["error"]["message"]


def test_the_page_sees_which_start_of_the_server_it_talks_to():
    page = b'<!doctype html><meta name="mikage-analysis-version" content="0.1.0 (abc1234)">'
    first = AnalysisServer(lambda: page, lambda: {}, lambda u, p: {})
    port = first.port
    # (A connection the browser keeps open.)
    kept = http.client.HTTPConnection("127.0.0.1", port, timeout=10)

    def ask():
        kept.request("GET", "/mikage/alive", headers={"Sec-Fetch-Site": "same-origin"})
        return json.loads(kept.getresponse().read())

    try:
        assert ask() == {"server": first.id, "page": "0.1.0 (abc1234)"}
    finally:
        first.stop()
    # Stopped: the connection kept open is ended too (a page would go on with a MIKAGE that was unloaded).
    with pytest.raises((ConnectionError, http.client.HTTPException)):
        ask()
    kept.close()
    # QGIS again: at once at the same address, and the page sees it is another start.
    again = AnalysisServer(lambda: page, lambda: {}, lambda u, p: {}, port=port)
    try:
        assert again.port == port and again.url == f"http://127.0.0.1:{port}/" and ask()["server"] == again.id != first.id
    finally:
        kept.close()
        again.stop()


def test_only_this_pc_by_its_own_address(server):
    # A name that points here (another site's page in the browser) is refused, and so is another site's POST.
    assert request(server, "GET", "/", host=f"evil.example:{server.port}")[0] == 403
    assert request(server, "GET", "/mikage/config", host=f"evil.example:{server.port}")[0] == 403
    # localhost: moved to the page's own address, for the browser itself only.
    status, headers, _b = request(server, "GET", "/", host=f"localhost:{server.port}", headers={"Sec-Fetch-Dest": "document"})
    assert status == 302 and headers["Location"] == server.url
    assert request(server, "GET", "/", host=f"localhost:{server.port}", headers={"Sec-Fetch-Dest": "iframe"})[0] == 403
    assert request(server, "GET", "/mikage/config", host=f"localhost:{server.port}")[0] == 403
    status, value = esri(server, LAYER, headers={"Origin": "https://evil.example"})
    assert status == 403 and not server.asked
    status, value = esri(server, LAYER, headers={"Origin": f"http://127.0.0.1:{server.port}"})
    assert status == 200


def test_reads_the_layers_of_the_settings_file_through_mikage(server):
    status, value = esri(server, LAYER, {"f": "json", "token": "t"})
    assert status == 200 and value["asked"] == LAYER
    status, value = esri(server, LAYER.lower() + "/query/", {"where": "1=1", "outFields": "*", "resultRecordCount": 5,
                                                              "geometry": {"x": 1, "y": 2}})
    assert status == 200 and value["features"]
    # f and token are MIKAGE's own; values that are not text are sent as JSON; the URL cleaned.
    assert server.asked[0] == (LAYER, {})
    assert server.asked[1] == (LAYER.lower() + "/query", {"where": "1=1", "outFields": "*", "resultRecordCount": "5",
                                                          "geometry": '{"x": 1, "y": 2}'})
    # The layer written with a slash and a token in the settings file counts too.
    assert esri(server, "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/7/query", {"where": "1=1"})[0] == 200


@pytest.mark.parametrize("url", [
    LAYER + "/applyEdits", LAYER + "/addFeatures", LAYER + "/deleteFeatures", LAYER + "/updateFeatures", LAYER + "/calculate",
    LAYER + "/append", LAYER + "/query/../applyEdits", "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/applyEdits",
    "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer", "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/9/query",
    "https://gis.example.jp/portal/sharing/rest/generateToken", "https://tiles.example.jp/1/2/3.png", "file:///etc/passwd",
    "http://127.0.0.1:1/x",
])
def test_writes_and_other_addresses_are_refused(server, url):
    status, value = esri(server, url, {"features": "[]"})
    assert status == 403 and value["error"]["code"] == 403 and value["error"]["message"]
    assert not server.asked


def test_failures_go_back_to_the_page_with_the_servers_code(server):
    status, value = esri(server, LAYER + "/query", {"where": "boom"})
    assert status == 200 and value["error"]["code"] == 400
    assert "E104" in value["error"]["message"] and "Unable to complete" in value["error"]["message"]
    status, value = esri(server, LAYER + "/query", {"where": "down"})
    assert value["error"]["code"] == 0 and "E101" in value["error"]["message"]
    # Sign-in refused (E203 with the server's 499): the page stops reading that server.
    assert error_value(EsriError(code="E203", detail="x：499 Token Required"))["error"]["code"] == 499


def test_what_fails_after_a_part_answered_is_told_too(server, monkeypatch):
    """Never a connection closed without a word: the page would read it as 「MIKAGE に接続不可」 (2027-01-01)."""
    import types

    told = []
    monkeypatch.setattr("mikage.core.page_audit.broke", lambda path, error, seconds=None: told.append((path, str(error))))
    # A part's answer JSON has no word for, and the settings that cannot be read.
    server.views = types.SimpleNamespace(handle=lambda *_a: (200, {"n": object()}))
    status, _h, body = request(server, "GET", "/mikage/view/image_view/open")
    assert status == 500 and "JSON" in json.loads(body)["error"]["message"]

    def settings():
        raise ValueError("設定ファイルは読み込み不可")

    server.settings = settings
    status, _h, body = request(server, "GET", "/mikage/config")
    assert status == 500 and json.loads(body)["error"]["message"] == "設定ファイルは読み込み不可"
    assert [path for path, _e in told] == ["/mikage/view/image_view/open", "/mikage/config"]
    # The next request is answered as always.
    assert request(server, "GET", "/mikage/alive")[0] == 200


def test_requests_it_cannot_read(server):
    assert request(server, "POST", "/mikage/esri", b"not json")[0] == 400
    assert request(server, "POST", "/mikage/esri", {"params": {}})[0] == 400
    assert request(server, "POST", "/mikage/other", {"url": LAYER})[0] == 404
    assert request(server, "POST", "/mikage/esri", b"x" * 10, {"Content-Length": str(64 * 1024 * 1024)})[0] == 413
    # (A file attached to a ticket is larger than the rest: its own address, read up to 14 MB; there is no チケット管理 here.)
    big = b'{"data": "' + b"x" * (5 * 1024 * 1024) + b'"}'
    assert request(server, "POST", "/mikage/input/tickets/save", b"x" * 10, {"Content-Length": str(len(big))})[0] == 413
    assert request(server, "POST", "/mikage/input/tickets/attach", big)[0] == 404
    assert request(server, "PUT", "/mikage/esri", {"url": LAYER})[0] == 501
    assert not server.asked


def test_the_settings_files_layers():
    assert layer_urls(CONFIG) == {LAYER.lower(), "https://gis.example.jp/arcgis/rest/services/mikage/featureserver/7"}
    assert clean_url(" https://a/b/FeatureServer/1/?token=x#y ") == "https://a/b/FeatureServer/1"
    layers = layer_urls(CONFIG)
    assert refusal(LAYER, layers) is None and refusal(LAYER + "/query", layers) is None
    assert "設定ファイルにない" in refusal("https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/9", layers)


VIEWS = "https://gis.example.jp/arcgis/rest/services/MIKAGE_DASHBOARD/FeatureServer"


def test_analysis_tables_services_and_layers():
    """analysisTables (database views' services): a service's information and its layers' information and query, nothing else."""
    layers = layer_urls({**CONFIG, "analysisTables": [VIEWS + "/", {"url": "https://gis.example.jp/arcgis/rest/services/X/MapServer/4", "name": "VW_X"}]})
    assert VIEWS.lower() in layers and "https://gis.example.jp/arcgis/rest/services/x/mapserver/4" in layers
    for ok in (VIEWS, VIEWS + "/3", VIEWS + "/12/query", VIEWS.lower() + "/0/query?f=json", "https://gis.example.jp/arcgis/rest/services/X/MapServer/4/query"):
        assert refusal(ok, layers) is None, ok
    for no in (VIEWS + "/query", VIEWS + "/3/applyEdits", VIEWS + "/applyEdits", VIEWS + "/3/4", VIEWS + "/3/queryRelatedRecords",
               "https://gis.example.jp/arcgis/rest/services/X/MapServer", "https://gis.example.jp/arcgis/rest/services/X/MapServer/5",
               "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer"):
        assert refusal(no, layers), no
    # A service written elsewhere in the file (not analysisTables) is not opened up.
    assert "https://gis.example.jp/arcgis/rest/services/mikage_dashboard/featureserver" not in layer_urls({"layers": [{"type": "esri", "url": VIEWS, "layer": "0"}]})


def test_analysis_tables_in_the_settings_file():
    from mikage.core.config import parse_config

    config, problems = parse_config({"analysisTables": [VIEWS, {"url": VIEWS + "/2?f=json", "name": "VW_Y", "label": "Y", "where": "A = 1"}]})
    assert problems == []
    assert [(t.url, t.service, t.name, t.label, t.where) for t in config.analysis_tables] == [
        (VIEWS, True, "", "", ""), (VIEWS + "/2", False, "VW_Y", "Y", "A = 1")]
    config, problems = parse_config({"analysisTables": [3, VIEWS + "/query", {"url": VIEWS, "name": "A"}, {"url": VIEWS + "/1", "name": "1A"}]})
    assert [t.url for t in config.analysis_tables] == [VIEWS, VIEWS + "/1"]
    assert len(problems) == 4 and "analysisTables[0]" in problems[0] and "レイヤーの URL のときのみ" in problems[2]
    assert parse_config({"analysisTables": VIEWS})[0].analysis_tables[0].service


PORTAL = "https://gis.example.jp/portal"
MAP_ID = "0123456789abcdef0123456789abcdef"
MAP_ITEM = f"{PORTAL}/sharing/rest/content/items/{MAP_ID}"
HARBOR = "https://hosted.example.jp/server/rest/services/Hosted/Harbor/FeatureServer"
MAP_DATA = {
    "operationalLayers": [
        {"title": "港湾施設", "url": HARBOR + "/0?token=x", "layerType": "ArcGISFeatureLayer"},
        {"title": "区域", "layerType": "GroupLayer", "layers": [{"title": "港の区域", "url": HARBOR + "/1/", "layerType": "ArcGISFeatureLayer"}]},
        {"title": "道路", "url": "https://hosted.example.jp/server/rest/services/Roads/MapServer", "layerType": "ArcGISMapServiceLayer"},
        {"title": "陰影", "url": "https://tiles.example.jp/hillshade/{z}/{x}/{y}.png", "layerType": "WebTiledLayer"},
        {"title": "形だけ", "layerType": "ArcGISFeatureLayer", "featureCollection": {"layers": []}},
    ],
    "tables": [{"title": "管理者", "url": HARBOR + "/2"}],
}


def test_web_maps_of_the_settings_portals_and_the_layers_they_name():
    """重ねるレイヤー（2026-12-20）: 設定ファイルのポータル（arcgisPortals・signIn・レイヤーのサーバー）の Web マップのアイテムだけ。"""
    config = {**CONFIG, "arcgisPortals": [{"url": PORTAL + "/", "label": "社内"}, "https://other.example.jp/portal"],
              "signIn": [{"method": "iwa", "portal": "https://sso.example.jp/portal"}]}
    hosts = web_map_hosts(config)
    assert hosts == {"https://gis.example.jp", "https://other.example.jp", "https://sso.example.jp"}
    for ok in (MAP_ITEM, MAP_ITEM + "/data", MAP_ITEM.upper().replace("HTTPS", "https") + "/data?f=json",
               f"https://sso.example.jp/portal/sharing/rest/content/items/{MAP_ID}/data", f"https://gis.example.jp/sharing/rest/content/items/{MAP_ID}"):
        assert refusal(ok, layer_urls(config), hosts) is None, ok
    for no in (f"https://evil.example/portal/sharing/rest/content/items/{MAP_ID}/data", MAP_ITEM + "/update", MAP_ITEM + "/resources",
               MAP_ITEM + "/data/x", f"{PORTAL}/sharing/rest/content/items/abc/data", f"{PORTAL}/sharing/rest/content/users/u/addItem",
               f"{PORTAL}/sharing/rest/generateToken", f"{PORTAL}/sharing/rest/community/self", f"{PORTAL}/sharing/rest/search"):
        assert refusal(no, layer_urls(config), hosts), no
    assert "ポータルにない Web マップ" in refusal(f"https://evil.example/portal/sharing/rest/content/items/{MAP_ID}/data", set(), hosts)
    # The layers (and services) a map names, lower case and clean; not tiles, not feature collections.
    assert web_map_layers(MAP_DATA) == {HARBOR.lower() + "/0", HARBOR.lower() + "/1", HARBOR.lower() + "/2",
                                        "https://hosted.example.jp/server/rest/services/roads/mapserver"}
    assert web_map_layers(None) == set() and web_map_layers({"operationalLayers": "x"}) == set()
    assert map_data_url(MAP_ITEM) == MAP_ITEM + "/data" and map_data_url(MAP_ITEM + "/data/") == MAP_ITEM + "/data"
    assert map_data_url(HARBOR + "/0") is None


@pytest.fixture
def map_server():
    asked = []

    def ask(url, params):
        asked.append(url)
        if url.endswith("/data"):
            return MAP_DATA
        return {"features": [], "asked": url}

    routes = []

    def route(url, renew, referer):
        routes.append(url)
        return {"direct": True, "token": "t", "expires": 5}

    config = {**CONFIG, "arcgisPortals": [{"url": PORTAL}]}
    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": config, "problem": ""}, ask, route=route)
    s.asked, s.routes = asked, routes
    yield s
    s.stop()


def route_of(s, url):
    status, _h, raw = request(s, "POST", "/mikage/token", {"url": url})
    return status, json.loads(raw)


def test_a_web_map_read_directly_lets_its_layers_in(map_server):
    s = map_server
    # Before the map: its layers are no layers of the settings.
    assert route_of(s, HARBOR + "/0")[0] == 403
    # The map's route: MIKAGE reads its JSON once itself (to learn its layers), the page reads it directly.
    assert route_of(s, MAP_ITEM + "/data") == (200, {"direct": True, "token": "t", "expires": 5})
    assert route_of(s, MAP_ITEM + "/data")[0] == 200 and route_of(s, MAP_ITEM)[0] == 200
    assert s.asked == [MAP_ITEM + "/data"]
    for ok in (HARBOR + "/0", HARBOR + "/1/query", HARBOR + "/2", "https://hosted.example.jp/server/rest/services/Roads/MapServer/3/query"):
        assert route_of(s, ok)[0] == 200, ok
    for no in (HARBOR + "/0/applyEdits", HARBOR + "/3", HARBOR, HARBOR + "/applyEdits", "https://hosted.example.jp/server/rest/services/Roads/MapServer/query"):
        assert route_of(s, no)[0] == 403, no
    # Through MIKAGE too (read only).
    assert esri(s, HARBOR + "/1/query", {"where": "1=1"})[0] == 200
    assert esri(s, HARBOR + "/1/applyEdits", {"adds": "[]"})[0] == 403


def test_a_web_map_read_through_mikage_lets_its_layers_in(map_server):
    s = map_server
    status, value = esri(s, MAP_ITEM + "/data")
    assert status == 200 and value == MAP_DATA
    assert esri(s, HARBOR + "/0/query", {"where": "1=1"})[0] == 200
    # Read once: the route asks no more.
    assert route_of(s, MAP_ITEM + "/data")[0] == 200 and s.asked.count(MAP_ITEM + "/data") == 1
    # Another portal's map: nothing.
    status, value = esri(s, f"https://evil.example/portal/sharing/rest/content/items/{MAP_ID}/data")
    assert status == 403


def test_a_web_map_mikage_cannot_read_sends_the_page_through_mikage():
    def ask(url, params):
        raise EsriError(code="E203", detail="gis.example.jp：403 You do not have permissions to access this resource or perform this operation.")

    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": {**CONFIG, "arcgisPortals": [PORTAL]}, "problem": ""}, ask,
                       route=lambda url, renew, referer: {"direct": True, "token": "t", "expires": 5})
    try:
        status, value = route_of(s, MAP_ITEM + "/data")
        assert status == 200 and value["direct"] is False and "Web マップは読み込み不可" in value["why"]
        assert route_of(s, HARBOR + "/0")[0] == 403
    finally:
        s.stop()


def test_a_port_in_use_gives_another_until_it_is_free(monkeypatch):
    """Two QGIS: the second answers on a free port, and on the page's address too once the first is closed."""
    import time

    from mikage.core import analysis_server

    monkeypatch.setattr(analysis_server, "TAKE_OVER_SECONDS", 0.05)
    routes = []

    def route(url, renew, referer):
        routes.append(referer)
        return {"direct": True, "token": "t", "expires": 5}

    first = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {})
    port = first.port
    second = AnalysisServer(lambda: b"", lambda: {"config": CONFIG}, lambda u, p: {}, port=port, route=route)
    try:
        other = second.port
        assert other != port and second.url == f"http://127.0.0.1:{other}/"
        assert json.loads(request(first, "GET", "/mikage/alive")[2])["server"] == first.id
        first.stop()
        end = time.monotonic() + 10
        while second.port != port and time.monotonic() < end:
            time.sleep(0.02)
        assert second.url == f"http://127.0.0.1:{port}/"
        assert json.loads(request(second, "GET", "/mikage/alive")[2])["server"] == second.id
        # A page opened on the other port goes on there, with its own origin (its tokens are bound to it).
        for p in (other, port):
            c = http.client.HTTPConnection("127.0.0.1", p, timeout=10)
            c.request("POST", "/mikage/token", body=json.dumps({"url": LAYER}),
                      headers={"Sec-Fetch-Site": "same-origin", "Origin": f"http://127.0.0.1:{p}"})
            assert c.getresponse().status == 200
            c.close()
        assert routes == [f"http://127.0.0.1:{other}/", f"http://127.0.0.1:{port}/"]
    finally:
        first.stop()
        second.stop()
    # Closed while it waits for the port: it does not take it afterwards.
    first = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {})
    second = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {}, port=first.port)
    second.stop()
    first.stop()
    time.sleep(0.2)
    AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {}, port=first.port).stop()


def importer():
    spec = importlib.util.spec_from_file_location("import_mikage_analysis", os.path.join(ROOT, "scripts", "import_mikage_analysis.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_bundled_page_is_all_here_with_its_licenses():
    folder = os.path.join(WEB, "analysis")
    # Nothing from another site: what it loads is among its parts, all of kinds the server gives; it says its version.
    assert importer().problems_of(folder) == []
    texts = []
    for at, _dirs, files in os.walk(folder):
        for name in files:
            if name.endswith((".html", ".js")):
                with open(os.path.join(at, name), encoding="utf-8") as f:
                    texts.append(f.read())
    # Reads through MIKAGE when served by it; never writes (as the server refuses).
    assert any("mikage/esri" in t for t in texts) and not any("applyEdits" in t for t in texts)
    with open(os.path.join(WEB, "THIRD_PARTY_LICENSES"), encoding="utf-8") as f:
        licenses = f.read()
    for name in ("SQLite", "Oxigraph", "React", "Radix UI", "Tailwind CSS", "OpenLayers", "ol-mapbox-style"):
        assert name in licenses


def test_the_pages_parts_are_given_to_the_page_only_and_kept(tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_bytes(b"<!doctype html><title>t</title>")
    (tmp_path / "secret.js").write_bytes(b"outside")
    for name in ("main-aB_3-x.js", "main-1.css", "sqlite3-1.wasm", "note.md"):
        (assets / name).write_bytes(name.encode())
    folder = PageFolder(str(tmp_path / "index.html"))
    s = AnalysisServer(folder.page, lambda: {}, lambda u, p: {}, part=folder.part)
    try:
        assert request(s, "GET", "/")[2] == b"<!doctype html><title>t</title>"
        # The browser runs a script and compiles WebAssembly only as these kinds; it keeps them (index.html: never).
        for name, kind in (("main-aB_3-x.js", "text/javascript; charset=utf-8"), ("main-1.css", "text/css; charset=utf-8"), ("sqlite3-1.wasm", "application/wasm")):
            status, headers, body = request(s, "GET", f"/assets/{name}")
            assert (status, body, headers["Content-Type"]) == (200, name.encode(), kind)
            assert "immutable" in headers["Cache-Control"] and headers["X-Content-Type-Options"] == "nosniff"
        assert request(s, "GET", "/")[1]["Cache-Control"] == "no-store"
        # A part of the version before, another kind, a file outside the folder: none, and the answer is not kept.
        for name in ("main-old.js", "note.md", "../secret.js", "..%2Fsecret.js", "..\\secret.js", "", "."):
            status, headers, _body = request(s, "GET", f"/assets/{name}")
            assert (status, headers["Cache-Control"]) == (404, "no-store"), name
        # Another site's page, or this address by another name: refused.
        assert request(s, "GET", "/assets/main-1.css", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert request(s, "GET", "/assets/main-1.css", host=f"evil.example:{s.port}")[0] == 403
    finally:
        s.stop()


def test_taking_in_a_page_replaces_the_one_before(tmp_path, monkeypatch):
    script = importer()
    web, built = tmp_path / "web", tmp_path / "built"
    monkeypatch.setattr(script, "WEB", str(web))
    (web / "analysis" / "assets").mkdir(parents=True)
    (web / "analysis" / "assets" / "main-old.js").write_text("old")
    (built / "dist" / "assets").mkdir(parents=True)
    (built / "THIRD_PARTY_LICENSES").write_text("licenses")
    (built / "dist" / "assets" / "main-new.js").write_text("new")

    def build(head):
        (built / "dist" / "index.html").write_text(f"<!doctype html><head>{head}</head>")

    version, own = '<meta name="mikage-analysis-version" content="1 (abc)">', '<script type="module" crossorigin src="./assets/main-new.js"></script>'
    for head, wrong in ((own, "版"), (version + own.replace("new", "gone"), "main-gone.js"), (version + '<link rel="stylesheet" href="https://cdn.example.jp/x.css">', "cdn")):
        build(head)
        with pytest.raises(SystemExit, match=wrong):
            script.main(str(built))
    assert (web / "analysis" / "assets" / "main-old.js").exists()
    build(version + own)
    assert script.main(str(built)) == "1 (abc)"
    assert os.listdir(web / "analysis" / "assets") == ["main-new.js"]
    assert (web / "THIRD_PARTY_LICENSES").read_text() == "licenses"


# ---- background maps through MIKAGE ------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
STYLE_URL = "https://maps.example.jp/styles/std.json"
VTS = "https://gis.example.jp/arcgis/rest/services/Base/VectorTileServer"
BASE_CONFIG = {"baseMaps": [
    {"id": "t", "url": "https://tiles.example.jp/xyz/std/{z}/{x}/{y}.png"},
    {"id": "s", "url": STYLE_URL},
    {"id": "e", "url": VTS},
    {"id": "rel", "url": "./tiles/{z}/{x}/{y}.png"},
]}
STYLE = {"version": 8, "sprite": "https://maps.example.jp/sprites/std",
         "glyphs": "https://fonts.example.jp/{fontstack}/{range}.pbf",
         "sources": {"v": {"type": "vector", "tiles": ["https://vt.example.jp/bv/{z}/{x}/{y}.pbf"]},
                     "j": {"type": "vector", "url": "tilejson.json"}}}


@pytest.fixture
def base_server():
    fetched = []

    def fetch(url, allowed):
        fetched.append(url)
        if "/moved-to/" in url:
            # The map's server sends the request on (a redirect): read there only when it is let in.
            target = "https://" + url.split("/moved-to/", 1)[1]
            if not allowed(target):
                raise EsriError(code="E104", detail=f"{target} への転送には従わない")
            fetched.append(target)
            return PNG
        if url == STYLE_URL:
            return json.dumps(STYLE).encode()
        if url.endswith("/down.png"):
            raise UnreachableError(detail="tiles.example.jp：接続不可")
        if url.endswith(("/none.png", "/gone.png")):
            # As mikage/qgis_io/network.py says a 4xx answer.
            raise EsriError(code="E104", detail=f"{url}：HTTP {404 if 'none' in url else 410} Error transferring")
        if url.endswith(".pbf"):
            return gzip.compress(b"\x1a\x02pbf")
        return PNG

    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": BASE_CONFIG, "problem": ""}, lambda u, p: {}, fetch=fetch)
    s.fetched = fetched
    yield s
    s.stop()


def base(s, url):
    return request(s, "GET", f"/mikage/base?u={quote(url, safe='')}")


def test_background_map_roots_of_the_settings_and_the_built_in_list():
    roots = base_map_roots(BASE_CONFIG)
    assert roots.prefixes == {"https://tiles.example.jp/xyz/std/"}
    assert roots.bases == {STYLE_URL, VTS}
    # Without baseMaps: the built-in list (the page shows the same).
    built_in = base_map_roots({})
    assert "https://tile.openstreetmap.org/" in built_in.prefixes
    assert any(b.endswith("/OpenStreetMap_v2/VectorTileServer") for b in built_in.bases)
    assert built_in.allows("https://cyberjapandata.gsi.go.jp/xyz/pale/5/28/12.png")
    assert not built_in.allows("https://cyberjapandata.gsi.go.jp/other/5/28/12.png")


DEM = "https://gis.example.jp/arcgis/rest/services/DEM/ImageServer"


@pytest.mark.parametrize("dem", [DEM, DEM + "/", {"url": DEM + "?f=json", "geoidHeight": 37}])
def test_the_heights_of_the_3d_map_are_read_with_exportimage_and_tiles_only(dem):
    """3D マップの標高: the settings' `dem` (クイック幾何補正's) through the background maps' door, and nothing else of that service."""
    roots = base_map_roots({**BASE_CONFIG, "dem": dem})
    assert roots.allows(DEM + "?f=json") and roots.allows(DEM + "/exportImage?bbox=0,0,1,1&format=bsq") and roots.allows(DEM + "/tile/3/2/7")
    assert not roots.allows(DEM + "/query?where=1=1") and not roots.allows(DEM + "/delete") and not roots.allows(DEM + "/tile/../delete")
    assert not roots.allows("https://gis.example.jp/arcgis/rest/services/DEM2/ImageServer")
    assert roots.allows(VTS + "?f=json")


@pytest.mark.parametrize("dem", [None, "/data/dem.tif", {"file": "/data/dem.tif"}, "https://gis.example.jp/arcgis/rest/services/DEM/MapServer", 3])
def test_without_a_service_of_heights_nothing_more_is_read(dem):
    assert base_map_roots({**BASE_CONFIG, "dem": dem}).exact == set()


@pytest.mark.parametrize("url, ok", [
    ("https://tiles.example.jp/xyz/std/5/28/12.png", True),
    (VTS + "?f=json", True),
    (VTS + "/tile/5/12/28.pbf", True),
    (VTS + "/resources/styles/root.json", True),
    (STYLE_URL, True),
    ("https://tiles.example.jp/xyz/other/5/28/12.png", False),
    ("https://tiles.example.jp/xyz/std/../../secret", False),
    (VTS + "Other/tile/1/1/1.pbf", False),
    ("https://maps.example.jp/styles/other.json", False),
    ("https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/3/query", False),
    ("file:///etc/passwd", False),
    ("ftp://tiles.example.jp/xyz/std/1/1/1.png", False),
])
def test_only_the_settings_background_maps_are_read(base_server, url, ok):
    status, headers, body = base(base_server, url)
    if ok:
        assert status == 200, body
        assert base_server.fetched[-1] == url
    else:
        assert status == 403
        assert json.loads(body)["error"]["message"] == BASE_ONLY
        assert url not in base_server.fetched


def test_a_style_read_through_mikage_lets_its_sources_tiles_and_sprite_in(base_server):
    tile = "https://vt.example.jp/bv/9/454/201.pbf"
    sprite = "https://maps.example.jp/sprites/std@2x.png"
    assert base(base_server, tile)[0] == 403
    assert base(base_server, sprite)[0] == 403
    status, headers, body = base(base_server, STYLE_URL)
    assert status == 200 and headers["Content-Type"].startswith("application/json")
    assert json.loads(body)["version"] == 8
    status, headers, body = base(base_server, tile)
    assert status == 200
    # A gzipped vector tile is unpacked (the map reads the tile as it is).
    assert body == b"\x1a\x02pbf" and headers["Content-Type"] == "application/x-protobuf"
    assert base(base_server, sprite)[0] == 200
    assert base(base_server, "https://maps.example.jp/styles/tilejson.json")[0] == 200
    assert base(base_server, "https://fonts.example.jp/Noto/0-255.pbf")[0] == 200
    assert base(base_server, "https://vt.example.jp/other/1/1/1.pbf")[0] == 403


def test_a_background_map_answer_is_cached_by_the_browser_and_failures_say_why(base_server):
    status, headers, body = base(base_server, "https://tiles.example.jp/xyz/std/5/28/12.png")
    assert (status, headers["Content-Type"], body) == (200, "image/png", PNG)
    assert headers["Cache-Control"] == "private, max-age=86400"
    status, headers, body = base(base_server, "https://tiles.example.jp/xyz/std/down.png")
    assert status == 502
    assert "接続不可" in json.loads(body)["error"]["message"]
    # Without the word in the address: nothing.
    assert request(base_server, "GET", "/nope/mikage/base?u=" + quote(STYLE_URL, safe=""))[0] == 404


def test_a_tile_the_server_does_not_have_is_404(base_server):
    """The page draws the first zoom with tiles where the server says 404 (the base map went away zoomed out, 2026-12-23)."""
    for name in ("none.png", "gone.png"):
        status, _h, body = base(base_server, "https://tiles.example.jp/xyz/std/" + name)
        assert status == 404 and "HTTP 4" in json.loads(body)["error"]["message"]
    # The numbers of an address are not an answer of the server.
    assert base(base_server, "https://tiles.example.jp/xyz/std/404/down.png")[0] == 502
    assert not_there(HTTPError("https://tiles.example.jp/1", 404, "Not Found", None, None))
    assert not not_there(HTTPError("https://tiles.example.jp/1", 503, "Busy", None, None)) and not not_there(OSError("x"))


def test_a_background_map_redirected_elsewhere_is_not_read(base_server):
    """#545: the settings' map server sending the request on to an address not of the settings: refused as asking it is."""
    secret = "https://intra.example.jp/internal/secret.json"
    assert base(base_server, secret)[0] == 403
    status, _h, body = base(base_server, "https://tiles.example.jp/xyz/std/moved-to/intra.example.jp/internal/secret.json")
    assert status == 403 and json.loads(body)["error"]["message"] == BASE_ONLY
    assert secret not in base_server.fetched
    # Within the settings' maps: read.
    status, _h, body = base(base_server, "https://tiles.example.jp/xyz/std/moved-to/tiles.example.jp/xyz/std/1/1/1.png")
    assert (status, body) == (200, PNG)
    assert base_server.fetched[-1] == "https://tiles.example.jp/xyz/std/1/1/1.png"


class _Moving(http.server.BaseHTTPRequestHandler):
    """`/xyz/to/<rest>` sends the request on to `/<rest>` (a redirect); the rest answer a PNG."""
    seen: list = []

    def do_GET(self):  # noqa: N802
        _Moving.seen.append(self.path)
        if self.path.startswith("/xyz/to/"):
            self.send_response(302)
            self.send_header("Location", self.path[len("/xyz/to"):])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(PNG)))
        self.end_headers()
        self.wfile.write(PNG)

    def log_message(self, *args):
        pass


def test_without_mikage_a_background_map_is_redirected_within_the_settings_only():
    """#545, the page without MIKAGE (`_fetch_directly`, urllib): each redirect checked as in MIKAGE."""
    import threading

    tiles = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Moving)
    threading.Thread(target=tiles.serve_forever, daemon=True).start()
    root = f"http://127.0.0.1:{tiles.server_address[1]}"
    config = {"baseMaps": [{"id": "t", "url": root + "/xyz/{z}/{x}/{y}.png"}]}
    s = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": config, "problem": ""}, lambda u, p: {}, fetch=_fetch_directly)
    try:
        _Moving.seen = []
        status, _h, body = base(s, root + "/xyz/to/xyz/1/1/1.png")
        assert (status, body) == (200, PNG)
        assert _Moving.seen == ["/xyz/to/xyz/1/1/1.png", "/xyz/1/1/1.png"]
        _Moving.seen = []
        assert base(s, root + "/xyz/to/internal/secret.json")[0] == 403
        assert _Moving.seen == ["/xyz/to/internal/secret.json"]
    finally:
        s.stop()
        tiles.shutdown()


def test_without_a_fetch_the_background_maps_are_not_passed(server):
    status, _h, body = request(server, "GET", "/mikage/base?u=" + quote("https://tiles.example.jp/1/1/1.png", safe=""))
    assert status == 404


def test_style_addresses_and_the_kind_of_an_answer():
    got = dict(style_addresses({"tiles": ["tile/{z}/{y}/{x}.pbf"], "sprite": "../sprites/sprite"}, VTS + "?f=json"))
    assert got == {VTS + "/tile/{z}/{y}/{x}.pbf": False, "https://gis.example.jp/arcgis/rest/services/Base/sprites/sprite": True}
    # 地理院 ベクトル: the page reads its PMTiles archive from the same {z}/{x}/{y} tiles; an unknown archive lets nothing in.
    gsi = {"sources": {"v": {"type": "vector", "url": "pmtiles://https://cyberjapandata.gsi.go.jp/xyz/optimal_bvmap-v1/optimal_bvmap-v1.pmtiles"}}}
    assert style_addresses(gsi, "https://gsi-cyberjapan.github.io/optimal_bvmap/style/std.json") == [
        ("https://cyberjapandata.gsi.go.jp/xyz/optimal_bvmap-v1/{z}/{x}/{y}.pbf", False)]
    assert style_addresses({"sources": {"v": {"type": "vector", "url": "pmtiles://https://x.example.jp/a.pmtiles"}}}, STYLE_URL) == []
    assert kind_of(PNG)[0] == "image/png"
    assert kind_of(b"\xff\xd8\xff\xe0..")[0] == "image/jpeg"
    assert kind_of(b' {"a":1}')[0].startswith("application/json")
    assert kind_of(gzip.compress(b"\x1a\x00")) == ("application/x-protobuf", b"\x1a\x00")
