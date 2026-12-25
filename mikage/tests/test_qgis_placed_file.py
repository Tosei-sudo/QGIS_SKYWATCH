"""
Where the dashboards' 表示 parts read an image's file (qgis_io/placed_file.py, core/dash_views/images.py): where
QGIS shows it when opened — 画像の置き直し, the クイック幾何補正 kept for it, an RPC model at its own height, and
the layer's own 位置ずらし while it is open — so a record made on the page's image is where one made on the map
would be: the page's pixel of a place is the layer's (pixel_place).
"""
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer  # noqa: E402

from mikage.core.config import parse_config  # noqa: E402
from mikage.core.dash_views import Views, image_view, obs_flow  # noqa: E402
from mikage.core.dash_views.common import FoundImage, Placed  # noqa: E402
from mikage.core.dash_views.raster import facts, pixel_of, place_of, placed_facts  # noqa: E402
from mikage.core.geo_fix import GeoFix  # noqa: E402
from mikage.qgis_io import geo_fix_io, geo_fix_keeper, placed_file, placement_io, shift_io  # noqa: E402
from mikage.qgis_io.placed_file import PlacedFiles  # noqa: E402
from mikage.qgis_io.pixel_place import placement_of  # noqa: E402
from mikage.tests.test_qgis_geo_fix import files  # noqa: E402,F401
from mikage.tests.test_qgis_placement import W, rpc_tif, turned_tif, where  # noqa: E402
from mikage.ui import dash_views_web  # noqa: E402


@pytest.fixture(autouse=True)
def kept_here(tmp_path, monkeypatch):
    monkeypatch.setattr(placement_io, "default_folder", lambda: str(tmp_path / "placed"))
    monkeypatch.setattr(geo_fix_keeper, "local_path", lambda: str(tmp_path / "image_corrections.json"))
    yield
    QgsProject.instance().removeAllMapLayers()


def context(dem=None):
    config, _ = parse_config({"dem": {"file": dem}} if dem else {})
    return SimpleNamespace(config=config, esri=lambda: None)


def same_place(f, layer, place):
    """The page's pixel at a place is the layer's own, and that pixel is there."""
    mine, own = pixel_of(f, *place), placement_of(layer).pixel(*place)
    assert mine == pytest.approx(own, abs=0.05)
    assert place_of(f, *mine) == pytest.approx(place, abs=1e-6)
    return mine


def test_a_file_gdal_places_in_part_is_read_as_its_layer(tmp_path):
    path = turned_tif(tmp_path / "STRIX_MLA.tif")
    layer = QgsRasterLayer(path, "STRIX_MLA", "gdal")
    placement_io.layers_added([layer])
    shown, note, model, options = PlacedFiles(context()).placed("STRIX", path, "STRIX_MLA.tif")
    assert shown == layer.source() and (note, model, options) == ("", "", ())
    f = placed_facts(Placed(shown))
    assert f.placed == "gcps"
    x, y = where(W - 20, 150)
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY

    p = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem("EPSG:4326"), QgsProject.instance()).transform(QgsPointXY(x, y))
    assert same_place(f, layer, (p.x(), p.y())) == pytest.approx((W - 20, 150), abs=0.1)
    # A file GDAL reads whole, one not there: as it is
    assert PlacedFiles(context()).placed("A", "/none/a.tif", "a.tif")[0] == "/none/a.tif"


def test_an_rpc_model_is_read_at_its_own_height(tmp_path):
    path = rpc_tif(tmp_path / "grd.tif", rpc_turn=25)
    ds = gdal.Open(path, gdal.GA_Update)
    rpc = ds.GetMetadata("RPC")
    # Leaning with the height, 300 m up: at 0 m the image would lie elsewhere.
    samp = rpc["SAMP_NUM_COEFF"].split()
    samp[3] = "0.2"
    ds.SetMetadata({**rpc, "HEIGHT_OFF": "300", "SAMP_NUM_COEFF": " ".join(samp)}, "RPC")
    ds = None
    layer = QgsRasterLayer(path, "grd", "gdal")
    placement_io.layers_added([layer])
    f = placed_facts(Placed(PlacedFiles(context()).placed("GRD", path, "grd.tif")[0]))
    assert f.placed == "rpc" and f.options == ("RPC_HEIGHT=300",)
    same_place(f, layer, (139.703, 35.632))
    box = layer.extent()
    assert f.box == pytest.approx((box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()), abs=3e-4)


def test_the_correction_kept_for_an_image_is_put_on_it(files):  # noqa: F811
    fix = GeoFix("SAR-1", "sar.tif", terrain=True, toward=270.0, incidence=35.0, by="tester", at=5)
    geo_fix_keeper.LocalFixes().save(fix)
    layer = QgsRasterLayer(files.sar, "sar")
    geo_fix_io.apply(layer, fix, files.dem)
    places = PlacedFiles(context(files.dem))
    shown, note, model, options = places.placed("SAR-1", files.sar, "sar.tif")
    assert note == "保存されたクイック幾何補正を反映" and shown != files.sar and model.endswith(".rpc.vrt")
    f = placed_facts(Placed(shown, note, model, options))
    mine = same_place(f, layer, files.centre)
    # The hilltop is not where the file alone says
    assert np.hypot(*np.subtract(mine, pixel_of(facts(files.sar), *files.centre))) > 20
    # Made once
    assert places.placed("SAR-1", files.sar, "sar.tif")[0] == shown
    # Another image's file, an image without an id: as they are
    assert places.placed("SAR-2", files.sar, "sar.tif") == (files.sar, "", "", ())
    assert places.placed("", files.sar, "sar.tif")[0] == files.sar


def test_a_correction_that_cannot_be_read_or_made_is_told(files, monkeypatch):  # noqa: F811
    geo_fix_keeper.LocalFixes().save(GeoFix("SAR-1", "sar.tif", terrain=True, toward=270.0, incidence=35.0))
    places = PlacedFiles(context(files.dem))

    def broken(*_a, **_k):
        raise RuntimeError("DEM の応答なし")

    monkeypatch.setattr(placed_file, "dem_over", broken)
    shown, note, model, _options = places.placed("SAR-1", files.sar, "sar.tif")
    assert shown == files.sar and not model
    assert note == "クイック幾何補正を適用不可（DEM の応答なし）。ファイルの位置情報どおりに表示"
    monkeypatch.setattr(placed_file.LocalFixes, "load", broken)
    assert places.placed("SAR-1", files.sar, "sar.tif")[1].startswith("クイック幾何補正の読み込みに失敗（DEM の応答なし）")


class Env:
    """The 表示 parts' env with one catalog image and QGIS's layers as the plugin lists them."""

    def __init__(self, found, places):
        self.found, self.places = found, places
        self._config, _ = parse_config({})

    def ready(self):
        return None

    def config(self):
        return self._config

    def image(self, image_id):
        return self.found

    def placed(self, image_id, path, file):
        return Placed(*self.places.placed(image_id, path, file))

    def qgis(self, name, value):
        return dash_views_web.LOOKS[name](self, value)


def ask(views, method, path, query=None, body=None):
    status, value = views.handle(method, path, {k: [str(x)] for k, x in (query or {}).items()}, body)
    assert status == 200, value
    return value


def test_an_image_open_in_qgis_is_read_where_its_layer_was_moved(files):  # noqa: F811
    layer = QgsRasterLayer(files.sar, "sar")
    layer.setCustomProperty("satobs/imageId", "SAR-1")
    layer.setCustomProperty("satobs/imageFile", "sub/sar.tif")
    views = Views(Env(FoundImage("SAR-1", [(files.sar, "sub/sar.tif")]), PlacedFiles(context())),
                  parts={"image_view": image_view, "obs_flow": obs_flow})
    lon, lat = files.centre

    def page():
        opened = ask(views, "POST", "/image_view/open", body={"image": "SAR-1"})
        return opened, ask(views, "GET", "/image_view/pixel", {"handle": opened["handle"], "lon": lon, "lat": lat})

    shut, before = page()
    assert shut["note"] == "" and shut["record"] == "SAR-1" and before["file"] == "sub/sar.tif" and before["inside"]
    QgsProject.instance().addMapLayer(layer)
    shift_io.set_shift(layer, 300.0, 0.0)
    opened, after = page()
    assert opened["note"] == "QGIS で開いている画像の位置ずらしを反映" and opened["name"] == "sub/sar.tif"
    assert (after["x"], after["y"]) == pytest.approx(placement_of(layer).pixel(lon, lat), abs=0.02)
    assert before["x"] - after["x"] == pytest.approx(30, abs=0.5)  # 300 m east: 30 pixels of 10 m
    # The same by its layer; and corrected on top of it, the file's own pixel still
    by_layer = ask(views, "POST", "/image_view/open", body={"layer": layer.id()})
    assert (by_layer["note"], by_layer["record"], by_layer["box"]) == (opened["note"], "SAR-1", opened["box"])
    geo_fix_io.apply(layer, GeoFix("SAR-1", "sub/sar.tif", terrain=True, toward=270.0, incidence=35.0), files.dem)
    opened, after = page()
    assert opened["note"] == "QGIS で開いている画像の位置ずらし・クイック幾何補正を反映"
    assert (after["x"], after["y"]) == pytest.approx(placement_of(layer).pixel(lon, lat), abs=0.02) and after["inside"]
    # A record's chip is cut there too
    picture = ask(views, "GET", "/obs_flow/chip", {"image": "SAR-1", "lon": lon, "lat": lat, "file": "sub/sar.tif", "px": after["x"], "py": after["y"]})
    assert picture.kind == "image/png"
