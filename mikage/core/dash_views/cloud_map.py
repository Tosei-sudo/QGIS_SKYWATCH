"""
雲量マップ (A4 of the design, tsudo 2026-12-20 「ほな全部作って」): the cloud cover forecast over a dashboard map's
extent, as the 雲量マップ dock shows it, for a forecast file brought into a closed network (cloudForecast.file /
folder: GFS total cloud cover, docs/cloud-forecast-file.md). A forecast service the page asks itself (the browser
reaches it); a file only MIKAGE reads (GDAL).

* POST `grid` {box: [west, south, east, north]}: the grid of the dock (core/cloud_cover.map_grid: at most 20 × 20
  points, 0.25° apart or more) and each point's cover (%) at every time of the file (the newest of a folder, as the
  dock opens it). `cover` has a row per point (north to south, west to east in a row), aligned with `times`; null
  where the file has none.

Read only. A grid read is kept a while (Ask.kept), so the panels of a dashboard over the same extent read it once.
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Any

from ..cloud_cover import map_grid
from ..plan.api import fetch_clouds, forecast_file, key_of
from .common import Ask, ViewError

LABEL = "雲量マップ"
#: How long a grid read is kept (s).
KEEP_S = 300
#: Grids kept at most.
MOST = 8


def _config(ask: Ask) -> Any:
    config = getattr(ask.config(), "cloud_forecast", None)
    if config is None:
        raise ViewError("雲量予報は使わない（組織の設定）")
    return config


def state(ask: Ask) -> dict[str, Any]:
    config = _config(ask)
    return {"source": config.label, "local": bool(config.local)}


def _box(body: Any) -> tuple[float, float, float, float]:
    box = body.get("box") if isinstance(body, dict) else None
    if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box)
            and all(math.isfinite(v) for v in box)):
        raise ViewError("範囲（box: [西, 南, 東, 北]）なし")
    west, south, east, north = (float(v) for v in box)
    if not (-540 <= west <= 540 and -540 <= east <= 540 and -90 <= south <= 90 and -90 <= north <= 90):
        raise ViewError("範囲が経緯度の外")
    return west, south, east, north


def grid(ask: Ask, body: Any) -> dict[str, Any]:
    config = _config(ask)
    if not config.local:
        raise ViewError(f"{config.label} はページから直接問い合わせる（予報ファイルではない）")
    box = _box(body)
    try:
        path = forecast_file(config)
        changed = os.path.getmtime(path)
    except (ValueError, OSError) as error:
        raise ViewError(str(error)) from None
    step, lons, lats = map_grid(*box)
    key = "cloud_map:" + json.dumps([path, changed, step, lons[0], lons[-1], lats[0], lats[-1]])
    old = ask.kept.get(key)
    if old is not None and time.monotonic() - old[0] < KEEP_S:
        return old[1]
    places = [(lon, lat) for lat in lats for lon in lons]
    try:
        forecasts = fetch_clouds(config, places, ask.fetch)
    except ValueError as error:
        raise ViewError(str(error)) from None
    times = sorted({t for s in forecasts.values() for t in s.times if math.isfinite(t)})
    cover = []
    for place in places:
        series = forecasts.get(key_of(place))
        values = dict(zip(series.times, series.cover)) if series else {}
        cover.append([_rounded(values.get(t)) for t in times])
    issued = getattr(forecasts, "issued", math.nan)
    value = {"label": config.label, "file": os.path.basename(path), "step": step, "lons": lons, "lats": lats,
             "issued": issued if math.isfinite(issued) else None, "times": times, "cover": cover}
    kept = [k for k in ask.kept if isinstance(k, str) and k.startswith("cloud_map:")]
    for k in sorted(kept, key=lambda k: ask.kept[k][0])[:max(0, len(kept) - MOST + 1)]:
        del ask.kept[k]
    ask.kept[key] = (time.monotonic(), value)
    return value


def _rounded(v: Any) -> Any:
    return round(v, 1) if isinstance(v, (int, float)) and math.isfinite(v) else None


ROUTES = {
    ("POST", "/grid"): grid,
}

__all__ = ["LABEL", "ROUTES", "grid", "state"]
