"""
ログ分析 (tsudo 2026-12-24: 「ログ確認するの大変だから、簡易ログ分析ツールを組み込めない？ついでにアークサーバーの
ログも時間的整合と引っ張る感じで」, 「ブラウザの画面で作る」): what the 統合データ分析 page's 「ログ分析」 tab reads through
MIKAGE — the 監査ログ (core/audit_read.py: this computer's, everyone's in the settings file's folder), ArcGIS Server's
logs (core/server_logs.py), the clocks between them (core/server_clock.py) and the エラーコード. The page puts the lines
in one time, matches the refused saves with the server's lines and groups them by cause (mikage-analysis src/logs).

* For administrators (担当「管理者」: roles.FEATURES "logs.read"): everyone's operations are in them.
* Read only; nothing of it stays in the browser (as every 表示 part's answer).
* Times are this computer's; the server's lines keep the server's own (`offset` tells the difference).
"""
from __future__ import annotations

from typing import Any, Optional

from .. import audit, audit_read, errors, server_clock, server_logs
from .common import Ask, ViewError, number

LABEL = "ログ分析"
#: The longest period of one request (ms): the page asks a longer one in pieces.
LONGEST = 32 * 86_400_000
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
            "sites": [{"url": s.url, "name": s.name} for s in server_logs.sites_of(ask.config())],
            "codes": [{"code": c.code, "text": c.text, "cause": c.cause, "remedy": c.remedy, "admin": c.admin} for c in errors.CODES.values()]}


def _audit(ask: Ask, body: Any) -> dict[str, Any]:
    """The 監査ログ's lines: `where` here・shared, `from`・`to` (ms), `all` 1 with what went well."""
    _need(ask)
    start, end = _period(ask)
    listings = ask.kept.setdefault("logs.listings", audit_read.Listings())
    if ask.arg("where") == "shared":
        pattern = _shared(ask)
        if not pattern:
            raise ViewError("設定ファイルに監査ログの送信先フォルダなし（auditLog.folder）")
        folders = audit_read.folders_of(pattern, audit_read.days_of(start, end))
        problems = [] if folders else [f"{pattern}: フォルダなし（共有フォルダへの接続と、この PC の利用者の読み取りの権限を確認）"]
    else:
        folder = _here(ask)
        folders, problems = [folder] if folder else [], []
    found = audit_read.read(folders, start, end, failures=ask.arg("all") != "1", listings=listings)
    return {"rows": found.rows, "clocks": found.clocks, "files": found.files, "cut": found.cut, "problems": problems + found.problems}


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


ROUTES = {
    ("GET", "/start"): _start,
    ("GET", "/audit"): _audit,
    ("GET", "/server"): _server,
}

__all__ = ["LABEL", "ROUTES", "state"]
