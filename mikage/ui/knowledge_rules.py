"""「分類のルール n」 of 分類体系の編集 (ui/taxonomy_dock.py): the rules of ナレッジ for the class being edited, in the window beside it."""
from __future__ import annotations

from typing import Any, Callable, Optional

from qgis.PyQt.QtWidgets import QPushButton, QWidget

from .docks import plain_tip
from .knowledge_article import tr

#: The rules named in the tooltip.
TOLD = 8


class RulesButton(QPushButton):
    """`kind()`: the class chosen ("": none, every rule); hidden without ナレッジ. `render` when another class is chosen."""

    def __init__(self, kind: Callable[[], str], beside: Optional[QWidget] = None):
        super().__init__(tr("分類のルール"))
        self.kind, self.beside = kind, beside
        self._port: Callable[[], Any] = lambda: None
        self.setAutoDefault(False)
        self.clicked.connect(lambda _on=False: self.open())
        self.hide()

    def follow(self, port: Callable[[], Any]) -> None:
        """ナレッジ (ui/ports.Ports.knowledge) is there: its articles followed."""
        self._port = port
        port().shelf.changed.connect(self.render_rules)
        self.render_rules()

    def port(self) -> Any:
        port = self._port()
        return port if port is not None and port.usable else None

    def render_rules(self) -> None:
        port = self.port()
        self.setVisible(port is not None)
        if port is None:
            return
        shelf = port.shelf
        if self.isVisible():
            shelf.want()
        titles = [(shelf.article(h["article"]) or {}).get("title") or "" for h in shelf.rules(self.kind())]
        self.setText(tr("分類のルール {n}").format(n=len(titles)) if titles else tr("分類のルール"))
        self.setEnabled(bool(titles))
        if titles:
            self.setToolTip(plain_tip("\n".join([tr("ナレッジの「分類のルール」を横の画面で開く"), *titles[:TOLD], *(["…"] if len(titles) > TOLD else [])])))
        else:
            self.setToolTip(tr("ナレッジに「分類のルール」の記事なし") if shelf.read else plain_tip(shelf.error or tr("読み込み中…")))

    def open(self) -> None:
        port = self.port()
        if port is not None:
            port.open_rules(self.kind(), self.beside)


__all__ = ["RulesButton"]
