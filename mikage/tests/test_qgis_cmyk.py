"""
CMYK を RGB に変換 in QGIS: CMYK GeoTIFFs (marked or not, 8 and 16 bits,
with no data, an alpha band or a mask, GCPs and RPCs) made 3-band RGB
GeoTIFFs with GDAL (qgis_io.cmyk_io), and the Processing algorithm.
"""
import numpy as np
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from osgeo import gdal, osr  # noqa: E402
from qgis.core import (  # noqa: E402
    QgsApplication, QgsMultiBandColorRenderer, QgsProcessingContext, QgsProcessingFeedback, QgsProject, QgsRasterLayer,
)

from mikage.qgis_io import cmyk_io as io  # noqa: E402

gdal.UseExceptions()

#: Paper, cyan, magenta, yellow, black, red (M + Y), half black, and (40, 80, 120, 160) of 255.
INKS = np.array([[0, 255, 0, 0, 0, 0, 0, 40],
                 [0, 0, 255, 0, 0, 255, 0, 80],
                 [0, 0, 0, 255, 0, 255, 0, 120],
                 [0, 0, 0, 0, 255, 0, 127, 160]], np.float64)
RGB = [[255, 0, 255, 255, 0, 255, 128, 80],
       [255, 255, 0, 255, 0, 0, 128, 65],
       [255, 255, 255, 0, 0, 0, 128, 50]]
GT = (500000, 2, 0, 4000000, 0, -2)


def write(path, inks, dtype=gdal.GDT_Byte, marked=True, no_data=None, alpha=None, options=(), interpretations=None):
    """A GeoTIFF of `inks` (bands × rows × columns; one row is made two), marked CMYK or not, in UTM 54N."""
    inks = np.asarray(inks)
    if inks.ndim == 2:
        inks = np.stack([inks, inks], axis=1)
    count = inks.shape[0] + (1 if alpha is not None else 0)
    opts = ["COMPRESS=DEFLATE"] + (["PHOTOMETRIC=CMYK"] if marked else []) + (["ALPHA=YES"] if alpha is not None else []) + list(options)
    ds = gdal.GetDriverByName("GTiff").Create(str(path), inks.shape[2], inks.shape[1], count, dtype, opts)
    ds.SetGeoTransform(GT)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32654)
    ds.SetProjection(srs.ExportToWkt())
    for i in range(inks.shape[0]):
        band = ds.GetRasterBand(i + 1)
        band.WriteArray(inks[i])
        if no_data is not None:
            band.SetNoDataValue(no_data)
        if interpretations:
            band.SetColorInterpretation(interpretations[i])
    if alpha is not None:
        ds.GetRasterBand(count).WriteArray(np.stack([alpha, alpha]))
    ds = None
    return str(path)


def read(path):
    ds = gdal.Open(path)
    return ds, ds.ReadAsArray()[:, 0, :]


def test_an_8_bit_cmyk_tiff_gdal_shows_as_rgba(tmp_path):
    src = write(tmp_path / "c.tif", INKS)
    shown = gdal.Open(src)
    assert shown.RasterCount == 4 and shown.GetRasterBand(4).GetColorInterpretation() == gdal.GCI_AlphaBand  # libtiff's RGBA
    out = str(tmp_path / "rgb.tif")
    r = io.cmyk_to_rgb(src, out)
    assert (r.bands, r.found, r.full, r.data_type, r.no_data) == ((1, 2, 3, 4), "marked", 255, "Byte", None)
    ds, rgb = read(out)
    assert rgb.tolist() == RGB
    assert ds.RasterCount == 3 and [ds.GetRasterBand(b).GetColorInterpretation() for b in (1, 2, 3)] == [
        gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand]
    assert ds.GetGeoTransform() == GT and ds.GetSpatialRef().GetAuthorityCode(None) == "32654"
    assert ds.GetRasterBand(1).GetNoDataValue() is None
    # JPEG inside: the same.
    src = write(tmp_path / "j.tif", np.full((4, 16, 16), 0) + np.array([40, 80, 120, 160])[:, None, None], options=["COMPRESS=JPEG"])
    io.cmyk_to_rgb(src, str(tmp_path / "j_rgb.tif"))
    assert read(str(tmp_path / "j_rgb.tif"))[1][:, 0].tolist() == pytest.approx([80, 65, 50], abs=3)


def test_16_bits_kept_or_made_8_bits(tmp_path):
    src = write(tmp_path / "c16.tif", INKS * 257, gdal.GDT_UInt16)
    r = io.cmyk_to_rgb(src, str(tmp_path / "keep.tif"))
    assert (r.full, r.out_full, r.data_type) == (65535, 65535, "UInt16")
    ds, rgb = read(str(tmp_path / "keep.tif"))
    assert gdal.GetDataTypeName(ds.GetRasterBand(1).DataType) == "UInt16"
    assert (np.abs(rgb / 257 - np.array(RGB)) <= 1).all()
    r = io.cmyk_to_rgb(src, str(tmp_path / "byte.tif"), data_type=io.BYTE)
    assert r.data_type == "Byte" and read(str(tmp_path / "byte.tif"))[1].tolist() == RGB
    # 12 bits in 16: 4095 is 100 %, and the output stays 12 bits.
    src = write(tmp_path / "c12.tif", INKS * 4095 / 255, gdal.GDT_UInt16, options=["NBITS=12"])
    r = io.cmyk_to_rgb(src, str(tmp_path / "c12_rgb.tif"))
    assert r.full == 4095 and gdal.Open(str(tmp_path / "c12_rgb.tif")).GetRasterBand(1).GetMetadataItem("NBITS", "IMAGE_STRUCTURE") == "12"
    assert (np.abs(read(str(tmp_path / "c12_rgb.tif"))[1].astype(float) * 255 / 4095 - np.array(RGB)) <= 1).all()


def test_bands_not_marked_guessed_chosen_or_refused(tmp_path):
    # Not marked: 4 bands of 8 bits GDAL writes as RGB (and a fourth band), or as gray.
    for photometric in ("RGB", "MINISBLACK"):
        src = write(tmp_path / f"plain_{photometric}.tif", INKS, marked=False, options=[f"PHOTOMETRIC={photometric}"])
        r = io.cmyk_to_rgb(src, str(tmp_path / "plain_rgb.tif"))
        assert r.found == "guessed" and read(str(tmp_path / "plain_rgb.tif"))[1].tolist() == RGB
    # K, Y, M, C in the file: the bands chosen. GDAL writes 4 bands of 8 bits as RGBA by default: the "alpha" is cyan here.
    src = write(tmp_path / "kymc.tif", INKS[::-1], marked=False)
    assert gdal.Open(src).GetRasterBand(4).GetColorInterpretation() == gdal.GCI_AlphaBand
    with pytest.raises(io.CmykError, match="バンドを選択"):
        io.cmyk_to_rgb(src, str(tmp_path / "x.tif"))
    r = io.cmyk_to_rgb(src, str(tmp_path / "kymc_rgb.tif"), bands=(4, 3, 2, 1))
    assert r.found == "chosen" and read(str(tmp_path / "kymc_rgb.tif"))[1].tolist() == RGB
    with pytest.raises(io.CmykError, match="別々のバンド"):
        io.cmyk_to_rgb(src, str(tmp_path / "x.tif"), bands=(1, 1, 2, 3))
    with pytest.raises(io.CmykError, match="E504"):
        io.cmyk_to_rgb(src, str(tmp_path / "x.tif"), bands=(1, 2, 3, 5))
    # An RGBA image (three value bands), and three bands of another kind: refused.
    rgba = write(tmp_path / "rgba.tif", INKS, marked=False, options=["PHOTOMETRIC=RGB", "ALPHA=YES"])
    assert gdal.Open(rgba).GetRasterBand(1).GetColorInterpretation() == gdal.GCI_RedBand
    with pytest.raises(io.CmykError, match="CMYK の画像以外"):
        io.cmyk_to_rgb(rgba, str(tmp_path / "x.tif"))
    three = write(tmp_path / "three.tif", INKS[:3], marked=False, options=["PHOTOMETRIC=MINISBLACK"])
    with pytest.raises(io.CmykError, match="4 バンドを含まない"):
        io.cmyk_to_rgb(three, str(tmp_path / "x.tif"))
    with pytest.raises(io.CmykError, match="E503"):
        io.cmyk_to_rgb(str(tmp_path / "none.tif"), str(tmp_path / "x.tif"))


def test_no_data_an_alpha_band_and_a_mask(tmp_path):
    # No data 0 (all four inks 0 = no value): kept, and real 0s in a band move to 1.
    inks = INKS.copy()
    src = write(tmp_path / "nd.tif", inks, no_data=0)
    r = io.cmyk_to_rgb(src, str(tmp_path / "nd_rgb.tif"))
    ds, rgb = read(str(tmp_path / "nd_rgb.tif"))
    assert r.no_data == 0 and all(ds.GetRasterBand(b).GetNoDataValue() == 0 for b in (1, 2, 3))
    assert rgb[:, 0].tolist() == [0, 0, 0]  # the paper pixel is the no-data one
    assert rgb[:, 1].tolist() == [1, 255, 255] and rgb[:, 4].tolist() == [1, 1, 1]
    # An alpha band (a fifth band in the CMYK file): transparent → no data 0.
    alpha = np.array([0, 255, 255, 255, 255, 255, 255, 128])
    src = write(tmp_path / "a.tif", INKS, alpha=alpha)
    r = io.cmyk_to_rgb(src, str(tmp_path / "a_rgb.tif"))
    ds, rgb = read(str(tmp_path / "a_rgb.tif"))
    assert r.bands == (1, 2, 3, 4) and r.no_data == 0 and ds.RasterCount == 3
    assert rgb[:, 0].tolist() == [0, 0, 0] and rgb[:, 1].tolist() == [1, 255, 255] and rgb[:, 7].tolist() == RGB_COLUMN(7)
    # A mask (not marked, 16 bits): the same.
    src = write(tmp_path / "m.tif", INKS * 257, gdal.GDT_UInt16, marked=False)
    ds = gdal.Open(src, gdal.GA_Update)
    ds.CreateMaskBand(gdal.GMF_PER_DATASET)
    ds.GetRasterBand(1).GetMaskBand().WriteArray(np.stack([alpha, alpha]).astype(np.uint8))
    ds = None
    r = io.cmyk_to_rgb(src, str(tmp_path / "m_rgb.tif"))
    rgb = read(str(tmp_path / "m_rgb.tif"))[1]
    assert r.no_data == 0 and rgb[:, 0].tolist() == [0, 0, 0] and rgb[:, 1].tolist() == [1, 65535, 65535]


def RGB_COLUMN(i):  # noqa: N802 (a table's column)
    return [row[i] for row in RGB]


def test_gcps_rpcs_and_metadata_kept(tmp_path):
    src = write(tmp_path / "g.tif", INKS)
    ds = gdal.Open("GTIFF_RAW:" + src, gdal.GA_Update)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetGCPs([gdal.GCP(139.7, 35.7, 0, 0, 0), gdal.GCP(139.8, 35.7, 0, 8, 0), gdal.GCP(139.7, 35.6, 0, 0, 2)], srs.ExportToWkt())
    rpc = {"LINE_OFF": "1", "SAMP_OFF": "4", "LAT_OFF": "35.65", "LONG_OFF": "139.75", "HEIGHT_OFF": "0", "LINE_SCALE": "1",
           "SAMP_SCALE": "4", "LAT_SCALE": "0.05", "LONG_SCALE": "0.05", "HEIGHT_SCALE": "100",
           "LINE_NUM_COEFF": " ".join(["0"] * 20), "LINE_DEN_COEFF": " ".join(["1"] + ["0"] * 19),
           "SAMP_NUM_COEFF": " ".join(["0"] * 20), "SAMP_DEN_COEFF": " ".join(["1"] + ["0"] * 19)}
    ds.SetMetadata(rpc, "RPC")
    ds.SetMetadataItem("SATELLITE_AZIMUTH", "101.2")
    ds = None
    io.cmyk_to_rgb(src, str(tmp_path / "g_rgb.tif"))
    out = gdal.Open(str(tmp_path / "g_rgb.tif"))
    assert out.GetGCPCount() == 3 and out.GetGCPs()[1].GCPX == pytest.approx(139.8)
    assert out.GetMetadata("RPC")["LAT_OFF"].strip().startswith("35.65") and out.GetMetadataItem("SATELLITE_AZIMUTH") == "101.2"


def test_cancelled_leaves_no_file(tmp_path):
    src = write(tmp_path / "c.tif", INKS)
    out = tmp_path / "rgb.tif"
    with pytest.raises(io.CmykError, match="中止"):
        io.cmyk_to_rgb(src, str(out), cancelled=lambda: True)
    assert not out.exists()


def test_the_algorithm(tmp_path):
    from mikage.processing_provider.cmyk_algorithm import default_inputs
    from mikage.processing_provider.provider import SatObsProvider

    provider = SatObsProvider()
    QgsApplication.processingRegistry().addProvider(provider)
    try:
        algorithm = QgsApplication.processingRegistry().algorithmById("mikage:cmyk_to_rgb")
        image = QgsRasterLayer(write(tmp_path / "c16.tif", INKS * 257, gdal.GDT_UInt16), "map")
        small = QgsRasterLayer(write(tmp_path / "three.tif", INKS[:3], marked=False, options=["PHOTOMETRIC=MINISBLACK"]), "three")
        QgsProject.instance().addMapLayers([small, image])
        assert default_inputs([small, image]) == {"INPUT": image.id()}
        assert default_inputs([small, image], small) == {"INPUT": small.id()}
        out = str(tmp_path / "result.tif")
        context = QgsProcessingContext()
        context.setProject(QgsProject.instance())
        context.addLayerToLoadOnCompletion(out, QgsProcessingContext.LayerDetails("result", QgsProject.instance(), "OUTPUT"))
        feedback = QgsProcessingFeedback()
        results, ok = algorithm.run({"INPUT": image.id(), "OUTPUT": out}, context, feedback)
        assert ok and (np.abs(read(out)[1] / 257 - np.array(RGB)) <= 1).all()
        assert "ファイルの色情報（CMYK）から判定変換" in feedback.textLog()
        layer = QgsRasterLayer(out, "x")
        context.layerToLoadOnCompletionDetails(out).postProcessor().postProcessLayer(layer, context, feedback)
        # Named after the image, drawn from 0 to 65535 (not QGIS's stretch).
        assert layer.name() == "map_rgb" and isinstance(layer.renderer(), QgsMultiBandColorRenderer)
        enhancement = layer.renderer().redContrastEnhancement()
        assert (enhancement.minimumValue(), enhancement.maximumValue()) == (0, 65535)
        del layer, enhancement
        # 8 bits; bands chosen (all four), and only some chosen: refused.
        out8 = str(tmp_path / "r8.tif")
        context = QgsProcessingContext()
        context.setProject(QgsProject.instance())
        _, ok = algorithm.run({"INPUT": image.id(), "C_BAND": 1, "M_BAND": 2, "Y_BAND": 3, "K_BAND": 4, "DATA_TYPE": 1, "OUTPUT": out8},
                              context, QgsProcessingFeedback())
        assert ok and read(out8)[1].tolist() == RGB
        feedback = QgsProcessingFeedback()
        _, ok = algorithm.run({"INPUT": image.id(), "C_BAND": 1, "OUTPUT": str(tmp_path / "x.tif")}, context, feedback)
        assert not ok and "4 つとも選択" in feedback.textLog()
        # Not CMYK: refused with the reason.
        feedback = QgsProcessingFeedback()
        _, ok = algorithm.run({"INPUT": small.id(), "OUTPUT": str(tmp_path / "y.tif")}, context, feedback)
        assert not ok and "CMYK の 4 バンドを含まない画像［E504］" in feedback.textLog()
    finally:
        QgsApplication.processingRegistry().removeProvider(provider)
        QgsProject.instance().removeAllMapLayers()
