"""
The help's pictures of 観測記録 with AI results, from the real dock and map canvas with made-up images and results:
images/obs-ai.png (the map over the dock) and images/obs-ai-check.png (the window of 「点検して完了」 with what goes 継続). Unlike make_shots.py it needs no QGIS window, only its Python:

    QT_QPA_PLATFORM=offscreen /usr/bin/python3 scripts/help_shots/obs_ai.py [the folder to write in]
"""
import json
import math
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from qgis.testing import start_app  # noqa: E402

APP = start_app()

import numpy as np  # noqa: E402
from osgeo import gdal, osr  # noqa: E402
from PIL import Image  # noqa: E402
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject, QgsRasterLayer, QgsRectangle, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QEventLoop, QRect, QTimer  # noqa: E402
from qgis.PyQt.QtGui import QColor, QPainter, QPixmap  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.ai import Ai  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.catalog_io import CATALOG_URL  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "mikage" / "help" / "images"
WEST, SOUTH, PIXEL = 139.70, 35.60, 0.00001  # (about 1 m a pixel)
COLUMNS, ROWS = 1900, 700
#: As wide as the help shows a picture (test_qgis_help.py), the map over the dock.
WIDTH, MAP, DOCK = 760, 250, 660

RESULTS = "https://example.com/arcgis/rest/services/AI/FeatureServer/0"
CATALOG = "https://example.com/arcgis/rest/services/Catalog/FeatureServer/0"

#: The first image's ships: name, column, row, length, width (pixels), heading.
SHIPS = [("第一丸", 170, 205, 120, 20, 90), ("第二丸", 500, 205, 95, 17, 90), ("第三丸", 830, 205, 110, 20, 90), ("第五丸", 1160, 205, 130, 22, 90),
         ("第六丸", 420, 480, 90, 16, 35), ("第七丸", 1190, 500, 150, 24, 120), ("第八丸", 1500, 390, 80, 15, 60)]
GONE = "第六丸"
#: The second image's others, and each result's score in the order of its ships.
NEW = [(1500, 205, 100, 18, 90), (830, 500, 70, 13, 200)]
SCORES = [0.96, 0.93, 0.97, 0.91, 0.94, 0.62, 0.88, 0.71]


def lonlat(column: float, row: float) -> tuple[float, float]:
    return WEST + column * PIXEL, SOUTH + (ROWS - row) * PIXEL


def ring(c: float, r: float, length: float, width: float, heading: float) -> list[list[float]]:
    a = math.radians(heading)
    ux, uy = math.sin(a), -math.cos(a)
    at = [lonlat(c + s * ux * length / 2 - t * uy * width / 2, r + s * uy * length / 2 + t * ux * width / 2)
          for s, t in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
    return [list(p) for p in (*at, at[0])]


def draw_image(path: Path, ships: list, when: str) -> None:
    """The sea with a quay to the north, the ships in it."""
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:ROWS, 0:COLUMNS]
    base = 46 + 6 * np.sin(x / 37 + y / 53) + rng.normal(0, 3, (ROWS, COLUMNS))
    base[y < 170] = 118 + rng.normal(0, 3, int((y < 170).sum()))
    base[y < 60] = 92 + rng.normal(0, 5, int((y < 60).sum()))
    for c, r, length, width, heading in ships:
        a = math.radians(heading)
        along, across = (x - c) * math.sin(a) - (y - r) * math.cos(a), (x - c) * math.cos(a) + (y - r) * math.sin(a)
        hull = (abs(across) < width / 2 * np.clip((length / 2 - along) / (length * 0.18), 0, 1)) & (abs(along) < length / 2)
        base[hull] = 168 + rng.normal(0, 7, int(hull.sum()))
    ds = gdal.GetDriverByName("GTiff").Create(str(path), COLUMNS, ROWS, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((WEST, PIXEL, 0, SOUTH + ROWS * PIXEL, 0, -PIXEL))
    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    ds.SetProjection(wgs84.ExportToWkt())
    ds.GetRasterBand(1).WriteArray(np.clip(base, 0, 255).astype(np.uint8))
    ds.SetMetadata({"ACQUISITION_DATETIME": when, "TIFFTAG_DATETIME": when})
    ds.FlushCache()


def save(picture: QPixmap, folder: Path, name: str) -> None:
    """Kept in 256 colours, as the others (make_shots.py)."""
    picture.save(str(folder / name))
    Image.open(folder / name).convert("RGB").quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(OUT / name, optimize=True)


def spin(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def main() -> None:
    folder = Path(tempfile.mkdtemp())
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(folder / "local.gpkg"))
    fields = {"imageId": "IMAGE_ID", "class": "CLS", "score": "SCORE", "id": "DET_ID", "heading": "HEADING"}
    config = {"aiResultSources": [{"label": "船舶検出", "url": RESULTS, "fields": fields, "kinds": {"ship": "船舶"}}]}
    (folder / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(folder / "config.json"))
    fake = FakeEsri()
    PluginContext.esri = lambda self: EsriClient(fake)
    text, number = "esriFieldTypeString", "esriFieldTypeDouble"
    results = fake.add_layer(RESULTS, FakeLayer({"IMAGE_ID": text, "CLS": text, "SCORE": number, "DET_ID": text, "HEADING": number}, "esriGeometryPolygon"))
    rng = np.random.default_rng(5)
    second = [(c + int(rng.integers(-9, 9)), r + int(rng.integers(-3, 3)), *rest) for n, c, r, *rest in SHIPS if n != GONE] + NEW
    for i, (ship, score) in enumerate(zip(second, SCORES), 1):
        results.add({"IMAGE_ID": "20261224_PORT_02", "CLS": "ship", "SCORE": score, "DET_ID": f"d{i}", "HEADING": ship[4]},
                    {"rings": [ring(*ship)], "spatialReference": {"wkid": 4326}})

    iface = FakeIface()
    plugin = small_plugin(iface, Ai, Observations)
    plugin.initGui()
    dock, canvas, project = plugin.api.observation_dock, iface.mapCanvas(), QgsProject.instance()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    canvas.setDestinationCrs(project.crs())
    canvas.setParent(None)
    canvas.setMinimumSize(WIDTH, MAP)
    canvas.resize(WIDTH, MAP)
    canvas.show()
    dock.setFloating(True)
    dock.show()

    def opened(name: str, ships: list, when: str) -> QgsRasterLayer:
        draw_image(folder / f"{name}.tif", ships, when)
        layer = QgsRasterLayer(str(folder / f"{name}.tif"), name)
        layer.setCustomProperty(IMAGE_ID, name)
        layer.setCustomProperty(CATALOG_URL, CATALOG)
        project.addMapLayer(layer)
        iface.setActiveLayer(layer)
        assert wait_for(lambda: dock.book.current is not None and dock.book.current.id == name)
        return layer

    opened("20261223_PORT_01", [s[1:] for s in SHIPS], "2026-12-23T01:10:00Z")
    for name, c, r, length, width, heading in SHIPS:
        dock.book.add(*lonlat(c, r), object=name, kind="船舶", activity="停泊" if r < 300 else "航行", length=length * 0.95, heading=heading, width=width)
    layer = opened("20261224_PORT_02", second, "2026-12-24T01:12:00Z")
    assert wait_for(lambda: len(dock.ai_part.feed.rows) == len(second) and dock.ai_part.feed.version == dock.ai_part.ai_drawn)
    dock.say("")
    canvas.setLayers([*dock.ai_part.feed.layers, layer])
    to_map = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), project.crs(), project)
    canvas.setExtent(to_map.transformBoundingBox(QgsRectangle(*lonlat(40, 620), *lonlat(1850, 60))))
    canvas.refresh()
    dock.resize(WIDTH, DOCK)
    spin(1500)
    dock.view_part.render()
    spin(500)
    out = QPixmap(WIDTH, MAP + 10 + DOCK)
    out.fill(QColor("white"))
    painter = QPainter(out)
    painter.drawPixmap(0, 0, canvas.grab(QRect(0, 0, WIDTH, MAP)))
    painter.drawPixmap(0, MAP + 10, dock.grab())
    painter.end()
    save(out, folder, "obs-ai.png")

    # 「点検して完了」 where the settings file has the surest matches 継続 with it.
    (folder / "config.json").write_text(json.dumps({**config, "aiContinuation": {"checkScore": 0.9}}, ensure_ascii=False), encoding="utf-8")
    plugin.context.reload()
    assert wait_for(lambda: len(dock.ai_part.feed.rows) == len(second) and not dock.ai_part.feed.reading and dock.ai_part.feed.version == dock.ai_part.ai_drawn)
    dialog = dock.ownership_part.show_check(SimpleNamespace(image_id="20261224_PORT_02", image_name="20261224_PORT_02", label="20261224_PORT_02"))
    dialog.resize(640, 460)
    dialog.matches.setCurrentRow(0)
    spin(300)
    save(dialog.grab(), folder, "obs-ai-check.png")


if __name__ == "__main__":
    main()
    os._exit(0)  # (QGIS's own clean-up at exit is not needed here)
