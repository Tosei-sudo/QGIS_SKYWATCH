"""
座標系の違う画像の置き直し (qgis_io/warp_draw.py, `rasterSpeed.gdalWarp`) の描画時間: 地図の座標系・倍率ごとに、QGIS の再投影と
MIKAGE の置き直し (GDAL の VRT) で比べる (tsudo 2026-12-18, 案 3 of 「画像の描画をさらに速くする」).

A map of 1700 × 1073 drawn by QGIS's parallel job, as the map canvas draws it, of one image in another CRS than the
map's, at each zoom (map pixels per image pixel: 0.25 is zoomed out 4 times, 4 zoomed in 4 times; 1 is the image's
size in the map's CRS over its width) with 速い描画 on, 縮小時のピラミッド at 2 and 拡大時の補間 as chosen: the
median of `--views` views (each moved a third of the map, after one not counted). Each way runs in a QGIS of its own.

    QT_QPA_PLATFORM=offscreen python3 scripts/warp_draw_bench.py IMAGE EPSG:32654 [--zooms 0.25,1,4,10] [--rotation 30]
        [--zoom-in lagrange4|lagrange6|nearest] [--views 8]

Measured on 2026-12-18 (12000² uint16 images with .ovr, QGIS 3.34.4, GDAL 3.8.4, 4 cores; ms, QGIS → MIKAGE):
GCP SAR (1 band, lat/lon) in UTM 1/4 132 → 66, 1:1 139 → 50, ×4 132 → 48, ×10 101 → 49; turned 30° 1:1 226 → 96,
×4 296 → 106; RPC (3 bands) in UTM 1/4 185 → 112, 1:1 329 → 122, ×4 119 → 109; UTM (3 bands) in Web Mercator
1/4 135 → 79, 1:1 109 → 86, ×4 104 → 94, turned 30° 205 → 153.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1700, 1073


def one(path: str, crs: str, warp: bool, zooms: list, rotation: float, zoom_in: str, views: int) -> dict:
    """In this QGIS: the median drawing time (ms) at each zoom."""
    sys.path.insert(0, os.path.dirname(HERE))
    from osgeo import gdal
    from qgis.core import (
        QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsMapRendererParallelJob, QgsMapSettings,
        QgsProject, QgsRasterLayer, QgsRectangle,
    )
    from qgis.PyQt.QtCore import QSize

    gdal.SetConfigOption("GDAL_NUM_THREADS", str(max(1, (os.cpu_count() or 2) - 1)))
    app = QgsApplication([], False)
    app.initQgis()
    from mikage.qgis_io import coarser_level, fast_draw, lagrange, warp_draw

    lagrange.set_method(zoom_in)
    coarser_level.set_limit(2.0)
    layer = QgsRasterLayer(path, "image")
    assert layer.isValid(), path
    QgsProject.instance().addMapLayer(layer)
    fast_draw.set_on(True)
    fast_draw.place(layer)
    warp_draw.set_on(warp)
    if warp:
        warp_draw.install(layer)
    dest = QgsCoordinateReferenceSystem(crs)
    whole = QgsCoordinateTransform(layer.crs(), dest, QgsProject.instance()).transformBoundingBox(layer.extent())
    out = {}
    for zoom in zooms:
        px = whole.width() / layer.width() / zoom
        times = []
        for i in range(views + 1):
            step = W * px / 3
            cx = whole.center().x() - step * views / 2 + step * i
            cy = whole.center().y() + (i % 2) * step * 0.2
            s = QgsMapSettings()
            s.setLayers([layer])
            s.setOutputSize(QSize(W, H))
            s.setDestinationCrs(dest)
            s.setRotation(rotation)
            s.setExtent(QgsRectangle(cx - W * px / 2, cy - H * px / 2, cx + W * px / 2, cy + H * px / 2))
            job = QgsMapRendererParallelJob(s)
            t = time.perf_counter()
            job.start()
            job.waitForFinished()
            times.append((time.perf_counter() - t) * 1000)
        out[zoom] = statistics.median(times[1:])
    warp_draw.forget()
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("image")
    parser.add_argument("crs", help="the map's CRS (EPSG:32654 …)")
    parser.add_argument("--zooms", default="0.25,1,4,10")
    parser.add_argument("--rotation", type=float, default=0.0)
    parser.add_argument("--zoom-in", default="lagrange4", choices=["nearest", "lagrange4", "lagrange6"])
    parser.add_argument("--views", type=int, default=8)
    parser.add_argument("--one", choices=["qgis", "warp"], help=argparse.SUPPRESS)
    a = parser.parse_args()
    zooms = [float(z) for z in a.zooms.split(",")]
    if a.one:
        print(json.dumps(list(one(a.image, a.crs, a.one == "warp", zooms, a.rotation, a.zoom_in, a.views).values())))
        return
    results = {}
    for way in ("qgis", "warp"):
        run = subprocess.run([sys.executable, __file__, a.image, a.crs, "--zooms", a.zooms, "--rotation", str(a.rotation),
                              "--zoom-in", a.zoom_in, "--views", str(a.views), "--one", way],
                             capture_output=True, text=True, check=True)
        results[way] = dict(zip(zooms, json.loads(run.stdout.strip().splitlines()[-1])))
    print(f"{os.path.basename(a.image)} → {a.crs}, rotation {a.rotation:g}°, zoom in {a.zoom_in} (ms, QGIS → MIKAGE)")
    for zoom in zooms:
        print(f"  ×{zoom:g}: {results['qgis'][zoom]:.0f} → {results['warp'][zoom]:.0f}")


if __name__ == "__main__":
    main()
