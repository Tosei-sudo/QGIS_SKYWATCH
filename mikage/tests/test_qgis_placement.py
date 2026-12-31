"""
画像の置き直し (core/placement.py, qgis_io/placement_io.py): tsudo 2026-12-17
「SARのMLA画像が…場所はあってるんだけど角度がうまくフィットしてない」. A GeoTIFF
with the pixel size and several tie points (GDAL keeps only the first: north
up), and a north-up geotransform beside an RPC model turning the image
(QGIS never uses the RPC), are placed as the file says. Then (iQPS L1.1 MLA, 「まだ治ってなかった」): the pixel
size and a tie point beside a turning transformation matrix (GDAL drops the
matrix).
"""
import io
import math
import os
import shutil
import struct

import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsPointXY, QgsProject, QgsRaster, QgsRasterLayer  # noqa: E402

from mikage.core import placement as core  # noqa: E402
from mikage.qgis_io import local_copy_io, placement_io, raster_facts  # noqa: E402
from mikage.qgis_io.obs_images import file_name, gdal_metadata, image_path  # noqa: E402

W, H, PIXEL = 400, 300, 10.0
X0, Y0 = 380000.0, 3945000.0
TURN = 30.0  # the image's columns run 30° anticlockwise from east (as a SAR image along its track)
EPSG = 32654


def where(c, r, turn=TURN):
    """Where pixel corner (c, r) of the test image is (UTM 54N): turned `turn`° about its top-left corner."""
    a = math.radians(turn)
    return X0 + c * PIXEL * math.cos(a) + r * PIXEL * math.sin(a), Y0 + c * PIXEL * math.sin(a) - r * PIXEL * math.cos(a)


def picture():
    """Float32 like a SAR amplitude: a bar of 100 along the columns through the middle rows, 50 down the first columns."""
    a = np.zeros((H, W), np.float32)
    a[140:160, :] = 100
    a[:, 0:10] = 50
    return a


def write_geotiff(path, data, scale=None, ties=(), matrix=None, point=False, big=False):
    """
    A GeoTIFF written by hand (GDAL cannot write the pixel size and several
    tie points together): one strip of float32 (complex64: complex pixels as
    a SAR SLC), the given placing tags, UTM 54N.
    """
    e = "<"
    h, w = data.shape
    complex_pixels = np.iscomplexobj(data)
    pixels = data.astype("<c8" if complex_pixels else "<f4").tobytes()
    geokeys = [1, 1, 0, 3, 1024, 0, 1, 1, 1025, 0, 1, 2 if point else 1, 3072, 0, 1, EPSG]
    entries = [(256, 4, [w]), (257, 4, [h]), (258, 3, [64 if complex_pixels else 32]), (259, 3, [1]), (262, 3, [1]),
               (273, 4, [0]), (277, 3, [1]), (278, 4, [h]), (279, 4, [len(pixels)]), (284, 3, [1]),
               (339, 3, [6 if complex_pixels else 3])]
    if scale is not None:
        entries.append((33550, 12, list(scale)))
    if ties:
        entries.append((33922, 12, [v for t in ties for v in t]))
    if matrix is not None:
        entries.append((34264, 12, list(matrix)))
    entries.append((34735, 3, geokeys))
    entries.sort()
    fmt = {3: "H", 4: "I", 12: "d"}
    head = 16 if big else 8
    entry_len, count_len, next_len = (20, 8, 8) if big else (12, 2, 4)
    ifd_len = count_len + len(entries) * entry_len + next_len
    inline = 8 if big else 4
    extra = io.BytesIO()
    extra_at = head + ifd_len
    out_entries = []
    for tag, kind, values in entries:
        raw = struct.pack(e + fmt[kind] * len(values), *values)
        if len(raw) <= inline:
            out_entries.append((tag, kind, len(values), raw.ljust(inline, b"\0")))
        else:
            at = extra_at + extra.tell()
            extra.write(raw)
            if extra.tell() % 2:
                extra.write(b"\0")
            out_entries.append((tag, kind, len(values), struct.pack(e + ("Q" if big else "I"), at)))
    strip_at = extra_at + extra.tell()
    with open(path, "wb") as f:
        if big:
            f.write(b"II" + struct.pack(e + "HHHQ", 43, 8, 0, head))
        else:
            f.write(b"II" + struct.pack(e + "HI", 42, head))
        f.write(struct.pack(e + ("Q" if big else "H"), len(entries)))
        for tag, kind, n, value in out_entries:
            if tag == 273:
                value = struct.pack(e + ("Q" if big else "I"), strip_at) if big else struct.pack(e + "I", strip_at)
                kind = 16 if big else 4
            f.write(struct.pack(e + ("HHQ" if big else "HHI"), tag, kind, n) + value)
        f.write(struct.pack(e + ("Q" if big else "I"), 0))
        f.write(extra.getvalue())
        f.write(pixels)
    return str(path)


def grid_ties(turn=TURN, point=False):
    """Tie points on a 3 × 3 grid of the image (raster i, j, k, x, y, z), placed turned."""
    half = 0.5 if point else 0.0
    out = []
    for c in (0, W / 2, W):
        for r in (0, H / 2, H):
            x, y = where(c + half, r + half, turn)
            out.append((c, r, 0.0, x, y, 0.0))
    return out


def turning_matrix(turn=TURN):
    """ModelTransformationTag of the test image turned `turn`° (raster corner (0, 0) at its top left)."""
    a = math.radians(turn)
    return (PIXEL * math.cos(a), PIXEL * math.sin(a), 0, X0, PIXEL * math.sin(a), -PIXEL * math.cos(a), 0, Y0,
            0, 0, 0, 0, 0, 0, 0, 1)


def matrix_tif(path, turn=TURN):
    """The pixel size, one tie point (the image's centre, where it is) and a matrix turning the image: GDAL drops the matrix."""
    centre = (W / 2, H / 2, 0.0, *where(W / 2, H / 2, turn), 0.0)
    return write_geotiff(path, picture(), scale=(PIXEL, PIXEL, 0), ties=[centre], matrix=turning_matrix(turn))


def turned_tif(path, **kw):
    """Like the images reported: the pixel size and a tie point grid of an image turned 30°."""
    return write_geotiff(path, picture(), scale=(PIXEL, PIXEL, 0), ties=grid_ties(), **kw)


def value_at(layer, x, y):
    """The layer's band 1 at a map place (its CRS)."""
    found = layer.dataProvider().identify(QgsPointXY(x, y), QgsRaster.IdentifyFormat.IdentifyFormatValue).results()
    return found.get(1)


@pytest.fixture(autouse=True)
def fresh():
    raster_facts.forget()
    yield
    raster_facts.forget()
    QgsProject.instance().removeAllMapLayers()


# ---- the file's own tags ----

@pytest.mark.parametrize("big", [False, True])
def test_the_tie_points_gdal_drops_are_read_from_the_tiff(tmp_path, big):
    path = turned_tif(tmp_path / "t.tif", big=big)
    ds = gdal.Open(path)
    # GDAL: the first tie point and the pixel size, north up; no GCPs.
    assert ds.GetGeoTransform() == pytest.approx((X0, PIXEL, 0, Y0, 0, -PIXEL))
    assert ds.GetGCPCount() == 0
    tags = core.read_geotiff_tags(path)
    assert tags.scale == (PIXEL, PIXEL, 0) and len(tags.ties) == 9 and tags.matrix is None
    assert tags.ties[4][:2] == (W / 2, H / 2) and tags.ties[4][3:5] == pytest.approx(where(W / 2, H / 2))
    assert core.read_geotiff_tags(str(tmp_path / "missing.tif")) is None
    (tmp_path / "x.txt").write_text("not a tiff")
    assert core.read_geotiff_tags(str(tmp_path / "x.txt")) is None


def test_tie_points_that_agree_with_north_up_change_nothing():
    gt = (X0, PIXEL, 0, Y0, 0, -PIXEL)
    agreeing = core.GeoTiffTags(scale=(PIXEL, PIXEL, 0), ties=tuple(grid_ties(turn=0)))
    assert core.ignored_tie_points(agreeing, gt) == []
    turned = core.GeoTiffTags(scale=(PIXEL, PIXEL, 0), ties=tuple(grid_ties()))
    gcps = core.ignored_tie_points(turned, gt)
    assert len(gcps) == 9 and gcps[8][:2] == (W, H)
    # Fewer than three, or all on one line: they place nothing in two directions.
    assert core.ignored_tie_points(core.GeoTiffTags(scale=(PIXEL, PIXEL, 0), ties=turned.ties[:2]), gt) == []
    line = tuple(t for t in turned.ties if t[0] == 0)
    assert core.ignored_tie_points(core.GeoTiffTags(scale=(PIXEL, PIXEL, 0), ties=line), gt) == []
    # A single tie point and the pixel size (or a transformation matrix): GDAL reads it all.
    assert core.ignored_tie_points(core.GeoTiffTags(scale=(PIXEL, PIXEL, 0), ties=turned.ties[:1]), gt) == []
    assert core.ignored_tie_points(core.GeoTiffTags(ties=turned.ties, matrix=(1,) * 16), gt) == []
    # Pixels as points: a tie point names a pixel's centre (GDAL's numbering: + 0.5).
    point = core.GeoTiffTags(scale=(PIXEL, PIXEL, 0), ties=tuple(grid_ties(point=True)))
    assert core.ignored_tie_points(point, gt, point=True)[0][:2] == (0.5, 0.5)


def test_the_matrix_gdal_drops_beside_the_pixel_size_and_a_tie_point(tmp_path):
    path = matrix_tif(tmp_path / "m.tif")
    ds = gdal.Open(path)
    # GDAL: the tie point and the pixel size, north up, around the right centre; the matrix dropped.
    gt = ds.GetGeoTransform()
    assert gt[2] == gt[4] == 0 and gt[1] == PIXEL and ds.GetGCPCount() == 0
    tags = core.read_geotiff_tags(path)
    assert tags.matrix == pytest.approx(turning_matrix()) and len(tags.ties) == 1
    gcps = core.ignored_matrix(tags, gt, (W, H))
    assert [g[:2] for g in gcps] == [(0, 0), (W, 0), (W, H), (0, H), (W / 2, H / 2)]
    assert gcps[2][2:4] == pytest.approx(where(W, H)) and gcps[4][2:4] == pytest.approx(where(W / 2, H / 2))
    assert core.ignored_matrix(tags, gt, (W, H), point=True)[0][:2] == (0.5, 0.5)
    # A matrix agreeing with north up, a matrix without the pixel size (GDAL reads it), none: nothing.
    north = core.GeoTiffTags(scale=(PIXEL, PIXEL, 0), ties=tags.ties[:1], matrix=turning_matrix(0))
    assert core.ignored_matrix(north, (X0, PIXEL, 0, Y0, 0, -PIXEL), (W, H)) == []
    assert core.ignored_matrix(core.GeoTiffTags(ties=tags.ties, matrix=tags.matrix), gt, (W, H)) == []
    assert core.ignored_matrix(core.GeoTiffTags(scale=tags.scale, ties=tags.ties), gt, (W, H)) == []
    assert core.ignored_matrix(core.GeoTiffTags(scale=tags.scale, ties=tags.ties, matrix=(0,) * 16), gt, (W, H)) == []
    # Several tie points beside it: they place the image (GDAL drops both).
    both = core.GeoTiffTags(scale=tags.scale, ties=tuple(grid_ties()), matrix=tags.matrix)
    assert core.ignored_matrix(both, (X0, PIXEL, 0, Y0, 0, -PIXEL), (W, H)) == []
    assert len(core.ignored_tie_points(both, (X0, PIXEL, 0, Y0, 0, -PIXEL))) == 9


def test_turns_between_two_placings():
    north = core.axes([(0, 1), (1, 1), (1, 0), (0, 0)])
    a = math.radians(20)
    turned = core.axes([(0, 0), (math.cos(a), math.sin(a)), (math.cos(a) + math.sin(a), math.sin(a) - math.cos(a)),
                        (math.sin(a), -math.cos(a))])
    assert core.turn_between(north, turned) == pytest.approx(20)
    assert core.rpc_turned(north, turned) == pytest.approx(20)
    assert core.rpc_turned(north, north) is None
    mirrored = core.axes([(1, 1), (0, 1), (0, 0), (1, 0)])
    assert core.turn_between(north, mirrored) == 180
    assert core.turn_between(north, None) is None and core.axes([(0, 0)] * 4) is None


# ---- placed on the map ----

def test_an_image_with_dropped_tie_points_is_placed_by_them(tmp_path):
    path = turned_tif(tmp_path / "STRIX_MLA.tif")
    layer = QgsRasterLayer(path, "STRIX_MLA", "gdal")
    QgsProject.instance().addMapLayer(layer)
    bar_end = where(W - 20, 150)  # on the bar, near its far end
    assert value_at(layer, *bar_end) != 100  # as GDAL reads it: north up, the bar elsewhere

    class Bar:
        said = []

        def pushInfo(self, title, text):
            self.said.append((title, text))

    placed = placement_io.layers_added([layer], Bar(), folder=str(tmp_path / "placed"))
    assert placed == [layer] and layer.isValid()
    assert Bar.said == [("画像の位置", "STRIX_MLA をファイル内の基準点 9 点で配置（QGIS は 1 点目のみを使用し、北が上の向きで配置するため）")]
    # Turned as the tie points say: the bar where they put it, the corners where they are.
    assert value_at(layer, *bar_end) == pytest.approx(100)
    assert value_at(layer, *where(5, 50)) == pytest.approx(50)
    xs, ys = zip(*(where(c, r) for c, r in ((0, 0), (W, 0), (W, H), (0, H))))
    e = layer.extent()
    assert (e.xMinimum(), e.yMinimum(), e.xMaximum(), e.yMaximum()) == pytest.approx((min(xs), min(ys), max(xs), max(ys)), abs=2 * PIXEL)
    assert layer.crs().authid() == f"EPSG:{EPSG}"
    # Clear around the turned image (QGIS's warp adds an alpha band, the file having no no-data value), not black.
    assert layer.bandCount() == 2 and layer.renderer().alphaBand() == 2
    corner = layer.dataProvider().identify(QgsPointXY(e.xMaximum() - PIXEL, e.yMinimum() + PIXEL),
                                           QgsRaster.IdentifyFormat.IdentifyFormatValue).results()
    assert corner.get(2) == 0
    # The layer reads a VRT under the image's name; MIKAGE knows the image by it.
    vrt = layer.source()
    assert os.path.basename(vrt) == "STRIX_MLA.tif" and vrt != path and placement_io.read_by(vrt) == path
    assert layer.customProperty(placement_io.PLACED) == path and layer.customProperty(placement_io.PLACED_HOW) == "ties"
    assert file_name(layer) == "STRIX_MLA.tif" and image_path(layer) == path
    assert gdal_metadata(layer).get("AREA_OR_POINT") == "Area"
    # Once only; the VRT is reused for the same file, and read back by its folder's note after a restart.
    assert placement_io.layers_added([layer], Bar(), folder=str(tmp_path / "placed")) == []
    other = QgsRasterLayer(path, "again", "gdal")
    placement_io.layers_added([other], None, folder=str(tmp_path / "placed"))
    assert other.source() == vrt
    placement_io._known.clear()
    assert placement_io.read_by(vrt) == path and placement_io.read_by(path) is None


def test_an_image_whose_matrix_gdal_drops_is_placed_by_it(tmp_path):
    path = matrix_tif(tmp_path / "QPS_MLA.tif")
    layer = QgsRasterLayer(path, "QPS_MLA", "gdal")
    bar_end = where(W - 20, 150)
    assert value_at(layer, *bar_end) != 100  # as GDAL reads it: north up about the right centre

    class Bar:
        said = []

        def pushInfo(self, title, text):
            self.said.append((title, text))

    assert placement_io.layers_added([layer], Bar(), folder=str(tmp_path / "placed")) == [layer]
    assert Bar.said == [("画像の位置", "QPS_MLA をファイル内の変換行列（回転を含む）で配置（QGIS は画素の大きさと基準点のみを使用し、北が上の向きで配置するため）")]
    assert value_at(layer, *bar_end) == pytest.approx(100)
    assert value_at(layer, *where(5, 50)) == pytest.approx(50)
    assert value_at(layer, *where(W - 5, 50)) == pytest.approx(0)
    assert layer.customProperty(placement_io.PLACED_HOW) == "matrix" and layer.renderer().alphaBand() == 2
    assert placement_io.read_by(layer.source()) == path and file_name(layer) == "QPS_MLA.tif"
    # The MIKAGE log says how the file says where it is (what to ask for when an image is still off).
    told = placement_io.described(gdal.Open(path), path, placement_io.decide_path(path))
    assert told == ("QPS_MLA.tif の位置情報: GDAL の読み取り結果 = 北が上（画素 10 × 10）・画素の大きさ あり・基準点 1 点・変換行列 あり・RPC なし・GCP 0 点・AREA_OR_POINT=Area → ファイル内の変換行列（回転を含む）で配置（QGIS は画素の大きさと基準点のみを使用し、北が上の向きで配置するため）"
                    "")
    plain = write_geotiff(tmp_path / "plain.tif", picture(), scale=(PIXEL, PIXEL, 0), ties=grid_ties()[:1])
    assert placement_io.described(gdal.Open(plain), plain, None).endswith("基準点 1 点・変換行列 なし・RPC なし・GCP 0 点・AREA_OR_POINT=Area → GDAL の読み取り結果どおりに表示"
                                                                           "")
    (tmp_path / "x.png").write_bytes(b"")
    assert placement_io.described(None, str(tmp_path / "x.png"), None) is None


def test_images_gdal_reads_whole_are_left_as_they_are(tmp_path):
    north = write_geotiff(tmp_path / "north.tif", picture(), scale=(PIXEL, PIXEL, 0), ties=grid_ties(turn=0))
    one = write_geotiff(tmp_path / "one.tif", picture(), scale=(PIXEL, PIXEL, 0), ties=grid_ties()[:1])
    a = math.radians(TURN)
    matrix = (PIXEL * math.cos(a), PIXEL * math.sin(a), 0, X0, PIXEL * math.sin(a), -PIXEL * math.cos(a), 0, Y0,
              0, 0, 0, 0, 0, 0, 0, 1)
    rotated = write_geotiff(tmp_path / "rotated.tif", picture(), matrix=matrix)
    agreeing = matrix_tif(tmp_path / "agreeing.tif", turn=0)
    layers = [QgsRasterLayer(p, os.path.basename(p), "gdal") for p in (north, one, rotated, agreeing)]
    assert placement_io.layers_added(layers, None, folder=str(tmp_path / "placed")) == []
    assert [layer.source() for layer in layers] == [north, one, rotated, agreeing]
    # (QGIS turns the one with a rotated geotransform itself.)
    assert value_at(layers[2], *where(W - 20, 150)) == pytest.approx(100)


def rpc_tif(path, rpc_turn, gt_turn=0.0):
    """
    A Float32 image in WGS 84 with a north-up geotransform and an RPC model
    turning it `rpc_turn`° (anticlockwise, about the centre).
    """
    w, h, step = 200, 150, 0.0001
    lon0, lat0 = 139.70, 35.63
    ds = gdal.GetDriverByName("GTiff").Create(str(path), w, h, 1, gdal.GDT_Float32)
    a = picture()[::2, ::2]
    ds.GetRasterBand(1).WriteArray(a)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds.SetGeoTransform((lon0 - w / 2 * step, step, 0, lat0 + h / 2 * step, 0, -step))
    # Normalised: lon_n = (lon - LONG_OFF) / LONG_SCALE …; samp_n, line_n turned from them (line runs south).
    t = math.radians(rpc_turn)
    k = math.cos(math.radians(lat0))
    sx, sy = (w / 2) * step, (h / 2) * step  # LONG_SCALE, LAT_SCALE: the image's half sizes in degrees
    # samp_n = (cos t · x + sin t · y) with x = lon_n·(sx k), y = lat_n·sy in metres-like units, scaled back.
    zeros = ["0"] * 20

    def coeffs(lon_c, lat_c):
        c = list(zeros)
        c[1], c[2] = f"{lon_c:.12g}", f"{lat_c:.12g}"
        return " ".join(c)

    # x' = cos t·(sx k)·lon_n + sin t·sy·lat_n ; y' = −sin t·(sx k)·lon_n + cos t·sy·lat_n  (east, north)
    # samp_n = x' / (sx k) (columns east), line_n = −y' / sy (rows south)
    samp = coeffs(math.cos(t), math.sin(t) * sy / (sx * k))
    line = coeffs(math.sin(t) * (sx * k) / sy, -math.cos(t))
    one = " ".join(["1"] + ["0"] * 19)
    ds.SetMetadata({"LINE_OFF": str(h / 2), "SAMP_OFF": str(w / 2), "LAT_OFF": str(lat0), "LONG_OFF": str(lon0),
                    "HEIGHT_OFF": "0", "LINE_SCALE": str(h / 2), "SAMP_SCALE": str(w / 2), "LAT_SCALE": str(sy),
                    "LONG_SCALE": str(sx), "HEIGHT_SCALE": "100", "LINE_NUM_COEFF": line, "LINE_DEN_COEFF": one,
                    "SAMP_NUM_COEFF": samp, "SAMP_DEN_COEFF": one}, "RPC")
    ds = None
    return str(path)


def test_a_north_up_image_whose_rpc_turns_it_is_placed_by_the_rpc(tmp_path):
    path = rpc_tif(tmp_path / "grd.tif", rpc_turn=25)
    decision = placement_io.decide_path(path)
    assert decision.how == "rpc" and decision.turn == pytest.approx(25, abs=1)
    layer = QgsRasterLayer(path, "grd", "gdal")
    assert placement_io.layers_added([layer], None, folder=str(tmp_path / "placed")) == [layer]
    ds = gdal.Open(layer.source())
    assert ds.GetGeoTransform(can_return_null=True) is None and ds.GetMetadata("RPC")
    assert layer.crs().authid() == "EPSG:4326" and layer.customProperty(placement_io.PLACED_HOW) == "rpc"
    # Placed as the RPC says: the bar's far end turned 25° about the centre.
    t = math.radians(25)
    k = math.cos(math.radians(35.63))
    dx = (W / 2 - 20) / 2 * 0.0001  # from the centre along the bar (half-size image), in degrees east before turning
    lon, lat = 139.70 + dx * math.cos(t), 35.63 + dx * k * math.sin(t)
    assert value_at(layer, lon, lat) == pytest.approx(100)
    assert image_path(layer) == path and file_name(layer) == "grd.tif"


def test_an_rpc_agreeing_with_the_geotransform_changes_nothing(tmp_path):
    # As an optical ortho image carrying its RPC: placed by its geotransform as before.
    path = rpc_tif(tmp_path / "ortho.tif", rpc_turn=0.5)
    assert placement_io.decide_path(path) is None
    layer = QgsRasterLayer(path, "ortho", "gdal")
    assert placement_io.layers_added([layer], None, folder=str(tmp_path / "placed")) == []


def test_a_project_names_the_image_and_a_copy_is_read_placed(tmp_path):
    (tmp_path / "share").mkdir()
    path = turned_tif(tmp_path / "share" / "img.tif")
    layer = QgsRasterLayer(path, "img", "gdal")
    project = QgsProject.instance()
    project.addMapLayer(layer)
    placement_io.layers_added([layer], None, folder=str(tmp_path / "placed"))
    # Saved: the image, placed again when opened.
    written = local_copy_io._written_source(layer, project)
    assert written is not None and written.endswith("img.tif") and "placed" not in written
    # Copied to this PC (localCopy): read through a VRT of the copy, still known as the image on the share.
    copy = tmp_path / "copies" / "img.tif"
    copy.parent.mkdir()
    shutil.copyfile(path, copy)
    local_copy_io._remember(str(copy), path)
    assert local_copy_io._reads(layer, path)
    switched = local_copy_io.switch_layers(path, str(copy))
    assert switched == [layer]
    assert placement_io.read_by(layer.source()) == str(copy) and layer.customProperty(placement_io.PLACED) == str(copy)
    assert image_path(layer) == path and local_copy_io._copy_read(layer.source()) == str(copy)
    assert value_at(layer, *where(W - 20, 150)) == pytest.approx(100)
    assert placement_io.written_image(layer) == path


def test_complex_images_are_placed_by_their_tie_points_too(tmp_path):
    from mikage.qgis_io.complex_sar import build_vrt

    path = write_geotiff(tmp_path / "slc.tif", (picture() + 0j).astype(np.complex64), scale=(PIXEL, PIXEL, 0), ties=grid_ties())
    assert gdal.Open(path).GetRasterBand(1).DataType == gdal.GDT_CFloat32
    vrt = build_vrt(path, "amplitude", str(tmp_path / "cache"))
    ds = gdal.Open(vrt)
    assert ds.GetGeoTransform(can_return_null=True) is None and ds.GetGCPCount() == 9
    assert ".amplitude-ties.vrt" in vrt
    layer = QgsRasterLayer(vrt, "slc", "gdal")
    assert value_at(layer, *where(W - 20, 150)) == pytest.approx(100)


def test_the_scripting_api_reads_the_turned_footprint(tmp_path):
    from mikage.qgis_io.catalog_script import read_raster

    path = turned_tif(tmp_path / "t.tif")
    info = read_raster(path)
    assert info.placed_by == "gcps"
    to = osr.CoordinateTransformation(_utm(), _wgs84())
    expected = [to.TransformPoint(*where(c, r))[:2] for c, r in ((0, 0), (W, 0), (W, H), (0, H))]
    assert [tuple(p) for p in info.footprint[:4]] == [pytest.approx(e, abs=1e-4) for e in expected]


def _utm():
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(EPSG)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _wgs84():
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def test_the_plugin_places_an_image_added_in_any_way(tmp_path, monkeypatch):
    """Added like any layer (Add Layer, drag and drop, a project): placed before the docks see it, its pyramids for what it reads."""
    from mikage.features.rendering import Rendering
    from mikage.qgis_io import overviews_io, settings
    from mikage.qgis_io.prefs import maps as map_prefs
    from mikage.tests.feature_harness import small_plugin
    from mikage.tests.qgis_fakes import FakeIface

    monkeypatch.setattr(placement_io, "default_folder", lambda: str(tmp_path / "placed"))
    asked = []
    monkeypatch.setattr(overviews_io, "layers_added", lambda layers, bar=None: asked.extend(layer.source() for layer in layers))
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    settings.set_config_source(str(config))
    map_prefs.set_startup_layers_on(False)
    plugin = small_plugin(FakeIface(), Rendering)
    plugin.initGui()
    try:
        path = turned_tif(tmp_path / "mla.tif")
        layer = QgsRasterLayer(path, "mla", "gdal")
        QgsProject.instance().addMapLayer(layer)
        assert placement_io.read_by(layer.source()) == path
        assert asked == [layer.source()]
        assert value_at(layer, *where(W - 20, 150)) == pytest.approx(100)
    finally:
        QgsProject.instance().removeAllMapLayers()
        plugin.unload()
        settings.set_config_source("")


def test_a_saved_project_opens_the_image_placed_again(tmp_path):
    path = turned_tif(tmp_path / "img.tif")
    project = QgsProject.instance()
    layer = QgsRasterLayer(path, "img", "gdal")
    project.addMapLayer(layer)
    placement_io.layers_added([layer], None, folder=str(tmp_path / "placed"))
    qgs = str(tmp_path / "p.qgs")
    from mikage.qgis_io import local_copy_io as lc

    project.writeMapLayer.connect(lambda lay, element, doc: lc.layer_written(lay, element, doc, project))
    assert project.write(qgs)
    text = open(qgs, encoding="utf-8").read()
    assert "placed" not in text.split("<datasource>")[1].split("</datasource>")[0]
    project.clear()
    assert project.read(qgs)
    read = list(project.mapLayers().values())[0]
    assert placement_io.read_by(read.source()) is None and read.customProperty(placement_io.PLACED)
    # Placed again (layersAdded in the plugin), though it kept the properties of the layer placed then.
    assert placement_io.layers_added([read], None, folder=str(tmp_path / "placed")) == [read]
    assert placement_io.read_by(read.source()) == path
