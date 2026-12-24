"""
A list to pick from that narrows as one types (tsudo 2026-12-02: 「かなり量が
多い個体があるとき、その他でまとめられると選べないんだけど」).

The record form shows a class's known individuals as buttons, at most
MEMBER_CHIPS_MAX of them; the rest were only counted (「ほか n」) and could
be had only by typing the name in 「対象物」. `PickList` is the list that
「ほか n ▾」 opens under itself: a field on top (its focus at once) and the
items under it, narrowed by every word typed (width, case and katakana /
hiragana aside), those that start with it first. ↑↓ (and Page Up / Page Down)
move in the list while typing, Enter or a click picks, Esc or a click
elsewhere closes. Each item can have a note in a second, dimmer column (the
individual's class when it is not the kind chosen).

`SearchCombo` is a drop-down whose list is a PickList: a level with more than
KIND_CHIPS_MAX classes (ui/kind_levels.py) looks as before and is typed into
once open. A pick is the drop-down's own `activated`.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QPoint, Qt
from qgis.PyQt.QtGui import QPalette
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFrame, QHeaderView, QLabel, QLineEdit, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from . import theme
from .docks import plain_tip

#: The list's rows shown at once (more scroll).
ROWS_SHOWN = 14


def fold(text: str) -> str:
    """How the typed words and the items are compared: width and case folded (NFKC, lower), katakana as hiragana."""
    t = unicodedata.normalize("NFKC", text or "").lower()
    return re.sub("[ァ-ヶ]", lambda m: chr(ord(m[0]) - 0x60), t)


@dataclass
class PickItem:
    """One choice: what the list shows, what a pick gives, the other words it is found by, a dimmer note after it."""

    text: str
    value: Any = None
    keys: Sequence[str] = ()
    note: str = ""
    tip: str = ""

    def words(self) -> list[str]:
        return [fold(w) for w in (self.text, *self.keys, self.note) if w]


def narrowed_at(words_of: Sequence[Sequence[str]], typed: str) -> list[int]:
    """Which items (by their folded words, PickItem.words) hold every word of `typed`, in any of theirs: those with a
    word starting with the first typed word first, each group in the items' order."""
    words = fold(typed).split()
    if not words:
        return list(range(len(words_of)))
    hits = [i for i, ks in enumerate(words_of) if all(any(w in k for k in ks) for w in words)]
    first = [i for i in hits if any(k.startswith(words[0]) for k in words_of[i])]
    taken = set(first)
    return first + [i for i in hits if i not in taken]


def narrowed(items: Sequence[PickItem], typed: str) -> list[PickItem]:
    """The items `typed` finds, in the list's order (narrowed_at)."""
    return [items[i] for i in narrowed_at([i.words() for i in items], typed)]


class PickList(QFrame):
    """The list with a field to narrow it, as a pop-up under a widget (`open_under`); `run(value)` on a pick."""

    def __init__(self, items: Sequence[PickItem], run: Callable[[Any], None], parent: Optional[QWidget] = None,
                 hint: str = "", current: Any = None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.items = list(items)
        self._words = [i.words() for i in self.items]
        self.run = run
        self.current = current
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self.field = QLineEdit()
        self.field.setPlaceholderText(hint or self.tr("名前で絞り込み"))
        self.field.setClearButtonEnabled(True)
        self.field.installEventFilter(self)
        self.field.textChanged.connect(self._narrow)
        layout.addWidget(self.field)
        self.view = QTreeWidget()
        self.view.setColumnCount(2)
        self.view.setHeaderHidden(True)
        self.view.setRootIsDecorated(False)
        self.view.setUniformRowHeights(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.view.header().setStretchLastSection(True)
        self.view.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.view.itemClicked.connect(lambda row, _col: self._pick(row))
        layout.addWidget(self.view)
        self.count = QLabel()
        theme.tint(self.count, "color: #6b7280;")
        layout.addWidget(self.count)
        self._narrow("")

    # ---- the list ------------------------------------------------------------------------------------------------

    def _narrow(self, typed: str) -> None:
        self.view.clear()
        dim = self.palette().color(QPalette.ColorGroup.Active, QPalette.ColorRole.PlaceholderText)
        chosen = None
        for at in narrowed_at(self._words, typed):
            item = self.items[at]
            row = QTreeWidgetItem([item.text, item.note])
            row.setData(0, Qt.ItemDataRole.UserRole, at)
            row.setForeground(1, dim)
            if item.tip:
                row.setToolTip(0, plain_tip(item.tip))
                row.setToolTip(1, plain_tip(item.tip))
            if self.current is not None and item.value == self.current:
                font = row.font(0)
                font.setBold(True)
                row.setFont(0, font)
                chosen = row
            self.view.addTopLevelItem(row)
        shown = self.view.topLevelItemCount()
        # The chosen one while nothing is typed, else the first found: Enter picks it.
        first = chosen if chosen is not None and not typed.strip() else self.view.topLevelItem(0)
        if first is not None:
            self.view.setCurrentItem(first)
            self.view.scrollToItem(first, QAbstractItemView.ScrollHint.PositionAtCenter)
        if not shown:
            self.count.setText(self.tr("該当なし（全 {all} 件）").format(all=len(self.items)))
        elif shown == len(self.items):
            self.count.setText(self.tr("全 {all} 件").format(all=len(self.items)))
        else:
            self.count.setText(self.tr("{n} / {all} 件").format(n=shown, all=len(self.items)))

    def shown(self) -> list[str]:
        """The items' texts in the list now (for tests and scripts)."""
        return [self.view.topLevelItem(i).text(0) for i in range(self.view.topLevelItemCount())]

    def type(self, text: str) -> None:
        """Types into the field (for tests and scripts)."""
        self.field.setText(text)

    def choose(self, text: str) -> None:
        """Picks the shown item with that text (for tests and scripts)."""
        [row] = [self.view.topLevelItem(i) for i in range(self.view.topLevelItemCount()) if self.view.topLevelItem(i).text(0) == text]
        self._pick(row)

    def _pick(self, row: Optional[QTreeWidgetItem]) -> None:
        if row is None:
            return
        item = self.items[row.data(0, Qt.ItemDataRole.UserRole)]
        # Closed first: the pick may draw again what the list was opened from.
        self.close()
        self.run(item.value)

    # ---- keys: typed in the field, moving in the list -----------------------------------------------------------

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        if obj is self.field and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._pick(self.view.currentItem())
                return True
            if key == Qt.Key.Key_Escape:
                self.close()
                return True
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
                QApplication.sendEvent(self.view, event)
                return True
        return super().eventFilter(obj, event)

    # ---- where it opens -----------------------------------------------------------------------------------------

    def open_under(self, anchor: QWidget) -> None:
        """Shown under `anchor` (above it when the screen has no room below), at least as wide as it, the field focused."""
        fm = self.view.fontMetrics()
        texts = max((fm.horizontalAdvance(i.text) for i in self.items), default=0)
        notes = max((fm.horizontalAdvance(i.note) for i in self.items), default=0)
        row = max(fm.height() + 4, self.view.sizeHintForRow(0) if self.view.topLevelItemCount() else 0)
        width = max(anchor.width(), 280, texts + notes + 60)
        rows = min(max(len(self.items), 1), ROWS_SHOWN)
        height = self.field.sizeHint().height() + self.count.sizeHint().height() + rows * row + 24
        screen = anchor.screen() if hasattr(anchor, "screen") else None
        area = screen.availableGeometry() if screen is not None else QApplication.primaryScreen().availableGeometry()
        width = min(width, area.width())
        below = anchor.mapToGlobal(QPoint(0, anchor.height()))
        left = max(area.left(), min(below.x(), area.right() + 1 - width))
        top = below.y()
        if top + height > area.bottom() + 1:
            above = anchor.mapToGlobal(QPoint(0, 0)).y() - height
            top = above if above >= area.top() else max(area.top(), area.bottom() + 1 - height)
        self.setGeometry(left, top, width, height)
        self.show()
        self.raise_()
        self.activateWindow()
        self.field.setFocus(Qt.FocusReason.PopupFocusReason)


class SearchCombo(QComboBox):
    """A drop-down whose list narrows as one types in it (a PickList); a pick is `activated` as with Qt's list."""

    def __init__(self, hint: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.hint = hint
        #: The list open, or last opened (Qt deletes it a moment after it closes: `hidePopup`).
        self.pick_list: Optional[PickList] = None

    def showPopup(self) -> None:  # noqa: N802 (Qt's name)
        items = [PickItem(self.itemText(i), i, tip=self.itemData(i, Qt.ItemDataRole.ToolTipRole) or "") for i in range(self.count())]
        self.pick_list = PickList(items, self._picked, self.window(), self.hint, self.currentIndex())
        self.pick_list.open_under(self)

    def hidePopup(self) -> None:  # noqa: N802 (Qt's name)
        # Qt calls this each time the drop-down is hidden too (its row drawn again: 「組織」 changed), long after a list
        # once opened was closed and deleted (tsudo 2026-12-25: a Python error on narrowing to an organisation).
        if self.pick_list is not None and not sip.isdeleted(self.pick_list) and self.pick_list.isVisible():
            self.pick_list.close()
        super().hidePopup()

    def _picked(self, index: int) -> None:
        self.setCurrentIndex(index)
        self.activated.emit(index)
