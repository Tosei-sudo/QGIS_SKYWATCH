"""
MIKAGE の速い描画. tsudo, 2026-11-18, chosen after 「地図の描画を速く
する設定」 (qgis_io/raster_speed.py) showed that most of a 16-bit image's
drawing is QGIS's own colouring (≈ 90 of ≈ 120 ms for a 1700×1073 map): QGIS
colours pixel by pixel in C++ (QgsMultiBandColorRenderer /
QgsSingleBandGrayRenderer ::block), MIKAGE looks every pixel up in a table of
every value of the band's type (NumPy, in threads): 127 → 46 ms a map.

The layer keeps QGIS's renderer as far as anyone can tell: FastMultiBand and
FastGray *are* QgsMultiBandColorRenderer and QgsSingleBandGrayRenderer (Python
subclasses), so the layer's symbology page, saving to the project (their own
writeXml: a project opens without the plugin as it always did), the legend
and the min/max updates are QGIS's. Only `block()` is MIKAGE's, and it gives
the very pixels QGIS's would (tests/test_qgis_fast_draw.py compares them
byte for byte), as QGIS 3.34's code does it (qgsmultibandcolorrenderer.cpp,
qgssinglebandgrayrenderer.cpp, qgscontrastenhancement*.cpp), down to its
quirks: the multiband renderer asks all three enhancements whether the *red*
value is displayable; a value is cut to its low 8 bits (qRgba), so a clipped
green or blue value (-1) is 255; once a layer has a transparency (an empty
one, left by its properties dialog) the opacity is an int of 255.

What MIKAGE does not draw itself goes to QGIS's own block() (the C++ base):
bands that are not 8- or 16-bit integers (32-bit; floats are drawn by the same
formula where qgis_io/smooth_read.py reads them, `_float_argb`), a user-defined
enhancement, a min equal to the max, transparent pixel lists, an enhancement
whose own answers differ from the table at a few values (`agrees`: one made
for another type than the band's, or another QGIS's formulas), or any error.

On for everyone since 2026-12-18 (tsudo: 案 1 of 「画像の描画をさらに速く
する」; a 試作 the person turned on before), unless the person turned it off
(「地図の描画速度」, kept in the profile): every raster layer drawn by those
two renderers gets the fast one, those added later too, and again after its
style is changed (the symbology page gives the layer a new QGIS renderer).
Off, or the plugin unloaded: QGIS's own renderer with the same settings back
on each.

拡大時の補間 (qgis_io/lagrange.py, tsudo 2026-12-15) is drawn here too:
zoomed in, block() colours the image's own pixels (MIKAGE's table or QGIS's
C++ base) and interpolates them. With 速い描画 off, a layer gets ZoomMultiBand
/ ZoomGray, the same subclasses that leave all colouring to QGIS (`place`).
So is 縮小・拡大をなめらかに (qgis_io/smooth_read.py, tsudo 2026-12-22): the
values block() colours are made of every image pixel a map pixel covers, not
the one under its centre (the same pixels as QGIS's at 等倍 and at a pyramid
level's own scale). Where that does not read the image, 縮小時のピラミッド
(qgis_io/coarser_level.py, tsudo 2026-12-18): zoomed out between two pyramid
levels, block() colours the coarser level's pixels and enlarges them.
"""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import numpy as np
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QByteArray, QObject, QTimer
from qgis.core import (
    Qgis, QgsContrastEnhancement, QgsMapLayer, QgsMultiBandColorRenderer, QgsProject, QgsRasterBlock, QgsRasterLayer,
    QgsSingleBandGrayRenderer,
)

from . import coarser_level, lagrange, qsettings, raster_block, reconnect, smooth_read, strips

KEY = "rasterSpeed/fastDraw"
#: On unless the person turned it off (tsudo, 2026-12-18: 案 1 of 「画像の描画をさらに速くする」; before, off unless
#: turned on: a choice kept then, either way, stays).
DEFAULT = True
CE = QgsContrastEnhancement.ContrastEnhancementAlgorithm
#: The integer types QGIS colours through a table of every value (≤ 16 bits): their NumPy type and range.
TYPES = {
    Qgis.DataType.Byte: (np.uint8, 0, 255),
    Qgis.DataType.UInt16: (np.uint16, 0, 65535),
    Qgis.DataType.Int16: (np.int16, -32768, 32767),
    Qgis.DataType.Int8: (np.int8, -128, 127),
}
#: qgsDoubleNear's default epsilon.
EPSILON = 4 * np.finfo(np.float64).eps
OPAQUE = np.uint32(0xFF000000)


def on() -> bool:
    chosen = qsettings.pref(KEY)
    return chosen == "1" if chosen in ("0", "1") else DEFAULT


def set_on(value: bool) -> None:
    qsettings.set_pref(KEY, "1" if value else "0")


# ---- the tables: what QGIS's contrast enhancement gives each value of a type -------------------------------

_tables: dict = {}
_tables_lock = threading.Lock()
TABLES_KEPT = 64
_MISSING = object()


def _cached(key, make):
    with _tables_lock:
        found = _tables.get(key, _MISSING)
    if found is not _MISSING:
        return found
    value = make()
    with _tables_lock:
        if len(_tables) >= TABLES_KEPT:
            _tables.clear()
        _tables[key] = value
    return value


def ce_key(ce, data_type) -> Optional[tuple]:
    if ce is None:
        return None
    return int(data_type), int(ce.contrastEnhancementAlgorithm()), ce.minimumValue(), ce.maximumValue()


def _enhanced(v: np.ndarray, algorithm, mn: float, mx: float, data_type) -> Optional[tuple]:
    """QGIS's enhanceContrast and isValueInDisplayableRange for the values `v` (float64): (int64, bool), None when not MIKAGE's."""
    lo, hi = TYPES[data_type][1:]
    if algorithm == CE.NoEnhancement or algorithm == CE.ClipToMinimumMaximum:
        # QgsContrastEnhancementFunction::enhance (and QgsClipToMinMaxEnhancement's inside min..max).
        if data_type == Qgis.DataType.Byte:
            enhanced = v.astype(np.int64)
        else:
            enhanced = (((v - lo) / (hi - lo)) * 255.0).astype(np.int64)
    elif algorithm in (CE.StretchToMinimumMaximum, CE.StretchAndClipToMinimumMaximum):
        if mx - mn == 0:
            return None  # QGIS divides by zero there
        enhanced = np.clip((((v - mn) / (mx - mn)) * 255.0).astype(np.int64), 0, 255)
    else:
        return None  # user defined: QGIS's own
    if algorithm in (CE.StretchAndClipToMinimumMaximum, CE.ClipToMinimumMaximum):
        displayable = ~((v < mn) | (v > mx))
        enhanced = np.where(displayable, enhanced, -1)
    else:
        displayable = (v >= lo) & (v <= hi)
    return enhanced, displayable


def enhancement_table(ce: QgsContrastEnhancement, data_type) -> Optional[tuple]:
    """
    (enhanced int32, displayable bool or None when every value is) for every value of the band's type, lowest first:
    what `ce.enhanceContrast` and `ce.isValueInDisplayableRange` give; None when QGIS's own drawing has to do it.
    """
    def make():
        lo, hi = TYPES[data_type][1:]
        found = _enhanced(np.arange(lo, hi + 1, dtype=np.float64), ce.contrastEnhancementAlgorithm(), ce.minimumValue(),
                          ce.maximumValue(), data_type)
        if found is None:
            return None
        enhanced, displayable = found
        return enhanced.astype(np.int32), (None if displayable.all() else displayable)

    table = _cached(ce_key(ce, data_type), make)
    if table is not None and not agrees(ce, data_type, table):
        return None
    return table


def probes(ce, data_type) -> list:
    """Values where a table could go wrong: the type's ends, the min and max and their neighbours, a few between."""
    lo, hi = TYPES[data_type][1:]
    points = {lo, hi, 0, 1, (lo + hi) // 2}
    for x in (ce.minimumValue(), ce.maximumValue()):
        for d in (-1, 0, 1):
            points.add(int(np.floor(x)) + d)
            points.add(int(np.ceil(x)) + d)
    points.update(int(x) for x in np.linspace(lo, hi, 9))
    return sorted(p for p in points if lo <= p <= hi)


def agrees(ce, data_type, table) -> bool:
    """
    Whether QGIS's own enhancement gives the table's values at the probes: a band of another type than the
    enhancement's (QGIS keeps its type out of reach) or another QGIS's formulas leave the drawing to QGIS.
    """
    lo = TYPES[data_type][1]
    enhanced, displayable = table
    for p in probes(ce, data_type):
        if ce.enhanceContrast(float(p)) != int(enhanced[p - lo]):
            return False
        if ce.isValueInDisplayableRange(float(p)) != (True if displayable is None else bool(displayable[p - lo])):
            return False
    return True


# ---- reading ---------------------------------------------------------------------------------------------

class Unsupported(Exception):
    """QGIS's own drawing has to do it."""


#: The most pixels asked one by one whether they are in a no-data bitmap (beyond: QGIS's own drawing).
BITMAP_ASKS = 50_000


class CalledOff(Exception):
    """The drawing was called off while its bands were being read (the map moved on, QGIS closes)."""


def band_type(provider, band: int):
    """The band's type as its provider gives it; Unsupported when MIKAGE does not draw it (floats, 32 bits)."""
    data_type = provider.dataType(band)
    if data_type not in TYPES:
        raise Unsupported()
    return data_type


def read(provider, band: int, data_type, extent, width: int, height: int, feedback) -> tuple:
    """A band as QGIS's renderer reads it: (values H·W of its type, no data H·W bool or None); Unsupported otherwise."""
    block = reconnect.block(provider, band, extent, width, height, feedback)
    if block is None or block.isEmpty() or block.dataType() != data_type or reconnect.failed(block):
        raise Unsupported()
    values = np.frombuffer(bytes(block.data()), dtype=TYPES[data_type][0], count=width * height)
    if block.hasNoDataValue():
        no_data = values == block.noDataValue()
        if not no_data.any():
            no_data = None
    elif block.hasNoData():
        if provider.userNoDataValues(band):
            raise Unsupported()  # (its pixels hold their own values: QGIS colours them)
        # A no-data bitmap (an area off the image asked for; not when QGIS draws a map, which asks for the image's
        # part of it): its pixels hold 0, so only those are asked, up to a bound.
        zeros = np.flatnonzero(values == 0)
        if len(zeros) > BITMAP_ASKS:
            raise Unsupported()
        no_data = np.zeros(width * height, dtype=bool)
        for i in zeros:
            if block.isNoData(int(i)):
                no_data[i] = True
    else:
        no_data = None
    return values, no_data


def index(values: np.ndarray, data_type) -> np.ndarray:
    """Positions in a table of every value of the type (lowest first)."""
    if TYPES[data_type][1] == 0:
        return values
    # Two's complement: the signed value plus 2^(n-1) is the unsigned view with its top bit flipped.
    unsigned = values.view(np.uint16 if values.dtype == np.int16 else np.uint8)
    return unsigned ^ (unsigned.dtype.type(1) << (8 * unsigned.dtype.itemsize - 1))


def low_byte(values) -> np.ndarray:
    """qRgba's `& 0xff` of an int (two's complement for a negative one)."""
    return np.asarray(values).astype(np.int64) & 0xFF


def near_one(x) -> np.ndarray:
    """qgsDoubleNear(x, 1.0)."""
    d = np.asarray(x, dtype=np.float64) - 1.0
    return (d > -EPSILON) & (d <= EPSILON)


def pack(r, g, b, opacity) -> np.ndarray:
    """qRgba(r, g, b, 255) where the opacity is (near) 1, else qRgba(o·r, o·g, o·b, o·255) truncated (premultiplied)."""
    r, g, b = np.asarray(r), np.asarray(g), np.asarray(b)
    o = np.asarray(opacity, dtype=np.float64)
    plain = OPAQUE | (low_byte(r) << 16) | (low_byte(g) << 8) | low_byte(b)
    scaled = ((low_byte(np.trunc(o * 255.0)) << 24) | (low_byte(np.trunc(o * r)) << 16)
              | (low_byte(np.trunc(o * g)) << 8) | low_byte(np.trunc(o * b)))
    return np.where(near_one(o), plain, scaled).astype(np.uint32)


def channel_table(enhanced: Optional[np.ndarray], data_type, opacity: float, shift: int, alpha: bool) -> np.ndarray:
    """One band's part of the packed pixel for every value of its type (a constant opacity): ORed with the others'."""
    lo, hi = TYPES[data_type][1:]
    values = enhanced.astype(np.int64) if enhanced is not None else np.arange(lo, hi + 1, dtype=np.int64)
    if near_one(opacity):
        part = low_byte(values) << shift
        if alpha:
            part = part | 0xFF000000
    else:
        part = low_byte(np.trunc(float(opacity) * values)) << shift
        if alpha:
            part = part | (int(low_byte(np.trunc(float(opacity) * 255.0))) << 24)
    return part.astype(np.uint32)


# ---- drawing ---------------------------------------------------------------------------------------------

#: Threads for one drawing's table lookups, and the fewest pixels a thread gets.
THREADS = max(1, min(8, os.cpu_count() or 1))
PART = 1 << 17
_POOL: Optional[ThreadPoolExecutor] = None


def _pool() -> ThreadPoolExecutor:
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(THREADS, thread_name_prefix="mikage-fastdraw")
    return _POOL


def in_parts(n: int, fill) -> None:
    """fill(start, end) over 0..n, in threads when it is worth it (NumPy lets go of Python while it looks up)."""
    parts = min(THREADS, max(1, n // PART))
    if parts == 1:
        fill(0, n)
        return
    edges = np.linspace(0, n, parts + 1).astype(int)
    for future in [_pool().submit(fill, int(s), int(e)) for s, e in zip(edges[:-1], edges[1:])]:
        future.result()


def _output(argb: np.ndarray, width: int, height: int) -> QgsRasterBlock:
    """
    The pixels as QGIS's block: copied once (setData), from the array itself (a bytes copy first cost 1–4 ms more).
    The block is made by C++ (raster_block.py: one made in Python crashed QGIS under warp_draw's projector).
    """
    out = raster_block.new_block(width, height)
    argb = np.ascontiguousarray(argb, dtype=np.uint32)
    try:
        raw = QByteArray.fromRawData(argb.data)
    except TypeError:  # (a Qt binding without it from a buffer)
        raw = argb.tobytes()
    out.setData(raw)
    return out


def opacity_of(renderer) -> float:
    """
    The opacity QGIS colours with: its transparency's `alphaValue(…, mOpacity * 255) / 255.0` once the layer has one
    (an empty one, from the layer's properties), which gives back an int; transparent pixel lists are QGIS's own.
    """
    transparency = renderer.rasterTransparency()
    if transparency is None:
        return renderer.opacity()
    if not transparency.isEmpty():
        raise Unsupported()
    return int(renderer.opacity() * 255) / 255.0


def _table(ce, data_type) -> Optional[tuple]:
    if ce is None:
        return None
    table = enhancement_table(ce, data_type)
    if table is None:
        raise Unsupported()
    return table


def _reads(provider, bands, alpha_band: int, extent, width: int, height: int, feedback, smooth: bool) -> tuple:
    """
    ({band: its values, H·W}, [the pixels without data, a mask each]) of `bands` and the alpha band (0: none), read by
    MIKAGE (縮小・拡大をなめらかに, qgis_io/smooth_read.py) where it can; else as QGIS's renderer reads them, or
    Unsupported with `smooth`. The alpha band's own no data hides nothing (as in QGIS's renderers).
    """
    different = sorted(set(b for b in bands if b > 0))
    made = smooth_read.read(provider, different, extent, width, height, feedback,
                            alpha=alpha_band if alpha_band > 0 and alpha_band not in different else 0)
    if made is not None:
        values = {band: plane.ravel() for band, plane in made.bands.items()}
        if made.alpha is not None:
            values[alpha_band] = made.alpha.ravel()
        return values, [] if made.hidden is None else [made.hidden.ravel()]
    if smooth:
        raise Unsupported()
    values, no_data = {}, []
    for band in different + ([alpha_band] if alpha_band > 0 and alpha_band not in different else []):
        if strips.called_off(feedback):
            raise CalledOff()  # (a band of a large image takes a while, and QGIS waits for it as it closes)
        values[band], mask = read(provider, band, band_type(provider, band), extent, width, height, feedback)
        if mask is not None and band in different:
            no_data.append(mask)
    return values, no_data


def multiband_argb(renderer, extent, width: int, height: int, feedback=None, smooth: bool = False) -> np.ndarray:
    """
    QgsMultiBandColorRenderer::block's pixels (premultiplied ARGB32, H·W uint32); Unsupported when QGIS's own has to,
    and with `smooth` where 縮小・拡大をなめらかに does not read the image.
    """
    opacity = opacity_of(renderer)
    provider = renderer.input()
    n = width * height
    bands = [renderer.redBand(), renderer.greenBand(), renderer.blueBand()]
    if all(band <= 0 for band in bands):
        raise Unsupported()  # QGIS draws nothing
    if all(band > 0 for band in bands) and of_floats(provider, bands):
        return _float_argb(renderer, bands, [renderer.redContrastEnhancement(), renderer.greenContrastEnhancement(),
                                             renderer.blueContrastEnhancement()], False, extent, width, height, feedback)
    ces = [renderer.redContrastEnhancement(), renderer.greenContrastEnhancement(), renderer.blueContrastEnhancement()]
    alpha_band = renderer.alphaBand()
    # An unset band's value is 0, of the others' type (its enhancement, if any, is checked for that type by the probes).
    known = [band_type(provider, band) for band in bands if band > 0]
    types = [band_type(provider, band) if band > 0 else known[0] for band in bands]
    # QGIS's short way (no transparency, three bands, no enhancement, or 8 bits not enhanced): the values as they are.
    if all(band > 0 for band in bands) and alpha_band <= 0 and not (renderer.usesTransparency()):
        if all(ty == Qgis.DataType.Byte for ty in types):
            plain = all(ce is None or ce.contrastEnhancementAlgorithm() == CE.NoEnhancement for ce in ces)
        else:
            plain = all(ce is None for ce in ces)
        if plain:
            ces, opacity = [None, None, None], 1.0
    tables = [_table(ce, ty) for ce, ty in zip(ces, types)]
    if any(t is not None and ty != types[0] for t, ty in zip(tables, types)):
        raise Unsupported()  # enhancements of another type asked about the red value
    if alpha_band > 0:
        band_type(provider, alpha_band)
    reads, no_data = _reads(provider, bands, alpha_band, extent, width, height, feedback, smooth)
    values = [reads[band] if band > 0 else np.zeros(n, dtype=TYPES[ty][0]) for band, ty in zip(bands, types)]
    # Shown only where every enhancement finds the *red* value displayable (QGIS asks them all about red).
    shown = [t[1] for t in tables if t is not None and t[1] is not None]
    hide = None
    if shown:
        hide = _cached(("hide", int(types[0]), tuple(ce_key(ce, ty) for ce, ty in zip(ces, types))),
                       lambda: ~np.logical_and.reduce(shown))
    color = np.uint32(renderer.renderColorForNodataPixel() & 0xFFFFFFFF)
    alpha = reads[alpha_band] if alpha_band > 0 else None
    indexes = [index(v, ty) for v, ty in zip(values, types)]
    argb = np.empty(n, dtype=np.uint32)
    # The pixel of each value at the renderer's opacity, one table a band: every pixel without an alpha band, and
    # with one those of alpha 255 (QGIS's opacity × 255 / 255 is the opacity itself) and of the alpha band's whole
    # (QGIS's own alpha band of a 16-bit GCP or RPC image: 65535 on the image, 0 off it), at the opacity × it / 255.
    def parts_at(o):
        key = ("rgb", tuple((ce_key(ce, ty), int(ty)) for ce, ty in zip(ces, types)), o)
        return _cached(key, lambda: [channel_table(None if t is None else t[0], ty, o, 16 - 8 * c, c == 0)
                                     for c, (t, ty) in enumerate(zip(tables, types))])

    parts = parts_at(opacity)
    whole = _whole(alpha)
    parts_whole = parts_at(opacity * whole / 255.0) if whole else None

    def fill(s, e):
        out = parts[0][indexes[0][s:e]]
        out |= parts[1][indexes[1][s:e]]
        out |= parts[2][indexes[2][s:e]]
        if alpha is not None:
            a = alpha[s:e]
            rest = (a != 255) & (a != 0)
            if parts_whole is not None:
                at_whole = a == whole
                rest &= ~at_whole
                if at_whole.any():
                    at = np.flatnonzero(at_whole) + s
                    out[at - s] = parts_whole[0][indexes[0][at]] | parts_whole[1][indexes[1][at]] | parts_whole[2][indexes[2][at]]
            # The other alpha values (an image's own alpha band: any) pixel by pixel, as QGIS does.
            some = np.flatnonzero(rest)
            if len(some):
                at = some + s
                channels = [t[0][i[at]] if t is not None else v[at] for t, i, v in zip(tables, indexes, values)]
                out[some] = pack(channels[0], channels[1], channels[2], opacity * (a[some].astype(np.float64) / 255.0))
            out[a == 0] = color
        if hide is not None:
            out[hide[indexes[0][s:e]]] = color
        for mask in no_data:
            out[mask[s:e]] = color
        argb[s:e] = out
    in_parts(n, fill)
    return argb


# ---- floating-point values (a SAR image in dB, reflectances) --------------------------------------------------

#: The values coloured at a time by a thread (they and their codes stay in the processor's cache).
AT_A_TIME = 1 << 14
STRETCHES = (CE.StretchToMinimumMaximum, CE.StretchAndClipToMinimumMaximum)


def of_floats(provider, bands) -> bool:
    """
    Whether the bands are of 32-bit floating-point values MIKAGE colours: they are where 縮小・拡大をなめらかに reads them
    (a table of every value there is none; QGIS's colouring asks for the values itself, one image pixel a map pixel).
    """
    return smooth_read.on() and all(provider.dataType(band) == Qgis.DataType.Float32 for band in bands)


def _codes(values: np.ndarray, low: float, high: float) -> np.ndarray:
    """QGIS's stretch from min..max to 0..255 (QgsLinearMinMaxEnhancement::enhance)."""
    v = values.astype(np.float64)
    v -= low
    v /= high - low
    v *= 255.0
    np.clip(v, 0, 255, out=v)
    v[v != v] = 0  # (a NaN, left out after)
    return v.astype(np.uint8)


def _float_argb(renderer, bands, ces, white_to_black: bool, extent, width: int, height: int, feedback) -> np.ndarray:
    """
    The pixels of one band (gray) or three (their colours) of floating-point values stretched from min to max, as QGIS
    colours them (NaN left out like no data); Unsupported for anything else.
    """
    opacity = opacity_of(renderer)
    if renderer.alphaBand() > 0 or any(ce is None or ce.contrastEnhancementAlgorithm() not in STRETCHES for ce in ces):
        raise Unsupported()
    if len(bands) > 1 and any(ce.contrastEnhancementAlgorithm() != CE.StretchToMinimumMaximum for ce in ces):
        raise Unsupported()  # (QGIS asks every band's range about the red value)
    ranges = [(ce.minimumValue(), ce.maximumValue()) for ce in ces]
    if not all(np.isfinite(r).all() and r[1] > r[0] for r in ranges):
        raise Unsupported()
    reads, no_data = _reads(renderer.input(), bands, 0, extent, width, height, feedback, True)
    color = np.uint32(renderer.renderColorForNodataPixel() & 0xFFFFFFFF)
    code = np.arange(256, dtype=np.int64)
    if len(bands) == 1:
        tables = [pack(*(255 - code if white_to_black else code,) * 3, opacity)]
    else:
        tables = [channel_table(code, Qgis.DataType.Byte, opacity, 16 - 8 * c, c == 0) for c in range(3)]
    clipped = ranges[0] if ces[0].contrastEnhancementAlgorithm() == CE.StretchAndClipToMinimumMaximum else None
    values = [reads[band] for band in bands]
    argb = np.empty(width * height, dtype=np.uint32)

    def fill(s, e):
        for a in range(s, e, AT_A_TIME):
            b = min(e, a + AT_A_TIME)
            out = tables[0][_codes(values[0][a:b], *ranges[0])]
            for table, v, (low, high) in zip(tables[1:], values[1:], ranges[1:]):
                out |= table[_codes(v[a:b], low, high)]
            if clipped is not None:
                out[(values[0][a:b] < clipped[0]) | (values[0][a:b] > clipped[1])] = color
            for mask in no_data:
                out[mask[a:b]] = color
            argb[a:b] = out
    in_parts(width * height, fill)
    return argb


def _whole(alpha: Optional[np.ndarray]) -> int:
    """The largest value of a 16-bit alpha band (one more table than 255 for its pixels); 0 for none or 8 bits."""
    return 65535 if alpha is not None and alpha.dtype == np.uint16 else 0


def gray_argb(renderer, extent, width: int, height: int, feedback=None, smooth: bool = False) -> np.ndarray:
    """
    QgsSingleBandGrayRenderer::block's pixels (premultiplied ARGB32, H·W uint32); Unsupported when QGIS's own has to,
    and with `smooth` where 縮小・拡大をなめらかに does not read the image.
    """
    opacity = opacity_of(renderer)
    provider = renderer.input()
    n = width * height
    band = renderer.grayBand()
    if of_floats(provider, [band]):
        return _float_argb(renderer, [band], [renderer.contrastEnhancement()],
                           renderer.gradient() == QgsSingleBandGrayRenderer.Gradient.WhiteToBlack, extent, width, height,
                           feedback)
    data_type = band_type(provider, band)
    ce = renderer.contrastEnhancement()
    table = _table(ce, data_type)
    alpha_band = renderer.alphaBand()
    if alpha_band > 0:
        band_type(provider, alpha_band)
    reads, no_data = _reads(provider, [band], alpha_band, extent, width, height, feedback, smooth)
    values = reads[band]
    alpha = reads[alpha_band] if alpha_band > 0 else None
    white_to_black = renderer.gradient() == QgsSingleBandGrayRenderer.Gradient.WhiteToBlack
    color = np.uint32(renderer.renderColorForNodataPixel() & 0xFFFFFFFF)
    i = index(values, data_type)

    def grays():
        lo, hi = TYPES[data_type][1:]
        gray = table[0].astype(np.int64) if table is not None else np.arange(lo, hi + 1, dtype=np.int64)
        return 255 - gray if white_to_black else gray

    argb = np.empty(n, dtype=np.uint32)

    # One table from the value straight to the pixel, the values not displayable included: every pixel without an
    # alpha band, and with one those of alpha 255 (QGIS's opacity × 255 / 255 is the opacity itself).
    def make():
        out = pack(*(grays(),) * 3, opacity)
        if table is not None and table[1] is not None:
            out[~table[1]] = color
        return out

    pixels = _cached(("gray", ce_key(ce, data_type), int(data_type), white_to_black, opacity, int(color)), make)
    gray_of = _cached(("grays", ce_key(ce, data_type), int(data_type), white_to_black), grays) if alpha is not None else None
    # The alpha band's whole (QGIS's own alpha band of a 16-bit GCP or RPC image: 65535 on the image, 0 off it): a
    # table at the opacity × it / 255 too.
    whole = _whole(alpha)
    pixels_whole = None
    if whole:
        o_whole = opacity * whole / 255.0

        def make_whole():
            out = pack(*(grays(),) * 3, o_whole)
            if table is not None and table[1] is not None:
                out[~table[1]] = color
            return out

        pixels_whole = _cached(("gray", ce_key(ce, data_type), int(data_type), white_to_black, o_whole, int(color)),
                               make_whole)

    def fill(s, e):
        out = pixels[i[s:e]]
        if alpha is not None:
            # The other alpha values pixel by pixel, as QGIS does.
            a = alpha[s:e]
            rest = (a != 255) & (a != 0)
            if pixels_whole is not None:
                at_whole = a == whole
                rest &= ~at_whole
                out[at_whole] = pixels_whole[i[s:e][at_whole]]
            some = np.flatnonzero(rest)
            if len(some):
                at = i[some + s]
                part = pack(*(gray_of[at],) * 3, opacity * (a[some].astype(np.float64) / 255.0))
                if table is not None and table[1] is not None:
                    part[~table[1][at]] = color
                out[some] = part
            out[a == 0] = color
        for mask in no_data:
            out[mask[s:e]] = color
        argb[s:e] = out
    in_parts(n, fill)
    return argb


# ---- the renderers ---------------------------------------------------------------------------------------

def _copy_enhancement(ce) -> Optional[QgsContrastEnhancement]:
    return QgsContrastEnhancement(ce) if ce is not None else None


def multiband_copy(source, cls=QgsMultiBandColorRenderer):
    """`source`'s settings in a new renderer of `cls` (QGIS's own or FastMultiBand)."""
    r = cls(source.input(), source.redBand(), source.greenBand(), source.blueBand())
    r.setRedContrastEnhancement(_copy_enhancement(source.redContrastEnhancement()))
    r.setGreenContrastEnhancement(_copy_enhancement(source.greenContrastEnhancement()))
    r.setBlueContrastEnhancement(_copy_enhancement(source.blueContrastEnhancement()))
    r.copyCommonProperties(source, True)
    return r


def gray_copy(source, cls=QgsSingleBandGrayRenderer):
    r = cls(source.input(), source.grayBand())
    r.setContrastEnhancement(_copy_enhancement(source.contrastEnhancement()))
    r.setGradient(source.gradient())
    try:
        r.setLegendSettings(type(source.legendSettings())(source.legendSettings()))
    except (AttributeError, TypeError):
        pass
    r.copyCommonProperties(source, True)
    return r


LOG_TAG = "MIKAGE"
#: Errors already in the log (a drawing has many parts, and every view draws again: each said once).
_told: set = set()


def _tell(what: str, error: Exception) -> None:
    """A drawing error in the log, once (a drawing has many parts, and every view draws again)."""
    said = f"{what}{type(error).__name__}: {error}"
    if said in _told:
        return
    _told.add(said)
    import traceback

    from qgis.core import QgsMessageLog
    QgsMessageLog.logMessage(what + "\n" + traceback.format_exc(), LOG_TAG, Qgis.MessageLevel.Warning, notifyUser=False)


def _colours(renderer, base, argb_of, band_no, extent, width, height, feedback) -> Optional[np.ndarray]:
    """The pixels (premultiplied ARGB32, H·W uint32) as the renderer colours them: MIKAGE's, else QGIS's; None for none."""
    if argb_of is not None:
        try:
            return argb_of(renderer, extent, width, height, feedback)
        except Unsupported:
            pass
    block = base.block(renderer, band_no, extent, width, height, feedback)
    if block is None or block.isEmpty() or block.dataType() != Qgis.DataType.ARGB32_Premultiplied:
        return None
    if reconnect.no_file(renderer.input()):
        return None
    return np.frombuffer(bytes(block.data()), dtype=np.uint32, count=width * height)


def _drawn(renderer, base, argb_of, band_no, extent, width, height, feedback):
    """
    MIKAGE's pixels (`argb_of`; None: QGIS colours), interpolated when zoomed in (拡大時の補間, qgis_io/lagrange.py),
    else made of every image pixel a map pixel covers (縮小・拡大をなめらかに, qgis_io/smooth_read.py), else from a coarser
    pyramid level when zoomed out between two (qgis_io/coarser_level.py), else QGIS's own block() (the C++ base) for
    what MIKAGE leaves to it. Nothing once it is called off (QGIS throws it away).
    """
    try:
        return _drawn_by(renderer, base, argb_of, band_no, extent, width, height, feedback)
    except CalledOff:
        return raster_block.new_block(0, 0)  # (empty, as QGIS's own renderers then give)


def _drawn_by(renderer, base, argb_of, band_no, extent, width, height, feedback):
    if width > 0 and height > 0 and renderer.input() is not None:
        try:
            zoom = lagrange.zoomed(renderer.input(), extent, width, height)
            if zoom is not None:
                argb = _colours(renderer, base, argb_of, band_no, zoom.extent, zoom.width, zoom.height, feedback)
                if argb is not None:
                    return _output(zoom.resample(argb), width, height)
        except CalledOff:
            raise
        except Exception as e:  # noqa: BLE001 (drawn as before instead of an empty area)
            _tell("MIKAGE の拡大時の補間: 最近傍で描画", e)
        if argb_of is not None and smooth_read.on():
            try:
                return _output(argb_of(renderer, extent, width, height, feedback, smooth=True), width, height)
            except Unsupported:
                pass
            except CalledOff:
                raise
            except Exception as e:  # noqa: BLE001 (QGIS's own drawing instead of an empty area)
                _tell("MIKAGE の高速描画: QGIS の描画に切り替え", e)
        try:
            shrink = coarser_level.shrunk(renderer, extent, width, height)
            if shrink is not None:
                argb = _colours(renderer, base, argb_of, band_no, extent, shrink.width, shrink.height, feedback)
                if argb is not None:
                    return _output(shrink.enlarge(argb), width, height)
        except CalledOff:
            raise
        except Exception as e:  # noqa: BLE001 (drawn as before instead of an empty area)
            _tell("MIKAGE の縮小時のピラミッド: GDAL の選択した段で描画", e)
        if argb_of is not None:
            try:
                return _output(argb_of(renderer, extent, width, height, feedback), width, height)
            except Unsupported:
                pass
            except CalledOff:
                raise
            except Exception as e:  # noqa: BLE001 (QGIS's own drawing instead of an empty area)
                _tell("MIKAGE の高速描画: QGIS の描画に切り替え", e)
    block = base.block(renderer, band_no, extent, width, height, feedback)
    if reconnect.no_file(renderer.input()):
        return _output(np.zeros(width * height, dtype=np.uint32), width, height)  # (not what was in memory)
    return block


class FastMultiBand(QgsMultiBandColorRenderer):
    """QGIS's multiband colour renderer, drawn by MIKAGE (multiband_argb), interpolated when zoomed in."""
    #: Whether MIKAGE colours the pixels (速い描画); else QGIS does and MIKAGE only interpolates them zoomed in.
    COLOURS = True

    def clone(self):
        return coarser_level.carry(self, multiband_copy(self, type(self)))

    def block(self, band_no, extent, width, height, feedback=None):
        return _drawn(self, QgsMultiBandColorRenderer, multiband_argb if self.COLOURS else None, band_no, extent, width,
                      height, feedback)


class FastGray(QgsSingleBandGrayRenderer):
    """QGIS's single band gray renderer, drawn by MIKAGE (gray_argb), interpolated when zoomed in."""
    COLOURS = True

    def clone(self):
        return coarser_level.carry(self, gray_copy(self, type(self)))

    def block(self, band_no, extent, width, height, feedback=None):
        return _drawn(self, QgsSingleBandGrayRenderer, gray_argb if self.COLOURS else None, band_no, extent, width, height,
                      feedback)


class ZoomMultiBand(FastMultiBand):
    """QGIS's multiband colour renderer coloured by QGIS, interpolated by MIKAGE when zoomed in (拡大時の補間) and read
    from a coarser level zoomed out (縮小時のピラミッド)."""
    COLOURS = False


class ZoomGray(FastGray):
    """QGIS's single band gray renderer coloured by QGIS, interpolated by MIKAGE when zoomed in, a coarser level zoomed out."""
    COLOURS = False


#: Renderers put on layers (a C++-made layer's renderer has its Python half only while Python holds it; see enhance_renderer._kept).
_kept: set = set()


def _keep(renderer) -> None:
    for r in [r for r in _kept if sip.isdeleted(r)]:
        _kept.discard(r)
    _kept.add(renderer)


OURS = (FastMultiBand, FastGray)
QGIS_OWN = (QgsMultiBandColorRenderer, QgsSingleBandGrayRenderer)


def fast(layer) -> bool:
    """Whether MIKAGE colours the layer (速い描画)."""
    return isinstance(layer, QgsRasterLayer) and isinstance(layer.renderer(), OURS) and layer.renderer().COLOURS


def ours(layer) -> bool:
    """Whether the layer is drawn by MIKAGE's renderer (速い描画, 拡大時の補間 or both)."""
    return isinstance(layer, QgsRasterLayer) and isinstance(layer.renderer(), OURS)


def drawable(renderer) -> bool:
    """Whether MIKAGE colours what the renderer shows: its bands of 8 or 16 bits, or of floating-point values (`of_floats`)."""
    provider = renderer.input()
    if provider is None:
        return False
    if isinstance(renderer, QgsMultiBandColorRenderer):
        bands = [renderer.redBand(), renderer.greenBand(), renderer.blueBand()]
    else:
        bands = [renderer.grayBand()]
    if all(band <= 0 for band in bands):
        return False
    if of_floats(provider, [band for band in bands if band > 0]):
        return renderer.alphaBand() <= 0
    return all(provider.dataType(band) in TYPES for band in bands + [renderer.alphaBand()] if band > 0)


def _classes(renderer) -> tuple:
    """(MIKAGE colours, QGIS colours) of the renderer's kind."""
    if isinstance(renderer, QgsMultiBandColorRenderer):
        return FastMultiBand, ZoomMultiBand
    return FastGray, ZoomGray


def _put(layer, renderer, cls) -> None:
    """The layer drawn by `cls` (one of OURS, or QGIS's own) with `renderer`'s settings."""
    if issubclass(cls, QgsMultiBandColorRenderer):
        new = multiband_copy(renderer, cls)
    else:
        new = gray_copy(renderer, cls)
    layer.setRenderer(new)
    if isinstance(new, OURS):
        _keep(new)
    if isinstance(renderer, OURS):
        _kept.discard(renderer)


def _plain(layer) -> bool:
    """Whether the layer can be drawn by MIKAGE's renderer: QGIS's multiband colour or single band gray (or ours)."""
    if not isinstance(layer, QgsRasterLayer) or not layer.isValid():
        return False
    r = layer.renderer()
    return r is not None and (type(r) in QGIS_OWN or isinstance(r, OURS))


def wrap(layer) -> bool:
    """
    MIKAGE colours the layer (QGIS's multiband colour or single band gray renderer, its settings kept); whether it
    does now. Not redrawn: the pixels are the same.
    """
    if not _plain(layer):
        return False  # other renderers (画像補正's, colour ramps, palettes): as they are
    r = layer.renderer()
    if isinstance(r, OURS) and r.COLOURS:
        _keep(r)  # (one put there by other code, a copy of another layer's)
        return True
    if not drawable(r):
        return False  # floats and 32 bits: QGIS colours them
    _put(layer, r, _classes(r)[0])
    return True


def place(layer) -> bool:
    """
    The layer drawn as the person's choices say: MIKAGE colours it (速い描画 on, 8 or 16 bits), else MIKAGE only
    interpolates it zoomed in (拡大時の補間 not 最近傍) and reads a coarser level zoomed out (縮小時のピラミッド), else
    QGIS's own renderer; whether MIKAGE's renderer draws it.
    """
    if not _plain(layer):
        return False
    r = layer.renderer()
    colours, interpolates = _classes(r)
    if on() and drawable(r):
        wanted = colours
    elif lagrange.method() != lagrange.NEAREST or coarser_level.on():
        wanted = interpolates
    else:
        wanted = QgsMultiBandColorRenderer if isinstance(r, QgsMultiBandColorRenderer) else QgsSingleBandGrayRenderer
    if type(r) is not wanted:
        _put(layer, r, wanted)
    elif isinstance(r, OURS):
        _keep(r)
    return issubclass(wanted, OURS)


def unwrap(layer) -> bool:
    """QGIS's own renderer back with the same settings; whether it was MIKAGE's."""
    if not isinstance(layer, QgsRasterLayer):
        return False
    r = layer.renderer()
    if not isinstance(r, OURS):
        return False
    _put(layer, r, QgsMultiBandColorRenderer if isinstance(r, QgsMultiBandColorRenderer) else QgsSingleBandGrayRenderer)
    return True


class FastDraw(QObject):
    """
    Keeps the project's raster layers drawn as the person's choices say (`place`) while 速い描画 or 拡大時の補間 is
    on: those added, and those whose style changed.
    """

    def __init__(self, parent=None, project: Optional[QgsProject] = None):
        super().__init__(parent)
        self.project = project or QgsProject.instance()
        self.running = False
        self._watched: dict = {}

    def refresh(self) -> int:
        """After a choice changed (and at start): on while any is, every layer as they say; how many MIKAGE colours."""
        if on() or lagrange.method() != lagrange.NEAREST or coarser_level.on():
            return self.start()
        self.stop()
        return 0

    def start(self) -> int:
        """On: every raster layer now and later; how many are coloured by MIKAGE."""
        if not self.running:
            self.running = True
            self.project.layersAdded.connect(self._added)
        self._added(list(self.project.mapLayers().values()))
        return self.count()

    def stop(self, put_back: bool = True) -> None:
        if self.running:
            self.running = False
            try:
                self.project.layersAdded.disconnect(self._added)
            except (TypeError, RuntimeError):
                pass
        for layer, *slots in list(self._watched.values()):
            if not sip.isdeleted(layer):
                for signal, slot in zip((layer.rendererChanged, layer.willBeDeleted), slots):
                    try:
                        signal.disconnect(slot)
                    except (TypeError, RuntimeError):
                        pass
                if put_back:
                    unwrap(layer)
        self._watched.clear()

    def count(self) -> int:
        return sum(1 for layer in self.project.mapLayers().values() if fast(layer))

    def _added(self, layers) -> None:
        for layer in layers:
            if not isinstance(layer, QgsRasterLayer) or layer.type() != QgsMapLayer.LayerType.RasterLayer:
                continue
            if layer.id() not in self._watched:
                def changed(layer=layer) -> None:
                    # A new renderer from the symbology page, a pasted style…: MIKAGE's again a moment later
                    # (not inside QGIS's own setRenderer).
                    QTimer.singleShot(0, lambda: self._again(layer))

                def going(layer_id=layer.id()) -> None:
                    self._watched.pop(layer_id, None)

                layer.rendererChanged.connect(changed)
                layer.willBeDeleted.connect(going)
                self._watched[layer.id()] = (layer, changed, going)
            place(layer)

    def _again(self, layer) -> None:
        if self.running and not sip.isdeleted(layer):
            place(layer)
