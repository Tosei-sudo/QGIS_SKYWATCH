"""
An article of ナレッジ as QGIS shows it (docs/features/knowledge.md 「QGIS の画面」): its title, ひと目で, the 諸元 of what it is about
side by side and its text (core/knowledge html_of), with its pictures put in as they are read; and a picture larger, with what
is known of it. Nothing here asks the server (ui/knowledge_window.py does).
"""
from __future__ import annotations

import html
import time
from typing import Any, Mapping, Optional, Sequence

from qgis.PyQt.QtCore import QCoreApplication, QSize, Qt, QTimer, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QColor, QImage, QPixmap, QTextDocument
from qgis.PyQt.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QTextBrowser, QVBoxLayout

from . import theme
from ..core import classification, time_display
from ..core.knowledge.api import ARTICLE, BOTH, FIGURE, figures_of, html_of
from .docks import plain_label, plain_tip
from .fit import fit_text

#: The colours of a table's lines and head, ひと目で and the 注意の枠, a picture not read yet: in a light QGIS, in a dark one.
LIGHT_COLOURS = {"line": "#c5cbd3", "head": "#eef1f5", "strip": "#eff5ff", "muted": "#64748b", "wait": "#e2e8f0", "orange": "#b45309",
                 "tones": {"note": "#eef4ff", "warning": "#fff6e5"}}
DARK_COLOURS = {"line": "#475569", "head": "#273244", "strip": "#172a4d", "muted": "#94a3b8", "wait": "#334155", "orange": "#fbbf24",
                "tones": {"note": "#172a4d", "warning": "#3a2c12"}}
#: A picture's width among the text (px): two a row, as the window is wide, between these.
PICTURE_LEAST, PICTURE_MOST = 140, 360
#: 「もう一度読む」.
RETRY = "retry:"


def tr(text: str) -> str:
    return QCoreApplication.translate("Knowledge", text)


def colours() -> dict[str, Any]:
    return DARK_COLOURS if theme.is_dark() else LIGHT_COLOURS


def level_of(label: QLabel, value: str, table: str = "TBL_KNOWLEDGE") -> QLabel:
    """A label as an article's (a picture's) 機密区分 in the settings' colour; hidden without one to show."""
    level = classification.current().of_item(table, value)
    shown = level is not None and level.shown
    label.setVisible(shown)
    if shown:
        label.setText(level.name)
        label.setToolTip(plain_tip(f"{tr('機密区分')}: {level.line}"))
        theme.tint(label, f"QLabel {{ background: {level.color}; color: {level.ink}; border-radius: 4px; padding: 2px 8px; font-weight: bold; }}", badge=True)
    return label


def table_html(compared: Mapping[str, Any], c: Mapping[str, Any]) -> str:
    """The 諸元 side by side (Classes.compared), as the text's own tables; of one class, a line."""
    names, rows = compared.get("names") or [], compared.get("rows") or []
    if not rows:
        return ""
    esc = html.escape
    if len(names) == 1:
        return f'<p style="color: {c["muted"]};">{esc(tr("諸元"))} {esc(names[0])}: {esc("・".join(f"{n} {texts[0]}" for n, texts in rows))}</p>'
    head = "".join(f'<th align="left" bgcolor="{c["head"]}">{esc(t)}</th>' for t in [tr("諸元"), *names])
    body = "".join("<tr>" + "".join(f"<td>{esc(t)}</td>" for t in [n, *texts]) + "</tr>" for n, texts in rows)
    return (f'<table border="1" cellspacing="0" cellpadding="5" style="border-collapse: collapse; border-color: {c["line"]};" width="100%">'
            f"<tr>{head}</tr>{body}</table>")


class ArticleView(QTextBrowser):
    #: A link pressed: to another article, a picture, a page of the web; 「もう一度読む」.
    article_asked = pyqtSignal(str)
    figure_asked = pyqtSignal(str)
    web_asked = pyqtSignal(QUrl)
    retry_asked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setOpenLinks(False)
        self.document().setDocumentMargin(10)
        self.anchorClicked.connect(self._pressed)
        self.article: Optional[dict[str, Any]] = None
        self.compared: Mapping[str, Any] = {}
        #: The pictures read (None: could not be), and as drawn now (their width with them).
        self.pictures: dict[str, Optional[QImage]] = {}
        self._drawn: dict[tuple[str, int], QImage] = {}
        self._width = 0
        #: The window made wider or narrower: the pictures as wide as they fit, once it stays.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(150)
        self._later.timeout.connect(self._resized)

    # ---- shown ---------------------------------------------------------------------------------------

    def show_article(self, article: dict[str, Any], compared: Mapping[str, Any]) -> None:
        """An article with its text; `compared`: the 諸元 of what it is about (Classes.compared)."""
        self.article, self.compared = article, compared
        self._drawn.clear()
        self._draw()
        self.verticalScrollBar().setValue(0)

    def say(self, text: str, title: str = "", again: bool = False) -> None:
        """No article: why (`again`: with 「もう一度読む」)."""
        self.article = None
        c = colours()
        head = f"<h2>{html.escape(title)}</h2>" if title else ""
        retry = f' <a href="{RETRY}">{html.escape(tr("もう一度読む"))}</a>' if again else ""
        self.setHtml(f'{head}<p style="color: {c["muted"]};">{html.escape(text)}{retry}</p>')

    def put_picture(self, i: str, picture: Optional[QImage]) -> None:
        """A picture read (None: it could not be): put in its place, the text staying where it is read."""
        self.pictures[i] = picture
        if self.article is not None and i in figures_of(self.article["body"]):
            self._drawn = {k: v for k, v in self._drawn.items() if k[0] != i}
            at = self.verticalScrollBar().value()
            self._draw()
            self.verticalScrollBar().setValue(at)

    def _draw(self) -> None:
        a, c = self.article, colours()
        if a is None:
            return
        self._width = min(max((self.viewport().width() - 60) // 2, PICTURE_LEAST), PICTURE_MOST)
        notes = [tr("しまった記事（一覧には出ない）")] if a.get("archived") else []
        if a.get("reviewAt") and a["reviewAt"] < time.time() * 1000:
            notes.append(tr("見直しの時期（{d}）を過ぎている").format(d=time_display.text(a["reviewAt"], "%Y-%m-%d")))
        parts = [f"<h2>{html.escape(a['title'])}</h2>"]
        parts += [f'<p style="color: {c["orange"]};">{html.escape(n)}</p>' for n in notes]
        if a.get("summary"):
            parts.append(f'<table width="100%" cellpadding="8" cellspacing="0" bgcolor="{c["strip"]}"><tr><td>{html.escape(a["summary"])}</td></tr></table>')
        parts.append(table_html(self.compared, c))
        parts.append(html_of(a["body"], self._address, self._width, c["line"], c["head"], c["tones"]))
        self.document().setDefaultStyleSheet("h2 { margin: 4px 0 6px 0; } h3 { margin: 14px 0 4px 0; } h4 { margin: 10px 0 2px 0; } p { margin: 4px 0; }")
        self.setHtml("".join(p for p in parts if p))

    def _address(self, i: str) -> Optional[str]:
        """The address a picture is asked by (None: it could not be read, its 説明 stands alone)."""
        return f"{FIGURE}{i}" if i not in self.pictures or self.pictures[i] is not None else None

    def loadResource(self, kind: int, url: QUrl) -> Any:  # noqa: N802 (Qt's name)
        """The pictures as they are drawn, each made smaller once and well (Qt's own is coarse); nothing else is ever read."""
        text = url.toString()
        if kind != int(QTextDocument.ResourceType.ImageResource) or not text.startswith(FIGURE):
            return None
        i = text[len(FIGURE):]
        key = (i, self._width)
        if key not in self._drawn:
            self._drawn[key] = self._fitted(self.pictures.get(i))
        return self._drawn[key]

    def _fitted(self, picture: Optional[QImage]) -> QImage:
        ratio = self.devicePixelRatioF()
        width = max(round(self._width * ratio), 1)
        if picture is None:
            out = QImage(QSize(width, width), QImage.Format.Format_RGB32)  # (most are cut square from an image)
            out.fill(QColor(colours()["wait"]))
        else:
            out = picture.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
        out.setDevicePixelRatio(ratio)
        return out

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        if self.article is not None and figures_of(self.article["body"]):
            self._later.start()

    def _resized(self) -> None:
        if self.article is not None and min(max((self.viewport().width() - 60) // 2, PICTURE_LEAST), PICTURE_MOST) != self._width:
            at = self.verticalScrollBar().value()
            self._drawn.clear()
            self._draw()
            self.verticalScrollBar().setValue(at)

    def _pressed(self, url: QUrl) -> None:
        text = url.toString()
        if text.startswith(ARTICLE):
            self.article_asked.emit(text[len(ARTICLE):])
        elif text.startswith(FIGURE):
            self.figure_asked.emit(text[len(FIGURE):])
        elif text.startswith(RETRY):
            self.retry_asked.emit()
        elif url.scheme() in ("https", "http"):
            self.web_asked.emit(url)


def figure_lines(row: Optional[Mapping[str, Any]]) -> list[str]:
    """What is known of a picture: where it is from and what of."""
    r = row or {}
    seen = "・".join(t for t in (time_display.text(r.get("imageTime")), r.get("satellite") or "", r.get("sensorType") or "", r.get("place") or "") if t)
    return [t for t in (seen, r.get("kind") or "") if t]


class FigureWindow(QDialog):
    """A picture as large as the window, with what is known of it; of a record's, 「記録を開く」."""

    record_asked = pyqtSignal(str)

    def __init__(self, picture: QImage, caption: str, row: Optional[Mapping[str, Any]], records: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle(caption or tr("写真"))
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.picture = QPixmap.fromImage(picture)
        self.obs = (row or {}).get("obs") or ""
        box = QVBoxLayout(self)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(240, 180)
        box.addWidget(self.image, 1)
        self.words = plain_label(QLabel("\n".join([*([caption] if caption else []), *figure_lines(row)])))
        self.words.setWordWrap(True)
        self.words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.words)
        line = QHBoxLayout()
        self.level = level_of(plain_label(QLabel()), (row or {}).get("level") or "", "TBL_KNOWLEDGE_FIGURE")
        line.addWidget(self.level)
        line.addStretch(1)
        self.record_button = QPushButton(tr("記録を開く"))
        self.record_button.setToolTip(tr("この写真の観測記録と画像を QGIS で開く"))
        self.record_button.setAutoDefault(False)
        self.record_button.setVisible(bool(self.obs) and records)
        self.record_button.clicked.connect(lambda _on=False: self.record_asked.emit(self.obs))
        line.addWidget(self.record_button)
        close = QPushButton(tr("閉じる"))
        close.clicked.connect(self.close)
        line.addWidget(close)
        box.addLayout(line)
        fit_text(self)
        room = (self.screen() if hasattr(self, "screen") else parent.screen()).availableGeometry().size()
        self.resize(self.picture.size().scaled(min(900, int(room.width() * 0.7)), min(700, int(room.height() * 0.7)), Qt.AspectRatioMode.KeepAspectRatio)
                    .expandedTo(QSize(420, 320)))

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        ratio = self.devicePixelRatioF()
        shown = self.picture.scaled(self.image.size() * ratio, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        shown.setDevicePixelRatio(ratio)
        self.image.setPixmap(shown)


def why_text(hit: Mapping[str, str], kind: str, both: str = "") -> str:
    """Why an article is offered, at the right of its line: 「候補の 2 つを比較」, the class or the individual, 「上の分類: 護衛艦」."""
    leaf = hit["name"].split(" > ")[-1]
    said = {"BOTH": both or tr("2 つを比較"), "ABOVE": tr("上の分類: {c}").format(c=leaf), "": tr("共通") if not leaf else leaf}.get(hit["why"], leaf)
    return f"{kind}・{said}" if kind else said


def to_tell(port: Any, kinds: Sequence[str]) -> list[dict[str, Any]]:
    """The 見分け方 for the right class and what it was taken for: one that compares them, then those of the right one ([] without ナレッジ)."""
    if port is None or not port.usable or not any(kinds):
        return []
    shelf, wanted = port.shelf, [k for k in dict.fromkeys(kinds) if k]
    hits = shelf.fitting(wanted)
    order = [*(h["article"] for h in hits if h["why"] == BOTH), *(h["article"] for h in shelf.fitting(wanted[:1])), *(h["article"] for h in hits)]
    found = (shelf.article(i) for i in dict.fromkeys(order))
    return [a for a in found if a is not None and a["kind"] == "IDENTIFY"]


def links_html(articles: Sequence[Mapping[str, Any]], most: int = 3) -> str:
    """Articles as links in a line of a RichText label."""
    return "・".join(link_html(a["id"], a["title"]) for a in articles[:most])


def link_html(article: str, title: str) -> str:
    """An article as a link of a RichText label (linkActivated gives `knowledge:KN-…`: article_of)."""
    return f'<a href="{ARTICLE}{html.escape(article)}">{html.escape(title)}</a>'


def article_of(link: str) -> str:
    """The article's ID of a link pressed ("": another link)."""
    return link[len(ARTICLE):] if link.startswith(ARTICLE) else ""


__all__ = ["ArticleView", "FigureWindow", "article_of", "colours", "figure_lines", "level_of", "link_html", "links_html", "table_html", "to_tell",
           "tr", "why_text"]
