"""
センサーの種類 in 通報 (tsudo 2026-12-02: 「通報で、画像の情報と衛星カタログ、衛星読み替えを活用して、どのセンサー
(光学か、SARか〜)みたいな情報を入れたい」): what took a record's image, as a format writes it — `sensorKind` (光学・
SAR・IR …: the kinds of `satelliteKinds`), `sensorKind.en` (their `en`: Optical・SAR・IR) and `satellite.<key>` (the
satellite catalog's row of it: `satellite.name` its name there, `satellite.series`, `satellite.RESOLUTION`…).

A record's kind is the first found of:

0. the kind the alias table gives that name of the satellite's images (`satelliteAliases` `kind`, 2026-12-25: 「K3A-IR」 is
   IR, a satellite with a camera and an infrared sensor);
1. its 衛星名 (SATELLITE: the image catalog's sensor, the file's metadata or name, or typed; core/obs/satellites.py)
   as a satellite of the satellite catalogs (`satelliteCatalogs`), by its name, id or other names (`satelliteAliases`:
   「WV03」 is WorldView-3), else the satellites of the series it names (「ICEYE-X27」 of ICEYE), as 画像カタログ's
   SAR・光学 read a sensor (core/catalog/sensors.py): their kind (the catalog's kind attribute, SENSOR_TYPE) when they
   are of one kind;
2. a record with no 衛星名 (one saved before records kept it, a building's state change): the image catalogs'
   センサー of its image (by its id), then as 1. That sensor is the record's `satellite` in the lines too;
3. a name of no satellite in the catalogs, of satellites the catalog gives no kind, or of several kinds: the kind its
   own letters say (TerraSAR-X: SAR, a kind's `match`);
4. else none (the field's `empty` or `fallback`).

The catalogs are read only when a format writes these (or `satellite`, which the image catalogs fill in for a
record with none), when 通報 picks or is given records; the satellite catalogs' rows are kept 10 minutes (as the
rules and geofences). Nothing is added to the defaults (`fields` not given): a receiver's columns do not move.

Pure Python (the reads take an EsriClient).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from ..catalog.api import records_by_ids, satellite_kind, satellites_of_sensor
from ..plan.api import kinds, NO_NAMES, SatelliteNames, series_of, tle_lines
from ..util import js_string
from .alerts import AlertItem, AlertSettings, KIND_SOURCES, satellite_keys, SensorOf, uses_source
from .satellites import clean

#: The satellite catalog's own values of a row (`satellite.name`…); its other roles are its attributes.
ROW_KEYS = ("name", "id", "series", "kind")
#: How long the satellite catalogs' rows are kept (seconds).
KEEP_SECONDS = 600.0
#: Where a record's sensor came from, as the list's tip says it.
FROM_CATALOG = "画像カタログ"


@dataclass(eq=False)
class SatelliteRow:
    """
    One row of a satellite catalog (`satelliteCatalogs`), as 通報 reads it: its name, id and series (as the plan
    reads them: core/plan/satellites.satellite_of), its kind (`fields.kind` as written, and its kind of
    `satelliteKinds`), and all its attributes (`satellite.<attribute>`). No TLE is needed.
    """
    name: str
    id: str
    series: str
    #: The kind attribute as written; None when it gives none (then of no known kind, as in 画像カタログ).
    kind: Optional[str] = None
    #: Its kind of `satelliteKinds` (光学・SAR・IR …) when `kind` is given.
    kind_name: str = ""
    sar: bool = False
    #: The catalog's label (`satelliteCatalogs[].label`).
    source: str = ""
    attributes: dict = field(default_factory=dict)
    #: The catalog's `fields`: role → attribute name.
    roles: dict = field(default_factory=dict)
    aliases: tuple = ()

    def values(self) -> dict[str, Any]:
        """Its own values by role (`satellite.name` is its name, even one read from the TLE's name line)."""
        return {"name": self.name, "id": self.id, "series": self.series, "kind": self.kind or ""}


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def row_of(attributes: Mapping[str, Any], catalog: Any) -> Optional[SatelliteRow]:
    """A satellite catalog's row (None when it names no satellite: no name, id nor TLE name line)."""
    fields = dict(catalog.fields)

    def get(role: str) -> Any:
        name = fields.get(role)
        return attributes.get(name) if name else None

    name = _text(get("name"))
    if not name:
        text = _text(get("tle")) if fields.get("tle") else f"{_text(get('tle1'))}\n{_text(get('tle2'))}"
        tle = tle_lines(text)
        name = (tle or {}).get("name") or ""
    ident = _text(get("id"))
    if not name and not ident:
        return None
    raw = _text(get("kind")) or None
    own = (catalog.kinds or kinds()).of_text(raw, catalog.sar_pattern) if raw else None
    return SatelliteRow(
        name=name or ident, id=ident or name, series=_text(get("series")) or series_of(name or ident), kind=raw,
        kind_name=own.name if own is not None else "", sar=bool(own is not None and own.radar), source=catalog.label,
        attributes=dict(attributes), roles=fields,
    )


_lock = threading.Lock()
_kept: dict[tuple, tuple[float, list[SatelliteRow]]] = {}


def load_satellite_rows(client: Any, catalogs: Sequence[Any], cancelled: Optional[Callable[[], bool]] = None,
                        keep: float = KEEP_SECONDS) -> tuple[list[SatelliteRow], list[str]]:
    """
    The rows of the satellite catalogs (every page, without geometry), kept `keep` seconds when every catalog was
    read; and what could not be read (a catalog failing leaves the others').
    """
    key = tuple((c.url, c.where or "", tuple(sorted(c.fields.items()))) for c in catalogs)
    now = time.monotonic()
    with _lock:
        kept = _kept.get(key)
        if kept is not None and now - kept[0] < keep:
            return list(kept[1]), []
    rows: list[SatelliteRow] = []
    problems: list[str] = []
    for c in catalogs:
        if cancelled is not None and cancelled():
            return rows, problems + ["中止"]
        try:
            features = client.query_all(c.url, c.where or "1=1", geometry=False, cancelled=cancelled)
        except Exception as error:  # noqa: BLE001 (the kind only helps a line; the others still read)
            problems.append(f"{c.label} は読み込み不可（{error}）")
            continue
        for f in features:
            row = row_of(f.get("attributes") or {}, c)
            if row is not None:
                rows.append(row)
    if not problems:
        with _lock:
            _kept[key] = (now, rows)
    return rows, problems


def forget_satellite_rows() -> None:
    """The kept rows thrown away (tests; a settings file read again reads them again in 10 minutes anyway)."""
    with _lock:
        _kept.clear()


def image_sensors(client: Any, catalogs: Sequence[Any], image_ids: Iterable[str], problems: Optional[list[str]] = None,
                  cancelled: Optional[Callable[[], bool]] = None) -> dict[str, str]:
    """
    The image catalogs' センサー of images by their id (the first catalog that has the image and a sensor for it);
    the ids of images outside the catalogs (their file names) are simply not found.
    """
    left = list(dict.fromkeys(i for i in image_ids if i))
    found: dict[str, str] = {}
    for c in catalogs:
        if not left or (cancelled is not None and cancelled()):
            break
        if not c.fields.get("id") or not c.fields.get("sensor"):
            continue
        try:
            records = records_by_ids(client, c, left, None)
        except Exception as error:  # noqa: BLE001 (said; the records keep what they have)
            if problems is not None:
                problems.append(f"{c.label} のセンサーは読み込み不可（{error}）")
            continue
        for r in records:
            sensor = clean(r.sensor)
            if sensor and r.id not in found:
                found[r.id] = sensor
        left = [i for i in left if i not in found]
    return found


def sensor_of(satellite: str, rows: Sequence[SatelliteRow], names: SatelliteNames = NO_NAMES,
              from_catalog: bool = False) -> SensorOf:
    """What a satellite's name says of the sensor: its catalog rows and its kind (the alias table's, the rows', else its letters')."""
    satellite = clean(satellite)
    if not satellite:
        return SensorOf()
    matched = satellites_of_sensor(satellite, rows, names) if rows else []
    found = {satellite_kind(r) for r in matched} - {None}
    said = names.kind_of(satellite)
    kind, by = (said, "alias") if said else (found.pop(), "catalog") if len(found) == 1 else ("", "")
    if not kind and not found:
        own = kinds().matched(satellite)
        kind, by = (own.name, "name") if own is not None else ("", "")
    named = kinds().named(kind) if kind else None
    return SensorOf(kind=kind, en=named.en if named is not None else "", satellite=satellite, from_catalog=from_catalog,
                    rows=list(matched), by=by)


def name_sensors(items: Iterable[AlertItem], rows: Sequence[SatelliteRow], names: SatelliteNames = NO_NAMES,
                 sensors: Mapping[str, str] = {}) -> None:
    """Sets each item's sensor: by its record's 衛星名, else the image catalog's sensor of its image (`sensors`)."""
    for item in items:
        o = item.record
        own = clean(o.satellite)
        if own:
            item.sensor = sensor_of(own, rows, names)
        else:
            item.sensor = sensor_of(sensors.get(o.image_id, "") if o.image_id else "", rows, names, from_catalog=True)


def needs(settings: Optional[AlertSettings]) -> tuple[bool, bool]:
    """
    What the formats need read: (the satellite catalogs: `sensorKind`, `sensorKind.en`, `satellite.<key>`; the image
    catalogs: those or `satellite`, which a record with no 衛星名 takes from them).
    """
    if settings is None:
        return False, False
    rows = bool(satellite_keys(settings)) or any(uses_source(f, s) for f in settings.formats for s in KIND_SOURCES)
    return rows, rows or any(uses_source(f, "satellite") for f in settings.formats)


def read_sensors(client: Any, items: Sequence[AlertItem], settings: Optional[AlertSettings], satellite_catalogs: Sequence[Any],
                 image_catalogs: Sequence[Any], names: Callable[[], SatelliteNames] = lambda: NO_NAMES,
                 cancelled: Optional[Callable[[], bool]] = None) -> list[str]:
    """
    Sets the items' sensors when a format writes them (in a task): the satellite catalogs' rows, the alias table
    (`names`, asked only then) and, for the records with no 衛星名, the image catalogs' sensors of their images.
    What could not be read is returned (the lines are written with what was).
    """
    want_rows, want_images = needs(settings)
    items = list(items)
    if not items or not want_images:
        return []
    problems: list[str] = []
    rows: list[SatelliteRow] = []
    if want_rows and satellite_catalogs:
        rows, problems = load_satellite_rows(client, satellite_catalogs, cancelled)
    wanted = [i.record.image_id for i in items if not clean(i.record.satellite) and i.record.image_id]
    sensors = image_sensors(client, image_catalogs, wanted, problems, cancelled) if wanted else {}
    name_sensors(items, rows, names() if rows else NO_NAMES, sensors)
    if rows:
        problems.extend(row_key_problems(settings, rows))
    return problems


def row_key_problems(settings: AlertSettings, rows: Sequence[SatelliteRow]) -> list[str]:
    """`satellite.<key>` no row of the satellite catalogs has (neither a role of their `fields` nor an attribute): always empty."""
    roles = {k for r in rows for k in r.roles} | set(ROW_KEYS)
    names = {k.lower() for r in rows for k in r.attributes}
    shown = sorted({k for r in rows for k in r.attributes})
    listed = "・".join(shown[:12]) + ("…" if len(shown) > 12 else "")
    return [f"通報フォーマット{where}: {source} は衛星カタログに属性「{key}」がないので空（属性: {listed or 'なし'}）"
            for where, source, key in satellite_keys(settings) if key not in roles and key.lower() not in names]


def sensor_note(sensor: Optional[SensorOf]) -> str:
    """For the list's tip: 「センサー: SAR（ICEYE-X27）」, 「センサー: 光学（WV03・画像カタログ）」, 「センサー: 不明（衛星名なし）」."""
    if sensor is None:
        return ""
    if not sensor.satellite:
        return "センサー: 不明（衛星名なし）"
    where = f"・{FROM_CATALOG}" if sensor.from_catalog else ""
    return f"センサー: {sensor.kind or '不明'}（{sensor.satellite}{where}）"
