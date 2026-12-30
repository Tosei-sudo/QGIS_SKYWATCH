"""
ログ分析 (tsudo 2026-12-24: 「ログ確認するの大変だから、簡易ログ分析ツールを組み込めない？ついでにアークサーバーの
ログも時間的整合と引っ張る感じで」, 「ブラウザの画面で作る」): what the 統合データ分析 page's 「ログ分析」 tab reads through
MIKAGE — the 監査ログ (core/audit_read.py: this computer's, everyone's in the settings file's folder), ArcGIS Server's
logs (core/server_logs.py), the clocks between them (core/server_clock.py) and the エラーコード. The page puts the lines
in one time, matches the refused saves with the server's lines and groups them by cause (mikage-analysis src/logs).

* For the portal's 「開発者グループ」 (roles.DEVELOPERS_ONLY "logs.read"; 担当「管理者」 until 2026-12-27): everyone's operations are in them.
* 「MIKAGE のバージョン」 (tsudo 2026-12-24): who uses which version, by each one's last start in the 監査ログ.
* 「稼働状況」 (tsudo 2026-12-30): what the PC of scheduled_watch.py found at its last run (core/uptime), read from its shared folder.
  「知らせを止める」 is written through the 入力の窓口 (core/dash_inputs/uptime.py).
* Read only; nothing of it stays in the browser (as every 表示 part's answer).
* Times are this computer's; the server's lines keep the server's own (`offset` tells the difference).
"""
from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any, Iterable, Optional

from .. import audit, audit_read, errors, server_clock, server_logs
from ..uptime.api import BoardError, board
from .common import Ask, ViewError, number

LABEL = "ログ分析"
#: The longest period of one request (ms): the page asks a longer one in pieces.
LONGEST = 32 * 86_400_000
#: The longest period of 「MIKAGE のバージョン」 (ms): each person's last files are read, not all of the period's.
LONGEST_VERSIONS = 400 * 86_400_000
#: A server whose clock is not known yet is asked for this much more on both sides (ms).
MARGIN = 60_000


def _need(ask: Ask) -> None:
    ask.need("logs.read", "ログ分析")


def _settings(ask: Ask) -> Any:
    return ask.config().audit_log


def _here(ask: Ask) -> str:
    """The folder of this computer's day files ("" when MIKAGE runs without a log)."""
    log = audit.current()
    return log.folder if log is not None else _settings(ask).local_folder


def _shared(ask: Ask) -> str:
    return _settings(ask).folder


def _period(ask: Ask) -> tuple[int, int]:
    start, end = number(ask.arg("from")), number(ask.arg("to"))
    if start is None or end is None or not 0 < start <= end:
        raise ViewError("期間の指定が不正")
    if end - start > LONGEST:
        raise ViewError("期間が長すぎる（1 回に 32 日まで）")
    return int(start), int(end)


def _offset(url: str) -> Optional[dict[str, Any]]:
    o = server_clock.offset(url)
    return None if o is None else {"seconds": round(o.seconds, 2), "within": round(o.within, 2), "answers": o.answers}


def state(ask: Ask) -> dict[str, Any]:
    _need(ask)
    return {}


def _start(ask: Ask, body: Any) -> dict[str, Any]:
    """What the tab needs first: what is recorded and sent where, the servers, the エラーコード with their cause and remedy."""
    _need(ask)
    settings = _settings(ask)
    log = audit.current()
    return {"on": bool(settings.enabled), "here": bool(_here(ask)), "shared": _shared(ask), "sendMinutes": settings.send_minutes,
            "computer": log.computer() if log is not None else audit.computer_name(), "session": log.session if log is not None else "",
            "uptime": ask.config().uptime is not None,
            "sites": [{"url": s.url, "name": s.name} for s in server_logs.sites_of(ask.config())],
            "codes": [{"code": c.code, "text": c.text, "cause": c.cause, "remedy": c.remedy, "admin": c.admin} for c in errors.CODES.values()]}


def _folders(ask: Ask, where: str, days: Iterable[str]) -> tuple[list[str], list[str]]:
    """The folders of `where` (here・shared) for these days, and what to say when there are none."""
    if where != "shared":
        folder = _here(ask)
        return [folder] if folder else [], []
    pattern = _shared(ask)
    if not pattern:
        raise ViewError("設定ファイルに監査ログの送信先フォルダなし（auditLog.folder）")
    folders = audit_read.folders_of(pattern, days)
    return folders, [] if folders else [f"{pattern}: フォルダなし（共有フォルダへの接続と、この PC の利用者の読み取りの権限を確認）"]


def _audit(ask: Ask, body: Any) -> dict[str, Any]:
    """The 監査ログ's lines: `where` here・shared, `from`・`to` (ms), `all` 1 with what went well."""
    _need(ask)
    start, end = _period(ask)
    listings = ask.kept.setdefault("logs.listings", audit_read.Listings())
    folders, problems = _folders(ask, ask.arg("where"), audit_read.days_of(start, end))
    found = audit_read.read(folders, start, end, failures=ask.arg("all") != "1", listings=listings)
    return {"rows": found.rows, "clocks": found.clocks, "files": found.files, "cut": found.cut, "problems": problems + found.problems}


def _versions(ask: Ask, body: Any) -> dict[str, Any]:
    """Who uses which MIKAGE since `from` (ms): `here`・`shared` 1 for the logs to read (both: one row for each person and computer)."""
    _need(ask)
    since, now = number(ask.arg("from")), round(time.time() * 1000)
    if since is None or not 0 < since <= now:
        raise ViewError("期間の指定が不正")
    if now - since > LONGEST_VERSIONS:
        raise ViewError("期間が長すぎる（400 日まで）")
    listings = ask.kept.setdefault("logs.listings", audit_read.Listings())
    days = audit_read.days_of(int(since) - audit_read.OPEN_DAYS * 86_400_000, now)
    folders, problems = [], []
    for where in ("here", "shared"):
        if ask.arg(where) == "1":
            more, said = _folders(ask, where, days)
            folders += more
            problems += said
    found = audit_read.versions(folders, int(since), listings, now)
    return {"rows": [asdict(u) for u in found.rows], "files": found.files, "problems": problems + found.problems}


def _server(ask: Ask, body: Any) -> dict[str, Any]:
    """An ArcGIS Server's log messages: `site` (its url, of state's `sites`), `from`・`to` (ms, this computer's clock), `level`."""
    _need(ask)
    start, end = _period(ask)
    wanted = ask.arg("site").rstrip("/").lower()
    site = next((s for s in server_logs.sites_of(ask.config()) if s.url.lower() == wanted), None)
    if site is None:
        raise ViewError("設定ファイルにないサーバー")
    clock = server_clock.offset(site.url)
    ahead, margin = (round(clock.seconds * 1000), 1000) if clock is not None else (0, MARGIN)
    lines = server_logs.read(ask.client(), site, start + ahead - margin, end + ahead + margin, ask.arg("level").upper() or "WARNING")
    return {"rows": lines.rows, "cut": lines.cut, "problem": lines.problem, "offset": _offset(site.url)}


def _uptime(ask: Ask, body: Any) -> dict[str, Any]:
    """「稼働状況」: the states and 出来事 of the last run (core/uptime/board.py)."""
    _need(ask)
    settings = ask.config().uptime
    if settings is None:
        raise ViewError("設定ファイルに稼働の確認の設定なし（uptime）")
    try:
        return board(settings, ask.now)
    except BoardError as error:
        raise ViewError(str(error)) from None


ROUTES = {
    ("GET", "/start"): _start,
    ("GET", "/audit"): _audit,
    ("GET", "/versions"): _versions,
    ("GET", "/server"): _server,
    ("GET", "/uptime"): _uptime,
}

__all__ = ["LABEL", "ROUTES", "state"]
