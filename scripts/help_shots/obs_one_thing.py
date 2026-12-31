"""
The help's picture of 同じ名前・二重の記録を防ぐ (images/obs-one-thing.png), from the real dock: the hint under 「対象物」 for a
name written another way, and the questions about a thing's 大分類 and about a second record on an image. Needs no QGIS
window, only its Python (as obs_ai.py):

    QT_QPA_PLATFORM=offscreen /usr/bin/python3 scripts/help_shots/obs_one_thing.py [the folder to write in]
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from PIL import Image  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QEventLoop, QTimer  # noqa: E402
from qgis.PyQt.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from qgis.PyQt.QtWidgets import QMessageBox  # noqa: E402

from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "mikage" / "help" / "images"
SHIP, PLANE = "船舶 > 護衛艦", "航空機 > 哨戒機"
WIDTH = 760


def spin(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def picture(path: Path, when: str) -> QgsRasterLayer:
    ds = gdal.GetDriverByName("GTiff").Create(str(path), 20, 20, 1, gdal.GDT_Byte)
    ds.SetGeoTransform([139.6, 0.01, 0, 35.7, 0, -0.01])
    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    ds.SetProjection(wgs84.ExportToWkt())
    ds.SetMetadataItem("ACQUISITION_START_TIME", when)
    ds.GetRasterBand(1).Fill(100)
    ds = None
    return QgsRasterLayer(str(path), path.stem)


def main() -> None:
    folder = Path(tempfile.mkdtemp())
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(folder / "local.gpkg"))
    settings.set_recorder("田中")
    iface = FakeIface()
    plugin = small_plugin(iface, Observations)
    plugin.initGui()
    layers = [picture(folder / f"2026112{d}_PORT.tif", f"2026-11-2{d}T01:10:00Z") for d in (0, 1)]
    QgsProject.instance().addMapLayers(layers)
    iface.canvas.setDestinationCrs(layers[0].crs())
    iface.canvas.setLayers(layers)
    iface.canvas.setExtent(layers[0].extent())
    dock = plugin.api.observation_dock
    dock.setFloating(True)
    dock.resize(WIDTH, 900)
    dock.show()
    offer(dock.book, SHIP, PLANE)
    dock.book.add(139.7, 35.6, object="DDH-183", kind=SHIP, activity="停泊")
    dock.images_part.step(1)
    dock.modes_part.set_active(True)
    dock.map_input_part.map_clicked(139.71, 35.6, None)
    dock.form_part.object_input.setText("ｄｄｈ 183")
    dock.form_part.object_typed()
    spin(300)
    asked = []

    def shot(box: QMessageBox) -> int:
        box.setMinimumWidth(WIDTH - 40)
        box.show()
        spin(200)
        asked.append(box.grab())
        next(b for b in box.buttons() if b is box.defaultButton()).click()
        return 0

    QMessageBox.exec = shot
    form = dock.form_part.form.grab()
    dock.form_part.submit()
    # The same thing again on this image; then its record given another 大分類.
    dock.map_input_part.map_clicked(139.72, 35.6, None)
    dock.form_part.object_input.setText("DDH-183")
    dock.form_part.object_typed()
    dock.form_part.submit()
    dock.form_part.close_form()
    dock.records_part.open_record(dock.book.here()[0])
    dock.form_part.choose_kind(PLANE.split(" > "))
    dock.form_part.submit()
    twice, across = asked
    form = form.copy(0, 0, form.width(), min(form.height(), 232))
    parts = [form, across, twice]
    out = QPixmap(WIDTH, sum(p.height() for p in parts) + 12 * (len(parts) - 1))
    out.fill(QColor("white"))
    painter, y = QPainter(out), 0
    for p in parts:
        painter.drawPixmap(0, y, p)
        y += p.height() + 12
    painter.end()
    name = "obs-one-thing.png"
    out.save(str(folder / name))
    Image.open(folder / name).convert("RGB").quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(OUT / name, optimize=True)


if __name__ == "__main__":
    main()
    os._exit(0)  # (QGIS's own clean-up at exit is not needed here)
