"""
Where places are in an image's files as the map shows them, and whether they lie in its gap: for the records a dashboard
makes on an image not open in QGIS (core/dash_inputs/obs_new.py), as 観測記録 finds them for one that is
(qgis_io/pixel_place.py, qgis_io/image_gaps.py).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional, Sequence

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


__all__ = ["OnMap", "in_gap", "pixel_at"]
