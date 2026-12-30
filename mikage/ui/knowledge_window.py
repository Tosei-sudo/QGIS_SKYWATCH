"""
「見分け方」: the window beside the record form with the articles of ナレッジ for what is being recorded (docs/features/knowledge.md
「QGIS の画面」): a list of them, the nearest first (the one that compares the 候補の種別 on top), and the one chosen. The form's
work goes on with it open: it follows the class chosen there, never takes the keys, and its 「〜に決める」 choose a class in the
form. 練習, 差し戻し and 分類体系の編集 open their articles in the same window.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

from qgis.PyQt.QtCore import QPoint, QRect, QSize, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QImage
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import theme
from ..core import classification, time_display
from ..core.knowledge.api import figures_of, KINDS
from ..qgis_io import browser_io
from ..qgis_io.closing import delete_later
from ..qgis_io.tasks import run_task
from .docks import plain_label, plain_tip
from .fit import fit_text
from .flow_layout import FlowLayout
from .knowledge_article import ArticleView, colours, FigureWindow, level_of, tr, why_text

SIZE = (600, 760)
#: Never narrower than this, to leave the thing recorded uncovered on the map; between the window and what it is put beside.
NARROW, GAP = 380, 12
#: The rows of the list seen at once, and the pictures kept.
ROWS_MOST, PICTURES_KEPT = 5, 80
#: The room in a row above and below its text (px).
ROW_ROOM = 10
#: A picture larger than this (px a side) is kept smaller.
PICTURE_PX = 2000
ARTICLE_ROLE = int(Qt.ItemDataRole.UserRole)


@dataclass(frozen=True)
class Asked:
    """What the list is of: the articles for a record of `kinds` (its class, its candidates), the 分類のルール, or one article."""
    what: str
    title: str
    kinds: tuple = ()
    member: str = ""
    #: What the article comparing `kinds` is said to do (「候補の 2 つを比較」).
    both: str = ""


@dataclass(frozen=True)
class FormChoice:
    """The record form open with the window: the class chosen (and the individual), its 候補の種別, and how one is chosen there."""
    kind: str
    member: str
    #: (種別, 個体名 or "") each.
    candidates: tuple
    decide: Callable[[str, str], Any]


def place_across(width: int, screen: tuple[int, int], dock: tuple[int, int], clear: Optional[tuple[int, int]] = None) -> tuple[int, int]:
    """
    (x, width) of a window `width` wide beside a dock, all (left, right) on the screen: at the dock's left, at its right without
    the room there, and never over `clear` (the thing being recorded): next to the dock, or on the other side of that thing. With
    room for it nowhere, narrower in the widest place; over `clear`, then over the dock, only when even that is too narrow.
    """
    beside = [(screen[0], dock[0] - GAP, True), (dock[1] + GAP, screen[1], False)]
    places = []
    for left, right, at_right in beside:
        if clear is None or clear[1] < left or clear[0] > right:
            places.append((left, right, at_right))
        else:
            cut = [(left, clear[0] - GAP, False), (clear[1] + GAP, right, True)]
            places += cut[::-1] if at_right else cut
    for found in (places, beside):
        place = next((p for p in found if p[1] - p[0] >= width), None) or max(found, key=lambda p: p[1] - p[0])
        got = min(width, place[1] - place[0])
        if got == width or got >= NARROW:
            return (place[1] - got if place[2] else place[0]), got
    return min(max(dock[0] - width - GAP, screen[0]), screen[1] - width), width


class KnowledgeWindow(QDialog):
    #: 「ナレッジで開く」 (the article), a picture's record to open in QGIS.
    browsed = pyqtSignal(str)
    record_asked = pyqtSignal(str)

    def __init__(self, shelf, desk: Callable[[], Any], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.shelf, self.desk = shelf, desk
        self.setObjectName("knowledgeWindow")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.asked: Optional[Asked] = None
        self.form: Optional[FormChoice] = None
        self.hits: list[dict[str, Any]] = []
        #: The article shown (its ID), those gone back to, and the articles read: ID → {article, figures}.
        self.showing = ""
        self.trail: list[str] = []
        self.texts: dict[str, dict[str, Any]] = {}
        #: Whether 「ナレッジで開く」 and a picture's record can be opened (features/knowledge.py).
        self.can_browse = self.can_open_records = True
        self._placed = False
        #: The width it was made narrower to, and the one it had (_place).
        self._narrowed = (0, 0)
        self._reading: Optional[str] = None
        self._pictures_task: Any = None
        self._make()
        fit_text(self)
        self.shelf.changed.connect(self._index_read)

    def _make(self) -> None:
        box = QVBoxLayout(self)
        self.list = QTreeWidget()
        self.list.setObjectName("knowledgeList")
        self.list.setColumnCount(2)
        self.list.setHeaderHidden(True)
        self.list.setRootIsDecorated(False)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.list.currentItemChanged.connect(self._row_chosen)
        box.addWidget(self.list)
        # Always there, so that the text does not move: 「←」 for the articles come from, the kind, the 機密区分, who and when.
        line = QHBoxLayout()
        self.back_button = QToolButton()
        self.back_button.setText("←")
        self.back_button.setToolTip(tr("前の記事へ戻る"))
        self.back_button.setAccessibleName(tr("前の記事へ戻る"))
        self.back_button.clicked.connect(lambda _on=False: self.go_back())
        line.addWidget(self.back_button)
        self.kind_label = QLabel()
        line.addWidget(self.kind_label)
        self.level_label = plain_label(QLabel())
        self.level_label.hide()
        line.addWidget(self.level_label)
        line.addStretch(1)
        self.facts = plain_label(QLabel())
        theme.tint(self.facts, "color: #64748b;")
        line.addWidget(self.facts)
        box.addLayout(line)
        self.view = ArticleView()
        self.view.article_asked.connect(self.open_link)
        self.view.figure_asked.connect(self.open_figure)
        self.view.web_asked.connect(browser_io.open_url)
        self.view.retry_asked.connect(lambda: self._show(self.showing, again=True))
        box.addWidget(self.view, 1)
        foot = QHBoxLayout()
        self.choices = QWidget()
        self.choices_flow = FlowLayout(self.choices)
        self.choices_flow.setContentsMargins(0, 0, 0, 0)
        foot.addWidget(self.choices, 1)
        self.browse_button = QPushButton(tr("ナレッジで開く"))
        self.browse_button.setToolTip(tr("統合データ分析の画面「ナレッジ」で開く（編集・版・ほかの記事）"))
        self.browse_button.setAutoDefault(False)
        self.browse_button.clicked.connect(lambda _on=False: self.browsed.emit(self.showing))
        foot.addWidget(self.browse_button, 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(foot)
        self.resize(*SIZE)

    # ---- opened --------------------------------------------------------------------------------------

    def show_list(self, asked: Asked, form: Optional[FormChoice] = None, article: str = "", beside: Optional[QWidget] = None,
                  clear: Optional[QRect] = None) -> None:
        """
        The articles `asked` for, the first (or `article`) shown; `beside`: the dock the window opens next to; `clear`: where on
        the screen the thing being recorded is, not to be covered.
        """
        self.asked, self.form = asked, form
        self.trail.clear()
        self._listed(article)
        self._come(beside, clear)

    def show_article(self, article: str, beside: Optional[QWidget] = None) -> None:
        """One article alone (a link of 差し戻し, of a 練習)."""
        self.show_list(Asked("one", tr("ナレッジ")), None, article, beside)

    def follow(self, asked: Asked, form: FormChoice) -> None:
        """The form's class changed with the window open: its articles, the one being read kept while it is among them."""
        if self.isVisible() and self.asked is not None and self.asked.what == "class" and self.form is not None:
            self.asked, self.form = asked, form
            self._listed(self.showing)

    def form_closed(self) -> None:
        """The record form closed: nothing to choose in it; what is read stays."""
        if self.form is not None:
            self.form = None
            self._render_choices()

    def _come(self, beside: Optional[QWidget], clear: Optional[QRect]) -> None:
        # (Where the user put it, unless the thing looked at is under it there.)
        if not self._placed or clear is not None and self.frameGeometry().intersects(clear):
            self._placed = True
            self._place(beside, clear)
        self.show()
        self.raise_()
        self.shelf.want()

    def _place(self, beside: Optional[QWidget], clear: Optional[QRect]) -> None:
        """Beside the dock (at its left; at its right when it is on the left), on its screen; next to `clear`, narrower for it when need be."""
        if beside is None or not beside.isVisible():
            return
        dock = QRect(beside.mapToGlobal(QPoint(0, 0)), beside.size())
        screen = next((s.availableGeometry() for s in QApplication.screens() if s.availableGeometry().intersects(dock)), None)
        if screen is None:
            return
        width = self._narrowed[1] if self.width() == self._narrowed[0] else self.width()
        height = min(self.height(), screen.height() - 40)
        y = min(max(dock.top(), screen.top()), screen.bottom() - height - 32)
        across = (clear.left(), clear.right()) if clear is not None and clear.top() < y + height + 32 and clear.bottom() > y else None
        x, got = place_across(width, (screen.left(), screen.right()), (dock.left(), dock.right()), across)
        self._narrowed = (got, width) if got < width else (0, 0)
        self.resize(got, height)
        self.move(x, y)

    # ---- the list --------------------------------------------------------------------------------------

    def _index_read(self) -> None:
        """The shelf read the index (again): the list as it is now, a newer version of the article shown read."""
        if self.isVisible() and self.asked is not None:
            self._listed(self.showing)

    def _found(self) -> list[dict[str, Any]]:
        a = self.asked
        if a is None or a.what == "one":
            return []
        return self.shelf.rules(a.kinds[0] if a.kinds else "") if a.what == "rules" else self.shelf.fitting(a.kinds, a.member)

    def _listed(self, article: str = "") -> None:
        """The list drawn; `article` shown when it is there (or alone), else the first."""
        a = self.asked
        self.setWindowTitle(a.title)
        self.hits = self._found()
        self.list.blockSignals(True)
        self.list.clear()
        c = colours()
        for hit in self.hits:
            row = self.shelf.article(hit["article"]) or {}
            kind = KINDS.get(row.get("kind") or "")
            item = QTreeWidgetItem([row.get("title") or "", why_text(hit, "" if a.what == "rules" or kind is None or kind.code == "IDENTIFY" else kind.name, a.both)])
            item.setData(0, ARTICLE_ROLE, hit["article"])
            item.setForeground(1, QColor(c["orange"] if hit["why"] == "BOTH" else c["muted"]))
            item.setTextAlignment(1, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
            item.setToolTip(0, plain_tip("\n".join(t for t in (row.get("title") or "", row.get("summary") or "") if t)))
            item.setToolTip(1, plain_tip(hit["name"]))
            item.setSizeHint(0, QSize(0, self.fontMetrics().height() + ROW_ROOM))
            self.list.addTopLevelItem(item)
        self.list.setVisible(a.what != "one")
        rows = min(max(len(self.hits), 1), ROWS_MOST)
        self.list.setFixedHeight((self.fontMetrics().height() + ROW_ROOM) * rows + 2 * self.list.frameWidth() + 2)
        ids = [h["article"] for h in self.hits]
        wanted = article if article in ids or a.what == "one" else ids[0] if ids else ""
        self._mark(wanted)
        self.list.blockSignals(False)
        self._show(wanted)

    def _mark(self, article: str) -> None:
        """The article's row chosen (none: an article opened by a link)."""
        for n in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(n)
            if item.data(0, ARTICLE_ROLE) == article:
                self.list.setCurrentItem(item)
                return
        self.list.setCurrentItem(None)
        self.list.clearSelection()

    def _row_chosen(self, item: Optional[QTreeWidgetItem], _before: Any = None) -> None:
        if item is not None:
            self.trail.clear()
            self._show(item.data(0, ARTICLE_ROLE))

    # ---- the article -----------------------------------------------------------------------------------

    def open_link(self, article: str) -> None:
        """A link in the text: that article, 「←」 back to this one."""
        if article and article != self.showing:
            self.trail.append(self.showing)
            self._go(article)

    def go_back(self) -> None:
        if self.trail:
            self._go(self.trail.pop())

    def _go(self, article: str) -> None:
        self.list.blockSignals(True)
        self._mark(article)
        self.list.blockSignals(False)
        self._show(article)

    def _show(self, article: str, again: bool = False) -> None:
        """An article: at once when this version of it was read, else read."""
        same = article == self.showing
        self.showing = article
        known, row = self.texts.get(article), self.shelf.article(article)
        self._render_facts(row or (known or {}).get("article"))
        if not article:
            self.view.say(self._nothing())
            return
        if known is not None and not again and (row is None or known["article"]["revision"] == row["revision"]):
            if not same or self.view.article is not known["article"]:
                self.view.show_article(known["article"], self._compared(known["article"]))
            self._read_pictures()
            return
        if not same or self.view.article is None:
            self.view.say(tr("読み込み中…"), (row or {}).get("title") or "")
        self._read(article)

    def _nothing(self) -> str:
        if self.shelf.read:
            return tr("分類のルールなし") if self.asked is not None and self.asked.what == "rules" else tr("この分類の記事なし")
        return tr("一覧の取得に失敗: {e}").format(e=self.shelf.error) if self.shelf.error else tr("読み込み中…")

    def _compared(self, article: dict[str, Any]) -> dict[str, Any]:
        """The 諸元 of what a 見分け方 is about (the other kinds' articles are not about their sizes)."""
        return self.shelf.classes.compared(article["links"]) if article["kind"] == "IDENTIFY" else {}

    def _read(self, article: str) -> None:
        if self._reading == article:
            return
        self._reading = article
        desk = self.desk()

        def ended() -> bool:
            """Whether this article is the one waited for still."""
            if self._reading == article:
                self._reading = None
            return self.showing == article

        def done(whole: dict[str, Any]) -> None:
            self.texts[article] = whole
            if ended():
                self._render_facts(whole["article"])
                self.view.show_article(whole["article"], self._compared(whole["article"]))
                self._read_pictures()

        def failed(message: str) -> None:
            if ended():
                self.view.say(message, (self.shelf.article(article) or {}).get("title") or "", again=True)

        run_task(tr("ナレッジの記事の取得"), lambda _task: desk.read({"id": article}), done, failed, hidden=True)

    def _render_facts(self, article: Optional[dict[str, Any]]) -> None:
        a = article or {}
        kind = KINDS.get(a.get("kind") or "")
        self.kind_label.setText(kind.name if kind is not None else "")
        level_of(self.level_label, a.get("level") or "")
        if not a:
            self.level_label.hide()
        self.facts.setText(tr("更新 {d} {n}").format(d=time_display.text(a.get("at"), "%Y-%m-%d"), n=self.shelf.name(a.get("by") or "")) if a else "")
        self.back_button.setEnabled(bool(self.trail))
        self.browse_button.setEnabled(bool(self.showing))
        self.browse_button.setVisible(self.can_browse)
        self._hold(a.get("level") if self.isVisible() and a else None)
        self._render_choices()

    @staticmethod
    def _hold(level: Optional[str]) -> None:
        """The screen's 機密区分 with the article open."""
        classification.hold("ナレッジ", () if not level else (level,))

    # ---- its pictures ----------------------------------------------------------------------------------

    def _read_pictures(self) -> None:
        """The pictures of the article shown, one after another in the order of its text."""
        whole = self.texts.get(self.showing)
        if whole is None or self._pictures_task is not None:
            return
        i = next((i for i in figures_of(whole["article"]["body"]) if i not in self.view.pictures), None)
        if i is None:
            return
        desk = self.desk()

        def work(_task) -> Optional[QImage]:
            picture = QImage.fromData(base64.b64decode(desk.figure({"id": i})["data"]))
            if picture.isNull():
                return None
            large = max(picture.width(), picture.height()) > PICTURE_PX
            return picture.scaled(PICTURE_PX, PICTURE_PX, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation) if large else picture

        def ended(picture: Optional[QImage]) -> None:
            self._pictures_task = None
            while len(self.view.pictures) >= PICTURES_KEPT:
                self.view.pictures.pop(next(iter(self.view.pictures)))
            self.view.put_picture(i, picture)
            self._read_pictures()

        self._pictures_task = run_task(tr("ナレッジの写真の取得"), work, ended, lambda _message: ended(None), hidden=True)

    def open_figure(self, i: str) -> Optional[FigureWindow]:
        """A picture pressed: larger, with where it is from."""
        picture, whole = self.view.pictures.get(i), self.texts.get(self.showing)
        if picture is None or whole is None:
            return None
        row = next((f for f in whole["figures"] if f["id"] == i), None)
        window = FigureWindow(picture, caption_of(whole["article"]["body"], i), row, self.can_open_records, self)
        window.record_asked.connect(self.record_asked)
        window.finished.connect(lambda _code: delete_later(window))
        window.show()
        return window

    # ---- 「〜に決める」 ------------------------------------------------------------------------------------

    def choices_now(self) -> list[tuple[str, str]]:
        """[(種別, 個体名 or "")]: the form's candidates, else the classes the article compares; in the article's order, so that they
        stay where they are once one is chosen."""
        if self.form is None:
            return []
        article = (self.shelf.article(self.showing) or {}) if self.asked is not None and self.asked.what == "class" else {}
        compared = [(x["of"], x["name"]) if x["kind"] == "MEMBER" else (x["name"], "") for x in article.get("links") or () if not x.get("gone")]
        wanted = list(self.form.candidates) if len(self.form.candidates) > 1 else compared if len(compared) > 1 else []
        return sorted(wanted, key=lambda w: compared.index(w) if w in compared else len(compared))

    def _render_choices(self) -> None:
        self.choices_flow.clear()
        for kind, member in self.choices_now():
            button = QPushButton(tr("{c}に決める").format(c=(member or kind.split(" > ")[-1]).replace("&", "&&")))
            button.setAutoDefault(False)
            chosen = not self.form.candidates and (kind, member) == (self.form.kind, self.form.member if member else "")
            button.setEnabled(not chosen)
            button.setToolTip(plain_tip(tr("記録フォームの分類を「{k}」にする").format(k=f"{kind}・{member}" if member else kind)))
            button.clicked.connect(lambda _on=False, k=kind, m=member: self.form.decide(k, m) if self.form is not None else None)
            self.choices_flow.addWidget(button)

    # ---- shown and closed --------------------------------------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        self._hold(((self.shelf.article(self.showing) or {}).get("level")))

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().hideEvent(event)
        self._hold(None)


def caption_of(text: str, figure: str) -> str:
    """A picture's 説明 in an article's text."""
    from ..core.knowledge.api import blocks_of

    def of(blocks: Sequence[dict]) -> Optional[str]:
        for b in blocks:
            if b["type"] == "note":
                found = of(b["blocks"])
                if found is not None:
                    return found
            elif b["type"] == "figures":
                for item in b["items"]:
                    if item["id"] == figure:
                        return item["caption"]
        return None

    return of(blocks_of(text)) or ""


__all__ = ["Asked", "FormChoice", "KnowledgeWindow", "caption_of"]
