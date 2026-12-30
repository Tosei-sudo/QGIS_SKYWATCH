"""
稼働の確認 of ArcGIS: the servers and portals of the settings file answering, one row read of every service (a server whose
database has stopped still describes its layers), the servers' certificates, and once a day 接続と表の点検 whole
(core/health.py). Read only.
"""
from __future__ import annotations

import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional, Sequence
from urllib.parse import urlsplit

from .. import health, sign_in
from ..esri import EsriClient, EsriError, UnreachableError
from ..server_logs import sites_of
from ..together import read_together
from .keys import UptimeSettings
from .states import DAY, NOTE, OK, STOP, Seen, of

#: The looks in a row that failed, or were slow, before 停止 or 注意.
FAILS, SLOWS = 2, 3
#: Services read at once.
AT_ONCE = 6
CERTIFICATE_TIMEOUT = 15
_LAYER = re.compile(r"/(FeatureServer|MapServer)/\d+/?$", re.IGNORECASE)
_SERVICE = re.compile(r"/rest/services/(.+?)/(FeatureServer|MapServer|ImageServer|GPServer|VectorTileServer|SceneServer|GeocodeServer)\b",
                      re.IGNORECASE)
_ONLINE = re.compile(r"(^|\.)arcgis(online)?\.com$", re.IGNORECASE)
#: What stops with a service, by the settings file's key that names it (their names in the config builder).
USES = {
    "imageCatalogs": "画像カタログ", "imageCorrections": "クイック幾何補正の共有", "imageJoins": "結合画像の共有", "imageJoinRules": "結合ルール",
    "imageDone": "判読済み（新着画像）", "dem": "標高（クイック幾何補正・3D マップ）", "satelliteCatalogs": "衛星カタログ（TLE）", "sensorCatalogs": "センサーモード",
    "satelliteAliases": "衛星名の対応表", "satelliteModes": "衛星とモードの紐付け", "satelliteOutages": "衛星・システムの障害情報",
    "groundStations": "地上局・処理の工程", "requestStores": "撮像依頼", "dailyService": "日次の計算（Web ツール）", "observationStores": "観測記録",
    "glossary": "備考の単語集", "alertReports": "通報", "assignments": "分担", "imageReviews": "画像の評価", "handover": "引き継ぎメモ",
    "events": "イベント", "referenceInfo": "参考情報", "buildings": "建物台帳", "organizations": "組織台帳", "sight": "見通し",
    "interests": "個人の関心地域・地点", "namedAreas": "共有の関心地域", "users": "利用者", "baseMaps": "背景地図", "startupLayers": "起動時のレイヤー",
    "geocoders": "地名検索", "movingFeeds": "移動体（AIS・ADS-B）", "gpServices": "サーバー処理", "sarSimService": "SAR シミュレーション",
    "detectionOutputs": "検出結果の転記先", "aiResultSources": "外部 AI の結果", "featureUse": "機能の使われ方", "dashboards": "ダッシュボード",
    "dashboardComments": "ダッシュボードのコメント", "dashboardRevisions": "ダッシュボードの変更履歴", "dashboardMetrics": "ダッシュボードの共通の指標",
    "dashboardEditing": "ダッシュボードを編集中の人", "tickets": "チケット管理", "notices": "通知", "knowledge": "ナレッジ",
    "analysisTables": "統合データ分析のそのほかの表",
}


@dataclass
class Service:
    """A service of the settings file, and what is read of it."""
    url: str
    #: The layer one row is read of; None: only its description (no rows: a raster, a tool, tiles).
    layer: Optional[str] = None
    #: The settings file's keys that name it, and the labels of their entries.
    keys: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    @property
    def path(self) -> str:
        m = _SERVICE.search(self.url)
        return m.group(1) if m else self.url

    @property
    def name(self) -> str:
        used = [USES.get(k, k) for k in self.keys]
        if len(used) > 2:
            return f"MIKAGE の表（{self.path}）"
        return f"{'・'.join(used)}（{'・'.join(self.labels) if len(used) == 1 and len(self.labels) == 1 else self.path}）"

    @property
    def uses(self) -> str:
        return "・".join(USES.get(k, k) for k in self.keys)


def services_of(config: Any) -> list[Service]:
    """The services of the settings file (each once, however many of its layers are named), in its order; ArcGIS Online's left out."""
    out: dict[str, Service] = {}
    for target in health.targets(config):
        m = _SERVICE.search(target.url)
        if m is None or _ONLINE.search(sign_in.host_of(target.url)):
            continue
        service = out.setdefault(target.url[:m.end()].lower(), Service(target.url[:m.end()]))
        key = re.split(r"[.\[]", target.path, maxsplit=1)[0]
        if key not in service.keys:
            service.keys.append(key)
        if target.label and target.label not in service.labels:
            service.labels.append(target.label)
        if service.layer is None and _LAYER.search(target.url):
            service.layer = target.url
    return list(out.values())


def place_of(url: str) -> str:
    return sign_in.host_of(url)


def seconds_text(seconds: float) -> str:
    return f"{seconds:.1f} 秒"


@dataclass
class Tried:
    """One request: how long it took, or why it failed."""
    seconds: float
    error: Optional[EsriError] = None

    @property
    def why(self) -> str:
        return " ".join(str(self.error).split()) if self.error is not None else ""


def tried(ask: Callable[[], Any]) -> Tried:
    started = time.monotonic()
    try:
        ask()
    except EsriError as error:
        return Tried(time.monotonic() - started, error)
    return Tried(time.monotonic() - started)


def _seen(t: Tried, settings: UptimeSettings, said: str, **what: Any) -> Seen:
    """A request as a 対象: 停止 when it failed, 注意 when it was slow."""
    if t.error is not None:
        return Seen(level=STOP, value="応答なし" if isinstance(t.error, UnreachableError) else "エラー", why=t.why, needs=FAILS, group="arcgis", **what)
    value = f"{said} {seconds_text(t.seconds)}"
    if t.seconds > settings.slow_seconds:
        return Seen(level=NOTE, value=value, needs=SLOWS, group="arcgis", **{
            **what, "title": f"{of(what['name'])}応答が遅い", "why": f"応答に {seconds_text(t.seconds)}（{settings.slow_seconds:g} 秒を超えた確認が {SLOWS} 回続いた）"})
    return Seen(level=OK, value=value, group="arcgis", **what)


def check_portals(client: EsriClient, config: Any, settings: UptimeSettings) -> list[Seen]:
    """The portals `signIn` signs in to, asked for their description."""
    portals = list(dict.fromkeys(r.portal for r in config.sign_in if r.portal))
    if config.config_item is not None and config.config_item.portal:
        portals = list(dict.fromkeys([*portals, config.config_item.portal]))
    out = []
    for portal in portals:
        name = "ポータル" if len(portals) == 1 else f"ポータル（{place_of(portal)}）"
        t = tried(lambda url=portal: client.ask(f"{url}/sharing/rest/info", {}))
        out.append(_seen(t, settings, "応答", id=f"portal:{portal}", name=name, place=place_of(portal), head=True, title=f"{of(name)}応答なし",
                         affects="サインインと、設定ファイルの配布が止まる",
                         hints=f"{portal} をブラウザで開けるか。Portal for ArcGIS と Web Adaptor（IIS）のサービスが動いているか"))
    return out


def check_sites(client: EsriClient, config: Any, settings: UptimeSettings) -> list[Seen]:
    """The ArcGIS Server sites of the services, asked for their description."""
    sites = sites_of(config)
    out = []
    for site in sites:
        name = "ArcGIS Server" if len(sites) == 1 else f"ArcGIS Server（{site.name}）"
        t = tried(lambda url=site.url: client.ask(f"{url}/rest/info", {}))
        out.append(_seen(t, settings, "応答", id=f"site:{site.url}", name=name, place=place_of(site.url), head=True, title=f"{of(name)}応答なし",
                         affects="このサーバーの表と画像カタログを使う機能がすべて止まる",
                         hints=f"{site.url}/rest/info をブラウザで開けるか。ArcGIS Server と Web Adaptor（IIS）のサービスが動いているか"))
    return out


def _portal_down(url: str, stopped: Sequence[Seen]) -> str:
    """The place of the portal a server's sign-in needs, while that portal does not answer ("" else)."""
    rule = sign_in.rule_for(url)
    down = {s.id: s.place for s in stopped if s.level == STOP}
    return down.get(f"portal:{rule.portal}", "") if rule is not None and rule.method == "iwa" and rule.portal else ""


def _read_one(client: EsriClient, service: Service) -> None:
    if service.layer is None:
        client.ask(service.url, {})
        return
    row = {"where": "1=1", "outFields": "*", "returnGeometry": "false"}
    try:
        client.ask(f"{service.layer}/query", {**row, "resultRecordCount": "1"})
    except UnreachableError:
        raise
    except EsriError as error:
        # (A service that cannot page refuses to give one row alone: asked for none, which the database still answers.)
        try:
            client.ask(f"{service.layer}/query", {**row, "where": "1=0"})
        except EsriError:
            raise error from None


def check_services(client: EsriClient, config: Any, settings: UptimeSettings, heads: Sequence[Seen],
                   cancelled: Callable[[], bool] = lambda: False) -> tuple[list[Seen], set[str]]:
    """
    One row of every service, and the 対象 kept as they were (the time ran out before them). The services of a server that
    does not answer (`heads`: the servers and portals just asked) are not asked: they have stopped with it.
    """
    down = {s.id.removeprefix("site:").lower() for s in heads if s.id.startswith("site:") and s.level == STOP}
    services = services_of(config)

    def look(service: Service) -> Optional[Tried]:
        if cancelled():
            return None
        return tried(lambda: _read_one(client, service))

    asked = [s for s in services if not any(s.url.lower().startswith(f"{root}/") for root in down)]
    answers = dict(zip((s.url for s in asked), read_together(*(lambda s=s: look(s) for s in asked), limit=AT_ONCE)))
    out, kept = [], set()
    for s in services:
        said = "1 件の読み取り" if s.layer is not None else "応答"
        what: dict[str, Any] = {
            "id": f"service:{s.url}", "name": s.name, "place": _portal_down(s.url, heads) or place_of(s.url), "affects": f"使えなくなる機能: {s.uses}",
            "title": f"{of(s.name)}{'読み取りに失敗' if s.layer is not None else '応答なし'}",
            "hints": f"{s.url} をブラウザで開けるか。ArcGIS Server Manager でサービスが「開始」か。ほかのサービスも同時に止まったなら Oracle が動いているか"}
        if s.url not in answers:
            out.append(Seen(level=STOP, value="ArcGIS Server の応答なし", why="ArcGIS Server の応答がないため、確かめていない", needs=FAILS, group="arcgis", **what))
        elif answers[s.url] is not None:
            out.append(_seen(answers[s.url], settings, said, **what))
        else:
            kept.add(what["id"])
    return out, kept


def certificate_end(host: str, port: int, context: Optional[ssl.SSLContext] = None) -> float:
    """When the certificate of a server ends (ms); ssl.SSLCertVerificationError when it is not taken, OSError when there is none to see."""
    context = context or ssl.create_default_context()
    with socket.create_connection((host, port), timeout=CERTIFICATE_TIMEOUT) as raw, context.wrap_socket(raw, server_hostname=host) as s:
        ends = (s.getpeercert() or {}).get("notAfter")
    if not ends:
        raise OSError("証明書の期限なし")
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(ends), timezone.utc).timestamp() * 1000


#: OpenSSL's 「certificate has expired」.
_EXPIRED = 10


def check_certificates(urls: Iterable[str], settings: UptimeSettings, now: int, context: Optional[ssl.SSLContext] = None,
                       ends_of: Callable[..., float] = certificate_end) -> tuple[list[Seen], set[str]]:
    """The certificates of the https servers of `urls`, and those kept as they were (the server cannot be reached: its own 対象 says so)."""
    hosts: dict[tuple[str, int], None] = {}
    for url in urls:
        u = urlsplit(url)
        if u.scheme.lower() == "https" and u.hostname:
            hosts.setdefault((u.hostname.lower(), u.port or 443))
    out, kept = [], set()
    for host, port in hosts:
        shown = host if port == 443 else f"{host}:{port}"
        what: dict[str, Any] = {
            "id": f"certificate:{shown}", "group": "arcgis", "name": f"サーバー証明書（{shown}）", "place": host, "daily": True,
            "affects": "期限が切れると、MIKAGE とブラウザのどちらもこのサーバーにつながらない", "hints": "証明書を更新し、IIS と ArcGIS の割り当てを新しいものに替える"}
        try:
            left = (ends_of(host, port, context) - now) / DAY
        except ssl.SSLCertVerificationError as error:
            if error.verify_code == _EXPIRED:
                out.append(Seen(level=STOP, value="期限切れ", title=f"サーバー証明書（{shown}）の期限切れ", why="証明書の期限が切れている", **what))
            else:
                out.append(Seen(level=NOTE, value="確認不可", title=f"サーバー証明書（{shown}）は確認不可",
                                why=f"この PC では証明書を信頼できない（{error.verify_message or error.reason}）。社内の認証局なら --ca-file で指定", **what))
            continue
        except (OSError, ValueError):
            kept.add(what["id"])
            continue
        near = left <= settings.certificate_days
        out.append(Seen(level=NOTE if near else OK, value=f"残り {int(left)} 日", title=f"サーバー証明書（{shown}）の期限が近い" if near else "",
                        why=f"証明書の期限まで {int(left)} 日（{settings.certificate_days:g} 日前から知らせる）" if near else "", **what))
    return out, kept


def check_tables(client: EsriClient, config: Any, cancelled: Callable[[], bool] = lambda: False) -> Optional[Seen]:
    """接続と表の点検 whole; None when the time ran out before its end."""
    results = health.check_all(client, config, cancelled)
    if cancelled() or not results:
        return None
    bad = [r for r in results if r.level == health.PROBLEM]
    notes = sum(1 for r in results if r.level == health.NOTE)
    lines = [f"{r.target.name}: {next(f.text for f in r.findings if f.level == health.PROBLEM)}" for r in bad]
    return Seen("tables", "arcgis", "属性と編集の可否", NOTE if bad else OK, f"{len(results)} 件を点検: 問題 {len(bad)}・注意 {notes}", daily=True,
                title=f"接続と表の点検で問題 {len(bad)} 件" if bad else "",
                why="\n".join(lines[:5]) + (f"\nほか {len(lines) - 5} 件" if len(lines) > 5 else ""),
                affects="その表や項目を使う機能が働かない" if bad else "", hints="MIKAGE のメニュー「接続と表の点検…」で全件を見る" if bad else "")


__all__ = ["Service", "USES", "check_certificates", "check_portals", "check_services", "check_sites", "check_tables", "place_of", "services_of", "tried"]
