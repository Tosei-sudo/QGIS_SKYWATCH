"""
Imaging modes of sensors (`sensorCatalogs`), as the viewer reads them
(sensor-modes.ts). A satellite names its sensor, and is listed once per mode
of that sensor, the mode's values in place of its own.

衛星とモードの紐付け (tsudo, 2026-12-25: 「衛星Aにはモードαとβ、衛星Bにはβ、衛星Cにはモード
αとθのとき、どう作るのが正解？」, 「必要な衛星だけ紐付ける」): a table of links
(`satelliteModes`, TBL_SATELLITE_MODE_LINK) says which modes a satellite has, by the
two's IDs (SAT_ID, MODE_ID), so that a mode several satellites share is one row. A
satellite with links has those modes only; one without has its sensor's, as before.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from ..util import is_name, is_record, layer_url, text_of
from .satellites import compile_pattern, look_side_of, squint_of, sun_of

SENSOR_ROLES = (
    "sensor", "mode", "kind", "maxOffNadir", "minOffNadir", "swath", "length", "lookSide",
    "scenesPerPass", "minInterval", "maxPerDay", "leadTime", "resolution", "primary", "shotsPerPass", "minSunElevation",
    "maxSquint", "modeId",
)
#: `satelliteModes`' roles and the attributes they are by default (TBL_SATELLITE_MODE_LINK).
DEFAULT_MODE_LINK_FIELDS = {"id": "LINK_ID", "satellite": "SAT_ID", "mode": "MODE_ID", "primary": "IS_DEFAULT"}
NUMBER_ROLES = ("maxOffNadir", "minOffNadir", "swath", "length", "scenesPerPass", "minInterval", "maxPerDay", "leadTime", "resolution",
                "shotsPerPass")
_TABLE = re.compile(r"/(FeatureServer|MapServer)/\d+/?$", re.IGNORECASE)
_YES = re.compile(r"^(1|true|yes|y|はい|既定|標準)$", re.IGNORECASE)


@dataclass
class SensorMode:
    """One imaging mode of a sensor; values left out (None) are the satellite's own."""
    sensor: str
    mode: str = ""
    sar: Optional[bool] = None
    #: Its kind (`satelliteKinds`) when the table says one (with `sar` and `daylight` from it); None: the satellite's.
    kind_name: Optional[str] = None
    daylight: Optional[bool] = None
    #: The kind as the table or the file writes it (text, or yes/no for SAR).
    raw_kind: Any = None
    maxOffNadir: Optional[float] = None
    minOffNadir: Optional[float] = None
    #: km.
    swath: Optional[float] = None
    #: km; the width when absent.
    length: Optional[float] = None
    lookSide: Optional[str] = None
    scenesPerPass: Optional[float] = None
    minInterval: Optional[float] = None
    maxPerDay: Optional[float] = None
    leadTime: Optional[float] = None
    resolution: Optional[float] = None
    primary: Optional[bool] = None
    #: 1 パスの撮像回数 (satellites.SatelliteSpec.shotsPerPass).
    shotsPerPass: Optional[float] = None
    #: 太陽高度の下限 (satellites.SatelliteSpec.minSunElevation; may be below 0).
    minSunElevation: Optional[float] = None
    #: 前後の傾きの上限 (satellites.SatelliteSpec.maxSquint).
    maxSquint: Optional[float] = None
    #: Its モード ID (MODE_ID, 「MODE-000001」), which the links name it by (ModeLink); "": none.
    modeId: str = ""

    def values(self) -> dict[str, Any]:
        """The values it gives (as the viewer's object, without the absent ones)."""
        return {k: v for k, v in self.__dict__.items() if v is not None and k not in _OWN}

    def set_kind(self, kinds: Any = None, sar: Optional[re.Pattern] = None) -> None:
        """Its kind (`kind_name`, `sar`, `daylight`) from `raw_kind`, as a satellite's (`kinds`: None for those in use)."""
        from .kinds import kinds as kinds_in_use

        ks, kind = kinds or kinds_in_use(), self.raw_kind
        own = ks.of_text(kind, sar) if isinstance(kind, str) and kind.strip() else ks.of_flag(kind) if isinstance(kind, bool) else None
        if own is not None:
            self.sar, self.kind_name, self.daylight = own.radar, own.name, own.daylight


#: SensorMode's values the viewer's object has not.
_OWN = ("kind_name", "daylight", "raw_kind", "modeId")


@dataclass(frozen=True)
class ModeLink:
    """One row of `satelliteModes`: the satellite of a SAT_ID has the mode of a MODE_ID."""
    satellite: str
    mode: str
    #: Whether the mode is this satellite's usual one (IS_DEFAULT).
    primary: bool = False


@dataclass
class SensorCatalogConfig:
    """One entry of `sensorCatalogs`."""
    label: str
    fields: dict[str, str]
    swath_unit: str = "km"
    #: `sarPattern` (satellites.SatelliteCatalogConfig.sar_pattern).
    sar_pattern: Optional[re.Pattern] = None
    modes: list[SensorMode] = field(default_factory=list)
    url: Optional[str] = None
    where: Optional[str] = None
    authcfg: Optional[str] = None
    #: The kinds (`satelliteKinds`, set with the settings); None: those in use.
    kinds: Any = None


def _number_of(value: Any) -> Optional[float]:
    if value is None or value == "" or isinstance(value, (list, dict)):
        return None
    if isinstance(value, bool):
        n = 1.0 if value else 0.0
    else:
        try:
            n = float(value.strip()) if isinstance(value, str) else float(value)
        except (TypeError, ValueError):
            return None
    return n if math.isfinite(n) and n >= 0 else None


def _yes(value: Any) -> bool:
    return value is True or (value == 1 and not isinstance(value, bool)) or bool(_YES.match(text_of(value)))


def mode_from(get: Callable[[str], Any], scale: float, sar: Optional[re.Pattern] = None, kinds: Any = None) -> Optional[SensorMode]:
    """
    A mode from named values: numbers checked, sizes turned to km with `scale`. None without a sensor name.
    Its kind: as a satellite's (`sar`: the catalog's `sarPattern`; `kinds`: None for those in use).
    """
    sensor = text_of(get("sensor"))
    if not sensor:
        return None
    mode = SensorMode(sensor=sensor, mode=text_of(get("mode")))
    kind = get("kind")
    if isinstance(kind, (str, bool)):
        mode.raw_kind = kind
        mode.set_kind(kinds, sar)
    for key in NUMBER_ROLES:
        v = _number_of(get(key))
        if v is not None:
            setattr(mode, key, v * scale if key in ("swath", "length") else v)
    mode.minSunElevation = sun_of(get("minSunElevation"))
    mode.maxSquint = squint_of(get("maxSquint"))
    side = text_of(get("lookSide"))
    if side:
        mode.lookSide = look_side_of(side)
    if _yes(get("primary")):
        mode.primary = True
    return mode


def satellite_modes_of(value: Any, problems: list[str]):
    """`satelliteModes`: the table of links (URL or `{ "url", "fields", "where" }`)."""
    from ..sources import esri_source_of

    return esri_source_of(value, "satelliteModes", DEFAULT_MODE_LINK_FIELDS, problems)


def mode_link_of(attributes: dict[str, Any], fields: dict[str, str]) -> Optional[ModeLink]:
    """The link of a row; None when it names no satellite or no mode."""
    satellite, mode = (text_of(attributes.get(fields[role])) for role in ("satellite", "mode"))
    return ModeLink(satellite, mode, _yes(attributes.get(fields["primary"]))) if satellite and mode else None


def sensor_catalog_of(value: Any, problems: list[str], index: int) -> Optional[SensorCatalogConfig]:
    """The catalog of one `sensorCatalogs` entry; None (the reason in `problems`) when it cannot be used."""
    at = f"sensorCatalogs[{index}]"
    if not is_record(value):
        problems.append(f"{at} はオブジェクトで指定")
        return None
    sar = compile_pattern(value.get("sarPattern"), problems, at)
    unit = "m" if value.get("swathUnit") == "m" else "km"
    scale = 0.001 if unit == "m" else 1
    label = value.get("label")
    label = label if isinstance(label, str) and label else f"センサーカタログ {index + 1}"

    sensors = value.get("sensors")
    if isinstance(sensors, list):
        # Written here: what a sensor says holds for all its modes unless a mode says otherwise.
        modes: list[SensorMode] = []
        for i, s in enumerate(sensors):
            if not is_record(s) or not isinstance(s.get("sensor"), str) or not s["sensor"].strip():
                problems.append(f"{at}.sensors[{i}] に sensor（センサー名）なし")
                continue
            listed = s.get("modes") if isinstance(s.get("modes"), list) and s.get("modes") else [{}]
            for j, m in enumerate(listed):
                if not is_record(m):
                    problems.append(f"{at}.sensors[{i}].modes[{j}] はオブジェクトで指定")
                    continue

                def get(role: str, s: dict = s, m: dict = m) -> Any:
                    if role == "sensor":
                        return s["sensor"]
                    if role == "mode":
                        return m["mode"] if m.get("mode") is not None else m.get("name")
                    return m[role] if m.get(role) is not None else s.get(role)

                mode = mode_from(get, scale, sar)
                if mode:
                    modes.append(mode)
        return SensorCatalogConfig(label=label, fields={}, swath_unit=unit, sar_pattern=sar, modes=modes)

    url = value.get("url")
    if not isinstance(url, str) or not _TABLE.search(url.split("?", 1)[0]):
        problems.append(f"{at} は sensors（モードの一覧）か、…/FeatureServer/1 のようなテーブルの url を記述")
        return None
    fields = value.get("fields")
    if not is_record(fields):
        problems.append(f"{at} に fields（属性名の対応）なし")
        return None
    mapped: dict[str, str] = {}
    for role in SENSOR_ROLES:
        name = fields.get(role)
        if name is None or name == "":
            continue
        if is_name(name):
            mapped[role] = name
        else:
            problems.append(f"{at} の fields.{role} は属性名（英数字と _）で指定")
    if not mapped.get("sensor"):
        problems.append(f"{at} に fields.sensor（センサー名の属性）なし")
        return None
    where = value.get("where")
    return SensorCatalogConfig(
        label=label, fields=mapped, swath_unit=unit, sar_pattern=sar, modes=[], url=layer_url(url),
        where=where.strip() if isinstance(where, str) and where.strip() else None,
    )


def sensor_mode_of(attributes: dict[str, Any], catalog: SensorCatalogConfig) -> Optional[SensorMode]:
    """The mode of a sensor table's record; None when it names no sensor."""

    def get(role: str) -> Any:
        name = catalog.fields.get(role)
        return attributes.get(name) if name else None

    mode = mode_from(get, 0.001 if catalog.swath_unit == "m" else 1, catalog.sar_pattern, catalog.kinds)
    if mode:
        mode.modeId = text_of(get("modeId"))
    return mode


def _key(text: Optional[str]) -> str:
    return (text or "").strip().lower()


def _by_id(modes: Sequence[SensorMode]) -> dict[str, SensorMode]:
    """The modes with an ID, in their order (the first, when a table has one twice)."""
    out: dict[str, SensorMode] = {}
    for m in modes:
        if m.modeId:
            out.setdefault(_key(m.modeId), m)
    return out


def link_problems(modes: Sequence[SensorMode], links: Sequence[ModeLink]) -> list[str]:
    """What is wrong with the links read: those to a mode the sensor catalogs do not have (left out by with_modes)."""
    known = _by_id(modes)
    lost = sorted({link.mode for link in links if _key(link.mode) not in known})
    if not lost:
        return []
    return [f"衛星とモードの紐付け: センサーモードにないモード ID {'、'.join(lost[:3])}{' …' if len(lost) > 3 else ''}（{len(lost)} 件）"]


def with_modes(sats: list, modes: list[SensorMode], links: Sequence[ModeLink] = ()) -> list:
    """
    The satellites listed once per imaging mode: the modes linked to it
    (`links`, by its `satId`), else those of their sensor (its `sensor`, else
    its series, else its name), the mode's values in place of their own. A
    satellite with a `mode` already takes that mode's values. Of the entries
    of one satellite, one is `primary` (the link marked so, else the mode
    marked so, or the first); a satellite with one entry has none. A link to
    a mode there is not is left out (link_problems tells of it).
    """
    from dataclasses import replace

    from .satellites import platform_key

    by_sensor: dict[str, list[SensorMode]] = {}
    for m in modes:
        by_sensor.setdefault(_key(m.sensor), []).append(m)
    by_id = _by_id(modes)
    linked: dict[str, dict[str, bool]] = {}
    for link in links:
        if _key(link.mode) in by_id:
            own = linked.setdefault(_key(link.satellite), {})
            own[_key(link.mode)] = own.get(_key(link.mode), False) or link.primary

    def modes_of(sat) -> list[SensorMode]:
        own = linked.get(_key(sat.satId)) if sat.satId else None
        if not own:
            return next((by_sensor[_key(k)] for k in (sat.sensor, sat.series, sat.name) if by_sensor.get(_key(k))), [])
        found = [(k, m) for k, m in by_id.items() if k in own]
        if not any(own.values()):
            return [m for _k, m in found]
        # The satellite's own usual mode, whatever the shared mode says of itself.
        return [replace(m, primary=own[k] or None) for k, m in found]

    def apply(sat, m: SensorMode):
        swath = m.swath if m.swath is not None else sat.swath
        changes = dict(
            sensor=sat.sensor if sat.sensor is not None else m.sensor,
            sar=m.sar if m.sar is not None else sat.sar,
            kind_given=m.kind_name or sat.kind_given,
            daylight_given=m.daylight if m.daylight is not None else sat.daylight_given,
            maxOffNadir=m.maxOffNadir if m.maxOffNadir is not None else sat.maxOffNadir,
            minOffNadir=m.minOffNadir if m.minOffNadir is not None else sat.minOffNadir,
            swath=swath,
            length=m.length if m.length is not None else (m.swath if m.swath is not None else sat.length),
            lookSide=m.lookSide if m.lookSide is not None else sat.lookSide,
            scenesPerPass=max(1, math.floor(m.scenesPerPass + 0.5)) if m.scenesPerPass is not None else sat.scenesPerPass,
            minInterval=m.minInterval if m.minInterval is not None else sat.minInterval,
            maxPerDay=math.floor(m.maxPerDay + 0.5) if m.maxPerDay is not None else sat.maxPerDay,
            leadTime=m.leadTime if m.leadTime is not None else sat.leadTime,
            shotsPerPass=max(0, math.floor(m.shotsPerPass + 0.5)) if m.shotsPerPass is not None else sat.shotsPerPass,
            minSunElevation=m.minSunElevation if m.minSunElevation is not None else sat.minSunElevation,
            maxSquint=m.maxSquint if m.maxSquint is not None else sat.maxSquint,
        )
        if m.mode:
            changes["mode"] = m.mode
        if m.resolution is not None:
            changes["resolution"] = m.resolution
        if m.primary:
            changes["primary"] = True
        return replace(sat, **changes)

    out = []
    for sat in sats:
        found = modes_of(sat)
        if not found:
            out.append(sat)
        elif sat.mode:
            same = next((m for m in found if _key(m.mode) == _key(sat.mode)), None)
            out.append(apply(sat, same) if same else replace(sat))
        else:
            out.extend(apply(sat, m) for m in found)
    groups: dict[str, list] = {}
    for sat in out:
        groups.setdefault(platform_key(sat), []).append(sat)
    for items in groups.values():
        if len(items) < 2:
            continue
        usual = next((s for s in items if s.primary), items[0])
        for s in items:
            s.primary = s is usual
    return out


def sample_sensor_modes() -> list[SensorMode]:
    """The made-up modes of the sample SAR satellite: stripmap (usual), spotlight (looking up to 20° forward or back), ScanSAR."""
    return [
        SensorMode("サンプルSAR衛星", "ストリップマップ", minOffNadir=20, maxOffNadir=45, swath=50, length=50, resolution=5, primary=True),
        SensorMode("サンプルSAR衛星", "スポットライト", minOffNadir=15, maxOffNadir=35, swath=10, length=10, resolution=1, maxSquint=20),
        SensorMode("サンプルSAR衛星", "スキャンSAR", minOffNadir=20, maxOffNadir=45, swath=250, length=250, resolution=20),
    ]
