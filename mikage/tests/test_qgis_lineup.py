"""
「自動位置補正」 in the 観測記録 dock (tsudo 2026-12-05): the image moved (位置ずらし)
under the things carried from the image before, by the offset of its AI results'
arrangement, else its texture against the image before, else the basemap (a map's
outlines against the image's edges); the records carried stay, those put on it by
hand move with it when the person says; 「元に戻す」 takes it all back.
"""
import re

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsSettings, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtWidgets import QMessageBox, QPushButton  # noqa: E402

from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings, shift_io  # noqa: E402
from mikage.qgis_io.basemap_layer import PROPERTY as BASE_MAP  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402

STEP = 0.0001
WEST, NORTH = 139.60, 35.70
#: d2's file puts it this far east of the ground (4 pixels, about 36 m).
OFF = 4 * STEP
COLOURS = np.array([[242, 239, 233], [170, 211, 223], [217, 208, 201], [255, 255, 255]], np.uint8)


def ground(n=600, seed=3):
    """The ground: 0 land, 1 water (the west), 2 buildings, 3 roads."""
    rng = np.random.default_rng(seed)
    lab = np.zeros((n, n), np.int32)
    lab[:, : n // 6] = 1
    for _ in range(260):
        x, y = rng.integers(n // 6 + 4, n - 30), rng.integers(0, n - 30)
        lab[y:y + rng.integers(6, 26), x:x + rng.integers(6, 26)] = 2
    for _ in range(7):
        y = rng.integers(0, n - 3)
        lab[y:y + 3, n // 6:] = 3
        x = rng.integers(n // 6, n - 3)
        lab[:, x:x + 3] = 3
    return lab


def photo(lab, seed):
    rng = np.random.default_rng(seed)
    base = np.array([90.0, 30.0, 160.0, 70.0])[lab] + rng.normal(0, 12, lab.shape)
    return np.clip(base, 0, 255).astype(np.uint8)


def _srs():
    s = osr.SpatialReference()
    s.ImportFromEPSG(4326)
    return s.ExportToWkt()


def write(path, values, west, north, day=None):
    bands = values.shape[2] if values.ndim == 3 else 1
    ds = gdal.GetDriverByName("GTiff").Create(str(path), values.shape[1], values.shape[0], bands, gdal.GDT_Byte)
    ds.SetGeoTransform([west, STEP, 0, north, 0, -STEP])
    ds.SetProjection(_srs())
    if day is not None:
        ds.SetMetadataItem("ACQUISITION_START_TIME", f"2026-10-0{day}T01:00:00Z")
    for b in range(bands):
        ds.GetRasterBand(b + 1).WriteArray(values[..., b] if bands > 1 else values)
    ds = None
    return str(path)


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    from mikage.tests.qgis_fakes import FakeIface

    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    monkeypatch.setattr(shift_io, "shifts_folder", lambda: str(tmp_path))
    lab = ground()
    crop = (slice(100, 500), slice(100, 500))
    west, north = WEST + 100 * STEP, NORTH - 100 * STEP
    d1 = write(tmp_path / "d1.tif", photo(lab, 1)[crop], west, north, 1)
    # d2 the same ground a day later, its file placed 4 pixels east of it.
    d2 = write(tmp_path / "d2.tif", photo(lab, 2)[crop], west + OFF, north, 2)
    iface = FakeIface()
    p = small_plugin(iface, Observations)
    p.initGui()
    layers = [QgsRasterLayer(d1, "d1"), QgsRasterLayer(d2, "d2")]
    QgsProject.instance().addMapLayers(layers)
    iface.canvas.setDestinationCrs(layers[0].crs())
    iface.canvas.setLayers(layers)
    iface.canvas.setExtent(layers[0].extent())
    dock = p.api.observation_dock
    dock.show()
    yield p, iface, dock, layers, tmp_path, lab
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


SHIPS = [(139.625 + 0.004 * (k % 4), 35.665 - 0.004 * (k // 4)) for k in range(8)]


def _record(dock, lon, lat, name):
    dock.set_active(True)
    dock.map_clicked(lon, lat, None)
    dock.object_input.setText(name)
    dock.kind_input.setText("船舶")
    dock.submit()


def _carried_into_d2(dock):
    dock.refresh_images()
    for k, (lon, lat) in enumerate(SHIPS):
        _record(dock, lon, lat, f"船{k}")
    dock.step(1)
    assert dock.book.current.id == "d2.tif"
    dock.carry_all()
    assert len(dock.book.here()) == len(SHIPS)


def _ai_layer(places):
    layer = QgsVectorLayer("Point?crs=EPSG:4326&field=image_id:string&field=class:string", "物体検出 d2", "memory")
    features = []
    for lon, lat in places:
        f = QgsFeature(layer.fields())
        f.setAttributes(["d2.tif", "船舶"])
        f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(lon, lat)))
        features.append(f)
    layer.dataProvider().addFeatures(features)
    QgsProject.instance().addMapLayer(layer)
    return layer


def _undo(iface):
    widget = iface.messageBar().items()[-1]
    [button] = [b for b in widget.findChildren(QPushButton) if b.text() == "元に戻す"]
    button.click()


def test_the_ai_results_arrangement_moves_the_image_and_a_record_put_on_it_by_hand_and_it_is_taken_back(plugin, monkeypatch):
    p, iface, dock, layers, tmp_path, _lab = plugin
    book = dock.book
    _carried_into_d2(dock)
    # On d2 the AI found 6 of the 8 ships where d2 shows them (36 m east), and 2 things that are not.
    _ai_layer([(lon + OFF, lat) for lon, lat in SHIPS[:6]] + [(139.64, 35.63), (139.65, 35.62)])
    # A boat drawn on d2 as it shows now.
    _record(dock, 139.633, 35.652, "はしけ")
    boat = next(o for o in book.here() if o.object_name == "はしけ")
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append(box.text()) or QMessageBox.StandardButton.Yes)
    assert dock.lineup_button.isVisibleTo(dock)
    dock.auto_lineup()
    dx, dy = shift_io.get_shift(layers[1])
    assert dx == pytest.approx(-OFF, abs=STEP * 0.3) and dy == pytest.approx(0, abs=STEP * 0.3)
    assert dock.status.text() == "自動位置補正: 西 36 m・北 0 m｜補正基準: AI 結果（一致 6/8）"
    # The carried records stay where the ships stood; the boat moved with the picture.
    assert sorted((round(o.lon, 6), round(o.lat, 6)) for o in book.here() if o.object_name != "はしけ") == sorted(
        (round(lon, 6), round(lat, 6)) for lon, lat in SHIPS)
    assert asked == ["この画像に手動で置いた記録 1 件（自分 1 件、他の人 0 件）。画像と一緒に移動しますか？"]
    assert book.record(boat.id).lon == pytest.approx(boat.lon - OFF, abs=STEP * 0.3)
    assert book.record(boat.id).lat == pytest.approx(boat.lat, abs=1e-9)
    assert shift_io.get_shift(layers[0]) == (0.0, 0.0)
    # 「元に戻す」: d2 where its file puts it, the boat where it was.
    _undo(iface)
    assert shift_io.get_shift(layers[1]) == (0.0, 0.0)
    assert (book.record(boat.id).lon, book.record(boat.id).lat) == (boat.lon, boat.lat)
    assert dock.status.text() == "自動位置補正を取り消し（画像 1 枚・記録 1 件）"


def test_without_ai_results_the_image_before_says_it(plugin):
    p, iface, dock, layers, tmp_path, _lab = plugin
    _carried_into_d2(dock)
    dock.auto_lineup()
    dx, dy = shift_io.get_shift(layers[1])
    assert dx == pytest.approx(-OFF, abs=STEP * 0.3) and dy == pytest.approx(0, abs=STEP * 0.3)
    assert re.fullmatch(r"自動位置補正: 西 3[567] m・北 0 m｜補正基準: 前の画像", dock.status.text()), dock.status.text()


def test_the_basemap_last_a_maps_outlines_against_the_images_edges(plugin, monkeypatch):
    p, iface, dock, layers, tmp_path, lab = plugin
    _carried_into_d2(dock)
    # The image before not open: nothing to compare with but the basemap (a drawn map of the ground, flat colours).
    from mikage.qgis_io import lineup_io

    monkeypatch.setattr(lineup_io, "previous_image", lambda things, image_id: "")
    dock.auto_lineup()
    assert shift_io.get_shift(layers[1]) == (0.0, 0.0)
    assert dock.status.text() == "補正なし: AI 結果なし"
    base = QgsRasterLayer(write(tmp_path / "map.tif", COLOURS[lab], WEST, NORTH), "地図")
    base.setCustomProperty(BASE_MAP, "osm")
    QgsProject.instance().addMapLayer(base)
    dock.auto_lineup()
    dx, dy = shift_io.get_shift(layers[1])
    assert dx == pytest.approx(-OFF, abs=STEP * 0.3) and dy == pytest.approx(0, abs=STEP * 0.3)
    assert re.fullmatch(r"自動位置補正: 西 3[567] m・北 0 m｜補正基準: 背景地図", dock.status.text()), dock.status.text()
    # Pressed again: lined up already.
    dock.auto_lineup()
    assert dock.status.text() == "自動位置補正: ずれなし（1 m 未満）｜補正基準: 背景地図"


def test_nothing_to_go_by_leaves_the_image(plugin):
    p, iface, dock, layers, tmp_path, _lab = plugin
    dock.refresh_images()
    dock.step(1)
    assert not dock.lineup_button.isVisibleTo(dock)
    dock.auto_lineup()
    assert dock.status.text() == "補正なし: 前後の画像の対象物なし"
    assert shift_io.get_shift(layers[1]) == (0.0, 0.0)
