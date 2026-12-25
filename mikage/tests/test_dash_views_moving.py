"""
移動体（AIS・ADS-B） (core/dash_views/moving.py, tsudo 2026-12-20 「ほな全部作って」): the dashboard's panel
reads the feeds itself; only a polled feed of the settings file that the browser cannot read (no CORS,
a relative URL) comes through MIKAGE, by its label (never a URL from the page), as JSON.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from mikage.core.analysis_server import _ask_directly
from mikage.core.dash_views import PARTS, Views
from mikage.core.dash_views import moving
from mikage.core.dash_views.plain import PlainViewEnv
from mikage.core.moving import read_record, records_of, detect_fields
from mikage.tests.test_analysis_server import CONFIG

POSITIONS = {"vessels": [{"mmsi": 431000001, "lat": 35.28, "lon": 139.67, "sog": 12.5, "cog": 90, "name": "MIKAGE MARU",
                          "time": "2026-12-20T00:00:00Z"}]}

FEEDS = [
    {"label": "AIS（定期）", "type": "poll", "url": "https://ais.example/positions.json?token=SECRET", "interval": 30},
    {"label": "ADS-B（WebSocket）", "type": "websocket", "url": "wss://adsb.example/live"},
    {"label": "港の船（相対）", "type": "poll", "url": "./positions.json"},
]


def views_of(fetch, feeds=FEEDS, source=None):
    asked: list = []

    def fetched(url):
        asked.append(url)
        return fetch(url)

    env = PlainViewEnv(lambda: {"config": {**CONFIG, "movingFeeds": feeds}}, _ask_directly, fetched)
    if source is not None:
        env.context = SimpleNamespace(source=source)
    return Views(env, now=lambda: 0, parts={"moving": moving}), asked


def error(views, query):
    status, value = views.handle("GET", "/moving/poll", query, None)
    assert status == 400
    return value["error"]["message"]


def test_listed_and_says_which_feeds_it_relays():
    assert "moving" in PARTS
    views, _ = views_of(lambda url: b"{}")
    status, value = views.handle("GET", "/state", {}, None)
    assert status == 200
    assert value["parts"]["moving"] == {"label": "移動体（AIS・ADS-B）", "ok": True, "why": "", "feeds": ["AIS（定期）", "港の船（相対）"], "capped": True}


def test_relays_a_polled_feed_of_the_settings_file_by_its_label():
    views, asked = views_of(lambda url: json.dumps(POSITIONS).encode("utf-8"))
    status, value = views.handle("GET", "/moving/poll", {"feed": ["AIS（定期）"]}, None)
    assert status == 200 and value == POSITIONS and asked == ["https://ais.example/positions.json?token=SECRET"]
    # What the page then reads, as the dock reads it
    rows = records_of(value)
    record = read_record(rows[0], detect_fields(rows[0]), 0)
    assert (record.id, record.lon, record.lat, record.speed, record.name) == ("431000001", 139.67, 35.28, 12.5, "MIKAGE MARU")


def test_only_polled_feeds_of_the_settings_file():
    views, asked = views_of(lambda url: b"{}")
    assert error(views, {}) == "フィードの名前なし"
    assert error(views, {"feed": ["https://evil.example/"]}) == "設定ファイルの movingFeeds に「https://evil.example/」なし"
    assert "ブラウザから直接" in error(views, {"feed": ["ADS-B（WebSocket）"]})
    assert asked == []


def test_relative_urls_only_from_a_settings_file_on_the_web():
    views, asked = views_of(lambda url: b"[]")
    assert "設定ファイルが Web にあるとき" in error(views, {"feed": ["港の船（相対）"]}) and asked == []
    views, asked = views_of(lambda url: b"[]", source="https://site.example/mikage/config.jsonc")
    assert views.handle("GET", "/moving/poll", {"feed": ["港の船（相対）"]}, None) == (200, [])
    assert asked == ["https://site.example/mikage/positions.json"]


def test_what_cannot_be_read_is_said_without_the_token():
    def broken(url):
        raise OSError(f"connection refused: {url}")

    message = error(views_of(broken)[0], {"feed": ["AIS（定期）"]})
    assert message.startswith("「AIS（定期）」を取得不可（https://ais.example/positions.json:") and "SECRET" not in message
    assert error(views_of(lambda url: b"<html>")[0], {"feed": ["AIS（定期）"]}) == "「AIS（定期）」の応答が JSON ではない"
    big = b"[" + b"0," * (moving.MAX_POLL // 2) + b"0]"
    assert "大きすぎ" in error(views_of(lambda url: big)[0], {"feed": ["AIS（定期）"]})
