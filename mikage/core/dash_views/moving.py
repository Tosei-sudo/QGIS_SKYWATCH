"""
移動体（AIS・ADS-B） (A14 of the design, tsudo 2026-12-20 「ほな全部作って」): ships and aircraft of the
settings file's `movingFeeds` on a dashboard's panel, as the 移動体 dock shows them (core/moving.py: the
page has its own TypeScript port, src/moving/read.ts, compared with this module in the tool's tests).

The page reads the feeds itself (WebSocket, SSE, the stream services, polled JSON that allows it: CORS).
Only a polled feed the browser cannot read (no CORS, or a URL relative to the settings file) comes
through here, and only a feed of the settings file, by its label: the page never sends a URL, so this
is no open relay.

* GET `poll?feed=<label>`: the feed's JSON as it is (the page reads its records).

Read only: nothing is written, nothing kept.
"""
from __future__ import annotations

import json
from typing import Any

from ..moving import display_url, feed_url
from .common import Ask, ViewError

LABEL = "移動体（AIS・ADS-B）"
#: A feed is none of the tables 機密区分 is said of.
CAPPED = True

#: The most bytes of one answer of a feed (as the page reads it directly: src/moving/feeds.ts MAX_POLL).
MAX_POLL = 20_000_000


def _feeds(ask: Ask) -> list:
    return list(getattr(ask.config(), "moving_feeds", None) or [])


def _base(ask: Ask) -> Any:
    """Where relative URLs of the settings file start: the settings file's own address when it is on the Web (as the dock)."""
    source = getattr(getattr(ask.env, "context", None), "source", "") or ""
    return source if isinstance(source, str) and source.lower().startswith(("http://", "https://")) else None


def state(ask: Ask) -> dict:
    """The feeds the page can ask through here (the polled ones)."""
    return {"feeds": [f.label for f in _feeds(ask) if f.type == "poll"]}


def poll(ask: Ask, _body: Any = None) -> Any:
    label = ask.arg("feed")
    if not label:
        raise ViewError("フィードの名前なし")
    feed = next((f for f in _feeds(ask) if f.label == label), None)
    if feed is None:
        raise ViewError(f"設定ファイルの movingFeeds に「{label}」なし")
    if feed.type != "poll":
        raise ViewError(f"「{label}」は定期取得のフィードではない（ブラウザから直接接続）")
    try:
        url = feed_url(feed.url, feed.type, _base(ask))
    except ValueError as e:
        if not feed.url.startswith(("./", "../", "/")):
            raise ViewError(f"「{label}」: {e}") from e
        raise ViewError(f"「{label}」の相対の URL は設定ファイルが Web にあるときだけ使用可") from e
    try:
        data = ask.fetch(url)
    except ViewError:
        raise
    except Exception as e:  # noqa: BLE001 (the network's error, said on the page)
        raise ViewError(f"「{label}」を取得不可（{display_url(url)}: {str(e).replace(url, display_url(url))}）") from e
    if len(data) > MAX_POLL:
        raise ViewError(f"「{label}」の応答が大きすぎ（{round(len(data) / 1e6)} MB）")
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as e:
        raise ViewError(f"「{label}」の応答が JSON ではない") from e


ROUTES = {
    ("GET", "/poll"): poll,
}
