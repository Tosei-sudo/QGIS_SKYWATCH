"""
画面の一部をしまう枠 (tsudo, 2026-11-28: ニールセンの 10 原則の点検 5・15「詳細条件がチェック・▶・「詳細」と
3 通り」「閉じた枠が中身のない灰色の枠に見える」を直す): every part of a dock or a dialog kept behind its
heading is this one kind, QGIS's own collapsible group (▶ to open, ▼ to close), closed at first.

* What is in it works whether it is open or closed: closing only hides it. A part that holds conditions
  says in its closed heading those that are set (`set_summary`: 「詳細条件（角度 20° まで・SAR）」), so a
  condition never works out of sight.
* Closed, it is its heading only (a line, no empty frame), as high as its text needs (tsudo 2026-11-30:
  「詳細の折りたたみUI、若干文字見切れてない？」: QGIS gave the closed group the height of one line of its
  font, but draws the title a pixel lower, so the foot of 「詳細条件」 was cut off). Also before it is first
  shown (2026-11-30, 全画面の見た目の点検: QGIS hides the widgets of a closed group only on its first show, so
  a window laid out before then was as high as with the part open, and empty below its heading).
* A heading wider than the part (a long 「（…）」 at a narrow dock) is shortened with 「…」 and said whole in its
  tooltip; what is set never makes the dock wider (QGroupBox asks for its whole title's width).
* `remember`: open or closed kept per user (QgsSettings `mikage/folds/<remember>`), as it was left.

QGIS hides the group's own children when it closes and shows them all again when it opens, so a
part that hides some of its rows itself (by role, by the settings file) keeps them in `body`, the
group's only child: those rows stay as the part left them. QGIS also ignores an opening or closing
while the group is hidden once it has been shown (its dock behind another): `set_open` keeps it for
the next show.
"""
from __future__ import annotations

from typing import Optional

from qgis.gui import QgsCollapsibleGroupBox
from qgis.PyQt.QtCore import QEvent, QRect, QSize, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QVBoxLayout, QWidget

from ..qgis_io import qsettings


def _key(remember: str) -> str:
    return f"folds/{remember}"


#: Pixels below the title's line while closed (the foot of a fallback font's glyphs, the ▶).
BELOW_TITLE = 3
#: Pixels right of the title (QgsCollapsibleGroupBox's own margin-right).
RIGHT_OF_TITLE = 5


class Fold(QgsCollapsibleGroupBox):
    """A part behind its heading: closed at first (or as the user left it, `remember`), its widgets in `body`."""

    #: Opened (True) or closed (False), by the user or the code.
    opened = pyqtSignal(bool)

    def __init__(self, title: str, remember: str = "", parent: Optional[QWidget] = None):
        super().__init__(title, parent)
        # QGIS's own keeping needs an object name and keeps it per window; this keeps it per user instead.
        self.setSaveCollapsedState(False)
        self.setSaveCheckedState(False)
        self._title = title
        self._summary = ""
        #: The tooltip this set while the heading is shortened ("" none).
        self._tip = ""
        self._remember = remember
        #: Opened or closed while hidden: put on screen when it is shown next.
        self._pending: Optional[bool] = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 2, 6, 4)
        #: The widgets of the part: lay them out in its layout (`body.setLayout`, or `QFormLayout(fold.body)`).
        self.body = QWidget(self)
        outer.addWidget(self.body)
        self.setCollapsed(not self._kept_open())
        self.collapsedStateChanged.connect(self._changed)

    def _kept_open(self) -> bool:
        if not self._remember:
            return False
        return qsettings.value(_key(self._remember), "0") in ("1", 1, True, "true")

    def is_open(self) -> bool:
        return not self.isCollapsed()

    def set_open(self, on: bool) -> None:
        on = bool(on)
        if self.isVisible():
            self._pending = None
            if self.isCollapsed() == on:
                self.setCollapsed(not on)
            return
        if self.isCollapsed() != on:
            return
        self.setCollapsed(not on)
        self._pending = on
        self._changed(not on)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        if self._pending is not None:
            on, self._pending = self._pending, None
            # Already its state: this only lays it out as that (QGIS skipped it while hidden).
            self.setCollapsed(not on)
        self._fit_closed()
        self._show_title()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().resizeEvent(event)
        self._show_title()

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit_closed()
            self._show_title()
            self.updateGeometry()

    def title_rect(self) -> QRect:
        """Where the style draws the title (QGIS moves it right of the ▶ and a pixel or so down)."""
        return self.titleRect()

    def closed_height(self) -> int:
        """The height of the closed heading: the title's line (the highest of the fonts its text is drawn in) and a little below it."""
        metrics = self.fontMetrics()
        line = max(metrics.height(), metrics.boundingRect(self.title()).height())
        return self.title_rect().top() + line + BELOW_TITLE

    def _heading_width(self) -> int:
        """The narrowest the heading may be: its name, and 「（…）」 while something set is said in it."""
        name = self._title + ("（…）" if self._summary and self.isCollapsed() else "")
        return self.title_rect().left() + self.fontMetrics().horizontalAdvance(name) + RIGHT_OF_TITLE

    def _fit_closed(self) -> None:
        # QGIS keeps a closed group at most a little below its title; a font with taller glyphs than its line needs more.
        if self.isCollapsed() and self.isVisible() and self.maximumHeight() < self.closed_height():
            self.setMaximumHeight(self.closed_height())

    def _closed_hint(self, height: int) -> int:
        """
        The height a closed part asks for: its heading. Until it is first shown QGIS has not hidden its widgets
        yet (it only does on the first show), so Qt's own hint is still that of the open part: a window or dock
        laid out before then got the open part's height, left empty below the heading.
        """
        if self.body.isHidden():
            return max(height, self.closed_height())
        return self.closed_height()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        hint = super().minimumSizeHint()
        layout = self.layout()
        inside = layout.totalMinimumSize().width() if layout is not None and not self.isCollapsed() else 0
        height = self._closed_hint(hint.height()) if self.isCollapsed() else hint.height()
        return QSize(max(inside, self._heading_width()), height)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        hint = super().sizeHint()
        if self.isCollapsed():
            hint.setHeight(self._closed_hint(hint.height()))
        return hint

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt's name)
        # Closed: its heading's height whatever the width (wrapped labels inside do not count).
        return not self.isCollapsed() and super().hasHeightForWidth()

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt's name)
        if self.isCollapsed():
            return self.sizeHint().height()
        return super().heightForWidth(width)

    def heading(self) -> str:
        """Its name without what is set inside (the title shows that too while it is closed)."""
        return self._title

    def full_title(self) -> str:
        """The heading as it would be shown whole: its name and, closed, what is set inside (「詳細条件（角度 20° まで）」)."""
        return self._title + (f"（{self._summary}）" if self._summary and self.isCollapsed() else "")

    def set_summary(self, text: str) -> None:
        """What is set inside, shown in the heading while it is closed ("" for nothing)."""
        self._summary = text
        self._show_title()

    def _show_title(self) -> None:
        whole = self.full_title()
        shown = whole
        if whole != self._title and self.isVisible():
            # Narrower than the whole heading: what is set shortened with 「…」 (the name stays whole).
            metrics = self.fontMetrics()
            room = self.width() - self.title_rect().left() - RIGHT_OF_TITLE
            if metrics.horizontalAdvance(whole) > room:
                rest = room - metrics.horizontalAdvance(self._title + "（）")
                said = metrics.elidedText(self._summary, Qt.TextElideMode.ElideRight, max(rest, 0))
                shown = self._title + f"（{said if said else '…'}）"
        if self.title() != shown:
            self.setTitle(shown)
        # The whole heading as its tooltip while shortened (a tooltip of its own, if any, is left as it is).
        tip = whole if shown != whole else ""
        if tip != self._tip and self.toolTip() in ("", self._tip):
            self.setToolTip(tip)
            self._tip = tip

    def _changed(self, collapsed: bool) -> None:
        if self._remember:
            qsettings.set_value(_key(self._remember), "0" if collapsed else "1")
        self._fit_closed()
        self._show_title()
        self.updateGeometry()
        self.opened.emit(not collapsed)
