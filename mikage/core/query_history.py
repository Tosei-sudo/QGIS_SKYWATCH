"""
クエリの履歴 (tsudo, 2026-12-24: 「統合データ分析、実行したクエリの履歴がほしい再呼び出ししたい」; the card: 「この設計で
作る（PCに保存）」): the SQL and SPARQL run on the 「SQL・SPARQL」 screen of the 統合データ分析 page (Tosei-sudo/mikage-analysis),
kept for the page to list and call back (core/analysis_server.py, `/mikage/history/…`).

* What is kept: the text, the values of its `:名前`, the tables' 読み込み条件, when it last ran, how long it took, how many
  rows came or why it failed, how many times it ran, whether it is 固定. Never a row of the result.
* Where: a small SQLite file of this PC's profile (`mikage/query_history.sqlite`), as 新着画像's saved conditions are. Not the
  browser (which keeps no business data of MIKAGE's: a query's text may name places and ids) and not the server.
* The same text run with the same values and conditions is one line (its last run, its count). The newest MAX_ITEMS are
  kept; what is 固定 stays until it is let go, and is not counted.

Plain Python: the page's requests come in threads of the server's (a connection per call).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Optional

#: How many are kept (those 固定 not counted). The page keeps as many when MIKAGE cannot (src/history/model.ts).
MAX_ITEMS = 300
#: How many may be 固定.
MAX_PINNED = 100
#: The longest query kept, its values and conditions included (a form drawn on the map goes into them as WKT). A longer
#: one is refused, never cut: called back, it must be the same query.
MAX_TEXT = 200_000
#: The longest reason of a failure kept.
MAX_REASON = 300
LANGUAGES = ("sql", "sparql")


class HistoryError(Exception):
    """A reason the page shows as it is."""


def _pairs(value: Any) -> dict[str, str]:
    """`:名前` → value (or table → condition), without the empty ones, by name."""
    if not isinstance(value, dict):
        return {}
    return {str(k): v for k, v in sorted(value.items(), key=lambda kv: str(kv[0])) if isinstance(v, str) and v != ""}


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def key_of(lang: str, text: str, values: dict[str, str], conditions: dict[str, str]) -> str:
    """The same for the same query: its text, values and conditions."""
    asked = json.dumps([lang, text, sorted(values.items()), sorted(conditions.items())], ensure_ascii=False)
    return hashlib.sha256(asked.encode("utf-8")).hexdigest()[:32]


class QueryHistory:
    """The history, in the SQLite file `path`."""

    def __init__(self, path: str, now: Callable[[], float] = time.time):
        self.path = path
        self._now = now
        self._lock = threading.Lock()

    def _do(self, work: Callable[[sqlite3.Connection], Any]) -> Any:
        with self._lock:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            db = sqlite3.connect(self.path, timeout=10)
            try:
                with db:
                    db.execute("CREATE TABLE IF NOT EXISTS queries (key TEXT PRIMARY KEY, lang TEXT NOT NULL, text TEXT NOT NULL, vals TEXT NOT NULL,"
                               " conditions TEXT NOT NULL, at REAL NOT NULL, seconds REAL NOT NULL, rows INTEGER, error TEXT NOT NULL,"
                               " times INTEGER NOT NULL, pinned INTEGER NOT NULL)")
                    return work(db)
            finally:
                db.close()

    def items(self) -> list[dict[str, Any]]:
        """Every query kept, the last run first."""
        rows = self._do(lambda db: db.execute(
            "SELECT key, lang, text, vals, conditions, at, seconds, rows, error, times, pinned FROM queries ORDER BY at DESC, rowid DESC").fetchall())
        return [{"key": key, "lang": lang, "text": text, "values": json.loads(vals), "conditions": json.loads(conditions), "at": at,
                 "seconds": seconds, "rows": count, "error": error, "times": times, "pinned": bool(pinned)}
                for key, lang, text, vals, conditions, at, seconds, count, error, times, pinned in rows]

    def add(self, run: Any) -> None:
        """
        A query run: {lang, text, values, conditions, at, seconds, rows, error}. `at` (ms): when it ran, for those the page
        kept while QGIS was closed; never later than now.
        """
        r = run if isinstance(run, dict) else {}
        lang, text = r.get("lang"), r.get("text")
        if lang not in LANGUAGES or not isinstance(text, str) or not text.strip():
            raise HistoryError("履歴に残す問いなし")
        text, values, conditions = text.strip(), _pairs(r.get("values")), _pairs(r.get("conditions"))
        if len(text) + sum(len(k) + len(v) for pairs in (values, conditions) for k, v in pairs.items()) > MAX_TEXT:
            raise HistoryError(f"問いの長さが上限超過（値を含めて {MAX_TEXT:,} 文字まで）")
        now = self._now() * 1000
        at = min(_number(r.get("at")) or now, now)
        rows = _number(r.get("rows"))
        error = r["error"].strip()[:MAX_REASON] if isinstance(r.get("error"), str) else ""
        kept = (key_of(lang, text, values, conditions), lang, text, json.dumps(values, ensure_ascii=False), json.dumps(conditions, ensure_ascii=False),
                at, _number(r.get("seconds")) or 0.0, None if rows is None or error else int(rows), error)

        def work(db: sqlite3.Connection) -> None:
            db.execute("INSERT INTO queries (key, lang, text, vals, conditions, at, seconds, rows, error, times, pinned) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0)"
                       " ON CONFLICT (key) DO UPDATE SET times = times + 1,"
                       # (One kept while QGIS was closed may come after a later run from another page.)
                       " seconds = CASE WHEN excluded.at >= at THEN excluded.seconds ELSE seconds END,"
                       " rows = CASE WHEN excluded.at >= at THEN excluded.rows ELSE rows END,"
                       " error = CASE WHEN excluded.at >= at THEN excluded.error ELSE error END,"
                       " at = MAX(at, excluded.at)", kept)
            db.execute("DELETE FROM queries WHERE pinned = 0 AND key NOT IN"
                       " (SELECT key FROM queries WHERE pinned = 0 ORDER BY at DESC, rowid DESC LIMIT ?)", (MAX_ITEMS,))

        self._do(work)

    def pin(self, key: Any, pinned: bool) -> None:
        """固定 (kept until let go), or not any more."""

        def work(db: sqlite3.Connection) -> None:
            if pinned and db.execute("SELECT COUNT(*) FROM queries WHERE pinned = 1").fetchone()[0] >= MAX_PINNED:
                raise HistoryError(f"固定は {MAX_PINNED} 件まで（使わないものの固定を解除）")
            if db.execute("UPDATE queries SET pinned = ? WHERE key = ?", (int(pinned), key if isinstance(key, str) else "")).rowcount == 0:
                raise HistoryError("この履歴はなし（別のページで削除）")

        self._do(work)

    def delete(self, key: Any) -> None:
        self._do(lambda db: db.execute("DELETE FROM queries WHERE key = ?", (key if isinstance(key, str) else "",)))

    def clear(self) -> None:
        """All but those 固定."""
        self._do(lambda db: db.execute("DELETE FROM queries WHERE pinned = 0"))

    def handle(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        """One request (`path` after `/mikage/history`): (status, JSON value). Each answers the history as it is then."""
        b = body if isinstance(body, dict) else {}
        routes: dict[tuple[str, str], Callable[[], None]] = {
            ("GET", "/list"): lambda: None,
            ("POST", "/add"): lambda: self.add(b),
            ("POST", "/pin"): lambda: self.pin(b.get("key"), b.get("pinned") is not False),
            ("POST", "/delete"): lambda: self.delete(b.get("key")),
            ("POST", "/clear"): self.clear,
        }
        work = routes.get((method, path))
        if work is None:
            return 404, {"error": {"code": 404, "message": "ない"}}
        try:
            work()
            return 200, {"items": self.items()}
        except HistoryError as error:
            return 400, {"error": {"code": 400, "message": str(error)}}


__all__ = ["HistoryError", "MAX_ITEMS", "MAX_PINNED", "MAX_TEXT", "QueryHistory", "key_of"]
