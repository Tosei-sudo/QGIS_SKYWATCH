"""
結合画像 (core/image_joins.py) kept and read: in the Esri table of `imageJoins` (shared by everyone; read in tasks),
else in this PC's QGIS profile (mikage/image_joins.json). The joined images read are kept by scene, so that the
catalog's list marks their scenes and opening one of them opens the whole joined image.

結合ルール (core/image_join_rules.py, `imageJoinRules`): the rules the person's teams pick are read with the teams and
the 主たるチーム (again after REREAD_SECONDS); a scene about to open (`scenes_for`, in a task) has its take read from its
catalog and joined by them, unless joined by hand. The catalog's list marks what the rules join among its records
(`mark_listed`: counted among them only, until one is opened).
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core.catalog.api import record_of, records_by_ids
from ..core.esri import EsriError
from ..core.image_join_rules import applies, key_of, load_rules, near, rule_joins, rule_where, rules_for, MOST_CANDIDATES
from ..core.image_joins import ImageJoin, JoinIndex, delete_join, load_joins, save_join
from .catalog_io import footprints_overlap
from .tasks import run_task

#: Scenes looked up are asked again after this long (another PC may have joined them meanwhile); the rules too.
REREAD_SECONDS = 5 * 60
#: The most reads of takes from a catalog for the records opened at once (a scene × a rule each).
MOST_TAKE_READS = 30
TASK_READ = "結合画像を読み込み"
TASK_SAVE = "結合画像を保存"
TASK_RULES = "結合ルールを読み込み"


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
        #: The 結合ルール the person uses (None: not read yet), and when they were read.
        self._rules: Optional[list] = None
        self._rules_at = 0.0
        #: When each scene's take was last read under the rules.
        self._ruled: dict[str, float] = {}
        context.configChanged.connect(self._config_changed)
        from .users_io import team_keeper_of

        team_keeper_of(context).changed.connect(self.forget_rules)

    @property
    def source(self):
        return getattr(self.context.config, "image_joins", None)

    @property
    def shared(self) -> bool:
        return self.source is not None

    def where(self) -> str:
        """Where the joined images are kept, in words."""
        return "Esri の表（共有）" if self.shared else "この PC"

    @property
    def rule_source(self):
        return getattr(self.context.config, "image_join_rules", None)

    def _config_changed(self) -> None:
        with self._lock:
            self.index = JoinIndex()
            self._asked = {}
            self._ruled = {}
            self._rules = None
        self.changed.emit()

    def forget_rules(self) -> None:
        """
        The rules in use read again before the next scene opens (the 主たるチーム, the teams or the rules changed): what
        they joined is joined again.
        """
        with self._lock:
            self._rules = None
            for j in [j for j in self.index.joins() if not j.manual]:
                self.index.remove(j.id)
            self._ruled = {}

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

    def looked_up(self, image_ids: Sequence[str]) -> bool:
        """Whether every scene was looked up lately among the joined by hand."""
        now = time.time()
        with self._lock:
            return all(now - self._asked.get(i, -REREAD_SECONDS * 2) < REREAD_SECONDS for i in image_ids if i)

    def rules_known(self) -> bool:
        """Whether the rules in use are known lately (or there are none to read)."""
        with self._lock:
            return self.rule_source is None or (self._rules is not None and time.time() - self._rules_at < REREAD_SECONDS)

    def fresh(self, image_ids: Sequence[str]) -> bool:
        """Whether every scene was looked up lately (its joined image, if any, known): by hand, and by the rules in use."""
        if not self.looked_up(image_ids):
            return False
        if self.rule_source is None:
            return True
        if not self.rules_known():
            return False
        now = time.time()
        with self._lock:
            if not self._rules:
                return True
            return all(now - self._ruled.get(i, -REREAD_SECONDS * 2) < REREAD_SECONDS for i in image_ids if i)

    @property
    def rules(self) -> list:
        """The rules in use as last read ([] none, or not read yet)."""
        with self._lock:
            return list(self._rules or [])

    def read_rules(self, client=None, cancelled: Optional[Callable[[], bool]] = None) -> list:
        """
        The rules the person uses, read now when not lately (blocks: in a task): the rules table, the teams and the
        主たるチーム (core/image_join_rules.rules_for). [] without `imageJoinRules` or a teams table. EsriError when the
        rules or the teams cannot be read.
        """
        source = self.rule_source
        if source is None:
            return []
        if self.rules_known():
            return self.rules
        from ..core import edit_stamp
        from ..core.request.api import join_rules_picked, load_groups
        from .users_io import stored

        client = client or self.context.esri()
        rules = load_rules(client, source, None, cancelled)
        store = next((st for st in getattr(self.context.config, "request_stores", None) or [] if getattr(st, "groups", None)), None)
        groups = load_groups(client, store.groups, store.group_fields, None, cancelled) if store is not None else []
        mine = rules_for(join_rules_picked(groups, edit_stamp.user_name(), stored()), rules)
        with self._lock:
            if self._rules is None or [r.name for r in self._rules] != [r.name for r in mine]:
                self._ruled = {}
            self._rules, self._rules_at = mine, time.time()
            # What the rules joined before is looked at again.
            for j in [j for j in self.index.joins() if not j.manual]:
                if not any(r.name == j.rule for r in mine):
                    self._drop(j)
        return mine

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

    def _drop(self, join: ImageJoin) -> None:
        """A joined image forgotten (under the lock); one of the rules': its scenes' takes read again before they open."""
        self.index.remove(join.id)
        if not join.manual:
            for s in join.scenes:
                self._ruled.pop(s, None)

    def _remember(self, ids: Sequence[str], joins: list[ImageJoin]) -> None:
        now = time.time()
        with self._lock:
            for i in ids:
                old = self.index.of(i)
                if old is not None and old.manual:
                    self._drop(old)
                self._asked[i] = now
            for j in joins:
                # (A scene joined by hand is no rule's.)
                for s in j.scenes:
                    old = self.index.of(s)
                    if old is not None and old.id != j.id:
                        self._drop(old)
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
        if not self.looked_up(ids):
            self.lookup(ids, cancelled)
        given = set(ids)
        found: dict = {}
        rules = self.read_rules(client, cancelled)
        if rules:
            found = self._take_by_rules(client, catalog, rules, [r for r in records if not self._by_hand((r.id or "").strip())],
                                        cancelled)
        need = sorted({s for i in ids for j in [self.of(i)] if j is not None for s in j.scenes if s not in given and s not in found})
        if need:
            found.update({(r.id or "").strip(): r for r in records_by_ids(client, catalog, need, None) if (r.id or "").strip()})
        return {k: v for k, v in found.items() if k not in given}

    def by_hand(self, image_id: str) -> Optional[ImageJoin]:
        """The joined image made by hand a scene is in (None: none, or one a 結合ルール made: a join by hand may take its scenes)."""
        j = self.of(image_id)
        return j if j is not None and j.manual else None

    def _by_hand(self, image_id: str) -> bool:
        return self.by_hand(image_id) is not None

    def _take_by_rules(self, client, catalog, rules: list, records: Sequence, cancelled=None) -> dict:
        """
        The records' takes read from `catalog` under the rules and joined (those joined by hand left out); {scene id:
        record} of the scenes of the joined images made. The records' scenes are marked looked at.
        """
        now = time.time()
        with self._lock:
            records = [r for r in records if now - self._ruled.get((r.id or "").strip(), -REREAD_SECONDS * 2) >= REREAD_SECONDS]
        if not records:
            return {}
        layer = client.layer(catalog.url, None)
        candidates = {(r.id or "").strip(): r for r in records if (r.id or "").strip()}
        asked, reads = set(), 0
        for r in records:
            for rule in rules:
                if reads >= MOST_TAKE_READS or not applies(rule, r):
                    continue
                key = (rule.name, key_of(rule, r))
                if key in asked:
                    continue
                where = rule_where(rule, r, catalog.fields, layer.field_types)
                if where is None:
                    continue
                if catalog.where:
                    where = f"({catalog.where}) AND ({where})"
                features = client.query_all(catalog.url, where, None, limit=MOST_CANDIDATES, cancelled=cancelled, cut=True)
                reads += 1
                asked.add(key)
                read = []
                for f in features:
                    c = record_of(f, catalog.fields, layer.object_id_field)
                    c.catalog = catalog
                    read.append(c)
                for c in near(r, read):
                    candidates.setdefault((c.id or "").strip(), c)
        others = [i for i in candidates if i and not self.looked_up([i])]
        if others:
            self.lookup(others, cancelled)
        joins = rule_joins(rules, list(candidates.values()), self._by_hand, footprints_overlap)
        opened = {(r.id or "").strip() for r in records}
        mine = [j for j in joins if any(j.has(i) for i in opened)]
        now = time.time()
        with self._lock:
            for i in opened:
                old = self.index.of(i)
                if old is not None and not old.manual:
                    self._drop(old)
            for j in mine:
                for s in j.scenes:
                    old = self.index.of(s)
                    if old is not None and not old.manual:
                        self._drop(old)
                self.index.add(j)
            for i in opened:
                self._ruled[i] = now
            for j in mine:
                for s in j.scenes:
                    self._ruled[s] = now
        return {s: candidates[s] for j in mine for s in j.scenes if s in candidates}

    def load_rules(self, done: Optional[Callable[[list], None]] = None, failed: Optional[Callable[[str], None]] = None) -> None:
        """The rules in use read in a task (at once when known lately or there is no table)."""
        if self.rules_known():
            if done:
                done(self.rules)
            return
        client = self.context.esri()
        self._start(TASK_RULES, lambda task: self.read_rules(client, task.isCanceled), done or (lambda _r: None),
                    failed or (lambda _m: None))

    def mark_listed(self, records: Sequence) -> bool:
        """
        The catalog's list: what the rules in use join among its records, kept to mark them (those whose takes were read
        stay as read). False when the rules are not known yet (`read_rules` in a task first).
        """
        if self.rule_source is None or not self.rules_known():
            return False
        rules = self.rules
        if not rules:
            return True
        now = time.time()
        with self._lock:
            settled = {s for s, t in self._ruled.items() if now - t < REREAD_SECONDS}
        joins = rule_joins(rules, [r for r in records if (r.id or "").strip() not in settled],
                           lambda i: self._by_hand(i) or i in settled, footprints_overlap)
        with self._lock:
            for j in joins:
                for s in j.scenes:
                    old = self.index.of(s)
                    if old is not None and not old.manual and old.id != j.id:
                        self.index.remove(old.id)
                self.index.add(j)
        return True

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
                    self._ruled.pop(s, None)  # (a rule may join them now)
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


def joined_image(join: ImageJoin, records: Sequence):
    """A joined image for 「ファイルなしで記録」 (core joined_listed): its scenes' footprints joined into one where they overlap."""
    from ..core.image_joins import joined_listed
    from .catalog_io import union_rings

    return joined_listed(join, records, union_rings)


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
