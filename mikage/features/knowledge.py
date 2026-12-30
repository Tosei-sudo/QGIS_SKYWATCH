"""
ナレッジ in QGIS (docs/features/knowledge.md), while the settings file has its tables (`knowledge`): 通知 ▸ ナレッジ and the look at it
now and then; an article opened in 統合データ分析's tab.
"""
from __future__ import annotations

from .base import Feature, look_timer


class Knowledge(Feature):
    def __init__(self, host):
        super().__init__(host)
        self._timer = None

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

    def _look(self) -> None:
        notices = self.ports.notices()
        if self.context is None or self.context.loading or notices is None or self.context.offline.offline:
            return
        notices.knowledge.look()

    def unload(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
