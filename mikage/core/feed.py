"""
新着画像（ブラウザ） (tsudo, 2026-12-12: 「監視のおっきい画面をブラウザに逃したい」「その場で
カタログ条件設定して、定期的に更新される方が使いやすい」「事前設定の機能は廃止していいよ
代わりに、ブラウザ側で条件が保存できて開き直したときに残ってればオーケー」): what the
screen 「新着画像」 of the 統合データ分析 page (Tosei-sudo/mikage-analysis) asks MIKAGE
for, through the page's server (core/analysis_server.py, `/<token>/mikage/feed/…`).

* The page searches the catalogs itself (2026-12-19, tsudo 「画像カタログの
  検索とか回るとミカゲ側がちと重くなる」「最初のトークン取るとこ以外、直接
  通信できないかな」: ArcGIS へ直接, or through `mikage/esri`): MIKAGE gives it
  each catalog's query (`plan`: the conditions as a WHERE, the area's shape),
  and the page reads, puts a group's versions together, orders and keeps the
  newest. It tells MIKAGE what it found (`marks`: keys, image ids, each
  version's object id), and MIKAGE answers the person's 判読済み, 画像の評価
  and 観測記録 counts of them.
* MIKAGE reads an image's record again (by object id) when a card first
  needs it (and once more after the settings file was read again: its files
  by today's `imagePatterns`), makes the thumbnails, finds the files and the
  features over each image, opens images and moves its map. The page sends
  keys and numbers into MIKAGE's own lists, never a path or a URL.
* The conditions are set on the page each time (no preset watches): the
  catalog, the area (the page's map, an area drawn there, anywhere, or one
  chosen of MIKAGE's: 保存した範囲, 共有の関心地域, 個人の関心地域・地点,
  管理番号リスト, a layer of QGIS — core/feed_areas.py), 撮像日時 (the last n days, or dates),
  登録日時, sensors, the angle, the azimuth and 「フリーワード」. The page
  searches again every few minutes while it is open; what is new since its
  last search is its 「新着」.
* Kept by MIKAGE in a small SQLite file of the profile (FeedStore), not by
  the browser (whose storage is the port's, and which keeps no business data
  of MIKAGE's): the conditions named and saved, and the last ones used with
  the interval (put back in the page's boxes when it is opened; it searches
  when 「この条件で表示」 is pressed).
* 判読済み (2026-12-18, core/image_done.py): the images the person has gone
  through, in the settings file's `imageDone` table (TBL_IMAGE_DONE: their own
  rows, on every PC; 「判読の履歴」 lists them). Opening an image does not mark it.
* 画像の評価 (2026-12-18, `imageReviews`, core/image_reviews.py): each card's
  rating as the image catalog's column shows it, and each 共有の関心地域 line
  of 「写っている地物」 with its area's rating, read again at every search.
* 「向き」・「投影法を画像に合わせる」 (2026-12-22, tsudo 「それはオプションとしてほしい
  な」): how the map is turned for the images opened, shown on the page too:
  the image catalog dock's own two settings (`view`), chosen at either place.

The QGIS side (qgis_io/feed_web.py) gives `FeedEnv`: the catalogs, the
client, the files, the areas of interest, the thumbnails and the commands
that need QGIS's main thread; `python3 -m mikage.core.analysis_server` gives
one without QGIS for the page's browser tests (`PlainEnv`).
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Optional, Protocol, Sequence

from .catalog.api import (
    SENSOR_SEPARATOR, CatalogConfig, CatalogLayerInfo, CatalogRecord, CatalogSearch, PathError, catalog_entries,
    contents_lines, contents_of, merge_records, read_catalog_layer, record_of, search_query, sensors_of, thumbnail_address, unmet,
)
from .esri import quote
from . import classification, time_display
from .feed_areas import CHOSEN, area_choice, shown
from .map_view import ORIENTATIONS, ORIENTATION_LABELS
from .util import js_string

#: How often the page searches again (minutes; 0: not by itself), and the first time.
INTERVALS = (1, 5, 10, 30, 0)
DEFAULT_INTERVAL = 5
#: The newest images one search keeps (of every catalog together): the page is for what came in lately.
MAX_IMAGES = 1000
#: 「判読の履歴」: the days back it shows by default, and at most.
HISTORY_DAYS, MAX_HISTORY_DAYS = 30, 366
#: Conditions saved at most.
MAX_SAVED = 200
#: Images known by key at most (those of the last searches; the page's cards are among them).
MAX_KNOWN = 5000
#: 撮像日時・登録日時 「直近 n 日」 at most.
MAX_DAYS = 3650
#: The image ids counted in one question of 観測記録.
COUNT_CHUNK = 200
#: The most points an area (drawn or chosen) is kept with.
MAX_AREA_POINTS = 20_000


class FeedError(ValueError):
    """What the page sent cannot be done (told to it as it is)."""


# ---- the conditions ---------------------------------------------------------------------------------


def _text(value: Any, limit: int = 500) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        if isinstance(value, str) and value.strip():
            try:
                value = float(value)
            except ValueError:
                return None
        else:
            return None
    return float(value) if math.isfinite(value) else None


_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?$")


def _when(value: Any) -> str:
    text = _text(value, 30).replace("T", " ")
    return text if _DAY.match(text) else ""


def _period(value: Any) -> dict[str, Any]:
    """A period of the page: {kind: "days", days} (the last n days), {kind: "dates", from, to} or {kind: "none"}."""
    v = value if isinstance(value, dict) else {}
    kind = v.get("kind")
    if kind == "days":
        days = _number(v.get("days"))
        if days is not None and days > 0:
            return {"kind": "days", "days": min(MAX_DAYS, round(days, 3))}
    if kind == "dates":
        start, end = _when(v.get("from")), _when(v.get("to"))
        if start or end:
            return {"kind": "dates", "from": start, "to": end}
    return {"kind": "none"}


def _ring(points: Any) -> Optional[list[list[float]]]:
    if not isinstance(points, list):
        return None
    out = []
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            return None
        x, y = _number(p[0]), _number(p[1])
        if x is None or y is None or not (-540 <= x <= 540 and -90 <= y <= 90):
            return None
        out.append([x, y])
    if len(out) < 3:
        return None
    if out[0] != out[-1]:
        out.append(list(out[0]))
    return out


def _rings(value: Any) -> Optional[list[list[list[float]]]]:
    if not isinstance(value, list):
        return None
    rings = [r for r in (_ring(x) for x in value) if r is not None]
    if not rings or sum(len(r) for r in rings) > MAX_AREA_POINTS:
        return None
    return rings


def _box(value: Any) -> Optional[list[float]]:
    if not isinstance(value, list) or len(value) != 4:
        return None
    nums = [_number(v) for v in value]
    if any(n is None for n in nums):
        return None
    west, south, east, north = nums  # type: ignore[misc]
    if not (west < east and south < north):
        return None
    return [max(-180.0, west), max(-90.0, south), min(180.0, east), min(90.0, north)]


def _area(value: Any) -> dict[str, Any]:
    """
    The area of the page: {kind: "map", box} (the page's map as it is shown),
    {kind: "drawn", rings} (drawn on it, WGS 84), one chosen of MIKAGE's
    {kind: "saved" | "region" | "interest" | "list" | "layer", id, name} (read
    by MIKAGE at each search, core/feed_areas.py) or {kind: "none"}.
    """
    v = value if isinstance(value, dict) else {}
    kind = v.get("kind")
    if kind in CHOSEN:
        return area_choice(kind, v) or {"kind": "none"}
    if kind == "map":
        box = _box(v.get("box"))
        return {"kind": "map", "box": box} if box else {"kind": "map"}
    if kind == "drawn":
        rings = _rings(v.get("rings"))
        if rings:
            return {"kind": "drawn", "rings": rings}
    return {"kind": "none"}


def conditions_of(value: Any) -> dict[str, Any]:
    """
    The page's conditions as MIKAGE keeps them (what it does not know left
    out, every value checked): catalog ('' for the first entry, 「すべての
    カタログ」 when there is one), area, acquired, registered, sensors,
    maxAngle, azimuthFrom / azimuthTo, keyword.
    """
    v = value if isinstance(value, dict) else {}
    sensors = v.get("sensors")
    sensors = [s for s in (_text(x, 200) for x in sensors) if s][:100] if isinstance(sensors, list) else []
    out: dict[str, Any] = {
        "catalog": _text(v.get("catalog"), 300),
        "area": _area(v.get("area")),
        "acquired": _period(v.get("acquired", {"kind": "days", "days": 7})),
        "registered": _period(v.get("registered")),
        "sensors": list(dict.fromkeys(sensors)),
        "keyword": _text(v.get("keyword"), 300),
    }
    angle = _number(v.get("maxAngle"))
    if angle is not None and 0 <= angle <= 90:
        out["maxAngle"] = angle
    a, b = _number(v.get("azimuthFrom")), _number(v.get("azimuthTo"))
    if a is not None and b is not None:
        out["azimuthFrom"], out["azimuthTo"] = a % 360, b % 360
    return out


#: The page's display choices kept with the last conditions (on or off): 未判読のみ, 前の画像を閉じる, ブラウザの通知.
CHOICES = ("undoneOnly", "closePrevious", "notify")


def choices_of(value: Any) -> dict[str, bool]:
    v = value if isinstance(value, dict) else {}
    return {k: v.get(k) is True for k in CHOICES}


def interval_of(value: Any) -> float:
    n = _number(value)
    return n if n is not None and n in INTERVALS else DEFAULT_INTERVAL


def _local(t: datetime) -> str:
    return t.strftime("%Y-%m-%d %H:%M")


def _bounds(period: dict[str, Any], now: datetime) -> tuple[str, str]:
    if period.get("kind") == "days":
        return _local(now - timedelta(days=float(period["days"]))), ""
    if period.get("kind") == "dates":
        return period.get("from", ""), period.get("to", "")
    return "", ""


def search_of(conditions: dict[str, Any], now: Optional[datetime] = None) -> CatalogSearch:
    """
    The catalog search of the conditions (「直近 n 日」 from now, in the person's zone as the catalog's periods are:
    core/time_display.py).
    """
    now = now or time_display.now().replace(tzinfo=None)
    acquired_from, acquired_to = _bounds(conditions.get("acquired") or {}, now)
    registered_from, registered_to = _bounds(conditions.get("registered") or {}, now)
    return CatalogSearch(
        acquired_from=acquired_from, acquired_to=acquired_to, registered_from=registered_from, registered_to=registered_to,
        sensor=SENSOR_SEPARATOR.join(conditions.get("sensors") or []), max_angle=conditions.get("maxAngle"),
        azimuth_from=conditions.get("azimuthFrom"), azimuth_to=conditions.get("azimuthTo"), keyword=conditions.get("keyword") or "",
    )


# ---- what MIKAGE keeps --------------------------------------------------------------------------------


class FeedStore:
    """
    The saved conditions and the last ones used, in a
    SQLite file of this PC's profile (one connection per call: the page's
    requests come in threads of their own).
    """

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        with self._open() as db:
            db.execute("CREATE TABLE IF NOT EXISTS saved (name TEXT PRIMARY KEY, body TEXT NOT NULL, updated REAL NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def _open(self) -> sqlite3.Connection:
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        return db

    def _do(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        with self._lock:
            db = self._open()
            try:
                with db:
                    return work(db)
            finally:
                db.close()

    # The conditions saved

    def saved(self) -> list[dict[str, Any]]:
        """Every saved conditions, by name: {name, conditions, interval, updated}."""
        rows = self._do(lambda db: db.execute("SELECT name, body, updated FROM saved").fetchall())
        out = []
        for name, body, updated in rows:
            try:
                value = json.loads(body)
            except ValueError:
                continue
            out.append({"name": name, "conditions": conditions_of(value.get("conditions")), "interval": interval_of(value.get("interval")),
                        "updated": updated})
        return sorted(out, key=lambda s: s["name"].casefold())

    def save(self, name: str, conditions: Any, interval: Any, now: Optional[float] = None) -> dict[str, Any]:
        name = _name(name)
        body = json.dumps({"conditions": conditions_of(conditions), "interval": interval_of(interval)}, ensure_ascii=False)

        def work(db: sqlite3.Connection) -> None:
            there = db.execute("SELECT 1 FROM saved WHERE name = ?", (name,)).fetchone()
            if there is None and db.execute("SELECT COUNT(*) FROM saved").fetchone()[0] >= MAX_SAVED:
                raise FeedError(f"保存可能な条件は {MAX_SAVED} 件まで（使わないものを削除）")
            db.execute("INSERT OR REPLACE INTO saved (name, body, updated) VALUES (?, ?, ?)", (name, body, now or time.time() * 1000))

        self._do(work)
        return next(s for s in self.saved() if s["name"] == name)

    def rename(self, name: str, to: str) -> None:
        name, to = _name(name), _name(to)

        def work(db: sqlite3.Connection) -> None:
            if db.execute("SELECT 1 FROM saved WHERE name = ?", (name,)).fetchone() is None:
                raise FeedError(f"保存した条件「{name}」なし")
            if name != to and db.execute("SELECT 1 FROM saved WHERE name = ?", (to,)).fetchone() is not None:
                raise FeedError(f"「{to}」はもうある（別の名前に）")
            db.execute("UPDATE saved SET name = ? WHERE name = ?", (to, name))

        self._do(work)
        last = self.last()
        if last and last.get("name") == name:
            self.set_last({**last, "name": to})

    def delete(self, name: str) -> None:
        name = _name(name)
        self._do(lambda db: db.execute("DELETE FROM saved WHERE name = ?", (name,)))
        last = self.last()
        if last and last.get("name") == name:
            self.set_last({**last, "name": ""})

    # The last conditions

    def last(self) -> Optional[dict[str, Any]]:
        """The conditions last shown (and their interval, and the saved name they came from), or None."""
        row = self._do(lambda db: db.execute("SELECT value FROM state WHERE key = 'last'").fetchone())
        if row is None:
            return None
        try:
            value = json.loads(row[0])
        except ValueError:
            return None
        return {"conditions": conditions_of(value.get("conditions")), "interval": interval_of(value.get("interval")),
                "name": _text(value.get("name"), 100), "choices": choices_of(value.get("choices"))}

    def set_last(self, value: Any) -> dict[str, Any]:
        v = value if isinstance(value, dict) else {}
        kept = {"conditions": conditions_of(v.get("conditions")), "interval": interval_of(v.get("interval")), "name": _text(v.get("name"), 100),
                "choices": choices_of(v.get("choices"))}
        body = json.dumps(kept, ensure_ascii=False)
        self._do(lambda db: db.execute("INSERT OR REPLACE INTO state (key, value) VALUES ('last', ?)", (body,)))
        return kept


def _name(value: Any) -> str:
    name = _text(value, 100)
    if not name:
        raise FeedError("名前を入れる")
    return name


# ---- what MIKAGE gives ---------------------------------------------------------------------------------


class Located(Protocol):
    """Where an image's files are (qgis_io/catalog_io.RecordImages): the folder or file, the files in it, whether there are more."""
    place: str
    files: list[str]
    more: bool


class FeedEnv(Protocol):
    """What the feed needs of MIKAGE (qgis_io/feed_web.py; PlainEnv without QGIS)."""

    def catalogs(self) -> list[CatalogConfig]: ...  # the settings file's image catalogs (this mode's)

    def client(self) -> Any: ...  # an EsriClient (MIKAGE's sign-in)

    def files(self, record: CatalogRecord, catalog: CatalogConfig, cancelled: Callable[[], bool]) -> Optional[Located]: ...

    def sections(self, geometry: Optional[dict]) -> list[tuple[str, list[Any]]]: ...  # 写っている地物 before the layers

    def areas(self) -> dict[str, Any]: ...  # the areas to choose from (core/feed_areas.choices)

    # A chosen area's shape to search over ({rings}, {paths} or {points}, WGS 84) and notes; FeedError when there is none.
    def shape(self, area: dict[str, Any]) -> tuple[dict[str, Any], list[str]]: ...

    def save_area(self, name: str, rings: list) -> dict[str, Any]: ...  # an area drawn kept in 保存した範囲: its choice

    def thumbnail(self, address: str) -> Optional[bytes]: ...

    def observation_store(self) -> Any: ...  # the records' store (ObservationStoreConfig) or None

    def command(self, name: str, catalog: CatalogConfig, record: CatalogRecord, extra: dict[str, Any]) -> dict[str, Any]: ...

    def ready(self) -> Optional[str]: ...  # why the feed cannot search now (no settings file…), or None

    def done_source(self) -> Any: ...  # `imageDone` (判読済み, TBL_IMAGE_DONE) or None

    def review_source(self) -> Any: ...  # `imageReviews` (画像の評価, TBL_IMAGE_REVIEW) or None

    def user(self) -> str: ...  # the person's user name (editTracking's)

    def view(self) -> Optional[tuple[str, bool]]: ...  # 「向き」 (ORIENTATIONS' key)・「投影法を画像に合わせる」 now (None: no answer)

    def set_view(self, orientation: Optional[str], match: Optional[bool]) -> None: ...  # either chosen (None: as it is)


@dataclass
class Known:
    """An image found by a search: its catalog and record, and what was found out about it."""
    catalog: CatalogConfig
    record: CatalogRecord
    located: Optional[Located] = None
    located_failure: str = ""
    contents: dict[str, Any] = field(default_factory=dict)


#: The roles a catalog maps that the page's cards show (core/catalog/search.list_columns' order).
ROLES = ("id", "acquired", "registered", "systemRegistered", "sensor", "angle", "azimuth")
#: The images read from one catalog in one question when a card needs its record (`_read_refs`).
READ_CHUNK = 100


@dataclass
class ImageRef:
    """
    An image the page found (`marks`): its id, the text 判読済み keeps of it
    (the catalogs it is in, the sensor, the time taken) and its versions —
    (catalog label, object id), the one shown first — that MIKAGE reads when
    a card needs the record. `stamp`: the page's fingerprint of the
    attributes (a new one: read again).
    """
    id: str
    catalogs: str
    sensor: str
    acquired: Optional[int]
    versions: list[tuple[str, str]]
    stamp: str


def _ref_of(item: Any) -> Optional[tuple[str, ImageRef]]:
    """One image of `marks` (key, its ref), None when it is not one."""
    if not isinstance(item, dict):
        return None
    key = _text(item.get("key"), 1000)
    versions = []
    for v in item.get("versions") if isinstance(item.get("versions"), list) else []:
        if not isinstance(v, dict):
            continue
        label, oid = _text(v.get("catalog"), 300), v.get("oid")
        if label and (_whole(oid) is not None):
            versions.append((label, str(_whole(oid))))
    if not key or not versions:
        return None
    acquired = _number(item.get("acquired"))
    return key, ImageRef(_text(item.get("id"), 500), _text(item.get("catalogs"), 1000) or versions[0][0], _text(item.get("sensor"), 300),
                         int(acquired) if acquired is not None else None, versions[:20], _text(item.get("stamp"), 100))


def _whole(value: Any) -> Optional[int]:
    """A whole number (an object id), None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,18}", value.strip()):
        return int(value.strip())
    return None


def _rings_of(geometry: Optional[dict]) -> Optional[list]:
    if not isinstance(geometry, dict):
        return None
    rings = geometry.get("rings")
    if isinstance(rings, list) and rings:
        return rings
    corners = [geometry.get(k) for k in ("xmin", "ymin", "xmax", "ymax")]
    if all(isinstance(v, (int, float)) for v in corners):
        w, s, e, n = corners
        return [[[w, s], [e, s], [e, n], [w, n], [w, s]]]
    return None


def _lines(lines: Sequence[Any]) -> list[dict[str, Any]]:
    """The page's lines: a text, or (text, colour) and (text, colour, key): a 共有の関心地域's key, which its rating goes by."""
    out = []
    for line in lines:
        if isinstance(line, tuple):
            out.append({"text": str(line[0]), "color": line[1] or None, **({"key": str(line[2])} if len(line) > 2 and line[2] else {})})
        else:
            out.append({"text": str(line), "color": None})
    return out


def org_lines(areas: Sequence[Any], categories: Optional[Sequence[Any]] = None) -> list[tuple[str, str, str]]:
    """
    The 共有の関心地域 lines of a card (core/named_areas.section_lines: name,
    category and colour) with each area's key as 画像の評価 names its rows.
    """
    from .image_reviews import area_key
    from .named_areas import area_sort_key, section_lines

    ordered = sorted(areas, key=area_sort_key)
    return [(text, color, area_key(a.id, a.name)) for (text, color), a in zip(section_lines(ordered, categories), ordered)]


def review_value(rows: Sequence[Any]) -> Optional[dict[str, Any]]:
    """
    A card's 画像の評価 (core/image_reviews.ImageReview rows of the image): the
    text and the rating of the image catalog's column, a line per row, and
    each named area's rating by its key; None for none.
    """
    from .image_reviews import catalog_rating, catalog_text, lines_of

    if not rows:
        return None
    whole = next((r for r in rows if r.whole), None)
    return {"text": catalog_text(rows), "rating": catalog_rating(rows), "lines": lines_of(rows),
            "whole": whole.detail_text() if whole is not None else "",
            "areas": {r.key: r.detail_text() for r in rows if not r.whole}}


def entry_info(catalogs: Sequence[CatalogConfig]) -> list[dict[str, Any]]:
    """The catalog box's entries (「すべてのカタログ」 first when there is one) and which conditions each can take."""
    out = []
    for e in catalog_entries(catalogs):
        roles = {}
        for role in ("acquired", "registered", "sensor", "angle", "azimuth"):
            mapping = next((c for c in e.catalogs if c.fields.get(role)), None)
            if mapping is not None:
                roles[role] = mapping.label_of(role)
        out.append({"label": e.label, "kind": e.kind, "roles": roles, "keyword": e.keyword_fields, "files": e.image_files,
                    "withoutFiles": e.without_files})
    return out


class Feed:
    """The `mikage/feed/…` addresses of the page's server: see the module's text."""

    def __init__(self, env: FeedEnv, store: FeedStore, now: Callable[[], datetime] = datetime.now):
        self.env, self.store, self.now = env, store, now
        self._known: "OrderedDict[str, Known]" = OrderedDict()
        #: The images the page's last searches found (`marks`), by key: read when a card needs them.
        self._refs: "OrderedDict[str, ImageRef]" = OrderedDict()
        #: Each catalog's layer as read, by its URL, with the catalog it was read for (another after a new settings file).
        self._layers: dict[str, tuple[CatalogConfig, CatalogLayerInfo]] = {}
        self._lock = threading.Lock()

    # ---- the addresses ----------------------------------------------------------------------------

    def handle(self, method: str, path: str, query: dict[str, list[str]], body: Any) -> tuple[int, Any, str]:
        """
        One request (`path` after `mikage/feed`): (status, value, type). JSON
        answers are values (the server writes them); a thumbnail is bytes.
        """
        routes: dict[tuple[str, str], Callable[[], Any]] = {
            ("GET", "/state"): self.state,
            ("GET", "/sensors"): lambda: self.sensors((query.get("catalog") or [""])[0]),
            ("GET", "/thumb"): lambda: self.thumb((query.get("key") or [""])[0]),
            ("POST", "/plan"): lambda: self.plan(_field(body, "conditions")),
            ("POST", "/marks"): lambda: self.marks(body),
            ("POST", "/details"): lambda: self.details(_text(_field(body, "key"), 1000)),
            ("POST", "/done"): lambda: self.set_done(_field(body, "keys"), _field(body, "done") is not False),
            ("GET", "/history"): lambda: self.history((query.get("days") or [""])[0]),
            ("POST", "/open"): lambda: self.command("open", body),
            ("POST", "/map"): lambda: self.command("map", body),
            ("POST", "/record"): lambda: self.command("record", body),
            ("POST", "/last"): lambda: {"last": self.store.set_last(body)},
            ("POST", "/save"): lambda: self.save(body),
            ("POST", "/rename"): lambda: self.rename(body),
            ("POST", "/delete"): lambda: self.delete(body),
            ("GET", "/areas"): self.areas,
            ("POST", "/areas/save"): lambda: self.save_area(body),
            ("GET", "/view"): self.view,
            ("POST", "/view"): lambda: self.set_view(body),
        }
        work = routes.get((method, path))
        if work is None:
            return 404, {"error": {"code": 404, "message": "ない"}}, "json"
        try:
            value = work()
        except FeedError as error:
            return 400, {"error": {"code": 400, "message": str(error)}}, "json"
        if isinstance(value, tuple):  # a picture
            return 200, value[1], value[0]
        return 200, value, "json"

    def state(self) -> dict[str, Any]:
        """What the page shows first: the catalogs, the saved and last conditions, the areas to choose, the intervals."""
        why = self.env.ready()
        catalogs = [] if why else self.env.catalogs()
        return {
            "problem": why or ("" if catalogs else "設定ファイルに画像カタログ（imageCatalogs）なし"),
            "catalogs": entry_info(catalogs), "saved": self.store.saved(), "last": self.store.last(), "areas": self.areas(),
            "intervals": list(INTERVALS), "defaultInterval": DEFAULT_INTERVAL, "observations": self.env.observation_store() is not None,
            "maxImages": MAX_IMAGES, "done": not why and self.env.done_source() is not None,
            "reviews": not why and self.env.review_source() is not None, "historyDays": HISTORY_DAYS, "view": self._view(),
        }

    def _view(self) -> Optional[dict[str, Any]]:
        now = self.env.view()
        if now is None:
            return None
        return {"orientation": now[0], "matchCrs": now[1], "orientations": [{"id": k, "label": ORIENTATION_LABELS[k]} for k in ORIENTATIONS]}

    def view(self) -> dict[str, Any]:
        """「向き」・「投影法を画像に合わせる」 as they are now (the page asks again as it comes in front: changed in the dock meanwhile)."""
        now = self._view()
        if now is None:
            raise FeedError("QGIS が応答しない（少し待ってもう一度）")
        return now

    def set_view(self, body: Any) -> dict[str, Any]:
        """Either of them chosen on the page ({orientation?, matchCrs?}): the image catalog's too, from the next image opened."""
        orientation, match = _field(body, "orientation"), _field(body, "matchCrs")
        if orientation is not None and orientation not in ORIENTATIONS:
            raise FeedError("「向き」の値が不明")
        self.env.set_view(orientation, match if isinstance(match, bool) else None)
        return self.view()

    def areas(self) -> dict[str, Any]:
        """The areas the 範囲 box offers (core/feed_areas.choices); none of MIKAGE's when they cannot be listed now."""
        try:
            return self.env.areas()
        except Exception:  # noqa: BLE001 (not read yet or failed: the box with the page's own areas only)
            from .feed_areas import choices

            return choices()

    def save_area(self, body: Any) -> dict[str, Any]:
        """「保存…」 of an area drawn: kept in 保存した範囲 (as the image catalog's), and the areas offered again."""
        rings = _rings(_field(body, "rings"))
        if not rings:
            raise FeedError("頂点が 3 つ以上の範囲だけ保存可能")
        name = _text(_field(body, "name"), 100)
        if not name:
            raise FeedError("範囲の名前を入力")
        return {"saved": self.env.save_area(name, rings), "areas": self.areas()}

    def _entry(self, label: str):
        catalogs = self.env.catalogs()
        entries = catalog_entries(catalogs)
        if not entries:
            raise FeedError("設定ファイルに画像カタログ（imageCatalogs）なし")
        if not label:
            return entries[0]
        found = next((e for e in entries if e.label == label), None)
        if found is None:
            raise FeedError(f"画像カタログ「{label}」が設定ファイルになし（カタログを選び直す）")
        return found

    def sensors(self, label: str) -> dict[str, Any]:
        """The sensors to choose from (every catalog of the entry's, each once)."""
        entry = self._entry(label)
        client = self.env.client()
        names: list[str] = []
        for c in entry.catalogs:
            names += sensors_of(client, c, None)
        return {"sensors": sorted(dict.fromkeys(names), key=lambda s: s.casefold())}

    # ---- searching --------------------------------------------------------------------------------

    def _layer(self, client, catalog: CatalogConfig) -> CatalogLayerInfo:
        kept = self._layers.get(catalog.url)
        if kept is None or kept[0] is not catalog:
            kept = self._layers[catalog.url] = (catalog, read_catalog_layer(client, catalog, None))
        return kept[1]

    def _where(self, area: dict[str, Any]) -> tuple[Any, Optional[dict[str, Any]], list[str]]:
        """
        What to search over (search_catalog's box or shape), the shape to draw
        on the page's map, and notes; FeedError when there is nothing to search over.
        """
        kind = area.get("kind")
        if kind == "map":
            box = area.get("box")
            if not box:
                raise FeedError("地図の範囲なし（範囲を「なし」で全域）")
            w, s, e, n = box
            return list(box), {"rings": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}, []
        if kind == "drawn":
            shape = {"rings": area["rings"]}
            return shape, shape, []
        if kind in CHOSEN:
            shape, notes = self.env.shape(area)
            return shape, shown(shape), list(notes)
        return None, None, []

    def plan(self, value: Any) -> dict[str, Any]:
        """
        How the page searches (2026-12-19, tsudo 「画像カタログの検索とか回るとミカゲ側がちと重くなる」:
        the page asks the catalogs itself, ArcGIS へ直接 or through `mikage/esri`): for each catalog
        of the entry, its query (core/catalog/search.search_query: the conditions as its WHERE, over
        the area), how it pages, its roles and columns; the area to draw and notes. MIKAGE reads
        only the layers' information (once) and the areas chosen of its own.
        """
        why = self.env.ready()
        if why:
            raise FeedError(why)
        conditions = conditions_of(value)
        entry = self._entry(conditions["catalog"])
        search = search_of(conditions, self.now())
        box, drawn, notes = self._where(conditions["area"])
        client = self.env.client()
        several = entry.several
        catalogs = []
        for c in entry.catalogs:
            missing = unmet(c, search)
            if missing:
                if not several:
                    raise FeedError(f"{c.label}: {'・'.join(missing)}の属性なし（この条件では検索不可）")
                notes.append(f"{c.label}: {'・'.join(missing)}の属性がないため対象外")
                continue
            try:
                layer = self._layer(client, c)
                params, order = search_query(client, c, layer, search, box, None)
            except Exception as error:  # noqa: BLE001 (one catalog of several failing: the others go on)
                if not several:
                    raise FeedError(f"{c.label} の検索に失敗: {error}") from None
                notes.append(f"{c.label}: 検索に失敗（{error}）")
                continue
            catalogs.append({
                "label": c.label, "url": c.url, "group": c.group or "", "params": params, "order": order or "",
                "objectIdField": layer.object_id_field, "paging": layer.paging, "pageSize": layer.max_record_count,
                "fields": {role: c.fields.get(role) or "" for role in ROLES}, "source": list(c.fields.get("source") or []),
                "labels": {role: c.label_of(role) for role in ROLES if c.fields.get(role)},
                "columns": [{"field": col["field"], "label": col["label"]} for col in c.columns],
                "azimuthRules": [r.to_json() for r in c.azimuth_rules],
                "files": c.image_files, "thumb": c.thumbnail is not None, "sections": bool(c.footprint_layers),
            })
        return {"catalog": entry.label, "catalogs": catalogs, "notes": notes, "area": drawn, "conditions": conditions,
                "max": MAX_IMAGES, "personal": self._has_sections()}

    def marks(self, body: Any) -> dict[str, Any]:
        """
        The images the page's search found (its cards, MAX_IMAGES at most): kept
        by key (read again from their catalogs when a card first needs more:
        its thumbnail, files, features or a command), and by image id the
        person's 判読済み, 画像の評価 and how many 観測記録 each has (`cap`: a
        dashboard's 表示の上限; the records within it).
        """
        why = self.env.ready()
        if why:
            raise FeedError(why)
        items = _field(body, "images")
        if not isinstance(items, list):
            raise FeedError("画像の一覧なし")
        refs: dict[str, ImageRef] = {}
        for item in items[:MAX_IMAGES]:
            found = _ref_of(item)
            if found is not None:
                refs[found[0]] = found[1]
        with self._lock:
            for key, ref in refs.items():
                old = self._refs.pop(key, None)
                self._refs[key] = ref
                if old is None or old.stamp != ref.stamp or old.versions != ref.versions:
                    self._known.pop(key, None)
            while len(self._refs) > MAX_KNOWN:
                gone, _ref = self._refs.popitem(last=False)
                self._known.pop(gone, None)
        client = self.env.client()
        ids = [r.id for r in refs.values() if r.id]
        counts, count_problem = self._counts(client, ids, classification.cap_of(_field(body, "cap")))
        done, done_problem = self._done(client, ids)
        reviews, review_problem = self._reviews(client, ids)
        return {
            "records": counts, "done": done,
            "reviews": None if reviews is None else {i: review_value(rows) for i, rows in reviews.items()},
            "notes": [n for n in (count_problem, done_problem, review_problem) if n],
        }

    def _has_sections(self) -> bool:
        try:
            return bool(self.env.sections(None))
        except Exception:  # noqa: BLE001
            return False

    def _done(self, client, ids: Sequence[str]) -> tuple[Optional[dict[str, Optional[int]]], str]:
        """The person's 判読済み of the images by id (None without the table, or when it could not be read) and why not."""
        from .image_done import done_of

        source = self.env.done_source()
        if source is None:
            return None, ""
        try:
            return done_of(client, source, self.env.user(), ids), ""
        except Exception as error:  # noqa: BLE001 (the cards without the marks)
            return None, f"判読済みの取得に失敗（{error}）"

    def _reviews(self, client, ids: Sequence[str]) -> tuple[Optional[dict[str, list]], str]:
        """画像の評価 of the images by id (None without the table, or when it could not be read) and why not."""
        from .image_reviews import load_reviews

        source = self.env.review_source()
        if source is None:
            return None, ""
        try:
            found = load_reviews(client, source, [i.strip() for i in ids if i and i.strip()])
        except Exception as error:  # noqa: BLE001 (the cards without the ratings)
            return None, f"画像の評価の取得に失敗（{error}）"
        out: dict[str, list] = {}
        for image_id, rows in found.items():
            out.setdefault(image_id.strip(), []).extend(rows)
        return out, ""

    def _counts(self, client, ids: Sequence[str], cap: Optional[classification.Cap] = None) -> tuple[Optional[dict[str, int]], str]:
        """How many 観測記録 (not deleted) each image id has (None without a store), and why not counted."""
        store = self.env.observation_store()
        if store is None:
            return None, ""
        try:
            return record_counts(client, store, ids, cap), ""
        except Exception as error:  # noqa: BLE001 (the cards without the counts)
            return None, f"観測記録の数の集計に失敗（{error}）"

    # ---- one card ---------------------------------------------------------------------------------

    def _kept(self, key: str, catalogs: Sequence[CatalogConfig]) -> Optional[Known]:
        """
        What is known of an image; None when nothing is, or when it is of the settings file before (tsudo 2026-12-28:
        its files by the `imagePatterns` of then until QGIS was started again): `catalogs` are made anew at each reading.
        """
        known = self._known.get(key)
        return known if known is not None and any(known.catalog is c for c in catalogs) else None

    def _known_of(self, key: str) -> Known:
        """An image the page found (`marks`): read from its catalogs the first time a card needs it."""
        with self._lock:
            known = self._kept(key, self.env.catalogs())
            ref = self._refs.get(key)
        if known is not None:
            return known
        if ref is None:
            raise FeedError("この画像はもう一覧になし（最新を取得）")
        self._read_refs(key, ref)
        with self._lock:
            known = self._known.get(key)
        if known is None:
            raise FeedError("この画像はもう一覧になし（最新を取得）")
        return known

    def _read_refs(self, key: str, ref: "ImageRef") -> None:
        """
        Reads an image's versions by object id, and with them those of the
        other images found not read yet in the same catalogs (READ_CHUNK a
        catalog: the thumbnails of a page of cards in a few questions).
        """
        order = self.env.catalogs()
        catalogs = {}
        for c in order:
            catalogs.setdefault(c.label, c)
        wanted: dict[str, list[str]] = {}
        for label, oid in ref.versions:
            wanted.setdefault(label, []).append(oid)
        with self._lock:
            others = [(k, r) for k, r in reversed(self._refs.items()) if k != key and self._kept(k, order) is None]
        for _k, r in others:
            for label, oid in r.versions:
                if label in wanted and len(wanted[label]) < READ_CHUNK and oid not in wanted[label]:
                    wanted[label].append(oid)
        client = self.env.client()
        read: dict[tuple[str, str], CatalogRecord] = {}
        for label, oids in wanted.items():
            c = catalogs.get(label)
            if c is None:
                continue
            layer = self._layer(client, c)
            answer = client.ask(f"{c.url}/query", {
                "objectIds": ",".join(oids), "outFields": "*", "returnGeometry": "true", "outSR": "4326",
            }, None)
            oid_field = answer.get("objectIdFieldName") or layer.object_id_field
            for feature in answer.get("features") or []:
                if isinstance(feature, dict):
                    r = record_of(feature, c, oid_field)
                    r.catalog = c
                    read[(label, js_string(r.object_id))] = r
        with self._lock:
            for k, r in [(key, ref), *others]:
                versions = [read[v] for v in r.versions if v in read]
                if not versions or self._kept(k, order) is not None or self._refs.get(k) is not r:
                    continue
                record = merge_records(versions, order)[0] if len(versions) > 1 else versions[0]
                self._known[k] = Known(record.catalog or versions[0].catalog, record)

    def details(self, key: str) -> dict[str, Any]:
        """
        A card's 「画像ファイル」 (found once; a failure looked for again next
        time) and 「写っている地物」: the person's areas and points of interest
        and the shared areas of interest over it, then each `footprintLayers`
        layer's features over it (asked once).
        """
        known = self._known_of(key)
        catalog, record = known.catalog, known.record
        out: dict[str, Any] = {"key": key}
        if catalog.image_files:
            if known.located is None:
                try:
                    known.located = self.env.files(record, catalog, lambda: False)
                    known.located_failure = "" if known.located is not None else "見つからない"
                except PathError as error:
                    known.located_failure = str(error)
                except Exception as error:  # noqa: BLE001 (told on the card, looked for again next time)
                    known.located_failure = str(error) or type(error).__name__
            where = known.located
            out["files"] = {"names": _file_names(where), "more": bool(where.more)} if where is not None else \
                {"names": [], "problem": known.located_failure}
        sections = []
        try:
            for heading, lines in self.env.sections(record.geometry):
                sections.append({"heading": heading, "lines": _lines(lines)})
        except Exception as error:  # noqa: BLE001
            sections.append({"heading": "関心地域", "lines": _lines([f"取得に失敗: {error}"])})
        client = None
        for layer in catalog.footprint_layers:
            k = layer.key()
            found = known.contents.get(k)
            if found is None:
                client = client or self.env.client()
                try:
                    found = known.contents[k] = contents_of(client, layer, record.geometry, None)
                except Exception as error:  # noqa: BLE001 (asked again next time)
                    sections.append({"heading": layer.label, "lines": _lines([f"照合に失敗: {error}"])})
                    continue
            lines: list[Any] = contents_lines(found)
            if layer.background is not None and found.texts:
                lines = [(text, layer.background.color_for(found.value_at(i))) for i, text in enumerate(found.texts)]
            if found.cut:
                lines.append(f"（先頭の {found.read} 件まで）")
            sections.append({"heading": f"{layer.label}（{found.count} 件）", "lines": _lines(lines)})
        out["sections"] = sections
        # 個人・共有の関心地域 still being read: the page asks again in a moment.
        out["pending"] = any(line["text"] == "取得中…" for section in sections for line in section["lines"])
        return out

    def thumb(self, key: str) -> tuple[str, bytes]:
        """The card's thumbnail (MIKAGE fetches it with its sign-in and keeps it in its cache)."""
        known = self._known_of(key)
        catalog = known.catalog
        if catalog.thumbnail is None:
            raise FeedError("このカタログにはサムネイルなし")
        address = thumbnail_address(catalog.thumbnail, known.record.feature(), catalog.fields, None)
        if not address:
            raise FeedError("サムネイルの URL は作成不可")
        body = self.env.thumbnail(address)
        if not body:
            raise FeedError("サムネイルは取得不可")
        return picture_type(body), body

    # ---- what the cards do ------------------------------------------------------------------------

    def set_done(self, keys: Any, done: bool) -> dict[str, Any]:
        """
        「判読済み」 (or its 取消) of cards: the person's rows in `imageDone`
        added (once an image) or deleted; when each card is marked now (None: not), and the table written (`wrote`: the page
        reads again what it shows of it).
        """
        from .esri import EsriError
        from .image_done import Done, mark, unmark

        source = self.env.done_source()
        if source is None:
            raise FeedError("設定ファイルに imageDone（判読済みの表）なし。管理者に連絡")
        keys = list(dict.fromkeys(k for k in (_text(x, 1000) for x in keys) if k)) if isinstance(keys, list) else []
        with self._lock:
            found = {k: self._refs[k] for k in keys if k in self._refs}
        if not found:
            raise FeedError("この画像はもう一覧になし（最新を取得）")
        items = {k: Done(image_id=r.id.strip(), catalog=r.catalogs, sensor=r.sensor, image_time=r.acquired)
                 for k, r in found.items() if r.id.strip()}
        if not items:
            raise FeedError("画像 ID のない画像は判読済みに不可")
        client, user = self.env.client(), self.env.user()
        try:
            if done:
                marks = mark(client, source, user, list(items.values()), int(time.time() * 1000))
            else:
                unmark(client, source, user, [d.image_id for d in items.values()])
                marks = {}
        except EsriError as error:
            raise FeedError(f"判読済みの{'保存' if done else '取消'}に失敗: {error}") from None
        return {"ok": True, "done": {k: (marks[d.image_id] or 0) if d.image_id in marks else None for k, d in items.items()},
                "wrote": [source.url]}

    def history(self, days: Any) -> dict[str, Any]:
        """「判読の履歴」: the person's 判読済み of the last `days` days, newest first."""
        from .esri import EsriError
        from .image_done import history

        source = self.env.done_source()
        if source is None:
            raise FeedError("設定ファイルに imageDone（判読済みの表）なし。管理者に連絡")
        n = _number(days)
        n = HISTORY_DAYS if n is None else int(min(MAX_HISTORY_DAYS, max(1, n)))
        since = int(time.time() * 1000) - n * 86_400_000
        try:
            items, cut = history(self.env.client(), source, self.env.user(), since)
        except EsriError as error:
            raise FeedError(f"判読の履歴の取得に失敗: {error}") from None
        return {"items": [d.value() for d in items], "cut": cut, "days": n}

    def command(self, name: str, body: Any) -> dict[str, Any]:
        """
        「MIKAGE で開く」 (the files checked: numbers into the card's 「画像ファイル」),
        「MIKAGE の地図に表示」, 「ファイルなしで記録」: done by MIKAGE (QGIS in
        front). None of them marks the image 判読済み.
        """
        key = _text(_field(body, "key"), 1000)
        known = self._known_of(key)
        extra: dict[str, Any] = {"closePrevious": bool(_field(body, "closePrevious"))}
        if name == "open":
            chosen = _field(body, "files")
            names = _file_names(known.located) if known.located is not None else []
            if isinstance(chosen, list) and names and known.located is not None and known.located.files:
                picked = [names[i] for i in chosen if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(names)]
                if not picked:
                    raise FeedError("開く画像ファイルにチェックなし")
                extra["files"] = picked
            extra["located"] = known.located
        if name == "record" and known.catalog.image_files:
            raise FeedError("画像ファイルのあるカタログの画像（「MIKAGE で開く」で開く）")
        done = self.env.command(name, known.catalog, known.record, extra)
        return {"ok": True, "key": key, **(done or {})}

    def save(self, body: Any) -> dict[str, Any]:
        saved = self.store.save(_field(body, "name"), _field(body, "conditions"), _field(body, "interval"))
        choices = (self.store.last() or {}).get("choices")
        self.store.set_last({"conditions": saved["conditions"], "interval": saved["interval"], "name": saved["name"], "choices": choices})
        return {"saved": self.store.saved(), "name": saved["name"]}

    def rename(self, body: Any) -> dict[str, Any]:
        self.store.rename(_field(body, "name"), _field(body, "to"))
        return {"saved": self.store.saved(), "last": self.store.last()}

    def delete(self, body: Any) -> dict[str, Any]:
        self.store.delete(_field(body, "name"))
        return {"saved": self.store.saved(), "last": self.store.last()}


def _field(body: Any, name: str) -> Any:
    return body.get(name) if isinstance(body, dict) else None


def _file_names(where: Optional[Located]) -> list[str]:
    """The names on a card's 「画像ファイル」: a folder's files, else the image's own name."""
    if where is None:
        return []
    if where.files:
        return list(where.files)
    place = (where.place or "").rstrip("/\\")
    return [re.split(r"[/\\]", place)[-1] or place]


def picture_type(body: bytes) -> str:
    if body.startswith(b"\x89PNG"):
        return "image/png"
    if body[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "application/octet-stream"


def record_counts(client, store, ids: Sequence[str], cap: Optional[classification.Cap] = None) -> dict[str, int]:
    """
    How many 観測記録 each image id has in a store (ObservationStoreConfig):
    those not deleted, within its `where` (and `cap`, by their own 機密区分),
    counted by the server (a question per COUNT_CHUNK ids).
    """
    from .esri import own_condition

    ids = list(dict.fromkeys(i.strip() for i in ids if i and i.strip()))
    if not ids:
        return {}
    f = store.fields
    info = client.layer(store.url)
    types = info.field_types
    image_field = f["imageId"]
    base = [f"({own_condition(store.where)})"] if store.where else []
    if f.get("deleted") in types:
        base.append(f"{f['deleted']} IS NULL")
    leveled = [f[role] for role in ("securityLevel", "securityCategory") if cap is not None and f.get(role) in types]
    out: dict[str, int] = {}
    for n in range(0, len(ids), COUNT_CHUNK):
        part = ids[n:n + COUNT_CHUNK]
        where = " AND ".join([*base, f"{image_field} IN ({','.join(quote(i) for i in part)})"])
        answer = client.ask(f"{store.url}/query", {
            "where": where, "groupByFieldsForStatistics": ",".join([image_field, *leveled]), "returnGeometry": "false",
            "outStatistics": json.dumps([{"statisticType": "count", "onStatisticField": info.object_id_field or image_field,
                                          "outStatisticFieldName": "RECORD_COUNT"}]),
        }, None)
        for feature in answer.get("features") or []:
            a = {str(k).upper(): v for k, v in ((feature or {}).get("attributes") or {}).items()}
            key, count = a.get(image_field.upper()), a.get("RECORD_COUNT")
            level = classification.join(*(a.get(c.upper()) if c in leveled else None for c in (f.get("securityLevel"), f.get("securityCategory"))))
            if cap is not None and not cap.allows(classification.current().of_item("TBL_OBSERVATION", level)):
                continue
            if key is not None and isinstance(count, (int, float)):
                out[str(key).strip()] = out.get(str(key).strip(), 0) + int(count)
    return out


# ---- without QGIS (the page's browser tests) -------------------------------------------------------------


@dataclass
class _Here:
    """Where an image is, as PlainEnv finds it: the file or URL itself."""
    place: str
    files: list[str] = field(default_factory=list)
    more: bool = False


class PlainEnv:
    """
    The feed of `python3 -m mikage.core.analysis_server` (no QGIS: the tool's
    browser tests against mock_esri): the settings file's catalogs asked
    plainly, thumbnails read with `fetch` (a URL) or from the file, an
    image's file as its record writes it (no folders, no rewriting), the
    features over an image not looked for, the commands kept in `commands`
    (and told as done). The areas to search over are read from the settings
    file's servers as MIKAGE reads them (the user as editTracking names them),
    a 管理番号リスト's areas side by side (not merged), 保存した範囲 kept
    in memory (`saved_areas`), 「向き」 too (`map_view`), no layers.
    """

    def __init__(self, settings: Callable[[], dict], ask: Callable[[str, dict], dict], fetch: Optional[Callable[[str], bytes]] = None):
        self.settings, self._ask, self._fetch = settings, ask, fetch
        self.commands: list[dict[str, Any]] = []
        self.saved_areas: list = []
        #: 「向き」・「投影法を画像に合わせる」 (QGIS's as they start).
        self.map_view: tuple[str, bool] = ("north", False)
        self._client = None
        self._category_list: list = []
        #: The settings file as last given, and what it says (read again when it differs, as QGIS reads it).
        self._read: tuple[Any, Any] = (None, None)

    def _config(self):
        from .config import parse_config

        value = (self.settings() or {}).get("config")
        if value is None:
            return None
        if self._read[0] != value:
            self._read = (copy.deepcopy(value), parse_config(value)[0])
        return self._read[1]

    def ready(self) -> Optional[str]:
        return None if self._config() is not None else "設定ファイルなし"

    def catalogs(self) -> list[CatalogConfig]:
        config = self._config()
        return list(config.image_catalogs) if config is not None else []

    def client(self):
        from .esri import EsriClient

        if self._client is None:
            def transport(url: str, form: dict) -> bytes:
                return json.dumps(self._ask(url, {k: v for k, v in form.items() if k != "f"})).encode("utf-8")

            self._client = EsriClient(transport)
        return self._client

    def files(self, record, catalog, cancelled):
        """The record's own file or URL as it is written (no folders looked into, no paths rewritten)."""
        source = record.source
        if source is None:
            return None
        if source.kind == "path" and not os.path.isfile(source.value):
            raise FeedError(f"ファイルなし（{source.value}）")
        return _Here(source.value)

    def sections(self, geometry):
        """共有の関心地域 over the image (no 個人の関心地域: QGIS's own), read again after a minute."""
        from .shapes import rings_overlap

        config = self._config()
        if config is None:
            return []
        try:
            named, areas = self._org(config)
        except Exception as error:  # noqa: BLE001 (told on the card)
            return [("共有の関心地域", [f"取得に失敗: {error}"])]
        if named is None or not areas:
            return []
        if geometry is None:
            return [(named.label, [])]
        rings = _rings_of(geometry) or []
        found = [a for a in areas if rings_overlap(rings, a.rings or [])]
        return [(f"{named.label}（{len(found)} 件）", org_lines(found, self._category_list) or ["なし"])]

    def _org(self, config) -> tuple[Any, list]:
        at, value = getattr(self, "_org_read", (None, None))
        if at is None or time.monotonic() - at > 60:
            value = self._regions(config)
            self._org_read = (time.monotonic(), value)
        return value

    def done_source(self):
        config = self._config()
        return getattr(config, "image_done", None) if config is not None else None

    def review_source(self):
        config = self._config()
        return getattr(config, "image_reviews", None) if config is not None else None

    def user(self) -> str:
        config = self._config()
        return self._user(config) if config is not None else ""

    def _user(self, config) -> str:
        from .edit_stamp import user_name

        return user_name(getattr(config, "edit_tracking", None))

    def _regions(self, config) -> tuple[Any, list]:
        from .named_areas import load_areas, settings_for

        named = settings_for(config)
        if named is None:
            return None, []
        found = load_areas(self.client(), named)
        self._categories = {c.id.casefold(): c.name for c in found.categories or []}
        self._category_list = list(found.categories or [])
        return named, [a for a in found.areas if a.is_interest and a.active]

    def _interests(self, config) -> tuple[Any, list]:
        from .interests import load_interests

        settings = getattr(config, "interests", None)
        if settings is None:
            return None, []
        return settings, load_interests(self.client(), settings, self._user(config))

    def _lists(self, config) -> tuple[Any, list]:
        from .area_lists import load_lists
        from .named_areas import settings_for
        from .request.api import user_teams

        named = settings_for(config)
        sources = named.lists if named is not None else None
        if sources is None:
            return None, []
        user = self._user(config)
        try:
            _has, teams = user_teams(self.client(), list(config.request_stores), user)
        except Exception:  # noqa: BLE001 (no teams: the lists of everyone and the user's own)
            teams = []
        return named, load_lists(self.client(), sources, user, teams)

    def areas(self) -> dict[str, Any]:
        from .feed_areas import choices, interest_choices, list_choices, saved_choices

        config = self._config()
        if config is None:
            return choices()
        kinds: dict[str, Any] = {"saved": saved_choices(self.saved_areas), "failures": {}, "labels": {}}
        for kind, read in (("region", self._regions), ("interest", self._interests), ("list", self._lists)):
            try:
                settings, items = read(config)
            except Exception as error:  # noqa: BLE001 (told beside the box)
                kinds[kind], kinds["failures"][kind] = [], str(error)
                continue
            if settings is None:
                continue
            if kind == "region":
                names = getattr(self, "_categories", {})
                kinds[kind] = [{"id": a.key, "name": a.name, "category": names.get((a.category or "").casefold(), "")} for a in items]
            elif kind == "interest":
                kinds[kind] = interest_choices(items)
            else:
                kinds[kind] = list_choices(items)
            if kind != "list":
                kinds["labels"][kind] = getattr(settings, "label", "")
        return choices(**kinds)

    def shape(self, area: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        from .feed_areas import gone, interest_shape, list_shape, polygon, side_by_side
        from .catalog.api import saved_areas as saved_area_list

        config = self._config()
        kind = area["kind"]
        shape, notes = None, []
        if kind == "saved":
            found = saved_area_list.find(self.saved_areas, area["id"])
            shape = polygon(found.rings) if found is not None else None
        elif kind == "region":
            _named, regions = self._regions(config)
            found = next((a for a in regions if a.key == area["id"]), None)
            shape = polygon(found.rings or []) if found is not None else None
        elif kind == "interest":
            _settings, items = self._interests(config)
            found = next((i for i in items if i.id == area["id"]), None)
            shape = interest_shape(found) if found is not None else None
        elif kind == "list":
            named, lists = self._lists(config)
            found = next((x for x in lists if x.id == area["id"]), None)
            if found is not None:
                shape, note, problem = list_shape(self.client(), named, found, side_by_side)
                if problem:
                    raise FeedError(problem)
                notes += [note] if note else []
        if shape is None:
            raise FeedError(gone(area) if kind != "layer" else "レイヤーは MIKAGE（QGIS）から開いたときだけ")
        return shape, notes

    def save_area(self, name: str, rings: list) -> dict[str, Any]:
        from .catalog.api import saved_areas as saved_area_list
        from .feed_areas import saved_choices

        try:
            self.saved_areas, area = saved_area_list.add_area(self.saved_areas, name, rings, time_display.now_text())
        except ValueError as error:
            raise FeedError(str(error)) from None
        return saved_choices([area])[0]

    def thumbnail(self, address: str) -> Optional[bytes]:
        try:
            if address.lower().startswith(("http://", "https://")):
                return self._fetch(address) if self._fetch is not None else None
            with open(address, "rb") as f:
                return f.read(8 * 1024 * 1024)
        except Exception as error:  # noqa: BLE001 (told on the card)
            raise FeedError(f"サムネイルは取得不可（{error}）") from error

    def observation_store(self):
        config = self._config()
        stores = list(config.observation_stores) if config is not None else []
        return stores[0] if stores else None

    def view(self) -> Optional[tuple[str, bool]]:
        return self.map_view

    def set_view(self, orientation: Optional[str], match: Optional[bool]) -> None:
        self.map_view = (self.map_view[0] if orientation is None else orientation, self.map_view[1] if match is None else match)

    def command(self, name: str, catalog, record, extra) -> dict[str, Any]:
        self.commands.append({"name": name, "id": record.id, "catalog": catalog.label,
                              **({"files": extra["files"]} if extra.get("files") else {})})
        return {"message": {"open": "開いた", "map": "地図に表示した", "record": "観測記録の画像一覧に追加した"}[name] + "（MIKAGE なしの試験）"}


__all__ = ["DEFAULT_INTERVAL", "Feed", "FeedEnv", "FeedError", "FeedStore", "INTERVALS", "MAX_IMAGES", "PlainEnv", "conditions_of",
           "entry_info", "interval_of", "org_lines", "picture_type", "record_counts", "review_value", "search_of"]
