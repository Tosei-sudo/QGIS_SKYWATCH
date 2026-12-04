"""
A list's column of long texts made to fit the list's width (tsudo 2026-12-04: 「長い画像IDを、現在の幅にあわせて適切に
省略できる？」): the image catalog's 画像 ID.

The column is as wide as its texts while the other columns fit beside it in the list; else narrower, its texts cut
in the middle (「ABCD…WXYZ」: the start and the end of an image ID both say which it is), down to `MIN_CHARS`
characters. Fitted again as the list is made wider or narrower (a dock resized). A width the user drags the column to
is kept until the list is filled again (`fit()`). The whole text shows on the cell's tooltip (the model's).
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import QEvent, QObject, Qt
from qgis.PyQt.QtWidgets import QAbstractItemView, QHeaderView, QTableView, QTreeView

#: The narrowest the column is made (in characters of the list's font).
MIN_CHARS = 10


def header_of(view: QAbstractItemView) -> QHeaderView:
    return view.header() if isinstance(view, QTreeView) else view.horizontalHeader() if isinstance(view, QTableView) else None


class ElidedColumn(QObject):
    """Fits one column of a table or tree view (`column()`: its logical index, -1 for none) to the view's width."""

    def __init__(self, view: QAbstractItemView, column: Callable[[], int], parent: Optional[QObject] = None):
        super().__init__(parent or view)
        self.view = view
        self.column = column
        self.header = header_of(view)
        #: The column's width for its whole texts (as last made to fit its contents).
        self.full = 0
        #: The user dragged the column: its width kept until the list is filled again.
        self.user_width = False
        self._setting = False
        view.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        view.viewport().installEventFilter(self)
        self.header.sectionResized.connect(self._resized)

    def least(self) -> int:
        return self.view.fontMetrics().horizontalAdvance("0" * MIN_CHARS) + 12

    def fit(self) -> None:
        """The list filled again: the column as wide as its whole texts, or as the room the other columns leave."""
        column = self.column()
        self.user_width = False
        self.full = 0
        if 0 <= column < self.header.count():
            # As QHeaderView's resize to the contents: the cells' and the heading's.
            self.full = max(self.view.sizeHintForColumn(column), self.header.sectionSizeHint(column))
        self.apply()

    def apply(self) -> None:
        """The column made as wide as its texts, or as the room the other columns leave (not under `least()`)."""
        column = self.column()
        if column < 0 or self.user_width or not self.full or column >= self.header.count() or self.header.isSectionHidden(column):
            return
        others = sum(self.header.sectionSize(i) for i in range(self.header.count())
                     if i != column and not self.header.isSectionHidden(i))
        room = self.view.viewport().width() - others
        width = max(min(self.full, self.least()), min(self.full, room))
        if width != self.header.sectionSize(column):
            self._setting = True
            try:
                self.header.resizeSection(column, width)
            finally:
                self._setting = False

    def _resized(self, logical: int, _old: int, _new: int) -> None:
        if self._setting:
            return
        if logical == self.column():
            # Dragged by the user (or made to fit its contents again, then `fit()` follows).
            self.user_width = True
        else:
            # Another column wider or narrower (its texts read: 評価): the room is other.
            self.apply()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() == QEvent.Type.Resize:
            self.apply()
        return False


__all__ = ["ElidedColumn", "MIN_CHARS"]
