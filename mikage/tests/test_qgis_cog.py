"""
裏で COG に変換して描画を速くする (`localCopy.cog`, qgis_io/cog_io.py; tsudo
2026-12-16): an image slow to draw is shown as it is, made into a COG on this
PC after its copy and pyramids, by gdal_translate stopped while the map is
drawn, and its layers then read the COG, keeping their style; the image is
only read, and a project saved names it.
"""
import hashlib
import os
import subprocess
import sys
import time

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsMultiBandColorRenderer, QgsProject, QgsRasterLayer, QgsRasterRange  # noqa: E402

from mikage.core.local_copy import COG, META, LocalCopyOptions  # noqa: E402
from mikage.core.overviews import OverviewOptions  # noqa: E402
from mikage.qgis_io import cog_io, local_copy_io, overviews_io, raster_reader, shift_io  # noqa: E402
from mikage.qgis_io.cog_io import DRAWING, MADE, CogQueue, Throttle, cog_of, is_cog, make_cog  # noqa: E402
from mikage.qgis_io.local_copy_io import ORIGINAL  # noqa: E402
from mikage.qgis_io.tasks import Cancelled  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

pytestmark = pytest.mark.skipif(overviews_io.gdal_program("gdal_translate") is None, reason="gdal_translate なし")


def image(path, size=(2000, 1500), bands=3, striped=True, pyramid=False):
    """A 16-bit image in strips of one row (as the share's), or in tiles."""
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    ds = gdal.GetDriverByName("GTiff").Create(str(path), size[0], size[1], bands, gdal.GDT_UInt16,
                                               ["BLOCKYSIZE=1", "INTERLEAVE=PIXEL"] if striped else ["TILED=YES"])
    ds.SetGeoTransform([139.6, 0.0001, 0, 35.7, 0, -0.0001])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    for b in range(bands):
        ramp = ((np.arange(size[0], dtype=np.uint32)[None, :] * 3 + 50 * b) % 4000).astype(np.uint16).repeat(size[1], 0)
        ds.GetRasterBand(b + 1).WriteArray(ramp)
    if pyramid:
        ds.BuildOverviews("AVERAGE", [2, 4])
    ds = None
    return str(path)


def digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


@pytest.fixture
def place(tmp_path, monkeypatch):
    """Images on this PC (`share` taken as a network folder), every one slow to draw made into a COG (cogMinMB 0)."""
    share = tmp_path / "share"
    share.mkdir()
    monkeypatch.setattr(local_copy_io, "network_place", lambda path: os.path.abspath(path).startswith(str(share)))
    monkeypatch.setattr(overviews_io, "cache_folder", lambda: None)
    local_copy_io.current = LocalCopyOptions(min_mb=0, folder=str(tmp_path / "copies"), cog_min_mb=0)
    overviews_io.current = OverviewOptions()
    local_copy_io._copies.clear()
    for q in (local_copy_io.queue, overviews_io.queue, cog_io.queue):
        q.cancel_all()
    cog_io.queue.forget()
    yield tmp_path
    QgsProject.instance().removeAllMapLayers()
    for q in (cog_io.queue, local_copy_io.queue, overviews_io.queue):
        q.cancel_all()
        q.finished = None
    cog_io.queue.forget()
    local_copy_io.end_session()
    local_copy_io.current = LocalCopyOptions()
    local_copy_io._copies.clear()


def added(path, name="img"):
    layer = QgsRasterLayer(path, name, "gdal")
    assert layer.isValid()
    QgsProject.instance().addMapLayer(layer)
    return layer


def run(q, layers):
    ended = []
    q.finished = lambda outcome, error: ended.append((outcome, error))
    queued = q.request(layers)
    return queued, ended


def test_an_image_in_strips_is_made_into_a_cog_and_its_layers_read_it(place):
    path = image(place / "local" / "R1C1.TIF")
    with open(path[:-4] + ".RPB", "w") as f:
        f.write("x")
    before = digest(path)
    layer = added(path, "R1C1")
    renderer = layer.renderer().clone()
    assert isinstance(renderer, QgsMultiBandColorRenderer)
    renderer.setRedBand(3)
    renderer.setBlueBand(1)
    layer.setRenderer(renderer)
    layer.setCustomProperty("mikage/imageId", "SCENE_1")
    q = CogQueue()
    queued, ended = run(q, [layer])
    assert queued == [path]
    # Asked again while waiting or made: not twice.
    assert q.request([layer]) == [] and q.pending() == [path]
    assert wait_for(lambda: ended, 60000)
    outcome, error = ended[0]
    assert error is None and outcome.kind == MADE
    folder = os.path.dirname(outcome.cog)
    assert os.path.basename(folder) == cog_io.folder_name(path)
    assert sorted(os.listdir(folder)) == ["R1C1.RPB", "R1C1.TIF", META]
    # The COG: tiles of 512 with its pyramid inside, the same pixels.
    ds = gdal.Open(outcome.cog)
    assert ds.GetRasterBand(1).GetBlockSize() == [512, 512] and ds.GetRasterBand(1).GetOverviewCount() >= 1
    assert ds.GetMetadataItem("LAYOUT", "IMAGE_STRUCTURE") == "COG"
    assert np.array_equal(ds.ReadAsArray(), gdal.Open(path).ReadAsArray())
    ds = None
    # The layer reads the COG, as it was shown; the image is remembered (records, the project).
    assert overviews_io.local_path(layer) == outcome.cog and layer.isValid()
    assert layer.name() == "R1C1" and layer.customProperty("mikage/imageId") == "SCENE_1"
    assert layer.customProperty(ORIGINAL) == path
    assert (layer.renderer().redBand(), layer.renderer().blueBand()) == (3, 1)
    from mikage.qgis_io.obs_images import image_path

    assert image_path(layer) == path and is_cog(outcome.cog) and not is_cog(path)
    assert local_copy_io.original_of(outcome.cog) == path
    assert local_copy_io._read_meta(folder).kind == COG
    assert digest(path) == before
    assert q.pending() == [] and q.working() == []
    # Opened again: its COG at once.
    again = added(path, "again")
    assert q.request([again]) == [] and overviews_io.local_path(again) == outcome.cog
    assert cog_of(path) == outcome.cog


def test_images_fast_to_draw_or_small_are_left_as_they_are(place):
    tiled = image(place / "tiled.tif", striped=False)
    assert cog_io.why_not(tiled) == "描画の速い形式（タイル）"
    small = image(place / "small.tif")
    local_copy_io.current = LocalCopyOptions(min_mb=0, folder=local_copy_io.current.folder, cog_min_mb=300)
    assert cog_io.why_not(small).startswith("小さい")
    local_copy_io.current = LocalCopyOptions(min_mb=0, folder=local_copy_io.current.folder, cog=False)
    assert cog_io.why_not(small) == "localCopy.cog が false"
    q = CogQueue()
    assert q.request([added(tiled), added(small, "small")]) == []


def test_the_cog_waits_for_the_pyramids_and_takes_them(place):
    path = image(place / "local" / "img.tif", size=(3000, 2000))
    layer = added(path)
    order = []
    overviews_io.queue.finished = lambda outcome, error: order.append(("pyramid", outcome.kind if outcome else error))
    q = CogQueue()
    queued, ended = run(q, [layer])
    q.finished = lambda outcome, error: order.append(("cog", outcome.kind if outcome else error))
    assert overviews_io.queue.request([layer], OverviewOptions()) == [path]
    assert wait_for(lambda: len(order) == 2, 60000)
    assert order == [("pyramid", overviews_io.BUILT), ("cog", MADE)]
    # The levels of the .ovr built, taken as they are (those smaller than a tile of 512 left out).
    def levels(file):
        ds = gdal.Open(file)
        band = ds.GetRasterBand(1)
        out = [(band.GetOverview(i).XSize, band.GetOverview(i).YSize) for i in range(band.GetOverviewCount())]
        ds = None
        return out

    made = levels(cog_of(path))
    assert made and made == levels(path)[:len(made)] and min(made[-1]) < 512


def test_an_image_on_the_share_is_copied_given_pyramids_then_made_into_a_cog(place):
    path = image(place / "share" / "img.tif", size=(3000, 2000))
    layer = added(path)
    q = cog_io.queue
    ended = []
    q.finished = lambda outcome, error: ended.append((outcome, error))
    # As the plugin asks: the copy and its pyramids (overviews), the COG.
    overviews_io.queue.request([layer], OverviewOptions())
    assert q.request([layer]) == [path]
    assert wait_for(lambda: ended, 90000)
    outcome, error = ended[0]
    assert error is None and outcome.kind == MADE and outcome.original == path
    assert overviews_io.local_path(layer) == outcome.cog and layer.customProperty(ORIGINAL) == path
    # The plain copy, no longer read, went; the share's image is as it was (its pyramid beside it).
    base = local_copy_io.base_folder()
    assert [i.kind for i in local_copy_io.copies(base)] == [COG]
    assert os.path.isfile(path + ".ovr")
    # Opened again: the copy queue reads the COG at once, nothing copied.
    again = added(path, "again")
    assert local_copy_io.queue.request([again]) == set() and overviews_io.local_path(again) == outcome.cog


def test_a_copy_a_moved_layer_reads_is_kept(place, tmp_path):
    """
    The image twice, one moved by 位置ずらし (its VRT reads the copy): the COG made for the other, the copy was deleted as
    no longer read, and nothing could be read under the moved one (tsudo 2026-12-24).
    """
    path = image(place / "share" / "a.tif")
    options = local_copy_io.current
    copy = local_copy_io.make_copy(path, options).copy
    still, moved = added(path, "そのまま"), added(path, "ずらした")
    assert len(local_copy_io.switch_layers(path, copy)) == 2
    (tmp_path / "shifted").mkdir()
    shift_io.set_shift(moved, 0.001, 0.0, folder=str(tmp_path / "shifted"))
    folder = local_copy_io.place_key(os.path.dirname(copy))
    QgsProject.instance().removeMapLayer(still.id())
    assert folder in local_copy_io.in_use()
    still = added(copy, "そのまま")
    cog = make_cog(path, copy, options).cog
    assert cog_io.switch_layers(path, cog) == [still]
    assert os.path.isfile(copy)
    # Read by a reader of its own, its file opened now.
    assert raster_reader.reader(moved).block(1, moved.extent(), 5, 5).isValid()
    # Given back to its own place: its copy is read, as before it was moved.
    shift_io.set_shift(moved, 0.0, 0.0)
    assert moved.isValid() and local_copy_io.place_key(overviews_io.local_path(moved)) == local_copy_io.place_key(copy)


def test_no_data_values_added_stay_on_the_cog(place):
    """「追加のノーデータ値」 of the layer's properties was lost as the layer was pointed at its copy, then its COG."""
    path = image(place / "share" / "a.tif")
    options = local_copy_io.current
    layer = added(path)
    layer.dataProvider().setUserNoDataValue(1, [QgsRasterRange(0, 0)])
    layer.dataProvider().setUseSourceNoDataValue(2, False)
    copy = local_copy_io.make_copy(path, options).copy
    assert local_copy_io.switch_layers(path, copy) == [layer]
    assert layer.dataProvider().userNoDataValues(1) == [QgsRasterRange(0, 0)]
    assert cog_io.switch_layers(path, make_cog(path, copy, options).cog) == [layer]
    assert layer.dataProvider().userNoDataValues(1) == [QgsRasterRange(0, 0)] and layer.dataProvider().userNoDataValues(2) == []


def test_a_project_saved_names_the_image(place, tmp_path):
    path = image(place / "local" / "img.tif")
    layer = added(path)
    made = make_cog(path, path, local_copy_io.current)
    assert cog_io.switch_layers(path, made.cog) == [layer]
    project = QgsProject.instance()
    seen = []

    def tree(doc):
        seen.append(local_copy_io.project_written(doc))

    def written(layer, element, doc):
        seen.append(local_copy_io.layer_written(layer, element, doc))

    project.writeProject.connect(tree)
    project.writeMapLayer.connect(written)
    target = str(tmp_path / "p.qgs")
    try:
        assert project.write(target)
    finally:
        project.writeProject.disconnect(tree)
        project.writeMapLayer.disconnect(written)
    text = open(target, encoding="utf-8").read()
    assert seen == [1, True]
    assert cog_io.folder_name(path) not in text and text.count("./local/img.tif") == 2
    # The layer itself still reads the COG.
    assert overviews_io.local_path(layer) == made.cog


def test_an_image_changed_is_made_again(place):
    path = image(place / "local" / "img.tif")
    made = make_cog(path, path, local_copy_io.current)
    assert cog_of(path) == made.cog
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 60))
    assert cog_of(path) is None
    layer = added(path)
    assert CogQueue().request([layer]) == [path]


def test_an_image_closed_is_dropped(place):
    path = image(place / "local" / "img.tif")
    layer = added(path)
    q = CogQueue()
    overviews_io.queue._waiting.append((path, OverviewOptions(), None))  # (its pyramid not built yet: it waits)
    assert q.request([layer]) == [path]
    q.tick()
    assert q.pending() == [path] and q._task is None
    overviews_io.queue._waiting.clear()
    QgsProject.instance().removeMapLayer(layer.id())
    q.tick()
    assert q.pending() == []


def test_an_image_closed_while_its_cog_is_made_is_made_when_opened_again(place, monkeypatch):
    path = image(place / "local" / "img.tif")
    layer = added(path)
    # (A conversion as long as a large image's.)
    monkeypatch.setattr(cog_io, "translate_args", lambda *a, **k: [sys.executable, "-c", "import time; time.sleep(60)"])
    q = CogQueue()
    queued, ended = run(q, [layer])
    assert queued == [path] and wait_for(lambda: q._task is not None, 10000)
    # Closed meanwhile (the next image opened): stopped, nothing left.
    QgsProject.instance().removeMapLayer(layer.id())
    q.tick()
    assert wait_for(lambda: ended, 30000) and ended[0] == (None, "取消")
    assert q.pending() == [] and local_copy_io.copies() == []
    # Opened again: nothing was wrong with it, so it is made (before, it was not tried again in this QGIS).
    assert q.given_up(path) is None
    assert q.request([added(path)]) == [path]


def test_a_conversion_the_person_stopped_is_not_tried_again(place, monkeypatch):
    path = image(place / "local" / "img.tif")
    layer = added(path)
    monkeypatch.setattr(cog_io, "translate_args", lambda *a, **k: [sys.executable, "-c", "import time; time.sleep(60)"])
    q = CogQueue()
    queued, ended = run(q, [layer])
    assert queued == [path] and wait_for(lambda: q._task is not None, 10000)
    # Stopped in QGIS's list of tasks while the image is still shown: as the person said, not again in this QGIS.
    q._task.cancel()
    assert wait_for(lambda: ended, 30000) and ended[0] == (None, "取消")
    assert q.given_up(path) == "取消" and q.request([layer]) == []


def test_not_made_is_not_tried_again(place, monkeypatch):
    path = image(place / "local" / "img.tif")
    layer = added(path)
    monkeypatch.setattr(cog_io, "translate_args", lambda *a, **k: [sys.executable, "-c", "import sys; sys.exit(3)"])
    q = CogQueue()
    queued, ended = run(q, [layer])
    assert wait_for(lambda: ended, 30000)
    outcome, error = ended[0]
    assert outcome is None and "gdal_translate が失敗" in error and "［E513］" in error
    assert overviews_io.local_path(layer) == path
    assert q.given_up(path) and q.request([layer]) == []
    assert local_copy_io.copies() == []


def test_cancelled_leaves_nothing(place):
    path = image(place / "local" / "img.tif")
    with pytest.raises(Cancelled):
        make_cog(path, path, local_copy_io.current, cancelled=lambda: True)
    assert local_copy_io.copies() == [] and not os.path.exists(os.path.join(local_copy_io.base_folder(), cog_io.folder_name(path)))


def _state(pid):
    with open(f"/proc/{pid}/stat") as f:
        return f.read().rsplit(")", 1)[1].split()[0]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_the_process_is_stopped_while_held_and_goes_on_after():
    t = Throttle()
    process = subprocess.Popen([sys.executable, "-c", "import time\nwhile True: time.sleep(0.01)"])
    try:
        t.attach(process)
        assert _state(process.pid) in "RS"
        t.hold(DRAWING)
        assert t.stopped() and wait_for(lambda: _state(process.pid) == "T", 2000)
        t.hold(cog_io.BUSY)
        t.release(DRAWING)
        assert t.stopped() and _state(process.pid) == "T"
        t.release(cog_io.BUSY)
        assert not t.stopped() and wait_for(lambda: _state(process.pid) in "RS", 2000)
        t.hold(DRAWING)
        time.sleep(0.2)
        assert t.detach() >= 0.2 and wait_for(lambda: _state(process.pid) in "RS", 2000)
        t.release(DRAWING)
    finally:
        process.kill()
        process.wait()


def test_the_map_drawn_holds_the_cog(place):
    from qgis.gui import QgsMapCanvas

    path = image(place / "local" / "img.tif")
    layer = added(path)
    canvas = QgsMapCanvas()
    canvas.resize(400, 300)
    canvas.setLayers([layer])
    canvas.setExtent(layer.extent())
    t = Throttle()
    watch = cog_io.DrawWatch(t)
    watch.watch([canvas, canvas])
    seen = []
    canvas.renderStarting.connect(lambda: seen.append(t.holding()))
    try:
        canvas.refresh()
        assert wait_for(lambda: seen, 5000)
        assert DRAWING in seen[0] or DRAWING in t.holding()
        # Half a second after the drawing, let go.
        assert wait_for(lambda: DRAWING not in t.holding(), 10000)
    finally:
        watch.stop()
        watch.deleteLater()
        canvas.deleteLater()


def test_a_cog_made_is_drawn_while_held_paused(place):
    """The COG made with the map drawn now and then: stopped meanwhile, made all the same."""
    path = image(place / "local" / "img.tif", size=(4000, 3000))
    held = []

    def progress(p):
        # Held once, for a moment, as a map drawn.
        if p > 0 and not held:
            held.append(p)
            cog_io.throttle.hold(DRAWING)
            time.sleep(0.3)
            cog_io.throttle.release(DRAWING)

    made = make_cog(path, path, local_copy_io.current, progress=progress)
    assert made.kind == MADE and os.path.isfile(made.cog)
    assert (held and made.paused >= 0.25) or not held


def test_the_settings_dialog_counts_the_cogs(place):
    from mikage.qgis_io.context import PluginContext
    from mikage.ui.settings_dialog import SettingsDialog

    path = image(place / "local" / "img.tif")
    layer = added(path)
    made = make_cog(path, path, local_copy_io.current)
    cog_io.switch_layers(path, made.cog)
    other = image(place / "local" / "other.tif")
    unused = make_cog(other, other, local_copy_io.current)
    dialog = SettingsDialog(PluginContext())
    try:
        assert "（2 件、うち COG 2 件、" in dialog.copies.text()
        dialog.clear_copies.click()
        # The one shown stays.
        assert os.path.isfile(made.cog) and not os.path.exists(unused.cog)
        assert "（1 件、うち COG 1 件、" in dialog.copies.text()
        assert overviews_io.local_path(layer) == made.cog
    finally:
        dialog.reject()


def test_the_catalog_opens_a_cog_made_before(place):
    from mikage.qgis_io.catalog_io import _copy_of

    path = image(place / "local" / "img.tif")
    assert _copy_of(path) is None
    made = make_cog(path, path, local_copy_io.current)
    assert _copy_of(path) == made.cog
