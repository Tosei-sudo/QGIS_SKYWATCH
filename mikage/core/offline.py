"""
一時的なオフライン作業 (tsudo, 2026-11-08): when a server (an Esri feature
service) cannot be reached, work goes on with what was last read from it,
and what is changed meanwhile waits on this computer to be sent once it
answers again.

Two parts, both in one SQLite file of its own (never the local GeoPackage of
「ローカル」 records: work kept here belongs to its server's store and is only
waiting, so it is allowed even with `localObservations: false`):

- 控え (the response cache): every read answered by a server (layer
  information and queries) is kept, keyed by its URL and form without the
  token. While that server is down the same read is answered from here, so
  the classification, the records, the ledger, place names, … still show.
- 送信待ち (the outbox): a change made while the server is down —
  observation records, checked areas, imaging requests — is kept per store
  and item (the latest version of each item, with what it was on the server
  before the first change, so sending it later does not save over someone
  else's change). The stores read it back over what the server (or the
  cache) holds, so the work shows as done; the screens mark it as 送信待ち.
  The observation records whose save failed while online (the network, the
  sign-in, someone else's change: kind "draft", core/obs/drafts.py) wait in
  the same outbox (2026-11-09: 「未保存の記録」 and 送信待ち were one job
  kept twice), not read back over the store: they are listed with why, sent
  again, opened in the form, or thrown away (ui/outbox_dialog.py).

A server is marked down when a request to it fails without an answer
(UnreachableError: no connection, a timeout, a 5xx). Its requests then go
straight to the cache (no waiting for each to time out) until a probe
(`probe`) gets an answer. Upload or discard is then the person's choice.
A read that only timed out or met a 5xx (BusyError: the server may just be
busy) is answered from the cache, but the server is marked down only when
another does within STRIKE_MS (2026-11-19, 200 people: one slow answer at
the start of the day put everyone offline, and everyone read everything
again when it came back, which slowed it again).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlsplit

from . import audit, errors
from .esri import BusyError, Transport, UnreachableError
from .setting import setting

#: Reads that only timed out or met a 5xx (BusyError) within STRIKE_MS before a server is marked down.
DOWN_AFTER = 2
STRIKE_MS = 120_000
#: A request waiting this long (ms) shows the server as slow (「応答が遅い」, not offline: tsudo 2026-11-28), and an
#: answer that took as long keeps showing it for SLOW_KEEP_MS unless a quick answer comes from that server first.
SLOW_MS = 5_000
SLOW_KEEP_MS = 60_000

#: The kinds of work kept, in the order they are counted and sent, with their names on screen.
KINDS: dict[str, str] = {
    "observation": "観測記録",
    "area": "不可範囲・誤検出",
    "request": "撮像依頼",
    #: Observation records whose save did not go through (core/obs/drafts.py): not read back over the store.
    "draft": "保存できなかった観測記録",
}
#: The op of a draft that needs the person (someone else changed the record, or it is gone): not sent unless chosen.
CHECK = "check"
#: Requests that change data: never answered from the cache.
_EDITS = re.compile(r"/(applyEdits|addFeatures|updateFeatures|deleteFeatures|calculate|append)/?$", re.IGNORECASE)
#: Reads kept in the cache: layer / service information and queries.
_READS = re.compile(r"(/(FeatureServer|MapServer)(/\d+)?|/query|/queryRelatedRecords)/?$", re.IGNORECASE)
#: The service (and its layer) a request is for: `…/FeatureServer/0` of `…/FeatureServer/0/query`.
_SERVICE = re.compile(r"^.*?/(?:Feature|Map|Image|GP|Geocode)Server(?:/\d+)?(?=/|$)", re.IGNORECASE)
#: Form values left out of the cache key (they change between sessions but not the answer).
_NOT_KEYED = {"token"}


def now_ms() -> int:
    return int(time.time() * 1000)


def host_of(url: str) -> str:
    """The server of a URL (scheme and host, lower case)."""
    parts = urlsplit(url)
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}" if parts.netloc else url.split("?", 1)[0].lower()


def is_edit(url: str) -> bool:
    return bool(_EDITS.search(url.split("?", 1)[0]))


def is_cached_read(url: str) -> bool:
    path = url.split("?", 1)[0]
    return not is_edit(path) and bool(_READS.search(path))


def probe_url(url: str) -> str:
    """
    What a server down is asked to see whether it answers again: the
    information of the layer (or service) the failed request was for, not
    that request's own operation. Asked without its form, a query is one
    without criteria (the server refuses it, and its log fills with
    「クエリ条件のない操作は許可されていません」 every probeSeconds: read there
    as the reason of the outage, 2026-12-25) and applyEdits or
    deleteFeatures an edit nobody made.
    """
    path = url.split("?", 1)[0].rstrip("/")
    m = _SERVICE.match(path)
    return m.group(0) if m else path


def cache_key(url: str, form: dict) -> str:
    kept = sorted((str(k), str(v)) for k, v in form.items() if k not in _NOT_KEYED)
    text = json.dumps([url.split("?", 1)[0].rstrip("/"), kept], ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _plain(value: Any) -> Any:
    """JSON-safe (NaN and infinities as null)."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


@dataclass
class Pending:
    """One item waiting to be sent."""
    kind: str
    store: str
    item_id: str
    #: 'save' (added or changed) or 'remove'.
    op: str
    data: dict
    #: Its 更新日時 on the server before the first change made offline (None: new, or not tracked).
    base: Optional[float] = None
    #: Whether it was on the server before (False: made offline).
    known: bool = False
    #: When it was last changed here (ms).
    at: int = 0
    #: What it is, on screen (a name).
    title: str = ""
    #: Why the last try to send it failed ('' none yet).
    note: str = ""
    seq: int = 0


@dataclass
class UploadReport:
    """What became of sending the waiting work."""
    sent: dict = field(default_factory=dict)
    #: Observation records not sent because someone else changed them meanwhile (left waiting, to be looked at).
    drafts: int = 0
    #: Left waiting, with why.
    kept: list = field(default_factory=list)
    #: Sent, but with something not saved that does not wait (the records' 可動部), with why.
    notes: list = field(default_factory=list)

    def add(self, kind: str, n: int = 1) -> None:
        if n:
            self.sent[kind] = self.sent.get(kind, 0) + n

    def text(self) -> str:
        parts = [f"{KINDS.get(k, k)} {n} 件" for k, n in self.sent.items() if n]
        out = ("送信: " + "・".join(parts)) if parts else "送信したものなし"
        if self.drafts:
            out += (f"。他の人が先に変更した観測記録 {self.drafts} 件は未送信のまま送信待ちに保管"
                    "（一覧の「フォームで開く」で確認してから送信）")
        if self.kept:
            out += f"。未送信で残したもの {len(self.kept)} 件（{self.kept[0]}{' 他' if len(self.kept) > 1 else ''}）"
        if self.notes:
            out += f"。{self.notes[0]}"
        return out


class OfflineWork:
    """The cache, the outbox and which servers are down; shared by the plugin's parts (thread safe)."""

    def __init__(self, path: str, cache_mb: float = 500, enabled: bool = True,
                 clock: Callable[[], int] = now_ms):
        self.path = path
        self.enabled = enabled
        self.cache_bytes = int(max(cache_mb, 0) * 1024 * 1024)
        self.clock = clock
        #: The servers' state and the outbox (quick: the screens ask on the main thread).
        self.lock = threading.RLock()
        #: The cache's reads and writes (on a connection of their own): a large answer being written (or the cache
        #: being trimmed) never holds up the screens asking whether a server is down or what waits to be sent.
        self._cache_lock = threading.Lock()
        self._cache_db: Optional[sqlite3.Connection] = None
        #: Servers down: host → (since when, the URL that failed, why, the same with its detail for the log).
        self.down_hosts: dict[str, tuple[int, str, str, str]] = {}
        #: Servers MIKAGE itself stopped (練習モード's own, set_stopped): never 「オフライン」.
        self._stopped: set[str] = set()
        #: Worked offline by choice (every server treated as down until switched back).
        self.forced = False
        #: Called (from any thread) when a server goes down or comes back, or the outbox changes.
        self.listeners: list[Callable[[], None]] = []
        self._db: Optional[sqlite3.Connection] = None
        #: Its file let go (release) until use_file: what is asked meanwhile is answered from memory.
        self._released = False
        self._puts = 0
        #: Reads that met a BusyError lately: host → their times (ms).
        self._strikes: dict[str, list[int]] = {}
        #: This session (records being sent are kept under it: those of an earlier one are left over, sending_left()).
        self.session = f"{os.getpid()}-{time.time_ns()}"
        #: Requests on their way: their number → (host, when sent, time.monotonic()).
        self._asking: dict[int, tuple[str, float]] = {}
        self._asked = 0
        #: Answers that took SLOW_MS or more: host → (when answered, time.monotonic(); how long, s).
        self._slow: dict[str, tuple[float, float]] = {}
        self._slow_lock = threading.Lock()
        #: The work of the files used before (`of`): path → it.
        self._others: dict[str, "OfflineWork"] = {}

    # ---- the file -------------------------------------------------------

    def db(self) -> sqlite3.Connection:
        with self.lock:
            if self._db is None:
                if self._released:
                    # Its file let go (release): asked meanwhile (the status bar counting what waits…), answered from
                    # memory, empty; the file is not opened again before use_file.
                    target = ":memory:"
                else:
                    target = self.path
                    folder = os.path.dirname(self.path)
                    if folder:
                        os.makedirs(folder, exist_ok=True)
                db = sqlite3.connect(target, check_same_thread=False, timeout=30)
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE IF NOT EXISTS responses (key TEXT PRIMARY KEY, host TEXT, url TEXT, body BLOB,"
                           " at INTEGER, size INTEGER)")
                db.execute("CREATE INDEX IF NOT EXISTS responses_at ON responses(at)")
                db.execute("CREATE TABLE IF NOT EXISTS outbox (seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, store TEXT,"
                           " item_id TEXT, op TEXT, data TEXT, base REAL, known INTEGER, at INTEGER, title TEXT, note TEXT,"
                           " UNIQUE(kind, store, item_id))")
                # Records being sent (core/obs/drafts.py hold): kept until the server took them, so that a QGIS
                # closed or gone meanwhile leaves them as drafts (2026-11-28, sent behind the screen).
                db.execute("CREATE TABLE IF NOT EXISTS sending (store TEXT, item_id TEXT, data TEXT, session TEXT, at INTEGER,"
                           " PRIMARY KEY(store, item_id))")
                db.commit()
                self._db = db
            return self._db

    def cache_db(self) -> sqlite3.Connection:
        """
        The connection for the cache (use with _cache_lock held). The file is
        in WAL mode, so the outbox's connection reads it meanwhile without
        waiting. A cache write is not forced to the disk at each commit
        (synchronous NORMAL: only the last answers kept could be lost if the
        PC lost power; the outbox's own connection still forces each change).
        """
        if self._cache_db is None:
            if self._released:
                return self.db()  # (the one in memory: a second connection to it would be another database)
            self.db()  # the file and its tables
            db = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
            db.execute("PRAGMA synchronous=NORMAL")
            self._cache_db = db
        return self._cache_db

    def _close_held(self) -> None:
        """Both connections closed (call with _cache_lock, then lock, held: the order cache_db takes them in)."""
        if self._cache_db is not None and self._cache_db is not self._db:
            self._cache_db.close()
        self._cache_db = None
        if self._db is not None:
            self._db.close()
            self._db = None

    def of(self, path: str) -> "OfflineWork":
        """
        The work whose file is `path`: this one, or that of a file used before (練習モード begun or ended meanwhile), for what
        was under way then. Its request ends after the switch: the practice's server stopped under it is no 「オフライン」 of
        the production, and a record of the practice not saved waits in the practice's file, never in the production's
        (sent to it at the next 「送信」) nor the other way round.
        """
        with self.lock:
            if path == self.path:
                return self
            other = self._others.get(path)
            if other is None:
                other = self._others[path] = OfflineWork(path, enabled=self.enabled, clock=self.clock)
                other.cache_bytes, other.session = self.cache_bytes, self.session
            return other

    def close_others(self) -> None:
        """The files used before let go (the practice's about to be made again)."""
        with self.lock:
            others, self._others = list(self._others.values()), {}
        for other in others:
            other.close()

    def close(self) -> None:
        self.close_others()
        with self._cache_lock, self.lock:
            self._close_held()

    def release(self) -> None:
        """
        Its file let go until use_file (練習データを初期化: the practice's
        is thrown away and made again): closed, and not opened again by what
        asks meanwhile (another thread's read, the status bar): Windows would
        refuse to delete it then.
        """
        with self._cache_lock, self.lock:
            self._close_held()
            self._released = True

    def use_file(self, path: str) -> None:
        """
        Another file from now on (練習モード switched on or off): this one
        closed, the servers' state and the choice to work offline forgotten
        (they were the other file's servers); the listeners told. Closed and
        the path changed at once: a read on another thread meanwhile opens
        the new file, not the old one again. What was under way goes on with
        the file of before (`of`).
        """
        self.close_others()
        with self._cache_lock, self.lock:
            self._close_held()
            self._released = False
            self.path = path
            self.down_hosts = {}
            self.forced = False
            self._strikes = {}
            self._puts = 0
        self._changed()

    def _changed(self) -> None:
        for listener in list(self.listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 (a screen gone)
                pass

    # ---- which servers are down ----------------------------------------

    def down(self, url: str = "") -> bool:
        """Whether the server of `url` is treated as down (any server when `url` is empty)."""
        if not self.enabled:
            return False
        with self.lock:
            if self.forced:
                return True
            return bool(self.down_hosts) if not url else host_of(url) in self.down_hosts

    @property
    def offline(self) -> bool:
        return self.down()

    def mark_down(self, url: str, reason: str = "", detailed: str = "") -> None:
        """The server of `url` is down: `reason` for the screen, `detailed` (the address, the HTTP status…) for the log."""
        if not self.enabled:
            return
        host = host_of(url)
        with self.lock:
            fresh = host not in self.down_hosts and host not in self._stopped
            if fresh:
                self.down_hosts[host] = (self.clock(), url, reason, detailed or reason)
        if fresh:
            self._changed()

    def set_stopped(self, url: str, stopped: bool) -> None:
        """
        The server of `url` is one MIKAGE itself stops now (練習モード's, ended or its data made again), or starts again
        (its port is the same each time): a read begun before, asked only now, is no server down.
        """
        with self.lock:
            (self._stopped.add if stopped else self._stopped.discard)(host_of(url))

    def strike(self, url: str) -> bool:
        """A read of `url`'s server met a BusyError: whether that makes DOWN_AFTER within STRIKE_MS (then mark it down)."""
        host, now = host_of(url), self.clock()
        with self.lock:
            times = [t for t in self._strikes.get(host, []) if now - t < STRIKE_MS] + [now]
            self._strikes[host] = times
            return len(times) >= DOWN_AFTER

    def answered(self, url: str) -> None:
        """The server of `url` answered: its strikes are forgotten."""
        if self._strikes:
            with self.lock:
                self._strikes.pop(host_of(url), None)

    def mark_up(self, host: str) -> None:
        """The server of `host` answers again: online, its slow answers of before forgotten (one more is not enough again)."""
        with self.lock:
            gone = self.down_hosts.pop(host, None) is not None
            self._strikes.pop(host, None)
        if gone:
            self._changed()

    def set_forced(self, forced: bool) -> None:
        with self.lock:
            changed = self.forced != forced
            self.forced = forced
        if changed:
            self._changed()

    def probes(self) -> list[tuple[str, str]]:
        """The servers down and a URL of each to ask whether it answers again (probe_url)."""
        with self.lock:
            return [(host, probe_url(url)) for host, (_since, url, _why, _detailed) in self.down_hosts.items()]

    def probe(self, send: Transport) -> list[str]:
        """
        Asks each server down whether it answers again (through `send`, the
        network itself); those that do are marked up. Any answer counts, even
        an error one: the server is there. The hosts back.
        """
        back = []
        for host, url in self.probes():
            try:
                send(url, {"f": "json"})
            except UnreachableError:
                continue
            except Exception:  # noqa: BLE001 (refused, but it answered)
                pass
            self.mark_up(host)
            back.append(host)
        return back

    def since(self) -> Optional[int]:
        """Since when work has been offline (the first server down), None when online."""
        with self.lock:
            return min((s for s, _u, _w, _d in self.down_hosts.values()), default=None)

    def reasons(self) -> list[str]:
        with self.lock:
            return [f"{host}（{why}）" if why else host for host, (_s, _u, why, _d) in self.down_hosts.items()]

    def causes(self) -> dict[str, str]:
        """The servers down and why, in full (for the log)."""
        with self.lock:
            return {host: detailed for host, (_s, _u, _w, detailed) in self.down_hosts.items()}

    # ---- the cache ------------------------------------------------------

    def cached(self, url: str, form: dict) -> Optional[tuple[bytes, int]]:
        """The answer kept for this read and when it was read; None when none is kept."""
        try:
            with self._cache_lock:
                row = self.cache_db().execute("SELECT body, at FROM responses WHERE key = ?", (cache_key(url, form),)).fetchone()
        except sqlite3.Error:
            return None
        return (bytes(row[0]), int(row[1])) if row else None

    def remember(self, url: str, form: dict, body: bytes) -> None:
        if not self.enabled or self.cache_bytes <= 0:
            return
        if body[:64].lstrip().startswith(b'{"error"'):
            return  # an error answer never replaces a good one
        try:
            with self._cache_lock:
                db = self.cache_db()
                db.execute("INSERT OR REPLACE INTO responses (key, host, url, body, at, size) VALUES (?, ?, ?, ?, ?, ?)",
                           (cache_key(url, form), host_of(url), url.split("?", 1)[0], sqlite3.Binary(body), self.clock(), len(body)))
                self._puts += 1
                if self._puts % 50 == 1:
                    self._trim(db)
                db.commit()
        except sqlite3.Error:
            pass

    def _trim(self, db: sqlite3.Connection) -> None:
        total = db.execute("SELECT COALESCE(SUM(size), 0) FROM responses").fetchone()[0]
        if total <= self.cache_bytes:
            return
        target = int(self.cache_bytes * 0.8)
        gone = []
        for key, size in db.execute("SELECT key, size FROM responses ORDER BY at").fetchall():
            if total <= target:
                break
            gone.append((key,))
            total -= size or 0
        db.executemany("DELETE FROM responses WHERE key = ?", gone)

    def cache_info(self) -> tuple[int, int, Optional[int]]:
        """How many answers are kept, their size (bytes) and when the newest was read (read beside the writes: WAL)."""
        try:
            with self.lock:
                n, size, at = self.db().execute("SELECT COUNT(*), COALESCE(SUM(size), 0), MAX(at) FROM responses").fetchone()
        except sqlite3.Error:
            return 0, 0, None
        return int(n), int(size), at

    def clear_cache(self) -> None:
        with self._cache_lock:
            db = self.cache_db()
            db.execute("DELETE FROM responses")
            db.commit()

    # ---- how quickly the servers answer --------------------------------

    def _sent(self, url: str) -> int:
        with self._slow_lock:
            self._asked += 1
            self._asking[self._asked] = (host_of(url), time.monotonic())
            return self._asked

    def _answered(self, number: int, quick: bool) -> None:
        with self._slow_lock:
            host, at = self._asking.pop(number, ("", 0.0))
            took = time.monotonic() - at
            if took * 1000 >= SLOW_MS:
                self._slow[host] = (time.monotonic(), took)
            elif quick:
                self._slow.pop(host, None)

    def slowness(self) -> Optional[tuple[str, float, bool]]:
        """
        A server slow now: (its host, seconds, waiting) for the request
        waiting longest when it has waited SLOW_MS (waiting True), else the
        last answer that took that long within SLOW_KEEP_MS; None when none is.
        """
        now = time.monotonic()
        with self._slow_lock:
            waiting = max(((h, now - t) for h, t in self._asking.values()), key=lambda x: x[1], default=None)
            if waiting is not None and waiting[1] * 1000 >= SLOW_MS:
                return waiting[0], waiting[1], True
            late = [(h, took, at) for h, (at, took) in self._slow.items() if (now - at) * 1000 < SLOW_KEEP_MS]
        if not late:
            return None
        h, took, _at = max(late, key=lambda x: x[2])
        return h, took, False

    # ---- records being sent (kept until the server takes them) ----------

    def hold(self, store: str, item_id: str, data: dict) -> None:
        """Keeps a record being sent (replacing what was kept for it), until let_go."""
        with self.lock:
            db = self.db()
            db.execute("INSERT OR REPLACE INTO sending (store, item_id, data, session, at) VALUES (?, ?, ?, ?, ?)",
                       (store, item_id, json.dumps(_plain(data), ensure_ascii=False), self.session, self.clock()))
            db.commit()

    def let_go(self, store: str, item_ids: Iterable[str]) -> None:
        """The records sent (or kept as drafts): no longer kept as being sent."""
        ids = list(item_ids)
        if not ids:
            return
        with self.lock:
            db = self.db()
            for item_id in ids:
                db.execute("DELETE FROM sending WHERE store = ? AND item_id = ? AND session = ?", (store, item_id, self.session))
            db.commit()

    def sending_left(self) -> list[tuple[str, dict]]:
        """
        The records an earlier session was sending when it ended (QGIS closed
        or gone meanwhile): (store, what was kept), taken out (to be kept as
        drafts: they may be on the server or not).
        """
        try:
            with self.lock:
                db = self.db()
                rows = db.execute("SELECT store, item_id, data FROM sending WHERE session <> ? ORDER BY at", (self.session,)).fetchall()
                db.execute("DELETE FROM sending WHERE session <> ?", (self.session,))
                db.commit()
        except sqlite3.Error:
            return []
        out = []
        for store, _item_id, data in rows:
            try:
                value = json.loads(data) if data else None
            except ValueError:
                value = None
            if isinstance(value, dict):
                out.append((store, value))
        return out

    def transport(self, send: Transport, background: bool = False) -> Transport:
        """
        `send` with the cache: reads are kept; a server down is not asked (its
        reads come from the cache, its edits fail at once with
        UnreachableError, so the stores keep them to send later).
        `background`: requests nobody waits for (機能の使われ方): their failures
        do not mark the server down and their time is not 「応答が遅い」 (a
        busy table of the counts took the whole MIKAGE offline).
        """
        path = self.path

        def offline_send(url: str, form: dict) -> bytes:
            read = is_cached_read(url)
            work = self.of(path)
            if work.down(url):
                kept = work.cached(url, form) if read else None
                if kept is not None:
                    return kept[0]
                raise (UnreachableError(code="E107", detail=f"{host_of(url)}：オフライン中、控えなし") if read else
                       UnreachableError("オフライン中のためサーバーへ送信不可", detail=f"{host_of(url)}：オフライン中"))
            number = None if background else self._sent(url)
            quick = False
            try:
                body = send(url, form)
                quick = True
            except UnreachableError as error:
                if not self.enabled:
                    raise
                work = self.of(path)  # (the file may have been switched while it was asked)
                if not background and (not (read and isinstance(error, BusyError)) or work.strike(url)):
                    work.mark_down(url, str(error), errors.detailed(error))
                kept = work.cached(url, form) if read else None
                if kept is not None:
                    return kept[0]
                raise
            finally:
                if number is not None:
                    self._answered(number, quick)
            work = self.of(path)
            work.answered(url)
            if read:
                work.remember(url, form, body)
            return body

        return offline_send

    # ---- the outbox -----------------------------------------------------

    def _pending_of(self, row) -> Pending:
        seq, kind, store, item_id, op, data, base, known, at, title, note = row
        try:
            value = json.loads(data) if data else {}
        except ValueError:
            value = {}
        return Pending(kind, store, item_id, op, value if isinstance(value, dict) else {}, base, bool(known), at or 0,
                       title or "", note or "", seq)

    _COLUMNS = "seq, kind, store, item_id, op, data, base, known, at, title, note"

    def pending(self, kind: Optional[str] = None, store: Optional[str] = None) -> list[Pending]:
        """The items waiting (of a kind, of a store), in the order first kept."""
        where, args = [], []
        if kind is not None:
            where.append("kind = ?")
            args.append(kind)
        if store is not None:
            where.append("store = ?")
            args.append(store)
        sql = f"SELECT {self._COLUMNS} FROM outbox" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY seq"
        try:
            with self.lock:
                rows = self.db().execute(sql, args).fetchall()
        except sqlite3.Error:
            return []
        return [self._pending_of(r) for r in rows]

    def item(self, kind: str, store: str, item_id: str) -> Optional[Pending]:
        try:
            with self.lock:
                row = self.db().execute(f"SELECT {self._COLUMNS} FROM outbox WHERE kind = ? AND store = ? AND item_id = ?",
                                        (kind, store, item_id)).fetchone()
        except sqlite3.Error:
            return None
        return self._pending_of(row) if row else None

    def ids(self, kind: str, store: str) -> set[str]:
        return {p.item_id for p in self.pending(kind, store)}

    def keep(self, kind: str, store: str, item_id: str, op: str, data: dict, base: Optional[float] = None,
             known: bool = False, title: str = "", note: str = "") -> Pending:
        """
        Keeps an item to send (replacing what was kept for it, but not what it
        was on the server before: the first change's `base` and `known` stay,
        and so do the saves whose answer was lost, data["tried"]). `note`: why
        it waits (a draft's reason).
        """
        with self.lock:
            before = self.item(kind, store, item_id)
            if before is not None:
                base, known = before.base, before.known
                tried = sorted(set(tried_of(before)) | set(data.get("tried") or ()))
                if tried:
                    data = dict(data, tried=tried)
            db = self.db()
            text = json.dumps(_plain(data), ensure_ascii=False)
            if before is None:
                db.execute("INSERT INTO outbox (kind, store, item_id, op, data, base, known, at, title, note)"
                           " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (kind, store, item_id, op, text, base, 1 if known else 0, self.clock(), title, note))
            else:
                db.execute("UPDATE outbox SET op = ?, data = ?, at = ?, title = ?, note = ? WHERE seq = ?",
                           (op, text, self.clock(), title, note, before.seq))
            db.commit()
            kept = self.item(kind, store, item_id)
        audit.record("offline", "keep", store, ids=[item_id], detail={"kind": kind, "op": op, "title": title, "note": note})
        self._changed()
        return kept

    def add_tried(self, kind: str, store: str, item_id: str, stamps: Iterable[Optional[float]]) -> None:
        """
        Remembers the 更新日時 of saves of an item kept here whose answer was
        lost (a timeout: the server may hold them), so sending it later does
        not take that save for someone else's change (data["tried"]).
        """
        new = [float(s) for s in stamps if isinstance(s, (int, float)) and math.isfinite(s)]
        if not new:
            return
        with self.lock:
            p = self.item(kind, store, item_id)
            if p is None:
                return
            tried = sorted(set(tried_of(p)) | set(new))
            data = dict(p.data, tried=tried)
            db = self.db()
            db.execute("UPDATE outbox SET data = ? WHERE seq = ?", (json.dumps(_plain(data), ensure_ascii=False), p.seq))
            db.commit()

    def attach(self, kind: str, store: str, item_id: str, record: dict) -> bool:
        """
        A row of another table that goes with an item waiting (a request's 承認の記録), sent once the item is
        (data["records"], in their order); False when no such item waits to be saved.
        """
        with self.lock:
            p = self.item(kind, store, item_id)
            if p is None or p.op != "save":
                return False
            data = dict(p.data, records=[*(p.data.get("records") or ()), record])
            db = self.db()
            db.execute("UPDATE outbox SET data = ? WHERE seq = ?", (json.dumps(_plain(data), ensure_ascii=False), p.seq))
            db.commit()
        return True

    def note(self, item: Pending, note: str) -> None:
        with self.lock:
            db = self.db()
            db.execute("UPDATE outbox SET note = ? WHERE seq = ?", (note, item.seq))
            db.commit()

    def drop(self, kind: str, store: str, item_ids: Iterable[str]) -> int:
        ids = list(item_ids)
        if not ids:
            return 0
        with self.lock:
            db = self.db()
            n = 0
            for item_id in ids:
                n += db.execute("DELETE FROM outbox WHERE kind = ? AND store = ? AND item_id = ?", (kind, store, item_id)).rowcount
            db.commit()
        if n:
            self._changed()
        return n

    def discard(self, kind: Optional[str] = None) -> int:
        """Throws away what is waiting (of a kind, or all); how many."""
        with self.lock:
            db = self.db()
            n = db.execute("DELETE FROM outbox" + (" WHERE kind = ?" if kind else ""), (kind,) if kind else ()).rowcount
            db.commit()
        if n:
            self._changed()
        return n

    def counts(self) -> dict[str, int]:
        """How many items wait, by kind (KINDS order; kinds with none left out)."""
        try:
            with self.lock:
                rows = self.db().execute("SELECT kind, COUNT(*) FROM outbox GROUP BY kind").fetchall()
        except sqlite3.Error:
            return {}
        got = dict(rows)
        return {k: got[k] for k in [*KINDS, *sorted(set(got) - set(KINDS))] if got.get(k)}

    def total(self) -> int:
        return sum(self.counts().values())

    def sendable(self) -> int:
        """How many items wait that are sent without the person choosing them (drafts to look at left out)."""
        try:
            with self.lock:
                return int(self.db().execute(
                    "SELECT COUNT(*) FROM outbox WHERE NOT (kind = 'draft' AND op = ?)", (CHECK,)).fetchone()[0])
        except sqlite3.Error:
            return 0

    def summary(self) -> list[tuple[str, str, int]]:
        """(kind's name, store, how many) for every store with work waiting."""
        try:
            with self.lock:
                rows = self.db().execute("SELECT kind, store, COUNT(*) FROM outbox GROUP BY kind, store").fetchall()
        except sqlite3.Error:
            return []
        order = {k: i for i, k in enumerate(KINDS)}
        rows.sort(key=lambda r: (order.get(r[0], 99), r[1]))
        return [(KINDS.get(k, k), store, n) for k, store, n in rows]


def tried_of(p: Pending) -> list[float]:
    """The 更新日時 of the saves of a waiting item whose answer was lost (OfflineWork.add_tried)."""
    return [float(s) for s in p.data.get("tried") or () if isinstance(s, (int, float)) and not isinstance(s, bool)]


def offline_of(client: Any) -> Optional[OfflineWork]:
    """The offline work an Esri client keeps to (None: none; the client works only online)."""
    work = getattr(client, "offline", None)
    if not isinstance(work, OfflineWork) or not work.enabled:
        return None
    return work.of(getattr(client, "offline_path", work.path))


def unreachable(error: BaseException) -> bool:
    return isinstance(error, UnreachableError)


@dataclass
class OfflineSettings:
    """`offlineWork`: true / false, or {enabled, cacheMB, probeSeconds}."""
    enabled: bool = True
    #: The most the cache of reads may take (MB).
    cache_mb: float = 500
    #: How often a server down is asked whether it answers again (s).
    probe_seconds: float = 30


def offline_settings_of(value: Any, problems: list[str]) -> OfflineSettings:
    if isinstance(value, bool):
        return OfflineSettings(enabled=value)
    if not isinstance(value, dict):
        problems.append("offlineWork は true / false か {enabled, cacheMB, probeSeconds} で指定")
        return OfflineSettings()
    out = OfflineSettings()
    enabled = value.get("enabled", True)
    if isinstance(enabled, bool):
        out.enabled = enabled
    else:
        problems.append("offlineWork.enabled は true か false で指定")
    for key, attr, low in (("cacheMB", "cache_mb", 0), ("probeSeconds", "probe_seconds", 5)):
        v = value.get(key)
        if v is None:
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= low:
            setattr(out, attr, float(v))
        else:
            problems.append(f"offlineWork.{key} は {low} 以上の数で指定")
    return out


class OfflineKeys:
    #: `offlineWork`: working on through a server outage (cache of reads, changes kept to send later).
    offline_work: OfflineSettings = setting("offlineWork", offline_settings_of, make=OfflineSettings)
