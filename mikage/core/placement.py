"""
画像の置き直し (2026-12-17). tsudo: 「SARのMLA画像が、QGISで正しく描画されない
…場所はあってるんだけど角度がうまくフィットしてない」. Two ways a file says
where it is that QGIS (GDAL) reads only in part, both found with QGIS 3.34 /
GDAL 3.8; the plugin places such an image as the rest of the file says:

1. A GeoTIFF with the pixel size (ModelPixelScaleTag) and several tie points
   (ModelTiepointTag: pixel ↔ place). GDAL takes the first tie point and the
   pixel size only, as an image with north up, and drops the other tie
   points without a word (gdalinfo does not show them either): one corner is
   right, the image is not turned. Placed by all its tie points (GCPs)
   when they disagree with that by more than TIE_TOLERANCE pixels.
2. An image with a north-up geotransform and an RPC model. QGIS places it by
   the geotransform and never uses the RPC. Placed by the RPC (as QGIS
   places an image with an RPC model only) when the two turn the image
   apart by more than TURN_TOLERANCE degrees (or one mirrors it): a north-up
   ortho image that carries its RPC too (optical ortho-ready products)
   agrees with it in direction and is left as it is.
3. A GeoTIFF with the pixel size, a tie point and the transformation matrix
   (ModelTransformationTag: the image turned). GDAL reads the pixel size and
   the tie point (north up) and drops the matrix without a word: the tie
   point's place is right, the image is not turned. Placed by the matrix
   (GCPs at the corners and the centre) when it puts the image more than
   TIE_TOLERANCE pixels from that. (A matrix without the pixel size GDAL
   reads; several tie points beside it: 1.)

tsudo 2026-12-17: 「多分2だと思うんだよね〜〜、どっちにも対応は難しい？」 → both.
tsudo 2026-12-17 (iQPS の L1.1 MLA, after 1 and 2): 「まだ治ってなかった」「(画像の位置の
メッセージは) 出てなかった気がする」 → 3.

Here: reading a TIFF's own tags (stdlib only) and the decisions on numbers;
qgis_io/placement_io.py opens the files and points the layers at a VRT.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import BinaryIO, Optional, Sequence

#: Tie points this many image pixels from where the geotransform puts them: the file is placed by them.
TIE_TOLERANCE = 1.0
#: The RPC model turning the image this many degrees from the geotransform: placed by the RPC.
TURN_TOLERANCE = 2.0

PIXEL_SCALE, TIE_POINTS, TRANSFORMATION = 33550, 33922, 34264
_DOUBLE = 12


@dataclass(frozen=True)
class GeoTiffTags:
    """A GeoTIFF's own placing tags (its first image)."""
    #: ModelPixelScaleTag (x, y, z), None when absent.
    scale: Optional[tuple] = None
    #: ModelTiepointTag as (i, j, k, x, y, z) each.
    ties: tuple = ()
    #: ModelTransformationTag (16 values), None when absent.
    matrix: Optional[tuple] = None


def geotiff_tags(f: BinaryIO) -> Optional[GeoTiffTags]:
    """The placing tags of a TIFF or BigTIFF's first image (an open binary file); None when it is not a TIFF."""
    head = f.read(4)
    if len(head) < 4 or head[:2] not in (b"II", b"MM"):
        return None
    e = "<" if head[:2] == b"II" else ">"
    magic = struct.unpack(e + "H", head[2:4])[0]
    if magic == 42:
        big = False
        offset = struct.unpack(e + "I", f.read(4))[0]
    elif magic == 43:
        big = True
        f.read(4)  # (offset size, always 8, and 0)
        offset = struct.unpack(e + "Q", f.read(8))[0]
    else:
        return None
    f.seek(offset)
    raw = f.read(8 if big else 2)
    if len(raw) < (8 if big else 2):
        return None
    count = struct.unpack(e + ("Q" if big else "H"), raw)[0]
    if count > 4096:  # (not a directory)
        return None
    entry = 20 if big else 12
    table = f.read(count * entry)
    found: dict[int, tuple] = {}
    for n in range(len(table) // entry):
        item = table[n * entry:(n + 1) * entry]
        tag, kind = struct.unpack(e + "HH", item[:4])
        if tag not in (PIXEL_SCALE, TIE_POINTS, TRANSFORMATION) or kind != _DOUBLE:
            continue
        values, where = struct.unpack(e + ("QQ" if big else "II"), item[4:])
        if values == 0 or values > 6 * 100000:
            continue
        if values * 8 <= (8 if big else 4):
            data = item[12:12 + values * 8] if big else b""
        else:
            here = f.tell()
            f.seek(where)
            data = f.read(values * 8)
            f.seek(here)
        if len(data) < values * 8:
            continue
        found[tag] = struct.unpack(e + "%dd" % values, data)
    ties = found.get(TIE_POINTS, ())
    return GeoTiffTags(scale=found.get(PIXEL_SCALE), ties=tuple(tuple(ties[i:i + 6]) for i in range(0, len(ties) - 5, 6)),
                       matrix=found.get(TRANSFORMATION))


def read_geotiff_tags(path: str) -> Optional[GeoTiffTags]:
    """geotiff_tags of a file; None when it cannot be read or is not a TIFF."""
    try:
        with open(path, "rb") as f:
            return geotiff_tags(f)
    except (OSError, struct.error, ValueError):
        return None


def _on_one_line(points: Sequence[tuple]) -> bool:
    """Whether image points (x, y) all lie on one line (or are fewer than 3): they place nothing in two directions."""
    if len(points) < 3:
        return True
    x0, y0 = points[0]
    far = max(points, key=lambda p: (p[0] - x0) ** 2 + (p[1] - y0) ** 2)
    dx, dy = far[0] - x0, far[1] - y0
    length = math.hypot(dx, dy)
    if length == 0:
        return True
    return all(abs((p[0] - x0) * dy - (p[1] - y0) * dx) / length < 1.0 for p in points)


def ignored_tie_points(tags: Optional[GeoTiffTags], geotransform: Optional[Sequence[float]], point: bool = False) -> list:
    """
    The tie points GDAL dropped, as GCPs (pixel, line, x, y, z) in GDAL's
    pixel numbering, when the file has the pixel size and three or more tie
    points not on one line, and one of them is more than TIE_TOLERANCE
    pixels from where GDAL's geotransform (the first and the pixel size)
    puts it; [] otherwise. `point`: the file's pixels are points
    (AREA_OR_POINT=Point: a tie point names a pixel's centre).
    """
    # (A matrix beside them GDAL drops too: the pixel size and the first tie point win.)
    if tags is None or tags.scale is None or len(tags.ties) < 3 or geotransform is None:
        return []
    gt = [float(v) for v in geotransform]
    half = 0.5 if point else 0.0
    gcps = [(i + half, j + half, x, y, z) for i, j, _k, x, y, z in tags.ties]
    if not all(math.isfinite(v) for g in gcps for v in g) or _on_one_line([(g[0], g[1]) for g in gcps]):
        return []
    return gcps if _worst(gcps, gt) > TIE_TOLERANCE else []


def _worst(gcps: Sequence[tuple], gt: Sequence[float]) -> float:
    """How far (image pixels) GDAL's geotransform puts the farthest of the GCPs (pixel, line, x, y, z) from its place."""
    sx, sy = abs(gt[1]) or 1.0, abs(gt[5]) or 1.0
    worst = 0.0
    for px, ln, x, y, _z in gcps:
        ex, ey = gt[0] + px * gt[1] + ln * gt[2], gt[3] + px * gt[4] + ln * gt[5]
        worst = max(worst, math.hypot((x - ex) / sx, (y - ey) / sy))
    return worst


def ignored_matrix(tags: Optional[GeoTiffTags], geotransform: Optional[Sequence[float]], size: Sequence[int],
                   point: bool = False) -> list:
    """
    The transformation matrix GDAL dropped (beside the pixel size and a tie
    point), as GCPs (pixel, line, x, y, z) at the image's corners and centre
    in GDAL's pixel numbering, when it puts one of them more than
    TIE_TOLERANCE pixels from GDAL's geotransform; [] otherwise (or when
    three or more tie points place the image: ignored_tie_points). `size`:
    the image's (width, height). `point` as ignored_tie_points.
    """
    if tags is None or tags.scale is None or not tags.ties or tags.matrix is None or len(tags.matrix) != 16:
        return []
    if geotransform is None or (len(tags.ties) >= 3 and not _on_one_line([(t[0], t[1]) for t in tags.ties])):
        return []
    m = [float(v) for v in tags.matrix]
    if not all(math.isfinite(v) for v in m) or m[0] * m[5] - m[1] * m[4] == 0:
        return []
    w, h = float(size[0]), float(size[1])
    half = 0.5 if point else 0.0
    gcps = [(i + half, j + half, m[0] * i + m[1] * j + m[3], m[4] * i + m[5] * j + m[7], 0.0)
            for i, j in ((0.0, 0.0), (w, 0.0), (w, h), (0.0, h), (w / 2, h / 2))]
    return gcps if _worst(gcps, [float(v) for v in geotransform]) > TIE_TOLERANCE else []


def axes(corners: Sequence[tuple], x_scale: float = 1.0) -> Optional[tuple]:
    """
    The image's column and row directions on the map from where its corners
    are, (top left, top right, bottom right, bottom left) as (x, y): ((cx,
    cy), (rx, ry)) averaged over both sides; `x_scale` multiplies x (cos of
    the latitude for degrees). None for a missing or degenerate corner.
    """
    if len(corners) != 4 or any(c is None for c in corners):
        return None
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = [(float(c[0]) * x_scale, float(c[1])) for c in corners]
    col = ((bx - ax + cx - dx) / 2, (by - ay + cy - dy) / 2)
    row = ((dx - ax + cx - bx) / 2, (dy - ay + cy - by) / 2)
    if math.hypot(*col) == 0 or math.hypot(*row) == 0 or not all(math.isfinite(v) for v in col + row):
        return None
    return col, row


def turn_between(a: Optional[tuple], b: Optional[tuple]) -> Optional[float]:
    """
    How far two placings of an image (axes) turn it apart, in degrees (the
    columns' direction; 180 when one mirrors the other), None when either is
    unknown.
    """
    if a is None or b is None:
        return None
    (ac, ar), (bc, br) = a, b
    if (ac[0] * ar[1] - ac[1] * ar[0]) * (bc[0] * br[1] - bc[1] * br[0]) < 0:
        return 180.0
    d = math.degrees(math.atan2(bc[1], bc[0]) - math.atan2(ac[1], ac[0]))
    return abs((d + 180.0) % 360.0 - 180.0)


def rpc_turned(by_geotransform: Optional[tuple], by_rpc: Optional[tuple]) -> Optional[float]:
    """The turn between the geotransform's placing and the RPC's (axes) when past TURN_TOLERANCE, else None."""
    turn = turn_between(by_geotransform, by_rpc)
    return turn if turn is not None and turn > TURN_TOLERANCE else None
