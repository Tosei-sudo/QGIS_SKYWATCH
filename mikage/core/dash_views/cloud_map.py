"""
雲量マップ (A4 of the design, tsudo 2026-12-20 「ほな全部作って」; at the forecast's own resolution whatever the extent,
tsudo 2026-12-22): the cloud cover forecast over a dashboard's maps, for a forecast file brought into a closed network
(cloudForecast.file / folder: GFS total cloud cover, docs/cloud-forecast-file.md). The page asks a forecast service,
or reads the public GFS, itself; a file only MIKAGE reads (GDAL).

* GET `info`: the file read (the newest of a folder, as the dock opens it): its `version` (name and time of change),
  its times, and its grid as it is (`west` / `north`: the top left corner, `dx` / `dy`: a pixel's size, degrees).
* GET `frame?version=…&time=…`: one time of it, the whole file at its own resolution: a byte per pixel, the top row
  first, 0–100 (%) and 255 for no data. The page keeps the times it has read and draws any extent from them.

Read only. What a file holds is kept until it changes (Ask.kept), so a time is read without looking at every band.
"""
from __future__ import annotations

import math
import os
from typing import Any

from ..plan.api import forecast_file, read_band, read_grid
from .common import MAX_PICTURE, Ask, Picture, ViewError

LABEL = "雲量マップ"
#: A forecast is none of the tables 機密区分 is said of.
CAPPED = True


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


ROUTES = {
    ("GET", "/info"): info,
    ("GET", "/frame"): frame,
}

__all__ = ["LABEL", "ROUTES", "frame", "info", "state"]
