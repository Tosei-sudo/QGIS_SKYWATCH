"""
The satellites the 3 段目's parts offer (撮像依頼（簡易）'s tree, 衛星の障害情報's choices, the
sensors of a 通報): 撮像計画's satellite catalog (the first of `satelliteCatalogs`) with the
sensors' modes (`satelliteModes`' links too), and the satellites' other names (`satelliteAliases`), read as 撮像計画's dock and
MIKAGE read them (core/plan), kept a while between the page's requests (Ask.kept).
"""
from __future__ import annotations

import json
import time
from typing import Any

from ..plan.api import NO_NAMES, load_satellite_names, load_satellites, load_with_modes
from .common import Ask

#: How long what was read is kept (s): the form and its save ask once.
KEEP_S = 300


def _kept(ask: Ask, key: str, stamp: str, read) -> Any:
    old = ask.kept.get(key)
    if old is not None and old[0] == stamp and time.monotonic() - old[1] < KEEP_S:
        return old[2]
    value = read()
    ask.kept[key] = (stamp, time.monotonic(), value)
    return value


def satellites(ask: Ask) -> list:
    """撮像計画's satellites (with their modes), without those over the 表示の上限; [] without a satellite catalog."""
    config = ask.config()
    catalogs = list(getattr(config, "satellite_catalogs", None) or [])
    if not catalogs:
        return []
    sensors = list(getattr(config, "sensor_catalogs", None) or [])
    links = getattr(config, "satellite_modes", None)
    stamp = json.dumps([catalogs[0].url, [(s.label, getattr(s, "url", "")) for s in sensors], getattr(links, "url", "")], default=str)

    def read() -> list:
        client = ask.client()
        sats, _problems = load_satellites(client, catalogs[0])
        return load_with_modes(client, sats, sensors, links)[0]

    found = _kept(ask, "sats:satellites", stamp, read)
    return found if ask.cap is None else [s for s in found if ask.shows("TBL_SATELLITE", s.level)]


def satellite_names(ask: Ask, client: Any = None) -> Any:
    """The satellites' other names (NO_NAMES without the tables, or when they cannot be read)."""
    config = ask.config()
    tables = list(getattr(config, "satellite_aliases", None) or [])
    if not tables:
        return NO_NAMES
    stamp = json.dumps([getattr(t, "url", "") for t in tables], default=str)

    def read() -> Any:
        try:
            names, _problems = load_satellite_names(client or ask.client(), tables)
        except Exception:  # noqa: BLE001 (names only make matches better, as MIKAGE's context)
            return NO_NAMES
        return names

    return _kept(ask, "sats:names", stamp, read)


__all__ = ["satellite_names", "satellites"]
