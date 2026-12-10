"""
CMYK の画像を RGB の GeoTIFF に (core/cmyk.py の式、ICC プロファイルなし).

Which bands are C, M, Y and K: a TIFF marked CMYK (PHOTOMETRIC=SEPARATED)
GDAL shows as RGBA when it has 8 bits (libtiff's own conversion, the alpha
all opaque; IMAGE_STRUCTURE SOURCE_COLOR_SPACE=CMYK), so it is read again
with `GTIFF_RAW:` for its own C, M, Y and K (16 bits come as they are). Then
the bands marked Cyan・Magenta・Yellow・Black, else the first four value bands
(unless they are marked red, green or blue), or the four bands chosen.

The output keeps the grid (geotransform, or GCPs), the CRS, the RPCs, the
default metadata, the data type and its range (or 8 bits, 0–255) and the
pixels without a value (the input's no-data value, an alpha band or a mask:
no data in the output, which is always 3 bands).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
from osgeo import gdal, gdal_array

from ..core import cmyk
from ..core.errors import Coded

#: Pixels converted at once (rows of the whole width).
BLOCK = 4_000_000
TILE = 256
#: The output data type: as the input, or 8 bits.
KEEP, BYTE = "keep", "byte"


class CmykError(Coded):
    """A reason the image cannot be converted (shown as it is)."""


@dataclass
class CmykResult:
    width: int
    height: int
    #: The bands (1-based) read as C, M, Y and K, and how they were found: marked, guessed or chosen.
    bands: tuple
    found: str
    #: The inks' 100 % value, and the output's largest value (white).
    full: float
    out_full: float
    #: GDAL's name of the output's data type, and its no-data value (None: every pixel has a value).
    data_type: str
    no_data: Optional[float]


def _open(path: str):
    try:
        return gdal.Open(path)
    except RuntimeError:
        return None


def open_cmyk(path: str):
    """The file as GDAL reads it, with its own CMYK bands (`GTIFF_RAW:` where GDAL shows them as RGBA)."""
    ds = _open(path)
    if ds is None:
        raise CmykError(code="E503")
    marked = (ds.GetMetadata("IMAGE_STRUCTURE") or {}).get("SOURCE_COLOR_SPACE") == "CMYK"
    if marked and ds.GetDriver().ShortName == "GTiff":
        raw = _open("GTIFF_RAW:" + path)
        if raw is not None:
            return raw
    return ds


def bands_of(ds, chosen: Optional[tuple] = None) -> tuple[tuple, str]:
    """The bands of C, M, Y and K (1-based) and how they were found (core.cmyk.band_order, or "chosen")."""
    count = ds.RasterCount
    if chosen:
        if len(chosen) != 4 or len(set(chosen)) != 4 or not all(1 <= b <= count for b in chosen):
            raise CmykError("C・M・Y・K に別々のバンドを 4 つ選択", code="E504")
        return tuple(chosen), "chosen"
    names = [gdal.GetColorInterpretationName(ds.GetRasterBand(b).GetColorInterpretation()) for b in range(1, count + 1)]
    alphas = [b for b in range(1, count + 1) if ds.GetRasterBand(b).GetColorInterpretation() == gdal.GCI_AlphaBand]
    bands, found = cmyk.band_order(names, alphas)
    if bands is None:
        if found == "rgb":
            raise CmykError("CMYK の画像でない（赤・緑・青のバンドのみ）。CMYK なら C・M・Y・K のバンドを選択", code="E504")
        raise CmykError("CMYK の 4 バンドがない画像", code="E504")
    return bands, found


def full_of(ds, bands: tuple) -> float:
    """The inks' 100 % value by the data type (NBITS for fewer bits), or for floats by the largest value."""
    band = ds.GetRasterBand(bands[0])
    dtype = gdal_array.GDALTypeCodeToNumericTypeCode(band.DataType)
    nbits = band.GetMetadataItem("NBITS", "IMAGE_STRUCTURE")
    largest = None
    if np.dtype(dtype).kind == "f":
        highs = []
        for b in bands:
            try:
                highs.append(ds.GetRasterBand(b).ComputeRasterMinMax(True)[1])
            except (RuntimeError, TypeError):
                pass
        largest = max(highs) if highs else None
    return cmyk.full_of(dtype, largest, int(nbits) if nbits and nbits.isdigit() else None)


def _mask_band(ds, bands: tuple):
    """
    The band of the transparent pixels (an alpha band or a mask, 0 = transparent), None without one. A CMYK
    file's alpha band read with `GTIFF_RAW:` is not the mask of its bands: found by its colour interpretation.
    A band chosen as an ink is no alpha band (GDAL writes 4 bands of 8 bits as RGBA by default).
    """
    for b in range(1, ds.RasterCount + 1):
        if b not in bands and ds.GetRasterBand(b).GetColorInterpretation() == gdal.GCI_AlphaBand:
            return ds.GetRasterBand(b)
    flags = ds.GetRasterBand(bands[0]).GetMaskFlags()
    if flags & gdal.GMF_PER_DATASET and not flags & (gdal.GMF_ALL_VALID | gdal.GMF_NODATA | gdal.GMF_ALPHA):
        return ds.GetRasterBand(bands[0]).GetMaskBand()
    return None


def cmyk_to_rgb(path: str, out_path: str, bands: Optional[tuple] = None, full: Optional[float] = None, data_type: str = KEEP,
                progress: Optional[Callable[[float, str], None]] = None, cancelled: Callable[[], bool] = lambda: False) -> CmykResult:
    """
    Converts the CMYK image `path` into the 3-band RGB GeoTIFF `out_path`.
    `bands`: the bands of C, M, Y and K (None: by how they are marked);
    `full`: the inks' 100 % value (None: by the data type); `data_type`:
    KEEP or BYTE. Raises CmykError with a reason to show.
    """
    say = progress or (lambda _p, _t: None)
    ds = open_cmyk(path)
    bands, found = bands_of(ds, bands)
    if full is None:
        full = full_of(ds, bands)
    elif not full > 0:
        raise CmykError("インク 100 % の値は 0 より大きい値を入力")
    first = ds.GetRasterBand(bands[0])
    in_type = first.DataType
    out_type = gdal.GDT_Byte if data_type == BYTE else in_type
    out_dtype = gdal_array.GDALTypeCodeToNumericTypeCode(out_type)
    out_full = 255.0 if data_type == BYTE else float(full)
    is_float = np.dtype(gdal_array.GDALTypeCodeToNumericTypeCode(in_type)).kind == "f"
    in_no_data = first.GetNoDataValue()
    mask = _mask_band(ds, bands)
    # A float image without a no-data value may hold NaN (no value) anywhere.
    no_data = cmyk.out_no_data(in_no_data, mask is not None or is_float, out_dtype)
    width, height = ds.RasterXSize, ds.RasterYSize

    options = ["TILED=YES", f"BLOCKXSIZE={TILE}", f"BLOCKYSIZE={TILE}", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER", "PHOTOMETRIC=RGB"]
    nbits = first.GetMetadataItem("NBITS", "IMAGE_STRUCTURE")
    if data_type != BYTE and nbits:
        options.append(f"NBITS={nbits}")
    try:
        out = gdal.GetDriverByName("GTiff").Create(out_path, width, height, 3, out_type, options=options)
    except RuntimeError:
        out = None
    if out is None:
        raise CmykError(f"{out_path} を作成できない", code="E402")
    gt = ds.GetGeoTransform(can_return_null=True)
    if gt:
        out.SetGeoTransform(gt)
    if ds.GetProjection():
        out.SetProjection(ds.GetProjection())
    if ds.GetGCPCount():
        out.SetGCPs(ds.GetGCPs(), ds.GetGCPProjection())
    metadata = ds.GetMetadata() or {}
    if metadata:
        out.SetMetadata(metadata)
    rpc = ds.GetMetadata("RPC")
    if rpc:
        out.SetMetadata(rpc, "RPC")
    for i, colour in enumerate((gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand)):
        out.GetRasterBand(i + 1).SetColorInterpretation(colour)
        if no_data is not None:
            out.GetRasterBand(i + 1).SetNoDataValue(no_data)

    rows = max(1, min(height, BLOCK // max(1, width)))
    sources = [ds.GetRasterBand(b) for b in bands]
    for y in range(0, height, rows):
        if cancelled():
            out = None
            gdal.Unlink(out_path)
            raise CmykError("中止")
        h = min(rows, height - y)
        inks = [s.ReadAsArray(0, y, width, h) for s in sources]
        valid = np.ones((h, width), bool)
        if in_no_data is not None:
            if math.isnan(in_no_data):
                valid &= ~np.logical_and.reduce([np.isnan(a) for a in inks])
            else:
                valid &= ~np.logical_and.reduce([a == in_no_data for a in inks])
        if is_float:
            valid &= np.logical_and.reduce([np.isfinite(a) for a in inks])
        if mask is not None:
            valid &= mask.ReadAsArray(0, y, width, h) > 0
        rgb = cmyk.to_rgb(*inks, full=full, out_dtype=out_dtype, out_full=out_full, valid=valid, no_data=no_data)
        out.WriteArray(rgb, 0, y)
        say(90 * (y + h) / height, f"変換中… {100 * (y + h) // height}%")
    say(90, "オーバービューを作成中…")
    # Halves until the image fits in one tile (as パンシャープン's).
    factors = []
    f = 2
    while max(width, height) * 2 / f > TILE:
        factors.append(f)
        f *= 2
    if factors:
        out.BuildOverviews("AVERAGE", factors)
    out.FlushCache()
    out = None
    say(100, "完了")
    return CmykResult(width, height, tuple(bands), found, float(full), out_full, gdal.GetDataTypeName(out_type), no_data)
