"""
雲量マップ (A4 of the design, tsudo 2026-12-20 「ほな全部作って」; at the forecast's own resolution whatever the extent,
tsudo 2026-12-22): the cloud cover forecast over a dashboard's maps, for a forecast file brought into a closed network
(cloudForecast.file / folder: GFS total cloud cover, docs/cloud-forecast-file.md). The page asks a forecast service,
or reads the public GFS, itself; a file only MIKAGE reads (GDAL).

* GET `info`: the file read (the newest of a folder, as the dock opens it): its `version` (name and time of change),
  its times, and its grid as it is (`west` / `north`: the top left corner, `dx` / `dy`: a pixel's size, degrees).
* GET `frame?version=…&time=…`: one time of it, the whole file at its own resolution: a byte per pixel, the top row
  first, 0–100 (%) and 255 for no data. The page keeps the times it has read and draws any extent from them.
* POST `grid` {box: [west, south, east, north]}: the pages before 2026-12-23 (at most 20 × 20 points of the extent).

Read only. What a file holds is kept until it changes (Ask.kept), so a time is read without looking at every band.
"""
from __future__ import annotations

import json
import math
import os
import time
from typing import Any

from ..cloud_cover import map_grid
from ..plan.api import fetch_clouds, forecast_file, key_of, read_band, read_grid
from .common import MAX_PICTURE, Ask, Picture, ViewError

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


def _local(ask: Ask) -> Any:
    config = _config(ask)
    if not config.local:
        raise ViewError(f"{config.label} はページから直接問い合わせる（予報ファイルではない）")
    return config


def _file(ask: Ask) -> dict[str, Any]:
    """The forecast file now: what the page is told of it (`info`), its path and the band of each time."""
    config = _local(ask)
    try:
        path = forecast_file(config)
        changed = os.stat(path).st_mtime_ns
        old = ask.kept.get("cloud_map_file")
        if old is not None and old["key"] == (path, changed, config.label):
            return old
        grid = read_grid(path)
    except (ValueError, OSError) as error:
        raise ViewError(str(error)) from None
    if grid.width * grid.height > MAX_PICTURE:
        raise ViewError(f"雲量予報のファイルの格子が過大（{grid.width} × {grid.height}）")
    bands = {int(t): i + 1 for i, t in enumerate(grid.times) if math.isfinite(t)}
    west, dx, _, north, _, dy = grid.transform
    info = {"label": config.label, "file": os.path.basename(path), "version": f"{os.path.basename(path)}@{changed}",
            "issued": int(grid.issued) if math.isfinite(grid.issued) else None, "times": sorted(bands),
            "west": west, "north": north, "dx": dx, "dy": dy, "width": grid.width, "height": grid.height}
    value = {"key": (path, changed, config.label), "path": path, "bands": bands, "info": info}
    ask.kept["cloud_map_file"] = value
    return value


def info(ask: Ask, _body: Any) -> dict[str, Any]:
    return _file(ask)["info"]


def frame(ask: Ask, _body: Any) -> Picture:
    file = _file(ask)
    if ask.arg("version") != file["info"]["version"]:
        raise ViewError("予報ファイルが新しくなった（「最新を取得」で読み直す）")
    time_text = ask.arg("time", 20)
    band = file["bands"].get(int(time_text)) if time_text.isascii() and time_text.isdigit() else None
    if band is None:
        raise ViewError("その時刻の予報なし")
    try:
        return Picture(read_band(file["path"], band), "application/octet-stream")
    except (ValueError, OSError) as error:
        raise ViewError(str(error)) from None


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
    config = _local(ask)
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
    ("GET", "/info"): info,
    ("GET", "/frame"): frame,
    ("POST", "/grid"): grid,
}

__all__ = ["LABEL", "ROUTES", "frame", "grid", "info", "state"]
