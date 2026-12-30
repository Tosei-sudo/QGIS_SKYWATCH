"""
Articles of ナレッジ cited in a word to somebody (差し戻しの指摘, ui/obs_review_dialog.py): 「記事を引用」, the articles to pick from
(those for the record's class first, narrowed by typing), and 「記事: …」, the ones a text cites, each opened by a click. A citation
is written in the text itself, 「題名（KN-…）」 (core/knowledge/words.citation), so it is there wherever the text is read.
"""
from __future__ import annotations

import html
from typing import Any, Callable, Iterable, Optional, Sequence

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QLabel, QPushButton, QWidget

from ..core.knowledge.api import citation, cited, KINDS
from .docks import plain_tip
from .knowledge_article import article_of, link_html, tr
from .pick_list import PickItem, PickList


class CiteButton(QPushButton):
    """「記事を引用 ▾」: `kinds()`: the classes whose articles come first; `put(text)`: the citation goes there."""

    def __init__(self, port: Callable[[], Any], kinds: Callable[[], Sequence[str]], put: Callable[[str], Any], parent: Optional[QWidget] = None):
        super().__init__(tr("記事を引用 ▾"), parent)
        self.port, self.kinds, self.put = port, kinds, put
        self.setAutoDefault(False)
        self.picker: Optional[PickList] = None
        self.clicked.connect(lambda _on=False: self.choose())

    def items(self) -> list[PickItem]:
        """The articles to cite: those for the classes, then the others from the newest."""
        port = self.port()
        if port is None:
            return []
        shelf = port.shelf
        near = [h["article"] for h in shelf.fitting([k for k in self.kinds() if k])]
        rest = sorted((a for a in shelf.articles.values() if not a.get("archived") and a["id"] not in near), key=lambda a: -(a.get("at") or 0))
        out = []
        for a in [*(shelf.article(i) for i in near), *rest]:
            if a is not None:
                kind = KINDS.get(a["kind"])
                names = [x["name"] for x in a["links"]]
                out.append(PickItem(a["title"], a["id"], [a["id"], a["summary"], *names], kind.name if kind is not None else "", plain_tip(a["summary"])))
        return out

    def choose(self) -> None:
        self.picker = PickList(self.items(), self._picked, self, tr("題名・分類で絞り込み"))
        self.picker.open_under(self)

    def _picked(self, article: str) -> None:
        port = self.port()
        found = port.shelf.article(article) if port is not None else None
        if found is not None:
            self.put(citation(found["title"], article))


class CitedLine(QLabel):
    """「記事: …」 under a text: the articles it cites, each a link that opens it in ナレッジ's window; hidden with none."""

    def __init__(self, port: Callable[[], Any], beside: Optional[QWidget] = None):
        super().__init__()
        self.port, self.beside = port, beside
        self.articles: list[str] = []
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.linkActivated.connect(self._pressed)
        self.hide()

    def show_cited(self, texts: Iterable[str]) -> None:
        port = self.port()
        self.articles = list(dict.fromkeys(i for text in texts for i in cited(text))) if port is not None else []
        shelf = port.shelf if port is not None else None
        # (An article not known here is said by its ID: its window says what became of it.)
        links = [link_html(i, (shelf.article(i) or {}).get("title") or i) for i in self.articles]
        self.setText(html.escape(tr("記事: ")) + "・".join(links) if links else "")
        self.setVisible(bool(links))

    def _pressed(self, link: str) -> None:
        port, article = self.port(), article_of(link)
        if port is not None and article:
            port.open_article(article, self.beside)


__all__ = ["CiteButton", "CitedLine"]
