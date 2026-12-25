"""
日次の計算の材料 (2026-12-20, tsudo: 「ブラウザとMIKAGEから呼べるのが大事で、必要なデータはそこから
送り込むのが安全かなって思う」): everything the day's calculation (「撮像計画ファイル出力」の「計算」,
day_files.gather_day) reads, as it was read, so that the calculation runs where nothing can be read
(ArcGIS Enterprise's web tool 「日次の計算」, core/request/day_tool.py) and gives what MIKAGE gives.

* `read_material`: MIKAGE reads the day as 「計算」 does, 地域の形に合わせる first (it writes the
  ledger: never in the web tool), each read recorded (Recorder: the answers of query_all, ask and
  layer as MIKAGE took them, the dates in the settings' time zones), with the settings file, the
  satellites (their modes, other names, outages), the forecasts' answers and the files' JSON
  Schemas. The passes are not worked out (gather_day's `orbits`).
* `gather_material`: gather_day again on a material (Replay answers the same reads; a read the
  material lacks is an error said in `misses`), with the orbits: the same Gathered as MIKAGE.
* `pack` / `unpack`: the .zip uploaded to the web tool (material.json inside).

What the material holds and how the page (統合データ分析) makes the same: docs/daily-webtool.md and
daily_material.schema.json (this folder).
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import math
import os
import zipfile
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Optional, Sequence

from .. import audit, esri
from ..esri import EsriClient, EsriError, LayerInfo
from .repository import ScheduleRepository

#: What a material is (`kind`) and its version: a tool knowing another version refuses it.
KIND = "mikage-daily-material"
VERSION = 1
#: The file inside the uploaded .zip.
MATERIAL_FILE = "material.json"
#: The material's JSON Schema (beside this file).
SCHEMA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "daily_material.schema.json")


class MaterialError(EsriError):
    """A material that cannot be used (not one, another version, a setting missing)."""


class Missing(EsriError):
    """A read the material does not answer (the caller read otherwise than MIKAGE)."""


# ---- the reads, recorded and answered again --------------------------------------------------------------


def _url(url: str) -> str:
    return str(url or "").split("?", 1)[0].rstrip("/")


def _canon(value: Any) -> str:
    """A parameter as compared: JSON (a geometry, statistics) without its spacing and key order."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    s = text.strip()
    if s[:1] in ("{", "["):
        try:
            return json.dumps(json.loads(s), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except ValueError:
            pass
    return s


def _where(where: Optional[str]) -> str:
    """A where clause as compared: its spaces outside quotes one."""
    text = (where or "").strip() or "1=1"
    parts = text.split("'")
    return "'".join(" ".join(p.split()) if i % 2 == 0 else p for i, p in enumerate(parts))


def _fields(out_fields: Optional[str]) -> str:
    return ",".join(sorted({f.strip() for f in (out_fields or "*").split(",") if f.strip()}, key=str.upper)) or "*"


#: A request's parameters never compared (the answer's format, the sign-in).
_SKIP = {"f", "token"}


def query_key(url: str, where: Optional[str], out_fields: Optional[str], geometry: bool, extra: Optional[dict]) -> str:
    """The key of a query_all: the layer, the where clause, the fields, with shapes or not, the other parameters."""
    more = {str(k): _canon(v) for k, v in (extra or {}).items() if k not in _SKIP}
    return json.dumps(["query", _url(url), _where(where), _fields(out_fields), bool(geometry), more],
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def ask_key(url: str, params: Optional[dict]) -> str:
    """The key of a plain request (client.ask): the address and its parameters."""
    p = {str(k): (_where(v) if k == "where" else _canon(v)) for k, v in (params or {}).items() if k not in _SKIP}
    return json.dumps(["ask", _url(url), p], ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _error(error: EsriError) -> dict:
    return {"kind": type(error).__name__, "message": error.message, "code": error.code, "detail": error.detail}


def _raise(said: dict) -> None:
    kind = getattr(esri, str(said.get("kind") or ""), None)
    if not (isinstance(kind, type) and issubclass(kind, EsriError)):
        kind = EsriError
    raise kind(str(said.get("message") or ""), code=str(said.get("code") or ""), detail=str(said.get("detail") or ""))


class Recorder:
    """
    A client (core/esri.EsriClient) that answers as the one it wraps and
    keeps each answer: the reads of a day's calculation. It writes nothing
    (地域の形に合わせる runs before, with the client itself).
    """

    def __init__(self, inner: EsriClient):
        self.inner = inner
        self.layers: dict[str, dict] = {}
        #: key → (entry without its answer, the answer as JSON text).
        self.reads: dict[str, tuple[dict, str]] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def _keep(self, key: str, entry: dict, answer: Any) -> None:
        self.reads[key] = (entry, json.dumps(answer, ensure_ascii=False))

    def layer(self, url: str, token: Optional[str] = None, refresh: bool = False, now: bool = False) -> LayerInfo:
        info = self.inner.layer(url, token, refresh=refresh, now=now)
        self.layers[_url(url)] = json.loads(json.dumps(info.raw, ensure_ascii=False))
        return info

    def layer_with(self, url: str, token: Optional[str], needed) -> LayerInfo:
        info = self.inner.layer_with(url, token, needed)
        self.layers[_url(url)] = json.loads(json.dumps(info.raw, ensure_ascii=False))
        return info

    def query_all(self, url: str, where: str = "1=1", token: Optional[str] = None, out_fields: str = "*", geometry: bool = True,
                  extra: Optional[dict] = None, page: int = 2000, limit: int = 1_000_000, cancelled=None, cut: bool = False) -> list:
        key = query_key(url, where, out_fields, geometry, extra)
        entry = {"op": "query", "url": _url(url), "where": where or "1=1", "outFields": out_fields or "*", "geometry": bool(geometry),
                 "extra": {str(k): _canon(v) for k, v in (extra or {}).items() if k not in _SKIP}}
        if cut:
            entry.update(limit=limit, cut=True)
        try:
            features = self.inner.query_all(url, where, token, out_fields, geometry, extra, page, limit, cancelled, cut)
        except EsriError as error:
            if error.message != "取消":
                self._keep(key, {**entry, "error": _error(error)}, None)
            raise
        self._keep(key, entry, features)
        return features

    def ask(self, url: str, params: Optional[dict] = None, token: Optional[str] = None) -> dict:
        if audit.is_edit(url):
            raise EsriError("日次の計算の材料を読むあいだは書き込まない", code="E104", detail=_url(url))
        key = ask_key(url, params)
        entry = {"op": "ask", "url": _url(url),
                 "params": {str(k): (str(v) if k == "where" else _canon(v)) for k, v in (params or {}).items() if k not in _SKIP}}
        try:
            value = self.inner.ask(url, params, token)
        except EsriError as error:
            self._keep(key, {**entry, "error": _error(error)}, None)
            raise
        self._keep(key, entry, value)
        return value

    def find(self, url: str, field_: str, values, token: Optional[str] = None, out_fields: str = "*") -> dict:
        return EsriClient.find(self, url, field_, values, token, out_fields)  # type: ignore[arg-type]

    def apply_edits(self, *args, **kwargs):
        raise EsriError("日次の計算の材料を読むあいだは書き込まない", code="E104")

    delete_features = apply_edits

    def material_reads(self) -> dict:
        """The reads as the material holds them: {"layers": [...], "answers": [...]}."""
        answers = []
        for entry, text in self.reads.values():
            item = dict(entry)
            if "error" not in item:
                value = json.loads(text)
                if item["op"] == "query":
                    item["features"] = value
                else:
                    item["answer"] = value
            answers.append(item)
        return {"layers": [{"url": u, "info": i} for u, i in self.layers.items()], "answers": answers}


class Replay:
    """
    A client that answers a day's reads from a material (Recorder's, or the
    page's): never asks a server. A read it lacks raises Missing (kept in
    `misses`: gather_day goes on without what it could not read, as when a
    server cannot be read, and says so).
    """

    def __init__(self, reads: dict):
        self.layers = {_url(x.get("url")): x.get("info") or {} for x in reads.get("layers") or [] if isinstance(x, dict)}
        self.answers: dict[str, tuple[Optional[dict], str]] = {}
        for item in reads.get("answers") or []:
            if not isinstance(item, dict):
                continue
            if item.get("op") == "query":
                key = query_key(item.get("url"), item.get("where"), item.get("outFields"), item.get("geometry", True), item.get("extra"))
                value = item.get("features") or []
            else:
                key = ask_key(item.get("url"), item.get("params"))
                value = item.get("answer") or {}
            error = item.get("error") if isinstance(item.get("error"), dict) else None
            limit = item.get("limit") if item.get("cut") else None
            self.answers[key] = (error, json.dumps(value[:limit] if isinstance(limit, int) and isinstance(value, list) else value,
                                                   ensure_ascii=False))
        self.misses: list[str] = []
        self.used: set[str] = set()

    def _answer(self, key: str, what: str) -> Any:
        found = self.answers.get(key)
        if found is None:
            if what not in self.misses:
                self.misses.append(what)
            raise Missing("材料にない読み込み", code="E104", detail=what)
        self.used.add(key)
        error, text = found
        if error is not None:
            _raise(error)
        return json.loads(text)

    def layer(self, url: str, token: Optional[str] = None, refresh: bool = False, now: bool = False) -> LayerInfo:
        info = self.layers.get(_url(url))
        if info is None:
            what = f"レイヤーの情報 {_url(url)}"
            if what not in self.misses:
                self.misses.append(what)
            raise Missing("材料にないレイヤー", code="E104", detail=_url(url))
        return LayerInfo(json.loads(json.dumps(info, ensure_ascii=False)))

    def layer_with(self, url: str, token: Optional[str], needed) -> LayerInfo:
        return self.layer(url, token)

    def query_all(self, url: str, where: str = "1=1", token: Optional[str] = None, out_fields: str = "*", geometry: bool = True,
                  extra: Optional[dict] = None, page: int = 2000, limit: int = 1_000_000, cancelled=None, cut: bool = False) -> list:
        key = query_key(url, where, out_fields, geometry, extra)
        return self._answer(key, f"{_url(url)} の問い合わせ（{_where(where)}）")

    def ask(self, url: str, params: Optional[dict] = None, token: Optional[str] = None) -> dict:
        if audit.is_edit(url):
            raise EsriError("日次の計算では書き込まない", code="E104", detail=_url(url))
        return self._answer(ask_key(url, params), f"{_url(url)}（{_where((params or {}).get('where'))}）")

    def find(self, url: str, field_: str, values, token: Optional[str] = None, out_fields: str = "*") -> dict:
        return EsriClient.find(self, url, field_, values, token, out_fields)  # type: ignore[arg-type]

    def apply_edits(self, *args, **kwargs):
        raise EsriError("日次の計算では書き込まない", code="E104")

    delete_features = apply_edits


# ---- what is not read through the client -------------------------------------------------------------------


def _plain(value: Any) -> Any:
    """A value of a dataclass as JSON (sets sorted)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (set, frozenset)):
        return sorted((_plain(v) for v in value), key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    return value


def outage_json(o: Any) -> dict:
    return _plain(o)


def outage_of(d: dict) -> Any:
    from ..plan.api import Outage

    names = {f.name for f in dataclasses.fields(Outage)}
    values = {k: v for k, v in d.items() if k in names}
    values["closed"] = frozenset(tuple(x) for x in d.get("closed") or [])
    return Outage(**values)


def satellite_json(s: Any) -> dict:
    # (Its 機密区分 takes no part in the day's plan: it stays here; nor does its 衛星 ID, its modes being given already.)
    return {k: v for k, v in _plain(s).items() if k not in ("level", "satId")}


def satellite_of(d: dict) -> Any:
    from ..plan.api import SatelliteSpec

    names = {f.name for f in dataclasses.fields(SatelliteSpec)}
    values = {k: v for k, v in d.items() if k in names}
    values["aliases"] = tuple(d.get("aliases") or ())
    values["outages"] = tuple(outage_of(o) for o in d.get("outages") or [])
    return SatelliteSpec(**values)


def names_json(names: Any) -> Optional[list]:
    if names is None:
        return None
    return [sorted(g) for g in getattr(names, "groups", []) or []]


def name_kinds_json(names: Any) -> dict:
    """{"nameKinds": [[name, kind], …]} (the alias table's 種別), nothing when no name has one (as materials were before)."""
    kinds = [list(x) for x in getattr(names, "kinds", ()) or ()]
    return {"nameKinds": kinds} if kinds else {}


def names_of(value: Any, kinds: Any = None) -> Any:
    from ..plan.api import SatelliteNames

    if value is None:
        return None
    return SatelliteNames([frozenset(str(n) for n in g) for g in value if isinstance(g, list)],
                          tuple((str(x[0]), str(x[1])) for x in kinds or [] if isinstance(x, list) and len(x) == 2))


def _number(v: Any) -> Optional[float]:
    """A number as JSON holds it (NaN as null)."""
    return None if not isinstance(v, (int, float)) or isinstance(v, bool) or math.isnan(v) else v


def clouds_json(forecasts: Any) -> dict:
    """The forecasts read (plan.CloudForecasts: by grid cell) as JSON: {"issued", "series": {cell: {"times", "cover"}}}."""
    return {"issued": _number(getattr(forecasts, "issued", math.nan)),
            "series": {str(k): {"times": list(v.times), "cover": [_number(c) for c in v.cover]} for k, v in forecasts.items()}}


def clouds_of(value: dict) -> Any:
    from ..plan.api import CloudForecasts, CloudSeries

    out = CloudForecasts()
    issued = value.get("issued")
    out.issued = float(issued) if isinstance(issued, (int, float)) else math.nan
    for k, v in (value.get("series") or {}).items():
        if isinstance(v, dict):
            out[str(k)] = CloudSeries([float(t) for t in v.get("times") or []],
                                      [math.nan if c is None else float(c) for c in v.get("cover") or []])
    return out


# ---- the settings ------------------------------------------------------------------------------------------


def store_of(config: Any, label: str) -> Any:
    stores = list(getattr(config, "request_stores", None) or [])
    if not stores:
        raise MaterialError("撮像依頼の保存先が未設定（requestStores）", code="E703")
    return next((s for s in stores if s.label == label), stores[0]) if label else stores[0]


def catalog_of(config: Any, store: Any) -> Any:
    """The image catalog of a store's 撮像済み (its `catalog`, else the first): as 「計算」 of the part."""
    catalogs = list(getattr(config, "image_catalogs", None) or [])
    if store.catalog:
        return next((c for c in catalogs if c.label == store.catalog), None)
    return catalogs[0] if catalogs else None


#: The settings file's sections a material carries: those the calculation reads (the stores and the
#: systems, the catalog of 撮像済み, the cloud forecast, the time zones, the satellite kinds). The rest
#: (sign-in, other services, folders of this PC …) stays on this PC.
SETTINGS_KEYS = ("requestStores", "requestExports", "imageCatalogs", "cloudForecast", "timeZones", "satelliteKinds")


def material_settings(settings: dict) -> dict:
    """The part of a settings file (as JSON) a material carries (SETTINGS_KEYS)."""
    return {k: settings[k] for k in SETTINGS_KEYS if isinstance(settings, dict) and k in settings}


def settings_of(material: dict, use: bool = True) -> Any:
    """
    The material's settings file, parsed; `use`: what every read and text
    follows set from it as MIKAGE has them (time zones, satellite kinds,
    the times shown): in the web tool, not in MIKAGE (its own).
    """
    from .. import time_display, time_zone
    from ..config import parse_config
    from ..plan.api import set_kinds

    value = material.get("settings")
    if not isinstance(value, dict):
        raise MaterialError("材料に設定ファイルなし（settings）")
    config, _problems = parse_config(value)
    if use:
        time_zone.set_rules(config.time_zones)
        set_kinds(config.satellite_kinds)
        time_display.choose(str(material.get("timeDisplay") or "jst"))
    return config


# ---- the material ------------------------------------------------------------------------------------------


@dataclass
class Read:
    """What read_material read: the material, and what MIKAGE keeps of the reading (地域の形, the outages)."""
    material: dict
    followed: Any = None
    outages: list = field(default_factory=list)


def read_material(repo: ScheduleRepository, systems: Sequence, sats: list, day: date, now: float, *, settings: dict,
                  target: Optional[str] = None, forecast: Any = None, fetch: Optional[Callable[[str], bytes]] = None,
                  read_outages: Callable[[Any, Any], tuple] = lambda client, cancelled: ([], ""),
                  satellite_names: Optional[Callable[[Any, Any], Any]] = None, catalog: Any = None,
                  catalog_token: Optional[str] = None, follow: Optional[tuple] = None, load_schema: Optional[Callable[[str], dict]] = None,
                  cancelled: Optional[Callable[[], bool]] = None, stop: tuple = (), said: Optional[Callable] = None,
                  made_by: str = "MIKAGE") -> Read:
    """
    The material of a day (gather_day's arguments, and `settings` the
    settings file as JSON, `target` the system written, `load_schema` the
    systems' JSON Schemas as MIKAGE reads them).
    """
    from ..job_tools import plugin_version
    from .. import time_display
    from .day_files import _said, follow_step, gather_day

    said = said or _said
    early: list = []
    followed = None
    if follow is not None:
        requests = repo.load_requests(cancelled)
        followed, _requests, early = follow_step(repo, follow, requests, now, cancelled, stop, said)
    outages, problem = read_outages(repo.client, cancelled)
    names = satellite_names(repo.client, cancelled) if satellite_names is not None else None
    recorder = Recorder(repo.client)
    clouds: dict = {"asked": fetch is not None}

    def recorded_clouds(config, places, fetch_, cancelled_):
        from ..plan.api import fetch_clouds

        try:
            found = fetch_clouds(config, places, fetch_, cancelled_)
        except stop:
            raise
        except Exception as error:  # noqa: BLE001 (gather_day says it; the material says the same)
            clouds["error"] = said(error)
            raise
        clouds.update(clouds_json(found))
        return found

    gather_day(ScheduleRepository(recorder, repo.store, repo.token), systems, sats, day, now, forecast=forecast, fetch=fetch,
               read_outages=lambda client, c: (outages, problem),
               satellite_names=(lambda client, c: names) if satellite_names is not None else None, catalog=catalog,
               catalog_token=catalog_token, cancelled=cancelled, stop=stop, said=said, orbits=False, early_notes=early,
               clouds=recorded_clouds)
    schemas: dict = {}
    for s in systems:
        path = getattr(s, "schema", None)
        # Every system's (the system written may be changed after 「計算」).
        if getattr(s, "format", "") == "json" and isinstance(path, str) and path not in schemas:
            try:
                if load_schema is None:
                    raise OSError("JSON Schema を読む手立てなし")
                schemas[path] = {"schema": load_schema(path)}
            except (OSError, ValueError) as error:
                schemas[path] = {"error": str(error)}
    material = {
        "kind": KIND, "version": VERSION, "made": {"by": made_by, "mikage": plugin_version(), "at": now},
        "day": day.isoformat(), "now": now, "store": repo.store.label, "target": target or None,
        "timeDisplay": time_display.choice(), "settings": material_settings(settings),
        "satellites": [satellite_json(s) for s in sats], "outages": [outage_json(o) for o in outages], "outageProblem": problem or "",
        "names": names_json(names), **name_kinds_json(names), "forecast": clouds,
        "reads": recorder.material_reads(), "notes": list(early), "schemas": schemas,
    }
    return Read(material, followed, list(outages))


def check(material: Any) -> dict:
    """The material, or MaterialError when it is not one this MIKAGE knows."""
    if not isinstance(material, dict) or material.get("kind") != KIND:
        raise MaterialError("日次の計算の材料ではない（kind が mikage-daily-material 以外）")
    if material.get("version") != VERSION:
        raise MaterialError(f"材料の版 {material.get('version')} は計算できない（この計算は版 {VERSION}）")
    for key in ("day", "now", "settings", "reads"):
        if key not in material:
            raise MaterialError(f"材料に {key} なし")
    try:
        date.fromisoformat(str(material["day"]))
    except ValueError:
        raise MaterialError(f"材料の day が日付でない（{material['day']}）") from None
    from ..json_schema import validate

    problems = validate(material, material_schema())
    if problems:
        raise MaterialError("材料の形が違う: " + "、".join(problems[:3]) + (" ほか" if len(problems) > 3 else ""))
    return material


_SCHEMA: dict = {}


def material_schema() -> dict:
    """The material's JSON Schema (daily_material.schema.json)."""
    if not _SCHEMA:
        with open(SCHEMA_FILE, encoding="utf-8") as f:
            _SCHEMA.update(json.load(f))
    return _SCHEMA


@dataclass
class FromMaterial:
    """gather_material: the day as gather_day read it, and where."""
    gathered: Any
    config: Any
    store: Any
    systems: list
    replay: Replay
    day: date
    #: The systems' JSON Schemas as the material holds them (export.render's `load_schema`).
    load_schema: Callable[[str], dict]


def gather_material(material: dict, *, use: bool = True, cancelled: Optional[Callable[[], bool]] = None,
                    check_: Callable[[], None] = lambda: None, progress: Callable[[int], None] = lambda n: None,
                    stop: tuple = ()) -> FromMaterial:
    """The day of a material, as MIKAGE would have read and worked it out (`use`: the material's settings set, see settings_of)."""
    from .day_files import gather_day

    material = check(material)
    config = settings_of(material, use)
    store = store_of(config, str(material.get("store") or ""))
    systems = list(getattr(config, "request_exports", None) or [])
    replay = Replay(material.get("reads") or {})
    outages = [outage_of(o) for o in material.get("outages") or []]
    problem = str(material.get("outageProblem") or "")
    names = names_of(material.get("names"), material.get("nameKinds"))
    sats = [satellite_of(s) for s in material.get("satellites") or []]
    forecast = material.get("forecast") or {}

    def fetch(url: str) -> bytes:
        raise Missing("日次の計算では雲量予報を取りに行かない", code="E104", detail=url)

    def clouds(config, places, fetch_, cancelled_):
        if isinstance(forecast.get("error"), str):
            raise EsriError(forecast["error"])
        if not isinstance(forecast.get("series"), dict):
            what = "雲量予報"
            if what not in replay.misses:
                replay.misses.append(what)
            raise Missing("材料に雲量予報なし", code="E104")
        return clouds_of(forecast)

    schemas = material.get("schemas") or {}

    def load_schema(path: str) -> dict:
        given = schemas.get(path)
        if not isinstance(given, dict):
            raise OSError("材料にない（MIKAGE が書き出すときに読む）")
        if "schema" in given and isinstance(given["schema"], dict):
            return given["schema"]
        raise OSError(str(given.get("error") or "材料にない"))

    day = date.fromisoformat(str(material["day"]))
    gathered = gather_day(ScheduleRepository(replay, store, None), systems, sats, day, float(material["now"]),
                          forecast=getattr(config, "cloud_forecast", None), fetch=fetch if forecast.get("asked") else None,
                          read_outages=lambda client, c: (outages, problem),
                          satellite_names=(lambda client, c: names) if names is not None else None,
                          catalog=catalog_of(config, store), cancelled=cancelled, check=check_, progress=progress, stop=stop,
                          early_notes=[str(n) for n in material.get("notes") or []], clouds=clouds)
    return FromMaterial(gathered, config, store, systems, replay, day, load_schema)


# ---- the .zip ----------------------------------------------------------------------------------------------


def material_text(material: dict) -> str:
    return json.dumps(material, ensure_ascii=False, separators=(",", ":"))


def stamp(text: str) -> str:
    """A material's stamp (its JSON's SHA-256, 16 hex): which material a result is of."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def pack(material: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MATERIAL_FILE, material_text(material))
    return out.getvalue()


def unpack(data: bytes) -> tuple[dict, str]:
    """The material of an uploaded file (.zip with material.json, or the JSON itself), and its stamp."""
    if data[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                text = z.read(MATERIAL_FILE).decode("utf-8-sig")
        except (KeyError, zipfile.BadZipFile) as error:
            raise MaterialError(f"材料の .zip に {MATERIAL_FILE} なし（{error}）") from None
    else:
        text = data.decode("utf-8-sig")
    try:
        material = json.loads(text)
    except ValueError as error:
        raise MaterialError(f"材料が JSON でない（{error}）") from None
    return check(material), stamp(text)


__all__ = [
    "KIND", "VERSION", "FromMaterial", "MaterialError", "Missing", "Read", "Recorder", "Replay", "ask_key", "catalog_of", "check",
    "clouds_json", "clouds_of", "material_schema",
    "gather_material", "material_text", "name_kinds_json", "names_json", "names_of", "outage_json", "outage_of", "pack", "query_key", "read_material",
    "material_settings", "satellite_json", "satellite_of", "SETTINGS_KEYS", "settings_of", "stamp", "store_of", "unpack",
]
