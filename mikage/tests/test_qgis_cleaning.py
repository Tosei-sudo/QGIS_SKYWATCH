"""
クリーニング（光学） in QGIS (qgis_io/cleaning.py, ui/cleaning_box.py): drawn from about 1:1 on, parts and tiles meeting,
the image itself zoomed out, the tiles kept, statistics the image's own, called off between tiles, without ONNX Runtime
the image as before; the dock's group and the toolbar's check, not for SAR and IR; the network the plugin carries.
"""
import os

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRasterBlockFeedback, QgsRasterLayer, QgsRectangle  # noqa: E402

from mikage.core.enhance import Pipeline  # noqa: E402
from mikage.core.enhance import cleaning as arithmetic  # noqa: E402
from mikage.qgis_io import ai_runtime, cleaning  # noqa: E402
from mikage.qgis_io import enhance_renderer as er  # noqa: E402
from mikage.qgis_io.obs_images import SATELLITE  # noqa: E402
from mikage.tests.test_cleaning import enlarge  # noqa: E402

gdal.UseExceptions()
ON = {"strength": 1.0, "finish": False}
FULL = {"strength": 1.0, "finish": True}
DRA = Pipeline().add("autoStretch", {"method": "percentClip", "lowPercent": 1, "highPercent": 1, "linked": False})


class Network:
    """Stands for the network: how often it ran, and what it makes (the picture bilinear, brighter by `lift`)."""

    def __init__(self, lift=0.0):
        self.runs, self.lift = 0, lift

    def __call__(self, x):
        self.runs += 1
        return enlarge(x) + np.float32(self.lift)


@pytest.fixture
def network(monkeypatch):
    made = Network()
    monkeypatch.setattr(cleaning, "_network", lambda: made)
    monkeypatch.setattr(cleaning, "check", lambda: None)
    monkeypatch.setattr(cleaning, "_failed", None)
    cleaning.forget()
    yield made
    cleaning.forget()
    QgsProject.instance().clear()


def image(path, bands=3, size=(600, 500), sixteen=False, metadata=None):
    """A GeoTIFF of soft shapes with a black border on the left, in UTM 54N, 2.5 m."""
    w, h = size
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    ds = gdal.GetDriverByName("GTiff").Create(str(path), w, h, bands, gdal.GDT_UInt16 if sixteen else gdal.GDT_Byte)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((400000, 2.5, 0, 3900000, 0, -2.5))
    for k, v in (metadata or {}).items():
        ds.SetMetadataItem(k, v)
    for b in range(bands):
        a = 120 + 60 * np.sin(x / (25 + b)) * np.cos(y / (31 - b))
        a[:, :40] = 0
        ds.GetRasterBand(b + 1).WriteArray((a * 16 if sixteen else a).round().astype(np.uint16 if sixteen else np.uint8))
        ds.GetRasterBand(b + 1).SetNoDataValue(0)
    ds = None
    layer = QgsRasterLayer(str(path), os.path.basename(str(path)))
    assert layer.isValid()
    return layer


def settings(clean, pipeline=None, bands=(1, 2, 3), **more):
    return er.EnhanceSettings(bands=bands, pipeline=(pipeline or Pipeline()).to_json(), clean=clean, **more)


def drawn(renderer, x, y, w, h, scale, feedback=None):
    """`w` × `h` map pixels from the image pixel (x, y) on, an image pixel `scale` of them: H × W × 4 bytes B, G, R, A."""
    m = 2.5 / scale
    left, top = 400000 + x * 2.5, 3900000 - y * 2.5
    block = renderer.block(1, QgsRectangle(left, top - h * m, left + w * m, top), w, h, feedback)
    return np.frombuffer(bytes(block.data()), dtype=np.uint8).reshape(h, w, 4).astype(int)


@pytest.mark.parametrize("scale", (0.95, 1, 1.5, 2, 4.3))
@pytest.mark.parametrize("sixteen", (False, True))
def test_from_one_to_one_on_the_map_shows_the_network_s_picture(tmp_path, network, scale, sixteen):
    layer = image(tmp_path / "a.tif", sixteen=sixteen)
    r = er.apply(layer, settings(None))
    plain = drawn(r, 20, 30, 400, 300, scale)
    r = er.apply(layer, settings(ON))
    clean = drawn(r, 20, 30, 400, 300, scale)
    assert network.runs > 0
    # The fake only enlarges: the same picture (soft shapes), in its place, transparent where the image has nothing
    # (its border is at the image's column 40; interpolating, a few map pixels beside it differ).
    inside = int(np.ceil((20 + 4) * scale))
    assert (clean[:, inside:, 3] == 255).all() and not clean[:, :int((20 - 4) * scale)].any()
    assert abs(clean - plain)[:, inside:].max() <= 5
    assert abs((plain[..., 3] == 255).mean() - (clean[..., 3] == 255).mean()) < 0.01
    assert not clean[clean[..., 3] == 0].any()


@pytest.mark.parametrize("options", (ON, FULL, {"strength": 0.4, "finish": True}))
@pytest.mark.parametrize("sharpen", (False, True))
def test_parts_of_a_drawing_meet(tmp_path, network, options, sharpen):
    layer = image(tmp_path / "a.tif")
    p = Pipeline().add("sharpen", {"amount": 1, "radius": 1.5}) if sharpen else Pipeline()
    r = er.apply(layer, settings(options, p))
    for scale in (1, 3):
        whole = drawn(r, 200, 210, 160, 120, scale)
        left = drawn(r, 200, 210, 60 * scale, 120, scale)[:, :160]
        assert abs(whole[:, :left.shape[1]] - left).max() <= 1
        right = drawn(r, 200 + 20, 210 + 10, 160 - 20 * scale, 120 - 10 * scale, scale)
        assert abs(whole[10 * scale:, 20 * scale:] - right).max() <= 1


def test_the_edge_of_the_image_is_not_darkened_by_what_lies_beyond(tmp_path, network):
    layer = image(tmp_path / "a.tif")
    r = er.apply(layer, settings(FULL))
    out = drawn(r, 560, 460, 100, 100, 1)
    assert (out[:40, :40, 3] == 255).all() and not out[41:].any() and not out[:, 41:].any()
    er.apply(layer, settings(None))
    plain = drawn(er.enhance_renderer(layer), 560, 460, 100, 100, 1)
    assert abs(out[:39, :39, :3] - plain[:39, :39, :3]).max() < 25


def test_zoomed_out_and_where_it_does_not_apply_the_image_is_drawn_as_it_is(tmp_path, network):
    network.lift = 0.3
    layer = image(tmp_path / "a.tif")
    r = er.apply(layer, settings(None))
    plain = {scale: drawn(r, 60, 30, 200, 200, scale) for scale in (0.5, 0.8, 1, 2)}
    r = er.apply(layer, settings(FULL))
    for scale in (0.5, 0.8):
        assert np.array_equal(drawn(r, 60, 30, 200, 200, scale), plain[scale])
    assert network.runs == 0
    # 「クリーニング前」 held down, the settings file's `rasterSpeed.cleaning` false, colour classes, クイックパンシャープン.
    r.state.before = True
    assert np.array_equal(drawn(r, 60, 30, 200, 200, 2), plain[2])
    r.state.before = False
    cleaning.set_on(False)
    try:
        assert np.array_equal(drawn(r, 60, 30, 200, 200, 1), plain[1]) and not r.cleaned()
    finally:
        assert cleaning.set_on(True)
    assert r.cleaned()
    r.state.pan = object()
    assert not r.cleaned()
    r.state.pan = None
    classes = {"classes": {"kind": "exact", "classes": [{"value": 1, "color": [255, 0, 0]}]}}
    assert not er.EnhanceRenderer(layer.dataProvider(), settings(FULL, bands=(1,), color=classes)).cleaned()
    assert network.runs == 0
    assert drawn(r, 60, 30, 200, 200, 2)[..., :3].mean() > plain[2][..., :3].mean() + 20


def test_tiles_are_made_once_and_follow_the_bands_and_go_with_the_layer(tmp_path, network):
    layer = image(tmp_path / "a.tif")
    r = er.apply(layer, settings(FULL))
    drawn(r, 60, 30, 170, 200, 1)
    first = network.runs
    assert first == len(cleaning._tiles) and first <= 6
    drawn(r, 70, 40, 160, 180, 2)
    er.apply(layer, settings({"strength": 0.5, "finish": False}, DRA))
    drawn(r, 60, 30, 170, 200, 1)
    assert network.runs == first
    er.apply(layer, settings(FULL, bands=(3, 2, 1)))
    drawn(r, 60, 30, 170, 200, 1)
    assert network.runs == 2 * first
    # No more than KEPT bytes, the last used.
    one = next(iter(cleaning._tiles.values())).size
    old, cleaning.KEPT = cleaning.KEPT, int(2.5 * one)
    try:
        drawn(r, 300, 240, 200, 200, 1)
        assert 0 < sum(t.size for t in cleaning._tiles.values()) <= cleaning.KEPT
    finally:
        cleaning.KEPT = old
    whose = r.state.serial
    cleaning.gone(whose + 1)
    assert cleaning._tiles
    er.remove(layer)
    del r
    import gc
    gc.collect()
    assert not any(key[0] == whose for key in cleaning._tiles)
    # Told while the tiles are in use: let go of by who uses them.
    with cleaning._lock:
        cleaning._tiles[(7, "x")] = None
        cleaning.gone(7)
        assert (7, "x") in cleaning._tiles
        cleaning._let_go()
    assert not cleaning._tiles and not cleaning._gone


def test_dra_takes_its_range_from_the_image_itself(tmp_path, network):
    network.lift = 0.2
    layer = image(tmp_path / "a.tif", sixteen=True)
    r = er.apply(layer, settings(None, DRA))
    r.state.view = QgsRectangle(layer.extent())
    plain = r.ranges(layer.extent(), DRA)
    er.apply(layer, settings(FULL, DRA))
    drawn(r, 60, 30, 200, 200, 1)
    assert r.ranges(layer.extent(), DRA) == plain


def test_a_drawing_called_off_stops_between_two_tiles(tmp_path, network):
    layer = image(tmp_path / "a.tif")
    r = er.apply(layer, settings(FULL))
    feedback = QgsRasterBlockFeedback()

    class Stop(Network):
        def __call__(self, x):
            feedback.cancel()
            return super().__call__(x)
    stop = Stop()
    cleaning._network, before = (lambda: stop), cleaning._network
    try:
        assert not drawn(r, 60, 30, 500, 400, 1, feedback).any()
    finally:
        cleaning._network = before
    assert stop.runs == 1
    assert drawn(r, 60, 30, 500, 400, 1).any()


def test_without_onnx_runtime_the_image_is_drawn_as_it_is_and_said_once(tmp_path, monkeypatch):
    said, asked = [], []

    def model_from(path, name=""):
        asked.append(path)
        raise ai_runtime.RuntimeMissing("AI の実行に必要な onnxruntime なし")
    monkeypatch.setattr(ai_runtime, "model_from", model_from)
    monkeypatch.setattr(ai_runtime, "_say", said.append)
    monkeypatch.setattr(cleaning, "_failed", None)
    layer = image(tmp_path / "a.tif")
    r = er.apply(layer, settings(None))
    plain = drawn(r, 60, 30, 200, 200, 2)
    er.apply(layer, settings(FULL))
    for _ in range(3):
        assert np.array_equal(drawn(r, 60, 30, 200, 200, 2), plain)
    assert len(asked) == 1 and len(said) == 1 and "E601" in said[0]
    assert cleaning.status()[1].endswith("［E601］")
    cleaning.again()
    drawn(r, 60, 30, 200, 200, 2)
    assert len(asked) == 2


def test_an_image_that_cannot_be_read_is_not_the_network_s_failure(tmp_path, network, monkeypatch):
    layer = image(tmp_path / "a.tif")
    r = er.apply(layer, settings(FULL))
    drawn(r, 60, 30, 50, 50, 1)
    cleaning.forget()
    read = er.read_bands

    def fails(*args, strict=False, **more):
        if strict:
            raise er.ReadFailed()
        return read(*args, strict=strict, **more)
    monkeypatch.setattr(er, "read_bands", fails)
    assert drawn(r, 60, 30, 50, 50, 1).any()  # (drawn without)
    assert cleaning.status()[1] == "" and not cleaning._tiles


def test_in_another_crs_the_image_put_in_the_map_s_is_cleaned(tmp_path, network):
    from qgis.core import QgsCoordinateTransform, QgsMapRendererSequentialJob, QgsMapSettings
    from qgis.PyQt.QtCore import QSize

    from mikage.qgis_io import warp_draw

    network.lift = 0.3
    layer = image(tmp_path / "a.tif")
    assert warp_draw.install(layer)
    m = QgsMapSettings()
    m.setLayers([layer])
    m.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    m.setOutputSize(QSize(300, 300))
    to = QgsCoordinateTransform(layer.crs(), m.destinationCrs(), QgsProject.instance())
    middle = to.transform(layer.extent().center())
    m.setExtent(QgsRectangle(middle.x() - 200, middle.y() - 200, middle.x() + 200, middle.y() + 200))

    def mean():
        job = QgsMapRendererSequentialJob(m)
        job.start()
        job.waitForFinished()
        picture = job.renderedImage()
        bits = picture.constBits()
        bits.setsize(picture.sizeInBytes())
        a = np.frombuffer(bytes(bits), np.uint8).reshape(300, 300, 4)
        assert (a[..., 3] == 255).all()
        return a[..., :3].mean()
    er.apply(layer, settings(None))
    plain = mean()
    er.apply(layer, settings(FULL))
    assert mean() > plain + 20 and network.runs > 0


def test_the_choice_is_kept_on_the_layer():
    s = settings({"strength": 0.7, "finish": False})
    assert er.EnhanceSettings.from_json(s.to_json()) == s
    assert er.EnhanceSettings.from_json(settings(None).to_json()).clean is None
    old = '{"bands": [1, 2, 3], "pipeline": {"version": 1, "ops": []}}'
    assert er.EnhanceSettings.from_json(old).clean is None
    assert er.cleaning_of({"strength": 7, "finish": 1}) == {"strength": 1.0, "finish": True}
    assert er.cleaning_of("on") is None


# ---- the dock and the toolbar ----

@pytest.fixture
def docked(network):
    from mikage.qgis_io.context import PluginContext
    from mikage.tests.qgis_fakes import FakeIface
    from mikage.ui.enhance_dock import EnhanceDock
    from mikage.ui.orient_bar import OrientToolbar

    iface = FakeIface()
    dock = EnhanceDock(iface, PluginContext(iface.window), lambda: None, iface.window)
    bar = OrientToolbar(iface, dock, iface.window)
    yield iface, dock, bar
    bar.close()
    dock.close_down()
    QgsProject.instance().removeAllMapLayers()


def shown(iface, layer, scale=2.0):
    """The layer in the map, an image pixel `scale` of the screen's, and active."""
    QgsProject.instance().addMapLayer(layer)
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    middle, half = layer.extent().center(), iface.canvas.mapSettings().outputSize().width() * 2.5 / scale / 2
    iface.canvas.setExtent(QgsRectangle(middle.x() - half, middle.y() - half, middle.x() + half, middle.y() + half))
    iface.setActiveLayer(layer)
    return layer


def test_the_dock_and_the_toolbar_turn_it_on(tmp_path, docked):
    iface, dock, bar = docked
    box = dock.cleaning_box
    assert not box.on.isEnabled() and not bar.clean_box.isEnabled() and box.note.isHidden()
    layer = shown(iface, image(tmp_path / "a.tif"))
    assert box.on.isEnabled() and bar.clean_box.isEnabled() and not box.on.isChecked() and not box.before.isEnabled()
    # The last of the tab 詳細, under the histogram (tsudo, 2026-12-27).
    detail = dock.pages[1].layout()
    assert detail.itemAt(detail.count() - 2).widget() is box and detail.itemAt(detail.count() - 3).widget() is dock.histogram_box
    assert detail.itemAt(detail.count() - 1).spacerItem() is not None and dock.tabs.tabText(1) == "詳細"

    # The toolbar's check: 補正 turns on with it, the dock shows it.
    bar.clean_box.click()
    dock.apply()
    r = er.enhance_renderer(layer)
    assert dock.enabled.isChecked() and box.on.isChecked() and bar.enhance_box.isChecked()
    assert r.settings.clean == {"strength": 1.0, "finish": True} and dock.tabs.tabText(1) == "詳細 1"

    box.strength.setValue(60)
    box.finish.setChecked(False)
    dock.apply()
    assert r.settings.clean == {"strength": 0.6, "finish": False} and box.strength_value.text() == "60 %"

    # 「クリーニング前（押している間）」.
    box.before.pressed.emit()
    assert r.state.before
    box.before.released.emit()
    assert not r.state.before

    # Another layer has its own; back to this one the choice is there again.
    other = shown(iface, image(tmp_path / "b.tif"))
    assert not box.on.isChecked() and not bar.clean_box.isChecked() and dock.tabs.tabText(1) == "詳細"
    iface.setActiveLayer(layer)
    assert dock.tabs.tabText(1) == "詳細 1"
    assert box.on.isChecked() and box.strength.value() == 60 and not box.finish.isChecked() and bar.clean_box.isChecked()
    assert er.enhance_renderer(other) is None

    # 「標準に戻す」, and a correction from a script leaves it.
    dock.enhance(layer, "vivid")
    assert r.settings.clean == {"strength": 0.6, "finish": False}
    dock.reset()
    dock.apply()
    assert er.enhance_renderer(layer).settings.clean is None and not bar.clean_box.isChecked() and dock.tabs.tabText(1) == "詳細"


def test_the_dock_says_when_it_rests(tmp_path, docked):
    iface, dock, _bar = docked
    box = dock.cleaning_box
    layer = shown(iface, image(tmp_path / "a.tif"), scale=0.3)
    box.on.setChecked(True)
    dock.apply()
    factor = 0.9 / (2.5 / iface.canvas.mapSettings().mapUnitsPerPixel())
    assert box.note.text() == f"今の縮尺では休止。あと {factor:.1f} 倍ほど拡大すると働く"
    shown(iface, layer, scale=8)
    box.show_note()
    assert "休止" not in box.note.text()


@pytest.mark.parametrize("how", ("sensor", "file", "thermal"))
def test_not_for_sar_and_ir(tmp_path, docked, how):
    iface, dock, bar = docked
    box = dock.cleaning_box
    sicd = {"AREA_OR_POINT": "Area", "PRODUCT_TYPE": "GRD", "SENSOR_LOOK": "RIGHT"}
    layer = image(tmp_path / "s.tif", bands=1, metadata=sicd)
    if how != "file":
        layer.setCustomProperty(SATELLITE, "TerraSAR-X" if how == "sensor" else "衛星A 熱赤外")
    shown(iface, layer)
    if how == "file":
        # Nothing says so until its file is read, when it is turned on.
        import mikage.ui.cleaning_box as module
        old, module.file_directions = module.file_directions, lambda layer: {"radar": True}
        try:
            bar.clean_box.click()
        finally:
            module.file_directions = old
        assert "SAR の画像では使用不可" in iface.bar.currentItem().text()
    assert not box.on.isEnabled() and not box.on.isChecked() and not bar.clean_box.isChecked()
    assert not bar.clean_box.isEnabled()
    assert box.note.text() == f"{'IR' if how == 'thermal' else 'SAR'} の画像では使用不可（光学の画像用）"
    dock.enabled.setChecked(True)
    dock.apply()
    assert er.enhance_renderer(layer).settings.clean is None


def test_a_group_s_optical_images_only(tmp_path, docked):
    iface, dock, _bar = docked
    optical, sar = image(tmp_path / "o.tif"), image(tmp_path / "s.tif")
    sar.setCustomProperty(SATELLITE, "ICEYE SAR")
    group = QgsProject.instance().layerTreeRoot().addGroup("シーン")
    for layer in (optical, sar):
        QgsProject.instance().addMapLayer(layer, False)
        group.addLayer(layer)
    dock.follow_group(group)
    dock.cleaning_box.on.setChecked(True)
    dock.apply()
    assert er.enhance_renderer(optical).settings.clean and er.enhance_renderer(sar).settings.clean is None
    assert "光学でない 1 枚には適用なし" in dock.cleaning_box.note.text()
    assert "補正の違う" not in dock.layer_label.text()


def test_without_onnx_runtime_it_stays_off_and_says_how_to_get_it(tmp_path, docked, monkeypatch):
    iface, dock, bar = docked

    def missing():
        raise ai_runtime.RuntimeMissing("AI の実行に必要な onnxruntime なし")
    monkeypatch.setattr(cleaning, "check", missing)
    layer = shown(iface, image(tmp_path / "a.tif"))
    bar.clean_box.click()
    assert not bar.clean_box.isChecked() and not dock.cleaning_box.on.isChecked() and not dock.enabled.isChecked()
    assert "E601" in iface.bar.currentItem().text()
    assert er.enhance_renderer(layer) is None


def test_the_settings_file_can_take_it_out(tmp_path, docked):
    iface, dock, bar = docked
    shown(iface, image(tmp_path / "a.tif"))
    cleaning.set_on(False)
    try:
        dock.cleaning_box.show_target()
        assert dock.cleaning_box.isHidden() and not bar.clean_action.isVisible()
    finally:
        cleaning.set_on(True)
    dock.cleaning_box.show_target()
    assert bar.clean_action.isVisible()


# ---- the network carried ----

def test_the_carried_network_takes_noise_off_and_keeps_edges():
    pytest.importorskip("onnxruntime")
    assert os.path.getsize(cleaning.MODEL) < 2_000_000
    n = arithmetic.TILE
    truth = np.full((3, 2 * n, 2 * n), 0.35, np.float32)
    truth[:, 150:260, 180:330] = 0.65
    truth[0, 300:330, 60:460] = 0.6
    given = arithmetic.halved(truth) + np.random.default_rng(2).normal(0, 0.02, (3, n, n)).astype(np.float32)
    made = arithmetic.restored(given, cleaning._network())
    m = arithmetic.MARGIN
    truth, plain = truth[:, 2 * m:-2 * m, 2 * m:-2 * m], arithmetic.enlarged(given[:, m - 1:1 - m, m - 1:1 - m])
    assert made.shape == truth.shape
    assert np.mean((made - truth) ** 2) < 0.6 * np.mean((plain - truth) ** 2)
    flat = made[:, 10:100, 10:100]
    assert flat.std() < 0.008 and flat.mean() == pytest.approx(0.35, abs=0.01)
    assert cleaning.status()[0]
