"""
What 「外形の入力」 (outline.py) keeps on this PC: the records put off, those measured today (their count) and the conditions last
used, by 保存先. A small SQLite file of the QGIS profile (`mikage/outline_input.sqlite`), as クエリの履歴's: not the browser (which keeps
no business data) and not the server (putting off is one's own). Ids and the conditions' words only.

Plain Python: the page's requests come in threads of the server's.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator, Sequence

FILE = "outline_input.sqlite"
#: The records put off kept at most, by 保存先 (the latest).
MOST_OFF = 5000
TABLES = """
CREATE TABLE IF NOT EXISTS off (store TEXT, id TEXT, at REAL, PRIMARY KEY (store, id));
CREATE TABLE IF NOT EXISTS done (store TEXT, day TEXT, id TEXT, PRIMARY KEY (store, day, id));
CREATE TABLE IF NOT EXISTS conditions (store TEXT PRIMARY KEY, said TEXT);
"""


def today() -> str:
    return time.strftime("%Y-%m-%d")


class Kept:
    """`folder`: where the file is ('' nowhere: kept until MIKAGE ends)."""

    def __init__(self, folder: str = ""):
        self.path = os.path.join(folder, FILE) if folder else ""
        self._lock = threading.Lock()
        self._memory = None if folder else sqlite3.connect(":memory:", check_same_thread=False)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            db = self._memory or sqlite3.connect(self.path, timeout=10)
            try:
                with db:
                    db.executescript(TABLES)
                    yield db
            finally:
                if db is not self._memory:
                    db.close()

    # ---- put off ----

    def off(self, store: str) -> tuple[str, ...]:
        with self._open() as db:
            return tuple(i for (i,) in db.execute("SELECT id FROM off WHERE store = ? ORDER BY at, id", [store]))

    def put_off(self, store: str, ids: Sequence[str], on: bool = True) -> None:
        with self._open() as db:
            if not on:
                db.executemany("DELETE FROM off WHERE store = ? AND id = ?", [(store, i) for i in ids])
                return
            db.executemany("INSERT OR REPLACE INTO off VALUES (?, ?, ?)", [(store, i, time.time()) for i in ids])
            db.execute("DELETE FROM off WHERE store = ? AND id NOT IN (SELECT id FROM off WHERE store = ? ORDER BY at DESC LIMIT ?)", [store, store, MOST_OFF])

    def all_back(self, store: str) -> None:
        with self._open() as db:
            db.execute("DELETE FROM off WHERE store = ?", [store])

    # ---- measured today ----

    def count(self, store: str) -> int:
        with self._open() as db:
            return db.execute("SELECT COUNT(*) FROM done WHERE store = ? AND day = ?", [store, today()]).fetchone()[0]

    def measured(self, store: str, record_id: str, on: bool = True) -> int:
        """A record measured (`on` False: taken back); how many today."""
        with self._open() as db:
            db.execute("DELETE FROM done WHERE day <> ?", [today()])
            if on:
                db.execute("INSERT OR IGNORE INTO done VALUES (?, ?, ?)", [store, today(), record_id])
            else:
                db.execute("DELETE FROM done WHERE store = ? AND id = ?", [store, record_id])
        return self.count(store)

    # ---- the conditions ----

    def conditions(self, store: str) -> Any:
        with self._open() as db:
            row = db.execute("SELECT said FROM conditions WHERE store = ?", [store]).fetchone()
        try:
            return json.loads(row[0]) if row else None
        except ValueError:
            return None

    def keep_conditions(self, store: str, said: Any) -> None:
        with self._open() as db:
            db.execute("INSERT OR REPLACE INTO conditions VALUES (?, ?)", [store, json.dumps(said, ensure_ascii=False)])


__all__ = ["Kept", "MOST_OFF"]
