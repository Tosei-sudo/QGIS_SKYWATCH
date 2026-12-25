"""
Where places are in an image's files as the map shows them, and whether they lie in its gap: for the records a dashboard
makes on an image not open in QGIS (core/dash_inputs/obs_new.py), as 観測記録 finds them for one that is
(qgis_io/pixel_place.py, qgis_io/image_gaps.py).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any, Callable, Optional, Sequence

from .common import ViewError
from .raster import Facts, mercator, pixel_of, pixel_size, read_box

#: Pixels read across a place's surroundings, each way (the outer ones at its reach), as qgis_io/image_gaps.py.
SAMPLES = 5


@dataclass(frozen=True)
class OnMap:
    """A file of an image as the map shows it (obs_flow.on_map)."""
    #: As the image's record names it (IMAGE_FILE).
    file: str
    facts: Facts
    #: The bands drawn (0-based) and the no-data values the image rule adds.
    shown: tuple = ()
    no_data: tuple = ()
    #: The file as its own georeferencing places it, when the map shows it moved or corrected (None: `facts`).
    own: Optional[Facts] = None
    #: 位置ずらし (common.Placed.shift).
    shift: tuple = ()


def _near(f: Facts, lon: float, lat: float, reach: float = 0.0) -> bool:
    dy = reach / 111_320.0
    dx = dy / max(0.01, math.cos(math.radians(lat)))
    return f.box is not None and f.box[0] - dx <= lon <= f.box[2] + dx and f.box[1] - dy <= lat <= f.box[3] + dy


def pixel_at(files: Sequence[OnMap], lon: float, lat: float) -> Optional[tuple[str, float, float]]:
    """(file, x, y): the pixel of a place in the first of the files it lies in; None in none of them."""
    for x in files:
        if not _near(x.facts, lon, lat):
            continue
        try:
            found, (width, height) = pixel_of(x.facts, lon, lat), pixel_size(x.facts)
        except ViewError:
            continue
        if found is not None and 0 <= found[0] <= width and 0 <= found[1] <= height:
            return x.file, round(found[0], 2), round(found[1], 2)
    return None


def own_pixel_at(files: Sequence[OnMap], lon: float, lat: float) -> Optional[tuple[str, float, float]]:
    """As pixel_at, of a place another system found in the file as it is: by the file's own georeferencing (no 位置ずらし, no correction)."""
    return pixel_at([replace(x, facts=x.own) if x.own is not None else x for x in files], lon, lat)


def mover(files: Sequence[OnMap]) -> Optional[Callable[[float, float], tuple[float, float]]]:
    """
    Where a place found in the image's files as they are is drawn on the map: moved as far as the file it lies in is by
    位置ずらし (as qgis_io/ai_shift_io.py `shown` moves another system's AI results); None when none of them is moved.
    """
    if not any(x.shift for x in files):
        return None
    ways = [(x.own or x.facts, *_ways(x.shift)) for x in files]

    def move(lon: float, lat: float) -> tuple[float, float]:
        f, to, back = next((w for w in ways if w[0].box is not None and w[0].box[0] <= lon <= w[0].box[2] and w[0].box[1] <= lat <= w[0].box[3]), ways[0])
        if to is None:
            return lon, lat
        try:
            x, y = to(lon, lat)
            x, y = back(x, y)
        except RuntimeError:  # (Outside what the CRS reaches.)
            return lon, lat
        return (x, y) if math.isfinite(x) and math.isfinite(y) else (lon, lat)

    return move


def _ways(shift: tuple) -> tuple:
    """(to the shift's CRS and moved, back to WGS 84), (None, None) for a file not moved."""
    if not shift:
        return None, None
    from osgeo import osr

    dx, dy, crs = shift
    there, wgs = osr.SpatialReference(), osr.SpatialReference()
    there.SetFromUserInput(str(crs))
    wgs.ImportFromEPSG(4326)
    for s in (there, wgs):
        s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    out, home = osr.CoordinateTransformation(wgs, there), osr.CoordinateTransformation(there, wgs)

    def to(lon: float, lat: float) -> tuple[float, float]:
        x, y, _z = out.TransformPoint(lon, lat)
        return x + float(dx), y + float(dy)

    def back(x: float, y: float) -> tuple[float, float]:
        lon, lat, _z = home.TransformPoint(x, y)
        return lon, lat

    return to, back


def _drawn(x: OnMap, lon: float, lat: float, reach: float) -> bool:
    """Whether any pixel read around a place, out to `reach` m, is drawn. ViewError when they cannot be read."""
    if not _near(x.facts, lon, lat, reach):
        return False
    # Web Mercator's metres at that latitude; wide enough that the middles of the outer pixels read are at the reach.
    half = reach / max(0.01, math.cos(math.radians(lat))) * SAMPLES / (SAMPLES - 1)
    cx, cy = mercator(lon, lat)
    _bands, valid = read_box(x.facts, list(x.shown), (cx - half, cy - half, cx + half, cy + half), SAMPLES, SAMPLES, x.no_data, "near")
    return bool(valid.any())


def in_gap(files: Sequence[OnMap], place: Any) -> bool:
    """Whether a place (lon, lat, reach m: core/obs/gaps.Place) lies wholly in the image's gap: in none of its files a pixel drawn."""
    lon, lat, reach = place
    return not any(_drawn(x, lon, lat, reach) for x in files)


__all__ = ["OnMap", "in_gap", "mover", "own_pixel_at", "pixel_at"]
