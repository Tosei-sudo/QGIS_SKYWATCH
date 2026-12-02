"""
種別の段ごとのボタン: the classification's levels from 大分類 down, one row
each (the level's name, its choices, the chosen one pressed). A click picks at
that level; a click on the pressed one clears that level and the ones below.
A level with more than KIND_CHIPS_MAX choices is a drop-down instead. A kind
outside the classification still shows on its level.

Made for the record form (tsudo 2026-11-07, PR #46); the same rows are used by
the flow's 「このモノの詳細 ▸ 種別」 and 「一括編集」's 種別 (tsudo 2026-11-25:
「観測記録の流れの、種別を一気に直せる機能、あそこにツリー選択がほしい」).
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QComboBox, QFrame, QGridLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from ..core.obs.api import children_of, kind_of, level_name, path_of
from .flow_layout import FlowLayout

#: More choices than this at a level go in a drop-down instead of buttons.
KIND_CHIPS_MAX = 16


def kind_level_rows(taxa: Sequence, kind: str, only: Optional[Callable[[list], bool]] = None) -> list[tuple[str, list[str], str]]:
    """
    The rows for a kind: (the level's name, its choices, the chosen one or ""),
    from 大分類 down to the level below the kind's; with `only`, the choices
    whose paths it keeps (the form's 「組織」, core/obs/org_scope.py), the
    chosen one whatever it says.
    """
    taxa = list(taxa)
    path = path_of(kind)
    rows = []
    for d in range(len(path) + 1):
        choices = [t.path[-1] for t in children_of(taxa, path[:d]) if only is None or only(list(t.path))]
        chosen = path[d] if d < len(path) else ""
        if chosen and chosen not in choices:
            choices.append(chosen)
        if not choices:
            break
        name = level_name(taxa, path, d) or ("大分類" if d == 0 else f"第 {d + 1} 階層")
        rows.append((name, choices, chosen))
    return rows


def chip_button(text: str, tip: str, run: Callable, pressed: bool = False) -> QToolButton:
    """A button that stays pressed when chosen (a level's choice, an activity, an individual)."""
    b = QToolButton()
    b.setText(text)
    b.setToolTip(tip)
    b.setCheckable(True)
    b.setChecked(pressed)
    b.setAutoRaise(False)
    b.clicked.connect(lambda _on=False: run())
    return b


def level_line() -> QFrame:
    """The thin line between two levels."""
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFrameShadow(QFrame.Shadow.Plain)
    line.setFixedHeight(1)
    line.setStyleSheet("QFrame { border: none; background: palette(mid); }")
    return line


class KindLevels(QWidget):
    """
    The rows of a kind; `chosen` (the new path, [] when 大分類 is cleared) on a
    click. `render` draws them again. `set_head` puts a row of the caller's
    above 大分類 (the form's 「組織」, tsudo 2026-12-02: 「場所は、大分類の上に」),
    kept across drawings, its caption lined up with the levels'.
    """

    chosen = pyqtSignal(list)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        #: The row above the levels (set_head): never made again, so a drop-down in it stays as it is while the levels change.
        self.head = QWidget()
        self.head_grid = QGridLayout(self.head)
        self.head_grid.setContentsMargins(0, 0, 0, 0)
        self.head_grid.setColumnStretch(1, 1)
        self.head_caption: Optional[QLabel] = None
        #: The line under the head (shown while levels are under it).
        self.head_line = level_line()
        self.head.hide()
        outer.addWidget(self.head)
        #: The rows in a grid of their own, made again on each drawing.
        self.box: Optional[QWidget] = None
        self.grid: Optional[QGridLayout] = None
        #: The rows shown (the levels, and any added after them).
        self.rows = 0
        #: Each row's place in the grid (a thin line between two rows has a place of its own).
        self.row_at: list[int] = []
        self.captions: list[QLabel] = []
        #: The levels drawn (kind_level_rows), None when cleared.
        self.drawn: Optional[list] = None
        self.clear()

    def clear(self) -> None:
        if self.box is not None:
            # Off the widget at once (a click being handled may be on one of its buttons), deleted later.
            self.box.setParent(None)
            self.box.deleteLater()
        self.box = QWidget()
        self.grid = QGridLayout(self.box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setColumnStretch(1, 1)
        self.layout().addWidget(self.box)
        self.rows = 0
        self.row_at = []
        self.captions = []
        self.drawn = None
        self._line_up()

    @staticmethod
    def _caption(label: str) -> QLabel:
        caption = QLabel(f"{label}:")
        caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        return caption

    def add_row(self, label: str, widget: QWidget) -> None:
        """A row after the levels (the form's individuals); a thin line before it when it is not the first
        (tsudo 2026-12-02: 「改行されたりするとどこまでどの階層かわからなくなる」)."""
        at = self.row_at[-1] + 1 if self.row_at else 0
        if self.rows:
            self.grid.addWidget(level_line(), at, 0, 1, 2)
            at += 1
        caption = self._caption(label)
        self.grid.addWidget(caption, at, 0)
        self.grid.addWidget(widget, at, 1)
        self.captions.append(caption)
        self.row_at.append(at)
        self.rows += 1
        self._line_up()

    def set_head(self, label: str, widget: QWidget) -> None:
        """The row above the levels (once; `show_head` shows or hides it), a thin line under it as between the levels."""
        self.head_caption = self._caption(label)
        self.head_grid.addWidget(self.head_caption, 0, 0, Qt.AlignmentFlag.AlignVCenter)
        self.head_grid.addWidget(widget, 0, 1)
        self.head_grid.addWidget(self.head_line, 1, 0, 1, 2)
        self._line_up()

    def show_head(self, shown: bool) -> None:
        self.head.setVisible(shown and self.head_caption is not None)
        self._line_up()

    def head_shown(self) -> bool:
        """Whether the head row is shown (while this is)."""
        return self.head.isVisibleTo(self)

    def _line_up(self) -> None:
        """The captions of the head and of the levels as wide as the widest (one column, as one grid)."""
        if self.head_caption is None or self.grid is None:
            return
        width = max(c.sizeHint().width() for c in [self.head_caption, *self.captions])
        self.head_grid.setColumnMinimumWidth(0, width)
        self.grid.setColumnMinimumWidth(0, width)
        spacing = self.grid.horizontalSpacing()
        if spacing >= 0:
            self.head_grid.setHorizontalSpacing(spacing)
        # The line under the head, and the room after it, while levels are under it.
        self.head_line.setVisible(bool(self.rows))
        self.head_grid.setContentsMargins(0, 0, 0, max(self.grid.verticalSpacing(), 0) if self.rows else 0)

    def render(self, taxa: Sequence, kind: str, keep: bool = False, only: Optional[Callable[[list], bool]] = None) -> int:
        """Draws the rows of `kind` in the classification `taxa`; how many there are. With `keep`, rows the same as those
        drawn are left as they are (an open drop-down stays open while the dock draws again); with `only`, the
        classes it keeps (kind_level_rows)."""
        taxa = list(taxa)
        levels = kind_level_rows(taxa, kind, only)
        if keep and levels == self.drawn:
            return self.rows
        self.clear()
        self.drawn = levels
        path = path_of(kind)
        known = {kind_of(t.path) for t in taxa}
        for d, (name, choices, chosen) in enumerate(levels):
            up = path[:d]
            if len(choices) > KIND_CHIPS_MAX:
                combo = QComboBox()
                combo.addItem(self.tr("（指定なし）"), "")
                for c in choices:
                    combo.addItem(c, c)
                combo.setCurrentIndex(max(0, combo.findData(chosen)))
                combo.setToolTip(f"{name}の選択")
                combo.activated.connect(lambda i, combo=combo, up=up: self.chosen.emit(up + ([combo.itemData(i)] if combo.itemData(i) else [])))
                self.add_row(name, combo)
                continue
            chips = QWidget()
            flow = FlowLayout(chips)
            for c in choices:
                pressed = c == chosen
                outside = kind_of([*up, c]) not in known
                tip = (f"{name}の選択の解除" if pressed else f"{kind_of([*up, c])} を選択") + ("（分類体系にない）" if outside else "")
                flow.addWidget(chip_button(c, tip, lambda p=up + ([] if pressed else [c]): self.chosen.emit(p), pressed))
            self.add_row(name, chips)
        return self.rows

    def buttons(self) -> list[QToolButton]:
        """The level buttons shown (for tests and scripts; not the head's)."""
        return self.box.findChildren(QToolButton) if self.box is not None else []

    def press(self, text: str) -> None:
        """Clicks the shown button with that text, as a person would (for tests and scripts)."""
        [b] = [b for b in self.buttons() if b.text() == text]
        b.click()
