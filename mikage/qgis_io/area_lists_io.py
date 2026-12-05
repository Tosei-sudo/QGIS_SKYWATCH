"""
管理番号リスト in QGIS (core/area_lists.py): the lists the user sees, read once for the plugin and kept here
(`AreaListBook`: the window 「管理番号リスト」 makes and changes them, the image catalog's 範囲「管理番号リスト」 searches
over them, the 「共有」 tab adds areas to them), and the listed areas with their shapes (read when a list is searched).

The user's teams are the 依頼グループ they are a member of and those above them (TBL_REQUEST_GROUP of the first
request store with one; a group linked to a portal group: its members, core/portal_groups.py).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Callable, Optional, Sequence

from qgis.core import QgsGeometry
from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core import edit_stamp
from ..core.area_lists import (
    AreaIdList, ListedArea, check_list, delete_list, load_lists, problems_text, resolve, save_ids, save_list,
)
from ..core.named_areas import areas_by_id, settings_for
from .area_parts import area_geometry, rings_of
from .tasks import run_task

#: A failed read is tried again after this long when asked.
RETRY_S = 300
#: The listed areas' shapes kept this long (a list searched again soon is not read again).
SHAPES_S = 600


def union_rings(shapes: Sequence[Sequence]) -> list:
    """Several areas' rings as one area's (overlapping ones merged: an area inside another is no hole), WGS 84."""
    geometries = [g for g in (area_geometry(r) for r in shapes) if g is not None and not g.isEmpty()]
    if not geometries:
        return []
    if len(geometries) == 1:
        return rings_of(geometries[0])
    return rings_of(QgsGeometry.unaryUnion(geometries))


@dataclass
class ListAreas:
    """A list's areas as read for a search: each 管理番号 (in the list's order) and the rings of all of them as one."""
    areas: list
    rings: list
    read_at: float = 0.0

    @property
    def usable(self) -> list:
        return [a for a in self.areas if a.usable]

    def problems(self) -> str:
        return problems_text(self.areas)


class AreaListBook(QObject):
    """The 管理番号リスト the user sees (`lists`: None until read), read and saved in tasks."""

    #: The lists were read or saved, or the settings file changed.
    changed = pyqtSignal()

    def __init__(self, context, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.context = context
        self.lists: Optional[list[AreaIdList]] = None
        #: The 依頼グループ the user is in (active ones): the teams a list may be shown to.
        self.teams: list[str] = []
        #: Whether there is a 依頼グループ table at all (no table: 公開範囲 チーム cannot be chosen).
        self.has_teams = False
        self.failure = ""
        self.failed_at = 0.0
        self.loading = False
        self._again = False
        self._then: list[Callable[[], None]] = []
        self._areas: dict[tuple, ListAreas] = {}
        self._tasks: list = []
        context.configChanged.connect(self._config_changed)

    @property
    def named(self):
        return settings_for(self.context.config)

    @property
    def sources(self):
        """`namedAreas.lists` and `listItems` (core/area_lists.ListSources); None without them."""
        s = self.named
        return s.lists if s is not None else None

    @property
    def user(self) -> str:
        return edit_stamp.user_name()

    def _config_changed(self) -> None:
        self.lists, self.failure, self.failed_at = None, "", 0.0
        self._areas = {}
        if self.loading:
            self._again = True
        self.changed.emit()

    def _start(self, description: str, work, done, failed) -> None:
        task = run_task(description, work, done, failed)
        self._tasks.append(task)
        for signal in (task.taskCompleted, task.taskTerminated):
            signal.connect(lambda task=task: self._tasks.remove(task) if task in self._tasks else None)

    # ---- reading -------------------------------------------------------------------------------

    def want(self) -> None:
        """Read when not read yet (and not failed a moment ago)."""
        if self.sources is None or self.lists is not None or self.loading:
            return
        if self.failure and time.time() - self.failed_at < RETRY_S:
            return
        self.load()

    def _teams_of(self, client, user: str, cancelled) -> tuple[bool, list[str]]:
        store = next((s for s in self.context.config.request_stores if s.groups), None)
        if store is None:
            return False, []
        from ..core.request.api import find_group, load_groups, mine

        groups = load_groups(client, store.groups, store.group_fields, None, cancelled)
        # The groups one is in and those above them (the people of a 課 are people of its 部, 2026-12-05).
        return True, [n for n in mine(groups, user) if find_group(groups, n).active]

    def load(self, then: Optional[Callable[[], None]] = None) -> None:
        """Reads the lists (and the user's teams) again, in a task; `then` once read."""
        sources = self.sources
        if sources is None:
            return
        if then is not None:
            self._then.append(then)
        if self.loading:
            self._again = True
            return
        self.loading, self._again = True, False
        client, user = self.context.esri(), self.user

        def work(task):
            try:
                has, teams = self._teams_of(client, user, task.isCanceled)
            except Exception:  # noqa: BLE001 (no teams: the lists of everyone and the user's own are still read)
                has, teams = True, []
            return has, teams, load_lists(client, sources, user, teams, None, task.isCanceled)

        def done(result) -> None:
            self.loading = False
            if sources != self.sources or self._again:
                self.load()
                return
            self.has_teams, self.teams, self.lists = result
            self.failure = ""
            waiting, self._then = self._then, []
            self.changed.emit()
            for f in waiting:
                f()

        def failed(message: str) -> None:
            self.loading = False
            if sources != self.sources or self._again:
                self.load()
                return
            self.failure, self.failed_at, self._then = message, time.time(), []
            self.changed.emit()

        self.changed.emit()  # 「取得中…」
        self._start("管理番号リストの取得", work, done, failed)

    def find(self, list_id: Optional[str]) -> Optional[AreaIdList]:
        return next((x for x in self.lists or [] if x.id == list_id), None) if list_id else None

    def problems(self, lst: AreaIdList) -> list[str]:
        """Why a list cannot be saved as it is (its name taken by another the user sees, a team they are not in…)."""
        return check_list(lst, self.lists or [], self.teams)

    # ---- writing -------------------------------------------------------------------------------

    def _put(self, saved: AreaIdList) -> None:
        if self.lists is not None:
            self.lists = sorted([x for x in self.lists if x.id != saved.id] + [saved], key=lambda x: (x.name.casefold(), x.id))
        self.changed.emit()

    def save(self, lst: AreaIdList, done: Optional[Callable[[AreaIdList], None]] = None,
             failed: Optional[Callable[[str], None]] = None) -> None:
        """Saves a list's row (a new one with its 管理番号)."""
        sources = self.sources
        if sources is None:
            if failed:
                failed("管理番号リストの表が未設定（管理者に連絡: namedAreas.lists・listItems）［E703］")
            return
        client = self.context.esri()

        def finished(saved: AreaIdList) -> None:
            self._put(saved)
            if done:
                done(saved)

        self._start("管理番号リストの保存", lambda _task: save_list(client, sources, lst, None), finished, failed or (lambda _m: None))

    def save_ids(self, lst: AreaIdList, ids: Sequence[str], done: Optional[Callable[[AreaIdList], None]] = None,
                 failed: Optional[Callable[[str], None]] = None) -> None:
        """Saves a list's 管理番号 (in that order)."""
        sources = self.sources
        if sources is None:
            return
        client, ids = self.context.esri(), list(ids)

        def finished(saved: AreaIdList) -> None:
            self._put(saved)
            if done:
                done(saved)

        self._start("管理番号リストの保存", lambda _task: save_ids(client, sources, lst, ids, None), finished, failed or (lambda _m: None))

    def delete(self, lst: AreaIdList, done: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> None:
        sources = self.sources
        if sources is None:
            return
        client = self.context.esri()

        def finished(_result) -> None:
            if self.lists is not None:
                self.lists = [x for x in self.lists if x.id != lst.id]
            self.changed.emit()
            if done:
                done()

        self._start("管理番号リストの削除", lambda _task: delete_list(client, sources, lst, None), finished, failed or (lambda _m: None))

    # ---- the areas of a list ----------------------------------------------------------------------

    def known_areas(self, lst: AreaIdList) -> Optional[ListAreas]:
        """A list's areas as read a moment ago (None when not read, or read long ago)."""
        got = self._areas.get(tuple(i.upper() for i in lst.ids))
        return got if got is not None and time.time() - got.read_at < SHAPES_S else None

    def areas(self, lst: AreaIdList, done: Callable[[ListAreas], None], failed: Callable[[str], None]) -> None:
        """
        A list's areas with their shapes (TBL_NAMED_AREA by 管理番号, core/area_lists.resolve) and their rings as one
        (overlapping areas merged), read in a task (at once when read a moment ago).
        """
        known = self.known_areas(lst)
        if known is not None:
            done(known)
            return
        named = self.named
        if named is None:
            failed("地名のレイヤーが未設定（管理者に連絡: namedAreas）［E703］")
            return
        client, ids, key = self.context.esri(), list(lst.ids), tuple(i.upper() for i in lst.ids)

        def work(task):
            found = areas_by_id(client, named, ids, None, task.isCanceled)
            listed = resolve(ids, found)
            return ListAreas(listed, union_rings([a.area.rings for a in listed if a.usable]), time.time())

        def finished(result: ListAreas) -> None:
            if named == self.named:
                self._areas[key] = result
            done(result)

        self._start("管理番号リストの地域の取得", work, finished, failed)

    def forget_areas(self) -> None:
        """The shapes read again at the next search (the named areas changed)."""
        self._areas = {}


def with_ids(lst: AreaIdList, ids: Sequence[str]) -> AreaIdList:
    return replace(lst, ids=tuple(ids))


__all__ = ["AreaListBook", "ListAreas", "ListedArea", "union_rings", "with_ids"]
