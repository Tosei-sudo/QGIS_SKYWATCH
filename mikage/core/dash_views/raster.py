"""
The image files the 表示 parts read with GDAL (画像を見る: its tiles, the values under a point, the
statistics of a stretch): what a file is (`facts`: its size, bands, how it places itself on the
ground, its footprint), its bands read over a box of Web Mercator (`read_box`, warped by GDAL: a
file placed by a geotransform, GCPs or RPC alike, through its overviews), the values of every band
at a place (`values_at`) or over a box (`stats_in`), and a picture as PNG bytes (`png_bytes`).

* A complex SAR image (complex pixels such as CInt16, or SICD's I and Q bands) is read as its
  amplitude, in dB unless the settings file's `complexImages` says "amplitude" (as QGIS shows it,
  core/complex_images.py): one band per complex band or I/Q pair, read with the nearest pixel
  (averaging I and Q would cancel them out).
* GDAL (`osgeo`, which QGIS has) is imported only when a file is read; without it, ViewError.
* Nothing is written: the warps are made in memory and dropped.
"""
from __future__ import annotations

import math
import os
import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any, Optional, Sequence

import numpy as np

from .common import Placed, ViewError

#: Web Mercator's half width (m): the tiles' world.
HALF = 20037508.342789244
#: A tile's side (px).
TILE = 256
#: The most pixels a side of a read for statistics (as 画像補正's renderer: STATS_SIZE).
STATS_SIZE = 512
#: The most pixels a box of values is read at (core/spectral.py: MAX_READ).
MAX_VALUES = 1_000_000
#: GDAL's complex types.
_COMPLEX = ("CInt16", "CInt32", "CFloat32", "CFloat64")
_I = {"I", "REAL", "RE"}
_Q = {"Q", "IMAG", "IMAGINARY", "IM"}


def gdal_module():
    """osgeo.gdal (ViewError without it: MIKAGE runs without GDAL)."""
    try:
        from osgeo import gdal
    except ImportError:
        raise ViewError("GDAL なし（MIKAGE のプラグインから開いたときに使用可能）") from None
    return gdal


def gdal_path(source: str) -> str:
    """What GDAL opens for a path or URL: a URL read as a COG (/vsicurl/), a path as it is."""
    if re.match(r"^(https?:)?//", source, re.IGNORECASE):
        return "/vsicurl/" + ("https:" + source if source.startswith("//") else source)
    return source


def _open(path: str):
    gdal = gdal_module()
    try:
        ds = gdal.Open(path, gdal.GA_ReadOnly)
    except RuntimeError as error:  # GDAL raising (gdal.UseExceptions)
        raise ViewError(f"画像の読み込みに失敗: {error}") from None
    if ds is None:
        raise ViewError(f"画像の読み込みに失敗: {gdal.GetLastErrorMsg() or path}")
    return ds


@dataclass(frozen=True)
class Band:
    """A band as shown: the file's band (`sources` one), its amplitude (a complex band), or that of an I and a Q band (two)."""
    sources: tuple
    label: str
    #: "" the values as they are; "complex" / "iq" the amplitude of a complex band / of I and Q.
    kind: str = ""


@dataclass
class Facts:
    """What a file is (read from its head, no pixels)."""
    path: str
    width: int
    height: int
    bands: list = field(default_factory=list)
    #: GDAL's name of each shown band's type (Byte, UInt16, Float32…): what a stretch is for.
    types: list = field(default_factory=list)
    #: The file's no-data value (of its first band), None without.
    no_data: Optional[float] = None
    #: How it places itself: "geotransform", "gcps", "rpc" or "" (its pixels only: nowhere).
    placed: str = ""
    #: Its outline in WGS 84 ([lon, lat]… closed) and its box (west, south, east, north); None placed nowhere.
    footprint: Optional[list] = None
    box: Optional[tuple] = None
    #: The ground size of a pixel at its centre (m), None placed nowhere.
    resolution: Optional[float] = None
    #: Its metadata items (the default domain and IMD), for the Sun's angles.
    metadata: list = field(default_factory=list)
    #: dB / amplitude when it is a complex image ("" when not).
    complex: str = ""
    #: GDAL's transformer options that place it as QGIS does (an RPC model at its own height).
    options: tuple = ()
    #: クイック幾何補正 (common.Placed): the VRT and the options that find the file's own pixels, () when `path` does.
    model: tuple = ()

    @property
    def eight_bit(self) -> bool:
        return bool(self.types) and all(t == "Byte" for t in self.types)

    @property
    def labels(self) -> list[str]:
        return [b.label for b in self.bands]


def _band_label(i: int, band) -> str:
    name = (band.GetDescription() or "").strip()
    return f"B{i} {name}" if name else f"B{i}"


def _pairs(ds) -> Optional[list]:
    """I and Q bands paired ((i, q) 1-based), None when the image has none (SICD's ISUBCAT, or bands named I/Q, real/imag)."""
    marks = []
    for i in range(1, ds.RasterCount + 1):
        b = ds.GetRasterBand(i)
        sub = (b.GetMetadataItem("NITF_ISUBCAT") or "").strip().upper()
        name = (b.GetDescription() or "").strip().upper()
        marks.append("I" if sub in _I or name in _I else "Q" if sub in _Q or name in _Q else "")
    pairs = [(i + 1, i + 2) for i in range(len(marks) - 1) if marks[i] == "I" and marks[i + 1] == "Q"]
    return pairs or None


def _bands_of(ds, complex_mode: Optional[str]) -> tuple[list, list]:
    gdal = gdal_module()
    types = [gdal.GetDataTypeName(ds.GetRasterBand(i).DataType) for i in range(1, ds.RasterCount + 1)]
    unit = "dB" if complex_mode == "dB" else "振幅"
    if complex_mode and any(t in _COMPLEX for t in types):
        bands = [Band((i,), f"B{i} {unit}", "complex") if types[i - 1] in _COMPLEX else Band((i,), _band_label(i, ds.GetRasterBand(i)))
                 for i in range(1, ds.RasterCount + 1)]
        return bands, ["Float32" if b.kind else types[b.sources[0] - 1] for b in bands]
    pairs = _pairs(ds) if complex_mode else None
    if pairs:
        bands = [Band(p, f"B{p[0]}・B{p[1]} {unit}", "iq") for p in pairs]
        return bands, ["Float32"] * len(bands)
    return [Band((i,), _band_label(i, ds.GetRasterBand(i))) for i in range(1, ds.RasterCount + 1)], types


def _placed(ds) -> str:
    gt = ds.GetGeoTransform(can_return_null=True)
    if gt is not None and ds.GetProjection():
        return "geotransform"
    if ds.GetGCPCount() >= 3:
        return "gcps"
    if ds.GetMetadata("RPC"):
        return "rpc"
    return ""


def _place_options(ds, placed: str) -> tuple:
    """GDAL's transformer options placing a dataset as QGIS does: an RPC model at its own height (HEIGHT_OFF), not at 0 m."""
    height = str((ds.GetMetadata("RPC") or {}).get("HEIGHT_OFF") or "").split() if placed == "rpc" else []
    return (f"RPC_HEIGHT={height[0]}",) if height else ()


def _transformer(ds, options: Sequence[str] = (), to: str = "EPSG:4326"):
    """GDAL's transformer from the file's pixels to `to` (a file placed by GCPs or RPC alike), None placed nowhere."""
    gdal = gdal_module()
    try:
        t = gdal.Transformer(ds, None, [f"DST_SRS={to}", *options])
    except RuntimeError:
        return None
    return t


def _outline(ds, t) -> Optional[list]:
    """The file's edge in WGS 84: 8 points a side, closed."""
    w, h = ds.RasterXSize, ds.RasterYSize
    edge = ([(w * k / 8, 0) for k in range(8)] + [(w, h * k / 8) for k in range(8)]
            + [(w - w * k / 8, h) for k in range(8)] + [(0, h - h * k / 8) for k in range(8)])
    ring = []
    for x, y in edge:
        ok, p = t.TransformPoint(0, x, y)
        if ok and math.isfinite(p[0]) and math.isfinite(p[1]):
            ring.append([round(p[0], 7), round(p[1], 7)])
    if len(ring) < 4:
        return None
    return ring + [ring[0]]


def metres_between(a: Sequence[float], b: Sequence[float]) -> float:
    """The distance (m) between two places (lon, lat) on a sphere of the mean Earth radius: a pixel's ground size."""
    p1, p2 = math.radians(a[1]), math.radians(b[1])
    dp, dl = p2 - p1, math.radians(b[0] - a[0])
    s = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371008.8 * math.asin(min(1.0, math.sqrt(s)))


def facts(path: str, complex_mode: Optional[str] = "dB") -> Facts:
    """What the file at `path` (as GDAL opens it: gdal_path) is: no pixels read. ViewError when it cannot be opened."""
    ds = _open(path)
    bands, types = _bands_of(ds, complex_mode)
    if not bands:
        raise ViewError("画像にバンドなし")
    no_data = ds.GetRasterBand(1).GetNoDataValue()
    out = Facts(path, ds.RasterXSize, ds.RasterYSize, bands, types, no_data if no_data is not None and math.isfinite(no_data) else None,
                _placed(ds), complex=(complex_mode or "") if any(b.kind for b in bands) else "")
    items = []
    for domain in ("", "IMD", "IMAGERY"):
        try:
            md = ds.GetMetadata(domain) or {}
        except RuntimeError:
            md = {}
        items += [(k, str(v)) for k, v in md.items()] if isinstance(md, dict) else []
    for i in range(1, ds.RasterCount + 1):
        items += [(k, str(v)) for k, v in (ds.GetRasterBand(i).GetMetadata() or {}).items()]
    out.metadata = items
    out.options = _place_options(ds, out.placed)
    t = _transformer(ds, out.options) if out.placed else None
    if t is not None:
        out.footprint = _outline(ds, t)
        if out.footprint:
            lons = [p[0] for p in out.footprint]
            lats = [p[1] for p in out.footprint]
            out.box = (min(lons), min(lats), max(lons), max(lats))
        cx, cy = ds.RasterXSize / 2, ds.RasterYSize / 2
        ok0, p0 = t.TransformPoint(0, cx, cy)
        ok1, p1 = t.TransformPoint(0, cx + 1, cy)
        ok2, p2 = t.TransformPoint(0, cx, cy + 1)
        if ok0 and ok1 and ok2:
            out.resolution = (metres_between(p0, p1) + metres_between(p0, p2)) / 2 or None
    return out


def placed_facts(placed: Placed, complex_mode: Optional[str] = "dB") -> Facts:
    """facts of an image's file as QGIS places it (common.Placed)."""
    f = facts(gdal_path(placed.path), complex_mode)
    if placed.model:
        f.model = (placed.model, tuple(placed.options))
    return f


# ---- Web Mercator ---------------------------------------------------------------------------------

def mercator(lon: float, lat: float) -> tuple[float, float]:
    lat = max(-85.05112878, min(85.05112878, lat))
    return lon * HALF / 180, math.log(math.tan(math.pi / 4 + math.radians(lat) / 2)) * HALF / math.pi


def lon_lat(x: float, y: float) -> tuple[float, float]:
    """The place of a point of Web Mercator (mercator's other way)."""
    return x * 180 / HALF, math.degrees(2 * math.atan(math.exp(y * math.pi / HALF)) - math.pi / 2)


def tile_box(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """A tile's box in Web Mercator (minx, miny, maxx, maxy): the XYZ scheme (y from the north)."""
    size = 2 * HALF / (1 << z)
    return -HALF + x * size, HALF - (y + 1) * size, -HALF + (x + 1) * size, HALF - y * size


def box_of(lon_lat_box: Sequence[float]) -> tuple[float, float, float, float]:
    """A box of WGS 84 (west, south, east, north) in Web Mercator."""
    x0, y0 = mercator(lon_lat_box[0], lon_lat_box[1])
    x1, y1 = mercator(lon_lat_box[2], lon_lat_box[3])
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def overlaps(a: Sequence[float], b: Sequence[float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


# ---- reading --------------------------------------------------------------------------------------

def _shown(values: np.ndarray, band: Band, mode: str) -> np.ndarray:
    """A band's values as shown: the amplitude (in dB) of a complex band or an I/Q pair; else as read."""
    if not band.kind:
        return values
    amplitude = np.abs(values).astype(np.float64)
    if mode == "dB":
        with np.errstate(divide="ignore", invalid="ignore"):
            amplitude = 20 * np.log10(amplitude)
        amplitude[~np.isfinite(amplitude)] = np.nan
    else:
        amplitude[amplitude == 0] = np.nan
    return amplitude.astype(np.float32)


def read_box(f: Facts, shown: Sequence[int], box: Sequence[float], width: int, height: int, no_data: Sequence[float] = (),
             resample: str = "bilinear") -> tuple[list, np.ndarray]:
    """
    The shown bands `shown` (0-based, of f.bands) over a box of Web Mercator, warped by GDAL to width × height
    (through the file's overviews): their arrays and the mask of pixels that count (inside the image, not no data,
    not NaN, not one of `no_data`).
    """
    gdal = gdal_module()
    bands = [f.bands[i] for i in shown]
    sources = list(dict.fromkeys(s for b in bands for s in b.sources))
    exact = any(b.kind for b in bands)
    options: dict[str, Any] = dict(format="MEM", outputBounds=tuple(box), dstSRS="EPSG:3857", width=int(width), height=int(height),
                                   dstAlpha=True, resampleAlg="near" if exact else resample, multithread=False)
    if f.options:
        options["transformerOptions"] = list(f.options)
    try:
        ds = gdal.Warp("", f.path, srcBands=sources, **options)
        picked = {s: i + 1 for i, s in enumerate(sources)}
    except TypeError:
        # A GDAL before 3.7 (no -b in gdalwarp): every band, the shown ones taken from them.
        ds = gdal.Warp("", f.path, **options)
        picked = {s: s for s in sources}
    except RuntimeError as error:
        raise ViewError(f"画像の読み込みに失敗（{error}）") from None
    if ds is None:
        raise ViewError(f"画像の読み込みに失敗（{gdal.GetLastErrorMsg()}）")
    alpha = ds.GetRasterBand(ds.RasterCount).ReadAsArray()
    valid = alpha > 0
    arrays = []
    for b in bands:
        if b.kind == "iq":
            i, q = (ds.GetRasterBand(picked[s]).ReadAsArray().astype(np.float64) for s in b.sources)
            a = _shown(i + 1j * q, b, f.complex)
        else:
            a = _shown(ds.GetRasterBand(picked[b.sources[0]]).ReadAsArray(), b, f.complex)
        if a.dtype.kind == "f":
            valid &= np.isfinite(a)
        for v in no_data:
            valid &= a != v
        arrays.append(a)
    return arrays, valid


def read_pixels(f: Facts, w: float, h: float, lat: float, most: int) -> tuple[int, int]:
    """
    How many pixels a box of w × h m of Web Mercator (around `lat`) is read at: at most `most` a side (the box's
    shape kept), never finer than the image's own pixels.
    """
    size = max(w, h) / most
    if f.resolution:
        # The image's pixel as Web Mercator stretches it at that latitude.
        size = max(size, f.resolution / max(0.01, math.cos(math.radians(lat))))
    return max(1, min(most, round(w / size))), max(1, min(most, round(h / size)))


def coarse(f: Facts, shown: Sequence[int], lon_lat_box: Optional[Sequence[float]], no_data: Sequence[float] = ()) -> Optional[tuple]:
    """The shown bands over a box of WGS 84 (None: the whole image) read at most STATS_SIZE a side (for statistics)."""
    if f.box is None:
        return None
    area = list(f.box)
    if lon_lat_box is not None:
        if not overlaps(area, lon_lat_box):
            return None
        area = [max(area[0], lon_lat_box[0]), max(area[1], lon_lat_box[1]), min(area[2], lon_lat_box[2]), min(area[3], lon_lat_box[3])]
    box = box_of(area)
    w, h = box[2] - box[0], box[3] - box[1]
    if not (w > 0 and h > 0):
        return None
    width, height = read_pixels(f, w, h, (area[1] + area[3]) / 2, STATS_SIZE)
    # The nearest pixel: values as they are in the file (as QGIS reads a block), not averaged into a narrower spread.
    bands, valid = read_box(f, shown, box, width, height, no_data, "near")
    return (bands, valid) if valid.any() else None


def _pixel(ds, options: Sequence[str], lon: float, lat: float) -> Optional[tuple[float, float]]:
    t = _transformer(ds, options)
    if t is None:
        return None
    ok, p = t.TransformPoint(1, lon, lat)
    return (p[0], p[1]) if ok and math.isfinite(p[0]) and math.isfinite(p[1]) else None


def _grid(f: Facts) -> tuple[Any, tuple]:
    """The dataset and the options that place the file's own pixels (a corrected image's model, else as it is read)."""
    path, options = f.model or (f.path, f.options)
    return _open(path), options


def pixel_of(f: Facts, lon: float, lat: float) -> Optional[tuple[float, float]]:
    """The file's own pixel (x right, y down from its top left corner) at a place (WGS 84), outside the image too; None when unknown."""
    ds, options = _grid(f)
    return _pixel(ds, options, lon, lat)


def pixel_size(f: Facts) -> tuple[int, int]:
    """The file's own size in pixels (a corrected image's model is the file's; `f`'s own is the map's then)."""
    if not f.model:
        return f.width, f.height
    ds, _options = _grid(f)
    return ds.RasterXSize, ds.RasterYSize


def place_of(f: Facts, x: float, y: float) -> Optional[tuple[float, float]]:
    """Where a pixel of the file is (WGS 84), by its own placing (geotransform, GCPs or RPC); None when it cannot say."""
    try:
        ds, options = _grid(f)
    except ViewError:
        return None
    t = _transformer(ds, options)
    if t is None:
        return None
    ok, p = t.TransformPoint(0, x, y)
    return (p[0], p[1]) if ok and math.isfinite(p[0]) and math.isfinite(p[1]) and abs(p[1]) <= 90 else None


class Grid:
    """
    A file's own pixels and their places (core/record_boxes.Lying), its dataset and transformer opened once: for many
    places of one file (pixel_of and place_of open it each time). For one thread.
    """

    def __init__(self, file: str, f: Facts):
        self._ds, options = _grid(f)
        self._t = _transformer(self._ds, options)
        self.file, self.width, self.height, self.box = file, self._ds.RasterXSize, self._ds.RasterYSize, f.box

    def _to(self, back: int, x: float, y: float) -> Optional[tuple[float, float]]:
        if self._t is None:
            return None
        try:
            ok, p = self._t.TransformPoint(back, x, y)
        except RuntimeError:  # (Outside what the CRS or the model reaches.)
            return None
        return (p[0], p[1]) if ok and math.isfinite(p[0]) and math.isfinite(p[1]) else None

    def pixel(self, lon: float, lat: float) -> Optional[tuple[float, float]]:
        """The file's pixel at a place (WGS 84), None when it cannot be found."""
        return self._to(1, lon, lat)

    def place(self, x: float, y: float) -> Optional[tuple[float, float]]:
        """The place (WGS 84 lon, lat) of a pixel, None when it cannot be found."""
        return self._to(0, x, y)


def _read(ds, f: Facts, band: Band, c0: int, r0: int, w: int, h: int, bw: int, bh: int) -> np.ndarray:
    def one(s: int) -> np.ndarray:
        return ds.GetRasterBand(s).ReadAsArray(c0, r0, w, h, buf_xsize=bw, buf_ysize=bh)

    if band.kind == "iq":
        return _shown(one(band.sources[0]).astype(np.float64) + 1j * one(band.sources[1]).astype(np.float64), band, f.complex)
    return _shown(one(band.sources[0]), band, f.complex)


def _no_data_mask(f: Facts, extra: Sequence[float]):
    values = ([f.no_data] if f.no_data is not None else []) + list(extra)

    def mask(a: np.ndarray) -> np.ndarray:
        out = np.zeros(a.shape, dtype=bool)
        for v in values:
            out |= a == v
        return out

    return mask


def values_at(f: Facts, lon: float, lat: float, no_data: Sequence[float] = ()) -> Optional[dict[str, Any]]:
    """Every shown band's value at a place (the file's own values, not the corrected picture); None outside the image."""
    ds = _open(f.path)
    p = _pixel(ds, f.options, lon, lat)
    if p is None:
        return None
    col, row = math.floor(p[0]), math.floor(p[1])
    if not (0 <= col < f.width and 0 <= row < f.height):
        return None
    mask = _no_data_mask(f, no_data)
    values = []
    for b in f.bands:
        a = _read(ds, f, b, col, row, 1, 1, 1, 1)
        v = float(a.ravel()[0])
        values.append(None if not math.isfinite(v) or bool(mask(np.array([a.ravel()[0]]))[0]) else v)
    return {"pixel": [col, row], "values": values}


def stats_in(f: Facts, lon_lat_box: Sequence[float], no_data: Sequence[float] = ()) -> Optional[dict[str, Any]]:
    """Every shown band's mean, range and spread over a box (thinned past MAX_VALUES pixels); None when it misses the image."""
    from ..spectral import band_stats, pixel_window, read_size

    ds = _open(f.path)
    corners = [_pixel(ds, f.options, x, y) for x, y in ((lon_lat_box[0], lon_lat_box[1]), (lon_lat_box[2], lon_lat_box[1]),
                                              (lon_lat_box[2], lon_lat_box[3]), (lon_lat_box[0], lon_lat_box[3]))]
    if any(c is None for c in corners):
        return None
    window = pixel_window([c[0] for c in corners], [c[1] for c in corners], f.width, f.height)
    if window is None:
        return None
    c0, r0, c1, r1 = window
    bw, bh, thinned = read_size(c1 - c0, r1 - r0)
    arrays = [_read(ds, f, b, c0, r0, c1 - c0, r1 - r0, bw, bh) for b in f.bands]
    stats = band_stats(arrays, _no_data_mask(f, no_data))
    return {"window": [c0, r0, c1, r1], "thinned": thinned, "pixels": max((s.count for s in stats), default=0),
            "stats": [{"mean": _finite(s.mean), "min": _finite(s.min), "max": _finite(s.max), "std": _finite(s.std), "count": s.count}
                      for s in stats]}


def _finite(v: float) -> Optional[float]:
    return v if v is not None and math.isfinite(v) else None


# ---- PNG --------------------------------------------------------------------------------------------

def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png_bytes(rgba: np.ndarray, level: int = 6) -> bytes:
    """An H×W×4 uint8 picture as PNG (8-bit RGBA, no filter)."""
    a = np.ascontiguousarray(rgba, dtype=np.uint8)
    h, w = a.shape[:2]
    rows = np.concatenate([np.zeros((h, 1), dtype=np.uint8), a.reshape(h, w * 4)], axis=1)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + _chunk(b"IDAT", zlib.compress(rows.tobytes(), level)) + _chunk(b"IEND", b""))


#: A tile with nothing on it.
EMPTY_TILE = png_bytes(np.zeros((TILE, TILE, 4), dtype=np.uint8), 9)


def file_label(path: str) -> str:
    """A file's name as shown (a URL's last part, a path's file name)."""
    text = re.sub(r"^/vsicurl/", "", path)
    return os.path.basename(text.split("?")[0].rstrip("/\\")) or text


__all__ = [
    "Band", "EMPTY_TILE", "Facts", "Grid", "HALF", "STATS_SIZE", "TILE", "box_of", "coarse", "facts", "file_label", "gdal_module", "gdal_path", "lon_lat",
    "mercator", "metres_between", "overlaps", "pixel_of", "pixel_size", "place_of", "placed_facts", "png_bytes", "read_box", "read_pixels", "stats_in",
    "tile_box", "values_at",
]
