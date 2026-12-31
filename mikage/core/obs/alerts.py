"""
Alerts (通報): the notable observation records written as one line each,
the values joined by a delimiter, to paste or pass on as text.

Which records are notable is data kept in Esri (it changes often): a rules
table (one row per rule: a class and below, its activities, the least
確度, a geofence) and a polygon layer of geofences. The settings file
(`alertReports`) only says where they are, their attribute names, and how
the text is written: the fields and their order, the delimiter, the header
and footer, the date format and time zone, and where it goes (an Esri
table first, then the clipboard and a file).

The settings name several formats (one the default); the rules, the
geofences and the log are shared by them. A record goes out once: the Esri
log table keeps each record reported (its id, the format's name, the line,
when and by whom), and the records already there are left out next time.

Each record picked gets an importance score (0–100, `score`): the weighted
mean of its 確度 (where it stands among the levels), its place (the
heaviest geofence it is in, a WEIGHT column of the layer), the rule it met
(the rules table's WEIGHT) and its rarity (fewer records of its class near
it in the days before, the rarer). The lines go out highest score first.
The weights and the rarity's window are `alertReports.score`; the
per-place and per-rule weights are Esri data.

A record can also be named by where it is: an optional polygon layer of
named areas (`namedAreas`: place and facility names, maybe a kind). The
smallest area holding the record is its place (`place`, `placeKind`; all of
them smallest first `places`); a field can say what to write when it is in
none (`empty`), or leave itself out (`omitEmpty`), and add text around a
value only when there is one (`prefix`, `suffix`). A field can take its
place among the areas of some kinds only (`placeKinds`, KIND: the 港 and
the 桟橋 holding a record in two fields, 2026-11-11). A field can also take
the nearest area when none holds the record, up to a limit in km (`nearKm`,
2026-12-25, near_places.py; written as one holding it, and said on the
screen 通報 is made on: `near_in`). Likewise a polygon layer of countries (`countries`) gives a record's country code and name
(its fields take `nearKm` too, 2026-12-28: a ship is outside a country's land; `near_countries_in`).

A field can hold several values (`source` as an array, joined by `join`:
the latitude and longitude together), take another field when its own value
is empty (`fallback`: the coordinates when the record is in no named area),
write a latitude or longitude in degrees, minutes and seconds (`format`
`dms`, `dm` or a pattern), and take a name in English (`confidence.en`,
`area.en`, `place.en`…: the levels' `en`, the layers' NAME_EN; `note.en`:
the 備考 translated by 文章の手伝い in the 通報 window). More
generally a field can name any value of what a record was matched to:
`country.code`, `place.PREF_NAME`, `area.NAME_EN`, `rule.NOTE`,
`confidence.code` — a role of the settings' `fields`, else an attribute of
the layer (else a key of the 確度 level in the settings).

A building of 建物台帳 whose state changed is a line too (tsudo 2026-11-30
「通報の方にも入れようやっぱり」; core/obs/alert_buildings.py): an AlertItem
whose record stands for the change (`change`), its own sources `buildingId`,
`buildingName`, `stateBefore`, `stateAfter`, `changeSource`, `item`; kept in
the log as a record is (OBS_ID its CHANGE_ID, ITEM_TYPE `buildingChange`).

A rule can ask about a record's movable parts (可動部, core/obs/parts.py;
2026-12-01): a part's name (PART_NAME), its states (PART_STATES), that its
state is not what the thing's earlier record said (PART_CHANGE: 「開に
なった」), that a turning part's angle changed by some degrees
(PART_TURN_DEG: 「ブームが回った」). The earlier record is the thing's latest
record before it that says the part's state (or angle). What of the parts met
the rules is the source `partsMet` (「ハッチ 1 閉→開」); all of a record's
parts `parts`.

What took a record's image (tsudo 2026-12-02: 「通報で、画像の情報と衛星カタ
ログ、衛星読み替えを活用して、どのセンサー(光学か、SARか〜)みたいな情報を入
れたい」; core/obs/alert_sensors.py): its sensor's kind `sensorKind` (光学・
SAR・IR, the kinds of `satelliteKinds`; `sensorKind.en` in English) and the
satellite catalog's values of its satellite (`satellite.name`,
`satellite.RESOLUTION`…), found by its 衛星名 through the alias table, else by
the image catalog's sensor of its image.
"""
from __future__ import annotations

import math
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence

import numpy as np

from ..coords import angle_pattern, format_angle
from ..esri import EsriClient, EsriError, fit_value, quote
from ..sources import EsriSource, esri_source_of
from ..time_zone import UTC, TimeZone, format_time, parse_time_zone
from .. import classification, sql
from ..util import encodable, is_name, is_number, is_record, js_string, ms_of
from .geo import get_distance, to_fixed
from .model import ConfidenceLevel, Observation, quantity_of
from .near_places import NearArea, NearFinder, near_km_of
from .parts import PartValue, angle_text, turned, value_text, values_text
from .reviews import unconfirmed
from .candidates import KindCandidate, candidate_state, open_candidates
from .taxonomy import kind_of, path_of, within
from .thing_title import OWN_NAMES, ClassNames

#: What a field can take (`source`).
SOURCES = (
    "id", "imageId", "imageName", "imageTime", "objectId", "objectName", "objectTitle", "kind", "activity", "present", "confidence", "note",
    "lon", "lat", "length", "heading", "width", "recordedBy", "updatedBy", "created", "updated", "satellite", "sensorKind", "quantity",
    "aiSource", "aiLayer", "aiResultId", "aiScore", "aiModel", "aiDetectedAt", "aiContinuation",
    "area", "rule", "manual", "report", "reportedAt", "reportedBy", "index", "count", "score", "similar",
    "place", "placeKind", "places", "country", "countryName",
    "confidence.en", "area.en", "place.en", "placeKind.en", "places.en", "countryName.en", "note.en", "sensorKind.en",
    "item", "buildingId", "buildingName", "stateBefore", "stateAfter", "changeSource",
    "parts", "partsMet",
    # 確認の流れ (2026-12-05): the record's state, and 「未確認」 while it is not looked over (作業中・確認待ち・差し戻し).
    "reviewState", "unconfirmed",
    # 訂正 (tsudo 2026-12-05: 訂正の場合、通報にその趣旨の文言を): the format's `correctionText` for a record changed after it was reported.
    "correction",
    # 候補の種別 (2026-12-10): the candidates' names while not settled (あさぎり型・むらさめ型), and what became of them;
    # those that met a rule the kind did not (tsudo 2026-12-10: 「通報も候補で当てる」).
    "candidates", "candidateState", "candidatesMet",
    # 機密区分 (2026-12-23): the record's level (its table's when it has none of its own), its English and its code
    # (tsudo 2026-12-24 「書式ごとに決める」; its name where the settings give it none).
    "securityLevel", "securityLevel.en", "securityLevel.code", "securityCategory", "securityCategory.en", "securityCategory.code",
)
TIME_SOURCES = ("imageTime", "created", "updated", "reportedAt", "aiDetectedAt")
NUMBER_SOURCES = ("lon", "lat", "length", "heading", "width", "score", "aiScore")
#: Written in degrees, minutes and seconds by a `format` (dms, dm, or a pattern of coords.format_angle).
ANGLE_SOURCES = ("lat", "lon")
#: The sources of what took a record's image that need the satellite catalogs' rows (alert_sensors.py).
KIND_SOURCES = ("sensorKind", "sensorKind.en")
#: Several names in one value, between them `join` (else ・, or ", " in English).
LIST_SOURCES = ("area", "rule", "places", "area.en", "places.en", "partsMet", "candidates", "candidatesMet")
#: What a record is matched to, whose values a field can name (`country.code`, `place.PREF_NAME`):
#: its country, its place (the smallest named area), all its places, its geofences, the rules it met, its 確度 level,
#: its satellite's rows of the satellite catalogs (`satellite.name`, `satellite.RESOLUTION`; alert_sensors.py).
OBJECT_SOURCES = ("country", "place", "places", "area", "rule", "confidence", "satellite")
#: Of those, the ones that are several (their values joined by `join`; a satellite's modes are rows of their own).
LIST_OBJECTS = ("places", "area", "rule", "satellite")
_OBJECT_KEY = re.compile(r"^(country|place|places|area|rule|confidence|satellite)\.([A-Za-z_][A-Za-z0-9_]*)$")
#: The settings' layer each of those (but confidence) is read from: its AlertSettings attribute and its name.
OBJECT_LAYERS = {
    "country": ("countries", "alertReports.countries（国）"),
    "place": ("named_areas", "alertReports.namedAreas（地名）"),
    "places": ("named_areas", "alertReports.namedAreas（地名）"),
    "area": ("geofences", "alertReports.geofences（ジオフェンス）"),
    "rule": ("rules", "alertReports.rules（条件テーブル）"),
}
#: The fixed sources that name the record's named areas; with `place.<key>` and `places.<key>`, those that take `placeKinds`.
PLACE_FIELD_SOURCES = ("place", "placeKind", "places", "place.en", "placeKind.en", "places.en")
PLACE_OBJECTS = ("place", "places")
#: Those that name its country; with `country.<key>`, those that take `nearKm` as the named areas' do.
COUNTRY_FIELD_SOURCES = ("country", "countryName", "countryName.en")
COUNTRY_OBJECTS = ("country",)
#: The fixed sources that are a role of those layers' (`place.en` the named area's nameEn…), as `object.role`.
FIXED_ROLES = {
    "country": ("country", "code"), "countryName": ("country", "name"), "countryName.en": ("country", "nameEn"),
    "place": ("place", "name"), "placeKind": ("place", "kind"), "places": ("places", "name"),
    "place.en": ("place", "nameEn"), "placeKind.en": ("place", "kindEn"), "places.en": ("places", "nameEn"),
    "area": ("area", "name"), "area.en": ("area", "nameEn"),
}
#: The keys every 確度 level has (`confidence.en`…; others are those the settings give it).
LEVEL_KEYS = ("label", "name", "en", "nameEn", "note", "color")
#: Between the values of a field of several (`source` as an array) when `join` is not given.
DEFAULT_JOIN = " "
#: What `unconfirmed` writes for a record not looked over yet (tsudo 2026-12-05: 作業中も通報に使う、未確認の印付きで).
UNCONFIRMED = "未確認"
#: What `correction` writes when a format does not say (`correctionText`).
CORRECTION_TEXT = "訂正"
#: The fields written when the settings give none (and `unconfirmed`, left out when empty: a sure record's line as before).
#: The thing by its finest class and its name in one (いずも型(かが), tsudo 2026-12-25), not its whole kind and its name.
DEFAULT_FIELDS = ("imageTime", "objectTitle", "activity", "confidence", "lat", "lon", "area", "note")
DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M"
DEFAULT_TIME_ZONE = "Asia/Tokyo"
ENCODINGS = {"utf-8": "utf-8", "utf8": "utf-8", "utf-8-sig": "utf-8-sig", "utf-8-bom": "utf-8-sig",
             "cp932": "cp932", "shift_jis": "cp932", "sjis": "cp932", "shift-jis": "cp932"}
NEWLINES = {"crlf": "\r\n", "lf": "\n"}

#: The rules table's attributes by role.
DEFAULT_RULE_FIELDS = {
    "kind": "KIND", "activities": "ACTIVITIES", "minConfidence": "MIN_CONFIDENCE", "area": "GEOFENCE_NAME",
    "active": "ACTIVE", "note": "NOTE", "weight": "WEIGHT",
    "part": "PART_NAME", "partStates": "PART_STATES", "partChange": "PART_CHANGE", "partTurn": "PART_TURN_DEG",
    "areaId": "GEOFENCE_ID",
}
#: The geofence layer's attributes by role.
DEFAULT_FENCE_FIELDS = {"name": "NAME", "active": "ACTIVE", "weight": "WEIGHT", "nameEn": "NAME_EN", "id": "GEOFENCE_ID"}
#: The named area layer's attributes by role (place and facility names; `id` the organisation's own management
#: number, 2026-11-17: a field's `place.id`). Since 2026-11-24 the layer also holds the organisation's areas of
#: interest (共有の関心地域, core/named_areas.py): `use` 用途, `kana` よみがな, `alias` 別名, `country` 国,
#: `category` カテゴリー, `parent` 上位の地域, `ownerGroup` 担当グループ, `priority` 重要度, `color` 色, `note` メモ.
DEFAULT_PLACE_FIELDS = {
    "name": "NAME", "kind": "KIND", "active": "ACTIVE", "nameEn": "NAME_EN", "kindEn": "KIND_EN", "id": "NAMED_AREA_ID",
    "use": "AREA_USE", "kana": "NAME_KANA", "alias": "NAME_ALIAS", "country": "COUNTRY_CODE", "category": "CATEGORY_ID",
    "parent": "PARENT_ID", "ownerGroup": "OWNER_GROUP", "priority": "PRIORITY", "color": "COLOR", "note": "NOTE",
    "ownerGroupId": "OWNER_TEAM_ID",
}
#: 用途 (AREA_USE): a place name (地名, also when empty: the rows from before 2026-11-24), an area of interest only
#: (関心地域: never the place of a record or a report), or both (両方).
USE_PLACE, USE_INTEREST, USE_BOTH = "地名", "関心地域", "両方"
AREA_USES = (USE_PLACE, USE_INTEREST, USE_BOTH)
_USE_WORDS = {"地名": USE_PLACE, "place": USE_PLACE, "関心地域": USE_INTEREST, "関心": USE_INTEREST, "aoi": USE_INTEREST,
              "interest": USE_INTEREST, "両方": USE_BOTH, "both": USE_BOTH}


def area_use_of(value: Any) -> str:
    """A row's 用途 (one of AREA_USES): empty or unknown is a place name, as the rows written before there was one."""
    return _USE_WORDS.get(_text(value).casefold(), USE_PLACE)
#: The country layer's attributes by role (`country`, `countryName`).
DEFAULT_COUNTRY_FIELDS = {"code": "COUNTRY_CODE", "name": "COUNTRY_NAME", "nameEn": "COUNTRY_NAME_EN", "active": "ACTIVE"}
#: How long the named areas read are kept (seconds).
PLACE_CACHE_SECONDS = 600
#: The parts of the score and their weights when the settings give none.
DEFAULT_WEIGHTS = {"confidence": 1.0, "area": 1.0, "rule": 1.0, "rarity": 1.0}
SCORE_PARTS = {"confidence": "確度", "area": "場所", "rule": "条件", "rarity": "希少度"}
#: The log table's attributes by role.
DEFAULT_LOG_FIELDS = {
    "obsId": "OBS_ID", "report": "REPORT_NAME", "text": "TEXT", "reportedAt": "REPORTED_AT", "reportedBy": "REPORTED_BY",
    "batch": "BATCH_ID", "manual": "MANUAL", "itemType": "ITEM_TYPE", "securityLevel": "SECURITY_LEVEL",
    "securityCategory": "SECURITY_CATEGORY",
}
#: The log's ITEM_TYPE of a building's state change (its OBS_ID the change's CHANGE_ID); empty for a record.
ITEM_BUILDING_CHANGE = "buildingChange"
#: What `item` writes: a record, a building's state change.
ITEM_NAMES = {"": "観測記録", ITEM_BUILDING_CHANGE: "建物の変化"}
#: What `rule` says of a record added by hand (outside the conditions).
MANUAL_RULE = "手動"


@dataclass
class AlertField:
    """One value of the line: a source (or a fixed text) and how it is written."""
    source: Optional[str] = None
    #: A fixed text instead of a source.
    text: Optional[str] = None
    #: Times: strftime (`%Y%m%d %H%M`), `iso`, `iso-date`, `unix`, `unixms`; the report's dateFormat when None.
    format: Optional[str] = None
    #: Times: the zone written in; the report's timeZone when None.
    time_zone: Optional[TimeZone] = None
    #: Numbers: decimals.
    digits: Optional[int] = None
    #: `kind`: the depth (1 the top, -1 the last); the whole path when None.
    level: Optional[int] = None
    #: Values replaced (`{"true": "在", "false": "消失"}`), compared as text.
    map: dict[str, str] = field(default_factory=dict)
    #: Written when the value is empty.
    empty: str = ""
    #: Written before / after the value, only when there is one.
    prefix: str = ""
    suffix: str = ""
    #: In a line, left out (with its delimiter) when empty.
    omit_empty: bool = False
    #: Several values in one (`source` as an array): the fields, written between them `join`.
    parts: list["AlertField"] = field(default_factory=list)
    #: Between the parts, or between the names of a list (area, places…); the default when None.
    join: Optional[str] = None
    #: Written instead when the value is empty (before `empty`).
    fallback: Optional["AlertField"] = None
    #: A field of the named areas (`place`, `places`, `place.<key>`…): only the areas of these kinds
    #: (KIND, any case) are the record's places for it — the smallest of them its place; all when empty.
    place_kinds: tuple[str, ...] = ()
    #: A field of the named areas or the country: when none (of its kinds) holds the record, the nearest up to this far (km); None: none.
    near_km: Optional[float] = None


@dataclass
class FileOutput:
    """`output.file`: where the text is written."""
    #: May hold `{name}` and `{now:%Y%m%d}` (the report's time zone).
    path: str
    encoding: str = "utf-8"
    append: bool = False


@dataclass
class AlertFormat:
    """One of `alertReports.formats`: how the text is written, and where it goes."""
    name: str
    fields: list[AlertField] = field(default_factory=lambda: [*(AlertField(source=s) for s in DEFAULT_FIELDS[:2]),
                                                              # 候補の種別 after the thing (its class theirs in common), only when not settled.
                                                              AlertField(source="candidates", prefix="候補: ", omit_empty=True),
                                                              *(AlertField(source=s) for s in DEFAULT_FIELDS[2:]),
                                                              AlertField(source="correction", omit_empty=True),
                                                              AlertField(source="unconfirmed", omit_empty=True)])
    delimiter: str = "|"
    #: What the delimiter and line breaks inside a value become.
    escape: str = " "
    header: str = ""
    footer: str = ""
    date_format: str = DEFAULT_DATE_FORMAT
    time_zone: TimeZone = field(default_factory=lambda: parse_time_zone(DEFAULT_TIME_ZONE) or UTC)
    newline: str = "\r\n"
    #: The log table's own columns for this format: attribute name → field (a source as `fields` takes).
    columns: dict[str, AlertField] = field(default_factory=dict)
    clipboard: bool = True
    file: Optional[FileOutput] = None
    #: What `correction` writes for a record changed after it was reported (「【訂正】」, 「Correction」…).
    correction_text: str = CORRECTION_TEXT


@dataclass
class ScoreSettings:
    """`alertReports.score`: how the importance score is made."""
    #: Each part's weight (0 leaves it out).
    weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    #: Rarity: the records of the same class (to `level`; the whole path when None) within
    #: `radius_km` (0 anywhere) in the `days` before a record.
    days: float = 30.0
    radius_km: float = 50.0
    level: Optional[int] = None
    #: Records picked by the conditions below this are left out (those added by hand stay).
    min_score: float = 0.0


@dataclass
class LiveSettings:
    """`alertReports.live`: the 通報 tab of 通知, the log table read again every `seconds`."""
    #: How often the log table is asked for changes (0: only by hand). 30 s (was 10 until 2026-11-19: with 200
    #: people it was half of every request the service got); twice as long while the tab is not looked at.
    seconds: float = 30.0
    #: The rows of the last `days` days are shown (by REPORTED_AT; the newest rows when the table has none).
    days: float = 7.0


#: The places a mail's subject, header and footer can hold (`{first}`, `{last}`: the oldest, newest row's 通報日時).
MAIL_PLACES = ("name", "count", "user", "date", "now", "first", "last")
MAIL_TIMES = ("now", "date", "first", "last")
DEFAULT_MAIL_SUBJECT = "通報 {now:%Y/%m/%d %H:%M} {count}件"
#: The longest mailto: link (percent-encoded characters): Windows (ShellExecute) and Outlook stop
#: opening, or cut, links longer than about 2,000 characters.
DEFAULT_MAIL_LENGTH = 2000
MIN_MAIL_LENGTH = 200
MAIL_ENCODINGS = {"utf-8": "utf-8", "utf8": "utf-8", "cp932": "cp932", "shift_jis": "cp932", "shift-jis": "cp932", "sjis": "cp932"}
_ADDRESS = re.compile(r'^[^@\s,;<>()\[\]"]+@[^@\s,;<>()\[\]"]+$')


@dataclass
class MailSettings:
    """`alertReports.mail`: a mail made from rows of 通知 ▸ 通報 (a mailto: link the mail program opens)."""
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    #: May hold `{now:%Y/%m/%d}`, `{date}`, `{count}`, `{name}`, `{user}`, `{first:…}`, `{last:…}` (zone after `@`).
    subject: str = DEFAULT_MAIL_SUBJECT
    #: Lines before and after the rows (the same places).
    header: str = ""
    footer: str = ""
    #: How the link's text is percent-encoded: utf-8 (RFC 6068), or cp932 for an Outlook not reading mailto: as UTF-8.
    encoding: str = "utf-8"
    #: The longest link; a longer body is cut by rows (the whole text then goes to the clipboard).
    max_length: int = DEFAULT_MAIL_LENGTH


@dataclass
class AlertSettings:
    """`alertReports`: which records are notable, the log, and the named formats (one the default)."""
    formats: list[AlertFormat] = field(default_factory=list)
    #: The format chosen first (a name of `formats`).
    default: str = ""
    #: Fixed conditions: the least 確度 ('' any), and whether 消失 records are left out.
    min_confidence: str = ""
    present_only: bool = True
    rules: Optional[EsriSource] = None
    geofences: Optional[EsriSource] = None
    #: Place and facility names (polygons): a record's place is the smallest one it is in.
    named_areas: Optional[EsriSource] = None
    #: Countries (polygons, a code and names): a record's country is the smallest one it is in.
    countries: Optional[EsriSource] = None
    #: The Esri log table (the main output; also what was reported).
    table: Optional[EsriSource] = None
    #: A record saved that meets the conditions (and is not reported yet) is said in QGIS's message bar.
    notify_on_save: bool = True
    #: The importance score (None: no score, lines in image time order).
    score: Optional[ScoreSettings] = field(default_factory=ScoreSettings)
    #: The 通報 tab of 通知 (polled while the dock is shown).
    live: LiveSettings = field(default_factory=LiveSettings)
    #: A mail of the 通報 tab's rows (None: no 「メールを作成」).
    mail: Optional[MailSettings] = None

    def format(self, name: str = "") -> Optional[AlertFormat]:
        """The format of a name, else the default one, else the first."""
        by = {f.name: f for f in self.formats}
        return by.get(name) or by.get(self.default) or (self.formats[0] if self.formats else None)

    @property
    def near_km(self) -> float:
        """The farthest limit (km) a field of the formats takes the nearest named area up to (`nearKm`); 0 when none does."""
        return self._farthest(names_places)

    @property
    def near_country_km(self) -> float:
        """The same of the nearest country."""
        return self._farthest(names_country)

    def _farthest(self, names: Callable[[Any], bool]) -> float:
        return max((f.near_km for fmt in self.formats for top in (*fmt.fields, *fmt.columns.values())
                    for f in _fields_in(top) if f.near_km and names(f.source)), default=0.0)


@dataclass
class AlertRule:
    """One row of the rules table."""
    kind: list[str] = field(default_factory=list)
    #: The activities ([] any).
    activities: list[str] = field(default_factory=list)
    min_confidence: str = ""
    #: A geofence's name ('' anywhere, `*` inside any).
    area: str = ""
    note: str = ""
    #: How much meeting it weighs (0–1, the WEIGHT column; 1 when empty).
    weight: float = 1.0
    #: A movable part's name (PART_NAME; '' any part when another condition of parts is set).
    part: str = ""
    #: Its states (PART_STATES; [] any).
    part_states: list[str] = field(default_factory=list)
    #: Only when its state is not what the thing's earlier record said (PART_CHANGE: 起立になった).
    part_change: bool = False
    #: Only when its angle (a turning part's) changed this many degrees or more since the thing's earlier record
    #: (PART_TURN_DEG; 0 not asked).
    part_turn: float = 0.0
    #: The row's attributes, and their names by role (for `rule.<key>`).
    attributes: dict = field(default_factory=dict, repr=False)
    roles: dict = field(default_factory=dict, repr=False)

    @property
    def asks_parts(self) -> bool:
        """Whether it asks anything of the record's movable parts."""
        return bool(self.part or self.part_states or self.part_change or self.part_turn > 0)

    @property
    def asks_earlier(self) -> bool:
        """Whether it asks how a part was on the thing's earlier record (a change of state, a turn)."""
        return self.part_change or self.part_turn > 0

    def values(self) -> dict[str, Any]:
        return {"kind": kind_of(self.kind), "activities": "・".join(self.activities), "minConfidence": self.min_confidence,
                "area": self.area, "note": self.note, "weight": self.weight, "part": self.part,
                "partStates": "・".join(self.part_states), "partChange": self.part_change, "partTurn": self.part_turn or None}


@dataclass
class Geofence:
    """A polygon of the geofence layer (WGS 84 rings)."""
    name: str
    rings: list
    #: How much being inside weighs (0–1, the WEIGHT column; 1 when empty).
    weight: float = 1.0
    #: Its name in English (NAME_EN).
    name_en: str = ""
    #: The feature's attributes, and their names by role (for `area.<key>`).
    attributes: dict = field(default_factory=dict, repr=False)
    roles: dict = field(default_factory=dict, repr=False)

    def values(self) -> dict[str, Any]:
        return {"name": self.name, "nameEn": self.name_en, "weight": self.weight}


@dataclass
class NamedArea:
    """A polygon of the named area layer (WGS 84 rings) and its size."""
    name: str
    rings: list
    kind: str = ""
    #: The size (km², roughly: the rings on a plane scaled by the latitude), the smaller the more precise.
    size: float = 0.0
    #: The rings' extent (west, south, east, north), to skip the far ones fast.
    box: tuple = (0.0, 0.0, 0.0, 0.0)
    #: In English (NAME_EN, KIND_EN), and a code (a country's).
    name_en: str = ""
    kind_en: str = ""
    code: str = ""
    #: The feature's attributes, and their names by role (for `place.<key>`, `country.<key>`).
    attributes: dict = field(default_factory=dict, repr=False)
    roles: dict = field(default_factory=dict, repr=False)
    #: Each ring as an array and its extent, made on the first `contains` (a country's border can have 100,000s of points).
    _rings_fast: Optional[list] = field(default=None, repr=False, compare=False)

    def values(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "code": self.code, "nameEn": self.name_en, "kindEn": self.kind_en}

    def contains(self, lon: float, lat: float) -> bool:
        """Whether a point is inside (the same even-odd test as `inside_rings`, the rings away from the point skipped)."""
        b = self.box
        if not (b[0] <= lon <= b[2] and b[1] <= lat <= b[3]):
            return False
        return inside_fast(lon, lat, self._fast())

    def _fast(self) -> list:
        if self._rings_fast is None:
            self._rings_fast = [_fast_ring(r) for r in self.rings if len(r)]
        return self._rings_fast

    def ring_arrays(self) -> list:
        """The rings as (n, 2) arrays of longitudes and latitudes."""
        return [a for a, _box in self._fast()]


@dataclass
class SensorOf:
    """What took a record's image (core/obs/alert_sensors.py): its sensor's kind and the satellite catalog's rows of it."""
    #: Its kind of `satelliteKinds` (光学・SAR・IR …); "" when not known.
    kind: str = ""
    #: That kind in English (the kind's `en`).
    en: str = ""
    #: The satellite it was found by: the record's 衛星名, else the image catalog's sensor of its image ("" none).
    satellite: str = ""
    #: Whether `satellite` is the image catalog's (the record has no 衛星名: written as its `satellite` too).
    from_catalog: bool = False
    #: The satellite catalogs' rows of that satellite (alert_sensors.SatelliteRow; its modes may be rows of their own).
    rows: list = field(default_factory=list)
    #: How the kind was known: "alias" (the alias table's 種別 of that name), "catalog" (the satellite catalog's kind),
    #: "name" (its name says it: TerraSAR-X), "".
    by: str = ""


@dataclass
class AlertItem:
    """A notable record, the geofences it is in and the rules it met."""
    record: Observation
    areas: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    #: Added by hand (whether or not it meets the conditions).
    manual: bool = False
    #: The importance score (0–100; None when not scored) and its parts (0–1 each).
    score: Optional[float] = None
    parts: dict[str, float] = field(default_factory=dict)
    #: The records of the same class near it in the days before (for the rarity).
    similar: int = 0
    #: The heaviest geofence and rule it met (0–1; None when there are none to meet).
    area_weight: Optional[float] = None
    rule_weight: Optional[float] = None
    #: The named areas it is in, smallest first (the first is its place).
    places: list[NamedArea] = field(default_factory=list)
    #: The named areas it is not in, up to the formats' farthest `nearKm`, the nearest first (near_places.py).
    near: list[NearArea] = field(default_factory=list)
    #: The geofences' names in English (those that have one).
    areas_en: list[str] = field(default_factory=list)
    #: The countries it is in, smallest first (the first is its country).
    countries: list[NamedArea] = field(default_factory=list)
    #: When it is in none, those up to the formats' farthest `nearKm` of a country, the nearest first.
    near_countries: list[NearArea] = field(default_factory=list)
    #: Its 確度 in English (the level's `en`).
    confidence_en: str = ""
    #: Its 備考 in English (英訳 of 文章の手伝い, made in the 通報 window when asked; "" until then).
    note_en: str = ""
    #: The geofences it is in, the rules it met, its 確度 level (for `area.<key>`, `rule.<key>`, `confidence.<key>`).
    fences: list[Geofence] = field(default_factory=list)
    met: list[AlertRule] = field(default_factory=list)
    level: Optional[ConfidenceLevel] = None
    #: A building's state change (core/buildings.StateNotice) the record stands for (alert_buildings.py); None for a record.
    change: Any = None
    #: What of its movable parts met the rules (「ブーム 伏せ→起立」).
    parts_met: list[str] = field(default_factory=list)
    #: What took its image (alert_sensors.name_sensors; None until read: a format writes none of it).
    sensor: Optional["SensorOf"] = None
    #: Reported before and changed since (訂正): its lines say so (`correction`).
    correction: bool = False
    #: The 候補の種別 that met a rule its kind did not (`candidatesMet`).
    candidates_met: list[KindCandidate] = field(default_factory=list)

    @property
    def item_type(self) -> str:
        """The log's ITEM_TYPE: `buildingChange` for a building's state change, '' for a record."""
        return ITEM_BUILDING_CHANGE if self.change is not None else ""


def manual_items(records: Iterable[Observation], fences: Sequence[Geofence] = (), settings: Optional[AlertSettings] = None,
                 levels: Sequence[ConfidenceLevel] = (), history: Iterable[Observation] = (),
                 named: Sequence["NamedArea"] = (), countries: Sequence["NamedArea"] = ()) -> list[AlertItem]:
    """Records chosen by hand: reported whatever the conditions say (their geofences, places and country still named; scored by `settings`)."""
    out = []
    for o in records:
        if o.deleted_at is not None:
            continue
        inside = [g for g in fences if inside_rings(o.lon, o.lat, g.rings)]
        out.append(AlertItem(o, list(dict.fromkeys(g.name for g in inside)), [MANUAL_RULE], True,
                             area_weight=max((g.weight for g in inside), default=0.0) if fences else None, rule_weight=1.0,
                             areas_en=_names_en(inside), fences=inside))
    name_places(out, named, countries, levels, settings)
    if settings is not None and settings.score is not None:
        score_items(out, settings.score, levels, history)
    return out


# ---- the settings file ------------------------------------------------------------


#: What a part of a field of several (`source` as an array) takes from the field when the part is a name.
_INHERITED = ("format", "timeZone", "digits", "level", "map", "placeKinds", "nearKm")


def _applies(key: str, source: str, value: Any) -> bool:
    """Whether a field's option (inherited by a part named `source`) means anything for it."""
    if key == "format":
        angle = isinstance(value, str) and angle_pattern(value) is not None
        return source in ANGLE_SOURCES if angle else source in TIME_SOURCES
    if key == "timeZone":
        return source in TIME_SOURCES
    if key == "digits":
        return source in NUMBER_SOURCES or (source not in SOURCES and _OBJECT_KEY.match(source) is not None)
    if key == "level":
        return source == "kind"
    if key == "placeKinds":
        return names_places(source)
    if key == "nearKm":
        return names_places(source) or names_country(source)
    return True


def names_places(source: Any) -> bool:
    """Whether a source names the record's named areas (`place`, `places.en`, `place.PIER_NO`…): one that takes `placeKinds` and `nearKm`."""
    return _names(source, PLACE_FIELD_SOURCES, PLACE_OBJECTS)


def names_country(source: Any) -> bool:
    """Whether a source names the record's country (`country`, `countryName.en`, `country.ISO_A3`…): one that takes `nearKm`."""
    return _names(source, COUNTRY_FIELD_SOURCES, COUNTRY_OBJECTS)


def _names(source: Any, fixed: Sequence[str], objects: Sequence[str]) -> bool:
    if not isinstance(source, str):
        return False
    if source in fixed:
        return True
    keyed = _OBJECT_KEY.match(source) if source not in SOURCES else None
    return bool(keyed and keyed.group(1) in objects)


def place_kinds_of(raw: Any, at: str, problems: list[str], key: str = "placeKinds") -> tuple[str, ...]:
    """`placeKinds`: the kinds (KIND values) of the named areas a field takes, a text or an array; () for any."""
    if raw in (None, "", []):
        return ()
    items = raw if isinstance(raw, list) else [raw]
    kinds = [js_string(k).strip() for k in items if isinstance(k, str) or (is_number(k) and not isinstance(k, bool))]
    if len(kinds) != len(items) or not any(kinds):
        problems.append(f"{at} の {key} は地名の種類（KIND の値）の文字列か配列で指定（\"港\"・[\"港\", \"泊地\"]）")
        return ()
    return tuple(dict.fromkeys(k for k in kinds if k))


def of_kinds(areas: Sequence[NamedArea], kinds: Sequence[str]) -> list[NamedArea]:
    """The named areas of some kinds (KIND, any case; the order kept); all of them when `kinds` is empty."""
    if not kinds:
        return list(areas)
    wanted = {k.casefold() for k in kinds}
    return [a for a in areas if a.kind.casefold() in wanted]


def _field_of(v: Any, at: str, problems: list[str]) -> Optional[AlertField]:
    """
    A field: a source's name, `{ source, … }`, `{ text }`, or several values
    in one (an array, or `source` as an array: names or fields, `join` between).
    """
    if isinstance(v, (str, list)):
        v = {"source": v}
    if not is_record(v):
        problems.append(f"{at} は項目名か {{ source, … }} で指定")
        return None
    if "text" in v and "source" not in v:
        return AlertField(text=js_string(v["text"]))
    source = v.get("source")
    if isinstance(source, list):
        return _parts_of(v, at, problems)
    keyed = _OBJECT_KEY.match(source) if isinstance(source, str) and source not in SOURCES else None
    if source not in SOURCES and keyed is None:
        problems.append(f"{at} の source「{js_string(source)}」は使用不可（{'・'.join(SOURCES)}、"
                        f"{'・'.join(o + '.属性名' for o in OBJECT_SOURCES)}、または text）")
        return None
    digits, level = v.get("digits"), v.get("level")
    if "digits" in v and not (is_number(digits) and 0 <= digits <= 12):
        problems.append(f"{at} の digits は 0〜12 で指定")
    if "level" in v and not (is_number(level) and int(level) == level and level != 0):
        problems.append(f"{at} の level は 1（最上位）からの階層、または -1（最下位）で指定")
    fmt = v.get("format")
    if "format" in v and fmt not in (None, ""):
        if not isinstance(fmt, str):
            problems.append(f"{at} の format は文字列で指定")
            fmt = None
        elif source in ANGLE_SOURCES:
            if angle_pattern(fmt) is None:
                problems.append(f"{at} の format は dms・dm か {{d}}・{{m}}・{{s}} を含む書式で指定"
                                "（ほかに {dd}・{mm}・{ss}・{h}・{hj}・{sign}）")
                fmt = None
        elif source not in TIME_SOURCES:
            problems.append(f"{at} の format は日時の項目（{'・'.join(TIME_SOURCES)}）と lat・lon にのみ指定可能")
            fmt = None
    mapping = v.get("map")
    if "map" in v and not is_record(mapping):
        problems.append(f"{at} の map はオブジェクトで指定")
    zone = None
    if "timeZone" in v and v["timeZone"] not in (None, ""):
        zone = parse_time_zone(v["timeZone"])
        if zone is None:
            problems.append(f"{at} の timeZone は Asia/Tokyo・+09:00・UTC のように指定")
        elif source not in TIME_SOURCES:
            problems.append(f"{at} の timeZone は日時の項目（{'・'.join(TIME_SOURCES)}）にのみ指定可能")
            zone = None
    join = _affix(v, "join", at, problems) if "join" in v and v["join"] is not None else None
    if join is not None and source not in LIST_SOURCES and not (keyed and keyed.group(1) in LIST_OBJECTS):
        problems.append(f"{at} の join は source が配列のときか、名前を並べる項目（{'・'.join(LIST_SOURCES)}・"
                        f"{'・'.join(o + '.属性名' for o in LIST_OBJECTS)}）にのみ指定可能")
        join = None
    kinds, near_km = _area_options(v, source, at, problems)
    return AlertField(
        source=source,
        format=fmt if isinstance(fmt, str) and fmt else None,
        time_zone=zone,
        digits=int(digits) if is_number(digits) and 0 <= digits <= 12 else None,
        level=int(level) if is_number(level) and int(level) == level and level != 0 else None,
        map={str(k): js_string(x) for k, x in mapping.items()} if is_record(mapping) else {},
        empty=js_string(v["empty"]) if "empty" in v and v["empty"] is not None else "",
        prefix=_affix(v, "prefix", at, problems),
        suffix=_affix(v, "suffix", at, problems),
        omit_empty=_bool(v, "omitEmpty", at, problems, False),
        join=join,
        fallback=_fallback_of(v, at, problems),
        place_kinds=kinds,
        near_km=near_km,
    )


def _area_options(v: dict, source: str, at: str, problems: list[str]) -> tuple[tuple[str, ...], Optional[float]]:
    """A field's `placeKinds` (of the named areas) and `nearKm` (of them and the country); none, said, where they mean nothing."""
    kinds, near_km = place_kinds_of(v.get("placeKinds"), at, problems), near_km_of(v.get("nearKm"), at, problems)
    places = f"地名の項目（{'・'.join(PLACE_FIELD_SOURCES)}・{'・'.join(o + '.属性名' for o in PLACE_OBJECTS)}）"
    if kinds and not _applies("placeKinds", source, kinds):
        problems.append(f"{at} の placeKinds は{places}にのみ指定可能")
        kinds = ()
    if near_km and not _applies("nearKm", source, near_km):
        problems.append(f"{at} の nearKm は{places}と国の項目（{'・'.join(COUNTRY_FIELD_SOURCES)}・"
                        f"{'・'.join(o + '.属性名' for o in COUNTRY_OBJECTS)}）にのみ指定可能")
        near_km = None
    return kinds, near_km


def _parts_of(v: dict, at: str, problems: list[str]) -> Optional[AlertField]:
    """
    A field of several values (`source` as an array): a name takes the
    field's `format`, `timeZone`, `digits`, `level` and `map` where they
    mean something for it; a field (`{ source, … }`, `{ text }`) its own.
    """
    raw = v["source"]
    if not raw:
        problems.append(f"{at} の source の配列が空")
        return None
    parts: list[AlertField] = []
    used: set[str] = set()
    for i, p in enumerate(raw):
        if isinstance(p, str):
            given = {k: v[k] for k in _INHERITED if k in v and v[k] not in (None, "") and _applies(k, p, v[k])}
            used |= set(given)
            p = {"source": p, **given}
        part = _field_of(p, f"{at}.source[{i}]", problems)
        if part is not None:
            parts.append(part)
    for key in _INHERITED:
        if key in v and v[key] not in (None, "") and key not in used:
            problems.append(f"{at} の {key} は source のどの項目でも使用されない")
    if not parts:
        return None
    return AlertField(
        parts=parts,
        join=_affix(v, "join", at, problems) if "join" in v and v["join"] is not None else None,
        empty=js_string(v["empty"]) if "empty" in v and v["empty"] is not None else "",
        prefix=_affix(v, "prefix", at, problems),
        suffix=_affix(v, "suffix", at, problems),
        omit_empty=_bool(v, "omitEmpty", at, problems, False),
        fallback=_fallback_of(v, at, problems),
    )


def _fallback_of(v: dict, at: str, problems: list[str]) -> Optional[AlertField]:
    """`fallback`: the field written when the value is empty (a name, a field, or an array: several in one)."""
    if v.get("fallback") in (None, ""):
        return None
    return _field_of(v["fallback"], f"{at}.fallback", problems)


def _affix(v: dict, key: str, at: str, problems: list[str]) -> str:
    if key not in v or v[key] is None:
        return ""
    if isinstance(v[key], str):
        return v[key]
    problems.append(f"{at}.{key} は文字列で指定")
    return ""


def _lines_of(v: Any, at: str, problems: list[str]) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        return "\n".join(v)
    problems.append(f"{at} は文字列か文字列の配列（1 行ずつ）で指定")
    return ""


def _bool(value: dict, key: str, at: str, problems: list[str], default: bool) -> bool:
    if key not in value:
        return default
    if isinstance(value[key], bool):
        return value[key]
    problems.append(f"{at}.{key} は true か false で指定")
    return default


def alert_format_of(value: Any, problems: list[str], at: str) -> Optional[AlertFormat]:
    """One `alertReports.formats` entry; None (the reason in `problems`) when it cannot be used."""
    if not is_record(value):
        problems.append(f"{at} はオブジェクトで指定")
        return None
    name = value.get("name")
    if not isinstance(name, str) or not name.strip():
        problems.append(f"{at} に name（フォーマットの名前）なし")
        return None
    fmt = AlertFormat(name=name.strip())
    if "fields" in value:
        if isinstance(value["fields"], list) and value["fields"]:
            fmt.fields = [f for f in (_field_of(v, f"{at}.fields[{i}]", problems) for i, v in enumerate(value["fields"])) if f]
        else:
            problems.append(f"{at}.fields は項目の配列で指定")
    for key in ("delimiter", "escape"):
        if key in value:
            if isinstance(value[key], str) and (value[key] or key == "escape"):
                setattr(fmt, key, value[key])
            else:
                problems.append(f"{at}.{key} は文字列で指定")
    fmt.header = _lines_of(value.get("header"), f"{at}.header", problems)
    fmt.footer = _lines_of(value.get("footer"), f"{at}.footer", problems)
    _check_places(fmt.header, f"{at}.header", problems)
    _check_places(fmt.footer, f"{at}.footer", problems)
    if "dateFormat" in value:
        if isinstance(value["dateFormat"], str) and value["dateFormat"]:
            fmt.date_format = value["dateFormat"]
        else:
            problems.append(f"{at}.dateFormat は %Y-%m-%d %H:%M のような書式で指定")
    if "timeZone" in value:
        zone = parse_time_zone(value["timeZone"])
        if zone is None:
            problems.append(f"{at}.timeZone は Asia/Tokyo・+09:00・UTC のように指定")
        else:
            fmt.time_zone = zone
    if "newline" in value:
        nl = NEWLINES.get(str(value["newline"]).lower())
        if nl is None:
            problems.append(f"{at}.newline は crlf か lf で指定")
        else:
            fmt.newline = nl
    columns = value.get("columns")
    if "columns" in value and not is_record(columns):
        problems.append(f"{at}.columns は {{ 属性名: 項目 }} で指定")
    for attr, v in (columns if is_record(columns) else {}).items():
        if not is_name(attr):
            problems.append(f"{at}.columns の「{attr}」は属性名で指定")
            continue
        f = _field_of(v, f"{at}.columns.{attr}", problems)
        if f is not None:
            fmt.columns[attr] = f
    fmt.clipboard = _bool(value, "clipboard", at, problems, True)
    if "correctionText" in value:
        if isinstance(value["correctionText"], str) and value["correctionText"].strip():
            fmt.correction_text = value["correctionText"].strip()
        else:
            problems.append(f"{at}.correctionText は訂正の行に付ける文字列（「【訂正】」など）で指定")
    if "file" in value:
        f = value["file"]
        f = {"path": f} if isinstance(f, str) else f
        if not is_record(f) or not isinstance(f.get("path"), str) or not f["path"].strip():
            problems.append(f"{at}.file は path（ファイルのパス）で指定")
        else:
            encoding = ENCODINGS.get(str(f.get("encoding", "utf-8")).lower())
            if encoding is None:
                problems.append(f"{at}.file.encoding は utf-8・utf-8-sig・cp932（shift_jis）のどれかで指定")
                encoding = "utf-8"
            fmt.file = FileOutput(path=f["path"].strip(), encoding=encoding, append=_bool(f, "append", f"{at}.file", problems, False))
            _check_places(fmt.file.path, f"{at}.file", problems)
    return fmt


def _check_places(template: str, at: str, problems: list[str], times: Sequence[str] = ("now", "date"),
                  known: Optional[Sequence[str]] = None) -> None:
    """
    The time zones of a header's, footer's or path's `{now:…@zone}` places
    (and, given the `known` places, the names that are none of them).
    """
    for m in _PLACE.finditer(template):
        _, zone = _place_parts(m.group(2))
        if known is not None and m.group(1) not in known:
            problems.append(f"{at} の {m.group(0)} は使用不可（{'・'.join('{' + k + '}' for k in known)}）")
        elif m.group(1) in times and zone is not None and parse_time_zone(zone) is None:
            problems.append(f"{at} の {m.group(0)} のタイムゾーン「{zone}」は Asia/Tokyo・+09:00・UTC のように指定")


def _number(v: dict, key: str, at: str, problems: list[str], default: float, low: float = 0.0, high: float = math.inf) -> float:
    if key not in v:
        return default
    x = v[key]
    if is_number(x) and math.isfinite(x) and low <= x <= high:
        return float(x)
    problems.append(f"{at}.{key} は {low:g}" + (f"〜{high:g}" if math.isfinite(high) else " 以上") + " の数で指定")
    return default


def score_settings_of(value: Any, at: str, problems: list[str]) -> Optional[ScoreSettings]:
    """`alertReports.score`: false for no score, else { weights, rarity: { days, radiusKm, level }, minScore }."""
    if value is False:
        return None
    score = ScoreSettings()
    if value is True or value is None:
        return score
    if not is_record(value):
        problems.append(f"{at} は false か {{ weights, rarity, minScore }} で指定")
        return score
    weights = value.get("weights")
    if "weights" in value and not is_record(weights):
        problems.append(f"{at}.weights は {{ {'・'.join(DEFAULT_WEIGHTS)}: 重み }} で指定")
    for k, w in (weights if is_record(weights) else {}).items():
        if k not in DEFAULT_WEIGHTS:
            problems.append(f"{at}.weights.{k} は使用不可（{'・'.join(DEFAULT_WEIGHTS)}）")
        elif is_number(w) and math.isfinite(w) and w >= 0:
            score.weights[k] = float(w)
        else:
            problems.append(f"{at}.weights.{k} は 0 以上の数で指定")
    rarity = value.get("rarity")
    if "rarity" in value and not is_record(rarity):
        problems.append(f"{at}.rarity は {{ days, radiusKm, level }} で指定")
    if is_record(rarity):
        score.days = _number(rarity, "days", f"{at}.rarity", problems, score.days, 0.0)
        score.radius_km = _number(rarity, "radiusKm", f"{at}.rarity", problems, score.radius_km, 0.0)
        if "level" in rarity:
            level = rarity["level"]
            if is_number(level) and int(level) == level and level != 0:
                score.level = int(level)
            elif level is not None:
                problems.append(f"{at}.rarity.level は 1（最上位）からの階層、または -1（最下位）で指定")
    score.min_score = _number(value, "minScore", at, problems, 0.0, 0.0, 100.0)
    return score


#: The shortest polling interval (s): a shorter one would only load the service.
MIN_LIVE_SECONDS = 2.0


def live_settings_of(value: Any, at: str, problems: list[str]) -> LiveSettings:
    """`alertReports.live`: false (by hand only), seconds, or { seconds, days }."""
    live = LiveSettings()
    if value is False or value == 0:
        live.seconds = 0.0
        return live
    if value is True or value is None:
        return live
    if is_number(value) and not isinstance(value, bool):
        value = {"seconds": value}
    if not is_record(value):
        problems.append(f"{at} は false か秒数か {{ seconds, days }} で指定")
        return live
    seconds = _number(value, "seconds", at, problems, live.seconds, 0.0)
    live.seconds = 0.0 if seconds == 0 else max(MIN_LIVE_SECONDS, seconds)
    live.days = _number(value, "days", at, problems, live.days, 0.0)
    return live


def _addresses_of(value: Any, at: str, problems: list[str]) -> list[str]:
    """Mail addresses: a string (several split by , ; or spaces) or an array of them."""
    if value is None or value == "":
        return []
    items = [value] if isinstance(value, str) else value if isinstance(value, list) and all(isinstance(x, str) for x in value) else None
    if items is None:
        problems.append(f"{at} はメールアドレスの文字列か配列で指定")
        return []
    out = []
    for item in items:
        for a in re.split(r"[,;、\s]+", item):
            if not a:
                continue
            if _ADDRESS.match(a):
                out.append(a)
            else:
                problems.append(f"{at} の「{a}」はメールアドレス（name@example.jp の形）で指定")
    return list(dict.fromkeys(out))


def mail_settings_of(value: Any, at: str, problems: list[str]) -> Optional[MailSettings]:
    """`alertReports.mail`: true (no address, the default subject) or { to, cc, bcc, subject, header, footer, encoding, maxLength }."""
    if value is True:
        return MailSettings()
    if not is_record(value):
        problems.append(f"{at} は true か {{ to, cc, bcc, subject, header, footer, encoding, maxLength }} で指定")
        return None
    mail = MailSettings(to=_addresses_of(value.get("to"), f"{at}.to", problems), cc=_addresses_of(value.get("cc"), f"{at}.cc", problems),
                        bcc=_addresses_of(value.get("bcc"), f"{at}.bcc", problems))
    if "subject" in value:
        if isinstance(value["subject"], str):
            mail.subject = value["subject"]
        else:
            problems.append(f"{at}.subject は文字列で指定")
    mail.header = _lines_of(value.get("header"), f"{at}.header", problems)
    mail.footer = _lines_of(value.get("footer"), f"{at}.footer", problems)
    for key in ("subject", "header", "footer"):
        _check_places(getattr(mail, key), f"{at}.{key}", problems, MAIL_TIMES, MAIL_PLACES)
    if "encoding" in value:
        encoding = MAIL_ENCODINGS.get(str(value["encoding"]).lower())
        if encoding is None:
            problems.append(f"{at}.encoding は utf-8 か cp932（shift_jis）で指定")
        else:
            mail.encoding = encoding
    mail.max_length = int(_number(value, "maxLength", at, problems, DEFAULT_MAIL_LENGTH, MIN_MAIL_LENGTH))
    return mail


def alert_settings_of(value: Any, problems: list[str]) -> Optional[AlertSettings]:
    """`alertReports`; None when it cannot be used (no format)."""
    at = "alertReports"
    if not is_record(value):
        problems.append(f"{at} はオブジェクトで指定")
        return None
    settings = AlertSettings()
    raw = value.get("formats")
    if not isinstance(raw, list) or not raw:
        problems.append(f"{at}.formats はフォーマットの配列で指定")
        raw = []
    for i, v in enumerate(raw):
        f = alert_format_of(v, problems, f"{at}.formats[{i}]")
        if f is None:
            continue
        if any(x.name == f.name for x in settings.formats):
            problems.append(f"{at}.formats の name「{f.name}」が重複")
            continue
        settings.formats.append(f)
    if not settings.formats:
        return None
    default = value.get("default")
    if default is not None:
        if isinstance(default, str) and any(f.name == default.strip() for f in settings.formats):
            settings.default = default.strip()
        else:
            problems.append(f"{at}.default は formats の name のどれかで指定")
    settings.default = settings.default or settings.formats[0].name
    if "minConfidence" in value:
        if isinstance(value["minConfidence"], str):
            settings.min_confidence = value["minConfidence"].strip()
        else:
            problems.append(f"{at}.minConfidence は確度の名前で指定")
    settings.present_only = _bool(value, "presentOnly", at, problems, True)
    settings.notify_on_save = _bool(value, "notifyOnSave", at, problems, True)
    if "live" in value:
        settings.live = live_settings_of(value["live"], f"{at}.live", problems)
    if "mail" in value and value["mail"] not in (None, False):
        settings.mail = mail_settings_of(value["mail"], f"{at}.mail", problems)
    if "score" in value:
        settings.score = score_settings_of(value["score"], f"{at}.score", problems)
    if "rules" in value:
        settings.rules = esri_source_of(value["rules"], f"{at}.rules", DEFAULT_RULE_FIELDS, problems)
    if "geofences" in value:
        settings.geofences = esri_source_of(value["geofences"], f"{at}.geofences", DEFAULT_FENCE_FIELDS, problems)
    if "namedAreas" in value and value["namedAreas"] not in (None, False, ""):
        settings.named_areas = esri_source_of(value["namedAreas"], f"{at}.namedAreas", DEFAULT_PLACE_FIELDS, problems)
    if "countries" in value and value["countries"] not in (None, False, ""):
        settings.countries = esri_source_of(value["countries"], f"{at}.countries", DEFAULT_COUNTRY_FIELDS, problems)
    if "table" in value:
        settings.table = esri_source_of(value["table"], f"{at}.table", DEFAULT_LOG_FIELDS, problems, editable=True)
    for where, source, what, _key in object_keys(settings):
        if what in OBJECT_LAYERS and getattr(settings, OBJECT_LAYERS[what][0]) is None:
            problems.append(f"{at}.formats{where}: {source} は {OBJECT_LAYERS[what][1]}がないため常に空")
    return settings


def _fields_in(f: AlertField) -> Iterator[AlertField]:
    """A field, its parts and its fallback (and theirs)."""
    yield f
    for part in f.parts:
        yield from _fields_in(part)
    if f.fallback is not None:
        yield from _fields_in(f.fallback)


def object_keys(settings: AlertSettings, fixed: bool = False) -> list[tuple[str, str, str, str]]:
    """
    The values of what records are matched to that the formats write
    (`country.code`, `place.PREF_NAME`…), each once a format (or a column):
    (where — 「format」 or 「format」の columns.X —, source, object, key);
    `fixed` the fixed sources that are a role too (`place.en`: place, nameEn).
    """
    out: dict[tuple[str, str], tuple[str, str, str, str]] = {}
    for fmt in settings.formats:
        tops = [(f"「{fmt.name}」", f) for f in fmt.fields] + [(f"「{fmt.name}」の columns.{a}", f) for a, f in fmt.columns.items()]
        for where, top in tops:
            for f in _fields_in(top):
                keyed = _OBJECT_KEY.match(f.source or "") if f.source not in SOURCES else None
                if keyed:
                    out.setdefault((where, f.source), (where, f.source, *keyed.groups()))
                elif fixed and f.source in FIXED_ROLES:
                    out.setdefault((where, f.source), (where, f.source, *FIXED_ROLES[f.source]))
    return list(out.values())


def satellite_keys(settings: AlertSettings) -> list[tuple[str, str, str]]:
    """The formats' `satellite.<key>` (where, source, key), each once a format (or a column)."""
    return [(where, source, key) for where, source, what, key in object_keys(settings) if what == "satellite"]


def sensor_problems(settings: Optional[AlertSettings], satellite_catalogs: Sequence[Any]) -> list[str]:
    """What the settings file can not give the formats: `satellite.<key>` and `sensorKind` without a satellite catalog."""
    if settings is None or satellite_catalogs:
        return []
    out = [f"alertReports.formats{where}: {source} は satelliteCatalogs（衛星カタログ）がないため常に空"
           for where, source, _key in satellite_keys(settings)]
    for fmt in settings.formats:
        tops = [*fmt.fields, *fmt.columns.values()]
        used = [s for s in KIND_SOURCES if any(f.source == s for top in tops for f in _fields_in(top))]
        if used:
            out.append(f"alertReports.formats「{fmt.name}」: {'・'.join(used)} は satelliteCatalogs（衛星カタログ）がないため、"
                       "衛星名の文字（TerraSAR-X の SAR など）のみから判断")
    return out


def place_kind_uses(settings: AlertSettings) -> list[tuple[str, str]]:
    """The fields that take their places by kind (`placeKinds`), each once a format (or a column): (where, source)."""
    out: dict[tuple[str, str], None] = {}
    for fmt in settings.formats:
        tops = [(f"「{fmt.name}」", f) for f in fmt.fields] + [(f"「{fmt.name}」の columns.{a}", f) for a, f in fmt.columns.items()]
        for where, top in tops:
            for f in _fields_in(top):
                if f.place_kinds:
                    out.setdefault((where, f.source or ""), None)
    return list(out)


def level_key_problems(settings: AlertSettings, levels: Iterable[ConfidenceLevel]) -> list[str]:
    """`confidence.<key>` no 確度 level of the settings has (always written empty)."""
    extra = {k.lower() for level in levels for k in level.extra}
    return [f"alertReports.formats{where}: {source} は確度に「{key}」がないため常に空（{'・'.join(LEVEL_KEYS)} か確度に指定したキー）"
            for where, source, what, key in object_keys(settings)
            if what == "confidence" and key not in LEVEL_KEYS and key.lower() not in extra]


def layer_key_problems(settings: AlertSettings, layer_fields: dict[str, Iterable[str]]) -> list[str]:
    """
    `country.CODE`, `place.en`… whose layer has no attribute for it (written
    empty): `layer_fields` the attribute names of the layers read, by
    AlertSettings attribute (countries, named_areas, geofences, rules); the
    others are not checked. A key is a role (`en` nameEn) or an attribute name
    (any case), as attribute_of reads it; a fixed source (`place.en`) its role.
    """
    out = []
    for where, source, what, key in object_keys(settings, fixed=True):
        if what not in OBJECT_LAYERS:
            continue
        name, label = OBJECT_LAYERS[what]
        src = getattr(settings, name)
        if src is None or name not in layer_fields:
            continue
        names = list(layer_fields[name])
        roles = dict(src.fields)
        role = "nameEn" if key == "en" else key
        if role in roles:
            if roles[role] not in names:
                out.append(f"通報フォーマット{where}: {source} は {label}に {role} の属性「{roles[role]}」がないため空")
        elif not any(n.lower() == key.lower() for n in names):
            shown = "・".join(names[:12]) + ("…" if len(names) > 12 else "")
            out.append(f"通報フォーマット{where}: {source} は {label}に属性「{key}」がないため空（属性: {shown or 'なし'}）")
    named = settings.named_areas
    if named is not None and "named_areas" in layer_fields:
        kind = named.fields.get("kind", "")
        if kind not in layer_fields["named_areas"]:
            label = OBJECT_LAYERS["place"][1]
            out.extend(f"通報フォーマット{where}: {source} の placeKinds は {label}に kind（種類）の属性「{kind}」がないため常に空"
                       for where, source in place_kind_uses(settings))
    return out


# ---- reading the rules, the geofences and the log ------------------------------------------------


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def _active(v: Any) -> bool:
    if v is None or v == "":
        return True
    if v is False or (is_number(v) and v == 0):
        return False
    return not re.fullmatch(r"(0|false|no|off|いいえ|無効|停止)", _text(v), re.IGNORECASE)


def _yes(v: Any) -> bool:
    """A yes-or-no column (1, はい, true…); empty is no."""
    return v is not None and v != "" and _active(v)


def _degrees(v: Any) -> float:
    """PART_TURN_DEG: degrees (0–180); 0 when empty, not a number or not over 0."""
    if isinstance(v, str):
        try:
            v = float(v.strip().rstrip("°度")) if v.strip() else None
        except ValueError:
            v = None
    if not is_number(v) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
        return 0.0
    return min(180.0, float(v))


def _list(v: Any) -> list[str]:
    return [s.strip() for s in re.split(r"[,、，\n]", _text(v)) if s.strip()]


def weight_of(v: Any) -> float:
    """A WEIGHT value (0–1, clipped; a percent when over 1 and up to 100); 1 when empty or not a number."""
    if isinstance(v, str):
        try:
            v = float(v.strip().rstrip("%")) if v.strip() else None
        except ValueError:
            v = None
    if not is_number(v) or not math.isfinite(v):
        return 1.0
    v = float(v)
    if v > 1:
        v = v / 100
    return min(1.0, max(0.0, v))


#: What a rule's class and its 活動 are called now (ObservationBook.rule_now).
RuleNow = Callable[[str, list[str]], tuple[str, list[str]]]


def _as_said(kind: str, activities: list[str]) -> tuple[str, list[str]]:
    return kind, activities


def rules_of_rows(rows: Iterable[dict[str, Any]], fields: dict[str, str], now: RuleNow = _as_said) -> list[AlertRule]:
    """The active rules of the table's rows (attributes), their classes and 活動 as `now` says they are called."""
    out = []
    for a in rows:
        if fields["active"] in a and not _active(a.get(fields["active"])):
            continue
        kind, activities = now(_text(a.get(fields["kind"])), _list(a.get(fields["activities"])))
        out.append(AlertRule(
            kind=path_of(kind),
            activities=[] if "*" in activities else activities,
            min_confidence=_text(a.get(fields["minConfidence"])),
            area=_text(a.get(fields["area"])),
            note=_text(a.get(fields["note"])),
            weight=weight_of(a.get(fields["weight"])),
            part=_text(a.get(fields.get("part", ""))),
            part_states=_list(a.get(fields.get("partStates", ""))),
            part_change=_yes(a.get(fields.get("partChange", ""))),
            part_turn=_degrees(a.get(fields.get("partTurn", ""))),
            attributes=a, roles=fields,
        ))
    return out


def load_rules(client: EsriClient, source: EsriSource, token: Optional[str] = None, now: RuleNow = _as_said) -> list[AlertRule]:
    """
    The active rules of the rules table. `now` (ObservationBook.rule_now): a class renamed or merged, or a 活動 put with another, since a rule was
    written is still the rule's (it matched no record, and nobody was told: 2026-12-30).
    """
    rows = client.query_all(source.url, source.where or "1=1", token, geometry=False, limit=100_000)
    return rules_of_rows([f.get("attributes") or {} for f in rows], source.fields, now)


def load_geofences(client: EsriClient, source: EsriSource, token: Optional[str] = None) -> list[Geofence]:
    """The active geofences (polygons, WGS 84)."""
    out = []
    f = source.fields
    for feature in client.query_all(source.url, source.where or "1=1", token, limit=100_000):
        a = feature.get("attributes") or {}
        rings = (feature.get("geometry") or {}).get("rings") or []
        if not rings or (f["active"] in a and not _active(a.get(f["active"]))):
            continue
        out.append(Geofence(name=_text(a.get(f["name"])), rings=rings, weight=weight_of(a.get(f["weight"])),
                            name_en=_text(a.get(f["nameEn"])) if "nameEn" in f else "", attributes=a, roles=f))
    return out


def ring_size(rings: Sequence) -> float:
    """
    Roughly how large polygon rings are (km²): each ring on a plane, the
    longitudes scaled by the latitude's cosine; holes (the other winding) take off.
    """
    arrays = [a for a in (_points_of(r) for r in rings) if len(a)]
    if not arrays:
        return 0.0
    lat0 = math.radians(float(np.concatenate([a[:, 1] for a in arrays]).mean()))
    kx, ky = 111.32 * math.cos(lat0), 110.57
    total = 0.0
    for a in arrays:
        x, y = a[:, 0], a[:, 1]
        total += float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum()) / 2
    return abs(total) * kx * ky


def rings_box(rings: Sequence) -> tuple[float, float, float, float]:
    """The extent (west, south, east, north) of rings."""
    arrays = [a for a in (_points_of(r) for r in rings) if len(a)]
    if not arrays:
        return (0.0, 0.0, 0.0, 0.0)
    both = np.concatenate(arrays)
    return (float(both[:, 0].min()), float(both[:, 1].min()), float(both[:, 0].max()), float(both[:, 1].max()))


def _points_of(ring: Any) -> "np.ndarray":
    """A ring as an (n, 2) array of longitudes and latitudes (a list of points or an array already)."""
    try:
        a = np.asarray(ring, dtype=float)
    except (TypeError, ValueError):  # points of uneven lengths (some with z)
        a = np.asarray([[p[0], p[1]] for p in ring], dtype=float)
    return a.reshape(-1, a.shape[-1])[:, :2] if a.size else np.zeros((0, 2))


def _fast_ring(ring: Any) -> tuple:
    """A ring for `inside_fast`: its points (an array) and extent."""
    a = _points_of(ring)
    return a, (float(a[:, 0].min()), float(a[:, 1].min()), float(a[:, 0].max()), float(a[:, 1].max()))


def inside_fast(lon: float, lat: float, rings: Sequence[tuple]) -> bool:
    """
    `inside_rings` for rings made by `_fast_ring`: a ring whose extent does
    not hold the point crosses the point's ray an even number of times (or
    never), so it is skipped; the others are counted all at once (NumPy).
    """
    inside = False
    for a, b in rings:
        if not (b[0] <= lon <= b[2] and b[1] <= lat <= b[3]):
            continue
        x1, y1 = a[:, 0], a[:, 1]
        x2, y2 = np.roll(x1, -1), np.roll(y1, -1)
        cross = (y1 > lat) != (y2 > lat)
        if not cross.any():
            continue
        x1, y1, x2, y2 = x1[cross], y1[cross], x2[cross], y2[cross]
        if np.count_nonzero(lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1) % 2:
            inside = not inside
    return inside


def named_area_of(a: dict, rings: Sequence, fields: dict[str, str], interest_too: bool = False) -> Optional[NamedArea]:
    """
    A named area (or country) of a feature's attributes and rings (WGS 84);
    None without rings, without a name (nor a code), or not active, and an
    organisation's area of interest only (用途 関心地域: not a place name)
    unless `interest_too`.
    """
    def text(role: str) -> str:
        return _text(a.get(fields[role])) if role in fields else ""

    name, code = text("name"), text("code")
    if not len(rings) or not (name or code) or ("active" in fields and fields["active"] in a and not _active(a.get(fields["active"]))):
        return None
    if not interest_too and "use" in fields and area_use_of(a.get(fields["use"])) == USE_INTEREST:
        return None
    return NamedArea(name=name, rings=rings, kind=text("kind"), size=ring_size(rings), box=rings_box(rings), name_en=text("nameEn"),
                     kind_en=text("kindEn"), code=code, attributes=a, roles=fields)


def named_areas_of_features(features: Iterable[dict], fields: dict[str, str], interest_too: bool = False) -> list[NamedArea]:
    """
    The active named areas (or countries) of the layer's features (polygons,
    WGS 84); those without rings, or without a name (nor a code), left out,
    and the organisation's areas of interest only unless `interest_too`.
    """
    out = []
    for feature in features:
        area = named_area_of(feature.get("attributes") or {}, (feature.get("geometry") or {}).get("rings") or [], fields, interest_too)
        if area is not None:
            out.append(area)
    return out


_place_cache: dict[tuple, tuple[float, list[NamedArea]]] = {}
_place_lock = threading.Lock()


def load_named_areas(client: EsriClient, source: Optional[EsriSource], token: Optional[str] = None,
                     max_age: float = PLACE_CACHE_SECONDS, clock: Callable[[], float] = time.monotonic,
                     interest_too: bool = False) -> list[NamedArea]:
    """
    All the active named areas of the layer (polygons, WGS 84); read once and
    kept `max_age` seconds. Only for what needs every one of them (the names
    to choose from in the export's place filter, a request's area): the
    places of records are looked up in the cache of the squares they are in
    (place_cache.areas_at), without reading the whole layer. The
    organisation's areas of interest only (用途 関心地域) with `interest_too`
    (a request's area may be one; a record's place is not).
    """
    if source is None:
        return []
    key = (source.url, source.where, tuple(sorted(source.fields.items())), interest_too)
    now = clock()
    with _place_lock:
        hit = _place_cache.get(key)
    if hit is not None and now - hit[0] < max_age:
        return hit[1]
    rows = client.query_all(source.url, source.where or "1=1", token, limit=100_000)
    areas = named_areas_of_features(rows, source.fields, interest_too)
    with _place_lock:
        _place_cache[key] = (now, areas)
    return areas


def forget_named_areas() -> None:
    """Drops the named areas kept (read again next time), and those of the squares kept in memory (place_cache)."""
    with _place_lock:
        _place_cache.clear()
    from . import place_cache

    place_cache.PLACES.forget_memory()


def places_of(lon: float, lat: float, areas: Sequence[NamedArea]) -> list[NamedArea]:
    """The named areas a point is in, smallest first (same size: the layer's order)."""
    return sorted((a for a in areas if a.contains(lon, lat)), key=lambda a: a.size)


def name_places(items: Iterable[AlertItem], areas: Sequence[NamedArea], countries: Sequence[NamedArea] = (),
                levels: Sequence[ConfidenceLevel] = (), settings: Optional[AlertSettings] = None) -> None:
    """
    Sets each item's places and countries (those it is in, smallest first) and its 確度 in English; with `settings`
    the named areas and countries as far as its formats take the nearest too (`near_km`, `near_country_km`).
    """
    by_label = {c.label: c for c in levels}
    near_km, country_km = (settings.near_km, settings.near_country_km) if settings is not None else (0.0, 0.0)
    finder = NearFinder(areas, near_km) if areas and near_km > 0 else None
    abroad = NearFinder(countries, country_km) if countries and country_km > 0 else None
    for item in items:
        item.places = places_of(item.record.lon, item.record.lat, areas) if areas else []
        item.near = finder.of(item.record.lon, item.record.lat) if finder is not None else []
        item.countries = places_of(item.record.lon, item.record.lat, countries) if countries else []
        # (Countries have no kinds: one holding the record is always the one written. Their borders are long.)
        item.near_countries = abroad.of(item.record.lon, item.record.lat) if abroad is not None and not item.countries else []
        item.level = by_label.get(item.record.confidence)
        item.confidence_en = (item.level.en or "") if item.level else ""


def _names_en(fences: Iterable[Geofence]) -> list[str]:
    """The geofences' names in English (those that have one, each once)."""
    return list(dict.fromkeys(g.name_en for g in fences if g.name_en))


def _log_types(client: EsriClient, settings: AlertSettings, token: Optional[str]) -> dict[str, str]:
    table = settings.table
    types = client.layer(table.url, token, refresh=True).field_types
    if table.fields["obsId"] not in types:
        raise EsriError(f"通報の表に必要な項目なし（管理者に連絡: {table.fields['obsId']}）", code="E704")
    return types


def reported_ids(client: EsriClient, settings: AlertSettings, token: Optional[str] = None,
                 ids: Optional[Iterable[str]] = None) -> set[str]:
    """
    The ids of the records already reported (in any format, from the log
    table); with `ids`, only which of those (a few records just saved: the
    whole log is not read each time).
    """
    return set(reported_times(client, settings, token, ids))


def reported_times(client: EsriClient, settings: AlertSettings, token: Optional[str] = None,
                   ids: Optional[Iterable[str]] = None) -> dict[str, float]:
    """The records already reported, as reported_ids, with when each was reported last (ms; 0 when the log does not say)."""
    table = settings.table
    if table is None:
        return {}
    f = table.fields
    _log_types(client, settings, token)
    if ids is None:
        wheres = [table.where or "1=1"]
    else:
        wanted = sorted({i for i in ids if i})
        if not wanted:
            return {}
        wheres = [" AND ".join(f"({c})" for c in (table.where, f"{f['obsId']} IN ({', '.join(quote(i) for i in wanted[k:k + 100])})") if c)
                  for k in range(0, len(wanted), 100)]
    out: dict[str, float] = {}
    for where in wheres:
        rows = client.query_all(table.url, where, token, out_fields=f"{f['obsId']},{f['reportedAt']}", geometry=False, limit=1_000_000)
        for r in rows:
            a = r.get("attributes") or {}
            record_id = _text(a.get(f["obsId"]))
            if record_id:
                out[record_id] = max(out.get(record_id, 0), ms_of(a.get(f["reportedAt"])) or 0)
    return out


def corrected(o: Observation, reported_at: dict[str, float]) -> bool:
    """訂正: a record reported (`reported_at`: reported_times) and changed by a person since (修正日時 after the last report)."""
    at = reported_at.get(o.id)
    return bool(at) and o.updated_at is not None and o.updated_at > at


@dataclass
class LogRow:
    """A row of the log table: one record reported."""
    obs_id: str
    format: str = ""
    text: str = ""
    reported_at: Optional[int] = None
    reported_by: str = ""
    batch: str = ""
    oid: Optional[int] = None
    #: ITEM_TYPE: `buildingChange` when `obs_id` is a building's change (its CHANGE_ID), '' for a record.
    item_type: str = ""
    #: 機密区分 of the record when it was reported (SECURITY_LEVEL, 2026-12-23; '' its table's).
    level: str = ""

    @property
    def building_change(self) -> bool:
        return self.item_type == ITEM_BUILDING_CHANGE


def _log_row(a: dict[str, Any], f: dict[str, str], oid: str) -> LogRow:
    item = f.get("itemType") or DEFAULT_LOG_FIELDS["itemType"]
    return LogRow(
        obs_id=_text(a.get(f["obsId"])), format=_text(a.get(f["report"])), text=_text(a.get(f["text"])),
        reported_at=ms_of(a.get(f["reportedAt"])), reported_by=_text(a.get(f["reportedBy"])), batch=_text(a.get(f["batch"])),
        oid=int(a[oid]) if is_number(a.get(oid)) else None, item_type=_text(a.get(item)),
        level=classification.join(*(a.get(f.get(k) or DEFAULT_LOG_FIELDS[k]) for k in ("securityLevel", "securityCategory"))),
    )


@dataclass
class LogChanges:
    """What `poll_log` found: the rows added since, and the object ids no longer there."""
    added: list[LogRow]
    gone: set[int]
    #: Object ids of the rows now in the window (to pass as `known` next time).
    ids: set[int]


def poll_log(client: EsriClient, settings: AlertSettings, known: Iterable[int], since: Optional[float] = None,
             token: Optional[str] = None, limit: int = 2000) -> LogChanges:
    """
    The changes of the log table since a poll: one request for the object
    ids of the rows reported since `since` (all rows when None, or when the
    table has no time attribute), then the rows not `known` by their ids (so
    each poll moves only what changed; rows deleted are told by their ids).
    The first poll (nothing known) reads at most the `limit` newest rows.
    """
    table = settings.table
    if table is None:
        return LogChanges([], set(), set())
    info = client.layer(table.url, token)
    types = info.field_types
    f = table.fields
    if f["obsId"] not in types:
        raise EsriError(f"通報の表に必要な項目なし（管理者に連絡: {f['obsId']}）", code="E704")
    clauses = [table.where] if table.where else []
    if since is not None and f["reportedAt"] in types:
        clauses.append(f"{f['reportedAt']} >= {sql.timestamp(since)}")
    where = " AND ".join(f"({c})" for c in clauses) or "1=1"
    answer = client.ask(f"{table.url}/query", {"where": where, "returnIdsOnly": "true"}, token)
    ids = {int(i) for i in answer.get("objectIds") or [] if is_number(i)}
    known = set(known)
    new = sorted(ids - known, reverse=True)[:limit]
    size = max(1, min(500, info.max_record_count or 500))
    added: list[LogRow] = []
    oid = info.object_id_field
    for k in range(0, len(new), size):
        chunk = new[k:k + size]
        rows = client.ask(f"{table.url}/query", {"objectIds": ",".join(str(i) for i in chunk), "outFields": "*",
                                                 "returnGeometry": "false"}, token).get("features") or []
        added += [_log_row(r.get("attributes") or {}, f, oid) for r in rows]
    added.sort(key=lambda x: (-(x.reported_at or 0), -(x.oid or 0)))
    return LogChanges(added, known - ids, ids)


def load_log(client: EsriClient, settings: AlertSettings, start: Optional[float] = None, end: Optional[float] = None,
             token: Optional[str] = None, limit: int = 20_000) -> list[LogRow]:
    """The rows reported in a period (newest first; the whole log when the table has no time attribute)."""
    table = settings.table
    if table is None:
        return []
    types = _log_types(client, settings, token)
    f = table.fields
    oid = client.layer(table.url, token).object_id_field
    clauses = [table.where] if table.where else []
    if f["reportedAt"] in types:
        # UTC literals: the client shifts them for services keeping local times (time_zone.to_service).
        if start is not None:
            clauses.append(f"{f['reportedAt']} >= {sql.timestamp(start)}")
        if end is not None:
            clauses.append(f"{f['reportedAt']} <= {sql.timestamp(end)}")
    rows = client.query_all(table.url, " AND ".join(f"({c})" for c in clauses) or "1=1", token, geometry=False,
                            limit=limit, cut=True)
    out = [_log_row(r.get("attributes") or {}, f, oid) for r in rows]
    return sorted(out, key=lambda x: -(x.reported_at or 0))


def remove_log(client: EsriClient, settings: AlertSettings, rows: Sequence[LogRow], token: Optional[str] = None) -> int:
    """Deletes log rows (so their records can be reported again); how many were deleted."""
    table = settings.table
    ids = [r.oid for r in rows if r.oid is not None]
    if table is None or not ids:
        return 0
    results = client.delete_features(table.url, ids, token)
    failed = [r for r in results if not r.get("success")]
    if failed:
        raise EsriError(f"通報記録 {len(failed)} 件の削除をサーバーが拒否", code="E305", detail=(failed[0].get("error") or {}).get("description") or "")
    return len(ids)


# ---- choosing ---------------------------------------------------------------


def inside_rings(lon: float, lat: float, rings: Sequence) -> bool:
    """Whether a point is inside polygon rings (even-odd: holes are outside)."""
    inside = False
    for ring in rings:
        n = len(ring)
        for i in range(n):
            x1, y1 = ring[i][0], ring[i][1]
            x2, y2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                inside = not inside
    return inside


def at_least(label: str, least: str, levels: Sequence[ConfidenceLevel]) -> bool:
    """Whether 確度 `label` is `least` or surer (levels surest first); any when `least` is ''."""
    if not least:
        return True
    order = [c.label for c in levels]
    if least not in order:
        return label == least
    return label in order and order.index(label) <= order.index(least)


def rule_matches(rule: AlertRule, o: Observation, areas: list[str], levels: Sequence[ConfidenceLevel],
                 things: Optional["ThingRecords"] = None) -> bool:
    """
    Whether a record meets a rule (its class and below, activity, least 確度, geofence, movable parts: the
    thing's earlier records among `things`). The class is met by the record's kind or, while they are not
    settled, by one of its 候補の種別 (tsudo 2026-12-10: 「通報も候補で当てる」: あさぎり型 か むらさめ型 meets あさぎり型).
    """
    if rule.kind and not within(o.kind, rule.kind) and not candidates_meeting(rule, o):
        return False
    if rule.activities and o.activity not in rule.activities:
        return False
    if not at_least(o.confidence, rule.min_confidence, levels):
        return False
    if rule.area == "*" and not areas:
        return False
    if rule.area and rule.area != "*" and rule.area not in areas:
        return False
    return parts_met(rule, o, things) is not None


def candidates_meeting(rule: AlertRule, o: Observation) -> list[KindCandidate]:
    """Those of a record's 候補の種別 (not settled) that meet a rule's class its kind does not (none when it does)."""
    if not rule.kind or within(o.kind, rule.kind):
        return []
    return [c for c in open_candidates(o) if within(c.kind, rule.kind)]


def _when(o: Observation) -> tuple:
    return (o.image_time if o.image_time is not None else o.created_at or 0, o.created_at or 0)


class ThingRecords:
    """Each thing's living records, latest first (for what its parts were before a record)."""

    def __init__(self, records: Iterable[Observation] = ()):
        by: dict[str, dict[str, Observation]] = {}
        for x in records:
            if x.object_id and x.deleted_at is None and x.parts:
                by.setdefault(x.object_id, {})[x.id] = x
        self._by = {k: sorted(v.values(), key=_when, reverse=True) for k, v in by.items()}

    def before(self, o: Observation) -> Iterator[Observation]:
        """The thing's records before `o` (by image time, then 登録日時), latest first."""
        if not o.object_id:
            return
        t = _when(o)
        for x in self._by.get(o.object_id, ()):
            if x.id != o.id and _when(x) < t:
                yield x

    def earlier(self, o: Observation, p: PartValue, what: str) -> Optional[PartValue]:
        """The part as the thing's latest record before `o` that says its `what` (state, angle) said it."""
        for x in self.before(o):
            for v in x.parts:
                if ((p.part_id and v.part_id == p.part_id) or v.name == p.name) and getattr(v, what) not in (None, ""):
                    return v
        return None


def parts_met(rule: AlertRule, o: Observation, things: Optional[ThingRecords] = None) -> Optional[list[str]]:
    """
    What of a record's movable parts meets a rule's conditions of parts (「ブーム 伏せ→起立」, 「ブーム 起立」);
    [] when the rule asks nothing of parts, None when no part meets them.
    """
    if not rule.asks_parts:
        return []
    out = []
    for p in o.parts:
        if rule.part and p.name != rule.part:
            continue
        if (rule.part_states or rule.part_change) and not p.state:
            continue
        if rule.part_states and p.state not in rule.part_states:
            continue
        if rule.part_turn > 0 and p.angle is None:
            continue
        bits = []
        if rule.part_change:
            was = things.earlier(o, p, "state") if things else None
            if was is None or was.state == p.state:
                continue
            bits.append(f"{was.state}→{p.state}")
        if rule.part_turn > 0:
            was = things.earlier(o, p, "angle") if things else None
            if was is None or turned(was.angle, p.angle) < rule.part_turn:
                continue
            bits.append(f"角度 {angle_text(was.angle)}→{angle_text(p.angle)}")
        out.append(f"{p.name} {'・'.join(bits)}" if bits else value_text(p))
    return out or None


def earlier_query(records: Sequence[Observation], rules: Optional[Sequence[AlertRule]]):
    """
    What a shared store is asked for when a rule asks how a part was before (PART_CHANGE, PART_TURN_DEG): the
    living records of the things of the records with parts, up to the latest of them; None when no rule asks.
    """
    from .scope import RecordQuery

    if not rules or not any(r.asks_earlier for r in rules):
        return None
    ids = tuple(dict.fromkeys(o.object_id for o in records if o.object_id and o.parts and o.deleted_at is None))
    if not ids:
        return None
    return RecordQuery(object_ids=ids, end=max(_when(o)[0] for o in records if o.object_id in ids), living=True)


def select(
    records: Iterable[Observation],
    settings: AlertSettings,
    rules: Optional[list[AlertRule]] = None,
    fences: Sequence[Geofence] = (),
    levels: Sequence[ConfidenceLevel] = (),
    reported: Iterable[str] = (),
    start: Optional[float] = None,
    end: Optional[float] = None,
    by: str = "created",
    history: Optional[Iterable[Observation]] = None,
    named: Sequence[NamedArea] = (),
    countries: Sequence[NamedArea] = (),
    earlier: Iterable[Observation] = (),
    reported_at: Optional[dict[str, float]] = None,
) -> list[AlertItem]:
    """
    The notable records: living ones of the period (`by` 登録日時 `created`
    or 撮像日時 `imageTime`), meeting the fixed conditions and one
    of the rules (every record when there is no rules table: `rules` None),
    and not reported yet; highest score first (`settings.score`; the rarity
    counted among `history`, the records themselves when None), else in
    image time order. Each is given its places among the named areas `named`
    and its country among `countries`. What a thing's parts were before is
    read among the records, `history` and `earlier` (earlier_query).
    With `reported_at` (reported_times), a record reported and changed since
    is taken again as a 訂正 (marked: `correction`) when it was changed in
    the period, whatever its 登録日時 or 撮像日時.
    """
    records = list(records)
    history = None if history is None else list(history)
    things = ThingRecords([*records, *(history or ()), *earlier]) if rules and any(r.asks_earlier for r in rules) else None
    done = set(reported)
    out = []
    for o in records:
        fixed = reported_at is not None and corrected(o, reported_at)
        if o.deleted_at is not None or o.id in done and not fixed:
            continue
        if settings.present_only and not o.present or o.unseen:
            # 不可: nothing was seen there to report.
            continue
        if not at_least(o.confidence, settings.min_confidence, levels):
            continue
        t = o.updated_at if fixed and o.id in done else o.image_time if by == "imageTime" else o.created_at
        if (start is not None or end is not None) and t is None:
            continue
        if (start is not None and t < start) or (end is not None and t > end):
            continue
        inside = [g for g in fences if inside_rings(o.lon, o.lat, g.rings)]
        areas = list(dict.fromkeys(g.name for g in inside))
        area_weight = max((g.weight for g in inside), default=0.0) if fences else None
        if rules is None:
            out.append(AlertItem(o, areas, [], area_weight=area_weight, areas_en=_names_en(inside), fences=inside, correction=fixed))
            continue
        met = [r for r in rules if rule_matches(r, o, areas, levels, things)]
        if met:
            said = [x for r in met for x in parts_met(r, o, things) or ()]
            by_candidates = [] if any(r.kind and within(o.kind, r.kind) or not r.kind for r in met) else \
                list(dict.fromkeys(x for r in met for x in candidates_meeting(r, o)))
            out.append(AlertItem(o, areas, list(dict.fromkeys(r.note for r in met if r.note)), area_weight=area_weight,
                                 rule_weight=max(r.weight for r in met), areas_en=_names_en(inside), fences=inside, met=met,
                                 parts_met=list(dict.fromkeys(said)), correction=fixed, candidates_met=by_candidates))
    out.sort(key=_time_key)
    name_places(out, named, countries, levels, settings)
    if settings.score is None:
        return out
    score_items(out, settings.score, levels, records if history is None else history)
    return ranked([i for i in out if i.score >= settings.score.min_score])


def _time_key(i: AlertItem) -> tuple:
    o = i.record
    return (o.image_time if o.image_time is not None else o.created_at, o.created_at)


def ranked(items: Iterable[AlertItem]) -> list[AlertItem]:
    """Highest score first (then image time order); the ones not scored last, in time order."""
    return sorted(items, key=lambda i: (i.score is None, -(i.score or 0.0), *_time_key(i)))


# ---- the importance score ----------------------------------------------------------


def confidence_part(label: str, levels: Sequence[ConfidenceLevel]) -> Optional[float]:
    """Where a 確度 stands among the levels (surest first): 1 the surest, 0 the least or unknown; None with no levels."""
    order = [c.label for c in levels]
    if not order:
        return None
    if label not in order:
        return 0.0
    return 1.0 if len(order) == 1 else 1 - order.index(label) / (len(order) - 1)


def _same_kind(path: list[str], level: Optional[int]) -> list[str]:
    if level is None:
        return path
    n = level if level > 0 else len(path) + level + 1
    return path[:max(1, n)]


def similar_count(o: Observation, history: Sequence[Observation], score: ScoreSettings) -> int:
    """The living records of the same class (to `score.level`) within the radius in the days before `o` (itself not counted)."""
    t = o.image_time if o.image_time is not None else o.created_at
    if t is None:
        return 0
    kind = _same_kind(path_of(o.kind), score.level)
    window = score.days * 86_400_000
    n = 0
    for x in history:
        if x.id == o.id or x.deleted_at is not None or not x.present:
            continue
        tx = x.image_time if x.image_time is not None else x.created_at
        if tx is None or tx > t or tx < t - window:
            continue
        if kind and path_of(x.kind)[:len(kind)] != kind:
            continue
        if score.radius_km > 0 and get_distance((o.lon, o.lat), (x.lon, x.lat)) > score.radius_km * 1000:
            continue
        n += 1
    return n


def history_query(records: Sequence[Observation], score: Optional[ScoreSettings]):
    """
    What a shared store is asked for the rarity of some records (similar_count):
    the living records of the `days` before them, around them (`radius_km`);
    None when the rarity is not counted or there is nothing to count it for.
    """
    from .scope import RecordQuery, grown

    times = [o.image_time if o.image_time is not None else o.created_at for o in records]
    times = [t for t in times if t is not None]
    if score is None or score.weights.get("rarity", 0) <= 0 or not times:
        return None
    box = None
    if score.radius_km > 0:
        box = grown((min(o.lon for o in records), min(o.lat for o in records), max(o.lon for o in records), max(o.lat for o in records)),
                    score.radius_km * 1000)
    return RecordQuery(start=min(times) - score.days * 86_400_000, end=max(times), box=box, living=True)


def score_items(items: Sequence[AlertItem], score: ScoreSettings, levels: Sequence[ConfidenceLevel] = (),
                history: Iterable[Observation] = ()) -> None:
    """
    Sets each item's score: 100 × the weighted mean of its parts (確度, place,
    rule, rarity = 1 / (1 + similar records)); a part with nothing to
    measure (no levels, no geofences, no rules table) is left out of the mean.
    """
    history = list(history)
    for item in items:
        item.similar = similar_count(item.record, history, score) if score.weights.get("rarity", 0) > 0 else 0
        parts = {
            "confidence": confidence_part(item.record.confidence, levels),
            "area": item.area_weight,
            "rule": item.rule_weight,
            "rarity": 1 / (1 + item.similar),
        }
        item.parts = {k: v for k, v in parts.items() if v is not None}
        total = sum(score.weights.get(k, 0.0) for k in item.parts)
        item.score = round(100 * sum(score.weights.get(k, 0.0) * v for k, v in item.parts.items()) / total, 1) if total > 0 else 0.0


def score_note(item: AlertItem) -> str:
    """The score's parts as text (確度 100・場所 50・条件 100・希少度 33（類似 2 件）)."""
    if item.score is None:
        return ""
    text = "・".join(f"{SCORE_PARTS[k]} {round(v * 100)}" for k, v in item.parts.items())
    return text + (f"（類似 {item.similar} 件）" if "rarity" in item.parts else "")


# ---- writing ---------------------------------------------------------------


@dataclass
class Moment:
    """When and by whom a report is made."""
    now: float
    user: str = ""
    count: int = 0
    #: How the classes are called by themselves (ObservationBook.class_names).
    names: ClassNames = OWN_NAMES


def uses_source(report: AlertFormat, source: str) -> bool:
    """Whether a format writes `source` anywhere (its fields, their parts and fallbacks, its log columns)."""
    def walk(f: Optional[AlertField]) -> bool:
        return f is not None and (f.source == source or any(walk(p) for p in f.parts) or walk(f.fallback))

    return any(walk(f) for f in [*report.fields, *report.columns.values()])


def places_for(f: AlertField, item: AlertItem) -> tuple[list[NamedArea], Optional[NearArea]]:
    """
    A field's named areas of the record: those holding it (of the field's kinds), smallest first; when none does,
    the nearest one up to the field's `nearKm`, which the second value is then (None for one holding it, or none).
    """
    places = of_kinds(item.places, f.place_kinds)
    if places or not f.near_km:
        return places, None
    kinds = {k.casefold() for k in f.place_kinds}
    near = next((n for n in item.near if n.km <= f.near_km and (not kinds or n.area.kind.casefold() in kinds)), None)
    return ([near.area], near) if near is not None else ([], None)


def country_for(f: AlertField, item: AlertItem) -> tuple[Optional[NamedArea], Optional[NearArea]]:
    """A field's country of the record, as places_for: the smallest holding it, else the nearest up to the field's `nearKm`."""
    if item.countries or not f.near_km:
        return (item.countries[0] if item.countries else None), None
    near = next((n for n in item.near_countries if n.km <= f.near_km), None)
    return (near.area, near) if near is not None else (None, None)


def raw_value(f: AlertField, item: AlertItem, index: int, report: AlertFormat, at: Moment) -> Any:
    """A field's value before it is written (times ms, numbers float; the names of a list joined)."""
    o = item.record
    s = f.source
    if s == "kind":
        path = path_of(o.kind)
        if f.level is None:
            return kind_of(path)
        i = f.level - 1 if f.level > 0 else len(path) + f.level
        return path[i] if 0 <= i < len(path) else ""

    def joined(names: Iterable[str]) -> str:
        sep = f.join if f.join is not None else ", " if _english(s or "") else "・"
        return sep.join(dict.fromkeys(n for n in names if n))

    places, country = places_for(f, item)[0], country_for(f, item)[0]
    keyed = _OBJECT_KEY.match(s or "") if s not in SOURCES else None
    if keyed:
        what, key = keyed.groups()
        found = {"country": [country] if country is not None else [], "place": places[:1], "places": places, "area": item.fences,
                 "rule": item.met, "confidence": [item.level] if item.level else [],
                 "satellite": item.sensor.rows if item.sensor is not None else []}[what]
        if what not in LIST_OBJECTS:
            return attribute_of(found[0], key) if found else None
        values = [v for v in (attribute_of(x, key) for x in found) if v is not None and v != ""]
        if len(values) == 1:
            return values[0]  # one: as it is (a number stays a number)
        return joined(to_fixed(v, f.digits) if f.digits is not None and is_number(v) and not isinstance(v, bool) and math.isfinite(v)
                      else js_string(v).strip() for v in values)
    place = places[0] if places else None
    sensor = item.sensor
    n = item.change
    c = n.change if n is not None else None
    return {
        "id": o.id, "imageId": o.image_id, "imageName": o.image_name, "imageTime": o.image_time, "objectId": o.object_id,
        "objectName": o.object_name, "objectTitle": at.names.thing(o), "activity": o.activity, "present": o.present, "confidence": o.confidence,
        "note": o.note, "lon": o.lon, "lat": o.lat, "length": o.length, "heading": o.heading, "width": o.width,
        "recordedBy": o.recorded_by, "updatedBy": o.updated_by, "created": o.created_at, "updated": o.updated_at,
        "satellite": o.satellite or (sensor.satellite if sensor is not None else ""), "quantity": quantity_of(o) or None,
        "sensorKind": sensor.kind if sensor is not None else "", "sensorKind.en": sensor.en if sensor is not None else "",
        "aiSource": o.ai.source if o.ai else "", "aiLayer": o.ai.layer if o.ai else "", "aiResultId": o.ai.result_id if o.ai else "",
        "aiScore": o.ai.score if o.ai else None, "aiModel": o.ai.model if o.ai else "", "aiDetectedAt": o.ai.detected_at if o.ai else None,
        "aiContinuation": o.ai.continuation if o.ai else "", "area": joined(item.areas), "rule": joined(item.rules), "report": report.name, "reportedAt": at.now,
        "reportedBy": at.user, "index": index + 1, "count": at.count, "manual": item.manual, "score": item.score,
        "similar": item.similar if item.score is not None else None,
        "place": place.name if place else "", "placeKind": place.kind if place else "",
        "places": joined(a.name for a in places),
        "country": country.code if country else "", "countryName": country.name if country else "",
        "confidence.en": item.confidence_en, "area.en": joined(item.areas_en),
        "place.en": place.name_en if place else "", "placeKind.en": place.kind_en if place else "",
        "places.en": joined(a.name_en for a in places), "countryName.en": country.name_en if country else "",
        "note.en": item.note_en,
        "reviewState": o.review_state, "unconfirmed": UNCONFIRMED if unconfirmed(o) else "",
        "correction": report.correction_text if item.correction else "",
        "item": ITEM_NAMES.get(item.item_type, ""), "buildingId": c.building if c is not None else o.building_id,
        "buildingName": n.label if n is not None else "", "stateBefore": c.old if c is not None else "",
        "stateAfter": c.new if c is not None else "", "changeSource": c.source if c is not None else "",
        "parts": values_text(o.parts) if n is None else "", "partsMet": joined(item.parts_met),
        # The kind (同定) is the one reported; its candidates only while they may still be one of them.
        "candidates": joined(at.names.candidate(c) for c in open_candidates(o)), "candidateState": candidate_state(o),
        "candidatesMet": joined(at.names.candidate(c) for c in item.candidates_met), "securityLevel": item_level(item, "name", "level"),
        "securityLevel.en": item_level(item, "en", "level"), "securityLevel.code": item_level(item, "code", "level"),
        "securityCategory": item_level(item, "name", "category"), "securityCategory.en": item_level(item, "en", "category"),
        "securityCategory.code": item_level(item, "code", "category"),
    }.get(s or "")


def _english(source: str) -> bool:
    """Whether a source names something in English (`.en`, `…En`, `…_EN`): its list is joined by ", "."""
    key = source.rsplit(".", 1)[-1]
    return "." in source and (key == "en" or key.endswith("En") or key.upper().endswith("_EN"))


def attribute_of(thing: Any, key: str) -> Any:
    """
    A value of what a record was matched to (a country, a named area, a
    geofence, a rule, a 確度 level, a satellite catalog's row) by key: `en` for its English name, a
    role of the settings' `fields` (`code`, `name`, `nameEn`, `kind`…), else
    an attribute of its layer by name (any case; a 確度 level: a key the
    settings give it). None when it has none.
    """
    if thing is None:
        return None
    if isinstance(thing, ConfidenceLevel):
        own = {"label": thing.label, "name": thing.label, "en": thing.en, "nameEn": thing.en, "note": thing.note, "color": thing.color}
        if key in own:
            return own[key]
        extra = thing.extra
        return extra[key] if key in extra else next((v for k, v in extra.items() if k.lower() == key.lower()), None)
    key = "nameEn" if key == "en" else key
    roles, attributes = thing.roles, thing.attributes
    if key in roles:
        # A role (as read: a weight a number…); one the layer's settings do not have (a named area's code) is an attribute name.
        own = thing.values()
        return own[key] if key in own else attributes.get(roles[key])
    if key in attributes:
        return attributes[key]
    return next((v for k, v in attributes.items() if k.lower() == key.lower()), None)


def _own_value(f: AlertField, item: AlertItem, index: int, report: AlertFormat, at: Moment) -> tuple[Any, str]:
    """A field's value and its text (`prefix`, `suffix` around it), before its `fallback` and `empty`."""
    if f.parts:
        texts = [t for t in (written(p, item, index, report, at) for p in f.parts) if t != ""]
        text = (DEFAULT_JOIN if f.join is None else f.join).join(texts)
        return text, f.prefix + text + f.suffix if text != "" else ""
    v = raw_value(f, item, index, report, at)
    if f.source in TIME_SOURCES:
        text = "" if v is None else js_string(format_time(v, f.format or report.date_format, f.time_zone or report.time_zone))
    elif f.source in ANGLE_SOURCES and f.format:
        text = "" if v is None or not math.isfinite(v) else format_angle(v, f.source, f.format, f.digits)
    elif f.source in NUMBER_SOURCES or (is_number(v) and not isinstance(v, bool) and f.digits is not None):
        text = "" if v is None or not math.isfinite(v) else (to_fixed(v, f.digits) if f.digits is not None else js_string(v))
    elif f.source == "present":
        text = "あり" if v else "なし"
    elif f.source == "manual":
        text = MANUAL_RULE if v else ""
    else:
        text = "" if v is None else js_string(v)
    if f.map:
        key = js_string(v).lower() if isinstance(v, bool) else text
        text = f.map.get(key, f.map.get(text, text))
    return v, f.prefix + text + f.suffix if text != "" else ""


def value_of(f: AlertField, item: AlertItem, index: int, report: AlertFormat, at: Moment) -> tuple[Any, str]:
    """
    A field's value (for an attribute that is not text) and its text: its
    own, else its `fallback`'s (and so on), else its `empty` text.
    """
    if f.source is None and not f.parts:
        return f.text, f.text or ""
    v, text = _own_value(f, item, index, report, at)
    if text != "":
        return v, text
    if f.fallback is not None:
        fv, fallback = value_of(f.fallback, item, index, report, at)
        if fallback != "":
            return fv, fallback
    return v, f.empty


def written(f: AlertField, item: AlertItem, index: int, report: AlertFormat, at: Moment) -> str:
    """A field as text."""
    return value_of(f, item, index, report, at)[1]


def near_in(item: AlertItem, report: AlertFormat, at: Moment) -> list[NearArea]:
    """
    The named areas a format writes of a record that is not in them (`nearKm`), in its line or its columns of the log,
    each once: the line does not tell them from those holding it, so the screen 通報 is made on does.
    """
    return _near_used(item, report, at, names_places, places_for)


def near_countries_in(item: AlertItem, report: AlertFormat, at: Moment) -> list[NearArea]:
    """The same of the countries: said on the screen, but not coloured (tsudo, 2026-12-28: a ship is outside the land of any)."""
    return _near_used(item, report, at, names_country, country_for)


def _near_used(item: AlertItem, report: AlertFormat, at: Moment, names: Callable[[Any], bool],
               found: Callable[[AlertField, AlertItem], tuple[Any, Optional[NearArea]]]) -> list[NearArea]:
    """What the fields that name (`names`) an area write of the nearest ones (`found`: the area, and how near it is)."""
    def used(f: AlertField) -> Iterator[NearArea]:
        if f.source is None and not f.parts:
            return
        if _own_value(f, item, 0, report, at)[1] == "":
            if f.fallback is not None:
                yield from used(f.fallback)
        elif f.parts:
            for part in f.parts:
                yield from used(part)
        elif names(f.source):
            near = found(f, item)[1]
            if near is not None:
                yield near

    out: list[NearArea] = []
    for top in (*report.fields, *report.columns.values()):
        out.extend(n for n in used(top) if not any(n is o for o in out))
    return out


def escaped(text: str, report: AlertFormat) -> str:
    """A value without the delimiter or line breaks in it."""
    text = re.sub(r"\r\n|\r|\n", report.escape, text)
    return text.replace(report.delimiter, report.escape) if report.delimiter else text


def line_of(item: AlertItem, index: int, report: AlertFormat, at: Moment) -> str:
    """A record's line (the fields `omitEmpty` that are empty left out, with their delimiter)."""
    values = ((f, written(f, item, index, report, at)) for f in report.fields)
    return report.delimiter.join(escaped(text, report) for f, text in values if text != "" or not f.omit_empty)


_PLACE = re.compile(r"\{(\w+)([:@][^}]*)?\}")


def _place_parts(rest: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """A place's format and time zone from what follows its name: `:format`, `@zone`, `:format@zone`."""
    if not rest:
        return None, None
    if rest[0] == "@":
        return None, rest[1:].strip()
    body = rest[1:]
    if "@" in body:
        fmt, zone = body.rsplit("@", 1)
        return fmt or None, zone.strip()
    return body or None, None


def fill(template: str, report: AlertFormat, at: Moment, extra: Optional[dict[str, str]] = None,
         times: Optional[dict[str, Optional[float]]] = None) -> str:
    """
    A header, footer or file path with its places filled: `{name}`,
    `{count}`, `{user}`, `{date}` (now by dateFormat), `{now:%Y%m%d}` (now
    by its own format), in the report's time zone or the one after `@`
    (`{now:%H:%M@UTC}`, `{date@+09:00}`); unknown places stay as written.
    `times`: more places written as times (ms; None writes nothing).
    """
    times = times or {}

    def one(m: re.Match) -> str:
        key = m.group(1)
        fmt, zone_text = _place_parts(m.group(2))
        if key in ("now", "date") or key in times:
            zone = report.time_zone if zone_text is None else parse_time_zone(zone_text)
            if zone is None:
                return m.group(0)
            when = at.now if key in ("now", "date") else times[key]
            return "" if when is None else js_string(format_time(when, fmt or report.date_format, zone))
        values = {"name": report.name, "count": str(at.count), "user": at.user, **(extra or {})}
        return values[key] if key in values and not (m.group(2) or "").startswith("@") else m.group(0)

    return _PLACE.sub(one, template)


def report_text(lines: Sequence[str], report: AlertFormat, at: Moment) -> str:
    """The whole text: the header, a line per record, the footer (each ending in the report's newline)."""
    parts = []
    if report.header:
        parts += fill(report.header, report, at).split("\n")
    parts += list(lines)
    if report.footer:
        parts += fill(report.footer, report, at).split("\n")
    return "".join(p + report.newline for p in parts)


def build_lines(items: Sequence[AlertItem], report: AlertFormat, at: Moment) -> list[str]:
    """Each item's line."""
    return [line_of(item, i, report, at) for i, item in enumerate(items)]


def item_level(item: "AlertItem", words: str = "", part: str = "") -> str:
    """
    機密区分 of what is reported: the record's (never below its table's); a building's change: its tables'. In `words`
    (`Marking.said`, its `part`), else as it is kept (`Marking.value`).
    """
    if item.item_type == ITEM_BUILDING_CHANGE:
        level = classification.current().of_tables("TBL_BUILDING", "TBL_BUILDING_CHANGE")
        return "" if level is None else level.said(words, part) if words else level.value
    if not words:
        return classification.kept("TBL_OBSERVATION", item.record.level)
    return classification.own("TBL_OBSERVATION", item.record.level, words, part)


def new_batch() -> str:
    """The id of one 通報 (BATCH_ID): written again with it, its rows that went in are not added twice (write_log_again)."""
    return str(uuid.uuid4())


def write_log_again(client: EsriClient, settings: AlertSettings, report: AlertFormat, items: Sequence[AlertItem], lines: Sequence[str],
                    at: Moment, batch: str, token: Optional[str] = None) -> int:
    """
    A 通報 whose log rows did not all go in (or whose answer was lost)
    written again: the records with a row of its batch already left out (by
    the records reported, when the table keeps no batch); how many rows it has.
    """
    table = settings.table
    if table is None or not items:
        return 0
    f = table.fields
    types = _log_types(client, settings, token)
    ids = [i.record.id for i in items]
    if f["batch"] in types:
        where = " AND ".join(f"({c})" for c in (table.where, f"{f['batch']} = {quote(batch)}") if c)
        rows = client.query_all(table.url, where, token, out_fields=f["obsId"], geometry=False, limit=1_000_000)
        there = {_text((r.get("attributes") or {}).get(f["obsId"])) for r in rows}
    else:
        there = reported_ids(client, settings, token, ids=ids)
    rest = [(item, line) for item, line in zip(items, lines) if item.record.id not in there]
    added = write_log(client, settings, report, [i for i, _l in rest], [line for _i, line in rest], at, token, batch=batch)
    return len(items) - len(rest) + added


def write_log(client: EsriClient, settings: AlertSettings, report: AlertFormat, items: Sequence[AlertItem], lines: Sequence[str], at: Moment,
              token: Optional[str] = None, batch: Optional[str] = None) -> int:
    """Adds a row per record to the Esri log table (`batch`: the 通報's id, new_batch); the rows added (an EsriError if any failed)."""
    table = settings.table
    if table is None or not items:
        return 0
    types = _log_types(client, settings, token)
    f = table.fields
    batch = batch or new_batch()
    adds = []
    for i, (item, line) in enumerate(zip(items, lines)):
        values: dict[str, Any] = {
            f["obsId"]: item.record.id, f["report"]: report.name, f["text"]: line, f["reportedAt"]: int(at.now),
            f["reportedBy"]: at.user, f["batch"]: batch, f["manual"]: 1 if item.manual else 0,
            f.get("itemType") or DEFAULT_LOG_FIELDS["itemType"]: item.item_type or None,
            **dict(zip((f.get(k) or DEFAULT_LOG_FIELDS[k] for k in ("securityLevel", "securityCategory")), classification.cells(item_level(item)))),
        }
        for attr, col in report.columns.items():
            raw, text = value_of(col, item, i, report, at)
            values[attr] = text if types.get(attr) == "esriFieldTypeString" else raw
        adds.append({"attributes": {k: fit_value(v, types[k]) for k, v in values.items() if k in types}})
    added = 0
    failures: list[str] = []
    for start in range(0, len(adds), 200):
        result = client.apply_edits(table.url, adds[start:start + 200], token=token)
        for r in result.add_results:
            if r.get("success"):
                added += 1
            else:
                failures.append((r.get("error") or {}).get("description") or "追加失敗")
    if failures:
        raise EsriError(f"{len(failures)} 件をサーバーが拒否（{added} 件は追加済み）", code="E305", detail=failures[0])
    return added


def file_path(report: AlertFormat, at: Moment) -> str:
    """The file the text goes to, its places filled."""
    return fill(report.file.path, report, at) if report.file else ""


def write_file(text: str, report: AlertFormat, at: Moment, opener: Callable = open) -> tuple[str, bool]:
    """
    Writes (or appends) the text to the report's file: its path, and True when
    characters the file's encoding cannot hold (cp932: —, é, emoji…) became ?.
    """
    if report.file is None:
        return "", False
    path = file_path(report, at)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    text, replaced = encodable(text, report.file.encoding)
    with opener(path, "a" if report.file.append else "w", encoding=report.file.encoding, newline="") as out:
        out.write(text)
    return path, replaced

