"""
地上局・下ろせる衛星とシステム・処理の工程 (tsudo, 2026-12-25: 「地上局に関する情報を増強したいから、SDEテーブルに
移そうか　下ろせる衛星やシステムを指定したり、その関係から入手時間のシミュレーションしたりしたい」「画像化処理とか、
システム間転送の検疫処理…フェーズを登録できるといいな」; design doc 「地上局の表と入手時間の試算」, chosen as written).

Three Esri tables, which the settings file's `groundStations` only names (data that changes stays out of it):

- TBL_GROUND_STATION (points): one row per station, its id (GS-000001), name, 運用者 and the lowest elevation it
  receives at;
- TBL_GROUND_STATION_LINK: one row per station and satellite (SAT_ID) or system (`requestExports[].system`) that can
  send its pictures down there, with the minutes the reception takes (RECEIVE_MIN), and, for a satellite without a TLE
  (whose passes cannot be calculated), the minutes from the imaging to the reception (WAIT_MIN, WAIT_LONG_MIN);
- TBL_PROCESS_STEP: one row per step between the reception and the registration in the image catalog (画像化処理,
  システム間転送, 検疫…): its order, what it is for (a satellite, a system, a station, a kind; an empty column: all of
  them), its usual and longer minutes, and its working hours.

The minutes are what a person registered (tsudo: 「統計取るのはこっちでやるよ」): MIKAGE only reads them. The tables are
edited with tools/satellite_editor.html.

Which stations a satellite uses (`DownlinkNetwork.links_of`): its own rows when it has any, else its system's (tsudo:
「同じシステムでも衛星ごとに地上局選べる？」: the system's rows are what a satellite without its own takes). Which steps
its pictures go through (`steps_of`): those that fit it, and of several of one name the one that says the most about it
(検疫 for every satellite, 検疫 for one system: the second for that system); a step of 0 minutes is one it does not go
through. When the pictures arrive, from these: core/plan/delivery.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

from ..esri import EsriClient, EsriError
from ..sources import EsriSource, esri_source_of
from ..util import clock_minutes, clock_text, is_number, is_record, js_string
from .names import plain

#: The attributes by role: the stations', the links' and the steps'.
DEFAULT_STATION_FIELDS = {
    "id": "STATION_ID", "name": "STATION_NAME", "operator": "OPERATOR_NAME", "minElevation": "MIN_ELEVATION", "note": "NOTE",
}
DEFAULT_STATION_LINK_FIELDS = {
    "id": "LINK_ID", "station": "STATION_ID", "satellite": "SAT_ID", "system": "SYSTEM_NAME", "receive": "RECEIVE_MIN",
    "wait": "WAIT_MIN", "waitLong": "WAIT_LONG_MIN", "note": "NOTE",
}
DEFAULT_STEP_FIELDS = {
    "id": "STEP_ID", "name": "STEP_NAME", "order": "STEP_ORDER", "satellite": "SAT_ID", "system": "SYSTEM_NAME",
    "station": "STATION_ID", "kind": "SENSOR_TYPE", "typical": "TYPICAL_MIN", "long": "LONG_MIN", "from": "TIME_FROM",
    "to": "TIME_TO", "weekdays": "WEEKDAYS_ONLY", "source": "SOURCE", "note": "NOTE",
}
#: Roles without which a table is not used.
NEEDED_STATION = ("id",)
NEEDED_STATION_LINK = ("station", "satellite", "system")
NEEDED_STEP = ("name", "typical")
#: The lowest elevation (degrees) of a station whose row gives none.
MIN_ELEVATION = 5.0
#: More rows than this is an error (never cut silently).
LIMIT = 10_000
_DAY_MINUTES = 1440


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if is_number(n) else None


def _minutes(v: Any) -> Optional[float]:
    """Minutes of the table (0 or more); None when empty or not such a number."""
    n = _number(v)
    return n if n is not None and n >= 0 else None


def _yes(v: Any) -> bool:
    if is_number(v) or isinstance(v, bool):
        return bool(v)
    return _text(v).lower() in ("1", "true", "yes", "はい", "あり", "○", "平日")


# --- The settings ----------------------------------------------------------------------------


@dataclass(frozen=True)
class StationSettings:
    """`groundStations`: the station table, its link table and the step table (None: not set)."""
    table: EsriSource
    links: Optional[EsriSource] = None
    steps: Optional[EsriSource] = None


_KEYS = ("url", "fields", "where", "links", "steps")


def station_settings_of(value: Any, problems: list[str]) -> Optional[StationSettings]:
    """`groundStations`: `{ "url", "links", "steps" }` (tables' URLs, or `{ url, fields, where }`); None when it cannot be used."""
    at = "groundStations"
    if isinstance(value, str):
        value = {"url": value}
    if isinstance(value, list):
        problems.append(f"{at} の座標の配列は使用不可。地上局は表（TBL_GROUND_STATION）に登録し、{at} にはその URL を指定")
        return None
    if not is_record(value):
        problems.append(f'{at} は地上局の表（TBL_GROUND_STATION）の {{ "url", "links", "steps" }} で指定')
        return None
    for k in value:
        if k not in _KEYS and k != "token":  # (a token: said once for the whole file, config.token_problem)
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(_KEYS)}）")
    table = esri_source_of({k: v for k, v in value.items() if k in ("url", "fields", "where")}, at, DEFAULT_STATION_FIELDS, problems)
    more = {key: esri_source_of(value[key], f"{at}.{key}", defaults, problems) if value.get(key) not in (None, False, "") else None
            for key, defaults in (("links", DEFAULT_STATION_LINK_FIELDS), ("steps", DEFAULT_STEP_FIELDS))}
    if table is None:
        return None
    if not value.get("links"):
        problems.append(f"{at}.links（地上局の紐付け TBL_GROUND_STATION_LINK）なし: 地上局を使用可能な衛星なし")
    return StationSettings(table, more["links"], more["steps"])


# --- The rows --------------------------------------------------------------------------------


@dataclass(frozen=True)
class GroundStation:
    """A ground station: where satellites send their pictures down (a row of TBL_GROUND_STATION)."""
    id: str
    name: str
    lon: float
    lat: float
    #: The lowest elevation (degrees) at which it can receive.
    min_elevation: float = MIN_ELEVATION
    operator: str = ""
    note: str = ""


@dataclass(frozen=True)
class StationLink:
    """A satellite, or a system's satellites, that can use a station (a row of TBL_GROUND_STATION_LINK)."""
    station: str
    #: Its satellite (SAT_ID); "": the system's.
    satellite: str = ""
    system: str = ""
    #: The minutes the reception takes.
    receive: float = 0.0
    #: The minutes from the imaging to the reception, usual and longer: for a satellite without a TLE only (None: not given).
    wait: Optional[float] = None
    wait_long: Optional[float] = None
    id: str = ""


@dataclass(frozen=True)
class ProcessStep:
    """A step between the reception and the registration (a row of TBL_PROCESS_STEP)."""
    name: str
    typical: float
    #: The minutes when it takes long (as `typical` when not given).
    long: float
    order: float = 0.0
    #: What it is for ("": all of them).
    satellite: str = ""
    system: str = ""
    station: str = ""
    kind: str = ""
    #: Its working hours, minutes of the day in Japan (None: at any time). An end before the start goes past midnight.
    hours: Optional[tuple] = None
    weekdays: bool = False
    #: The statistics its minutes come from, as its registrant wrote them (期間・件数).
    source: str = ""
    id: str = ""

    @property
    def weight(self) -> tuple:
        """How much it says about what it is for: the more columns the better, then the satellite, the station, the system."""
        given = tuple(bool(x) for x in (self.satellite, self.station, self.system, self.kind))
        return (sum(given), given)

    def hours_text(self) -> str:
        """「平日 08:00〜20:00」; "" when it runs at any time."""
        parts = [*(["平日"] if self.weekdays else []), *([f"{clock_text(self.hours[0])}〜{clock_text(self.hours[1])}"] if self.hours else [])]
        return " ".join(parts)


def _is_kind(text: str, kind: str) -> bool:
    """Whether a step's 種別 names a satellite's kind (its name, or as `satelliteKinds` reads a catalog's)."""
    from .kinds import kinds

    own = kinds().named(text) or kinds().matched(text)
    return plain(own.name if own is not None else text) == plain(kind)


@dataclass(frozen=True)
class DownlinkNetwork:
    """The stations, who can use them, and the steps after the reception."""
    stations: tuple = ()
    links: tuple = ()
    steps: tuple = ()
    #: The rows that could not be used, and why.
    problems: tuple = ()

    def station(self, id_: str) -> Optional[GroundStation]:
        return next((g for g in self.stations if g.id == id_), None)

    def links_of(self, sat_id: str, system: str = "") -> list[tuple[GroundStation, StationLink]]:
        """
        The stations a satellite can use, each with its link: the satellite's own rows when it has any, else its
        system's; empty when neither has one.
        """
        own = [k for k in self.links if k.satellite and k.satellite == sat_id]
        if not own:
            own = [k for k in self.links if not k.satellite and k.system and plain(k.system) == plain(system)]
        found: dict[str, tuple] = {}
        for link in own:
            station = self.station(link.station)
            if station is not None:
                found.setdefault(station.id, (station, link))
        return list(found.values())

    def steps_of(self, sat_id: str, system: str, station: str, kind: str) -> list[ProcessStep]:
        """The steps the pictures of a satellite received at a station go through, in their order."""
        best: dict[str, ProcessStep] = {}
        for step in self.steps:
            if step.satellite and step.satellite != sat_id or step.system and plain(step.system) != plain(system):
                continue
            if step.station and step.station != station or step.kind and not _is_kind(step.kind, kind):
                continue
            other = best.get(step.name)
            if other is None or step.weight > other.weight:
                best[step.name] = step
        return sorted((s for s in best.values() if s.typical > 0 or s.long > 0), key=lambda s: (s.order, s.id))


# --- Reading them ----------------------------------------------------------------------------


def station_of(feature: dict, fields: dict[str, str], problems: list[str]) -> Optional[GroundStation]:
    a, g = feature.get("attributes") or {}, feature.get("geometry") or {}
    id_ = _text(a.get(fields["id"]))
    name = _text(a.get(fields["name"])) or id_
    if not id_:
        problems.append(f"地上局「{name or '名前なし'}」: 地上局 ID なし")
        return None
    lon, lat = _number(g.get("x")), _number(g.get("y"))
    if lon is None or lat is None or abs(lat) > 90 or abs(lon) > 180:
        problems.append(f"地上局「{name}」: 位置なし")
        return None
    low = _number(a.get(fields["minElevation"]))
    if low is not None and not 0 <= low < 90:
        problems.append(f"地上局「{name}」: 最低仰角 {low:g}° は 0〜90° の外（{MIN_ELEVATION:g}° で計算）")
        low = None
    return GroundStation(id_, name, lon, lat, MIN_ELEVATION if low is None else low, _text(a.get(fields["operator"])),
                         _text(a.get(fields["note"])))


def link_of(a: dict, fields: dict[str, str], stations: Sequence[GroundStation], problems: list[str]) -> Optional[StationLink]:
    station, satellite, system = (_text(a.get(fields[r])) for r in ("station", "satellite", "system"))
    what = f"地上局の紐付け（{satellite or system or '衛星・システムなし'} → {station or '地上局なし'}）"
    if not satellite and not system:
        problems.append(f"{what}: 衛星もシステムもなし")
        return None
    if all(g.id != station for g in stations):
        problems.append(f"{what}: 地上局の表にない地上局 ID")
        return None
    wait, long = _minutes(a.get(fields["wait"])), _minutes(a.get(fields["waitLong"]))
    return StationLink(station, satellite, system, _minutes(a.get(fields["receive"])) or 0.0, wait,
                       None if wait is None else max(wait, long or 0.0), _text(a.get(fields["id"])))


def step_of(a: dict, fields: dict[str, str], problems: list[str]) -> Optional[ProcessStep]:
    name = _text(a.get(fields["name"]))
    typical, long = _minutes(a.get(fields["typical"])), _minutes(a.get(fields["long"]))
    if not name or typical is None:
        problems.append(f"工程「{name or '名前なし'}」: {'標準の分' if name else '工程名'}なし（計算の対象外）")
        return None
    texts = _text(a.get(fields["from"])), _text(a.get(fields["to"]))
    first, last = clock_minutes(texts[0]), clock_minutes(texts[1])
    hours = None
    if any(texts):
        if first is None or last is None:
            problems.append(f"工程「{name}」: 稼働時間「{texts[0]}〜{texts[1]}」は HH:MM 以外（24 時間として計算）")
        elif first % _DAY_MINUTES != last % _DAY_MINUTES:
            hours = (first % _DAY_MINUTES, last or _DAY_MINUTES)
    return ProcessStep(
        name, typical, max(typical, long or 0.0), _number(a.get(fields["order"])) or 0.0,
        *(_text(a.get(fields[r])) for r in ("satellite", "system", "station", "kind")), hours=hours,
        weekdays=_yes(a.get(fields["weekdays"])), source=_text(a.get(fields["source"])), id=_text(a.get(fields["id"])))


def _rows(client: EsriClient, source: EsriSource, what: str, needed: Sequence[str], geometry: bool,
          cancelled: Optional[Callable[[], bool]]) -> list[dict]:
    info = client.layer(source.url, refresh=True)
    missing = [source.fields[r] for r in needed if source.fields[r] not in info.field_types]
    if missing:
        raise EsriError(f"{what}の表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return client.query_all(source.url, source.where or "1=1", geometry=geometry, limit=LIMIT, cancelled=cancelled)


def load_network(client: EsriClient, settings: StationSettings, cancelled: Optional[Callable[[], bool]] = None) -> DownlinkNetwork:
    """The stations, links and steps of the tables, with what could not be used of them."""
    problems: list[str] = []
    stations: dict[str, GroundStation] = {}
    for row in _rows(client, settings.table, "地上局", NEEDED_STATION, True, cancelled):
        station = station_of(row, settings.table.fields, problems)
        if station is not None and station.id in stations:
            problems.append(f"地上局「{station.name}」: 地上局 ID {station.id} が「{stations[station.id].name}」と重複（不使用）")
        elif station is not None:
            stations[station.id] = station
    links, steps = [], []
    if settings.links is not None:
        links = [link_of(r.get("attributes") or {}, settings.links.fields, tuple(stations.values()), problems)
                 for r in _rows(client, settings.links, "地上局の紐付け", NEEDED_STATION_LINK, False, cancelled)]
    if settings.steps is not None:
        steps = [step_of(r.get("attributes") or {}, settings.steps.fields, problems)
                 for r in _rows(client, settings.steps, "処理の工程", NEEDED_STEP, False, cancelled)]
    return DownlinkNetwork(
        tuple(sorted(stations.values(), key=lambda g: g.id)), tuple(sorted((k for k in links if k), key=lambda k: k.id)),
        tuple(sorted((s for s in steps if s), key=lambda s: (s.order, s.id))), tuple(problems))
