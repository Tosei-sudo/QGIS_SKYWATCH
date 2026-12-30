"""
ナレッジ's port (ui/ports.KnowledgePort): the one window of articles (ui/knowledge_window.py) and 「実例に追加」
(ui/knowledge_example.py) for the screens that open them (観測記録, 練習, 差し戻し, 分類体系の編集), over the articles kept at hand
(qgis_io/knowledge_shelf.py). Made and closed by features/knowledge.py.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from qgis.PyQt.QtCore import QObject, QRect
from qgis.PyQt.QtWidgets import QApplication, QWidget

from ..core.obs.api import open_candidates
from ..qgis_io.closing import delete_later
from ..qgis_io.knowledge_shelf import KnowledgeShelf
from .knowledge_article import tr
from .knowledge_example import ExampleDialog
from .knowledge_window import Asked, FormChoice, KnowledgeWindow


class KnowledgeScreens(QObject):
    def __init__(self, context: Any, desk: Callable[[], Any], browse: Callable[[str], Any], open_record: Callable[[str], Any], main: Optional[QWidget] = None):
        """`desk()`: the person's desk of articles; `browse(article)`: 統合データ分析's tab, `open_record(id)`: a record in 観測記録."""
        super().__init__(main)
        self.context, self.desk, self.browse, self.open_record, self.main = context, desk, browse, open_record, main
        self.shelf = KnowledgeShelf(context, desk, self)
        #: Whether 統合データ分析 and 観測記録 can be opened now (features/knowledge.py: the roles in use).
        self.can_browse: Callable[[], bool] = lambda: True
        self.can_open_records: Callable[[], bool] = lambda: True
        self.window: Optional[KnowledgeWindow] = None
        self.example: Optional[ExampleDialog] = None

    @property
    def usable(self) -> bool:
        return self.shelf.usable

    def settings_read(self) -> None:
        """The settings file was read again (練習モード begins or ends too): another one's articles are not left open."""
        if self.shelf.settings_read():
            self.close()

    # ---- the window of articles ------------------------------------------------------------------------

    def _window(self) -> KnowledgeWindow:
        modal = QApplication.activeModalWidget()
        if modal is not None:
            # From a dialog that holds QGIS (結果の履歴): one of its own, closed with it (the one beside QGIS could not be used).
            over = modal.findChild(KnowledgeWindow) or self._made(modal)
            over.can_browse, over.can_open_records = self.can_browse(), False
            return over
        if self.window is None:
            self.window = self._made(self.main)
        self.window.can_browse, self.window.can_open_records = self.can_browse(), self.can_open_records()
        return self.window

    def _made(self, parent: Optional[QWidget]) -> KnowledgeWindow:
        window = KnowledgeWindow(self.shelf, self.desk, parent)
        window.browsed.connect(self.browse)
        window.record_asked.connect(self.open_record)
        return window

    def open_class(self, title: str, kinds: Sequence[str], member: str = "", both: str = "", choice: Optional[tuple] = None, article: str = "",
                   beside: Optional[QWidget] = None, clear: Optional[QRect] = None) -> None:
        """
        The articles for a class, or for several (one that compares them on top, `both`: what is said of it). `choice`: of a
        record form, (its class, its individual, its candidates [(種別, 個体名)], how one is chosen: fn(種別, 個体名)); `clear`: where on the
        screen the thing recorded is, left uncovered.
        """
        self._window().show_list(Asked("class", title, tuple(kinds), member, both), FormChoice(*choice) if choice is not None else None, article, beside,
                                 clear)

    def follow(self, title: str, kinds: Sequence[str], member: str, both: str, choice: tuple) -> None:
        """The record form has another class now: the window opened from it goes with it."""
        if self.window is not None:
            self.window.follow(Asked("class", title, tuple(kinds), member, both), FormChoice(*choice))

    def form_closed(self) -> None:
        if self.window is not None:
            self.window.form_closed()

    def open_rules(self, kind: str = "", beside: Optional[QWidget] = None) -> None:
        """The 分類のルール for a class (all of them without one)."""
        title = tr("分類のルール: {c}").format(c=kind.split(" > ")[-1]) if kind else tr("分類のルール")
        self._window().show_list(Asked("rules", title, (kind,) if kind else ()), None, "", beside)

    def open_article(self, article: str, beside: Optional[QWidget] = None) -> None:
        self._window().show_article(article, beside)

    def close_window(self) -> None:
        if self.window is not None:
            self.window.close()

    # ---- 実例に追加 --------------------------------------------------------------------------------------

    def add_example(self, o: Any, image: Callable[[], Any], open_image: Callable[[Callable[[], Any]], Any], said: Callable[[str], Any]) -> ExampleDialog:
        """「実例としてナレッジに追加」 of a record (ExampleDialog has `image` and `open_image`); `said(text)` once it is in the article."""
        shelf, desk = self.shelf, self.desk()
        kinds = [c.kind for c in open_candidates(o)] or [o.kind]
        reading = self.window.showing if self.window is not None and self.window.isVisible() else ""
        if self.example is not None:
            self.example.close()
        dialog = self.example = ExampleDialog(o, self.context, self.desk, image, open_image, self.main)

        def offer() -> None:
            """The articles for its class (again when the index is read)."""
            if self.example is dialog and (shelf.read or shelf.error):
                found = (shelf.article(h["article"]) for h in shelf.fitting(kinds, o.object_name or ""))
                dialog.offer([a for a in found if a is not None and desk.takes_example(a)], reading, "" if shelf.read else shelf.error)

        def added(article: str, answer: dict) -> None:
            title = (self.shelf.article(article) or {}).get("title") or article
            said("。".join(t for t in (tr("「{t}」に実例を追加").format(t=title), answer.get("note") or "") if t))
            shelf.reload()

        def closed(_code: int) -> None:
            if self.example is dialog:
                self.example = None
            try:
                shelf.changed.disconnect(offer)
            except TypeError:  # (closed twice)
                return
            delete_later(dialog)

        dialog.added.connect(added)
        dialog.finished.connect(closed)
        shelf.changed.connect(offer)
        offer()
        dialog.show()
        shelf.want()
        return dialog

    # ---- ended ---------------------------------------------------------------------------------------------

    def close(self) -> None:
        """The plugin goes, or practice begins or ends (another server's articles)."""
        for window in (self.example, self.window):
            if window is not None:
                window.close()
        if self.window is not None:
            delete_later(self.window)
        self.window = self.example = None


__all__ = ["KnowledgeScreens"]
