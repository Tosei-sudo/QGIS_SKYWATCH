"""A text field of a few lines, as tall as what is written in it (分類体系の編集's 「活動」: a line per heading)."""
from __future__ import annotations

import math
from typing import Optional

from qgis.PyQt.QtCore import QRect, Qt
from qgis.PyQt.QtWidgets import QPlainTextEdit, QSizePolicy, QWidget

#: The most lines shown at once; the rest is scrolled to.
LINES_MAX = 10


class LinesEdit(QPlainTextEdit):
    """As tall as its lines (or, empty, its placeholder's) at its width, one to LINES_MAX; Tab goes to the next field."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setTabChangesFocus(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.textChanged.connect(self._fit)
        self._fit()

    def setPlaceholderText(self, text: str) -> None:  # noqa: N802 (Qt's name)
        super().setPlaceholderText(text)
        self._fit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        line = self.fontMetrics().lineSpacing()
        if self.toPlainText():
            # As laid out (the wrapped lines counted): Japanese taken from another font makes a line higher than the font's.
            high, block = 0, self.document().firstBlock()
            while block.isValid():
                high += self.blockBoundingRect(block).height()
                block = block.next()
        else:
            room = self.viewport().width() - 2 * int(self.document().documentMargin())
            flags = Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextWrapAnywhere
            high = self.fontMetrics().boundingRect(QRect(0, 0, max(room, 1), 100_000), int(flags), self.placeholderText()).height()
        most = LINES_MAX * line
        # No scroll bar while all of it is shown: it would take room from the lines, wrapping them once more.
        policy = Qt.ScrollBarPolicy.ScrollBarAsNeeded if high > most else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        if self.verticalScrollBarPolicy() != policy:
            self.setVerticalScrollBarPolicy(policy)
        height = math.ceil(min(max(high, line), most)) + 2 * int(self.document().documentMargin()) + 2 * self.frameWidth() + 2
        if self.minimumHeight() != height or self.maximumHeight() != height:
            self.setFixedHeight(height)
