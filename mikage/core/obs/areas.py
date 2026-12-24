"""
The areas of the observations kept on their images (the store's `areas`
layer, TBL_OBSERVATION_AREA):

- 不可範囲 (tsudo 2026-11-19): a part of an image that could not be looked
  at (under cloud, haze…), with the reason (`unseen`). The things that may be
  there are 「不可」 in that image, not 消失.
- 誤検出 (2026-11-27): a small area around an AI result judged wrong
  (SOURCE 「AI誤検出」, core/obs/ai_origin.py), a hard negative for training.

確認範囲 (an area looked over, with every thing of a kind there recorded) was
dropped on 2026-12-05 (tsudo: 「確認範囲は都度作るのも面倒」): an image whose
担当 is 完了 has been looked over as a whole (but its 不可範囲). Rows of the
layer that are neither (確認範囲 made before) are not read.
"""
from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from ..util import is_record
from .ai_origin import AiOrigin, origin_of

#: The area's attributes by role, the names used when the settings do not map them.
DEFAULT_AREA_FIELDS: dict[str, str] = {
    "id": "AREA_ID",
    "imageId": "IMAGE_ID",
    "imageName": "IMAGE_NAME",
    "imageTime": "IMAGE_TIME",
    "note": "NOTE",
    "recordedBy": "OBSERVER",
    "created": "CREATED_AT",
    "updated": "UPDATED_AT",
    "deleted": "DELETED_AT",
    #: 不可の理由: set for a 不可範囲 (empty for a 誤検出).
    "unseen": "UNSEEN_REASON",
    #: 衛星名 (2026-11-20), as the records': optional.
    "satellite": "SATELLITE",
    #: 機密区分 (2026-12-23): optional, as the records'.
    "securityLevel": "SECURITY_LEVEL",
    #: Its kinds of information (2026-12-24): optional, their codes or names between commas.
    "securityCategory": "SECURITY_CATEGORY",
    #: A result judged wrong (誤検出, 2026-11-27): SOURCE 「AI誤検出」 and the result (core/obs/ai_origin.py); empty for others.
    "aiSource": "SOURCE",
    "aiLayer": "AI_LAYER",
    "aiResultId": "AI_RESULT_ID",
    "aiScore": "AI_SCORE",
    "aiModel": "AI_MODEL",
    "aiDetectedAt": "AI_DETECTED_AT",
}
_FEATURE_LAYER = re.compile(r"/FeatureServer/\d+$", re.IGNORECASE)
_NAME = re.compile(r"^[\w.]+$", re.ASCII)


@dataclass
class ObsArea:
    """A 不可範囲 or a 誤検出 of one image."""
    id: str
    image_id: str
    image_name: str
    image_time: Optional[int]
    #: Its outline: longitude / latitude, closed.
    ring: list[list[float]]
    note: str
    created_at: int
    updated_at: int
    deleted_at: Optional[int] = None
    recorded_by: str = ""
    #: A 不可範囲: why it could not be looked at (雲・霞…); '' for a 誤検出.
    unseen: str = ""
    #: 衛星名 of its image, as the records' (Observation.satellite); '' when not known.
    satellite: str = ""
    #: 機密区分 of its image, as the records' (Observation.level); '' its table's.
    level: str = ""
    #: The AI result it records as wrong (誤検出: source AI_REJECTED), None for a 不可範囲.
    ai: Optional[AiOrigin] = None

    def __post_init__(self) -> None:
        if self.ai is not None and not isinstance(self.ai, AiOrigin):
            self.ai = origin_of(self.ai)

    @property
    def rejection(self) -> bool:
        """Whether it records an AI result as wrong (a hard negative for training)."""
        return self.ai is not None and self.ai.rejected


def used(area: ObsArea) -> bool:
    """Whether an area read is one this version keeps: a 不可範囲 or a 誤検出 (not a 確認範囲 made before 2026-12-05)."""
    return bool(area.unseen) or area.rejection


@dataclass
class AreaStoreConfig:
    """An observation store's `areas`: an editable polygon layer."""
    url: str
    fields: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_AREA_FIELDS))
    soft_delete: bool = True


def area_store_of(value: Any, problems: list[str], at: str) -> Optional[AreaStoreConfig]:
    """`areas`: the layer's URL, or `{url, token, fields, softDelete}`; None (the reason in `problems`) when it cannot be used."""
    v = {"url": value} if isinstance(value, str) else value if is_record(value) else None
    url = v["url"].split("?", 1)[0].rstrip("/") if v and isinstance(v.get("url"), str) else ""
    if not _FEATURE_LAYER.search(url):
        problems.append(f"{at} は編集可能 …/FeatureServer/1 のようなポリゴンレイヤーの URL で指定")
        return None
    fields = dict(DEFAULT_AREA_FIELDS)
    if is_record(v.get("fields")):
        for key, name in v["fields"].items():
            if key not in DEFAULT_AREA_FIELDS:
                problems.append(f"{at} の fields.{key} は使用不可の役割")
            elif isinstance(name, str) and _NAME.match(name):
                fields[key] = name
            else:
                problems.append(f"{at} の fields.{key} は属性名で指定")
    return AreaStoreConfig(url=url, fields=fields, soft_delete=v.get("softDelete") is not False)


def new_area_id() -> str:
    """A new area id."""
    return str(uuid.uuid4())


def box_ring(box) -> list[list[float]]:
    """The closed outline of a longitude / latitude box [west, south, east, north]."""
    w, s, e, n = box
    return [[w, s], [e, s], [e, n], [w, n], [w, s]]


def is_box(ring) -> bool:
    """Whether an outline is a longitude / latitude box (box_ring's: two corners, 「表示範囲」, 「画像の範囲」)."""
    corners = [tuple(p[:2]) for p in ring]
    if len(corners) > 1 and corners[0] == corners[-1]:
        corners.pop()
    return len(corners) == 4 and len({x for x, _ in corners}) == 2 and len({y for _, y in corners}) == 2


def ring_km2(ring) -> float:
    """Roughly how large an outline is (km²): on a plane, the longitudes scaled by its latitude's cosine."""
    corners = [(p[0], p[1]) for p in ring]
    if len(corners) < 3:
        return 0.0
    lat0 = sum(y for _, y in corners) / len(corners)
    kx, ky = 111.32 * math.cos(math.radians(lat0)), 110.57
    xy = [(x * kx, y * ky) for x, y in corners]
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]))) / 2


def area_contains(area: ObsArea, lon: float, lat: float) -> bool:
    """Whether a place is inside an area's outline (even-odd)."""
    ring = area.ring
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def covering_areas(areas: list[ObsArea], image_id: str, lon: float, lat: float) -> list[ObsArea]:
    """The living 不可範囲 of an image over a place."""
    return [a for a in areas if a.deleted_at is None and a.image_id == image_id and a.unseen and area_contains(a, lon, lat)]


def area_label(area: ObsArea) -> str:
    """What an area is called in lists: 「不可範囲（雲）」, 「誤検出」."""
    if area.unseen:
        reason = area.unseen.strip()
        return f"不可範囲（{reason}）" if reason and reason != "不可" else "不可範囲"
    return "誤検出"
