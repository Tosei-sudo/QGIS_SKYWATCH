"""
What an article's picture says of the 観測記録 it was taken from (「実例に追加」, 「観測記録から」): the page's address
(core/dash_inputs/knowledge.py) and QGIS's window (ui/knowledge_example.py) say the same.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from .. import classification
from ..esri import EsriClient, EsriError
from ..named_areas import areas_at, settings_for

#: How wide a picture shows of a thing of a known length (times it, m between these) or of none (m).
AROUND, SPAN_LEAST, SPAN_MOST, SPAN_M = 2.2, 60, 3000, 250


def span_of(length: Optional[float]) -> int:
    return round(min(max(length * AROUND, SPAN_LEAST), SPAN_MOST)) if length else SPAN_M


def place_of(client: EsriClient, config: Any, lon: float, lat: float) -> str:
    """The smallest named area a record is in ('' none, or it cannot be asked now)."""
    settings = settings_for(config)
    try:
        return next((a.name for a in areas_at(client, settings, lon, lat) if a.name), "") if settings is not None else ""
    except EsriError:
        return ""


def sensor_of(client: EsriClient, config: Any, satellite: str) -> str:
    """光学・SAR… of a satellite, as the 衛星の表 and the 別名 say ('' not known, or it cannot be asked now)."""
    from ..obs.api import alert_load_satellite_rows, alert_sensor_of
    from ..plan.api import load_satellite_names

    if not satellite:
        return ""
    try:
        rows, _problems = alert_load_satellite_rows(client, list(config.satellite_catalogs or []))
        return alert_sensor_of(satellite, rows, load_satellite_names(client, list(config.satellite_aliases or []))[0]).kind or ""
    except EsriError:
        return ""


def of_record(o: Any, said: Mapping[str, Any]) -> dict[str, Any]:
    """A record's picture for KnowledgeDesk.figure_add; `said`: imageTime, satellite and level of its image, sensorType and place."""
    return {"name": f"{o.object_name or '記録'}.png", "obs": o.id, "image": o.image_id, "imageTime": said.get("imageTime") or o.image_time,
            "satellite": o.satellite or said.get("satellite") or "", "sensorType": said.get("sensorType") or "", "place": said.get("place") or "",
            "kind": o.kind, "level": classification.highest_value([o.level, said.get("level") or ""])}


__all__ = ["of_record", "place_of", "sensor_of", "span_of"]
