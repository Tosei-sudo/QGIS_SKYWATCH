"""撮像計画's keys of the settings file (core/setting.py): satellites, their modes, outages, 雲量, 地上局 and 見通し."""
from __future__ import annotations

from typing import Any, Optional

from ..setting import setting
from ..sources import EsriSource
from .kinds import DEFAULT_KINDS, SatelliteKinds, satellite_kinds_of
from .modes import SensorCatalogConfig, satellite_modes_of, sensor_catalog_of
from .names import AliasTableConfig, alias_tables_of
from .outages import satellite_outages_of
from .satellites import SatelliteCatalogConfig, satellite_catalog_of
from .sight_data import SightSettings, sight_settings_of
from .stations import StationSettings, station_settings_of
from .weather import DEFAULT_CLOUD_FORECAST, CloudForecastConfig, cloud_forecast_of


class PlanKeys:
    #: `satelliteCatalogs`: the Esri tables the satellites (and their orbits) are read from (core/plan/satellites.py).
    satellite_catalogs: list[SatelliteCatalogConfig] = setting("satelliteCatalogs", satellite_catalog_of, make=list, listed=True)
    #: `satelliteKinds`: 衛星の種別 (光学・SAR・IR by default; core/plan/kinds.py), in the order listed.
    satellite_kinds: SatelliteKinds = setting("satelliteKinds", satellite_kinds_of, DEFAULT_KINDS)
    #: `sensorCatalogs`: the Esri tables of the sensors' modes (core/plan/modes.py).
    sensor_catalogs: list[SensorCatalogConfig] = setting("sensorCatalogs", sensor_catalog_of, make=list, listed=True)
    #: `satelliteAliases`: Esri tables of satellites' other names (the image catalog's 「WV03」 for 「WorldView-3」).
    satellite_aliases: list[AliasTableConfig] = setting("satelliteAliases", alias_tables_of, make=list)
    #: `satelliteModes`: the Esri table of which modes a satellite has (衛星とモードの紐付け, core/plan/modes.py); None for none.
    satellite_modes: Optional[EsriSource] = setting("satelliteModes", satellite_modes_of)
    #: `satelliteOutages`: the Esri table of satellite outages (衛星の障害情報, core/plan/outages.py); None for none.
    satellite_outages: Optional[EsriSource] = setting("satelliteOutages", satellite_outages_of)
    #: `cloudForecast`: the forecast service of 雲量 (core/plan/weather.py); None hides the choice.
    cloud_forecast: Optional[CloudForecastConfig] = setting("cloudForecast", cloud_forecast_of, DEFAULT_CLOUD_FORECAST)
    #: `groundStations`: 地上局・紐付け・処理の工程の表 (core/plan/stations.py); None: no 登録見込み.
    ground_stations: Optional[StationSettings] = setting("groundStations", station_settings_of)


class SightKeys:
    #: `sight`: 見通し's targets and radius (core/plan/sight_data.py), with the ledger's tables (`buildings`: footprints, 3D, links
    #: and openings); None: typed in only.
    sight: Optional[SightSettings] = setting("sight", sight_settings_of)


def hand_kinds_on(config: Any) -> None:
    """衛星の種別: the catalogs read their satellites' (and modes') kinds by the file's own."""
    for c in config.satellite_catalogs:
        c.kinds = config.satellite_kinds
    for c in config.sensor_catalogs:
        c.kinds = config.satellite_kinds
        for m in c.modes:
            m.set_kind(config.satellite_kinds, c.sar_pattern)


def mode_link_problems(config: Any) -> list[str]:
    """`satelliteModes` without the attributes of the IDs it names satellites and modes by: every link would be left out."""
    if config.satellite_modes is None:
        return []
    out = []
    if config.satellite_catalogs and not any(c.fields.get("satId") for c in config.satellite_catalogs):
        out.append("satelliteModes には satelliteCatalogs の fields.satId（衛星 ID の属性）が必要")
    if not any(c.fields.get("modeId") for c in config.sensor_catalogs):
        out.append("satelliteModes には sensorCatalogs の fields.modeId（モード ID の属性）が必要")
    return out
