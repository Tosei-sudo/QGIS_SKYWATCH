"""Reading satellite and sensor catalogs from Esri layers (the viewer's `loadSatellites` and `loadSensorModes`)."""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from ..esri import EsriClient
from .modes import (
    link_problems, mode_link_of, ModeLink, SensorCatalogConfig, SensorMode, sensor_mode_of, with_modes,
)
from .satellites import SatelliteCatalogConfig, SatelliteSpec, satellite_of


def load_satellites(client: EsriClient, catalog: SatelliteCatalogConfig, cancelled: Optional[Callable[[], bool]] = None,
                    orbitless: bool = False) -> tuple[list[SatelliteSpec], list[str]]:
    """
    The satellites of a catalog, and the records that could not be read (every page, without geometry). `orbitless`:
    those without a TLE too (satellite_of).
    """
    rows = client.query_all(catalog.url, catalog.where or "1=1", geometry=False, cancelled=cancelled)
    satellites: list[SatelliteSpec] = []
    problems: list[str] = []
    for row in rows:
        sat = satellite_of(row.get("attributes") or {}, catalog, orbitless)
        if isinstance(sat, str):
            problems.append(sat)
        else:
            satellites.append(sat)
    return satellites, problems


def load_sensor_modes(client: EsriClient, catalogs: Sequence[SensorCatalogConfig],
                      cancelled: Optional[Callable[[], bool]] = None) -> tuple[list[SensorMode], list[str]]:
    """The modes of the sensor catalogs: those written in the settings file, and those of tables."""
    modes: list[SensorMode] = []
    problems: list[str] = []
    for catalog in catalogs:
        modes.extend(catalog.modes)
        if not catalog.url:
            continue
        try:
            rows = client.query_all(catalog.url, catalog.where or "1=1", geometry=False, cancelled=cancelled)
        except Exception as error:  # noqa: BLE001 (reported, the others still read)
            problems.append(f"{catalog.label} の取得に失敗: {error}")
            continue
        for row in rows:
            mode = sensor_mode_of(row.get("attributes") or {}, catalog)
            if mode:
                modes.append(mode)
    return modes, problems


def load_mode_links(client: EsriClient, source, cancelled: Optional[Callable[[], bool]] = None) -> list[ModeLink]:
    """The links of satellites and modes (`source`: `satelliteModes`; None: none)."""
    if source is None:
        return []
    rows = client.query_all(source.url, source.where or "1=1", geometry=False, cancelled=cancelled)
    links = (mode_link_of(row.get("attributes") or {}, source.fields) for row in rows)
    return [link for link in links if link is not None]


def load_with_modes(client: EsriClient, sats: Sequence[SatelliteSpec], catalogs: Sequence[SensorCatalogConfig], source=None,
                    cancelled: Optional[Callable[[], bool]] = None) -> tuple[list[SatelliteSpec], list[str]]:
    """
    `sats` listed once per imaging mode (modes.with_modes): the modes of `catalogs` (`sensorCatalogs`) and the
    links of `source` (`satelliteModes`), read now; and what could not be read.
    """
    modes, problems = load_sensor_modes(client, catalogs, cancelled)
    links: list[ModeLink] = []
    try:
        links = load_mode_links(client, source, cancelled)
        problems += link_problems(modes, links) if modes else []
    except Exception as error:  # noqa: BLE001 (reported; the satellites have their sensors' modes, as without links)
        problems.append(f"衛星とモードの紐付けの取得に失敗: {error}")
    return with_modes(list(sats), modes, links), problems
