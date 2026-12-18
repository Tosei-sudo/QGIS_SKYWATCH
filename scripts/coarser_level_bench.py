"""
縮小時のピラミッド (qgis_io/coarser_level.py, `rasterSpeed.coarserLevel`) の描画時間: 縮小表示の倍率ごとに、GDAL の選んだ
段 (coarserLevel 1) と一段粗い段 (2) で比べる (tsudo 2026-12-18, 案 2 of 「画像の描画をさらに速くする」).

A map of 1700 × 1073 drawn by QGIS's parallel job, as the map canvas draws it, of an image with a pyramid (a GeoTIFF
with an .ovr, or a COG), at each zoom out (image pixels per map pixel) and way of colouring (速い描画, QGIS's own):
the median of `--views` views (each moved a third of the map, after one not counted). Each measure runs in a QGIS of
its own (python3 started again), so GDAL's block cache of one does not help the next.

    QT_QPA_PLATFORM=offscreen python3 scripts/coarser_level_bench.py IMAGE [--zooms 1.2,1.5,1.8,2.5,3,5] [--views 10]

Measured on 2026-12-18 (12000² × 3 bands uint16, tiled DEFLATE + MIKAGE's .ovr, QGIS 3.34.4, GDAL 3.8.4, 4 cores):
速い描画 1/1.2 85 → 45 ms, 1/1.5 107 → 71, 1/2.5 81 → 57, 1/3 81 → 55, 1/5 54 → 44; QGIS's colouring 1/1.2 127 → 69,
1/1.5 147 → 86, 1/3 141 → 87; 1/1.8 (GDAL reads level 2 itself) as before.
"""
from __future__ import annotations

import argparse
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1700, 1073


def one(path: str, fast: bool, zoom: float, limit: float, views: int) -> tuple[float, int]:
    """In this QGIS: the median drawing time (ms) and how many drawings read a coarser level."""
    sys.path.insert(0, os.path.dirname(HERE))
    from osgeo import gdal
    from qgis.core import (
        QgsApplication, QgsMapRendererParallelJob, QgsMapSettings, QgsProject, QgsRasterLayer, QgsRectangle,
    )
    from qgis.PyQt.QtCore import QSize

    gdal.SetConfigOption("GDAL_NUM_THREADS", str(max(1, (os.cpu_count() or 2) - 1)))
    app = QgsApplication([], False)
    app.initQgis()
    from mikage.qgis_io import coarser_level, fast_draw, lagrange

    lagrange.set_method(lagrange.NEAREST)
    coarser_level.set_limit(limit)
    used = [0]
    real = coarser_level.shrunk

    def counted(*args, **kwargs):
        shrink = real(*args, **kwargs)
        used[0] += shrink is not None
        return shrink

    coarser_level.shrunk = counted
    layer = QgsRasterLayer(path, "image")
    QgsProject.instance().addMapLayer(layer)
    fast_draw.set_on(fast)
    fast_draw.place(layer)
    whole = layer.extent()
    pixel = whole.width() / layer.width() * zoom
    cx, cy = whole.center().x(), whole.center().y()
    step = W * pixel / 3
    times = []
    for i in range(views + 1):
        x = cx + step * (i - views / 2)
        y = cy + (i % 2) * step * 0.2
        s = QgsMapSettings()
        s.setLayers([layer])
        s.setOutputSize(QSize(W, H))
        s.setDestinationCrs(layer.crs())
        s.setExtent(QgsRectangle(x - W * pixel / 2, y - H * pixel / 2, x + W * pixel / 2, y + H * pixel / 2))
        job = QgsMapRendererParallelJob(s)
        t = time.perf_counter()
        job.start()
        job.waitForFinished()
        times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times[1:]), used[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("image")
    parser.add_argument("--zooms", default="1.2,1.5,1.8,2.5,3,5")
    parser.add_argument("--views", type=int, default=10)
    parser.add_argument("--one", nargs=3, metavar=("FAST", "ZOOM", "LIMIT"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.one:
        ms, used = one(args.image, args.one[0] == "1", float(args.one[1]), float(args.one[2]), args.views)
        print(f"{ms:.1f} {used}")
        return
    for fast in (True, False):
        for zoom in [float(z) for z in args.zooms.split(",")]:
            out = []
            for limit in (1, 2):
                result = subprocess.run(
                    [sys.executable, __file__, args.image, "--views", str(args.views), "--one", "1" if fast else "0",
                     str(zoom), str(limit)], capture_output=True, text=True, check=True)
                ms, used = result.stdout.split()[-2:]
                out.append(f"{float(ms):6.1f} ms" + ("" if limit == 1 else f"（粗い段 {used} 回）"))
            print(f"{'速い描画' if fast else 'QGIS の色付け'} 1/{zoom:g}: GDAL の段 {out[0]}、一段粗い段 {out[1]}", flush=True)


if __name__ == "__main__":
    main()
