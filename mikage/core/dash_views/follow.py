"""
MIKAGE と連動 (B1, tsudo 2026-12-20: 設計「MIKAGE で開いた画像・選んだ記録・地図の範囲に、ダッシュボードの選択と
地図が付いてくる（手元用）」, 「ほな全部作って」): what QGIS shows now, for a dashboard to follow it. Until now a
dashboard could only send its shapes to QGIS's map (「MIKAGE の地図で見る」); this is the other way.

* What QGIS shows (its LOOK `follow`, ui/dash_views_web.py): the image 観測記録 records on (its id, name, time,
  satellite), the records chosen in 観測記録's list (their ids and images, MOST at most) and the map's view (WGS 84
  [west, south, east, north]).
* `now?key=…&wait=s`: when the page already has `key` (what it followed last), MIKAGE looks again every STEP_S
  seconds for up to `wait` seconds (WAIT_S at most) and answers as soon as anything changed, else with the same key:
  the page follows within a moment without asking QGIS often.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from typing import Any, Optional

from .common import Ask, ViewError, number, text, whole

LABEL = "MIKAGE と連動"
#: Not the image nor the records over the 表示の上限 (_within).
CAPPED = True
#: The most records chosen that are passed on.
MOST = 500
#: The longest a `now` waits for a change (s), and how often it looks meanwhile.
WAIT_S = 25
STEP_S = 0.5


def state(ask: Ask) -> dict[str, Any]:
    return {"most": MOST, "wait": WAIT_S}


def _box(value: Any) -> Optional[list[float]]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    box = [number(v) for v in value]
    if any(v is None for v in box) or box[0] > box[2] or box[1] > box[3]:
        return None
    west, south, east, north = box
    return [max(-180.0, west), max(-90.0, south), min(180.0, east), min(90.0, north)]


def seen_of(value: Any) -> dict[str, Any]:
    """What QGIS shows, as the page is given it (anything not understood left out)."""
    value = value if isinstance(value, dict) else {}
    image = value.get("image") if isinstance(value.get("image"), dict) else None
    out_image = None
    if image is not None and text(image.get("id")):
        out_image = {"id": text(image.get("id")), "name": text(image.get("name")) or text(image.get("id")),
                     "time": whole(image.get("time")), "satellite": text(image.get("satellite"), 200)}
    records = []
    for r in value.get("records") or []:
        rid = text(r.get("id") if isinstance(r, dict) else r)
        if rid and rid not in (x["id"] for x in records):
            records.append({"id": rid, "image": text(r.get("image")) if isinstance(r, dict) else ""})
        if len(records) >= MOST:
            break
    return {"image": out_image, "records": records, "extent": _box(value.get("extent"))}


def _rounded(box: Optional[list[float]]) -> Optional[list[float]]:
    """The view to 1/10,000 of its size: what tells a move (not the last digits of a transform)."""
    if box is None:
        return None
    size = max(box[2] - box[0], box[3] - box[1], 1e-9)
    step = 10 ** math.floor(math.log10(size / 10000))
    return [round(v / step) * step for v in box]


def key_of(seen: dict) -> str:
    """A short key of what QGIS shows (the same view, image and records: the same key)."""
    same = {"image": (seen["image"] or {}).get("id"), "records": [r["id"] for r in seen["records"]], "extent": _rounded(seen["extent"])}
    return hashlib.sha1(json.dumps(same, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _within(ask: Ask, value: Any) -> Any:
    """What QGIS shows without the image and the records over the 表示の上限 (`level` of each, as the LOOK says it)."""
    if ask.cap is None or not isinstance(value, dict):
        return value
    image = value.get("image")
    return {**value, "image": image if isinstance(image, dict) and ask.shows_image(image.get("level")) else None,
            "records": [r for r in value.get("records") or [] if isinstance(r, dict) and ask.shows("TBL_OBSERVATION", r.get("level"))]}


def _now(ask: Ask, body: Any) -> dict[str, Any]:
    had = ask.arg("key", 40)
    wait = min(max(number(ask.arg("wait")) or 0.0, 0.0), WAIT_S) if had else 0.0
    end = time.monotonic() + wait
    while True:
        seen = seen_of(_within(ask, ask.qgis("follow")))
        key = key_of(seen)
        if key != had or time.monotonic() >= end:
            return {"key": key, **seen}
        time.sleep(STEP_S)


ROUTES = {
    ("GET", "/now"): _now,
}

__all__ = ["LABEL", "MOST", "ROUTES", "ViewError", "key_of", "seen_of", "state"]
