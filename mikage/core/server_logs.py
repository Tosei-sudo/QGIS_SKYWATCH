"""
ArcGIS Server's own logs, for ログ分析 (tsudo 2026-12-24): what the database said about a save that a layer only
answered with 「失敗」. Read through ArcGIS Server's Administrator API, never written (`logs/query` only):

    https://developers.arcgis.com/rest/enterprise-administration/server/logsquery/

* The sites are those of the settings file's services (`https://gis.example/arcgis/rest/services/…` →
  `https://gis.example/arcgis/admin/logs/query`). When that address gives none (the Web Adaptor need not pass the
  administration on), the address the portal knows the site's administration by (`portals/self/servers`: `adminUrl`),
  if `signIn` covers it: a token is sent only where the settings file says so.
* The person's sign-in must be an administrator's or a publisher's: said when it is not.
* A query gives the newest first, `pageSize` at a time; the next one starts where the last ended (`hasMore`).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from . import audit, health, sign_in
from .esri import EsriClient, EsriError
from .job_tools import server_root

#: Log messages per query, and in all (the newest).
PAGE = 5_000
MOST = 20_000
#: The most of a message that is kept (characters).
MAX_TEXT = 4_000
#: The least level asked, by its name on the page (each with those above it).
LEVELS = ("SEVERE", "WARNING", "INFO", "FINE")
#: ArcGIS Online's servers: no logs of theirs to read.
_ONLINE = re.compile(r"(^|\.)arcgis(online)?\.com$", re.IGNORECASE)


@dataclass(frozen=True)
class Site:
    """An ArcGIS Server site of the settings file: its root (`https://gis.example/arcgis`)."""
    url: str

    @property
    def name(self) -> str:
        return re.sub(r"^https?://", "", self.url)


@dataclass
class Lines:
    rows: list[dict[str, Any]] = field(default_factory=list)
    #: There were more than MOST: the newest were kept.
    cut: bool = False
    #: Why none (or not all) could be read ("" when they could).
    problem: str = ""


def sites_of(config: Any) -> list[Site]:
    """The ArcGIS Server sites of the settings file's services, in its order."""
    out: dict[str, Site] = {}
    for target in health.targets(config):
        root = server_root(target.url)
        if root and not _ONLINE.search(sign_in.host_of(root)):
            out.setdefault(root.lower(), Site(root))
    return list(out.values())


class AdminError(Exception):
    """The Administrator API's own way to refuse (`{"status": "error", "messages": […], "code": 499}`)."""

    def __init__(self, code: Any, messages: Any):
        self.code = code if isinstance(code, int) else 0
        said = " ".join(str(m) for m in messages if m) if isinstance(messages, list) else str(messages or "")
        super().__init__(audit.mask(said) or "理由の記載なし")


def _asked(client: EsriClient, url: str, params: dict[str, str], renewed: bool = False) -> dict[str, Any]:
    token = _token_of(url)
    value = client.ask(url, params, token)
    if value.get("status") == "error":
        error = AdminError(value.get("code"), value.get("messages"))
        if error.code in (498, 499) and token and not renewed and sign_in.renew_for(url):
            return _asked(client, url, params, True)
        raise error
    return value


def _token_of(url: str) -> Optional[str]:
    """The portal token for an address under `signIn`'s iwa entries, sent in the form (the administration's own way); None elsewhere."""
    rule = sign_in.rule_for(url)
    tokens = sign_in.tokens()
    if rule is None or rule.method != "iwa" or tokens is None:
        return None
    return tokens.token(rule)


def _admin_of_portal(client: EsriClient, site: Site) -> Optional[str]:
    """Where the portal says the site is administered (`https://gisserver.example:6443/arcgis`); None when it does not say, or `signIn` does not cover it."""
    rule = sign_in.rule_for(site.url)
    if rule is None or not rule.portal:
        return None
    try:
        servers = client.ask(f"{rule.portal}/sharing/rest/portals/self/servers", {}).get("servers")
    except EsriError:
        return None
    for s in servers if isinstance(servers, list) else []:
        if isinstance(s, dict) and str(s.get("url") or "").rstrip("/").lower() == site.url.lower():
            admin = str(s.get("adminUrl") or "").rstrip("/")
            if admin.lower().startswith("https://") and admin.lower() != site.url.lower() and sign_in.rule_for(admin) == rule:
                return admin
    return None


def row_of(message: Any) -> Optional[dict[str, Any]]:
    """A log message as the page is given it (its time in ms, `elapsed` in ms)."""
    if not isinstance(message, dict):
        return None
    try:
        at = float(message.get("time"))
    except (TypeError, ValueError):
        return None
    try:
        elapsed: Optional[float] = float(message.get("elapsed"))
    except (TypeError, ValueError):
        elapsed = None
    text = audit.mask(str(message.get("message") or "")).strip()
    row = {"ms": round(at), "level": str(message.get("type") or "").upper(), "message": text[:MAX_TEXT] + ("…" if len(text) > MAX_TEXT else ""),
           "source": str(message.get("source") or ""), "machine": str(message.get("machine") or ""), "user": str(message.get("user") or ""),
           "code": str(message.get("code") or ""), "request": str(message.get("requestID") or ""),
           "method": str(message.get("methodName") or ""), "elapsed": None if elapsed is None else round(elapsed * 1000)}
    return {k: v for k, v in row.items() if v not in (None, "")}


def _read(client: EsriClient, base: str, start: int, end: int, level: str, most: int) -> Lines:
    out = Lines()
    seen: set[tuple] = set()
    newest = end
    while True:
        value = _asked(client, f"{base}/admin/logs/query", {
            "startTime": str(newest), "endTime": str(start), "level": level, "filterType": "json",
            "filter": json.dumps({"services": "*", "machines": "*"}), "pageSize": str(PAGE)})
        messages = value.get("logMessages")
        if not isinstance(messages, list):
            raise AdminError(0, "ログの形でない応答")
        fresh = 0
        for m in messages:
            row = row_of(m)
            if row is None or not start <= row["ms"] <= end:
                continue
            key = (row["ms"], row.get("machine"), row.get("request"), row.get("code"), row["message"])
            if key in seen:
                continue
            seen.add(key)
            fresh += 1
            out.rows.append(row)
        until = value.get("endTime")
        if len(out.rows) > most:
            out.cut = True
        if out.cut or not value.get("hasMore") or not fresh or not isinstance(until, (int, float)) or until > newest:
            break
        newest = int(until)
    out.rows.sort(key=lambda r: r["ms"])
    out.rows = out.rows[-most:]
    return out


def _why(error: Exception) -> str:
    """What the page says when a site gave no logs, and what an administrator can do."""
    code = getattr(error, "code", 0)
    said = str(error)
    detail = getattr(error, "detail", "")
    if isinstance(error, AdminError):
        said = f"{error.code} {error}".strip() if error.code else str(error)
        denied = error.code in (401, 403, 498, 499)
    else:
        said = f"{said}（{detail}）" if detail else said
        denied = code in ("E201", "E202", "E203")
    hint = ("サインインした利用者に、サーバーの管理者か公開者の権限が必要。または Web Adaptor の「管理用アクセス」がオフ" if denied
            else "Web Adaptor の「管理用アクセス」がオフの可能性" if code == "E104" or isinstance(error, AdminError) else "")
    return f"{audit.mask(said)}{f'。{hint}' if hint else ''}。サーバーのログのファイルを「ファイルを追加…」で読み込むことも可能"


def read(client: EsriClient, site: Site, start: int, end: int, level: str = "WARNING", most: int = MOST) -> Lines:
    """The log messages of a site between `start` and `end` (ms, the server's clock), the oldest first; never raises for a refusal."""
    level = level if level in LEVELS else "WARNING"
    try:
        return _read(client, site.url, start, end, level, most)
    except (AdminError, EsriError) as error:
        first = error
    admin = _admin_of_portal(client, site)
    if admin:
        try:
            return _read(client, admin, start, end, level, most)
        except (AdminError, EsriError):
            pass
    return Lines(problem=_why(first))
