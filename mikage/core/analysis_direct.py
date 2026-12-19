"""
統合データ分析のページが ArcGIS を直接読む (tsudo 2026-12-19: 「今ダッシュボードの通信、
ミカゲ経由じゃん、あれ画像カタログの検索とか回るとミカゲ側がちと重くなる」「最初のトークン取る
とこ以外、直接通信できないかな」「ArcGIS側は管理者なのでクロスオリジンも設定できる」).

The page (Tosei-sudo/mikage-analysis) used to read every layer through
MIKAGE (`mikage/esri`): MIKAGE read the answer in Python, kept it for offline
work and wrote it out again, in QGIS's own process. Now the page asks MIKAGE
only how to read a layer (`mikage/token`, core/analysis_server.py) and reads
it itself, from the browser, with the token MIKAGE gives:

* `iwa` (統合 Windows 認証): a portal token of the page's own, asked by MIKAGE
  with the Windows logon and bound to the page's origin (sign_in.PortalTokens.
  page_token); the page asks again a few minutes before it ends, or when a
  server refuses it.
* `none`, or a host `signIn` does not name and the person chose no
  authentication configuration for: read directly without a token.
* Through MIKAGE as before (with the reason, which the page shows): the
  settings file's `analysisDirect` false; a `saml` portal (its token stays in
  QGIS's OAuth2 configuration); a person's own authentication configuration
  (「設定…」); a layer whose dates MIKAGE converts (`timeZone`, `timeZones`);
  a server MIKAGE has found down (offline work answers from its copies).

The page falls back on MIKAGE by itself for a server it cannot reach (no CORS
for its origin, a network that only QGIS's proxy gets through).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Optional

from . import sign_in, time_zone
from .esri import EsriError

#: The settings file's `analysisDirect` false.
OFF = "設定ファイルの analysisDirect が false"
#: A layer whose dates MIKAGE converts.
ZONE = "日時の時間帯の直し（timeZone）は MIKAGE が担当"
#: A server MIKAGE has found down.
DOWN = "サーバーに接続不可（MIKAGE はオフライン作業中）"
#: A `saml` portal.
SAML = "SAML のサインインは MIKAGE が担当"
#: A person's own authentication configuration.
OWN = "「設定…」で選んだ認証設定は MIKAGE が使用"
#: A portal's own pages (asked with the Windows logon itself).
PORTAL = "ポータル自身のページは MIKAGE が Windows のサインインで取得"
#: `iwa` on a PC without Windows' sign-in.
NO_WINDOWS = "統合 Windows 認証はこの PC では使用不可"


def direct_on(config: Any) -> bool:
    """Whether a settings file's value lets the page read directly (`analysisDirect`, true unless false)."""
    return not (isinstance(config, dict) and config.get("analysisDirect") is False)


def layer_of(url: str) -> str:
    """The layer of a page's request (its information or its query): the URL without `/query`, its query and slashes."""
    url = re.split(r"[?#]", url.strip(), maxsplit=1)[0].rstrip("/")
    return url[: -len("/query")] if url.lower().endswith("/query") else url


def via(why: str) -> dict[str, Any]:
    """Read through MIKAGE, and why."""
    return {"direct": False, "why": why}


def direct(token: str = "", expires: float = 0) -> dict[str, Any]:
    """Read directly (with `token` when there is one: the ms it ends, 0 unknown)."""
    return {"direct": True, "token": token, "expires": expires}


def route_of(url: str, referer: str, renew: bool = False, *, on: bool = True, down: Callable[[str], bool] = lambda _url: False,
             authcfg: Callable[[str], Optional[str]] = lambda _url: None) -> dict[str, Any]:
    """
    How the page reads the layer of `url` (core/analysis_server.py checked it
    is one of the settings file's): {direct: true, token, expires} or
    {direct: false, why}. `referer`: the page's origin as the browser sends it
    (`http://127.0.0.1:<port>/`), which an `iwa` token is bound to; `renew`:
    the page's token was refused. `on`: `analysisDirect`; `down(url)`: whether
    MIKAGE has the server down; `authcfg(url)`: the person's own
    authentication configuration for it (「設定…」), None without.
    """
    if not on:
        return via(OFF)
    layer = layer_of(url)
    if time_zone.rule_for(layer) is not None:
        return via(ZONE)
    if down(layer):
        return via(DOWN)
    rule = sign_in.rule_for(layer)
    if rule is None:
        return via(OWN) if authcfg(layer) else direct()
    if rule.method == "none":
        return direct()
    if rule.method == "saml":
        return via(SAML)
    if sign_in.under_portal(rule, layer):
        return via(PORTAL)
    tokens = sign_in.tokens()
    if tokens is None:
        return via(NO_WINDOWS)
    try:
        token, ends = tokens.page_token(rule, referer, renew)
    except EsriError as error:
        return via(f"トークンの発行に失敗（{error}）")
    return direct(token, ends)
