"""Why a list shows nothing, written in the list itself.

「一覧の中に理由を出す」 (tsudo 2026-12-28): the reason stood only in the status line at the dock's foot, which a
narrow or short dock hides. `EmptyNote(view)` is put on a table or a tree; `say(text)` gives the reason, which shows
while the list has no row and goes by itself once it has one. `why_empty` words the reasons, so that every list
says the same thing the same way (docs/features/screen.md「空の一覧」).
"""
from __future__ import annotations

from typing import Iterable

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from qgis.PyQt.QtWidgets import QAbstractItemView, QAbstractScrollArea, QLabel

from . import theme

#: From the list's edges to the words.
MARGIN = 8
#: Less than this of the list in sight: scrolled away, the words over the whole of it.
LEAST_WIDTH = 80
#: The list grows for a long reason up to this many lines (a server's message can be long; the status line has it whole).
MOST_LINES = 10
#: The code of 「オフライン中で控えなし」 (core/errors.py): reading again is of no use before the server is back.
OFFLINE = "E107"
PLACED_AGAIN = (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show, QEvent.Type.FontChange, QEvent.Type.StyleChange)


def _t(text: str) -> str:
    return QCoreApplication.translate("EmptyNote", text)


def why_empty(what: str, *, missing: str = "", read: bool = True, loading: bool = False, failure: str = "",
              total: int = 0, narrowed: Iterable[str] = (), none: str = "") -> str:
    """
    Why a list of `what` (「建物」「組織」) has no row, the first of these that holds: `missing` (not in the
    settings, said by the caller), not `read` yet (`loading`, or its `failure`), none of the `total` found
    by what it is `narrowed` by, or `none` at all (the caller's words on how to add the first).
    """
    if missing:
        return missing
    if not read:
        if loading:
            return _t("{what}を取得中…").format(what=what)
        if not failure:
            return _t("{what}は未取得（「最新を取得」で表示）").format(what=what)
        again = _t("接続の回復後に「最新を取得」") if OFFLINE in failure else _t("「最新を取得」で再取得")
        return _t("{what}の取得に失敗: {why}（{again}）").format(what=what, why=failure, again=again)
    if total:
        by = "・".join(n for n in narrowed if n)
        if by:
            return _t("該当する{what}なし（全 {n} 件）。絞り込み中: {by}").format(what=what, n=total, by=by)
        return _t("該当する{what}なし（全 {n} 件）").format(what=what, n=total)
    return none or _t("{what}の登録なし").format(what=what)


def quoted(words: str) -> str:
    """The words typed in a search box as `narrowed` names them, "" for none."""
    words = " ".join(words.split())
    return f"「{words}」" if words else ""


class EmptyNote(QLabel):
    """The reason over an empty table or tree. Clicks, the right-click and drops go to the list under it."""

    def __init__(self, view: QAbstractItemView):
        super().__init__(view)
        self.view = view
        #: The list's own least height, while it is made higher for the words; None otherwise.
        self._least: int | None = None
        #: What the list scrolls in (the dock's scroll area), once found.
        self._outer: QAbstractScrollArea | None = None
        self.setTextFormat(Qt.TextFormat.PlainText)  # names and servers' messages: never as HTML (docks.plain_label)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        theme.tint(self, "color: #6b7280;")
        self.hide()
        model = view.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset):
            signal.connect(self.follow)
        # On the view, not its viewport: a list scrolled sideways (its columns wider than it) would carry the words out of sight.
        view.viewport().installEventFilter(self)

    def say(self, text: str) -> None:
        """Why the list is empty now ("" for nothing said). Called each time the list is filled, whether it is empty or not."""
        # Kept only while empty: a list filled again is emptied first, and would grow for the words and shrink again each time.
        self.setText(text if self.view.model().rowCount() == 0 else "")
        self.follow()

    def shown_text(self) -> str:
        """What is read in the list: "" while it has rows."""
        return self.text() if not self.isHidden() else ""

    def follow(self, *_changed) -> None:
        """Shown while the list has no row."""
        if self._gone():
            return
        on = bool(self.text()) and self.view.model().rowCount() == 0
        if on == self.isHidden():
            self.setVisible(on)
        if on:
            self.raise_()
        if on or self._least is not None:
            self._place(on)

    def _gone(self) -> bool:
        """Whether the list is being taken down: a tree empties its rows then, and an error in a slot would end QGIS."""
        return sip.isdeleted(self) or sip.isdeleted(self.view)

    def _scrolled_in(self) -> QAbstractScrollArea | None:
        """The scroll area around the list (a dock's), followed from when the list is put in it."""
        outer = self._outer
        if outer is not None and not sip.isdeleted(outer) and outer.isAncestorOf(self.view):
            return outer
        outer = self.view.parentWidget()
        while outer is not None and not isinstance(outer, QAbstractScrollArea):
            outer = outer.parentWidget()
        self._outer = outer
        if outer is not None:
            outer.viewport().installEventFilter(self)
            outer.horizontalScrollBar().valueChanged.connect(self.follow)
        return outer

    def _room(self) -> QRect:
        """Where the words go: over the list's rows, across what of it is in sight (a narrow dock scrolls sideways and cuts it)."""
        port = self.view.viewport().geometry()
        left, right = port.left(), port.right()
        outer = self._scrolled_in()
        if outer is not None:
            seen = outer.viewport()
            at = self.view.mapTo(outer, QPoint(0, 0)).x() - seen.x()  # the list's left edge from the edge of what is in sight
            left, right = max(left, -at), min(right, seen.width() - 1 - at)
            if right - left < LEAST_WIDTH:  # scrolled out of sight sideways
                left, right = port.left(), port.right()
        return QRect(left + MARGIN, port.y() + MARGIN, max(1, right - left + 1 - 2 * MARGIN), max(1, port.height() - 2 * MARGIN))

    def _place(self, on: bool = True) -> None:
        """Over the list's rows, and the list high enough for the words (a short dock scrolls)."""
        need = min(self.heightForWidth(self._room().width()), MOST_LINES * self.fontMetrics().lineSpacing()) if on else 0
        around = max(0, self.view.height() - self.view.viewport().height())  # the headings, the frame and the scroll bar
        own = self.view.minimumHeight() if self._least is None else self._least
        least = need + 2 * MARGIN + around if on else 0
        if least > own:
            self._least = own
            if self.view.minimumHeight() != least:
                self.view.setMinimumHeight(least)
        elif self._least is not None:
            self._least = None
            self.view.setMinimumHeight(own)
        if on:
            self.setGeometry(self._room())  # asked again: a new least height has resized the list at once

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() in PLACED_AGAIN and not self._gone() and not self.isHidden():
            self._place()
        return False
