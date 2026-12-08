"""
結合画像 (core/image_joins.py) kept and read: in the Esri table of `imageJoins` (shared by everyone; read in tasks),
else in this PC's QGIS profile (mikage/image_joins.json). The joined images read are kept by scene, so that the
catalog's list marks their scenes and opening one of them opens the whole joined image.
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core.catalog.api import records_by_ids
from ..core.esri import EsriError
from ..core.image_joins import ImageJoin, JoinIndex, delete_join, load_joins, save_join
from .tasks import run_task

#: Scenes looked up are asked again after this long (another PC may have joined them meanwhile).
REREAD_SECONDS = 5 * 60
TASK_READ = "結合画像を読み込み"
TASK_SAVE = "結合画像を保存"


def local_path() -> str:
    from .qsettings import profile_folder

    folder = profile_folder()
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "image_joins.json")


class LocalJoins:
    """The joined images kept on this PC (no `imageJoins`): one JSON file."""

    def __init__(self, path: Optional[str] = None):
        self.path = path or local_path()

    def _read(self) -> list[ImageJoin]:
        try:
            with open(self.path, encoding="utf-8") as f:
                value = json.load(f)
        except (OSError, ValueError):
            return []
        out = []
        for item in (value.get("joins") if isinstance(value, dict) else None) or []:
            if not isinstance(item, dict):
                continue
            scenes = tuple(dict.fromkeys(s.strip() for s in item.get("scenes") or [] if isinstance(s, str) and s.strip()))
            join_id = item.get("id")
            if isinstance(join_id, str) and join_id.strip() in scenes and len(scenes) >= 2:
                out.append(ImageJoin(join_id.strip(), scenes))
        return out

    def _write(self, joins: list[ImageJoin]) -> None:
        part = self.path + ".part"
        with open(part, "w", encoding="utf-8") as f:
            json.dump({"joins": [{"id": j.id, "scenes": list(j.scenes)} for j in joins]}, f, ensure_ascii=False, indent=1)
        os.replace(part, self.path)

    def load(self, image_ids: Sequence[str]) -> list[ImageJoin]:
        wanted = {i.strip() for i in image_ids if i}
        return [j for j in self._read() if wanted & set(j.scenes)]

    def save(self, join: ImageJoin) -> ImageJoin:
        joins = self._read()
        taken = next((j for j in joins if j.id != join.id and set(j.scenes) & set(join.scenes)), None)
        if taken is not None:
            raise EsriError(f"{next(s for s in join.scenes if taken.has(s))} はすでに{taken.text()}に入っている", code="E301")
        self._write([j for j in joins if j.id != join.id] + [join])
        return join

    def delete(self, join_id: str) -> int:
        joins = self._read()
        kept = [j for j in joins if j.id != join_id]
        self._write(kept)
        return len(joins) - len(kept)


class JoinKeeper(QObject):
    """Reads, keeps and forgets the joined images (main thread; the table in tasks, or `lookup` inside one)."""

    #: The joined images known changed (read, saved, taken apart).
    changed = pyqtSignal()

    def __init__(self, context, parent: Optional[QObject] = None, local: Optional[LocalJoins] = None):
        super().__init__(parent)
        self.context = context
        self.local = local or LocalJoins()
        self.index = JoinIndex()
        #: When each scene was last looked up.
        self._asked: dict[str, float] = {}
        self._lock = threading.Lock()
        self._tasks: list = []
        context.configChanged.connect(self._config_changed)

    @property
    def source(self):
        return getattr(self.context.config, "image_joins", None)

    @property
    def shared(self) -> bool:
        return self.source is not None

    def where(self) -> str:
        """Where the joined images are kept, in words."""
        return "Esri の表（共有）" if self.shared else "この PC"

    def _config_changed(self) -> None:
        with self._lock:
            self.index = JoinIndex()
            self._asked = {}
        self.changed.emit()

    def _start(self, description: str, work, done, failed) -> None:
        task = run_task(description, work, done, failed)
        self._tasks.append(task)
        for signal in (task.taskCompleted, task.taskTerminated):
            signal.connect(lambda task=task: self._tasks.remove(task) if task in self._tasks else None)

    # ---- reading ----

    def of(self, image_id: str) -> Optional[ImageJoin]:
        """The joined image a scene is in, of those read (None: none, or not read yet)."""
        with self._lock:
            return self.index.of(image_id)

    def fresh(self, image_ids: Sequence[str]) -> bool:
        """Whether every scene was looked up lately (its joined image, if any, known)."""
        now = time.time()
        with self._lock:
            return all(now - self._asked.get(i, -REREAD_SECONDS * 2) < REREAD_SECONDS for i in image_ids if i)

    def lookup(self, image_ids: Sequence[str], cancelled: Optional[Callable[[], bool]] = None) -> list[ImageJoin]:
        """
        The joined images of scenes, read now (blocks on the table: run it in a task; at once from this PC's file):
        kept, then given back. Raises EsriError when the table cannot be read.
        """
        ids = sorted({i.strip() for i in image_ids if i and i.strip()})
        if not ids:
            return []
        source = self.source
        joins = load_joins(self.context.esri(), source, ids, None, cancelled) if source is not None else self.local.load(ids)
        self._remember(ids, joins)
        return joins

    def _remember(self, ids: Sequence[str], joins: list[ImageJoin]) -> None:
        now = time.time()
        with self._lock:
            for i in ids:
                old = self.index.of(i)
                if old is not None:
                    self.index.remove(old.id)
                self._asked[i] = now
            for j in joins:
                self.index.remove(j.id)
                self.index.add(j)
                for s in j.scenes:
                    self._asked[s] = now

    def scenes_for(self, client, catalog, records: Sequence, cancelled: Optional[Callable[[], bool]] = None) -> dict:
        """
        For records about to open (in a task: blocks on the tables): their joined images looked up when not lately, and
        the scenes of those not among `records` read from `catalog`; {scene id: record} of those read. EsriError when the
        joined images cannot be read.
        """
        ids = [r.id.strip() for r in records if (r.id or "").strip()]
        if not ids:
            return {}
        if not self.fresh(ids):
            self.lookup(ids, cancelled)
        given = set(ids)
        need = sorted({s for i in ids for j in [self.of(i)] if j is not None for s in j.scenes if s not in given})
        if not need:
            return {}
        return {(r.id or "").strip(): r for r in records_by_ids(client, catalog, need, None) if (r.id or "").strip()}

    def load(self, image_ids: Sequence[str], done: Optional[Callable[[list], None]] = None,
             failed: Optional[Callable[[str], None]] = None) -> None:
        """Reads the joined images of scenes (a task for the table, at once from this PC's file); `changed` after."""
        ids = sorted({i.strip() for i in image_ids if i and i.strip()})
        if not ids:
            if done:
                done([])
            return
        if not self.shared:
            joins = self.lookup(ids)
            self.changed.emit()
            if done:
                done(joins)
            return

        def work(task):
            return self.lookup(ids, task.isCanceled)

        def finished(joins) -> None:
            self.changed.emit()
            if done:
                done(joins)

        self._start(TASK_READ, work, finished, failed or (lambda _m: None))

    # ---- joining and taking apart ----

    def save(self, join: ImageJoin, done: Optional[Callable[[ImageJoin], None]] = None,
             failed: Optional[Callable[[str], None]] = None) -> None:
        """Keeps a joined image (for everyone, when shared)."""
        def keep(saved: ImageJoin) -> None:
            self._remember(saved.scenes, [saved])
            self.changed.emit()
            if done:
                done(saved)

        if not self.shared:
            try:
                keep(self.local.save(join))
            except (OSError, EsriError) as e:
                (failed or (lambda _m: None))(str(e))
            return
        source, context = self.source, self.context
        self._start(TASK_SAVE, lambda _task: save_join(context.esri(), source, join, None), keep, failed or (lambda _m: None))

    def delete(self, join: ImageJoin, done: Optional[Callable[[int], None]] = None,
               failed: Optional[Callable[[str], None]] = None) -> None:
        """「結合を解く」: a joined image taken apart (for everyone, when shared); its scenes are images of their own again."""
        def forget(n: int) -> None:
            with self._lock:
                self.index.remove(join.id)
                for s in join.scenes:
                    self._asked[s] = time.time()
            self.changed.emit()
            if done:
                done(n)

        if not self.shared:
            try:
                forget(self.local.delete(join.id))
            except OSError as e:
                (failed or (lambda _m: None))(str(e))
            return
        source, context = self.source, self.context
        self._start(TASK_SAVE, lambda _task: delete_join(context.esri(), source, join.id, None), forget, failed or (lambda _m: None))

    def close(self) -> None:
        for task in list(self._tasks):
            try:
                task.cancel()
            except RuntimeError:
                pass


def units_of(keeper: JoinKeeper, records: Sequence, known: Optional[dict] = None) -> list[tuple]:
    """
    Records as they open: (joined image, its scenes' records in its order) for a scene of a joined image (its other
    scenes from `known`, by id: those read from the catalog), else (None, [record]); in the order given, each joined
    image once. A scene not in `known` is left out (opening says so).
    """
    have = dict(known or {})
    have.update({(r.id or "").strip(): r for r in records if (r.id or "").strip()})
    units, seen = [], set()
    for r in records:
        rid = (r.id or "").strip()
        join = keeper.of(rid) if rid else None
        if join is None:
            units.append((None, [r]))
        elif join.id not in seen:
            seen.add(join.id)
            units.append((join, [have[s] for s in join.scenes if s in have]))
    return units


def missing_scenes(keeper: JoinKeeper, records: Sequence, known: Optional[dict] = None) -> list[str]:
    """The scenes of the records' joined images (as read) neither among them nor in `known`."""
    have = {(r.id or "").strip() for r in records} | set(known or {})
    return sorted({s for r in records for j in [keeper.of((r.id or "").strip())] if j is not None
                   for s in j.scenes if s not in have})


def head_of(join: ImageJoin, records: Sequence):
    """The record a joined image is named after: its first scene's (another, renamed, when that one is not in the catalog)."""
    import dataclasses

    head = next((r for r in records if (r.id or "").strip() == join.id), None)
    return head if head is not None else dataclasses.replace(records[0], id=join.id)


def keeper_of(context) -> JoinKeeper:
    """The joined images of the plugin (one keeper per PluginContext, made at first use; the catalog dock, 観測記録 …)."""
    keeper = getattr(context, "_image_join_keeper", None)
    if keeper is None:
        keeper = JoinKeeper(context, context if isinstance(context, QObject) else None)
        context._image_join_keeper = keeper
    return keeper
