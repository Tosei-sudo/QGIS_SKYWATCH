"""
The icons at the middle of the listed images' footprints (tsudo 2026-12-25: 「画像カタログの検索結果について、枠だけじゃなく
その中心にアイコンがほしい」, card 「種別ごと＋件数」, then 「クラスタリングを外せるようにもしておいて」): which sign an image's icon
has, and which icons are put together into one with how many they are.

Pure Python: ui/catalog_icons.py draws them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Hashable, Optional, Sequence

from ..plan.api import kinds

#: The signs: a camera (光学), waves (SAR), a thermometer (IR), a picture (a kind not known, images of several kinds).
OPTICAL_SIGN, RADAR_SIGN, THERMAL_SIGN, IMAGE_SIGN = "optical", "radar", "thermal", "image"
#: A word of a thermal kind (a kind of `satelliteKinds` may be called otherwise than IR).
_THERMAL = ("IR", "赤外", "熱赤外", "サーマル", "thermal", "infrared")


def sign_of(kind: Optional[str]) -> str:
    """The sign of a kind of satellite (a name of `satelliteKinds`, as sensors.sensor_kind says); None: not known."""
    found = kinds().named(kind) if kind else None
    if found is None:
        return IMAGE_SIGN
    if found.radar:
        return RADAR_SIGN
    words = {w.casefold() for w in found.all_words()}
    return THERMAL_SIGN if any(w.casefold() in words for w in _THERMAL) else OPTICAL_SIGN


def common_sign(signs: Sequence[str]) -> str:
    """The sign of icons put together: theirs when all have the same, else a picture."""
    return signs[0] if signs and len(set(signs)) == 1 else IMAGE_SIGN


@dataclass(frozen=True)
class IconPlace:
    """An icon on the map: where (as given to `icon_places`), and the images it stands for (their rows)."""
    x: float
    y: float
    rows: tuple


def icon_places(points: Sequence[tuple[Hashable, float, float]], near: float) -> list[IconPlace]:
    """
    The icons of images at (row, x, y): those closer than `near` to one before them go into its icon, which stays
    where the first of them is; `near` 0: one icon for each.
    """
    if near <= 0:
        return [IconPlace(x, y, (row,)) for row, x, y in points]
    places: list[tuple[float, float, list]] = []
    #: The icons by the square of `near` they are in: only those of the squares around a point can be near it.
    squares: dict[tuple[int, int], list[int]] = {}
    for row, x, y in points:
        sx, sy = math.floor(x / near), math.floor(y / near)
        best, best_d = None, near
        for i in (i for dx in (-1, 0, 1) for dy in (-1, 0, 1) for i in squares.get((sx + dx, sy + dy), ())):
            d = math.hypot(places[i][0] - x, places[i][1] - y)
            if d < best_d:
                best, best_d = i, d
        if best is None:
            squares.setdefault((sx, sy), []).append(len(places))
            places.append((x, y, [row]))
        else:
            places[best][2].append(row)
    return [IconPlace(x, y, tuple(rows)) for x, y, rows in places]
