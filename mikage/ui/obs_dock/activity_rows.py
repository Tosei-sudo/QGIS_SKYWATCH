"""
記録フォームの活動のボタン: a row per heading of the class's activities (停止・移動・作業…, tsudo 2026-12-25, card 「A 見出しで
分ける」; core/obs/activities.py), then 「手入力」, the words records have used that the class does not name. Activities without
a heading are a row across, as all were before. Every one is a button; the first ones have a key (1–9) and show its number.

Drawn again only when the rows change: a click, or a word typed in 「活動」, only presses another button.
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QGridLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from ...core.obs.api import ActivityRow
from ...qgis_io.closing import delete_later
from ..docks import plain_tip
from ..flow_layout import FlowLayout, show_now
from ..form_section import Hue
from ..kind_levels import chip_button, level_line

#: The activities with a key (1–9, ui/observation_dock.py): the first ones; the rest are buttons only.
ACTIVITY_KEYS = 9


class ActivityRows(QWidget):
    """The rows; `pick(word)` on a click."""

    def __init__(self, pick: Callable[[str], None], parent: Optional[QWidget] = None, hue: Optional[Hue] = None):
        super().__init__(parent)
        #: The colour of the chosen one (ui/form_section.py).
        self.hue = hue
        self._pick = pick
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.box: Optional[QWidget] = None
        self.grid: Optional[QGridLayout] = None
        self.drawn: Optional[list[ActivityRow]] = None
        self._buttons: list[tuple[str, QToolButton]] = []
        self._captions: list[QLabel] = []
        self._room = 0

    def render(self, rows: list[ActivityRow], chosen: str) -> None:
        """The rows shown, `chosen` pressed."""
        if rows != self.drawn:
            self._draw(rows)
        for word, b in self._buttons:
            b.setChecked(word == chosen)

    def _draw(self, rows: list[ActivityRow]) -> None:
        if self.box is not None:
            # As KindLevels.clear: hidden first (a showing Qt has queued would make it a window), deleted later (a click on
            # one of its buttons may be being handled).
            self.box.hide()
            self.box.setParent(None)
            delete_later(self.box)
        self.box = QWidget()
        self.grid = QGridLayout(self.box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setColumnStretch(1, 1)
        self.layout().addWidget(self.box)
        show_now(self.box, self)
        self.drawn, self._buttons, self._captions = list(rows), [], []
        at = 0
        for row in rows:
            if at:
                line = level_line()
                self.grid.addWidget(line, at, 0, 1, 2)
                show_now(line, self.box)
                at += 1
            chips = QWidget()
            flow = FlowLayout(chips)
            for word in row.words:
                n = len(self._buttons) + 1
                text, tip = (f"{n} {word}", f"{word}（{n}）") if n <= ACTIVITY_KEYS else (word, word)
                b = chip_button(text, tip, lambda word=word: self._pick(word), hue=self.hue)
                flow.addWidget(b)
                self._buttons.append((word, b))
            heading = self.tr("手入力") if row.extra else row.heading
            if heading:
                caption = QLabel(f"{heading}:")
                caption.setTextFormat(Qt.TextFormat.PlainText)
                caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
                if row.extra:
                    caption.setToolTip(plain_tip(self.tr("分類の「活動」に未登録で、記録に使用した言葉。分類体系の編集で「活動」に追加すると上に表示")))
                self.grid.addWidget(caption, at, 0)
                self._captions.append(caption)
                show_now(caption, self.box)
                self.grid.addWidget(chips, at, 1)
            else:
                self.grid.addWidget(chips, at, 0, 1, 2)
            show_now(chips, self.box)
            at += 1
        self.line_up(self._room)

    def line_up(self, room: int) -> None:
        """The headings' column at least `room` wide: the buttons start where the kind's do (KindLevels.caption_room)."""
        self._room = room
        if self.grid is not None:
            self.grid.setColumnMinimumWidth(0, room if self._captions else 0)

    def captions_width(self) -> int:
        """The width of the headings' column (`line_up`'s, or the widest heading's)."""
        return max([self._room, *(c.sizeHint().width() for c in self._captions)])

    def words(self) -> list[str]:
        """The activities shown, in their order (the first ones have the keys)."""
        return [w for w, _b in self._buttons]

    def buttons(self) -> list[QToolButton]:
        """Their buttons (for tests and scripts)."""
        return [b for _w, b in self._buttons]

    def captions(self) -> list[str]:
        """The headings shown (for tests and scripts)."""
        return [c.text().rstrip(":") for c in self._captions]
