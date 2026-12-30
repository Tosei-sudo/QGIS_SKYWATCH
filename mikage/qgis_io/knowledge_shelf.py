"""
The articles of ナレッジ as the screens have them at hand (docs/features/knowledge.md 「QGIS の画面」): the index of every article
published, the classification and who is who, read in one task and kept, so that the record form says 「見分け方 3」 with each
class chosen without asking the server. Read again when asked for after FRESH_S, when an article was written from this MIKAGE,
and forgotten with another settings file. While it cannot be read (offline), what was read before stays.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Optional, Sequence

from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core.esri import EsriError
from ..core.knowledge.api import Classes, fitting, rules
from . import knowledge_io
from .tasks import run_task

#: The index read this long ago (s) is read again the next time a screen asks for it; after a failure, this long.
FRESH_S, AGAIN_S = 300, 60


class KnowledgeShelf(QObject):
    """`desk()`: the desk of articles as the person's (knowledge_io.desk_of), made for each task."""

    #: The index was read (or forgotten).
    changed = pyqtSignal()

    def __init__(self, context, desk: Callable[[], Any], parent: Optional[QObject] = None):
        super().__init__(parent)
        self.context, self.desk = context, desk
        #: The articles without their text by their IDs (しまった ones too), the classification, the people's names by user.
        self.articles: dict[str, dict[str, Any]] = {}
        self.classes = Classes()
        self.names: dict[str, str] = {}
        self.error = ""
        self._settings: Any = None
        self._read_at: Optional[float] = None
        self._tried_at: Optional[float] = None
        self._task: Any = None
        self._again = False

    @property
    def usable(self) -> bool:
        return knowledge_io.usable(self.context)

    @property
    def read(self) -> bool:
        """Whether the index was read (since the settings file was)."""
        return self._read_at is not None

    @property
    def loading(self) -> bool:
        return self._task is not None

    # ---- read --------------------------------------------------------------------------------------

    def settings_read(self) -> bool:
        """The settings file was read again: another one's articles are forgotten. Whether they were."""
        now = getattr(self.context.config, "knowledge", None) if self.context.config is not None else None
        if now == self._settings:
            return False
        self._settings = now
        self._read_at = self._tried_at = None
        self.articles, self.classes, self.names, self.error = {}, Classes(), {}, ""
        self.changed.emit()
        return True

    def want(self) -> None:
        """A screen shows articles now: the index read unless it was a moment ago."""
        now = time.monotonic()
        if self._read_at is not None and now - self._read_at < FRESH_S or self._tried_at is not None and now - self._tried_at < AGAIN_S:
            return
        self.reload()

    def reload(self) -> None:
        """The index read (again: an article was written)."""
        if not self.usable or self.context.offline.offline:
            return
        if self._task is not None:
            self._again = True
            return
        settings = self.context.config.knowledge
        self._settings, self._tried_at = settings, time.monotonic()
        desk = self.desk()

        def work(_task):
            desk.forget()
            index = desk.index()
            return {a["id"]: a for a in index}, desk.classes(), names_of(desk, index)

        def done(found) -> None:
            self._task = None
            if settings == self._settings:
                self.articles, self.classes, self.names = found
                self.error, self._read_at = "", time.monotonic()
                self.changed.emit()
            self._once_more()

        def failed(message: str) -> None:
            self._task = None
            if settings == self._settings:
                self.error = message
                self.changed.emit()
            self._once_more()

        self._task = run_task(self.tr("ナレッジの一覧の取得"), work, done, failed, hidden=True)

    def _once_more(self) -> None:
        if self._again:
            self._again = False
            self.reload()

    # ---- asked (no server) ---------------------------------------------------------------------------

    def fitting(self, kinds: Sequence[str], member: str = "") -> list[dict[str, Any]]:
        """The articles for a record of `kinds` (its class, or its candidates) and an individual's name: find.fitting's."""
        wanted = [k for k in kinds if k]
        return fitting(self.articles.values(), self.classes, wanted, self.member_id(wanted[0], member) if wanted and member else "")

    def rules(self, kind: str = "") -> list[dict[str, Any]]:
        """The 分類のルール for a class (find.rules)."""
        return rules(self.articles.values(), self.classes, kind)

    def member_id(self, kind: str, name: str) -> str:
        """The 個体 ID of an individual of a class by its name ("": not known)."""
        here = self.classes.by_kind.get(kind)
        info = (here.member_info or {}).get(name) if here is not None else None
        return info.id or "" if info is not None else ""

    def article(self, i: str) -> Optional[dict[str, Any]]:
        return self.articles.get(i)

    def name(self, user: str) -> str:
        """The name shown of a user name (itself when not known)."""
        return self.names.get((user or "").upper()) or user


def names_of(desk: Any, index: Sequence[dict]) -> dict[str, str]:
    """The names of who wrote the articles by their user names in capitals (none when the people cannot be read)."""
    try:
        people = desk.people()
    except EsriError:
        return {}
    users = {u for a in index for u in (a["by"], a["firstBy"], a["manager"], a["checkedBy"]) if u}
    return {u.upper(): people.name(u) for u in users}


__all__ = ["KnowledgeShelf", "names_of"]
