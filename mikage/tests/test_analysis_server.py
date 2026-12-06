"""
「統合データ分析（ブラウザ）」's web server (core/analysis_server.py): this PC
only, the word in the address, read only (a layer's information and its
query, of the settings file's layers), errors as the page reads them; and the
bundled page (web/mikage-analysis.html) is one file with its licenses.
"""
from __future__ import annotations

import http.client
import json
import os
import re

import pytest

from mikage.core.analysis_server import AnalysisServer, clean_url, error_value, layer_urls, refusal
from mikage.core.esri import EsriError, UnreachableError

LAYER = "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/3"
CONFIG = {
    "observationStores": [{"url": LAYER + "?token=x", "fields": {"objectId": "OBJECT_ID"}}],
    "namedAreas": {"url": "https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/7/"},
    "baseMaps": [{"url": "https://tiles.example.jp/{z}/{x}/{y}.png"}],
    "label": "not a URL",
}
WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")


@pytest.fixture
def server():
    asked = []

    def ask(url, params):
        asked.append((url, params))
        if params.get("where") == "boom":
            raise EsriError(code="E104", detail="gis.example.jp/…/query：400 Unable to complete operation.")
        if params.get("where") == "down":
            raise UnreachableError(detail="gis.example.jp：接続できない")
        return {"features": [{"attributes": {"OBJECTID": 1}}], "asked": url}

    s = AnalysisServer(lambda: b"<!doctype html><title>t</title>", lambda: {"name": "config.json", "config": CONFIG, "problem": ""}, ask)
    s.asked = asked
    yield s
    s.stop()


def request(s, method, path, body=None, headers=None, host=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    h = {"Host": host or f"127.0.0.1:{s.port}", **(headers or {})}
    data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
    if data is not None:
        h.setdefault("Content-Type", "application/json")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.status, dict(r.getheaders()), r.read()
    c.close()
    return out


def esri(s, url, params=None, **kw):
    status, _h, body = request(s, "POST", f"/{s.token}/mikage/esri", {"url": url, "params": params or {}}, **kw)
    return status, json.loads(body)


def test_the_page_and_the_settings_need_the_word_in_the_address(server):
    status, headers, body = request(server, "GET", f"/{server.token}/")
    assert status == 200 and body.startswith(b"<!doctype html>")
    assert headers["Content-Type"].startswith("text/html") and headers["Referrer-Policy"] == "no-referrer"
    assert headers["Cache-Control"] == "no-store"
    status, _h, body = request(server, "GET", f"/{server.token}/mikage/config")
    assert status == 200 and json.loads(body)["config"] == CONFIG
    # Without the word (or another one), nothing.
    assert request(server, "GET", "/")[0] == 404
    assert request(server, "GET", "/mikage/config")[0] == 404
    assert request(server, "GET", f"/{server.token}x/mikage/config")[0] == 404
    # Without the slash: sent to the page's address (its relative addresses need it).
    status, headers, _b = request(server, "GET", f"/{server.token}")
    assert status == 301 and headers["Location"] == f"/{server.token}/"
    assert server.url == f"http://127.0.0.1:{server.port}/{server.token}/"


def test_only_this_pc_by_its_own_address(server):
    # A name that points here (another site's page in the browser) is refused, and so is another site's POST.
    assert request(server, "GET", f"/{server.token}/", host=f"evil.example:{server.port}")[0] == 403
    assert request(server, "GET", f"/{server.token}/", host=f"localhost:{server.port}")[0] == 403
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


def test_requests_it_cannot_read(server):
    assert request(server, "POST", f"/{server.token}/mikage/esri", b"not json")[0] == 400
    assert request(server, "POST", f"/{server.token}/mikage/esri", {"params": {}})[0] == 400
    assert request(server, "POST", f"/{server.token}/mikage/other", {"url": LAYER})[0] == 404
    assert request(server, "POST", f"/{server.token}/mikage/esri", b"x" * 10, {"Content-Length": str(64 * 1024 * 1024)})[0] == 413
    assert request(server, "PUT", f"/{server.token}/mikage/esri", {"url": LAYER})[0] == 501
    assert not server.asked


def test_the_settings_files_layers():
    assert layer_urls(CONFIG) == {LAYER.lower(), "https://gis.example.jp/arcgis/rest/services/mikage/featureserver/7"}
    assert clean_url(" https://a/b/FeatureServer/1/?token=x#y ") == "https://a/b/FeatureServer/1"
    layers = layer_urls(CONFIG)
    assert refusal(LAYER, layers) is None and refusal(LAYER + "/query", layers) is None
    assert "設定ファイルにない" in refusal("https://gis.example.jp/arcgis/rest/services/MIKAGE/FeatureServer/9", layers)


def test_a_port_in_use_gives_another():
    first = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {})
    try:
        second = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {}, port=first.port)
        try:
            assert second.port != first.port and second.token != first.token
        finally:
            second.stop()
    finally:
        first.stop()


def test_the_bundled_page_is_one_file_with_its_licenses():
    page = os.path.join(WEB, "mikage-analysis.html")
    with open(page, encoding="utf-8") as f:
        text = f.read()
    # Nothing from another file or site (the scripts and WebAssembly are inside).
    assert not re.search(r"<script[^>]+\bsrc=", text, re.IGNORECASE)
    assert not re.search(r"<link[^>]+\bhref=", text, re.IGNORECASE)
    assert re.search(r'<meta name="mikage-analysis-version" content="[^"]+"', text)
    # Reads through MIKAGE when served by it; never writes (as the server refuses).
    assert "mikage/esri" in text and "applyEdits" not in text
    with open(os.path.join(WEB, "THIRD_PARTY_LICENSES"), encoding="utf-8") as f:
        licenses = f.read()
    for name in ("SQLite", "Oxigraph", "Preact", "OpenLayers", "ol-mapbox-style"):
        assert name in licenses
