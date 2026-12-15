"""
拡大時の補間（Lagrange）と最近傍の描画時間を比べる (qgis_io/lagrange.py; tsudo 2026-12-15: 「速度が今の最近傍と劣らない
なら、そっちをデフォルトにしたい」).

A map of 1700 × 1073 drawn by QGIS's parallel job, as the map canvas draws it, of a big image (8000², 3 bands, tiled
DEFLATE with overviews; 16 and 8 bits), for each way of drawing it (QGIS 標準 / 速い描画 / 画像補正 with DRA), each
zoom (map pixel / image pixel: 2 = zoomed out … 0.1 = ×10), each interpolation (最近傍 / Lagrange 4 点 / 6 点): the
median of `--views` views (each moved a little, after one not counted). Then the first drawing of an image just
opened (a new layer, zoomed to the whole image as the catalog opens it, and zoomed in ×4).

    QT_QPA_PLATFORM=offscreen python3 scripts/lagrange_bench.py [--folder DIR] [--views 5] [--out result.json]

The images are made in `--folder` once (about 400 MB and a minute for the 16-bit one) and kept there.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsApplication, QgsMapRendererParallelJob, QgsMapSettings, QgsProject, QgsRasterLayer, QgsRectangle,
)
from qgis.PyQt.QtCore import QSize  # noqa: E402

gdal.UseExceptions()
W, H = 1700, 1073
SIZE = 8000
PIXEL = 0.5
ZOOMS = [2.0, 1.0, 0.9, 0.75, 2 / 3, 0.5, 0.25, 0.1]
METHODS = ["nearest", "lagrange4", "lagrange6"]
WAYS = ["qgis", "fast", "enhance"]
DRA = {"method": "percentClip", "lowPercent": 1, "highPercent": 1, "linked": False}


def make_image(path: str, gdal_type: int, top: int) -> None:
    """A scene-like image: smooth shapes, edges and noise, so the colours vary as a satellite image's do."""
    if os.path.exists(path):
        return
    ds = gdal.GetDriverByName("GTiff").Create(path, SIZE, SIZE, 3, gdal_type,
                                              ["TILED=YES", "COMPRESS=DEFLATE", "BLOCKXSIZE=512", "BLOCKYSIZE=512"])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((400000, PIXEL, 0, 3900000, 0, -PIXEL))
    rng = np.random.default_rng(1)
    xs = np.arange(SIZE)
    for y0 in range(0, SIZE, 512):
        ys = np.arange(y0, min(SIZE, y0 + 512))[:, None]
        base = np.sin(xs[None, :] / 37.0) * np.cos(ys / 23.0) * 0.3 + 0.4
        blocks = (((xs[None, :] // 40) + (ys // 40)) % 2) * 0.2
        for b in range(3):
            noise = rng.normal(0, 0.05, (len(ys), SIZE))
            v = np.clip(base + blocks + noise + 0.05 * b, 0, 1) * top
            ds.GetRasterBand(b + 1).WriteArray(v.astype(np.uint16 if top > 255 else np.uint8), 0, y0)
    ds.BuildOverviews("AVERAGE", [2, 4, 8, 16, 32])
    ds = None


def render(layer, zoom: float, i: int) -> float:
    s = QgsMapSettings()
    s.setLayers([layer])
    s.setDestinationCrs(layer.crs())
    s.setOutputSize(QSize(W, H))
    px = PIXEL * zoom
    cx, cy = 400000 + SIZE * PIXEL * 0.4 + i * 37.3 * px, 3900000 - SIZE * PIXEL * 0.45 - i * 23.1 * px
    s.setExtent(QgsRectangle(cx - W * px / 2, cy - H * px / 2, cx + W * px / 2, cy + H * px / 2))
    job = QgsMapRendererParallelJob(s)
    t = time.perf_counter()
    job.start()
    job.waitForFinished()
    return (time.perf_counter() - t) * 1000


def set_way(layer, way: str, method: str) -> None:
    from mikage.core.enhance import Pipeline
    from mikage.qgis_io import enhance_renderer, fast_draw, lagrange

    lagrange.set_method(method)
    enhance_renderer.remove(layer)
    fast_draw.unwrap(layer)
    if way == "enhance":
        enhance_renderer.apply(layer, enhance_renderer.EnhanceSettings(bands=(1, 2, 3),
                                                                      pipeline=Pipeline().add("autoStretch", DRA).to_json()))
        return
    fast_draw.set_on(way == "fast")
    fast_draw.place(layer)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--folder", default=os.path.join(tempfile.gettempdir(), "mikage-lagrange-bench"))
    ap.add_argument("--views", type=int, default=5)
    ap.add_argument("--out", default="")
    ap.add_argument("--ways", default=",".join(WAYS))
    ap.add_argument("--bits", default="16,8")
    ap.add_argument("--zooms", default="", help="map px / image px, comma separated (default: %s)" % ZOOMS)
    ap.add_argument("--threshold", type=float, default=0.0, help="interpolate from this magnification (default: MIKAGE's)")
    ap.add_argument("--no-first", action="store_true", help="skip the first drawings of an image just opened")
    args = ap.parse_args()
    zooms = [float(z) for z in args.zooms.split(",")] if args.zooms else ZOOMS
    os.makedirs(args.folder, exist_ok=True)
    app = QgsApplication([], False)
    app.initQgis()
    from mikage.qgis_io import fast_draw, lagrange

    before = (fast_draw.on(), lagrange.method())
    if args.threshold:
        lagrange.THRESHOLD = args.threshold
    results = {"map": [W, H], "cores": os.cpu_count(), "draws": [], "first": []}
    try:
        for bits in [int(b) for b in args.bits.split(",")]:
            path = os.path.join(args.folder, f"scene{bits}.tif")
            make_image(path, gdal.GDT_UInt16 if bits == 16 else gdal.GDT_Byte, 4000 if bits == 16 else 255)
            layer = QgsRasterLayer(path, f"scene{bits}")
            QgsProject.instance().addMapLayer(layer)
            for way in args.ways.split(","):
                for zoom in zooms:
                    row = {"bits": bits, "way": way, "zoom": zoom}
                    for method in METHODS:
                        set_way(layer, way, method)
                        times = [render(layer, zoom, i) for i in range(args.views + 1)][1:]
                        row[method] = round(statistics.median(times), 1)
                    results["draws"].append(row)
                    print(f"{bits:2} bit {way:8} map px {zoom:5.3f} × image px: "
                          + "  ".join(f"{m} {row[m]:6.1f} ms" for m in METHODS), flush=True)
            # Just opened: a new layer each time, zoomed to the whole image (as the catalog opens it) and in ×4.
            for way in ([] if args.no_first else args.ways.split(",")):
                for method in METHODS:
                    row = {"bits": bits, "way": way, "method": method}
                    for name, zoom in (("whole", SIZE / W * 1.05), ("x4", 0.25)):
                        fresh = QgsRasterLayer(path, "fresh")
                        QgsProject.instance().addMapLayer(fresh)
                        set_way(fresh, way, method)
                        row[name] = round(render(fresh, zoom, 0), 1)
                        QgsProject.instance().removeMapLayer(fresh.id())
                    results["first"].append(row)
                    print(f"{bits:2} bit {way:8} opened, {method:9}: whole {row['whole']:6.1f} ms, ×4 {row['x4']:6.1f} ms",
                          flush=True)
            QgsProject.instance().removeMapLayer(layer.id())
    finally:
        fast_draw.set_on(before[0])
        lagrange.set_method(before[1])
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)
    app.exitQgis()


if __name__ == "__main__":
    main()
