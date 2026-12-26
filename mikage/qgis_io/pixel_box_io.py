"""
観測記録をピクセル座標で書き出す in QGIS (core/record_boxes.py makes the features): the images' layers as the files the records
are written on. Placements (pixel_place.Placement) are read on the main thread.
"""
from __future__ import annotations

from typing import Optional

from ..core.record_boxes import FROM_PIXEL, FROM_PLACE, ImageFile, Written, records_as_features
from .pixel_place import Placement
from .shift_io import PIXEL_GRID


def placed(p: Optional[Placement]) -> Optional[Placement]:
    """The placement, None when it places the file nowhere (QGIS's bare pixel grid)."""
    if p is None:
        return None
    if not p.gcps and not p.rpc and not p.options and (p.geotransform is None or tuple(p.geotransform) == PIXEL_GRID):
        return None
    return p


__all__ = ["FROM_PIXEL", "FROM_PLACE", "ImageFile", "Written", "placed", "records_as_features"]
