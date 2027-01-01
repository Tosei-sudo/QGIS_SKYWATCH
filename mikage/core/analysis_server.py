"""
「統合データ分析（ブラウザ）」 (2026-12-06, the tool of Tosei-sudo/mikage-analysis):
a small web server inside MIKAGE that gives the browser the bundled page
(web/analysis/: index.html and its parts in assets/, PageFolder), the settings file MIKAGE uses, and the reads of
that page through MIKAGE's own requests (its sign-in, proxy and time zones),
so the page needs neither a sign-in of its own nor the servers' CORS settings.

* This PC only: bound to 127.0.0.1, always at the same address
  (http://127.0.0.1:<analysisPort>/), so that an open page and a bookmark work
  on after QGIS starts again (2026-12-23, tsudo 「合言葉の仕組み、QGIS立ち上げ直した
  ときとかめんどくさい」: until then every address began with a word made anew
  each time the server started). The page itself holds no data; what it asks
  (`/mikage/…`) is answered to the page only: the browser says which page a
  request comes from (Sec-Fetch-Site must be same-origin; a page cannot write
  that header), and the Host header must be 127.0.0.1:<port>, so a page of
  another site can neither ask nor reach these addresses by a name that points
  here. Another program of this PC is not kept out (nor did the word: a
  dashboard's link gave it to whoever asked).
* The page's parts (`/assets/<name>`, 2026-12-26, tsudo 「1ファイル…限界が来たと思うので、適切に分割していい」): the scripts,
  styles and WebAssembly the page loads when they are used, to the page only (as `/mikage/…`). A part's name carries a
  mark of its contents, so the browser keeps it for good and a page of another version never gets the wrong one: 404,
  and the page says that MIKAGE was updated. index.html itself is never kept.
* The port taken (another QGIS, or the one before still closing): any free one
  at first, and the settings' port as soon as it is free (TAKE_OVER_SECONDS).
* Read only: `mikage/esri` passes a layer's information and its `query`, for
  the layers and tables of the settings file only. applyEdits and every other
  operation are refused here, whatever the page sends.
* Background maps (2026-12-07): `mikage/base?u=<url>` GETs a tile, a style
  JSON or a VectorTileServer's resource of the settings' `baseMaps` (the
  built-in list without it) through MIKAGE, and nothing else: the URL must be
  under one of those maps, or under a source, tile, sprite or glyph address
  that a style read here names. The browser needs no CORS of those servers,
  and the map can be saved as a picture. 3D マップ's heights (2026-12-22) go
  the same way: the settings' `dem` image service, its information, its
  exportImage and its cached tiles only.
* 新着画像 (2026-12-12): `mikage/feed/…` the screen 「新着画像」's queries,
  cards, thumbnails, saved conditions and commands (core/feed.py: MIKAGE
  makes each catalog's query and opens; the page reads the catalogs itself,
  2026-12-19, and sends keys and object ids of what it found, never a path
  or a URL). Its POSTs, like every POST here, only from the page itself (Origin).
* そのほかの表 (2026-12-19): the settings' `analysisTables` (database views'
  services, core/analysis_tables.py): their layers' information and query
  like the settings' layers, and a service's own information (the page asks
  it which layers and tables it has). Nothing else of those services.
* Web マップ (2026-12-20, the dashboards' 重ねるレイヤー; tsudo 「広げる（読むだけ・同じポータル）」
  「経由じゃなくて、直接」): a Web Map item of the settings' portals (`arcgisPortals`, `signIn`,
  or the servers of its layers) and the layers it names, read like the settings' layers (their
  information and query, directly with a token or through MIKAGE). MIKAGE reads the map's JSON
  itself once to learn which layers it names; nothing else of the portal.
* ダッシュボード (2026-12-17): `mikage/dashboards/…` lists, reads and saves the
  page's dashboards in the settings' `dashboards` table (core/dashboards.py:
  MIKAGE writes that table only, and only its user's own rows). A dashboard's
  link `/dashboard/<ID>` (the same on every PC: the port is the settings'
  `analysisPort`) answers nothing but a move to this server's page on that
  dashboard, and only to the browser's own navigation (Sec-Fetch-Dest
  document): never to another page's fetch, image or frame. Its Host may be
  `localhost` too, as the page's (moved to 127.0.0.1, the page's own origin).
* 言葉で作る (2026-12-19): `mikage/words` has 「ミカゲと話す」's model write a
  dashboard panel's SQL from words (core/dashboard_words.py); the page runs it.
* どう見せたい？ (2026-12-23): `mikage/propose` has 部品の提案's small model choose
  which part shows what a person wants to see, and what to put in it, among the
  names the page sends (core/dashboard_propose.py).
* ArcGIS へ直接 (2026-12-19): `mikage/token` tells the page how to read a
  layer of the settings: directly from the browser, with the token MIKAGE
  gives it, or through `mikage/esri` as before, and why
  (core/analysis_direct.py). MIKAGE then only gives tokens: the page's reads no
  longer pass through QGIS's process. The background maps too (`base: true`,
  the settings' `baseMaps`, and `dem`): the page reads them directly and goes back to
  `mikage/base` for a map whose server it cannot reach.
* ダッシュボードの入力 (2026-12-19): `mikage/input/<part>/…` a dashboard's 入力
  parts (core/dash_inputs: 画像の評価, 判読済み・分担, 観測記録の確認, 引き継ぎメモ,
  …) say what to write; MIKAGE writes it with its own functions, as its user,
  as its roles allow. The page itself never writes (`mikage/esri` stays read-only).
* ダッシュボードの表示 (2026-12-20): `mikage/view/<part>/…` a dashboard's 表示 parts
  (core/dash_views): what the page cannot read by itself (what QGIS has open, pictures
  MIKAGE makes from the image files, files and feeds without CORS), read only; a
  picture is answered as its bytes and never kept by the browser.
* 監査ログ (2026-12-23): `mikage/audit` the page tells what it saved and copied (the file's name, size and SHA-256, the rows,
  the tables, 機密区分; never what is in it), and MIKAGE writes the line (core/page_audit.py). Its errors and main operations
  too (2026-12-24); what MIKAGE does and cannot do while it answers the page says so in its line (audit.from_page).
* クエリの履歴 (2026-12-24): `mikage/history/…` the SQL and SPARQL run on the page's 「SQL・地図」 screen (their text, values and
  conditions, never the rows), kept in a small SQLite file of this PC's profile (core/query_history.py).
* 設定ファイルの公開 (2026-12-27): `/config-builder` 設定ファイル作成ツール, whose `mikage/config-item/…` publishes the settings
  file to the portal's item (core/config_item_page.py), for the members of the portal's group only.
* 文章から仮入力 (2026-12-28): `mikage/ticket-draft` has チケットの下書き's small model tell the kind of a ticket from a text and
  write its title (core/ticket_draft.py); what the words themselves say is `mikage/input/tickets/draft`'s, without a model.
* Addresses: `/` the page; `/mikage/alive` {server, page}: which start of the server this is and
  the version of its page (an open page asks it now and then: QGIS closed, started again, MIKAGE updated);
  `/mikage/config` the settings (JSON: server, name, config, problem, timeZone, words: whether 言葉で作る is
  offered, propose: whether どう見せたい？ is, ticketDraft: whether 文章から仮入力 has a model, inputs: whether the dashboards' 入力 can write, views: whether their 表示 parts
  can ask MIKAGE, history: whether クエリの履歴 is kept); `/mikage/esri` POST JSON
  {url, params} → the server's JSON, or {error: {code, message}};
  `/mikage/base?u=<url>` GET → the background map's bytes;
  `/mikage/feed/<what>` GET or POST JSON → core/feed.Feed;
  `/mikage/dashboards/<what>` GET or POST JSON → core/dashboards.Dashboards;
  `/mikage/input/<part>/<what>` GET or POST JSON → core/dash_inputs.Inputs;
  `/mikage/view/<part>/<what>` GET or POST JSON → core/dash_views.Views (JSON, or a picture's bytes);
  `/mikage/etl/<what>` GET or POST JSON → core/spatial_etl_jobs.EtlJobs (空間 ETL: 一覧・試し実行・.sd 作り,
  docs/spatial-etl.md; JSON, or an .sd's bytes);
  `/mikage/audit` POST JSON {events} → {taken} (core/page_audit.py);
  `/mikage/history/<what>` GET or POST JSON → {items} (core/query_history.QueryHistory);
  `/mikage/config-item/<what>` GET or POST JSON → core/config_item_page.ConfigPage;
  `/mikage/words` POST JSON {question, written?, error?} → {sql, written, title} (core/dashboard_words.py);
  `/mikage/propose` POST JSON {question, parts, data, part?, …} → {picks} or {settings} (core/dashboard_propose.py);
  `/mikage/ticket-draft` POST JSON {text, kinds, title?} → {kind, title} (core/ticket_draft.py);
  `/mikage/token` POST JSON {url, renew?, base?} → {direct: true, token, expires} or {direct: false, why}
  (core/analysis_direct.py; the settings' layers and its portals' Web Maps only, the web tool 「日次の計算」 of
  `dailyService` when it is used (daily_covers), or with base the settings' background maps);
  `/dashboard/<ID>` → 302 to `/#dashboard/<ID>`.

Plain Python: the plugin gives the page, the settings and how to ask
(qgis_io/analysis_web.py). `python3 -m mikage.core.analysis_server --page …
--config …` runs it alone against servers without sign-in (mock_esri: the
tool's browser tests).
"""
from __future__ import annotations

import gzip
import json
import os
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer
from typing import Any, Callable, Iterable, Optional
from urllib.parse import parse_qs, urljoin, urlsplit

from . import server_clock, time_display, time_zone
from .analysis_tables import SERVICE_URL, services_of
from .local_http import LocalServer

#: A layer or table of a feature or map service (as the settings file names them).
LAYER_URL = re.compile(r"^https?://[^\s?#]+/(?:FeatureServer|MapServer)/\d+$", re.IGNORECASE)
#: The most a request of the page may carry (a query's where with 500 keys is a few tens of kB).
MAX_BODY = 4 * 1024 * 1024
#: And with a file in it (チケット管理's 添付, ナレッジ's 写真: 10 MB as base64, core/tickets FILE_MAX).
ATTACH, MAX_ATTACH = ("/mikage/input/tickets/attach", "/mikage/input/knowledge/figure_add"), 14 * 1024 * 1024
#: What the page is told when it asks for anything but reading.
READ_ONLY = ("MIKAGE から開いたときは、設定ファイルの表（analysisTables のサービスを含む）と、設定ファイルのポータルの Web マップ"
             "（とその中のレイヤー）の情報と query のみを読み込む（書き込みと他の操作はしない）")
#: Form fields MIKAGE sets itself.
OWN_FIELDS = ("f", "token")
#: The most a background map's answer may be (a style JSON, a sprite or a tile).
MAX_BASE = 32 * 1024 * 1024
#: What the page is told when it asks for anything but a background map of the settings.
BASE_ONLY = "MIKAGE を経由して読み込むのは、設定ファイルの baseMaps の背景地図（タイル・スタイル・VectorTileServer）と dem の標高のみ"
#: Addresses a style may name (keys of a style JSON, a TileJSON or a VectorTileServer's information).
_STYLE_KEYS = {"url", "tiles", "sprite", "glyphs"}
#: The most addresses learned from styles (a style names a few; many is not a style).
MAX_LEARNED = 500
#: 新着画像's addresses (core/feed.py).
FEED = "/mikage/feed"
#: ダッシュボード's addresses (core/dashboards.py).
DASHBOARDS = "/mikage/dashboards"
#: ダッシュボードの「言葉で作る」's address (core/dashboard_words.py).
WORDS = "/mikage/words"
#: ダッシュボードの「どう見せたい？」's address (core/dashboard_propose.py).
PROPOSE = "/mikage/propose"
#: 新規チケットの「文章から仮入力」's model part (core/ticket_draft.py).
TICKET_DRAFT = "/mikage/ticket-draft"
#: The dashboards' 入力 parts (core/dash_inputs): what to write, written by MIKAGE.
INPUT = "/mikage/input"
#: The dashboards' 表示 parts (core/dash_views): what the page cannot read by itself, read only.
VIEW = "/mikage/view"
#: What the page saved and copied, for MIKAGE's audit log (core/page_audit.py).
AUDIT = "/mikage/audit"
#: 空間 ETL's window (core/spatial_etl_jobs.EtlJobs).
ETL = "/mikage/etl"
#: クエリの履歴 (core/query_history.QueryHistory).
HISTORY = "/mikage/history"
#: 設定ファイル作成ツール (tools/config_builder.html) opened from MIKAGE: its page, and what it asks (core/config_item_page.py).
BUILDER = "/config-builder"
CONFIG_ITEM = "/mikage/config-item"
#: How the page reads a layer: directly with a token, or through MIKAGE (core/analysis_direct.py).
TOKEN = "/mikage/token"
#: A Web Map item of a portal: its information, or its data (the map's JSON). The page reads one to lay its layers over a
#: dashboard's map (重ねるレイヤー); group 1 is the server (scheme://host[:port]).
WEBMAP_ITEM = re.compile(r"^(https?://[^\s?#/]+)(?:/[^\s?#]*?)?/sharing/rest/content/items/[0-9a-f]{32}(?:/data)?$", re.IGNORECASE)
#: The most layers and services learned from Web Maps (a map names tens; many is not a map).
MAX_MAP_LAYERS = 2000
#: Whether the server is there, which start of it, and its page's version.
ALIVE = "/mikage/alive"
#: The page's version, as its build writes it (scripts/import_mikage_analysis.py).
PAGE_VERSION = re.compile(rb'<meta name="mikage-analysis-version" content="([^"]*)"')
#: The page's parts, beside its index.html.
ASSETS = "/assets/"
#: What a part is served as. Fixed here: on Windows `mimetypes` reads the registry, where `.js` can be text/plain (the
#: browser then runs no module), and `nosniff` is on. A file of another kind is not served.
PART_KINDS = {
    ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".wasm": "application/wasm", ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2",
}
#: How often a server on another port tries the settings' port again (the QGIS that held it was closed).
TAKE_OVER_SECONDS = 3.0
#: A dashboard's link (the same on every PC), its id (core/dashboards.clean_id).
SHARE = re.compile(r"^/dashboard/([A-Za-z0-9_-]{1,64})/?$")


def clean_url(url: str) -> str:
    """The address without its query, fragment and trailing slashes."""
    return re.split(r"[?#]", url.strip(), maxsplit=1)[0].rstrip("/")


def layer_urls(value: Any) -> set[str]:
    """
    Every layer or table URL in a settings file's value (lowercase, without a query): strings anywhere in it;
    and the services of its `analysisTables` (…/featureserver: the service's information and every layer in it).
    """
    out: set[str] = services_of(value)
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, str):
            u = clean_url(v)
            if LAYER_URL.match(u):
                out.add(u.lower())
        elif isinstance(v, dict):
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)
    return out


def origin_of(url: Any) -> str:
    """scheme://host[:port] of a URL, lower case ("" when it has none)."""
    if not isinstance(url, str):
        return ""
    m = re.match(r"^(https?://[^\s?#/]+)", url.strip(), re.IGNORECASE)
    return m.group(1).lower() if m else ""


def web_map_hosts(value: Any) -> set[str]:
    """
    The servers whose Web Maps the page may read (origins, lower case): the
    portals of a settings file's value (`arcgisPortals`, `signIn`) and the
    servers of its layers (the same portal's hosting servers).
    """
    out = {origin_of(u) for u in layer_urls(value)}
    if isinstance(value, dict):
        for key, inner in (("arcgisPortals", "url"), ("signIn", "portal")):
            listed = value.get(key)
            for p in listed if isinstance(listed, list) else [listed]:
                out.add(origin_of(p.get(inner) if isinstance(p, dict) else p))
    out.discard("")
    return out


def web_map_layers(data: Any) -> set[str]:
    """
    The layers and services a Web Map's JSON names (its operational layers,
    those of its group layers, and its tables): lower case, without a query;
    only those of feature and map services (what the page reads like a layer
    of the settings: a layer's information and query, a service's sublayers).
    """
    out: set[str] = set()
    if not isinstance(data, dict):
        return out
    stack = [v for key in ("operationalLayers", "tables") for v in (data.get(key) if isinstance(data.get(key), list) else [])]
    while stack:
        item = stack.pop()
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("layers"), list):
            stack.extend(item["layers"])
        url = clean_url(item["url"]) if isinstance(item.get("url"), str) else ""
        if LAYER_URL.match(url) or SERVICE_URL.match(url):
            out.add(url.lower())
    return out


def map_data_url(url: Any) -> Optional[str]:
    """The data URL (the map's JSON) of a Web Map item's information or data URL; None for other URLs."""
    if not isinstance(url, str) or not WEBMAP_ITEM.match(clean_url(url).lower()):
        return None
    u = clean_url(url)
    return u if u.lower().endswith("/data") else u + "/data"


def daily_covers(config: Any, url: str) -> bool:
    """
    Whether `url` is the web tool 「日次の計算」's (the settings file's `dailyService` with `use` "server"):
    its service, uploads, task and jobs, which the page calls itself with the token MIKAGE gives
    (docs/daily-webtool.md).
    """
    from .daily_service import daily_service_of

    value = config.get("dailyService") if isinstance(config, dict) else None
    if value is None or not isinstance(url, str) or not re.match(r"^https?://", url.strip(), re.IGNORECASE):
        return False
    service = daily_service_of(value, [])
    return service is not None and service.on and service.covers(clean_url(url))


def refusal(url: str, layers: set[str], hosts: Iterable[str] = ()) -> Optional[str]:
    """
    Why a request of the page is refused, or None: only a layer's information
    and its query, of the settings' layers (and those learned from Web Maps);
    a Web Map item of the portals of `hosts` (web_map_hosts).
    """
    if not isinstance(url, str) or not re.match(r"^https?://", url.strip(), re.IGNORECASE):
        return "URL が http(s) 以外"
    low = clean_url(url).lower()
    if low in layers:
        return None
    item = WEBMAP_ITEM.match(low)
    if item:
        return None if item.group(1) in hosts else f"設定ファイルのポータルにない Web マップ（{clean_url(url)}）。{READ_ONLY}"
    base = low[: -len("/query")] if low.endswith("/query") else low
    if base != low and base in layers and not SERVICE_URL.match(base):
        return None
    # analysisTables' services: a layer or table in one (by its number), its information or its query.
    service, _, number = base.rpartition("/")
    if number.isdigit() and service in layers and SERVICE_URL.match(service):
        return None
    if LAYER_URL.match(low) or low.endswith("/query") and LAYER_URL.match(low[: -len("/query")]):
        return f"設定ファイルにないレイヤー（{clean_url(url)}）。{READ_ONLY}"
    return READ_ONLY


# ---- background maps ------------------------------------------------------------------------------------


def _http(url: str) -> Optional[str]:
    """An absolute http(s) URL (`//host/…` as https), or None."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    return url if re.match(r"^https?://[^/\s?#]+", url, re.IGNORECASE) else None


class BaseRoots:
    """
    Where the page may read background maps through MIKAGE. `prefixes`: any
    URL starting with one (the fixed part of a tile template, a sprite's
    name); `bases`: the URL itself or below it after a `/` (a style JSON, a
    VectorTileServer); `exact`: the URL itself only. Filled from the settings'
    `baseMaps` and `dem`, and from the styles read through MIKAGE (their
    sources, tiles, sprite and glyphs).
    """

    def __init__(self) -> None:
        self.prefixes: set[str] = set()
        self.bases: set[str] = set()
        self.exact: set[str] = set()

    def add_heights(self, url: str) -> None:
        """An image service of heights (3D マップの標高): its information, its exportImage and its tiles, and nothing else of it."""
        url = clean_url(_http(url) or "")
        if url:
            self.exact |= {url, url + "/exportImage"}
            self.prefixes.add(url + "/tile/")

    def add(self, url: str, any_after: bool = False) -> None:
        url = _http(url)
        if not url:
            return
        head = url.split("{", 1)[0]
        if head != url or any_after:
            # A template (or a sprite): anything under its fixed part, which reaches at least past the host.
            if re.match(r"^https?://[^/?#]+/", head, re.IGNORECASE):
                self.prefixes.add(head)
        else:
            self.bases.add(clean_url(url))

    def __len__(self) -> int:
        return len(self.prefixes) + len(self.bases)

    def allows(self, url: str) -> bool:
        url = _http(url)
        if not url or ".." in urlsplit(url).path.split("/"):
            return False
        if any(url.startswith(p) for p in self.prefixes):
            return True
        address = clean_url(url)
        return address in self.exact or any(address == b or address.startswith(b + "/") for b in self.bases)


def base_map_roots(config: Any) -> BaseRoots:
    """
    The settings' background maps (`baseMaps`, else the built-in list): their URLs and styles (relative ones are not
    read here); and the heights of 3D マップ (`dem`, クイック幾何補正's image service).
    """
    from .basemaps import DEFAULT_BASE_MAPS, base_maps_of
    from .geo_fix import dem_settings_of

    raw = config.get("baseMaps") if isinstance(config, dict) else None
    roots = BaseRoots()
    for b in list(DEFAULT_BASE_MAPS) if raw is None else base_maps_of(raw, []):
        for url in (b.url, b.style):
            if url:
                roots.add(url)
    dem = dem_settings_of(config.get("dem"), []) if isinstance(config, dict) else None
    if dem is not None and dem.url:
        roots.add_heights(dem.url)
    return roots


def style_addresses(value: Any, url: str) -> list[tuple[str, bool]]:
    """
    The addresses a style JSON (or a TileJSON, or a VectorTileServer's
    information) read from `url` names: (address, any_after). Relative ones
    are taken from `url` (a VectorTileServer's from below it).
    """
    from .basemaps import PMTILES_AS_XYZ, pmtiles_archive

    base = clean_url(url)
    base = base + "/" if re.search(r"/VectorTileServer$", base, re.IGNORECASE) else url
    out: list[tuple[str, bool]] = []
    stack: list[tuple[str, Any]] = [("", value)]
    while stack:
        key, v = stack.pop()
        if isinstance(v, dict):
            stack.extend(v.items())
        elif isinstance(v, list):
            stack.extend((key, x) for x in v)
        elif isinstance(v, str) and key in _STYLE_KEYS and v.startswith("pmtiles:"):
            # The page reads a PMTiles archive that is also served as {z}/{x}/{y} tiles (地理院 最適化ベクトルタイル) from those tiles.
            archive = pmtiles_archive(v)
            xyz = PMTILES_AS_XYZ.get(urljoin(base, archive)) if archive else None
            if xyz:
                out.append((xyz, False))
        elif isinstance(v, str) and key in _STYLE_KEYS and v and not v.startswith(("mapbox:", "data:")):
            out.append((urljoin(base, v) if not _http(v) else v, key == "sprite"))
    return out


def kind_of(body: bytes) -> tuple[str, bytes]:
    """A background map's answer as the browser takes it: (its type, its bytes). A gzipped tile is unpacked (the map reads it as it is)."""
    if body[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError):
            pass
    if body.startswith(b"\x89PNG"):
        return "image/png", body
    if body[:3] == b"\xff\xd8\xff":
        return "image/jpeg", body
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp", body
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", body
    if body.lstrip()[:1] in (b"{", b"["):
        return "application/json; charset=utf-8", body
    return "application/x-protobuf", body


def error_value(error: BaseException) -> dict:
    """An error of the request (EsriError or another) as the page reads it: {error: {code, message, id?}}.

    `code` is the server's own (400, 498, 499…) when its answer said one, 0 when the server could not be reached;
    `id` is MIKAGE's (E301: someone else saved first, which the page then puts together).
    """
    from .esri import UnreachableError

    detail = str(getattr(error, "detail", "") or "")
    m = re.search(r"：(\d{3})\b", detail)
    code = int(m.group(1)) if m else 0 if isinstance(error, UnreachableError) else 400
    text = str(error) or type(error).__name__
    if detail and detail not in text:
        text = f"{text}（{detail}）"
    own = getattr(error, "code", None)
    return {"error": {"code": code, "message": text, **({"id": own} if isinstance(own, str) and own else {})}}


def not_there(error: BaseException) -> bool:
    """Whether the server answered that there is no such thing (404, 410): through MIKAGE (EsriError) or urllib (HTTPError)."""
    return getattr(error, "code", None) in (404, 410) or bool(re.search(r"：HTTP (404|410)\b", str(getattr(error, "detail", "") or "")))


class PageFolder:
    """
    The page as mikage-analysis builds it: its index.html (`path`) and, in the folder `assets` beside it, its parts.
    Read again each time (a build can be replaced while the server runs).
    """

    def __init__(self, path: str):
        self.path = path

    def page(self) -> bytes:
        with open(self.path, "rb") as f:
            return f.read()

    def part(self, name: str) -> Optional[bytes]:
        """The bytes of a part, None when the folder has no such file (`name` is only ever compared with its files' names)."""
        folder = os.path.join(os.path.dirname(os.path.abspath(self.path)), "assets")
        try:
            if name not in os.listdir(folder):
                return None
            with open(os.path.join(folder, name), "rb") as f:
                return f.read()
        except OSError:
            return None


class AnalysisServer:
    """
    The server, running in a thread of its own (requests each in a thread)
    until stop(). `page()`: the HTML's bytes. `part(name)`: a part's of the page (PageFolder),
    None when there is none. `settings()`: {name, config,
    problem, timeZone} (config: the settings file's value, None without one;
    timeZone: 時刻の表示 `jst` or `utc`, core/time_display.py). `ask(url,
    params)`: the server's JSON of a read (raises with the reason when there
    is none: error_value). `fetch(url, allowed)`: a background map's bytes,
    redirected only to the addresses `allowed` lets in (raises otherwise);
    none: background maps are not passed. `feed`: 新着画像's addresses
    (core/feed.Feed), none without. `dashboards`: ダッシュボード's
    (core/dashboards.Dashboards), none without. `words(body)`: 言葉で作る's
    answer (core/dashboard_words.py; raises with the reason), none without.
    `route(url, renew, referer)`: how the page reads a layer of the settings
    (core/analysis_direct.route_of; `referer` the page's origin as the browser
    sends it), none: through MIKAGE always. `inputs`: the dashboards' 入力
    (core/dash_inputs.Inputs: MIKAGE writes what a part asks), none without.
    `views`: the dashboards' 表示 (core/dash_views.Views), none without. `etl`: 空間 ETL's window
    (core/spatial_etl_jobs.EtlJobs: ArcGIS Pro's Python runs the pipelines), none without.
    `propose(body)`: どう見せたい？'s answer (core/dashboard_propose.py; raises with the reason), none without.
    `history`: クエリの履歴 (core/query_history.QueryHistory), none without.
    `ticket_draft(body)`: 文章から仮入力's model part (core/ticket_draft.py; raises with the reason), none without.
    `builder()`: 設定ファイル作成ツール's page, and `config_item`: what it asks (core/config_item_page.ConfigPage), none without.
    """

    def __init__(self, page: Callable[[], bytes], settings: Callable[[], dict], ask: Callable[[str, dict], dict], port: int = 0,
                 fetch: Optional[Callable[[str, Callable[[str], bool]], bytes]] = None, feed: Any = None, dashboards: Any = None,
                 words: Optional[Callable[[Any], dict]] = None, route: Optional[Callable[[str, bool, str], dict]] = None,
                 inputs: Any = None, views: Any = None, etl: Any = None, propose: Optional[Callable[[Any], dict]] = None,
                 history: Any = None, part: Optional[Callable[[str], Optional[bytes]]] = None,
                 builder: Optional[Callable[[], bytes]] = None, config_item: Any = None,
                 ticket_draft: Optional[Callable[[Any], dict]] = None):
        self.part, self.builder, self.config_item = part, builder, config_item
        self.page, self.settings, self.ask, self.fetch, self.feed = page, settings, ask, fetch, feed
        self.dashboards, self.words, self.route, self.inputs, self.views = dashboards, words, route, inputs, views
        self.etl, self.propose, self.history, self.ticket_draft = etl, propose, history, ticket_draft
        #: This start of the server (the page sees that QGIS was started again). Not a secret.
        self.id = secrets.token_hex(8)
        self._page_version: Optional[str] = None
        #: Addresses named by the styles read here (sources, tiles, sprites, glyphs).
        self._learned = BaseRoots()
        #: Layers and services named by the Web Maps read here (web_map_layers), and those maps' data URLs.
        self._map_layers: set[str] = set()
        self._maps: set[str] = set()
        self._lock = threading.Lock()
        #: The ports listened on: the settings', and the free one it began on when that was taken (its pages stay open).
        self._listening: list[_Server] = []
        self._stopped = threading.Event()
        try:
            self._listen(port)
        except OSError:
            if not port:
                raise
            # The port asked for is taken (another QGIS): any free one, and that port once it is free.
            self._listen(0)
            threading.Thread(target=self._take_over, args=(port,), name="mikage-analysis-port", daemon=True).start()

    def _listen(self, port: int) -> None:
        """Answers on `port` too (0: any free one), in a thread of its own; raises OSError when it is taken."""
        httpd = _Server(("127.0.0.1", port), _Handler)
        httpd.owner = self
        httpd.thread = threading.Thread(target=httpd.serve_forever, args=(0.1,), name="mikage-analysis-server", daemon=True)
        with self._lock:
            if self._stopped.is_set():
                httpd.server_close()
                return
            self._listening.insert(0, httpd)
            httpd.thread.start()

    def _take_over(self, port: int) -> None:
        """Waits for the settings' port (the QGIS that held it closed), so that the page's address answers on this PC."""
        while not self._stopped.wait(TAKE_OVER_SECONDS):
            try:
                return self._listen(port)
            except OSError:
                continue

    @property
    def port(self) -> int:
        """The page's port: the settings' once it is held."""
        return self._listening[0].port

    @property
    def url(self) -> str:
        """The page's address (the same each time, on the settings' port)."""
        return f"http://127.0.0.1:{self.port}/"

    def page_version(self) -> str:
        """The version of the page given (its build's), read once."""
        if self._page_version is None:
            m = PAGE_VERSION.search(self.page())
            self._page_version = m.group(1).decode("utf-8") if m else ""
        return self._page_version

    def stop(self) -> None:
        with self._lock:
            self._stopped.set()
            listening = list(self._listening)
        for httpd in listening:
            httpd.shutdown()
            httpd.server_close()
            # A browser keeps its connections open: a page would go on with this server after MIKAGE is loaded again.
            httpd.drop_connections()
            httpd.thread.join(5)

    def layers(self) -> set[str]:
        """The settings' layers and tables, and those named by the Web Maps read here (lower case)."""
        with self._lock:
            learned = set(self._map_layers)
        return layer_urls((self.settings() or {}).get("config")) | learned

    def hosts(self) -> set[str]:
        """The servers whose Web Maps the page may read (web_map_hosts)."""
        return web_map_hosts((self.settings() or {}).get("config"))

    def learn_map(self, url: str, data: Any) -> None:
        """Takes the layers a Web Map's JSON (read from its data URL `url`) names: the page may then read them."""
        found = web_map_layers(data)
        with self._lock:
            self._maps.add(clean_url(url).lower())
            for u in found:
                if len(self._map_layers) >= MAX_MAP_LAYERS:
                    break
                self._map_layers.add(u)

    def knows_map(self, url: str) -> bool:
        with self._lock:
            return clean_url(url).lower() in self._maps

    def base_allowed(self, url: str) -> bool:
        """Whether the page may read `url` as a background map (the settings' maps, or what their styles name)."""
        if base_map_roots((self.settings() or {}).get("config")).allows(url):
            return True
        with self._lock:
            return self._learned.allows(url)

    def learn(self, url: str, body: bytes) -> None:
        """Takes the addresses a style (or TileJSON) read from `url` names."""
        try:
            value = json.loads(body.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            return
        with self._lock:
            for address, any_after in style_addresses(value, url):
                if len(self._learned) >= MAX_LEARNED:
                    break
                self._learned.add(address, any_after)


class _Server(LocalServer):
    # A page in parts opens several connections at once, and so does every tab: with the usual 5 waiting, Windows can refuse the next.
    request_queue_size = 64
    # A port another program holds is never shared (Windows lets SO_REUSEADDR take it over; elsewhere it only lets a port
    # be taken again at once after its server closed).
    allow_reuse_address = os.name != "nt"
    owner: AnalysisServer
    thread: threading.Thread

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def origin(self) -> str:
        """The page's origin on this port, as the browser sends it (Origin; with a slash after it, the referer of its requests to the servers)."""
        return f"http://127.0.0.1:{self.port}"

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # (Not HTTPServer's: it asks the name of this PC, which may wait for a DNS server.)
        TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.port


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _Server

    # ---- answering ------------------------------------------------------------------------------------

    def log_message(self, format: str, *args) -> None:  # noqa: A002 (the base class's name)
        """Nothing on the console (QGIS's Python console would show every request)."""

    def _send(self, status: int, body: bytes, kind: str, extra: Optional[dict] = None) -> None:
        extra = dict(extra or {})
        self._sent = True
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", extra.pop("Cache-Control", "no-store"))
        self.send_header("X-Content-Type-Options", "nosniff")
        # Which dashboard is open (the page's address) is not told to the sites of the background maps.
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, value: Any) -> None:
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _fail(self, status: int, message: str) -> None:
        # (A refused request's body may be left unread: the connection is not used again.)
        self.close_connection = True
        self._json(status, {"error": {"code": status, "message": message}})

    def _broke(self, error: Exception) -> None:
        """What MIKAGE could not do for the page: the page shows the reason, and the 監査ログ keeps it (core/page_audit.broke)."""
        from .page_audit import broke

        broke(urlsplit(self.path).path, error, time.perf_counter() - self._started)
        self._json(500, error_value(error))

    # ---- who may ask ----------------------------------------------------------------------------------

    def _to(self, address: str) -> None:
        """Moves the browser to an address of the page's origin."""
        self._send(302, b"", "text/plain", {"Location": self.server.origin + address})

    def _navigating(self) -> bool:
        """
        Whether the browser itself goes there (a link clicked, an address typed, another program), and not another page's
        fetch, image, script or frame (they could not read the page, but need not reach it either).
        """
        return self.headers.get("Sec-Fetch-Dest") in (None, "document")

    def _where(self) -> Optional[str]:
        """The path asked, or None (answered already: not this PC's address, or not the page asking)."""
        path = urlsplit(self.path).path
        host = self.headers.get("Host", "")
        if host == f"localhost:{self.server.port}" and path == "/" and self._navigating():
            self._to("/")
            return None
        if host != f"127.0.0.1:{self.server.port}":
            self._fail(403, "この PC の 127.0.0.1 からのみ接続可能")
            return None
        # What the page asks: from the page only. The browser says where a request comes from (the page cannot change it),
        # so another site's page (cross-site), another port's (same-site) and an address typed (none) get nothing.
        if path.startswith(("/mikage/", ASSETS)) and self.headers.get("Sec-Fetch-Site") != "same-origin":
            self._fail(403, f"統合データ分析のページ（{self.server.origin}/）からのみ使用可能")
            return None
        return path

    # ---- the addresses --------------------------------------------------------------------------------

    def _share(self) -> bool:
        """
        A dashboard's link (`/dashboard/<ID>`): a move to the page on that
        dashboard (its `?name=value` too). True when it was one (answered).
        """
        split = urlsplit(self.path)
        m = SHARE.match(split.path)
        if m is None:
            return False
        if self.headers.get("Host", "") not in (f"127.0.0.1:{self.server.port}", f"localhost:{self.server.port}"):
            self._fail(403, "この PC の 127.0.0.1 からのみ接続可能")
            return True
        if not self._navigating():
            self._fail(403, "他のページからは使用不可")
            return True
        self._to(f"/#dashboard/{m.group(1)}" + (f"?{split.query}" if split.query else ""))
        return True

    #: When the request being answered came (time.perf_counter).
    _started = 0.0
    #: Whether its answer has begun.
    _sent = False

    def do_GET(self) -> None:  # noqa: N802 (the base class's name)
        self._for_page(self._get)

    def _for_page(self, answer: Callable[[], None]) -> None:
        """
        Answers a request: what MIKAGE records meanwhile (a dashboard's 入力 part writing…) was asked by the page. Always
        answered: a connection closed without a word would read as 「MIKAGE に接続不可」 on the page, though MIKAGE is here.
        """
        from .audit import from_page

        self._started, self._sent = time.perf_counter(), False
        with from_page():
            try:
                answer()
            except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
                # (ConnectionError: the page has gone.)
                if self._sent or isinstance(error, ConnectionError):
                    raise
                # (The request's body may be left unread: the connection is not used again.)
                self.close_connection = True
                self._broke(error)

    def _get(self) -> None:
        if self._share():
            return
        where = self._where()
        if where is None:
            return
        owner = self.server.owner
        if where == "/":
            self._send(200, owner.page(), "text/html; charset=utf-8")
        elif where.startswith(ASSETS):
            self._part(where[len(ASSETS):])
        elif where == ALIVE:
            self._json(200, {"server": owner.id, "page": owner.page_version()})
        elif where == "/mikage/config":
            self._json(200, {**(owner.settings() or {}), "server": owner.id})
        elif where == "/mikage/base":
            self._base()
        elif where.startswith(FEED + "/"):
            self._feed("GET", where[len(FEED):], None)
        elif where.startswith(DASHBOARDS + "/"):
            self._dashboards("GET", where[len(DASHBOARDS):], None)
        elif where.startswith(INPUT + "/"):
            self._inputs("GET", where[len(INPUT):], None)
        elif where.startswith(VIEW + "/"):
            self._views("GET", where[len(VIEW):], None)
        elif where.startswith(ETL + "/"):
            self._etl("GET", where[len(ETL):], None)
        elif where.startswith(HISTORY + "/"):
            self._history("GET", where[len(HISTORY):], None)
        elif where.startswith(CONFIG_ITEM + "/"):
            self._config_item("GET", where[len(CONFIG_ITEM):], None)
        elif where == BUILDER and owner.builder is not None:
            if not self._navigating():
                return self._fail(403, "他のページからは使用不可")
            self._send(200, owner.builder(), "text/html; charset=utf-8")
        else:
            self._fail(404, "ない")

    def _part(self, name: str) -> None:
        """A part of the page: kept by the browser for good (its name says its contents); 404 when this version has none so named."""
        kind = PART_KINDS.get(os.path.splitext(name)[1].lower())
        part = self.server.owner.part
        data = part(name) if kind and part is not None else None
        if kind is None or data is None:
            return self._fail(404, "この版の MIKAGE のページにない部品（MIKAGE の更新あり。ページを再読み込み）")
        self._send(200, data, kind, {"Cache-Control": "private, max-age=31536000, immutable"})

    def _dashboards(self, method: str, path: str, body: Any) -> None:
        """ダッシュボード's address (core/dashboards.Dashboards.handle): its JSON."""
        dashboards = self.server.owner.dashboards
        if dashboards is None:
            return self._fail(404, "この MIKAGE はダッシュボードに非対応")
        query = parse_qs(urlsplit(self.path).query)
        try:
            status, value = dashboards.handle(method, path, query, body)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            return self._broke(error)
        self._json(status, value)

    def _inputs(self, method: str, path: str, body: Any) -> None:
        """A dashboard's 入力 part (core/dash_inputs.Inputs.handle): its JSON."""
        inputs = self.server.owner.inputs
        if inputs is None:
            return self._fail(404, "この MIKAGE はダッシュボードからの書き込みに非対応（MIKAGE の「統合データ分析（ブラウザ）」から開き直し）")
        query = parse_qs(urlsplit(self.path).query)
        try:
            status, value = inputs.handle(method, path, query, body)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            return self._broke(error)
        self._json(status, value)

    def _views(self, method: str, path: str, body: Any) -> None:
        """A dashboard's 表示 part (core/dash_views.Views.handle): its JSON, or a picture's bytes (not kept by the browser)."""
        from .dash_views.common import MAX_PICTURE, Picture

        views = self.server.owner.views
        if views is None:
            return self._fail(404, "この MIKAGE はダッシュボードの表示の部品に非対応（MIKAGE の「統合データ分析（ブラウザ）」から開き直し）")
        query = parse_qs(urlsplit(self.path).query)
        try:
            status, value = views.handle(method, path, query, body)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            return self._broke(error)
        if isinstance(value, Picture):
            if len(value.data) > MAX_PICTURE:
                return self._fail(502, "画像が過大")
            return self._send(status, value.data, value.kind)
        self._json(status, value)

    def _etl(self, method: str, path: str, body: Any) -> None:
        """空間 ETL's window (core/spatial_etl_jobs.EtlJobs.handle): its JSON, or a web tool's .sd (not kept by the browser)."""
        from .spatial_etl_jobs import SdFile

        etl = self.server.owner.etl
        if etl is None:
            return self._fail(404, "この MIKAGE は空間 ETL に非対応（MIKAGE の「統合データ分析（ブラウザ）」から開き直し）")
        query = parse_qs(urlsplit(self.path).query)
        try:
            status, value = etl.handle(method, path, query, body, self.server.origin + "/")
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            return self._broke(error)
        if isinstance(value, SdFile):
            return self._send(status, value.data, "application/octet-stream")
        self._json(status, value)

    def _history(self, method: str, path: str, body: Any) -> None:
        """クエリの履歴 (core/query_history.QueryHistory.handle): its JSON."""
        history = self.server.owner.history
        if history is None:
            return self._fail(404, "この MIKAGE はクエリの履歴の保存に非対応（MIKAGE の「統合データ分析（ブラウザ）」から開き直し）")
        try:
            status, value = history.handle(method, path, body)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            return self._broke(error)
        self._json(status, value)

    def _config_item(self, method: str, path: str, body: Any) -> None:
        """設定ファイル作成ツール's questions and 「公開」 (core/config_item_page.ConfigPage.handle): its JSON."""
        page = self.server.owner.config_item
        if page is None:
            return self._fail(404, "この MIKAGE は設定ファイルの公開に非対応（MIKAGE の「設定ファイル作成ツール…」から開き直し）")
        try:
            status, value = page.handle(method, path, parse_qs(urlsplit(self.path).query), body)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            return self._broke(error)
        self._json(status, value)

    def _route(self, body: Any) -> None:
        """
        How the page reads a layer of the settings (core/analysis_direct.py):
        {direct, token, expires, zone?} or {direct, why}. With `base: true`, a
        background map of the settings' `baseMaps` (its URL as written). With
        `zones: true`, the page converts a layer's dates itself (else such a
        layer is read through MIKAGE: analysis_direct.for_page).
        """
        from .analysis_direct import for_page

        owner = self.server.owner
        url = body.get("url") if isinstance(body, dict) else None
        if not isinstance(url, str):
            return self._fail(400, "要求は読み込み不可（{url, renew} の JSON で送信）")
        if body.get("base") is True:
            if not base_map_roots((owner.settings() or {}).get("config")).allows(url):
                return self._fail(403, BASE_ONLY)
        elif daily_covers((owner.settings() or {}).get("config"), url):
            pass  # the web tool 「日次の計算」: the page calls it itself (its uploads, submitJob, its jobs)
        else:
            why = refusal(url, owner.layers(), owner.hosts())
            if why:
                return self._fail(403, why)
            data = map_data_url(url)
            if data and not owner.knows_map(data):
                # A Web Map: MIKAGE reads its JSON once itself, to know which layers the page may then read (directly or not).
                try:
                    owner.learn_map(data, owner.ask(data, {}))
                except Exception as error:  # noqa: BLE001 (the page reads it through MIKAGE then, and sees why)
                    return self._json(200, {"direct": False, "why": f"Web マップは読み込み不可（{error_value(error)['error']['message']}）"})
        if owner.route is None:
            return self._json(200, {"direct": False, "why": "この MIKAGE はページからの直接の読み込みに非対応"})
        try:
            value = for_page(owner.route(clean_url(url), body.get("renew") is True, self.server.origin + "/"), body.get("zones") is True)
        except Exception as error:  # noqa: BLE001 (read through MIKAGE then, and why)
            value = {"direct": False, "why": error_value(error)["error"]["message"]}
        self._json(200, value)

    def _audit(self, body: Any) -> None:
        """What the page saved and copied, into MIKAGE's audit log (core/page_audit.take)."""
        from .page_audit import take

        try:
            value = take(body)
        except ValueError as error:
            return self._fail(400, str(error))
        self._json(200, value)

    def _words(self, body: Any) -> None:
        """言葉で作る (core/dashboard_words.py): the SQL written, or why not ({error}); the model may take a while."""
        self._assisted(self.server.owner.words, body, "この MIKAGE は「言葉で作る」に非対応（生成 AI の「ミカゲと話す」の設定なし）")

    def _propose(self, body: Any) -> None:
        """どう見せたい？ (core/dashboard_propose.py): the parts or the settings chosen, or why not ({error})."""
        self._assisted(self.server.owner.propose, body, "この MIKAGE は部品を提案しない（生成 AI の「部品の提案」の設定なし）")

    def _ticket_draft(self, body: Any) -> None:
        """文章から仮入力 (core/ticket_draft.py): the kind and the title of a text, or why not ({error})."""
        self._assisted(self.server.owner.ticket_draft, body, "この MIKAGE は文章の読み取りに非対応（生成 AI の「チケットの下書き」の設定なし）")

    def _assisted(self, answer: Optional[Callable[[Any], dict]], body: Any, without: str) -> None:
        """What MIKAGE's generative AI answers (`without`: said when it is not set up)."""
        if answer is None:
            return self._fail(404, without)
        try:
            value = answer(body)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            value = error_value(error)
        self._json(200, value)

    def _feed(self, method: str, path: str, body: Any) -> None:
        """新着画像's address (core/feed.Feed.handle): its JSON, or a thumbnail's bytes."""
        feed = self.server.owner.feed
        if feed is None:
            return self._fail(404, "この MIKAGE は新着画像の表示に非対応（MIKAGE の「新着画像」から開き直し）")
        query = parse_qs(urlsplit(self.path).query)
        try:
            status, value, kind = feed.handle(method, path, query, body)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            return self._broke(error)
        if kind == "json":
            return self._json(status, value)
        # A thumbnail: kept by this browser for an hour (its address carries which start of the server the page began with).
        self._send(status, value, kind, {"Cache-Control": "private, max-age=3600"})

    def _base(self) -> None:
        """A background map's tile, style or resource through MIKAGE (`?u=<url>`): the settings' maps only."""
        owner = self.server.owner
        url = (parse_qs(urlsplit(self.path).query).get("u") or [""])[0]
        if owner.fetch is None:
            return self._fail(404, "この MIKAGE は背景地図の中継に非対応")
        if not owner.base_allowed(url):
            return self._fail(403, BASE_ONLY)
        # Where the map's server sends the request on to is let in as the address asked is (#545: a redirect read anything).
        refused: list[str] = []

        def allowed(target: str) -> bool:
            if owner.base_allowed(target):
                return True
            refused.append(target)
            return False

        try:
            body = owner.fetch(_http(url) or url, allowed)
        except Exception as error:  # noqa: BLE001 (the page shows the reason; the map leaves the tile empty)
            if refused:
                return self._fail(403, BASE_ONLY)
            # A tile the map's server does not have (no data there, a zoom it was not made for) is told apart from a
            # server that failed: the page draws the first zoom with tiles instead.
            return self._fail(404 if not_there(error) else 502, error_value(error)["error"]["message"])
        if len(body) > MAX_BASE:
            return self._fail(502, "背景地図の答えが過大")
        kind, body = kind_of(body)
        if kind.startswith("application/json"):
            owner.learn(url, body)
        # Kept by this browser only, for a day.
        self._send(200, body, kind, {"Cache-Control": "private, max-age=86400"})

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        self._for_page(self._post)

    #: The addresses asked with one JSON each, and their answers.
    _ASKED = {WORDS: _words, PROPOSE: _propose, TICKET_DRAFT: _ticket_draft, TOKEN: _route, AUDIT: _audit}

    def _post(self) -> None:
        where = self._where()
        if where is None:
            return
        owner = self.server.owner
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.server.origin:
            return self._fail(403, "他のページからは使用不可")
        if where != "/mikage/esri" and where not in self._ASKED and not where.startswith(
                (FEED + "/", DASHBOARDS + "/", INPUT + "/", VIEW + "/", ETL + "/", HISTORY + "/", CONFIG_ITEM + "/")):
            return self._fail(404, "ない")
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if size < 0 or size > (MAX_ATTACH if where in ATTACH else MAX_BODY):
            return self._fail(413, "要求が過大")
        if where in self._ASKED or where.startswith((FEED + "/", DASHBOARDS + "/", INPUT + "/", VIEW + "/", ETL + "/", HISTORY + "/", CONFIG_ITEM + "/")):
            try:
                body = json.loads(self.rfile.read(size).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                return self._fail(400, "要求は読み込み不可（JSON で送信）")
            if (answer := self._ASKED.get(where)) is not None:
                return answer(self, body)
            if where.startswith(DASHBOARDS + "/"):
                return self._dashboards("POST", where[len(DASHBOARDS):], body)
            if where.startswith(INPUT + "/"):
                return self._inputs("POST", where[len(INPUT):], body)
            if where.startswith(VIEW + "/"):
                return self._views("POST", where[len(VIEW):], body)
            if where.startswith(ETL + "/"):
                return self._etl("POST", where[len(ETL):], body)
            if where.startswith(HISTORY + "/"):
                return self._history("POST", where[len(HISTORY):], body)
            if where.startswith(CONFIG_ITEM + "/"):
                return self._config_item("POST", where[len(CONFIG_ITEM):], body)
            return self._feed("POST", where[len(FEED):], body)
        try:
            asked = json.loads(self.rfile.read(size).decode("utf-8"))
            url, params = asked["url"], asked.get("params") or {}
            if not isinstance(url, str) or not isinstance(params, dict):
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return self._fail(400, "要求は読み込み不可（{url, params} の JSON で送信）")
        why = refusal(url, owner.layers(), owner.hosts())
        if why:
            return self._fail(403, why)
        form = {str(k): v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in params.items() if k not in OWN_FIELDS}
        try:
            value = owner.ask(clean_url(url), form)
        except Exception as error:  # noqa: BLE001 (every failure goes back to the page with its reason)
            value = error_value(error)
        data = map_data_url(url)
        if data and clean_url(url).lower().endswith("/data") and isinstance(value, dict) and "error" not in value:
            owner.learn_map(data, value)
        self._json(200, value)


# ---- alone (the tool's browser tests: mock_esri) --------------------------------------------------------


def _ask_directly(url: str, form: dict, token: str = "") -> dict:
    """A read without MIKAGE: the form POSTed as it is (with `token` when given); the server's error answers as they are."""
    from http.client import HTTPException
    from urllib.error import HTTPError
    from urllib.parse import urlencode
    from urllib.request import Request, urlopen

    from .esri import UnreachableError

    request = Request(url, data=urlencode({**form, "f": "json", **({"token": token} if token else {})}).encode("utf-8"), method="POST",
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    sent = time.time()
    try:
        with urlopen(request, timeout=60) as reply:  # noqa: S310 (a layer of the settings file only: refusal())
            server_clock.note(url, reply.headers.get("Date"), sent, time.time())
            return json.loads(reply.read().decode("utf-8-sig"))
    except HTTPError:
        raise
    except (OSError, HTTPException) as error:  # no answer, or cut off on the way: as MIKAGE's own client says it (qgis_io/network.py)
        raise UnreachableError(detail=f"{url.split('?')[0]}：{getattr(error, 'reason', None) or error}") from error


def _upload_directly(url: str, name: str, data: bytes, token: str = "", field: str = "file") -> dict:
    """A file POSTed as multipart without MIKAGE (日次の計算's material to the web tool's uploads, a ticket's file; with `token` when given)."""
    from urllib.request import Request, urlopen

    from .esri import EsriError

    boundary = f"mikage-{secrets.token_hex(12)}"
    fields = {"f": "json", **({"token": token} if token else {})}
    safe = re.sub(r'["\r\n\\]', "_", name)
    body = b"".join([f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8") for k, v in fields.items()]
                    + [f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{safe}"\r\n'
                       "Content-Type: application/octet-stream\r\n\r\n".encode("utf-8"), data, f"\r\n--{boundary}--\r\n".encode("utf-8")])
    request = Request(url, data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urlopen(request, timeout=120) as reply:  # noqa: S310 (the settings file's dailyService only: plan_files)
        value = json.loads(reply.read().decode("utf-8-sig"))
    if isinstance(value, dict) and isinstance(value.get("error"), dict):
        raise EsriError(f"{value['error'].get('code')} {value['error'].get('message') or ''}".strip())
    return value if isinstance(value, dict) else {}


class PlainRowFiles:
    """チケット管理's attachments without MIKAGE (core/tickets Files; with `token` when given)."""

    def __init__(self, token: str = ""):
        self.token = token

    def post(self, url: str, name: str, data: bytes) -> dict:
        return _upload_directly(url, name, data, self.token, "attachment")

    def get(self, url: str) -> bytes:
        return _fetch_directly(url + (f"?token={self.token}" if self.token else ""), lambda _target: False)


def _fetch_directly(url: str, allowed: Callable[[str], bool]) -> bytes:
    """A background map without MIKAGE (no sign-in, no proxy): the tool's browser tests. Redirected only where `allowed`."""
    from urllib.error import URLError
    from urllib.request import HTTPRedirectHandler, Request, build_opener

    class Checked(HTTPRedirectHandler):
        max_redirections = 5

        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001 (urllib's)
            if not allowed(newurl):
                raise URLError(f"{newurl.split('?', 1)[0]} への転送には従わない")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    with build_opener(Checked).open(Request(url, headers={"User-Agent": "MIKAGE"}), timeout=60) as reply:  # noqa: S310 (base_allowed() first)
        return reply.read(MAX_BASE + 1)


def main(argv: Optional[list] = None) -> None:
    import argparse

    from .analysis_direct import direct_on, route_of
    from .jsonc import load_jsonc
    from .roles import allows

    parser = argparse.ArgumentParser(description="統合データ分析のページを MIKAGE なしで出す（サインインのないサーバー向け。ブラウザのテスト用）")
    parser.add_argument("--page", required=True, help="mikage-analysis のページ（ビルドの index.html。部品は隣の assets/）")
    parser.add_argument("--config", required=True, help="設定ファイル（.json・.jsonc）")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--feed-store", default="", help="新着画像の保存した条件を置く SQLite（既定: 一時フォルダ）")
    parser.add_argument("--query-history", default="", help="クエリの履歴を置く SQLite（既定: 一時フォルダ）")
    parser.add_argument("--time-zone", choices=[n for n, _ in time_display.CHOICES], default="jst",
                        help="時刻の表示（日本時間 jst・UTC utc。MIKAGE の個人設定と同じ）")
    parser.add_argument("--words", default="", help="言葉で作るの答え（問い → SQL の JSON。生成 AI なし。ブラウザのテスト用）")
    parser.add_argument("--propose", default="", help="どう見せたい？の答え（頼み → {picks, settings} の JSON。生成 AI なし。ブラウザのテスト用）")
    parser.add_argument("--ticket-draft", default="", help="チケットの文章から仮入力の答え（文にある語 → {kind, title} の JSON。生成 AI なし。ブラウザのテスト用）")
    parser.add_argument("--token", default="", help="サーバーのトークン（ページへ渡し、MIKAGE を通す読み込みにも付ける。模擬サーバーの --token）")
    parser.add_argument("--export-folder", default="", help="撮像計画ファイル出力で、出力先のないシステムのファイルを書くフォルダ（既定: 一時フォルダ）")
    parser.add_argument("--roles", default=None, help="ダッシュボードの入力と共通の指標で使う担当のコード（PLANNER・OBSERVER など、カンマ区切り。既定: すべての機能）")
    parser.add_argument("--qgis-now", default="", help="ダッシュボードの表示に渡す QGIS の今（名前 → 値の JSON。聞かれるたびに読み直す。QGIS なし。ブラウザのテスト用）")
    parser.add_argument("--etl-fake", action="store_true",
                        help="空間 ETL を ArcGIS Pro の代わりに偽の ArcPy（mikage/tests/fake_arcpy_etl.py の見本のデータ）で動かす（ブラウザのテスト用）")
    parser.add_argument("--audit-folder", default="", help="ページが保存・コピーしたものの監査ログを書くフォルダ（既定: 記録しない）")
    args = parser.parse_args(argv)
    time_display.choose(args.time_zone)
    if args.audit_folder:
        from . import audit

        log = audit.AuditLog(args.audit_folder, audit.AuditSettings())
        audit.set_log(log)
        log.start()

    folder = PageFolder(args.page)

    def settings() -> dict:
        with open(args.config, encoding="utf-8-sig") as f:
            config = load_jsonc(f.read())
        return {"name": os.path.basename(args.config), "config": config, "problem": "", "timeZone": args.time_zone,
                "words": bool(args.words), "propose": bool(args.propose), "ticketDraft": bool(args.ticket_draft), "direct": direct_on(config), "inputs": True, "views": True, "history": True, "etl": "spatialEtl" in config,
                "tickets": "tickets" in config, "knowledge": "knowledge" in config,
                "dataManage": "dataChanges" in config and (roles is None or allows("data.manage", roles)),
                "outline": bool(config.get("observationStores")) and (roles is None or allows("observations.record", roles)),
                "logs": roles is None or allows("logs.read", roles)}

    def zones() -> None:
        # The settings file's time zones (timeZone, timeZones), as MIKAGE sets them when its settings change.
        time_zone.set_rules(time_zone.time_zones_of(settings()["config"], []))

    def ask(url: str, form: dict) -> dict:
        # Dates converted both ways as MIKAGE's client does (EsriClient.ask), for a layer with a time zone.
        zones()
        op = time_zone.esri_operation(url)
        rule = time_zone.rule_for(op[0]) if op else None
        if rule is None:
            return _ask_directly(url, form, args.token)
        try:
            info = _ask_directly(op[0], {}, args.token)
        except Exception:  # noqa: BLE001 (the shift alone, as EsriClient.layer_times)
            info = {}
        times = time_zone.layer_times(info, rule)
        value = _ask_directly(url, time_zone.to_service(form, op[1], times), args.token)
        time_zone.from_service(value, times)
        return value

    def route(url: str, renew: bool, referer: str) -> dict:
        zones()
        found = route_of(url, referer, renew, on=direct_on(settings()["config"]))
        # The token is the ArcGIS server's and its portal's (a background map elsewhere, a tile server, gets none).
        return {**found, "token": args.token} if found["direct"] and re.search(r"/(rest/services|sharing/rest)/", url.lower()) else found

    from tempfile import gettempdir

    from .dash_inputs import Inputs
    from .dash_inputs.plain import PlainInputEnv
    from .dash_views import Views
    from .dash_views.plain import PlainViewEnv
    from .dashboards import Dashboards, PlainDashboardEnv
    from .feed import Feed, FeedStore, PlainEnv
    from .query_history import QueryHistory
    from .request.api import user_teams

    store = FeedStore(args.feed_store or os.path.join(gettempdir(), f"mikage-feed-{os.getpid()}.sqlite"))
    # 新着画像's thumbnails (a URL each, no sign-in here) follow redirects as MIKAGE's own thumbnails do; the check of #545 is the background maps'.
    feed = Feed(PlainEnv(settings, ask, lambda url: _fetch_directly(url, lambda _target: True)), store)
    roles = [c.strip() for c in args.roles.split(",") if c.strip()] if args.roles is not None else None
    dashboards = Dashboards(PlainDashboardEnv(settings, ask, roles, user_teams))
    words = None
    if args.words:
        from .dashboard_words import canned

        with open(args.words, encoding="utf-8-sig") as f:
            words = canned(json.load(f))
    propose = None
    if args.propose:
        from .dashboard_propose import canned as proposed

        with open(args.propose, encoding="utf-8-sig") as f:
            propose = proposed(json.load(f))
    ticket_draft = None
    if args.ticket_draft:
        from .ticket_draft import canned as drafted

        with open(args.ticket_draft, encoding="utf-8-sig") as f:
            ticket_draft = drafted(json.load(f))
    out = args.export_folder or os.path.join(gettempdir(), f"mikage-plan-files-{os.getpid()}")
    inputs = Inputs(PlainInputEnv(settings, ask, roles, os.path.dirname(os.path.abspath(args.config)), out,
                                  lambda url, name, data: _upload_directly(url, name, data, args.token), PlainRowFiles(args.token)))
    def looks() -> dict:
        # (Read again each time: the browser tests change what QGIS shows.)
        if not args.qgis_now:
            return {}
        try:
            with open(args.qgis_now, encoding="utf-8-sig") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    views = Views(PlainViewEnv(settings, ask, lambda url: _fetch_directly(url, lambda _target: True), roles, looks))
    inputs.env.dash_views, views.env.dash_inputs = views, inputs
    from .spatial_etl_jobs import EtlJobs, etl_settings_of, fake_engine

    def etl_settings():
        config = settings()["config"]
        return etl_settings_of(config["spatialEtl"], []) if "spatialEtl" in config else None

    # --etl-fake: no ArcGIS Pro (no python.exe), the fake ArcPy runs in this process.
    fake_access = (lambda portal, referer, renew: {"token": "etl-fake", "expires": int(time.time() * 1000) + 3_600_000,
                                                    "user": "etl-fake", "why": ""})
    etl = EtlJobs(etl_settings, fake_engine() if args.etl_fake else None, needs_python=not args.etl_fake,
                  **({"access": fake_access} if args.etl_fake else {}))
    history = QueryHistory(args.query_history or os.path.join(gettempdir(), f"mikage-queries-{os.getpid()}.sqlite"))
    server = AnalysisServer(folder.page, settings, ask, args.port, _fetch_directly, feed, dashboards, words, route, inputs, views, etl, propose, history,
                            folder.part, ticket_draft=ticket_draft)
    print(server.url, flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        server.stop()
        etl.stop()


if __name__ == "__main__":
    main()
