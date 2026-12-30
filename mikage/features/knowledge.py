"""
ナレッジ in QGIS (docs/features/knowledge.md), while the settings file has its tables (`knowledge`): the articles at hand and their
window (ui/knowledge_screens.py: 「見分け方」 of the record form, 練習, 差し戻し, 分類体系の編集) and 「実例に追加」; 通知 ▸ ナレッジ and the
look at it now and then; an article opened in 統合データ分析's tab.
"""
from __future__ import annotations

from ..qgis_io import knowledge_io
from ..ui.knowledge_screens import KnowledgeScreens
from .base import disconnect, Feature, look_timer


class Knowledge(Feature):
    def __init__(self, host):
        super().__init__(host)
        self._timer = None
        self.screens = None

    def start(self) -> None:
        self.screens = KnowledgeScreens(self.context, lambda: knowledge_io.desk_of(self.context, self.host.allows("knowledge.manage")),
                                        self.open_in_browser, self._open_record, self.window())
        self.screens.can_browse = lambda: self.ports.analysis_web() is not None
        self.screens.can_open_records = lambda: self.ports.observations() is not None
        self.ports.knowledge = lambda: self.screens
        self.context.configChanged.connect(self.screens.settings_read)

    def connect(self) -> None:
        notices = self.ports.notices()
        if notices is not None:
            feed = notices.knowledge
            feed.manages = lambda: self.host.allows("knowledge.manage")
            feed.open_article = self.open_in_browser
            feed.open_list = notices.show_knowledge

    def qgis_started(self) -> None:
        self._timer = look_timer(self.window(), self._look)

    def open_in_browser(self, article: str = "") -> bool:
        """An article (its id) in 統合データ分析's 「ナレッジ」, "" the tab."""
        page = self.ports.analysis_web()
        return page is not None and page.open_page(f"knowledge/{article}" if article else "knowledge")

    def _open_record(self, record: str) -> None:
        """The record a picture was taken from, in 観測記録."""
        observations = self.ports.observations()
        if observations is not None:
            observations.open_record_id(record)

    def _look(self) -> None:
        notices = self.ports.notices()
        if self.context is None or self.context.loading or notices is None or self.context.offline.offline:
            return
        notices.knowledge.look()

    def unload(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        disconnect(self.context.configChanged, self.screens.settings_read)
        self.screens.close()
