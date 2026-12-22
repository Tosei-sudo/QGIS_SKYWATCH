"""
ダッシュボードの表示「雲量マップ」(core/dash_views/cloud_map.py, A4): the forecast file's times and grid, one time of it
at its own resolution, its cover over a map's extent on the 雲量マップ dock's grid (the pages before 2026-12-23), and
what the page is told when there is no file to read (no forecast, a service the page asks itself, a file not there, a box that is not one).
"""
from __future__ import annotations

import pytest

from mikage.core.analysis_server import _ask_directly
from mikage.core.cloud_cover import map_grid
from mikage.core.dash_views import PARTS, Views, cloud_map
from mikage.core.dash_views.common import Picture
from mikage.core.dash_views.plain import PlainViewEnv
from mikage.tests.test_analysis_server import CONFIG
from mikage.tests.test_weather_file import HOUR, _write, utc


def views_of(forecast):
    """The views of a settings file whose cloudForecast is `forecast` (as written in it)."""
    config = {**CONFIG, "cloudForecast": forecast}
    env = PlainViewEnv(lambda: {"config": config}, _ask_directly, lambda url: pytest.fail("nothing fetched"))
    return Views(env, now=lambda: 1234, parts={"cloud_map": cloud_map})


def test_the_part_is_listed():
    assert "cloud_map" in PARTS


def test_a_file_on_the_dock_grid(tmp_path):
    pytest.importorskip("osgeo.gdal")
    t0 = utc(2026, 11, 7)
    _write(str(tmp_path / "gfs_tcdc_2026110600.tif"), [t0, t0 + 3 * HOUR], [90, 90])
    _write(str(tmp_path / "gfs_tcdc_2026110700.tif"), [t0 + 3 * HOUR, t0], [60, 20])
    views = views_of({"folder": str(tmp_path), "label": "GFS"})
    assert views.state()["parts"]["cloud_map"] == {"label": "雲量マップ", "ok": True, "why": "", "source": "GFS", "local": True}
    status, got = views.handle("POST", "/cloud_map/grid", {}, {"box": [139.0, 35.0, 141.0, 36.5]})
    assert status == 200
    step, lons, lats = map_grid(139.0, 35.0, 141.0, 36.5)
    assert (got["step"], got["lons"], got["lats"]) == (step, lons, lats)
    assert got["file"] == "gfs_tcdc_2026110700.tif" and got["label"] == "GFS"
    assert got["issued"] == t0
    assert got["times"] == [t0, t0 + 3 * HOUR]
    assert len(got["cover"]) == len(lons) * len(lats)
    assert all(row == [20, 60] for row in got["cover"])
    # Asked again: the grid kept, the file not read again.
    assert views.handle("POST", "/cloud_map/grid", {}, {"box": [139.0, 35.0, 141.0, 36.5]})[1] is got


def test_a_time_at_its_own_resolution(tmp_path):
    gdal = pytest.importorskip("osgeo.gdal")
    import numpy as np

    t0 = utc(2026, 11, 7)
    path = str(tmp_path / "gfs_tcdc_2026110700.tif")
    _write(path, [t0 + 3 * HOUR, t0], [60, 20])
    ds = gdal.Open(path, gdal.GA_Update)
    pixels = np.arange(721 * 1440, dtype=np.uint32).reshape(721, 1440) % 101
    pixels[0, 0] = 255  # no data
    pixels[0, 1] = 200  # no cover
    ds.GetRasterBand(1).WriteArray(pixels.astype(np.uint8))
    ds = None
    views = views_of({"folder": str(tmp_path), "label": "GFS"})
    status, info = views.handle("GET", "/cloud_map/info", {}, None)
    assert status == 200
    assert {k: info[k] for k in ("label", "file", "issued", "times", "width", "height")} == {
        "label": "GFS", "file": "gfs_tcdc_2026110700.tif", "issued": t0, "times": [t0, t0 + 3 * HOUR], "width": 1440, "height": 721}
    assert (info["west"], info["north"], info["dx"], info["dy"]) == (-0.125, 90.125, 0.25, -0.25)

    def frame(time, version=info["version"]):
        return views.handle("GET", "/cloud_map/frame", {"version": [version], "time": [str(int(time))]}, None)

    # The whole band, the top row first: the times are in order, the bands need not be.
    status, got = frame(t0 + 3 * HOUR)
    assert status == 200 and isinstance(got, Picture) and got.kind == "application/octet-stream"
    want = pixels.astype(np.uint8)
    want[0, 1] = 255
    assert got.data == want.tobytes()
    assert set(frame(t0)[1].data) == {20}
    # A time it does not have, and a file changed since the page asked: told.
    for bad in (t0 + HOUR, -1):
        status, got = frame(bad)
        assert status == 400 and "予報なし" in got["error"]["message"]
    _write(str(tmp_path / "gfs_tcdc_2026110800.tif"), [t0 + 24 * HOUR], [70])
    status, got = frame(t0)
    assert status == 400 and "新しくなった" in got["error"]["message"]
    info = views.handle("GET", "/cloud_map/info", {}, None)[1]
    assert info["file"] == "gfs_tcdc_2026110800.tif"
    assert set(frame(t0 + 24 * HOUR, info["version"])[1].data) == {70}


def test_other_kinds_of_values_are_cover_too():
    import numpy as np

    from mikage.core.plan.weather_file import cover_bytes

    assert list(cover_bytes(np.array([0.0, 49.6, 100.4, 101, -1, np.nan, -9999]), -9999.0)) == [0, 50, 100, 255, 255, 255, 255]
    # A share (0–1) written with a scale; no no-data value.
    assert list(cover_bytes(np.array([0, 0.5, 1]), None, 100.0)) == [0, 50, 100]


def test_no_data_is_null(tmp_path):
    pytest.importorskip("osgeo.gdal")
    t0 = utc(2026, 11, 7)
    path = str(tmp_path / "asia.tif")
    _write(path, [t0, t0 + HOUR], [40, 255], region=((99.875, 0.25, 0, 50.125, 0, -0.25), 200, 200), meta=False)
    status, got = views_of({"file": path, "label": "GFS"}).handle("POST", "/cloud_map/grid", {}, {"box": [148, 0, 150, 1]})
    assert status == 200
    assert got["issued"] is None
    # The second band is no data everywhere: no time. Inside the file's region a value; beyond it (east of 149.625°) none.
    assert got["times"] == [t0]
    assert got["cover"][got["lons"].index(149.5)] == [40]
    beyond = [row for k, row in enumerate(got["cover"]) if got["lons"][k % len(got["lons"])] >= 150]
    assert beyond and all(row == [None] for row in beyond)


def test_what_cannot_be_read_is_told(tmp_path):
    status, got = views_of(False).handle("POST", "/cloud_map/grid", {}, {"box": [0, 0, 1, 1]})
    assert status == 400 and "使わない" in got["error"]["message"]
    assert views_of(False).state()["parts"]["cloud_map"]["ok"] is False
    service = {"url": "https://api.open-meteo.com/v1/forecast", "label": "Open-Meteo"}
    status, got = views_of(service).handle("POST", "/cloud_map/grid", {}, {"box": [0, 0, 1, 1]})
    assert status == 400 and "ページから直接" in got["error"]["message"]
    assert views_of(service).state()["parts"]["cloud_map"] == {"label": "雲量マップ", "ok": True, "why": "", "source": "Open-Meteo", "local": False}
    for path in ("info", "frame"):
        status, got = views_of(service).handle("GET", f"/cloud_map/{path}", {}, None)
        assert status == 400 and "ページから直接" in got["error"]["message"]
    missing = {"folder": str(tmp_path / "none"), "label": "GFS"}
    status, got = views_of(missing).handle("POST", "/cloud_map/grid", {}, {"box": [0, 0, 1, 1]})
    assert status == 400 and "フォルダなし" in got["error"]["message"]
    status, got = views_of(missing).handle("GET", "/cloud_map/info", {}, None)
    assert status == 400 and "フォルダなし" in got["error"]["message"]
    files = {"folder": str(tmp_path), "label": "GFS"}
    for body in ({}, {"box": [0, 0, 1]}, {"box": [0, 0, 1, float("nan")]}, {"box": [0, -100, 1, 1]}, {"box": [True, 0, 1, 1]}, [1, 2]):
        status, got = views_of(files).handle("POST", "/cloud_map/grid", {}, body)
        assert status == 400 and "範囲" in got["error"]["message"], body
