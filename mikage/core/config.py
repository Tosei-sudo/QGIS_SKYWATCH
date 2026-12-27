"""
The settings file: the viewer's `config.json`, read as it is. Only the keys
this plugin uses are read; others are left alone, so the viewer's file can
be shared. Comments (`//`, `/* */`) and trailing commas are allowed (JSONC).

As in the viewer (config.ts `parseConfig`), a missing or invalid entry falls
back to its default and the reason goes to `problems`, so the plugin always
starts.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional

from . import errors
from .ai.model_config import AiModelConfig, ai_model_of
from .ai.transfer import DetectionOutput, detection_output_of
from .ai_results import AiResultSource, ai_continuation_of, ai_result_source_of
from .analysis_tables import AnalysisTable, analysis_tables_of
from .area_rule import rule_problems
from .auth import ArcgisPortalConfig, arcgis_portal_of
from .sign_in import SignInRule, sign_in_rules_of
from .audit import DEFAULT_AUDIT, AuditSettings, audit_log_of
from .feature_use import DEFAULT_FEATURE_USE, FeatureUseSettings, feature_use_of
from .training.api import DEFAULT_TRAINING, TrainingSettings, training_settings_of, unused_services
from .edit_stamp import DEFAULT_EDIT_TRACKING, EditTracking, edit_tracking_of
from .basemaps import DEFAULT_BASE_MAPS, BaseMapConfig, base_maps_of, default_base_map_of
from .catalog import CatalogConfig, catalog_of, level_word_problems
from .catalog.paths import PathMapping, PathRewrite, path_mappings_of
from .classification import NONE as NO_CLASSIFICATION, Classification, classification_of
from .enhance.rules import ImageRule, image_rules_of
from .geocode import GeocoderConfig, geocoder_of
from .layer_templates import LayerTemplate, templates_of
from .overviews import DEFAULT_OVERVIEWS, OverviewOptions, overviews_of
from .raster_speed import DEFAULT_RASTER_SPEED, RasterSpeedOptions, raster_speed_of
from .local_copy import DEFAULT_LOCAL_COPY, LocalCopyOptions, local_copy_of
from .complex_images import DEFAULT_MODE as DEFAULT_COMPLEX_MODE, complex_images_of
from .obs.alerts import AlertSettings, alert_settings_of, level_key_problems, sensor_problems
from .sources import EsriSource
from .obs.assignments import assignment_source_of
from .obs.api import check_first_confidences
from .obs.glossary import glossary_source_of
from .image_done import done_source_of
from .image_reviews import ReviewSource, review_source_of
from .geo_fix import DemSettings, dem_settings_of, fix_source_of
from .image_joins import join_source_of
from .image_join_rules import rule_source_of
from .obs.handover import HandoverSettings, handover_settings_of
from .obs.model import (
    ObservationMap, ObservationStoreConfig, ObservationVocabulary, observation_map_of, observation_store_of, vocabulary_of,
)
from .plan.names import AliasTableConfig, alias_tables_of
from .plan.outages import satellite_outages_of
from .plan.api import DEFAULT_KINDS, SatelliteKinds, satellite_kinds_of, SightSettings, sight_settings_of, station_settings_of, StationSettings
from .plan.modes import satellite_modes_of, SensorCatalogConfig, sensor_catalog_of
from .plan.satellites import SatelliteCatalogConfig, satellite_catalog_of
from .plan.weather import DEFAULT_CLOUD_FORECAST, CloudForecastConfig, cloud_forecast_of
from .request.store import RequestStoreConfig, request_store_of
from .request.systems import ExportSystem, export_systems_of
from .obs.export import ExportSettings, export_settings_of
from .gp import GpServiceConfig, gp_service_of
from .sar_sim_remote import ServerSettings as SarSimService, server_settings_of as sar_sim_service_of
from .daily_service import DailyService, daily_service_of
from .spatial_etl_jobs import EtlSettings, etl_settings_of
from .moving import FeedConfig, moving_feeds_of
from .events import EventSettings, events_settings_of
from .reference_info import ReferenceSettings, reference_settings_of
from .interests import InterestSettings, interests_settings_of
from .named_areas import NamedAreaSettings, named_area_settings_of, settings_for as named_areas_for
from .buildings import BuildingSettings, building_settings_of
from .organizations import OrgSettings, org_settings_of
from .config_item import ConfigItem, config_item_of, config_item_problems
from .notice_table import NoticeSettings, mail_level_problems, notices_settings_of
from .roles import RoleGroups, role_group_problems, role_groups_of
from .users import users_settings_of
from .dashboard_comments import comments_settings_of
from .dashboard_editing import editing_settings_of
from .dashboard_metrics import metrics_settings_of
from .dashboard_revisions import revisions_settings_of
from .dashboards import dashboards_settings_of
from .startup_layers import StartupLayer, startup_layers_of
from .tickets.tables import TicketSettings, tickets_settings_of
from .time_zone import TimeZoneRule, time_zones_of
from .preload import ITEMS as PRELOAD_ITEMS, preload_of
from .shape_receiver import DEFAULT_RECEIVER, ReceiverSettings, receiver_settings_of
from .text_assist import TextAssistSettings, text_assist_settings_of
from .analysis_cache import DEFAULT_MINUTES as ANALYSIS_CACHE_MINUTES
from .external_apps import ExternalApp, external_apps_of
from .browser import DEFAULT as DEFAULT_BROWSER, browser_of
from .util import is_number

#: 統合データ分析's port on 127.0.0.1 (`analysisPort`): one for everybody, so that its address and a dashboard's link open on any PC
#: (shapeReceiver's is the one before).
ANALYSIS_PORT = 47632


@dataclass
class PluginConfig:
    #: `imageCatalogs` shown in production (`mode` production or both; every one of a practice's settings file
    #: while practising, core/training/masters.with_practice_catalogs).
    image_catalogs: list[CatalogConfig] = field(default_factory=list)
    #: `imageCatalogs` shown while practising only (`mode: "training"`): not in production, but to 判読練習の指導者 in
    #: the image catalog (their exercises' images; core/roles.PRACTICE_CATALOGS).
    practice_catalogs: list[CatalogConfig] = field(default_factory=list)
    #: Minutes between checks for new images.
    #: `pathMappings`: prefixes and what they stand for, and rewrites (`pattern` / `to`) tried first.
    path_mappings: list[PathMapping | PathRewrite] = field(default_factory=list)
    #: `overviews`: an image opened from the catalog without overviews gets an external .ovr built in the background.
    overviews: OverviewOptions = DEFAULT_OVERVIEWS
    #: `rasterSpeed`: GDAL's threads and block cache in this QGIS, QGIS's slower options put right once (core/raster_speed.py).
    raster_speed: RasterSpeedOptions = DEFAULT_RASTER_SPEED
    #: `localCopy`: large images on network folders copied to this PC in the background and read there (core/local_copy.py).
    local_copy: LocalCopyOptions = DEFAULT_LOCAL_COPY
    #: `complexImages`: complex SAR images (SICD's I/Q bands, complex pixels) shown as "dB" or "amplitude"; None as QGIS opens them.
    complex_images: Optional[str] = DEFAULT_COMPLEX_MODE
    #: `externalApps`: programs an image's file is handed to (its first argument; core/external_apps.py), in order.
    external_apps: list[ExternalApp] = field(default_factory=list)
    satellite_catalogs: list[SatelliteCatalogConfig] = field(default_factory=list)
    #: `satelliteKinds`: 衛星の種別 (光学・SAR・IR by default; core/plan/kinds.py), in the order listed.
    satellite_kinds: SatelliteKinds = DEFAULT_KINDS
    sensor_catalogs: list[SensorCatalogConfig] = field(default_factory=list)
    #: `satelliteAliases`: Esri tables of satellites' other names (the image catalog's 「WV03」 for 「WorldView-3」).
    satellite_aliases: list[AliasTableConfig] = field(default_factory=list)
    #: `satelliteModes`: the Esri table of which modes a satellite has (衛星とモードの紐付け, core/plan/modes.py); None for none.
    satellite_modes: Optional[EsriSource] = None
    #: `satelliteOutages`: the Esri table of satellite outages (衛星の障害情報, core/plan/outages.py); None for none.
    satellite_outages: Optional[EsriSource] = None
    #: None hides the choice.
    cloud_forecast: Optional[CloudForecastConfig] = DEFAULT_CLOUD_FORECAST
    #: `groundStations`: 地上局・紐付け・処理の工程の表 (core/plan/stations.py); None: no 登録見込み.
    ground_stations: Optional[StationSettings] = None
    observation_stores: list[ObservationStoreConfig] = field(default_factory=list)
    #: `localObservations`: whether the local GeoPackage is offered as a store of records (false: only `observationStores`).
    local_observations: bool = True
    #: `preload`: what is read from Esri in the background right after QGIS has started (core/preload.ITEMS; all by default).
    preload: tuple = tuple(PRELOAD_ITEMS)
    observation_vocabulary: ObservationVocabulary = field(default_factory=ObservationVocabulary)
    #: `observationMap`: how the records are drawn on the map (the labels' size).
    observation_map: ObservationMap = field(default_factory=ObservationMap)
    #: `glossary`: the Esri table of the words the 備考 should use (備考の単語集, core/obs/glossary.py); None for none.
    glossary: Optional[EsriSource] = None
    #: `dem`: the heights クイック幾何補正 corrects the terrain with (an ArcGIS image service or a file, core/geo_fix.py); None for none.
    dem: Optional[DemSettings] = None
    #: `imageCorrections`: the Esri table the images' クイック幾何補正 are shared in; None: kept on this PC.
    image_corrections: Optional[EsriSource] = None
    #: `imageJoins`: the Esri table the 結合画像 (scenes joined by hand into one image) are shared in; None: kept on this PC.
    image_joins: Optional[EsriSource] = None
    #: `imageJoinRules`: the Esri table of the 結合ルール the teams pick (scenes of one take joined as they open); None: none.
    image_join_rules: Optional[EsriSource] = None
    #: `textAssist`: the small generative model of 文章の手伝い (備考を整える・申し送りの下書き, core/text_assist.py); None hides it.
    text_assist: Optional[TextAssistSettings] = None
    arcgis_portals: list[ArcgisPortalConfig] = field(default_factory=list)
    #: `signIn`: how the servers are signed in to, by domain (統合 Windows 認証・SAML・なし, core/sign_in.py).
    sign_in: list[SignInRule] = field(default_factory=list)
    #: `layers`: added to an empty project when QGIS starts (the first entry at the bottom).
    startup_layers: list[StartupLayer] = field(default_factory=list)
    #: The background maps to switch between (the viewer's list when the file has none).
    base_maps: list[BaseMapConfig] = field(default_factory=lambda: list(DEFAULT_BASE_MAPS))
    #: The one shown at start ("" for none).
    default_base_map: str = ""
    #: The jump field's place search; none (the default) looks nothing up.
    geocoders: list[GeocoderConfig] = field(default_factory=list)
    #: The organisation's templates for a new scratch layer (after the built-in ones).
    layer_templates: list[LayerTemplate] = field(default_factory=list)
    #: The correction, bands and no data an image gets by its file name.
    image_rules: list[ImageRule] = field(default_factory=list)
    #: The moving-object feeds (AIS, ADS-B) offered in 「移動体（AIS・ADS-B）」.
    moving_feeds: list[FeedConfig] = field(default_factory=list)
    gp_services: list[GpServiceConfig] = field(default_factory=list)
    #: `sarSimService`: the web tool SAR シミュレーション may compute its tiles with (core/sar_sim_remote.py); None: this PC only.
    sar_sim_service: Optional[SarSimService] = None
    #: `spatialEtl`: 統合データ分析's 空間 ETL (ArcGIS Pro's python.exe, SDE connections, folders; core/spatial_etl_jobs.py); None: off.
    spatial_etl: Optional[EtlSettings] = None
    #: The AI models offered in 「物体検出（AI）」 and 「クリック抽出（AI）」.
    ai_models: list[AiModelConfig] = field(default_factory=list)
    detection_outputs: list[DetectionOutput] = field(default_factory=list)
    #: External AI results shown for the image opened from the catalog (「外部 AI 結果」).
    ai_result_sources: list[AiResultSource] = field(default_factory=list)
    #: How AI results are matched with the things of the images before and after (継続): `aiContinuation`'s keys
    #: as written (ai_results.rules_for; a source's own `continuation` wins).
    ai_continuation: dict = field(default_factory=dict)
    #: The zone each source's dates are really in, when the service says otherwise:
    #: the `timeZone` of a source entry (its URLs and the layers under them), then `timeZones` rules.
    time_zones: list[TimeZoneRule] = field(default_factory=list)
    #: The imaging request ledgers (撮像依頼) and their history tables.
    request_stores: list[RequestStoreConfig] = field(default_factory=list)
    #: The satellite systems the day's requests are written for (in the order they are tried).
    request_exports: list[ExportSystem] = field(default_factory=list)
    #: `dailyService`: the web tool 「日次の計算」 撮像計画ファイル出力 computes on (core/daily_service.py, its calls core/request/day_remote.py); None: this PC only.
    daily_service: Optional[DailyService] = None
    #: `editTracking`: the fields every Esri layer written gets (when and who added / updated), and where the user name comes from.
    edit_tracking: EditTracking = DEFAULT_EDIT_TRACKING
    #: `auditLog`: the audit log of operations (監査ログ) and the folder it is sent to.
    audit_log: AuditSettings = DEFAULT_AUDIT
    #: `classification`: 機密区分の表示 (core/classification.py): the levels and which table is which; empty: nothing is marked.
    classification: Classification = NO_CLASSIFICATION
    #: `featureUse`: how often each menu entry and dock control is used (機能の使われ方), and the table it is sent to.
    feature_use: FeatureUseSettings = DEFAULT_FEATURE_USE
    #: `alertReports`: notable records as delimited text (通報); None hides it.
    alert_reports: Optional[AlertSettings] = None
    #: `observationExports`: the named formats (CSV / JSON) of 観測記録の書き出し, besides the built-in ones.
    observation_exports: Optional[ExportSettings] = None
    #: `assignments`: the Esri table of who holds which image (分担); None hides it.
    assignments: Optional[EsriSource] = None
    #: `imageReviews`: the Esri polygon layer of the images' ratings by named area and which named areas are rated (画像の評価,
    #: core/image_reviews.py; its `areas`: core/area_rule.py); None for none.
    image_reviews: Optional[ReviewSource] = None
    #: `imageDone`: the Esri table of the images each person marked 判読済み (新着画像, core/image_done.py); None: no marks.
    image_done: Optional[EsriSource] = None
    #: `handover`: how the shift handover memo (引き継ぎメモ) is written and kept.
    handover: HandoverSettings = field(default_factory=HandoverSettings)
    #: `events`: the event layer and its link table (イベント); None hides the dock's work.
    events: Optional[EventSettings] = None
    #: `referenceInfo`: the info point layer and its link table (出典つきの参考情報, core/reference_info.py); None hides the dock's work.
    reference_info: Optional[ReferenceSettings] = None
    #: `buildings`: the building ledger (TBL_BUILDING) and the tables pointing at it (3D, links, changes, openings;
    #: core/buildings.py); None: no ledger.
    buildings: Optional[BuildingSettings] = None
    #: `organizations`: the other side's organisations (組織台帳, TBL_ORGANIZATION) and their links (TBL_ORG_LINK;
    #: core/organizations.py); None: no 組織 dock nor 組織 rows.
    organizations: Optional[OrgSettings] = None
    #: `sight`: 見通し's targets and radius (core/plan/sight_data.py), with the ledger's tables (`buildings`: footprints, 3D, links
    #: and openings); None: typed in only.
    sight: Optional[SightSettings] = None
    #: `interests`: each person's own points and areas of interest (関心地域・地点), on the cards and in their dock.
    interests: Optional[InterestSettings] = None
    #: `namedAreas`: the named area layer (TBL_NAMED_AREA) as the organisation's areas of interest (共有の関心地域,
    #: core/named_areas.py), its categories (TBL_AREA_CATEGORY) and countries; without it alertReports' layer.
    named_areas: Optional[NamedAreaSettings] = None
    #: `roleGroups`: the portal group of each role (担当), which the menus and buttons shown follow (core/roles.py).
    role_groups: Optional[RoleGroups] = None
    #: `configItem`: the portal item the settings file itself is kept in and handed out from (core/config_item.py).
    config_item: Optional[ConfigItem] = None
    #: `users`: the people's table (core/users.py): each person's 主たるチーム and 記録者名 (one row a person);
    #: None: kept on this PC only.
    users: Optional[EsriSource] = None
    #: `offlineWork`: working on through a server outage (cache of reads, changes kept to send later).
    offline_work: OfflineSettings = field(default_factory=lambda: OfflineSettings())
    #: `columnDrag`: whether a list's columns may be dragged by their header (false: only from the header's menu).
    column_drag: bool = True
    #: `browser`: the browser MIKAGE opens web pages in (core/browser.py): `default` (Windows' default browser), `chrome`
    #: or a browser program's path; the person's 「ブラウザ」 (担当と個人設定) over it.
    browser: str = DEFAULT_BROWSER
    #: `shapeReceiver`: shapes taken from AutoMap, links and programs on this computer (127.0.0.1) and shown on the map.
    shape_receiver: ReceiverSettings = DEFAULT_RECEIVER
    #: `training`: 練習モード (false hides it; `config`: the organisation's own practice settings file).
    training: TrainingSettings = DEFAULT_TRAINING
    #: `analysisCacheMinutes`: how long 「データ分析」 answers the same Esri query from memory (core/analysis_cache.py; 0: never).
    analysis_cache_minutes: float = ANALYSIS_CACHE_MINUTES
    #: `dashboards`: the table of 統合データ分析's dashboards (TBL_DASHBOARD, core/dashboards.py); None: no dashboards.
    dashboards: Optional[EsriSource] = None
    #: `dashboardComments`, `dashboardRevisions`: the dashboards' コメント and 変更履歴 (core/dashboard_comments.py,
    #: core/dashboard_revisions.py); None: the page has no button for it.
    dashboard_comments: Optional[EsriSource] = None
    dashboard_revisions: Optional[EsriSource] = None
    #: `dashboardEditing`: who is editing the dashboards now (core/dashboard_editing.py); None: the page does not tell.
    dashboard_editing: Optional[EsriSource] = None
    #: `tickets`: チケット管理's tables and 「不具合・要望の連絡」's project (core/tickets/tables.py); None: neither the tab nor the dock.
    tickets: Optional[TicketSettings] = None
    notices: Optional[NoticeSettings] = None
    #: `dashboardMetrics`: the dashboards' 共通の指標 (core/dashboard_metrics.py); None: each dashboard has its own only.
    dashboard_metrics: Optional[EsriSource] = None
    #: `analysisPort`: the port of 統合データ分析's server on 127.0.0.1 (the same on every PC: its address, the dashboards' links).
    analysis_port: int = ANALYSIS_PORT
    #: `analysisTables`: tables 統合データ分析 reads besides MIKAGE's (database views' services, core/analysis_tables.py).
    analysis_tables: list[AnalysisTable] = field(default_factory=list)
    #: `analysisDirect`: 統合データ分析's page reads the servers itself with tokens from MIKAGE (core/analysis_direct.py);
    #: false: every read through MIKAGE.
    analysis_direct: bool = True


@dataclass
class OfflineSettings:
    """`offlineWork`: true / false, or {enabled, cacheMB, probeSeconds}."""
    enabled: bool = True
    #: The most the cache of reads may take (MB).
    cache_mb: float = 500
    #: How often a server down is asked whether it answers again (s).
    probe_seconds: float = 30


def offline_settings_of(value: Any, problems: list[str]) -> OfflineSettings:
    if isinstance(value, bool):
        return OfflineSettings(enabled=value)
    if not isinstance(value, dict):
        problems.append("offlineWork は true / false か {enabled, cacheMB, probeSeconds} で指定")
        return OfflineSettings()
    out = OfflineSettings()
    enabled = value.get("enabled", True)
    if isinstance(enabled, bool):
        out.enabled = enabled
    else:
        problems.append("offlineWork.enabled は true か false で指定")
    for key, attr, low in (("cacheMB", "cache_mb", 0), ("probeSeconds", "probe_seconds", 5)):
        v = value.get(key)
        if v is None:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= low:
            setattr(out, attr, float(v))
        else:
            problems.append(f"offlineWork.{key} は {low} 以上の数で指定")
    return out


class JsoncError(ValueError):
    """The text is not JSON (with comments)."""


def strip_jsonc(text: str) -> str:
    """JSON of a JSONC text: comments and trailing commas removed (strings untouched)."""
    out: list[str] = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
            i += 1
            continue
        if c == '"':
            in_string = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise JsoncError("閉じていないコメント")
            # Keep line numbers for error messages.
            out.append("\n" * text.count("\n", i, end))
            i = end + 2
        else:
            out.append(c)
            i += 1
    # Trailing commas: a comma followed (after blanks) by } or ], outside strings.
    s = "".join(out)
    result: list[str] = []
    in_string = False
    i = 0
    while i < len(s):
        c = s[i]
        if in_string:
            result.append(c)
            if c == "\\" and i + 1 < len(s):
                result.append(s[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
        elif c == '"':
            in_string = True
            result.append(c)
        elif c == ",":
            j = i + 1
            while j < len(s) and s[j] in " \t\r\n":
                j += 1
            if j < len(s) and s[j] in "}]":
                i += 1
                continue
            result.append(c)
        else:
            result.append(c)
        i += 1
    return "".join(result)


def load_jsonc(text: str) -> Any:
    """The value of a JSON (or JSONC) text; raises JsoncError with the place when it cannot be read."""
    if text.startswith("﻿"):
        text = text[1:]
    try:
        return json.loads(strip_jsonc(text))
    except json.JSONDecodeError as error:
        raise JsoncError(f"JSON として読み込み不可（{error.lineno} 行 {error.colno} 列: {error.msg}）") from error


def _flag(key: str, default: bool) -> Callable[[Any, list[str]], bool]:
    """A true / false key (its default when it is neither)."""
    def read(value: Any, problems: list[str]) -> bool:
        if isinstance(value, bool):
            return value
        problems.append(f"{key} は true か false で指定")
        return default
    return read


def _analysis_cache_minutes(minutes: Any, problems: list[str]) -> float:
    if is_number(minutes) and 0 <= minutes <= 24 * 60:
        return minutes
    problems.append("analysisCacheMinutes はデータ分析の読み込みを覚えておく分数（0〜1440、0 で覚えない）で指定")
    return ANALYSIS_CACHE_MINUTES


def _analysis_port(port: Any, problems: list[str]) -> int:
    if isinstance(port, int) and not isinstance(port, bool) and 1024 <= port <= 65535:
        return port
    problems.append(f"analysisPort は統合データ分析のポート（1024〜65535 の整数。既定 {ANALYSIS_PORT}）で指定")
    return ANALYSIS_PORT


def _listed(key: str, value: Any, read, problems: list[str]) -> list:
    """The items of a list key, each read on its own (those that cannot be left out, and why)."""
    if not isinstance(value, list):
        problems.append(f"{key} は配列で指定")
        return []
    return [c for c in (read(v, problems, i) for i, v in enumerate(value)) if c is not None]


def _arcgis_portals(value: Any, problems: list[str]) -> list[ArcgisPortalConfig]:
    seen: set[str] = set()
    portals = []
    for p in _listed("arcgisPortals", value, arcgis_portal_of, problems):
        if p.url in seen:
            problems.append(f"arcgisPortals の url「{p.url}」が重複")
            continue
        seen.add(p.url)
        portals.append(p)
    return portals


@dataclass(frozen=True)
class Section:
    """
    A key of the settings file (設定セクション, docs/architecture.md): the PluginConfig attribute it
    fills and how its value is read (`read(value, problems)`; a `listed` key's items one by one,
    `read(item, problems, index)`, those it cannot read left out; `whole`: from the whole file;
    `after`: also given the settings read before it).
    """
    key: str
    attr: str
    read: Callable
    listed: bool = False
    whole: bool = False
    after: bool = False


#: The keys this plugin reads, in the order they are read (the order of the problems told).
#: A new key: its PluginConfig attribute above and its line here (the config builder's page too).
SECTIONS = (
    Section("imageCatalogs", "image_catalogs", catalog_of, listed=True),
    Section("layers", "startup_layers", startup_layers_of),
    Section("pathMappings", "path_mappings", path_mappings_of),
    Section("overviews", "overviews", overviews_of),
    Section("rasterSpeed", "raster_speed", raster_speed_of),
    Section("localCopy", "local_copy", local_copy_of),
    Section("complexImages", "complex_images", complex_images_of),
    Section("externalApps", "external_apps", external_apps_of),
    Section("satelliteKinds", "satellite_kinds", satellite_kinds_of),
    Section("satelliteCatalogs", "satellite_catalogs", satellite_catalog_of, listed=True),
    Section("sensorCatalogs", "sensor_catalogs", sensor_catalog_of, listed=True),
    Section("satelliteAliases", "satellite_aliases", alias_tables_of),
    Section("satelliteModes", "satellite_modes", satellite_modes_of),
    Section("satelliteOutages", "satellite_outages", satellite_outages_of),
    Section("cloudForecast", "cloud_forecast", cloud_forecast_of),
    Section("groundStations", "ground_stations", station_settings_of),
    Section("observationStores", "observation_stores", observation_store_of, listed=True),
    Section("localObservations", "local_observations", _flag("localObservations", True)),
    Section("offlineWork", "offline_work", offline_settings_of),
    Section("columnDrag", "column_drag", _flag("columnDrag", True)),
    Section("browser", "browser", browser_of),
    Section("analysisCacheMinutes", "analysis_cache_minutes", _analysis_cache_minutes),
    Section("analysisPort", "analysis_port", _analysis_port),
    Section("analysisDirect", "analysis_direct", _flag("analysisDirect", True)),
    Section("dashboards", "dashboards", dashboards_settings_of),
    Section("dashboardComments", "dashboard_comments", comments_settings_of),
    Section("dashboardRevisions", "dashboard_revisions", revisions_settings_of),
    Section("dashboardMetrics", "dashboard_metrics", metrics_settings_of),
    Section("dashboardEditing", "dashboard_editing", editing_settings_of),
    Section("tickets", "tickets", tickets_settings_of),
    Section("notices", "notices", notices_settings_of),
    Section("analysisTables", "analysis_tables", analysis_tables_of),
    Section("preload", "preload", preload_of),
    Section("shapeReceiver", "shape_receiver", receiver_settings_of),
    Section("observationVocabulary", "observation_vocabulary", vocabulary_of),
    Section("observationMap", "observation_map", observation_map_of),
    Section("glossary", "glossary", glossary_source_of),
    Section("dem", "dem", dem_settings_of),
    Section("imageCorrections", "image_corrections", fix_source_of),
    Section("imageJoins", "image_joins", join_source_of),
    Section("imageJoinRules", "image_join_rules", rule_source_of),
    Section("textAssist", "text_assist", text_assist_settings_of),
    Section("arcgisPortals", "arcgis_portals", _arcgis_portals),
    Section("signIn", "sign_in", sign_in_rules_of),
    Section("baseMaps", "base_maps", base_maps_of),
    Section("defaultBaseMap", "default_base_map", lambda v, problems, config: default_base_map_of(v, config.base_maps, problems),
            after=True),
    Section("geocoders", "geocoders", geocoder_of, listed=True),
    Section("layerTemplates", "layer_templates", templates_of),
    Section("imageRules", "image_rules", image_rules_of),
    Section("movingFeeds", "moving_feeds", moving_feeds_of),
    Section("gpServices", "gp_services", gp_service_of, listed=True),
    Section("sarSimService", "sar_sim_service", sar_sim_service_of),
    Section("spatialEtl", "spatial_etl", etl_settings_of),
    Section("aiModels", "ai_models", ai_model_of, listed=True),
    Section("detectionOutputs", "detection_outputs", detection_output_of, listed=True),
    Section("aiResultSources", "ai_result_sources", ai_result_source_of, listed=True),
    Section("aiContinuation", "ai_continuation", ai_continuation_of),
    Section("timeZones", "time_zones", time_zones_of, whole=True),
    Section("requestStores", "request_stores", request_store_of, listed=True),
    Section("requestExports", "request_exports", export_systems_of),
    Section("dailyService", "daily_service", daily_service_of),
    Section("editTracking", "edit_tracking", edit_tracking_of),
    Section("auditLog", "audit_log", audit_log_of),
    Section("classification", "classification", classification_of),
    Section("featureUse", "feature_use", feature_use_of),
    Section("alertReports", "alert_reports", alert_settings_of),
    Section("observationExports", "observation_exports", export_settings_of),
    Section("assignments", "assignments", assignment_source_of),
    Section("imageReviews", "image_reviews", review_source_of),
    Section("imageDone", "image_done", done_source_of),
    Section("handover", "handover", handover_settings_of),
    Section("events", "events", events_settings_of),
    Section("referenceInfo", "reference_info", reference_settings_of),
    Section("buildings", "buildings", building_settings_of),
    Section("organizations", "organizations", org_settings_of),
    Section("sight", "sight", sight_settings_of),
    Section("interests", "interests", interests_settings_of),
    Section("namedAreas", "named_areas", named_area_settings_of),
    Section("roleGroups", "role_groups", role_groups_of),
    Section("configItem", "config_item", config_item_of),
    Section("users", "users", users_settings_of),
    Section("training", "training", training_settings_of),
)
#: The keys this plugin reads.
KEYS = tuple(s.key for s in SECTIONS)
#: PluginConfig's attributes made from another's (not filled by a key of their own): imageCatalogs' practice-only ones.
DERIVED = ("practice_catalogs",)


def parse_config(value: Any) -> tuple[PluginConfig, list[str]]:
    """The settings of a parsed file, and what was wrong in it."""
    problems: list[str] = []
    config = PluginConfig()
    if not isinstance(value, dict):
        return config, ["設定はオブジェクトで指定"]
    for s in SECTIONS:
        if s.whole:
            setattr(config, s.attr, s.read(value, problems))
        elif s.key not in value:
            continue
        elif s.listed:
            setattr(config, s.attr, _listed(s.key, value[s.key], s.read, problems))
        elif s.after:
            setattr(config, s.attr, s.read(value[s.key], problems, config))
        else:
            setattr(config, s.attr, s.read(value[s.key], problems))
    # 衛星の種別: the catalogs read their satellites' (and modes') kinds by the file's own.
    for c in config.satellite_catalogs:
        c.kinds = config.satellite_kinds
    for c in config.sensor_catalogs:
        c.kinds = config.satellite_kinds
        for m in c.modes:
            m.set_kind(config.satellite_kinds, c.sar_pattern)
    problems.extend(kind_problems(config))
    # 衛星とモードの紐付け: by the IDs of the two tables, read by their own `fields`.
    problems.extend(mode_link_problems(config))
    problems.extend(review_problems(config))
    # 確度の初期値: of the levels and the kinds of sensors there are.
    problems.extend(check_first_confidences(config.observation_vocabulary, config.observation_stores, config.satellite_kinds))
    # 画像の評価に出す地域の基準: of named areas there are, by 種類 that can be chosen.
    if config.image_reviews is not None:
        problems.extend(rule_problems(config.image_reviews.areas, named_areas_for(config), "imageReviews.areas"))
    # 機密区分: the catalogs' own words for the levels, by the levels' names.
    problems.extend(level_word_problems(config.image_catalogs, config.classification))
    # 通知のメール: the highest level whose 題名 is written in one.
    problems.extend(mail_level_problems(config.notices, config.classification))
    # 建物台帳: 見通し reads the ledger's tables (its own keys for what the ledger leaves out).
    config.sight = sight_with_buildings(config.sight, config.buildings)
    # 練習モードだけのカタログ: aside (tsudo 2026-11-23).
    config.practice_catalogs = [c for c in config.image_catalogs if c.mode == "training"]
    config.image_catalogs = [c for c in config.image_catalogs if c.mode != "training"]
    if config.alert_reports is not None:
        # confidence.<key>: a key some 確度 level has (the vocabulary's or a store's own).
        levels = [*config.observation_vocabulary.confidences, *(c for st in config.observation_stores for c in st.confidences or [])]
        problems.extend(level_key_problems(config.alert_reports, levels))
        # sensorKind・satellite.<key>: read from the satellite catalogs (core/obs/alert_sensors.py).
        problems.extend(sensor_problems(config.alert_reports, config.satellite_catalogs))
    # 担当のグループ: on a portal the file signs in to.
    problems.extend(role_group_problems(config.role_groups, config.sign_in))
    # 設定ファイルのポータル配布: on a portal that is known.
    problems.extend(config_item_problems(config.config_item, config.sign_in))
    if config.training.services:
        # 練習用のサービス: each one some URL of this file is under (core/training/assemble.py).
        problems.extend(unused_services(value, config.training.services))
    leftover = token_problem(value)
    if leftover:
        problems.append(leftover)
    return config, problems


def sight_with_buildings(sight: Optional[SightSettings], buildings: Optional[BuildingSettings]) -> Optional[SightSettings]:
    """`sight` with the building ledger's tables (`buildings`: footprints, 3D, links and openings); as it is without a ledger."""
    if buildings is None:
        return sight
    base = sight if sight is not None else SightSettings()
    return replace(base, footprints=buildings.ledger, buildings3d=buildings.three_d, area_links=buildings.area_links,
                   openings=buildings.openings)


def mode_link_problems(config: PluginConfig) -> list[str]:
    """`satelliteModes` without the attributes of the IDs it names satellites and modes by: every link would be left out."""
    if config.satellite_modes is None:
        return []
    out = []
    if config.satellite_catalogs and not any(c.fields.get("satId") for c in config.satellite_catalogs):
        out.append("satelliteModes には satelliteCatalogs の fields.satId（衛星 ID の属性）が必要")
    if not any(c.fields.get("modeId") for c in config.sensor_catalogs):
        out.append("satelliteModes には sensorCatalogs の fields.modeId（モード ID の属性）が必要")
    return out


def review_problems(config: PluginConfig) -> list[str]:
    """
    確認の流れ without 分担: records are 作業中 until their 担当 is 完了
    (「点検して完了」), so a store with `reviews` needs `assignments` (else they
    would stay 作業中, unreported as sure and left out of 書き出し).
    """
    if config.assignments is not None:
        return []
    return [f"observationStores[{i}].reviews は assignments（分担）といっしょに指定（記録は担当の完了で確認待ちになる）"
            for i, st in enumerate(config.observation_stores) if st.reviews is not None]


def kind_problems(config: PluginConfig) -> list[str]:
    """The kinds (`requestExports[].kind`) that are none of `satelliteKinds`."""
    names = {n.casefold() for n in config.satellite_kinds.names}
    out = []
    for i, s in enumerate(config.request_exports):
        unknown = [k for k in s.kinds if k.casefold() not in names]
        if unknown:
            out.append(f"requestExports[{i}] の kind「{'・'.join(unknown)}」は satelliteKinds にない種別")
    return out


def token_problem(value: Any) -> str:
    """
    One line for every `token` left in the file ("" when none): the plugin
    sends none of them; the servers are signed in to by `signIn`
    (core/sign_in.py) or the authentication chosen in 「設定…」.
    """
    found: list[str] = []

    def walk(v: Any, at: str, depth: int = 0) -> None:
        if depth > 8:
            return
        if isinstance(v, dict):
            for k, sub in v.items():
                here = f"{at}.{k}" if at else str(k)
                if k == "token":
                    found.append(here)
                else:
                    walk(sub, here, depth + 1)
        elif isinstance(v, list):
            for i, sub in enumerate(v):
                walk(sub, f"{at}[{i}]", depth + 1)

    walk(value, "")
    if not found:
        return ""
    more = f" ほか {len(found) - 1} 件" if len(found) > 1 else ""
    return f"token は使わない（{found[0]}{more}）。サインインは signIn で指定（サーバーのドメインごとに iwa・saml・none）"


def parse_config_text(text: str) -> tuple[PluginConfig, list[str]]:
    """The settings of a file's text; the defaults (and why) when it cannot be read."""
    try:
        value = load_jsonc(text)
    except JsoncError as error:
        return PluginConfig(), [errors.tagged(f"設定ファイルを {error}", "E702")]
    return parse_config(value)


def read_config_text(path: str) -> tuple[Optional[str], str]:
    """The text of a local settings file (UTF-8), or None and why it cannot be read."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read(), ""
    except OSError as error:
        return None, errors.tagged(f"設定ファイルは読み込み不可（{error.strerror or error}）", errors.os_code(error))
    except UnicodeDecodeError:
        return None, errors.tagged("設定ファイルの文字コードは読み込み不可（UTF-8 で保存）", "E702")


def read_config_file(path: str) -> tuple[PluginConfig, list[str]]:
    """The settings of a local file (UTF-8)."""
    text, problem = read_config_text(path)
    return parse_config_text(text) if text is not None else (PluginConfig(), [problem])
