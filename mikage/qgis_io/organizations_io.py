"""
組織台帳 in QGIS (core/organizations.py): the organisations and their links as
read from Esri, kept once for the plugin (`OrgLedger`). The 「組織」 dock edits
them, and each item's 「組織」 field (ui/org_widgets.OrgField: 既知の個体・対象物・
観測記録・共有の関心地域・建物・イベント・参考情報) shows and changes its links.

Both tables are small (a few thousand organisations, tens of thousands of
links): read whole once, kept, and changed in place as they are saved here.
"""
from __future__ import annotations

import time
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QObject, pyqtSignal

from ..core.errors import code_of
from ..core.organizations import (
    OrgBook, OrgLink, OrgSettings, Organization, delete_links, delete_org, load_book, org_sort_key, save_links, save_org,
)
from .tasks import run_task

#: A failed read is tried again after this long when asked (the fields ask as they are shown).
RETRY_S = 300


class OrgLedger(QObject):
    """The organisations and links (`book`: None until read), read and saved in tasks."""

    #: Read or saved, or the settings file changed.
    changed = pyqtSignal()

    def __init__(self, context, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.context = context
        self.book: Optional[OrgBook] = None
        self.failure = ""
        self.failed_at = 0.0
        self.loading = False
        self._again = False
        self._then: list[Callable[[], None]] = []
        self._tasks: list = []
        #: 「組織」's dock showing an organisation (the feature sets it; None without the dock).
        self.show_org: Optional[Callable[[str], None]] = None
        context.configChanged.connect(self._config_changed)

    @property
    def settings(self) -> Optional[OrgSettings]:
        return getattr(self.context.config, "organizations", None)

    @property
    def has_links(self) -> bool:
        """Whether items can be linked (the link table set)."""
        s = self.settings
        return s is not None and s.links is not None

    def _config_changed(self) -> None:
        shown = self.book is not None or bool(self.failure)
        self.book, self.failure, self.failed_at = None, "", 0.0
        if self.loading:
            self._again = True
        self.changed.emit()
        # What showed it goes on showing it: nothing else asks again (「取得中…」 stayed until the dock was opened anew).
        if shown and not self.loading:
            self.load()

    def _start(self, description: str, work, done, failed) -> None:
        task = run_task(description, work, done, failed)
        self._tasks.append(task)
        for signal in (task.taskCompleted, task.taskTerminated):
            signal.connect(lambda task=task: self._tasks.remove(task) if task in self._tasks else None)

    # ---- reading -------------------------------------------------------------------------------

    def want(self) -> None:
        """Read when not read yet (and not failed a moment ago): what the fields and the dock call as they are shown."""
        if self.settings is None or self.book is not None or self.loading:
            return
        if self.failure and time.time() - self.failed_at < RETRY_S:
            return
        self.load()

    def load(self, then: Optional[Callable[[], None]] = None) -> None:
        """Reads both tables again (in a task); `then` after it, also when they could not be read (`failure` says why)."""
        s = self.settings
        if s is None:
            return
        if then is not None:
            self._then.append(then)
        if self.loading:
            self._again = True
            return
        self.loading, self._again = True, False
        client = self.context.esri()

        def work(task):
            return load_book(client, s, cancelled=task.isCanceled)

        def done(result: OrgBook) -> None:
            self.loading = False
            if s != self.settings or self._again:
                self.load()
                return
            self.book, self.failure = result, ""
            waiting, self._then = self._then, []
            self.changed.emit()
            for f in waiting:
                f()

        def failed(message: str) -> None:
            self.loading = False
            if s != self.settings or self._again:
                self.load()
                return
            self.failure, self.failed_at = message, time.time()
            waiting, self._then = self._then, []
            self.changed.emit()
            for f in waiting:
                f()

        self.changed.emit()  # 「取得中…」
        self._start("組織台帳の取得", work, done, failed)

    def status_text(self) -> str:
        """What a field says while there is no book: 「取得中…」 or why not."""
        if self.settings is None:
            return "組織台帳は使用不可（管理者に連絡: organizations）"
        if self.loading or self.book is None and not self.failure:
            return "組織台帳を取得中…"
        return self.failure

    # ---- writing -------------------------------------------------------------------------------

    def save_org(self, o: Organization, done: Callable[[Organization], None], failed: Callable[[str], None],
                 original: Optional[Organization] = None) -> None:
        """Adds or updates an organisation (with `original`, only what differs from it); the book changed in place once saved."""
        s = self.settings
        if s is None:
            failed(self.status_text())
            return
        client = self.context.esri()

        def finished(saved: Organization) -> None:
            book = self.book
            if book is not None:
                book.orgs = sorted([x for x in book.orgs if x.id.casefold() != saved.id.casefold()] + [saved], key=org_sort_key)
                book.reindex()
            self.changed.emit()
            done(saved)

        self._start("組織の保存", lambda _t: save_org(client, s, o, original=original), finished, failed)

    def delete_org(self, o: Organization, done: Callable[[], None], failed: Callable[[str], None]) -> None:
        s = self.settings
        if s is None:
            failed(self.status_text())
            return
        client = self.context.esri()

        def finished(_r) -> None:
            book = self.book
            if book is not None:
                book.orgs = [x for x in book.orgs if x.id.casefold() != o.id.casefold()]
                book.reindex()
            self.changed.emit()
            done()

        def refused(message: str) -> None:
            failed(message)
            if code_of(message) in ("E301", "E305"):  # used or deleted by someone since: shown as it is now, the reason after it
                self.load(lambda: failed(message))

        self._start("組織の削除", lambda _t: delete_org(client, s, o), finished, refused)

    def save_links(self, links: Sequence[OrgLink], done: Callable[[list], None], failed: Callable[[str], None]) -> None:
        """Adds the new links and updates the others (dates, kind, note); the book changed in place once saved."""
        s = self.settings
        if s is None or s.links is None:
            failed("組織の紐付けは使用不可（管理者に連絡: organizations.links）")
            return
        client, links = self.context.esri(), list(links)

        def finished(saved: list) -> None:
            book = self.book
            if book is not None and book.links is not None:
                ids = {x.oid for x in saved if x.oid is not None}
                book.links = [x for x in book.links if x.oid not in ids] + saved
                book.reindex()
            self.changed.emit()
            done(saved)

        self._start("組織の紐付けの保存", lambda _t: save_links(client, s, links), finished, failed)

    def delete_links(self, links: Sequence[OrgLink], done: Callable[[int], None], failed: Callable[[str], None]) -> None:
        s = self.settings
        if s is None or s.links is None:
            failed("組織の紐付けは使用不可（管理者に連絡: organizations.links）")
            return
        client, links = self.context.esri(), list(links)

        def finished(n: int) -> None:
            book = self.book
            if book is not None and book.links is not None:
                gone = {x.oid for x in links}
                book.links = [x for x in book.links if x.oid not in gone]
                book.reindex()
            self.changed.emit()
            done(n)

        self._start("組織の紐付けの解除", lambda _t: delete_links(client, s, links), finished, failed)
