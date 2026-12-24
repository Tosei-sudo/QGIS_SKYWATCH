"""
Reading the 監査ログ back (core/audit.py writes it) for ログ分析 (tsudo 2026-12-24): this computer's day files, and
everyone's in the settings file's `auditLog.folder`, the lines of a period only.

* The folder's placeholders ({user} {computer} {yyyy} {mm} {dd}) are looked for as they may have been filled in, its
  dates only near the period; a file's name says the day of its lines, so files of other days are never opened.
* Two hundred people sending every ten minutes make ten thousand small files a day: they are read several at a time,
  and a line is taken apart only when its time and (`failures`) its result are wanted.
* Nothing is written, moved or deleted. A line that was sent and is here too is given once (its session and number).
"""
from __future__ import annotations

import csv
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Optional

from . import audit

#: The most lines given, and the most files and bytes read, at once.
MOST = 20_000
MOST_FILES = 30_000
MOST_BYTES = 400_000_000
#: Files read at a time (a shared folder answers each slowly, and many at once).
READERS = 16
#: A folder's file names are taken from the last listing for this long (s).
LISTED_FOR = 60.0

_LOCAL = re.compile(r"^audit-(\d{8})\.(?:jsonl|csv)$", re.IGNORECASE)
_SENT = re.compile(rf"^{re.escape(audit.PREFIX)}_.+_(\d{{8}})_\d{{8}}-\d{{6}}(?:_\d+)?\.(?:jsonl|csv)$", re.IGNORECASE)
_TIME = re.compile(r'^\ufeff?(?:\{"time":")?(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:[+-]\d\d:?\d\d|Z)?)')
#: A line telling the servers' clocks (JSON Lines, CSV).
_CLOCK = ('"action":"clock"', ",session,clock,")
#: The lines `failures` leaves out: those that went well.
_WELL = ('"result":"ok"', '"result":"cached"', '"result":"default"')
WELL = frozenset(("ok", "cached", "default", ""))


@dataclass
class Found:
    """The lines read (dicts of audit.COLUMNS without `prev`, `time` in ms as `ms`), the oldest first."""
    rows: list[dict[str, Any]] = field(default_factory=list)
    #: The servers' clocks as sessions recorded them (ui/audit_status.record_clocks), those of the days read (a morning's
    #: too, when an afternoon is asked).
    clocks: list[dict[str, Any]] = field(default_factory=list)
    files: int = 0
    #: More lines (or files) than given: the newest were kept.
    cut: bool = False
    #: Files that could not be read, and why (the first few).
    problems: list[str] = field(default_factory=list)


def ms_of(text: Any) -> Optional[int]:
    """A line's time in ms (without a zone: this computer's)."""
    try:
        return round(datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        return None


def days_of(start: int, end: int) -> set[str]:
    """The days (YYYYMMDD) a file with lines of the period may be named by: another computer's day may be the one next to ours."""
    first = datetime.fromtimestamp(start / 1000).date() - timedelta(days=1)
    last = datetime.fromtimestamp(end / 1000).date() + timedelta(days=1)
    return {(first + timedelta(days=i)).strftime("%Y%m%d") for i in range((last - first).days + 1)}


def folders_of(pattern: str, days: Iterable[str]) -> list[str]:
    """
    The folders there are for `auditLog.folder`: {user} and {computer} any name, {yyyy} {mm} {dd} a day of `days` or the
    days after (a day's last lines are sent the next time, maybe in a new month's folder).
    """
    if not pattern:
        return []
    later = {(datetime.strptime(d, "%Y%m%d") + timedelta(days=i)).strftime("%Y%m%d") for d in days for i in range(0, 8)}
    out: dict[str, None] = {}
    for day in sorted(later):
        filled = pattern.replace("{yyyy}", day[:4]).replace("{mm}", day[4:6]).replace("{dd}", day[6:])
        out[filled] = None
    found: dict[str, None] = {}
    for filled in out:
        for folder in _named(filled):
            found[folder] = None
    return list(found)


def _named(pattern: str) -> list[str]:
    """The folders of a pattern whose {user} and {computer} are any name (one level of the path at a time)."""
    m = re.search(r"\{(?:user|computer)\}", pattern)
    if m is None:
        return [pattern] if os.path.isdir(pattern) else []
    head = max(pattern.rfind("/", 0, m.start()), pattern.rfind("\\", 0, m.start()))
    after = re.search(r"[\\/]", pattern[m.end():])
    stop = m.end() + after.start() if after else len(pattern)
    parent, name, rest = pattern[:head + 1] or ".", pattern[head + 1:stop], pattern[stop:]
    wanted = re.compile("".join(".+" if p in ("{user}", "{computer}") else re.escape(p)
                                for p in re.split(r"(\{(?:user|computer)\})", name)) + "$", re.IGNORECASE)
    try:
        names = sorted(e.name for e in os.scandir(parent) if e.is_dir() and wanted.match(e.name))
    except OSError:
        return []
    return [f for n in names for f in _named(os.path.join(parent, n) + rest)]


class Listings:
    """The file names of folders, kept for a moment (a long period is asked a day at a time)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self.clock = clock
        self._kept: dict[str, tuple[float, list[tuple[str, int]]]] = {}

    def names(self, folder: str) -> list[tuple[str, int]]:
        """(name, size) of a folder's logs; raises OSError when it cannot be read."""
        kept = self._kept.get(folder)
        if kept is not None and self.clock() - kept[0] < LISTED_FOR:
            return kept[1]
        out = []
        with os.scandir(folder) as entries:
            for e in entries:
                if _LOCAL.match(e.name) or _SENT.match(e.name):
                    try:
                        out.append((e.name, e.stat().st_size))
                    except OSError:
                        continue
        self._kept[folder] = (self.clock(), out)
        return out


def day_in(name: str) -> str:
    """The day a log's name says its lines are of ("" for another file)."""
    m = _LOCAL.match(name) or _SENT.match(name)
    return m.group(1) if m else ""


def text_of(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp932", errors="replace")


def is_clock(rec: dict[str, Any]) -> bool:
    return rec.get("kind") == "session" and rec.get("action") == "clock"


def rows_of(text: str, start: int, end: int, failures: bool) -> list[dict[str, Any]]:
    """The lines of a log's text in the period (ms), `failures`: only what failed; and the servers' clocks, whenever recorded."""
    out = []
    for line in text.split("\n"):
        clock = any(w in line for w in _CLOCK)
        m = _TIME.match(line)
        at = ms_of(m.group(1)) if m else None
        if at is None or not clock and not start <= at <= end:
            continue
        if failures and not clock and line.startswith("{") and any(w in line for w in _WELL):
            continue
        rec = audit.parse_line(line)
        if rec is None or rec.get("_bad"):
            continue
        clock = is_clock(rec)
        if not clock and (not start <= at <= end or failures and rec.get("result", "") in WELL):
            continue
        detail = rec.get("detail")
        if isinstance(detail, str):  # a CSV line's
            try:
                rec["detail"] = json.loads(detail) if detail else {}
            except ValueError:
                rec["detail"] = {"text": detail}
        rec.pop("prev", None)
        rec["ms"] = at
        out.append(rec)
    return out


def read(folders: Iterable[str], start: int, end: int, failures: bool = True, listings: Optional[Listings] = None,
         most: int = MOST) -> Found:
    """The lines of the logs in `folders` between `start` and `end` (ms, this computer's clock)."""
    listings = listings or Listings()
    days = days_of(start, end)
    found = Found()
    files: list[tuple[str, str, int]] = []
    for folder in dict.fromkeys(folders):
        try:
            files.extend((day_in(n), os.path.join(folder, n), size) for n, size in listings.names(folder) if day_in(n) in days)
        except OSError as error:
            found.problems.append(f"{folder}: {error.strerror or error}")
    # The newest first, should there be too many to read.
    files.sort(key=lambda f: (f[0], os.path.basename(f[1])), reverse=True)
    total, taken = 0, []
    for _day, path, size in files:
        if len(taken) >= MOST_FILES or taken and total + size > MOST_BYTES:
            found.cut = True
            break
        taken.append(path)
        total += size

    def one(path: str) -> Any:
        try:
            with open(path, "rb") as f:
                return rows_of(text_of(f.read()), start, end, failures)
        except (OSError, csv.Error) as error:
            return f"{path}: {getattr(error, 'strerror', None) or error}"

    seen: set[tuple[str, Any]] = set()
    if taken:
        with ThreadPoolExecutor(min(READERS, len(taken)), thread_name_prefix="MIKAGE log reader") as pool:
            for result in pool.map(one, taken):
                if isinstance(result, str):
                    found.problems.append(result)
                    continue
                found.files += 1
                for rec in result:
                    key = (str(rec.get("session") or ""), rec.get("seq"))
                    if key[0] and key in seen:
                        continue
                    seen.add(key)
                    (found.clocks if is_clock(rec) else found.rows).append(rec)
    found.rows.sort(key=lambda r: (r["ms"], str(r.get("session") or ""), r.get("seq") or 0))
    if len(found.rows) > most:
        found.rows, found.cut = found.rows[-most:], True
    found.problems = found.problems[:20]
    return found
