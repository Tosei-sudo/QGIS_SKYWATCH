"""
種別の段ごとのボタン: the classification's levels from 大分類 down, one row
each (the level's name, its choices, the chosen one pressed). A click picks at
that level; a click on the pressed one clears that level and the ones below.
A level with more than KIND_CHIPS_MAX choices is a drop-down instead, its list
narrowed by what is typed in it once open (ui/pick_list.py SearchCombo), unless
the person chose 「ボタン」 for 「分類の選択肢が多いとき」 (観測記録 ▸ 管理 ▸ 設定,
prefs kind_buttons). A kind outside the classification still shows on its level.

With `picking` (the record form's 候補の種別, tsudo 2026-12-10: Ctrl held or
「候補」 pressed), a click says that class instead (`candidate`), to add it to
the candidates or take it off; `mark` shows those (「？」 before the name).

Made for the record form (tsudo 2026-11-07, PR #46); the same rows are used by
the flow's 「この対象物の詳細 ▸ 種別」 and 「一括編集」's 種別 (tsudo 2026-11-25:
「観測記録の流れの、種別を一気に直せる機能、あそこにツリー選択がほしい」).
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import QSize, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from ..qgis_io.closing import delete_later
from . import theme
from ..core.obs.api import children_of, kind_of, level_name, path_of
from ..qgis_io.prefs import observations as obs_prefs
from .fit import VerticalScroll
from .flow_layout import FlowLayout, show_now
from .form_section import ChipButton, Hue
from .pick_list import SearchCombo
from .docks import plain_tip

#: More choices than this at a level go in a drop-down instead of buttons (「リスト」, prefs kind_buttons).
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


def level_captions(taxa: Sequence) -> set[str]:
    """
    Every caption the classification's rows can have (kind_level_rows: each
    level's name, else 大分類 / 第 n 階層; and what its individuals are
    called, Taxon.name_label), whichever kind is chosen.
    """
    taxa = list(taxa)
    by = {tuple(t.path): t for t in taxa}
    parents = {tuple(t.path[:-1]) for t in taxa}
    out = {"大分類"} if taxa else set()
    for t in taxa:
        path = tuple(t.path)
        # The rows down to the class's own, and the one under it when it has classes below.
        for depth in range(len(path) + (1 if path in parents else 0)):
            name = ""
            for d in range(min(len(path), depth + 1), 0, -1):
                x = by.get(path[:d])
                if x is not None and x.levels and depth < len(x.levels) and x.levels[depth]:
                    name = x.levels[depth]
                    break
            out.add(name or ("大分類" if depth == 0 else f"第 {depth + 1} 階層"))
        if t.name_label:
            out.add(t.name_label)
    return out


def chip_button(text: str, tip: str, run: Callable, pressed: bool = False, hue: Optional[Hue] = None) -> QToolButton:
    """A button that stays pressed when chosen (a level's choice, an activity, an individual), then in `hue`'s colour."""
    b = ChipButton(hue)
    b.setText(text)
    # Names of the classification, other people's (#546).
    b.setToolTip(plain_tip(tip))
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
    theme.tint(line, "QFrame { border: none; background: palette(mid); }")
    return line


class KindLevels(QWidget):
    """
    The rows of a kind; `chosen` (the new path, [] when 大分類 is cleared) on a
    click. `render` draws them again. `set_head` puts a row of the caller's
    above 大分類 (the form's 「組織」, tsudo 2026-12-02: 「場所は、大分類の上に」),
    kept across drawings, its caption lined up with the levels'.

    The captions' column is as wide as the widest caption the classification
    can show (level_captions, and `more_captions`: the caller's rows), not
    only those shown, so the buttons do not move right when a row with a
    longer name comes (tsudo 2026-12-02: 「分類の選択肢の数によって、同じモノでも
    選択ボタンの位置が変わるのが非常にストレス」).
    """

    chosen = pyqtSignal(list)
    #: A class clicked while `picking` says so (its path): a candidate added or taken off (the form's 候補の種別).
    candidate = pyqtSignal(list)
    #: Text before a candidate's name on its button.
    CANDIDATE_MARK = "？"

    def __init__(self, parent: Optional[QWidget] = None, hue: Optional[Hue] = None):
        super().__init__(parent)
        #: The colour of the chosen buttons (the record form's 分類, ui/form_section.py); None: as Qt draws them.
        self.hue = hue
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
        #: Whether they were drawn with every choice a button (prefs kind_buttons).
        self.all_buttons = False
        #: Captions of rows the caller adds after the levels (the form's 「個体」), counted in the captions' width.
        self.more_captions: tuple[str, ...] = ()
        #: The captions' width for the classification drawn last (and what it was worked out from).
        self.caption_room = 0
        self._room_of: Optional[tuple] = None
        #: Whether a click says a candidate (the form: Ctrl held or 「候補」 pressed); None: never.
        self.picking: Optional[Callable[[], bool]] = None
        self.clear()

    def clear(self) -> None:
        if self.box is not None:
            # Off the widget at once (a click being handled may be on one of its buttons), deleted later; hidden first,
            # so a showing Qt still has queued does not make it a window of its own.
            self.box.hide()
            self.box.setParent(None)
            delete_later(self.box)
        self.box = QWidget()
        self.grid = QGridLayout(self.box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setColumnStretch(1, 1)
        self.layout().addWidget(self.box)
        show_now(self.box, self)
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
            line = level_line()
            self.grid.addWidget(line, at, 0, 1, 2)
            show_now(line, self.box)
            at += 1
        caption = self._caption(label)
        self.grid.addWidget(caption, at, 0)
        self.grid.addWidget(widget, at, 1)
        # Shown at once (Qt shows them a moment later): the rows are laid out before the screen is drawn.
        show_now(caption, self.box)
        show_now(widget, self.box)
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

    def _room_for(self, taxa: Sequence) -> None:
        """The captions' width for the classification `taxa` (worked out again only when its levels or labels change)."""
        key = (tuple((tuple(t.path), tuple(t.levels or ()), t.name_label or "") for t in taxa), self.more_captions)
        if key == self._room_of:
            return
        self._room_of = key
        texts = level_captions(taxa) | set(self.more_captions)
        probe = self._caption("")
        width = 0
        for text in texts:
            probe.setText(f"{text}:")
            width = max(width, probe.sizeHint().width())
        delete_later(probe)
        self.caption_room = width

    def _line_up(self) -> None:
        """The captions of the head and of the levels as wide as the widest (one column, as one grid)."""
        if self.grid is None:
            return
        shown = [c for c in [self.head_caption, *self.captions] if c is not None]
        width = max([self.caption_room, *(c.sizeHint().width() for c in shown)])
        self.grid.setColumnMinimumWidth(0, width)
        if self.head_caption is None:
            return
        self.head_grid.setColumnMinimumWidth(0, width)
        spacing = self.grid.horizontalSpacing()
        if spacing >= 0:
            self.head_grid.setHorizontalSpacing(spacing)
        # The line under the head, and the room after it, while levels are under it.
        self.head_line.setVisible(bool(self.rows))
        self.head_grid.setContentsMargins(0, 0, 0, max(self.grid.verticalSpacing(), 0) if self.rows else 0)

    def captions_width(self) -> int:
        """The width of the captions' column as drawn (the buttons start after it and `grid`'s spacing)."""
        return self.grid.columnMinimumWidth(0) if self.grid is not None else 0

    def render(self, taxa: Sequence, kind: str, keep: bool = False, only: Optional[Callable[[list], bool]] = None) -> int:
        """Draws the rows of `kind` in the classification `taxa`; how many there are. With `keep`, rows the same as those
        drawn are left as they are (an open drop-down stays open while the dock draws again); with `only`, the
        classes it keeps (kind_level_rows). Many choices as the person chose: a drop-down, or all of them buttons."""
        taxa = list(taxa)
        levels = kind_level_rows(taxa, kind, only)
        all_buttons = obs_prefs.kind_buttons()
        if keep and levels == self.drawn and all_buttons == self.all_buttons:
            return self.rows
        self._room_for(taxa)
        self.clear()
        self.drawn, self.all_buttons = levels, all_buttons
        path = path_of(kind)
        known = {kind_of(t.path) for t in taxa}
        for d, (name, choices, chosen) in enumerate(levels):
            up = path[:d]
            if len(choices) > KIND_CHIPS_MAX and not all_buttons:
                combo = SearchCombo(f"{name}を名前で絞り込み")
                combo.addItem(self.tr("（指定なし）"), "")
                for c in choices:
                    combo.addItem(c, c)
                combo.setCurrentIndex(max(0, combo.findData(chosen)))
                combo.setToolTip(plain_tip(f"{name}の選択"))
                combo.activated.connect(lambda i, combo=combo, up=up: self._clicked(up + [combo.itemData(i)] if combo.itemData(i) else [],
                                                                                    up + ([combo.itemData(i)] if combo.itemData(i) else [])))
                self.add_row(name, combo)
                continue
            chips = QWidget()
            flow = FlowLayout(chips)
            for c in choices:
                pressed = c == chosen
                outside = kind_of([*up, c]) not in known
                tip = (f"{name}の選択の解除" if pressed else f"{kind_of([*up, c])} を選択") + ("（分類体系になし）" if outside else "")
                b = chip_button(c, tip, lambda p=up + ([] if pressed else [c]), full=up + [c]: self._clicked(full, p), pressed, self.hue)
                b.setProperty("kindPath", kind_of([*up, c]))
                flow.addWidget(b)
            self.add_row(name, chips)
        return self.rows

    def _clicked(self, full: list, chosen: list) -> None:
        """A class's button (or drop-down) clicked: a candidate while `picking` says so (not 「（指定なし）」), else chosen."""
        if self.picking is not None and full and self.picking():
            self.candidate.emit(list(full))
            return
        self.chosen.emit(list(chosen))

    def mark(self, kinds: set, tip: str = "") -> None:
        """The buttons of these classes (paths as kind_of writes them) shown as candidates (「？」 before the name)."""
        for b in self.buttons():
            path = b.property("kindPath")
            if path and path in kinds and not b.text().startswith(self.CANDIDATE_MARK):
                b.setText(self.CANDIDATE_MARK + b.text())
                b.setToolTip(plain_tip(tip) if tip else b.toolTip())

    def buttons(self) -> list[QToolButton]:
        """The level buttons shown (for tests and scripts; not the head's)."""
        return self.box.findChildren(QToolButton) if self.box is not None else []

    def press(self, text: str) -> None:
        """Clicks the shown button with that text, as a person would (for tests and scripts)."""
        [b] = [b for b in self.buttons() if b.text() == text]
        b.click()


class LevelsScroll(VerticalScroll):
    """
    A dialog's KindLevels: as tall as its rows, at most SHARE of the screen, the rest scrolled to (every class a button,
    prefs kind_buttons: a hundred of them would push the dialog's own buttons off the screen). The dock scrolls by itself.
    """

    SHARE = 0.4

    def __init__(self, levels: KindLevels, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setWidget(levels)
        # Nothing drawn behind the rows: the dialog as it is without it.
        self.viewport().setAutoFillBackground(False)
        levels.setAutoFillBackground(False)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt's name)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt's name)
        levels = self.widget()
        rows = levels.heightForWidth(width) if levels.hasHeightForWidth() else levels.sizeHint().height()
        screen = self.screen()
        return min(rows, int(screen.availableGeometry().height() * self.SHARE)) if screen is not None else rows

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        return QSize(super().minimumSizeHint().width(), 0)

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        width = super().sizeHint().width()
        return QSize(width, self.heightForWidth(max(width, self.width())))
