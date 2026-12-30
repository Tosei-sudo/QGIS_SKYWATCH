"""
The settings file: the viewer's `config.json`, read as it is. Only the keys
this plugin uses are read; others are left alone, so the viewer's file can
be shared. Comments (`//`, `/* */`) and trailing commas are allowed (JSONC).

As in the viewer (config.ts `parseConfig`), a missing or invalid entry falls
back to its default and the reason goes to `problems`, so the plugin always
starts.
"""
from __future__ import annotations

from dataclasses import fields
from typing import Any, Iterator, Optional

from . import errors
from .ai.keys import AiKeys
from .ai_results import AiResultKeys
from .analysis_cache import AnalysisCacheKeys
from .analysis_direct import AnalysisPageKeys
from .analysis_tables import AnalysisTableKeys
from .area_rule import rule_problems
from .audit import AuditKeys
from .auth import PortalKeys
from .basemaps import BaseMapKeys
from .browser import BrowserKeys
from .buildings import BuildingKeys, sight_with_buildings
from .catalog.keys import CatalogKeys, level_problems, practice_aside
from .classification import ClassificationKeys
from .complex_images import ComplexImageKeys
from .config_item import ConfigItemKeys, config_item_problems
from .daily_service import DailyServiceKeys
from .dashboard_comments import DashboardCommentKeys
from .dashboard_editing import DashboardEditingKeys
from .dashboard_metrics import DashboardMetricKeys
from .dashboard_revisions import DashboardRevisionKeys
from .dashboards import DashboardKeys
from .edit_stamp import EditTrackingKeys
from .enhance.keys import EnhanceKeys
from .events import EventKeys
from .external_apps import ExternalAppKeys
from .feature_use import FeatureUseKeys
from .geo_fix import GeoFixKeys
from .geocode import GeocoderKeys
from .gp import GpKeys
from .image_done import ImageDoneKeys
from .image_join_rules import ImageJoinRuleKeys
from .image_joins import ImageJoinKeys
from .image_reviews import ImageReviewKeys
from .interests import InterestKeys
from .jsonc import JsoncError, load_jsonc  # noqa: F401 - taken from here by the tools and the tests
from .knowledge.tables import KnowledgeKeys
from .layer_templates import LayerTemplateKeys
from .local_copy import LocalCopyKeys
from .moving import MovingKeys
from .named_areas import NamedAreaKeys, settings_for as named_areas_for
from .notice_table import NoticeKeys, mail_level_problems
from .obs.api import check_first_confidences
from .obs.keys import DataChangeKeys, HandoverKeys, ObservationKeys, SharedWorkKeys, alert_problems, review_problems
from .offline import OfflineKeys
from .organizations import OrganizationKeys
from .overviews import OverviewKeys
from .plan.keys import PlanKeys, SightKeys, hand_kinds_on, mode_link_problems
from .preload import PreloadKeys
from .raster_speed import RasterSpeedKeys
from .reference_info import ReferenceKeys
from .request.keys import RequestKeys, kind_problems
from .roles import RoleKeys, role_group_problems
from .sar_sim_remote import SarSimKeys
from .setting import flag, put_together, sections_of, setting
from .shape_receiver import ReceiverKeys
from .sign_in import SignInKeys
from .spatial_etl_jobs import SpatialEtlKeys
from .startup_layers import StartupLayerKeys
from .text_assist import TextAssistKeys
from .tickets.tables import TicketKeys
from .time_zone import TimeZoneKeys
from .training.api import unused_services
from .training.keys import TrainingKeys
from .uptime.keys import UptimeKeys, uptime_problems
from .users import UserKeys


class ScreenKeys:
    """The keys of the screens alone (ui/), read by no module of core."""
    #: `columnDrag`: whether a list's columns may be dragged by their header (false: only from the header's menu).
    column_drag: bool = setting("columnDrag", flag("columnDrag", True), True)


@put_together
class PluginConfig(
    CatalogKeys, OverviewKeys, RasterSpeedKeys, LocalCopyKeys, ComplexImageKeys, ExternalAppKeys, PlanKeys, ObservationKeys,
    PreloadKeys, GeoFixKeys, ImageJoinKeys, ImageJoinRuleKeys, TextAssistKeys, PortalKeys, SignInKeys, StartupLayerKeys, BaseMapKeys,
    GeocoderKeys, LayerTemplateKeys, EnhanceKeys, MovingKeys, GpKeys, SarSimKeys, SpatialEtlKeys, AiKeys, AiResultKeys, TimeZoneKeys,
    RequestKeys, DailyServiceKeys, EditTrackingKeys, AuditKeys, ClassificationKeys, FeatureUseKeys, SharedWorkKeys, ImageReviewKeys,
    ImageDoneKeys, HandoverKeys, EventKeys, ReferenceKeys, BuildingKeys, OrganizationKeys, SightKeys, InterestKeys, NamedAreaKeys,
    RoleKeys, ConfigItemKeys, UserKeys, OfflineKeys, ScreenKeys, BrowserKeys, ReceiverKeys, TrainingKeys, AnalysisCacheKeys,
    DashboardKeys, DashboardCommentKeys, DashboardRevisionKeys, DashboardEditingKeys, TicketKeys, NoticeKeys, KnowledgeKeys, DataChangeKeys,
    DashboardMetricKeys, AnalysisPageKeys, AnalysisTableKeys, UptimeKeys,
):
    """
    The settings as read: each feature's keys (core/setting.py), at their defaults while the file does not say. The
    order of the classes is the order 「接続と表の点検」 asks the services in (core/health.targets).
    """


#: The keys in the order they are read, which is the order the problems are told in. A new key needs no place here: it
#: is read after these.
ORDER = (
    "imageCatalogs", "layers", "pathMappings", "overviews", "rasterSpeed", "localCopy", "complexImages", "externalApps",
    "satelliteKinds", "satelliteCatalogs", "sensorCatalogs", "satelliteAliases", "satelliteModes", "satelliteOutages", "cloudForecast",
    "groundStations", "observationStores", "localObservations", "offlineWork", "columnDrag", "browser", "analysisCacheMinutes",
    "analysisPort", "analysisDirect", "dashboards", "dashboardComments", "dashboardRevisions", "dashboardMetrics", "dashboardEditing",
    "tickets", "notices", "knowledge", "dataChanges", "analysisTables", "preload", "shapeReceiver", "observationVocabulary", "observationMap", "glossary",
    "dem", "imageCorrections", "imageJoins", "imageJoinRules", "textAssist", "arcgisPortals", "signIn", "baseMaps", "defaultBaseMap",
    "geocoders", "layerTemplates", "imageRules", "movingFeeds", "gpServices", "sarSimService", "spatialEtl", "aiModels",
    "detectionOutputs", "aiResultSources", "aiContinuation", "timeZones", "requestStores", "requestExports", "dailyService",
    "editTracking", "auditLog", "classification", "featureUse", "alertReports", "observationExports", "assignments", "imageReviews",
    "imageDone", "handover", "events", "referenceInfo", "buildings", "organizations", "sight", "interests", "namedAreas", "roleGroups",
    "configItem", "users", "training",
)
#: The keys this plugin reads, and how.
SECTIONS = tuple(sorted(sections_of(PluginConfig), key=lambda s: ORDER.index(s.key) if s.key in ORDER else len(ORDER)))
KEYS = tuple(s.key for s in SECTIONS)
#: PluginConfig's attributes made from another's (not filled by a key of their own): imageCatalogs' practice-only ones.
DERIVED = tuple(f.name for f in fields(PluginConfig) if "section" not in f.metadata)


def parse_config(value: Any) -> tuple[PluginConfig, list[str]]:
    """The settings of a parsed file, and what was wrong in it."""
    problems: list[str] = []
    config = PluginConfig()
    if not isinstance(value, dict):
        return config, ["設定はオブジェクトで指定"]
    for section in SECTIONS:
        section.read_into(config, value, problems)
    problems.extend(_looked_over(config, value))
    return config, problems


def _looked_over(config: PluginConfig, file: dict) -> Iterator[str]:
    """What only several keys together tell (and what one key's settings take from another's), in the order it is told."""
    hand_kinds_on(config)
    yield from kind_problems(config)
    # 衛星とモードの紐付け: by the IDs of the two tables, read by their own `fields`.
    yield from mode_link_problems(config)
    yield from review_problems(config)
    # 確度の初期値: of the levels and the kinds of sensors there are.
    yield from check_first_confidences(config.observation_vocabulary, config.observation_stores, config.satellite_kinds)
    # 画像の評価に出す地域の基準: of named areas there are, by 種類 that can be chosen.
    if config.image_reviews is not None:
        yield from rule_problems(config.image_reviews.areas, named_areas_for(config), "imageReviews.areas")
    yield from level_problems(config)
    # 通知のメール: the highest level whose 題名 is written in one.
    yield from mail_level_problems(config.notices, config.classification)
    # 建物台帳: 見通し reads the ledger's tables (its own keys for what the ledger leaves out).
    config.sight = sight_with_buildings(config.sight, config.buildings)
    practice_aside(config)
    yield from alert_problems(config)
    # 担当のグループ: on a portal the file signs in to.
    yield from role_group_problems(config.role_groups, config.sign_in)
    # 設定ファイルのポータル配布: on a portal that is known.
    yield from config_item_problems(config.config_item, config.sign_in)
    # 稼働の確認: the limits of catalogs there are.
    yield from uptime_problems(config.uptime, config.image_catalogs)
    if config.training.services:
        # 練習用のサービス: each one some URL of this file is under (core/training/assemble.py).
        yield from unused_services(file, config.training.services)
    leftover = token_problem(file)
    if leftover:
        yield leftover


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
