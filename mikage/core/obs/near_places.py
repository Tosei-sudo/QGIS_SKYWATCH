"""
近傍の地名 (tsudo, 2026-12-25: 「今の内接に加えて、最近傍でいけないかな」「限度は決めたい」): a record in no
named area takes the nearest one within a limit (km) its 通報 field gives (`nearKm`: 5 for a 港, 0.5 for a
桟橋). An area holding the record always comes first; the nearest is by the distance to its outline (a large
harbour is not farther than a small one for its centre being far).

The line itself says only the area's name, as for one holding the record (「通報文は、変えなくていい」): that it is
near and not inside is said on the screen 通報 is made on (「画面上、近接が含まれていたら色を変えるなりして」).

The country fields take the nearest the same way (tsudo, 2026-12-28), said there without the colour.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional, Sequence

import numpy as np

from ..geo_fix import compass
from ..util import is_number, js_string
from .geo import km_text

if TYPE_CHECKING:
    from .alerts import NamedArea

#: The largest limit (km): the squares around a record are read to it (place_cache), a few at most.
MAX_NEAR_KM = 100.0
#: Kilometres in a degree of latitude, and of longitude on the equator.
KM_LAT, KM_LON = 110.574, 111.320


@dataclass(frozen=True)
class NearArea:
    """A named area (or country) near a record that is not in it: how far its outline is, and where the record is from there."""
    area: "NamedArea"
    km: float
    #: From the nearest point of the outline to the record (degrees from north, clockwise).
    bearing: float

    def text(self) -> str:
        """`横須賀港の北東 3.2 km`."""
        name = self.area.name or self.area.code
        return f"{name}の境界上" if round(self.km * 1000) == 0 else f"{name}の{compass(self.bearing)} {km_text(self.km * 1000)}"


def near_km_of(raw: Any, at: str, problems: list[str]) -> Optional[float]:
    """`nearKm`: the limit (km) up to which the nearest named area (or country) is taken; None for none (only one holding the record)."""
    if raw in (None, ""):
        return None
    if not is_number(raw) or isinstance(raw, bool) or not 0 < raw <= MAX_NEAR_KM:
        problems.append(f"{at} の nearKm（近傍の限度 km）は 0 より大きく {js_string(MAX_NEAR_KM)} までの数で指定")
        return None
    return float(raw)


def box_around(lon: float, lat: float, km: float) -> tuple[float, float, float, float]:
    """The box (west, south, east, north; the longitudes may pass ±180) holding everything within `km` of a point."""
    dy = km / KM_LAT
    top = min(89.0, max(abs(lat - dy), abs(lat + dy)))
    dx = min(180.0, km / (KM_LON * math.cos(math.radians(top))))
    return lon - dx, max(-90.0, lat - dy), lon + dx, min(90.0, lat + dy)


def _edge(lon: float, lat: float, rings: Sequence) -> Optional[tuple[float, float]]:
    """(km, bearing) from the nearest point of the rings' edges ((n, 2) arrays) to a point; None without an edge."""
    kx, ky = KM_LON * math.cos(math.radians(lat)), KM_LAT
    best: Optional[tuple[float, float, float]] = None
    for a in rings:
        if not len(a):
            continue
        # The ring on the point's side of the 180° line, on a plane (km) around the point.
        turn = 360.0 * round((float(a[:, 0].min() + a[:, 0].max()) / 2 - lon) / 360.0)
        x1, y1 = (a[:, 0] - turn - lon) * kx, (a[:, 1] - lat) * ky
        dx, dy = np.roll(x1, -1) - x1, np.roll(y1, -1) - y1
        length = dx * dx + dy * dy
        t = np.clip(-(x1 * dx + y1 * dy) / np.where(length > 0, length, 1.0), 0.0, 1.0)
        x, y = x1 + t * dx, y1 + t * dy
        d = x * x + y * y
        i = int(d.argmin())
        if best is None or d[i] < best[0]:
            best = float(d[i]), float(x[i]), float(y[i])
    if best is None:
        return None
    return math.sqrt(best[0]), math.degrees(math.atan2(-best[1], -best[2])) % 360


class NearFinder:
    """The named areas near points (`areas`: those of the squares around them), up to `km` away."""

    def __init__(self, areas: Sequence["NamedArea"], km: float):
        self.areas, self.km = list(areas), km
        self.boxes = np.array([a.box for a in self.areas], dtype=float).reshape(-1, 4)

    def of(self, lon: float, lat: float) -> list[NearArea]:
        """Those not holding the point, the nearest first (as near: the smaller)."""
        if not self.areas or not self.km > 0 or not (math.isfinite(lon) and math.isfinite(lat)):
            return []
        w, s, e, n = box_around(lon, lat, self.km)
        b = self.boxes
        turn = 360.0 * np.round(((b[:, 0] + b[:, 2]) / 2 - lon) / 360.0)
        out = []
        for i in np.flatnonzero((b[:, 0] - turn <= e) & (b[:, 2] - turn >= w) & (b[:, 1] <= n) & (b[:, 3] >= s)):
            area = self.areas[int(i)]
            if area.contains(lon, lat):
                continue
            found = _edge(lon, lat, area.ring_arrays())
            if found is not None and found[0] <= self.km:
                out.append(NearArea(area, *found))
        # (To the metre: a 桟橋 and its 港 share an edge.)
        return sorted(out, key=lambda x: (round(x.km, 3), x.area.size))
