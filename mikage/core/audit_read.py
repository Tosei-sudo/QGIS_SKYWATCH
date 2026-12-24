"""
Reading the 監査ログ back (core/audit.py writes it) for ログ分析 (tsudo 2026-12-24): this computer's day files, and
everyone's in the settings file's `auditLog.folder`, the lines of a period only.

* The folder's placeholders ({user} {computer} {yyyy} {mm} {dd}) are looked for as they may have been filled in, its
  dates only near the period; a file's name says the day of its lines, so files of other days are never opened.
* Two hundred people sending every ten minutes make ten thousand small files a day: they are read several at a time,
  and a line is taken apart only when its time and (`failures`) its result are wanted.
* Nothing is written, moved or deleted. A line that was sent and is here too is given once (its session and number).

「MIKAGE のバージョン」 of the same tab (tsudo 2026-12-24 「ログ分析ツールから見れるようにできる？」: who uses which version now) needs
each person's last start only (`versions`): their files are read from the newest back until it, not a month of everyone's.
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
#: `versions`: a start is looked for this many days before the period (a QGIS left open), and at most this many files of one
#: person back when only a tool's runs (定期照合…) are in them.
OPEN_DAYS = 31
MOST_BACK = 500

_LOCAL = re.compile(r"^audit-(\d{8})\.(?:jsonl|csv)$", re.IGNORECASE)
_SENT = re.compile(rf"^{re.escape(audit.PREFIX)}_.+_(\d{{8}})_\d{{8}}-\d{{6}}(?:_\d+)?\.(?:jsonl|csv)$", re.IGNORECASE)
#: Who sent a file (its computer and user, as the name has them), the day of its lines, when it was sent.
_WHO = re.compile(rf"^({re.escape(audit.PREFIX)}_.+)_(\d{{8}})_(\d{{8}}-\d{{6}})(?:_(\d+))?\.(?:jsonl|csv)$", re.IGNORECASE)
_SESSION = re.compile(r'"session":\s*"([^"]*)"')
#: A line telling a start (JSON Lines, CSV).
_START = ('"action":"start"', ",session,start,")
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


# ---------------------------------------------------------------- the versions in use

@dataclass
class Use:
    """MIKAGE as one person last started it on one computer (`tool`: a job run without QGIS, 定期照合…)."""
    user: str
    computer: str
    tool: str = ""
    #: Of the last start; "" when its line was not found (sent before the files there are).
    version: str = ""
    qgis: str = ""
    started: Optional[int] = None
    #: The last line (ms).
    last: int = 0


@dataclass
class Uses:
    rows: list[Use] = field(default_factory=list)
    files: int = 0
    problems: list[str] = field(default_factory=list)


def _session_in(line: str) -> str:
    """A line's session, without taking the line apart when it is JSON."""
    if line.startswith(("{", "\ufeff{")):
        m = _SESSION.search(line)
        return m.group(1) if m else ""
    rec = audit.parse_line(line)
    return str(rec.get("session") or "") if rec else ""


def _told(line: str) -> Optional[dict[str, Any]]:
    """A line taken apart, `ms` its time and `detail` a dict (None: not a line of the log)."""
    rec = audit.parse_line(line)
    at = ms_of(rec.get("time")) if rec and not rec.get("_bad") else None
    if rec is None or at is None:
        return None
    detail = rec.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail) if detail else {}
        except ValueError:
            detail = {}
    return {**rec, "ms": at, "detail": detail if isinstance(detail, dict) else {}}


def _uses_of(paths: list[str], since: int) -> tuple[list[Use], int, list[str]]:
    """What one person's files (the newest first) say: read back until the plugin's last start."""
    last: dict[str, dict[str, Any]] = {}
    starts: dict[str, dict[str, Any]] = {}
    files, problems = 0, []
    for path in paths:
        try:
            with open(path, "rb") as f:
                lines = text_of(f.read()).splitlines()
        except OSError as error:
            problems.append(f"{path}: {error.strerror or error}")
            continue
        files += 1
        for line in reversed(lines):
            session = _session_in(line)
            start = session not in starts and any(w in line for w in _START)
            if not session or session in last and not start:
                continue
            rec = _told(line)
            if rec is None:
                continue
            last.setdefault(session, rec)
            if start and rec.get("kind") == "session" and rec.get("action") == "start":
                starts[session] = rec
        if any(not r["detail"].get("tool") for r in starts.values()):
            break
        if last and max(r["ms"] for r in last.values()) < since:
            break
        if files >= MOST_BACK and all(s in starts for s in last):
            break
    out: dict[tuple, Use] = {}
    for session, rec in last.items():
        start = starts.get(session)
        detail = start["detail"] if start else {}
        user, computer, tool = str(rec.get("user") or ""), str(rec.get("computer") or ""), str(detail.get("tool") or "")
        use = out.setdefault((user.lower(), computer.lower(), tool), Use(user, computer, tool))
        use.last = max(use.last, rec["ms"])
        if start and (use.started is None or start["ms"] > use.started):
            use.started, use.version, use.qgis = start["ms"], str(detail.get("plugin") or ""), str(detail.get("qgis") or "")
    return [u for u in out.values() if u.last >= since], files, problems


def versions(folders: Iterable[str], since: int, listings: Optional[Listings] = None, now: Optional[int] = None) -> Uses:
    """Who used MIKAGE since `since` (ms), on which computer and of which version, by the logs in `folders`; the last used first."""
    listings = listings or Listings()
    found = Uses()
    days = days_of(since, now if now is not None else round(time.time() * 1000))
    first, oldest = min(days), min(days_of(since - OPEN_DAYS * 86_400_000, since))
    people: dict[str, list[tuple[tuple, str]]] = {}
    for folder in dict.fromkeys(folders):
        try:
            names = listings.names(folder)
        except OSError as error:
            found.problems.append(f"{folder}: {error.strerror or error}")
            continue
        for name, _size in names:
            day = day_in(name)
            if day < oldest:
                continue
            m = _WHO.match(name)
            who, order = (m.group(1).lower(), (day, m.group(3), int(m.group(4) or 0))) if m else (folder, (day, "", 0))
            people.setdefault(who, []).append((order, os.path.join(folder, name)))
    wanted = []
    for listed in people.values():
        listed.sort(reverse=True)
        if listed[0][0][0] >= first:
            wanted.append([path for _order, path in listed])
    merged: dict[tuple, Use] = {}
    if wanted:
        with ThreadPoolExecutor(min(READERS, len(wanted)), thread_name_prefix="MIKAGE log reader") as pool:
            for uses, files, problems in pool.map(lambda paths: _uses_of(paths, since), wanted):
                found.files += files
                found.problems.extend(problems)
                for use in uses:
                    key = (use.user.lower(), use.computer.lower(), use.tool)
                    kept = merged.setdefault(key, use)
                    if kept is use:
                        continue
                    # This computer's own files and those it sent: the later start, the later line.
                    newer, older = (use, kept) if (use.started or 0) > (kept.started or 0) else (kept, use)
                    newer.last = max(newer.last, older.last)
                    merged[key] = newer
    found.rows = sorted(merged.values(), key=lambda u: (-u.last, u.user, u.computer, u.tool))
    found.problems = found.problems[:20]
    return found
