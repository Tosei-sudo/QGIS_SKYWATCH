"""
壊れたピラミッドの点検 (tsudo 2026-12-13: 「オーバービューファイルが破損して
いる場合に、引きで画像が表示されず、観測記録も当然ノーデータなので出ない…
オーバービューが正しいかどうかって見分けられない？」 → 「自動で直す」).

An image's pyramid (its overviews: an .ovr beside it or in the cache or
temporary folder, or the levels inside a GeoTIFF) is checked against the
image itself, reading little of either (check):

- 形: each level is the image's size divided by a whole factor (±1 pixel),
  with as many bands, of the image's type. An .ovr of another image (one
  replaced by a new delivery) is caught here.
- 読める: the smallest level is read whole, every band (a cut-off .ovr, as
  GDAL writes the smallest last, can no longer be read there), and an .ovr
  GDAL cannot open at all (0 bytes) is an error too: GDAL silently reads
  without it, and it stops MIKAGE from building one (build_external sees
  the file).
- 中身: at a few places (POINTS) where the image has data all around, each
  level's pixel lies within the values of the image's pixels it stands for
  (their least and most, with room for resampling and JPEG): a level of
  no data, of 0s or of one value, or of another image, fails at most of them.
- 一色: the smallest level all one value (0s, say) while that value lies
  outside the middle of the image's own values (CONSTANT_SHARE at either
  end, over small windows at the places looked at): a dark image's 0s lie
  within its pixels' least and most, so 中身 alone misses them (tsudo
  2026-12-15: 「すべてが0のオーバービュー…0が入ってる」). Read only when the
  level is all one value, which a real image's never is.

Each level is read at the first place, the coarsest compared one at every
place (a level failing there is looked at everywhere before it is judged);
the image is read once per place (one window the coarsest compared level's
pixel stands for, which the finer levels' nest in): about 15 small reads,
1–15 ms for an .ovr, about 0.05 s for a COG of noise (tsudo 2026-12-14:
「0.1秒を切るように頑張って！」).

Only GDAL is used (no QGIS): called in a task, in any thread.
"""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np
from osgeo import gdal

#: Where the levels are: an .ovr beside the image, an .ovr elsewhere (the cache or temporary folder, named in the
#: image's .aux.xml), inside the image file (a GeoTIFF's own), none, or a format's own levels (JPEG 2000…, not checked).
BESIDE, ELSEWHERE, INSIDE, NONE, OTHER = "beside", "elsewhere", "inside", "none", "other"

#: The places looked at, as fractions of the image's width and height, in order; the first POINTS where the image
#: has data all around are used.
CANDIDATES = ((0.5, 0.5), (0.25, 0.25), (0.75, 0.75), (0.75, 0.25), (0.25, 0.75),
              (0.5, 0.25), (0.5, 0.75), (0.25, 0.5), (0.75, 0.5))
POINTS = 4
#: The widest window of the image read for a level's pixel (pixels): coarser levels are only read, not compared.
MAX_WINDOW = 256
#: Room around the image's least and most values a level's pixel may lie in: this share of their spread there, and
#: of the spread over all places (resampling such as CUBIC overshoots a little, JPEG moves values a little).
LOCAL_ROOM, GLOBAL_ROOM = 0.25, 0.05
#: 一色: the share of the image's values at either end a level of one value must lie beyond, and the windows read (pixels).
CONSTANT_SHARE, CONSTANT_WINDOW = 0.10, 32


@dataclass(frozen=True)
class Verdict:
    """What the check found."""

    #: True: the pyramid can be used (or there is none, or it is not checked).
    ok: bool
    #: BESIDE, ELSEWHERE, INSIDE, NONE or OTHER.
    where: str
    #: The .ovr ("" inside the image or without one).
    ovr: str = ""
    #: Why it is broken (the log and the message bar), "" when ok.
    reason: str = ""
    #: The broken level (1 the finest), 0 when not one level's.
    level: int = 0
    #: How long the check took (ms).
    ms: float = 0.0


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def beside_ovr(path: str) -> str:
    """The .ovr beside an image ("" for none), as GDAL looks for it (`.ovr`, then `.OVR`)."""
    for name in (path + ".ovr", path + ".OVR"):
        if os.path.isfile(name):
            return name
    return ""


def _where(path: str, ds) -> tuple[str, str]:
    """Where an image's levels are, and their .ovr."""
    band = ds.GetRasterBand(1)
    if band.GetOverviewCount() == 0:
        return NONE, beside_ovr(path)
    level_ds = band.GetOverview(0).GetDataset()
    held = level_ds.GetDescription() if level_ds is not None else ""
    if held and held.lower().endswith(".ovr") and not _same(held, path):
        return (BESIDE if _same(held, path + ".ovr") else ELSEWHERE), held
    if ds.GetDriver().ShortName == "GTiff":
        return INSIDE, ""
    return OTHER, ""


def _is_vrt(ds) -> bool:
    # A VRT (位置ずらし, クイック幾何補正, a complex SAR image's amplitude) shows its source's levels: that image is checked.
    return ds.GetDriver().ShortName == "VRT"


class _Errors:
    """GDAL's failures while reading, kept instead of printed (this thread's only, as GDAL's handlers are)."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def __call__(self, kind, number, message) -> None:
        if kind >= gdal.CE_Failure:
            self.messages.append(str(message))

    def __enter__(self) -> "_Errors":
        gdal.PushErrorHandler(self)
        return self

    def __exit__(self, *exc) -> None:
        gdal.PopErrorHandler()


def _read(band, x: int, y: int, w: int, h: int, errors: _Errors) -> Optional[np.ndarray]:
    """A window of a band, None when GDAL could not read it (its message in `errors`)."""
    errors.messages.clear()
    try:
        data = band.ReadAsArray(x, y, w, h)
    except RuntimeError as error:  # GDAL's exceptions on (gdal.UseExceptions)
        errors.messages.append(str(error))
        return None
    return None if data is None or errors.messages else data


def _factor(size: int, level_size: int) -> int:
    return max(1, round(size / max(1, level_size)))


def _shape_problem(ds, levels: int) -> str:
    """What does not fit between the levels and the image ("" when all do)."""
    width, height, count = ds.RasterXSize, ds.RasterYSize, ds.RasterCount
    first = ds.GetRasterBand(1)
    for b in range(1, count + 1):
        band = ds.GetRasterBand(b)
        if band.GetOverviewCount() != levels:
            return f"バンド {b} の段の数 {band.GetOverviewCount()} がバンド 1 の {levels} と異なる"
    for i in range(levels):
        level = first.GetOverview(i)
        if level is None:
            return f"段 {i + 1} なし"
        f = (_factor(width, level.XSize) + _factor(height, level.YSize)) // 2
        if f < 2 or abs(math.ceil(width / f) - level.XSize) > 1 or abs(math.ceil(height / f) - level.YSize) > 1:
            return f"段 {i + 1} の大きさ {level.XSize}×{level.YSize} が画像 {width}×{height} と不一致（別の画像のものの可能性）"
        for b in range(1, count + 1):
            other = ds.GetRasterBand(b).GetOverview(i)
            if other is None or (other.XSize, other.YSize) != (level.XSize, level.YSize):
                return f"段 {i + 1} のバンド {b} の大きさが異なる"
            if other.DataType != ds.GetRasterBand(b).DataType:
                return f"段 {i + 1} のバンド {b} の型 {gdal.GetDataTypeName(other.DataType)} が画像の {gdal.GetDataTypeName(ds.GetRasterBand(b).DataType)} と異なる"
    return ""


def _valid(values: np.ndarray, nodata: Optional[float]) -> np.ndarray:
    """Which values are data (not the no-data value, not NaN)."""
    ok = np.ones(values.shape, dtype=bool)
    if values.dtype.kind == "f":
        ok &= ~np.isnan(values)
    if nodata is not None and not (isinstance(nodata, float) and math.isnan(nodata)):
        ok &= values != nodata
    return ok


def _shown(value: float) -> str:
    return "ノーデータ（NaN）" if math.isnan(value) else f"{value:g}"


def _one_value(ds, smallest: list, errors: _Errors) -> str:
    """
    一色 (see the module): what is wrong when a band's smallest level is all one
    value lying outside the middle of the image's own values there ("" when not).
    """
    width, height = ds.RasterXSize, ds.RasterYSize
    side = min(CONSTANT_WINDOW, width, height)
    for b, values in enumerate(smallest, 1):
        if values.size < 4:
            continue
        flat = values.ravel()
        if flat.dtype.kind == "f" and np.isnan(flat).all():
            value = float("nan")
        elif np.all(flat == flat[0]):
            value = float(flat[0])
        else:
            continue
        band = ds.GetRasterBand(b)
        parts = []
        for fx, fy in CANDIDATES:
            x = min(width - side, max(0, int(width * fx) - side // 2))
            y = min(height - side, max(0, int(height * fy) - side // 2))
            window = _read(band, x, y, side, side, errors)
            if window is None:
                return ""  # the image itself cannot be read there: not judged
            parts.append(window.ravel().astype(np.float64))
        base = np.concatenate(parts)
        base = base[~np.isnan(base)]
        if base.size == 0:
            continue
        low, high = np.quantile(base, [CONSTANT_SHARE, 1.0 - CONSTANT_SHARE])
        if math.isnan(value) or value < low or value > high:
            return (f"バンド {b} ですべて {_shown(value)}（画像の値の大半は {float(low):.4g}〜{float(high):.4g}。"
                    "0・一色で埋まったピラミッド）")
    return ""


def check(path: str, vrt: bool = False) -> Verdict:
    """
    Whether an image's pyramid can be used (see the module); an image GDAL
    cannot open is not judged (ok), nor a VRT unless `vrt` (one of the
    pyramids built on this PC: overview_repair's, with its .ovr beside it).
    """
    started = time.perf_counter()

    def verdict(ok: bool, where: str, ovr: str = "", reason: str = "", level: int = 0) -> Verdict:
        return Verdict(ok, where, ovr, reason, level, round((time.perf_counter() - started) * 1000.0, 1))

    with _Errors() as errors:
        try:
            ds = gdal.Open(path, gdal.GA_ReadOnly)
        except RuntimeError:
            ds = None
        if ds is None or ds.RasterCount == 0:
            return verdict(True, NONE)
        if _is_vrt(ds) and not vrt:
            return verdict(True, OTHER)
        where, ovr = _where(path, ds)
        if where == NONE:
            if ovr:
                size = os.path.getsize(ovr) if os.path.exists(ovr) else 0
                return verdict(False, BESIDE, ovr, f"{os.path.basename(ovr)} は GDAL で読み込み不可（{size:,} バイト。破損か空）")
            return verdict(True, NONE)
        if where == OTHER:
            return verdict(True, OTHER)
        first = ds.GetRasterBand(1)
        levels = first.GetOverviewCount()
        problem = _shape_problem(ds, levels)
        if problem:
            return verdict(False, where, ovr, problem)
        # The smallest level whole, every band: GDAL writes it last, so a cut-off .ovr fails here.
        last = levels - 1
        smallest = []
        for b in range(1, ds.RasterCount + 1):
            level = ds.GetRasterBand(b).GetOverview(last)
            values = _read(level, 0, 0, level.XSize, level.YSize, errors)
            if values is None:
                return verdict(False, where, ovr, f"段 {last + 1} は読み込み不可（{(errors.messages or ['?'])[0]}）", last + 1)
            smallest.append(values)
        if gdal.DataTypeIsComplex(first.DataType):
            return verdict(True, where, ovr)
        problem = _one_value(ds, smallest, errors)
        if problem:
            return verdict(False, where, ovr, f"段 {last + 1}（最小）が{problem}", last + 1)
        width, height = ds.RasterXSize, ds.RasterYSize
        nodata = first.GetNoDataValue()
        overviews = [first.GetOverview(i) for i in range(levels)]
        factors = [(_factor(width, o.XSize) + _factor(height, o.YSize)) // 2 for o in overviews]
        compared = [i for i, f in enumerate(factors) if f <= MAX_WINDOW]
        span = max((factors[i] for i in compared), default=1)
        integer = not gdal.GetDataTypeName(first.DataType).startswith("Float")
        # The places: one window of the image each (the coarsest compared level's pixel there), where it has data all around.
        places = []
        for fx, fy in CANDIDATES:
            if len(places) >= POINTS:
                break
            px, py = min(width - 1, int(width * fx)), min(height - 1, int(height * fy))
            x0, y0 = (px // span) * span, (py // span) * span
            w, h = min(span, width - x0), min(span, height - y0)
            window = _read(first, x0, y0, w, h, errors)
            if window is None:
                # The image itself cannot be read there: not the pyramid's fault (it is not judged).
                return verdict(True, where, ovr)
            if not _valid(window, nodata).all():
                continue
            places.append((px, py, x0, y0, window.astype(np.float64)))
        if not places:
            return verdict(True, where, ovr)
        spread = max(float(p[4].max()) for p in places) - min(float(p[4].min()) for p in places)
        coarsest = compared[-1] if compared else -1

        class Unreadable(Exception):
            pass

        def fails(i: int, place) -> Optional[bool]:
            """Whether level i's pixel at a place lies outside the image's values there (None: not compared)."""
            level, f = overviews[i], factors[i]
            px, py, x0, y0, window = place
            ox, oy = min(px // f, level.XSize - 1), min(py // f, level.YSize - 1)
            value = _read(level, ox, oy, 1, 1, errors)
            if value is None:
                raise Unreadable()
            if i not in compared:
                return None
            # The image's pixels the level's pixel stands for, inside the window read (the factors nest in it).
            sx, sy = ox * f - x0, oy * f - y0
            w, h = min(f, width - ox * f), min(f, height - oy * f)
            if 0 <= sx and 0 <= sy and sx + w <= window.shape[1] and sy + h <= window.shape[0]:
                part = window[sy:sy + h, sx:sx + w]
            else:
                # A factor that does not nest in the window (not a power of two): read on its own.
                sub = _read(first, ox * f, oy * f, w, h, errors)
                if sub is None or not _valid(sub, nodata).all():
                    return None
                part = sub.astype(np.float64)
            if not _valid(value, nodata)[0, 0]:
                return True
            v, low, high = float(value[0, 0]), float(part.min()), float(part.max())
            room = LOCAL_ROOM * (high - low) + GLOBAL_ROOM * spread + (1.0 if integer else 0.0)
            return not (low - room <= v <= high + room)

        for i in range(levels):
            f = factors[i]
            # Each level at the first place, the coarsest compared (one block, read whole above) at every place;
            # a level failing somewhere is looked at everywhere before it is judged (most places, at least two).
            looked = places if i == coarsest else places[:1]
            try:
                answers = [fails(i, place) for place in looked]
                if any(answers) and len(looked) < len(places):
                    answers += [fails(i, place) for place in places[len(looked):]]
            except Unreadable:
                return verdict(False, where, ovr, f"段 {i + 1}（1/{f}）は読み込み不可（{(errors.messages or ['?'])[0]}）", i + 1)
            checked = sum(1 for a in answers if a is not None)
            failed = sum(1 for a in answers if a)
            if failed * 2 >= checked > 0 and (failed >= 2 or checked == 1):
                return verdict(False, where, ovr, f"段 {i + 1}（1/{f}）の値が画像と不一致（{checked} か所中 {failed} か所。"
                                                  "ノーデータ・0・別の画像のものなど）", i + 1)
        return verdict(True, where, ovr)


#: The windows (pixels a side) of the image read for its colours while its pyramid is not used (sample).
SAMPLE_WINDOW = 256
#: Values kept per band (quantiles 0, 0.1 %, … 100 %).
QUANTILES = 1001


@dataclass(frozen=True)
class BandSample:
    """A band's values over a few windows of the image itself (not its pyramid): for its colours' stretch."""

    #: The values at 0, 0.1 %, … 100 % (QUANTILES).
    quantiles: tuple
    mean: float
    std: float

    def at(self, share: float) -> float:
        """The value below which `share` (0–1) of the values lie."""
        share = min(1.0, max(0.0, share))
        return float(np.interp(share * (QUANTILES - 1), np.arange(QUANTILES), np.asarray(self.quantiles)))


def sample(path: str, bands: int = 8) -> dict:
    """
    The image's values (its first `bands` bands) over windows at the places
    the check looks at, read from the image itself: the colours' stretch of a
    layer reading it without its pyramid (QGIS's own would come from the
    broken pyramid: GDAL's approximate statistics read it even then). {} when
    nothing could be read. About 9 blocks of the image.
    """
    out: dict = {}
    with _Errors() as errors:
        try:
            ds = gdal.Open(path, gdal.GA_ReadOnly)
        except RuntimeError:
            ds = None
        if ds is None or ds.RasterCount == 0:
            return out
        width, height = ds.RasterXSize, ds.RasterYSize
        side = min(SAMPLE_WINDOW, width, height)
        for b in range(1, min(bands, ds.RasterCount) + 1):
            band = ds.GetRasterBand(b)
            if gdal.DataTypeIsComplex(band.DataType):
                continue
            nodata = band.GetNoDataValue()
            parts = []
            for fx, fy in CANDIDATES:
                x0 = max(0, min(width - side, int(width * fx) - side // 2))
                y0 = max(0, min(height - side, int(height * fy) - side // 2))
                window = _read(band, x0, y0, side, side, errors)
                if window is not None:
                    parts.append(window[_valid(window, nodata)].astype(np.float64))
            values = np.concatenate(parts) if parts else np.array([])
            if values.size == 0:
                continue
            # Enough for the stretch's quantiles: every n-th value.
            values = values[::max(1, values.size // 200_000)]
            quantiles = np.quantile(values, np.linspace(0.0, 1.0, QUANTILES))
            out[b] = BandSample(tuple(float(q) for q in quantiles), float(values.mean()), float(values.std()))
    return out
