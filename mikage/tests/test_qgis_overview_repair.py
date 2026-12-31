"""
壊れたピラミッド (qgis_io/overview_check.py, overview_repair.py; tsudo 2026-12-13
「自動で直す」): a broken pyramid is found by reading a little of it and of
the image; its layers read the image without it at once, and it is built
again where it can be.
"""
import os
import shutil
import subprocess
import sys
import time

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsProject, QgsProviderRegistry, QgsRasterLayer  # noqa: E402

from mikage.core.local_copy import REPLACE_WAITS  # noqa: E402
from mikage.core.overviews import OverviewOptions  # noqa: E402
from mikage.qgis_io import overview_check, overviews_io  # noqa: E402
from mikage.qgis_io.image_gaps import ImageGaps  # noqa: E402
from mikage.qgis_io.overview_check import BESIDE, ELSEWHERE, INSIDE, NONE, OTHER  # noqa: E402
from mikage.qgis_io import local_copy_io, obs_images  # noqa: E402
from mikage.qgis_io.overview_repair import (  # noqa: E402
    BUILDING_OFF, INSIDE_FILE, IN_USE, LOCAL_IN_USE, NO_PYRAMID, PROPERTY, READ_ONLY, layers_of, reads_local, repair,
    stretch_from, without_pyramid,
)
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_overviews import in_fresh_gdal  # noqa: E402

SIZE = (3000, 2000)


def image(path, size=SIZE, seed=1, fill=None, bands=3, dtype=gdal.GDT_UInt16, options=("TILED=YES", "COMPRESS=DEFLATE")):
    """An image with something in it (gradients and noise) and a no-data corner, as a scene's edge."""
    width, height = size
    ds = gdal.GetDriverByName("GTiff").Create(str(path), width, height, bands, dtype, list(options))
    ds.SetGeoTransform([139.6, 0.0001, 0, 35.7, 0, -0.0001])
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width]
    top = 250 if dtype == gdal.GDT_Byte else 3000
    for b in range(1, bands + 1):
        band = ds.GetRasterBand(b)
        band.SetNoDataValue(0)
        if fill is not None:
            values = np.full((height, width), fill)
        else:
            values = 5 + (xx * (3 + seed) + yy * 2 + b * 40) % (top - 60) + rng.integers(0, 50, (height, width))
            values[xx < yy * 0.2] = 0
        band.WriteArray(values.astype(np.uint8 if dtype == gdal.GDT_Byte else np.uint16))
    ds = None
    return str(path)


def ovr(path, resampling="AVERAGE", internal=False, config=None):
    """Builds the image's pyramid (an .ovr beside it, or inside it); `config`: GDAL's options for the .ovr."""
    for key, value in (config or {}).items():
        gdal.SetConfigOption(key, value)
    try:
        ds = gdal.Open(path, gdal.GA_Update if internal else gdal.GA_ReadOnly)
        assert ds.BuildOverviews(resampling, [2, 4, 8]) == 0
        ds = None
    finally:
        for key in (config or {}):
            gdal.SetConfigOption(key, None)
    return path + ".ovr"


def broken(tmp_path, kind, name="img.tif"):
    """An image whose pyramid is broken in one way (as met: cut off, of no data, of another image…)."""
    path = image(tmp_path / name)
    other = tmp_path / "other"
    other.mkdir(exist_ok=True)
    if kind == "cut":
        data = open(ovr(path), "rb").read()
        open(path + ".ovr", "wb").write(data[: len(data) // 2])
    elif kind == "empty":
        open(path + ".ovr", "wb").close()
    elif kind in ("nodata", "constant"):
        shutil.copyfile(ovr(image(other / "z.tif", fill=0 if kind == "nodata" else 1)), path + ".ovr")
    elif kind == "other-size":
        shutil.copyfile(ovr(image(other / "s.tif", size=(1700, 900))), path + ".ovr")
    elif kind == "other-image":
        # The same size, another scene (a new delivery under the old name, its old .ovr kept).
        ds = gdal.GetDriverByName("GTiff").Create(str(other / "o.tif"), SIZE[0], SIZE[1], 3, gdal.GDT_UInt16, ["TILED=YES"])
        yy, xx = np.mgrid[0:SIZE[1], 0:SIZE[0]]
        for b in range(1, 4):
            ds.GetRasterBand(b).WriteArray(((xx // 100 + yy // 100) % 2 * 2900 + 50).astype(np.uint16))
        ds = None
        shutil.copyfile(ovr(str(other / "o.tif")), path + ".ovr")
    elif kind == "half-image":
        # Built while the image was still being copied: the levels of its first half only.
        half = other / "h.tif"
        shutil.copyfile(path, half)
        ds = gdal.Open(str(half), gdal.GA_Update)
        for b in range(1, 4):
            ds.GetRasterBand(b).WriteArray(np.zeros((SIZE[1] // 2, SIZE[0]), np.uint16), 0, SIZE[1] // 2)
        ds = None
        shutil.copyfile(ovr(str(half)), path + ".ovr")
    elif kind == "inside":
        ovr(path, internal=True)
        ds = gdal.Open(path, gdal.GA_Update)
        for b in range(1, 4):
            band = ds.GetRasterBand(b)
            for i in range(band.GetOverviewCount()):
                level = band.GetOverview(i)
                level.WriteArray(np.zeros((level.YSize, level.XSize), np.uint16))
        ds = None
    else:
        raise ValueError(kind)
    return path


class Bar:
    def __init__(self):
        self.said = []

    def pushMessage(self, title, text, level=None, duration=None):  # noqa: N802
        self.said.append(text)


@pytest.fixture
def fresh():
    """The plugin's checks as at a start, the project empty after."""
    repair.forget()
    overviews_io.current = OverviewOptions()
    checked = []
    repair.finished = lambda path, found: checked.append((path, found))
    yield checked
    repair.finished = None
    repair.cancel_all()
    repair.forget()
    overviews_io.queue.cancel_all()
    QgsProject.instance().removeAllMapLayers()
    overviews_io.current = OverviewOptions()


@pytest.fixture
def no_cache(monkeypatch):
    monkeypatch.setattr(overviews_io, "cache_folder", lambda: None)


def opts(tmp_path, **kw):
    """`overviews` with the test's own temporary folder (the pyramids built on this PC go there without a cache folder)."""
    return OverviewOptions(temp_folder=str(tmp_path / "temp"), **kw)


def add(path, name="img"):
    layer = QgsRasterLayer(path, name, "gdal")
    assert layer.isValid()
    QgsProject.instance().addMapLayer(layer)
    return layer


def drawn(layer, size=60):
    """How many pixels of the whole image read as zoomed out (as the map draws it) are data."""
    block = layer.dataProvider().block(1, layer.extent(), size, size)
    return sum(1 for r in range(size) for c in range(size) if not block.isNoData(r, c))


# ---- the check -------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["AVERAGE", "NEAREST", "CUBIC", "LANCZOS", "MODE", "inside", "jpeg"])
def test_good_pyramids_pass(tmp_path, how):
    if how == "jpeg":
        path = image(tmp_path / "j.tif", dtype=gdal.GDT_Byte)
        ovr(path, config={"COMPRESS_OVERVIEW": "JPEG", "PHOTOMETRIC_OVERVIEW": "YCBCR", "INTERLEAVE_OVERVIEW": "PIXEL"})
    else:
        path = image(tmp_path / "g.tif")
        ovr(path, "AVERAGE" if how == "inside" else how, internal=how == "inside")
    v = overview_check.check(path)
    assert v.ok, v.reason
    assert v.where == (INSIDE if how == "inside" else BESIDE)


@pytest.mark.parametrize("kind, where, says", [
    ("cut", BESIDE, "読み込み不可"),
    ("empty", BESIDE, "GDAL で読み込み不可"),
    ("nodata", BESIDE, "すべて 0"),
    ("constant", BESIDE, "すべて 1"),
    ("other-size", BESIDE, "大きさ"),
    ("other-image", BESIDE, "値が画像と不一致"),
    ("half-image", BESIDE, "値が画像と不一致"),
    ("inside", INSIDE, "すべて 0"),
])
def test_broken_pyramids_are_found(tmp_path, kind, where, says):
    v = overview_check.check(broken(tmp_path, kind))
    assert not v.ok and v.where == where and says in v.reason, v


def test_the_check_reads_little(tmp_path):
    """tsudo 2026-12-14: 「0.1秒を切るように頑張って！」 (about 0.01 s here; the bound leaves room for a busy machine)."""
    path = image(tmp_path / "q.tif", size=(6000, 6000))
    ovr(path)
    overview_check.check(path)
    v = overview_check.check(path)
    assert v.ok and v.ms < 300, v


@pytest.mark.parametrize("nodata", [None, 0])
def test_zeros_on_a_dark_image(tmp_path, nodata):
    """tsudo 2026-12-15: 「すべてが0のオーバービュー…ノーデータじゃなくて0が入ってる」: a dark image's 0s lie within its pixels' values."""
    path = str(tmp_path / "dark.tif")
    ds = gdal.GetDriverByName("GTiff").Create(path, 2000, 1500, 1, gdal.GDT_Byte, ["TILED=YES"])
    if nodata is not None:
        ds.GetRasterBand(1).SetNoDataValue(nodata)
    ds.GetRasterBand(1).WriteArray(np.clip(np.random.default_rng(2).normal(8, 5, (1500, 2000)), 0, 255).astype(np.uint8))
    ds = None
    ovr(path)
    assert overview_check.check(path).ok
    ds = gdal.Open(path + ".ovr", gdal.GA_Update)
    band = ds.GetRasterBand(1)
    for level in [band] + [band.GetOverview(i) for i in range(band.GetOverviewCount())]:
        level.WriteArray(np.zeros((level.YSize, level.XSize), np.uint8))
    ds = None
    v = overview_check.check(path)
    assert not v.ok and "すべて 0" in v.reason, v


def test_one_value_images_pass(tmp_path):
    """An image of one value (all 0: nothing in it) has a pyramid of that value: not broken."""
    for fill in (0, 100):
        path = image(tmp_path / f"f{fill}.tif", fill=fill)
        ovr(path)
        assert overview_check.check(path).ok


def test_no_pyramid_and_vrts_are_not_judged(tmp_path):
    path = image(tmp_path / "n.tif")
    v = overview_check.check(path)
    assert (v.ok, v.where, v.ovr, v.reason) == (True, NONE, "", "")
    vrt = str(tmp_path / "n.vrt")
    gdal.Translate(vrt, path, format="VRT")
    assert overview_check.check(vrt).where == OTHER
    assert overview_check.check(str(tmp_path / "missing.tif")).ok


def test_sample_reads_the_image_not_its_pyramid(tmp_path):
    s = overview_check.sample(broken(tmp_path, "nodata"))
    assert sorted(s) == [1, 2, 3]
    assert 5 <= s[1].at(0.0) < s[1].at(0.02) < s[1].at(0.98) <= s[1].at(1.0) <= 3000
    assert s[1].std > 100


# ---- what follows ----------------------------------------------------------------------------------


def test_broken_beside_is_read_without_then_built_again(tmp_path, fresh, no_cache):
    path = broken(tmp_path, "nodata")
    layer = add(path)
    assert drawn(layer) == 0
    bar = Bar()
    overviews_io.layers_added([layer], bar)
    assert wait_for(lambda: len(fresh) >= 1, 30000)
    # At once: read without the pyramid (drawn zoomed out too), its stretch from the image itself (QGIS's was NaN).
    assert without_pyramid(layer) and layer.customProperty(PROPERTY)
    assert drawn(layer) > 3000
    ce = layer.renderer().redContrastEnhancement()
    assert 0 < ce.minimumValue() < ce.maximumValue() < 3100
    assert "作り直し中" in bar.said[0]
    # Then built again, checked again, and read with it.
    assert wait_for(lambda: len(fresh) >= 2, 120000)
    assert fresh[1][1].verdict.ok
    assert not without_pyramid(layer) and not layer.customProperty(PROPERTY)
    assert layer.dataProvider().hasPyramids() and drawn(layer) > 3000
    assert overview_check.check(path).ok
    assert any("作り直し済み" in s for s in bar.said)
    assert sorted(os.listdir(tmp_path)) == ["img.tif", "img.tif.ovr", "other"]


def test_the_gap_reads_the_image_once_the_pyramid_is_not_used(tmp_path, fresh, no_cache):
    """観測記録の画像の欠け: a thing whose surroundings are read zoomed out (a long reach) was in a gap of the broken pyramid."""
    path = broken(tmp_path, "nodata")
    layer = add(path)

    class Image:
        id = "img"
        layer_ids = [layer.id()]

    place = (139.6 + 0.0001 * 2000, 35.7 - 0.0001 * 600, 3000.0)
    gaps = ImageGaps()
    gaps.prepare([Image])
    assert gaps("img", [place]) == [True]
    switched = []
    repair.switched.connect(switched.append)
    try:
        overviews_io.current = OverviewOptions(enabled=False)
        repair.request([layer], overviews_io.current, Bar())
        assert wait_for(lambda: switched, 30000)
    finally:
        repair.switched.disconnect(switched.append)
    assert switched == [[layer.id()]]
    gaps.prepare([Image])
    assert gaps("img", [place]) == [False]


def test_read_only_folder_built_on_this_pc(tmp_path, fresh, no_cache):
    """tsudo 2026-12-15: 「上書きはしないけどローカルでそっちを使うってできないの？」"""
    folder = tmp_path / "ro"
    folder.mkdir()
    path = broken(folder, "cut")
    shutil.rmtree(folder / "other")
    if os.geteuid() == 0:
        if subprocess.run(["chattr", "+i", str(folder)], capture_output=True).returncode != 0:
            pytest.skip("読み取り専用フォルダを作れず")
        undo = ["chattr", "-i", str(folder)]
    else:
        os.chmod(folder, 0o555)
        undo = ["chmod", "755", str(folder)]
    try:
        before = open(path + ".ovr", "rb").read()
        layer = add(path)
        bar = Bar()
        options = opts(tmp_path)
        repair.request([layer], options, bar)
        assert wait_for(lambda: reads_local(layer), 120000)
        vrt = reads_local(layer)
        # A VRT of the image under its name, the new pyramid beside it, in the temporary folder (no cache folder here).
        assert os.path.basename(vrt) == "img.tif" and os.path.isfile(vrt + ".ovr") and vrt.startswith(str(tmp_path / "temp"))
        assert drawn(layer) > 3000 and layer.dataProvider().hasPyramids()
        ce = layer.renderer().redContrastEnhancement()
        assert 0 < ce.minimumValue() < ce.maximumValue() < 3100
        assert bar.said == ["img.tif のピラミッドが壊れているため手元に作り直し中（完成までピラミッドなしで表示。縮小表示は低速）",
                            f"img.tif のピラミッドを手元で作り直し済み（{READ_ONLY}）"]
        assert open(path + ".ovr", "rb").read() == before
        # Known by the image (観測記録, the history), and a project saved names the image.
        assert obs_images.image_path(layer) == path and layers_of(path) == [layer]
        project = QgsProject.instance()
        assert local_copy_io._written_source(layer, project) == project.pathResolver().writePath(path)
        # A layer added reading the VRT (a duplicate): its image's, nothing read again.
        dup = add(vrt, "dup")
        assert repair.request([dup], options) == [] and reads_local(dup) == vrt
        # Opened again (another time: what was found forgotten): read through it at once, nothing built.
        repair.forget()
        fresh.clear()
        again = add(path, "again")
        repair.request([again], options, bar)
        assert wait_for(lambda: fresh, 30000)
        assert reads_local(again) == vrt and overviews_io.queue.pending() == [] and len(bar.said) == 2
    finally:
        subprocess.run(undo)


def test_inside_the_image_is_never_written(tmp_path, fresh):
    path = broken(tmp_path, "inside")
    before = open(path, "rb").read()
    layer = add(path)
    bar = Bar()
    repair.request([layer], opts(tmp_path), bar)
    assert wait_for(lambda: reads_local(layer), 120000)
    assert fresh[0][1].verdict.where == INSIDE and drawn(layer) > 3000
    assert bar.said[-1] == f"img.tif のピラミッドを手元で作り直し済み（{INSIDE_FILE}）"
    assert open(path, "rb").read() == before


def test_building_off_still_checks(tmp_path, fresh):
    path = broken(tmp_path, "constant")
    layer = add(path)
    bar = Bar()
    overviews_io.current = OverviewOptions(enabled=False)
    overviews_io.layers_added([layer], bar)
    assert wait_for(lambda: fresh, 30000)
    assert without_pyramid(layer) and BUILDING_OFF in bar.said[0]
    assert overviews_io.queue.pending() == []


def test_check_off_reads_with_the_pyramid(tmp_path, fresh):
    path = image(tmp_path / "s.tif")
    ovr(path)
    uri = QgsProviderRegistry.instance().encodeUri("gdal", {"path": path, "openOptions": [NO_PYRAMID]})
    saved = QgsRasterLayer(uri, "saved", "gdal")
    QgsProject.instance().addMapLayer(saved)
    assert without_pyramid(saved)
    assert repair.request([saved], OverviewOptions(check=False)) == []
    assert not without_pyramid(saved) and saved.isValid()


def test_saved_without_its_pyramid_reads_it_again_when_fine(tmp_path, fresh):
    path = image(tmp_path / "s.tif")
    ovr(path)
    uri = QgsProviderRegistry.instance().encodeUri("gdal", {"path": path, "openOptions": [NO_PYRAMID]})
    saved = QgsRasterLayer(uri, "saved", "gdal")
    QgsProject.instance().addMapLayer(saved)
    saved.setCustomProperty(PROPERTY, "前に壊れていた")
    assert repair.request([saved], OverviewOptions()) == [path]
    assert wait_for(lambda: fresh, 30000)
    assert not without_pyramid(saved) and not saved.customProperty(PROPERTY)


def test_an_image_checked_is_not_read_again(tmp_path, fresh):
    path = broken(tmp_path, "nodata")
    first = add(path, "a")
    options = OverviewOptions(enabled=False)
    bar = Bar()
    assert repair.request([first], options, bar) == [path]
    assert wait_for(lambda: fresh, 30000)
    second = add(path, "b")
    assert repair.request([second], options, bar) == []
    assert without_pyramid(second) and len(fresh) == 1 and len(bar.said) == 1
    assert {layer.id() for layer in layers_of(path)} == {first.id(), second.id()}
    # The .ovr changed (another size or time): read again.
    shutil.copyfile(ovr(image(tmp_path / "other" / "g.tif")), tmp_path / "g.ovr")
    os.replace(tmp_path / "g.ovr", path + ".ovr")
    assert repair.request([second], options, bar) == [path]


def test_a_check_still_running_when_all_is_stopped_is_not_taken_as_the_next_ones(tmp_path, fresh, monkeypatch):
    """
    GitHub's tests 2026-12-18: a check does not stop when cancelled, and its answer came after `cancel_all`, while
    the next check ran: taken as that one's (told to whoever asked next, the queue thinking nothing ran).
    """
    import threading

    first, second = image(tmp_path / "a.tif"), image(tmp_path / "b.tif")
    held, checking = threading.Event(), threading.Event()
    real = overview_check.check

    def slow(path, *args, **kw):
        if path == first:
            checking.set()
            held.wait(30)
        return real(path, *args, **kw)

    monkeypatch.setattr(overview_check, "check", slow)
    options = OverviewOptions(enabled=False)
    try:
        assert repair.request([add(first, "a")], options, Bar()) == [first]
        assert checking.wait(30)
        repair.cancel_all()
        assert repair.request([add(second, "b")], options, Bar()) == [second]
        assert wait_for(lambda: fresh, 30000) and [p for p, _f in fresh] == [second]
    finally:
        held.set()
    # The stopped one ends now: its answer dropped (nothing told, nothing kept as found).
    assert not wait_for(lambda: len(fresh) > 1, 2000)
    assert repair.found(first) is None and repair.found(second) is not None


def test_in_use_elsewhere_built_on_this_pc_then_put_there_next_time(tmp_path, fresh, no_cache, monkeypatch):
    path = broken(tmp_path, "nodata")
    real = os.replace
    refusing = [True]

    def refuse(src, dst):
        if refusing[0] and str(dst) == path + ".ovr":
            raise PermissionError(13, "使用中")
        return real(src, dst)

    monkeypatch.setattr(overviews_io.os, "replace", refuse)
    # (Refused for good: not tried again for 10 s.)
    monkeypatch.setattr(overviews_io, "REPLACE_WAITS", ())
    layer = add(path)
    bar = Bar()
    options = opts(tmp_path)
    ended = []
    overviews_io.queue.finished = lambda outcome, error: ended.append(outcome)
    try:
        repair.request([layer], options, bar)
        assert wait_for(lambda: reads_local(layer), 120000)
        assert ended[0].kind == overviews_io.LOCAL and ended[0].why == LOCAL_IN_USE
        vrt = reads_local(layer)
        assert drawn(layer) > 3000 and bar.said[-1] == f"img.tif のピラミッドを手元で作り直し済み（{IN_USE}）"
        assert not overview_check.check(path).ok  # the one there as it was
        # The next time, no longer open elsewhere: the pyramid made here put in its place (not built again).
        refusing[0] = False
        built = []
        build = overviews_io._build_in_temp
        monkeypatch.setattr(overviews_io, "_build_in_temp", lambda *a, **k: built.append(1) or build(*a, **k))
        repair.forget()
        fresh.clear()
        ended.clear()
        again = add(path, "again")
        repair.request([again], options, bar)
        assert reads_local(again) == "" and wait_for(lambda: len(fresh) >= 2, 120000)
    finally:
        overviews_io.queue.finished = None
    assert ended[0].kind == overviews_io.BUILT and built == []
    assert fresh[1][1].verdict.ok and overview_check.check(path).ok
    assert not reads_local(layer) and not reads_local(again) and not without_pyramid(again)
    assert layer.customProperty(local_copy_io.ORIGINAL) is None and drawn(layer) > 3000
    assert not os.path.exists(os.path.dirname(vrt))
    assert bar.said[-1] == "img.tif のピラミッドを作り直し済み"


def test_replaced_by_someone_else_meanwhile(tmp_path, fresh, no_cache, monkeypatch):
    path = broken(tmp_path, "nodata")
    shutil.copyfile(path, tmp_path / "other" / "same.tif")
    theirs = ovr(str(tmp_path / "other" / "same.tif"))
    built_aside = overviews_io._build_in_temp

    def theirs_first(src, work, *args, **kw):
        out = built_aside(src, work, *args, **kw)
        shutil.copyfile(theirs, path + ".ovr.tmp")
        os.replace(path + ".ovr.tmp", path + ".ovr")
        return out

    monkeypatch.setattr(overviews_io, "_build_in_temp", theirs_first)
    layer = add(path)
    ended = []
    overviews_io.queue.finished = lambda outcome, error: ended.append(outcome)
    try:
        repair.request([layer], OverviewOptions(), Bar())
        assert wait_for(lambda: len(fresh) >= 2, 120000)
    finally:
        overviews_io.queue.finished = None
    assert ended[0].kind == overviews_io.OTHERS
    assert fresh[1][1].verdict.ok and not without_pyramid(layer)
    assert open(path + ".ovr", "rb").read() == open(theirs, "rb").read()


def test_an_empty_ovr_is_built_again(tmp_path, fresh, no_cache):
    """0 bytes: GDAL read the image without it, and MIKAGE never built one (the file was there)."""
    path = broken(tmp_path, "empty")
    layer = add(path)
    assert overviews_io.build_external(path, OverviewOptions()).kind == overviews_io.HAS_OVERVIEWS
    repair.request([layer], OverviewOptions(), Bar())
    assert wait_for(lambda: len(fresh) >= 2, 120000)
    assert fresh[1][1].verdict.ok and gdal.Open(path).GetRasterBand(1).GetOverviewCount() > 1
    assert layer.dataProvider().hasPyramids()


def test_cache_pyramid_built_again_under_a_new_name(tmp_path):
    folder = tmp_path / "w"
    folder.mkdir()
    path = image(folder / "c.tif")
    cache = tmp_path / "cache"
    cache.mkdir()
    out = in_fresh_gdal(cache, f"""
from mikage.qgis_io import overview_check as c
from mikage.qgis_io.overview_repair import ovr_state
opts = OverviewOptions(location='cache')
first = o.build_external({path!r}, opts)
data = open(first.ovr, 'rb').read()
open(first.ovr, 'wb').write(data[:len(data) // 2])
v = c.check({path!r})
again = o.build_external({path!r}, opts, replace=o.Rebuild(v, ovr_state(v.ovr)))
print(json.dumps([first.kind, v.ok, v.where, v.ovr == first.ovr, again.kind, again.ovr != first.ovr, c.check({path!r}).ok]))
""")
    assert out == [overviews_io.CACHED, False, ELSEWHERE, True, overviews_io.CACHED, True, True]
    assert sorted(os.listdir(folder)) == ["c.tif"]


def test_stretch_kept_when_set_by_hand(tmp_path):
    from qgis.core import QgsRasterMinMaxOrigin

    path = image(tmp_path / "h.tif")
    layer = QgsRasterLayer(path, "h", "gdal")
    samples = overview_check.sample(path)
    origin = layer.renderer().minMaxOrigin()
    origin.setLimits(QgsRasterMinMaxOrigin.Limits.MinMax)
    layer.renderer().setMinMaxOrigin(origin)
    assert stretch_from(layer, samples)
    assert layer.renderer().redContrastEnhancement().minimumValue() == pytest.approx(samples[1].at(0.0))
    origin.setLimits(QgsRasterMinMaxOrigin.Limits.None_)
    layer.renderer().setMinMaxOrigin(origin)
    assert not stretch_from(layer, samples)


def test_queue_rebuild_is_not_queued_twice(tmp_path, no_cache):
    q = overviews_io.OverviewQueue()
    q._task = object()  # busy: nothing starts
    v = overview_check.Verdict(False, BESIDE, "x.ovr")
    assert q.rebuild("/a/x.tif", OverviewOptions(), v, (1, 2))
    assert not q.rebuild("/a/x.tif", OverviewOptions(), v, (1, 2))
    assert q.pending() == ["/a/x.tif"]
    q._task = None
    q._waiting.clear()


def test_share_beside_replaces_a_broken_one_on_the_share(tmp_path, monkeypatch, fresh):
    share = tmp_path / "share"
    share.mkdir()
    original = broken(share, "nodata")
    shutil.rmtree(share / "other")
    copy_folder = tmp_path / "copy"
    copy_folder.mkdir()
    copy = str(copy_folder / "img.tif")
    shutil.copyfile(original, copy)
    ovr(copy)
    monkeypatch.setattr(overviews_io, "_copied", lambda p: original if p == copy else None)
    # Not known broken: the one there is kept.
    assert not overviews_io.share_beside(copy, OverviewOptions())
    repair.request([add(original)], OverviewOptions(enabled=False))
    assert wait_for(lambda: fresh, 30000) and repair.broken(original)
    assert overviews_io.share_beside(copy, OverviewOptions())
    assert overview_check.check(original).ok


@pytest.fixture
def held(monkeypatch):
    """Windows' rule for the files open in this process or those it started (tests/windows_files.py)."""
    from mikage.tests.windows_files import Held, available

    if not available():
        pytest.skip("/proc がない")
    return Held().install(monkeypatch)


@pytest.mark.parametrize("kind", ["cut", "nodata"])
def test_replaced_where_it_is_though_this_qgis_read_it(tmp_path, fresh, no_cache, held, kind):
    """
    tsudo 2026-12-16 (「QGIS 自身が握ってる」): building it again opened the image
    (and so its broken .ovr) and kept it open until the new one was put in its
    place, which Windows refused: 「置き換え不可（[WinError 32]…）」, built on this
    PC every time (「ほかの PC で開いていて」), the broken one never replaced.
    """
    path = broken(tmp_path, kind)
    layer = add(path)
    ended = []
    overviews_io.queue.finished = lambda outcome, error: ended.append(outcome)
    try:
        overviews_io.layers_added([layer], Bar())
        assert wait_for(lambda: len(fresh) >= 2, 120000), held.report()
    finally:
        overviews_io.queue.finished = None
    # (A new pyramid asked for too, as for any image added: it found the one there.)
    assert [o.kind for o in ended] == [overviews_io.HAS_OVERVIEWS, overviews_io.BUILT] and fresh[1][1].verdict.ok
    assert not reads_local(layer) and not without_pyramid(layer) and drawn(layer) > 3000
    assert overview_check.check(path).ok
    assert held.refused == [], held.report()


def test_a_rename_refused_for_a_while_is_tried_again(tmp_path, monkeypatch):
    """Windows: an antivirus reads the .ovr just written for a while, and refused the rename (a failure before)."""
    path = image(tmp_path / "img.tif")
    real, refusals, waits = os.replace, [3], []

    def refuse(src, dst):
        if str(dst).endswith(".ovr") and refusals[0] > 0:
            refusals[0] -= 1
            error = PermissionError(13, "プロセスはファイルにアクセスできません。別のプロセスが使用中です。", str(src))
            error.winerror = 32
            raise error
        return real(src, dst)

    sleep = time.sleep

    def waited(seconds):
        # (The pauses between the tries only: gdaladdo's process is waited for with pauses too.)
        if sys._getframe(1).f_code.co_name == "replace_retrying":
            waits.append(seconds)
        else:
            sleep(seconds)

    monkeypatch.setattr(os, "replace", refuse)
    monkeypatch.setattr(time, "sleep", waited)
    outcome = overviews_io.build_external(path, OverviewOptions(min_size=256))
    assert outcome.kind == overviews_io.BUILT and refusals == [0] and waits == list(REPLACE_WAITS[:3])
    assert overview_check.check(path).ok and not [n for n in os.listdir(tmp_path) if n.endswith(".part")]
