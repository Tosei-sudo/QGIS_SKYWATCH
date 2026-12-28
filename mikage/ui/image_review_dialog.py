"""
画像の評価 (core/image_reviews.py): the window of one image's ratings. The
first row is the whole image (画像全体: the sea far from any named place
too), then the named areas the image shows (the named area layer, cut by
the footprint): those the image's records are in first, then the smaller
first; a search box narrows a long list. Each row: 評価 (○ 可 · △ 一部 · ✕ 不可;
one click to choose, the same button again to clear after confirming a suggestion), the 可視率 (the share seen, in 10% steps from a
pull-down: — · 100% … 0%), the reasons (不可の理由's words) and a note. The row chosen is lit on the map. 「保存」 puts the window away at once
and saves behind (a slow server, tsudo 2026-11-28): it comes back as it was
when the save does not go.

The rating and the 可視率 follow each other as the person chooses them
(tsudo 2026-12-18, only when input: the rating's `chosen` and 可視率's `activated`, never what
the window shows on opening): 可 → 100%, 不可 → 0%, 一部 → —; 100% → 可,
10–90% → 一部, 0% → 不可; the other kept when it goes with the one chosen
(core/image_reviews.py fits).

With 画像の評価に出す地域の基準 (the settings file's `imageReviews.areas`,
core/area_rule.py) only the named areas of the rule are listed, and those
rated already; 「基準外も表示」 adds the others at the end (read when first
pressed), put away again when released but for those rated meanwhile.

A row not rated yet takes a first rating from the 不可範囲 drawn on the
image (half or more of it covered → 不可, some → 一部; their reasons; the
share not covered as its 可視率), marked by a dotted border in its colour, italics and the button's tip until confirmed or saved. Saving writes the rows rated and deletes those
put back to empty.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.core import QgsWkbTypes
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPushButton,
    QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from . import theme
from ..core import edit_stamp
from ..core.esri import EsriError
from ..core.area_rule import areas_in, areas_outside
from ..core.named_areas import settings_for
from ..core.image_reviews import (
    COLORS, RATINGS, VISIBLE_STEPS, WHOLE, ImageReview, area_key, from_unseen, load_reviews, rating_for, save_reviews, visible_for,
    visible_step,
)
from ..core import time_display
from ..qgis_io.geometry import from_wgs84, rings_geometry
from ..qgis_io.reviews_io import AreaChoice, choices_of, whole_unseen
from ..qgis_io.tasks import error_text, run_task
from .docks import plain_label, plain_tip
from .fit import fit_text
from .list_views import MenuToolButton

#: The columns.
COLUMNS = ("地名", "評価", "可視率", "理由", "メモ", "前回")
NAME, RATING, VISIBLE, REASONS, NOTE, LAST = range(len(COLUMNS))


class _RatingButtons(QWidget):
    """One rating, or none: confirm a suggestion before a second click clears it."""

    chosen = pyqtSignal(str)

    def __init__(self, rating: str, side: int, drafted: bool = False):
        super().__init__()
        self.rating = rating if rating in RATINGS else ""
        self.drafted = drafted
        self.buttons: dict[str, QToolButton] = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        # The same rating colours as the catalog; a pale fill also identifies the selection.
        for value, symbol in zip(RATINGS, ("○", "△", "✕")):
            colour = COLORS[value]
            rgb = QColor(colour)
            fill = QColor.fromRgbF(*(0.86 + 0.14 * c for c in (rgb.redF(), rgb.greenF(), rgb.blueF()))).name()
            button = QToolButton()
            button.setText(symbol)
            button.setToolTip(self.tr(value))
            button.setAccessibleName(self.tr(value))
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            theme.tint(button, f"QToolButton {{ color: {colour}; background-color: palette(button);"
                       " border: 1px outset palette(light); border-radius: 3px; padding: 0px; }"
                       f" QToolButton:checked, QToolButton:pressed {{ background-color: {fill};"
                       " border: 2px inset palette(dark); border-top-color: palette(shadow);"
                       " border-left-color: palette(shadow); border-bottom-color: palette(light);"
                       " border-right-color: palette(light); }"
                       " QToolButton:focus { border-bottom-color: palette(highlight); }"
                       f' QToolButton[imageReviewDraft="true"]:checked {{ border: 2px dotted {colour}; }}'
                       " QToolButton:disabled { color: palette(mid); }")
            button.clicked.connect(lambda _on=False, v=value: self._choose(v))
            layout.addWidget(button)
            self.buttons[value] = button
        self.set_side(side)
        self._render()

    def set_side(self, side: int) -> None:
        """Fit squares inside the existing row, without increasing its height."""
        side = max(1, side)
        for button in self.buttons.values():
            button.setFixedSize(side, side)
        self.setFixedSize(3 * side + 2 * self.layout().spacing(), side)

    def set_rating(self, rating: str) -> None:
        rating = rating if rating in RATINGS else ""
        if self.rating != rating:
            self.rating, self.drafted = rating, False
            self._render()

    def _choose(self, rating: str) -> None:
        if self.drafted and self.rating == rating:
            self.drafted = False
            self._render()
        else:
            self.set_rating("" if self.rating == rating else rating)
        self.chosen.emit(self.rating)

    def _render(self) -> None:
        self.setToolTip(self.tr("不可範囲からの案（保存するまでは案）") if self.drafted else "")
        for value, button in self.buttons.items():
            button.setChecked(value == self.rating)
            draft = self.drafted and value == self.rating
            button.setProperty("imageReviewDraft", draft)
            button.setToolTip(self.tr(value) + (self.tr("（不可範囲からの案）") if draft else ""))
            font = QFont(self.font())
            font.setItalic(draft)  # only the suggested one (the other two stay upright)
            button.setFont(font)
            button.style().unpolish(button)
            button.style().polish(button)
            button.update()


class _Row:
    """One row of the window: what it rates, what was saved, and its first rating from the 不可範囲."""

    def __init__(self, key: str, area_id: str, name: str, rings: list, saved: Optional[ImageReview],
                 draft: tuple = ("", (), None), records: int = 0, outside: bool = False):
        self.key, self.area_id, self.name, self.rings = key, area_id, name, rings
        self.saved, self.draft, self.records = saved, draft, records
        #: Not of 画像の評価に出す地域の基準 (「基準外も表示」).
        self.outside = outside


class ImageReviewDialog(QDialog):
    """The ratings of one image (opened by 「評価…」, or by 完了 when the image has none)."""

    #: The image's rows were saved: its id and its rows now.
    saved = pyqtSignal(str, list)
    #: A save started or ended (the window away meanwhile): the bar says 送信中.
    sending = pyqtSignal()

    def __init__(self, context, image, footprint: Optional[list], canvas=None, points: Sequence[tuple] = (),
                 unseen: Sequence[tuple] = (), reasons: Sequence[str] = (), later: bool = False, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.context, self.image, self.footprint, self.canvas = context, image, footprint, canvas
        self.points, self.unseen, self.vocabulary = list(points), list(unseen), list(reasons)
        self.rows: list[_Row] = []
        self.task = None
        #: The named areas not of the rule read already (「基準外も表示」 pressed before), and their reading.
        self.outside_read = False
        self.outside_task = None
        self.band: Optional[QgsRubberBand] = None
        self.setWindowTitle(self.tr("画像の評価"))
        self.resize(900, 520)
        layout = QVBoxLayout(self)
        when = time_display.text(image.time) if getattr(image, "time", None) is not None else self.tr("日時不明")
        head = plain_label(QLabel(f"{when}  {image.name or image.id}"))
        theme.tint(head, "font-weight: bold;")
        layout.addWidget(head)
        hint = plain_label(QLabel(self.tr("地名ごとに、判読に使用できるかを評価する（評価した行だけ保存。未選択に戻すとその行を消す）")))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("地名で絞り込み"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._filter())
        top.addWidget(self.search, 1)
        self.only_rated = QToolButton()
        self.only_rated.setText(self.tr("評価済みのみ"))
        self.only_rated.setCheckable(True)
        self.only_rated.toggled.connect(lambda _on: self._filter())
        top.addWidget(self.only_rated)
        self.outside_button = QToolButton()
        self.outside_button.setText(self.tr("基準外も表示"))
        self.outside_button.setCheckable(True)
        self.outside_button.setEnabled(False)
        self.outside_button.toggled.connect(self._show_outside)
        if self._rule() is None:
            self.outside_button.hide()
        top.addWidget(self.outside_button)
        layout.addLayout(top)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().sectionResized.connect(self._size_rating_buttons)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(NOTE, QHeaderView.ResizeMode.Stretch)
        self.table.currentCellChanged.connect(lambda row, _c, _r, _p: self._light(row))
        layout.addWidget(self.table, 1)
        self.status = plain_label(QLabel(self.tr("読み込み中…")))
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox()
        self.save_button = QPushButton(self.tr("保存"))
        self.save_button.setDefault(True)
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(lambda _on=False: self.save())
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.later_button = QPushButton(self.tr("あとで") if later else self.tr("閉じる"))
        self.later_button.setToolTip(self.tr("保存せずに閉じる"))
        self.later_button.clicked.connect(self.reject)
        buttons.addButton(self.later_button, QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(buttons)
        self.finished.connect(lambda _r: self._unlight())

    # ---- reading ------------------------------------------------------------------------------------

    @property
    def source(self):
        return self.context.config.image_reviews

    def _rule(self):
        """画像の評価に出す地域の基準 (None: every named area listed)."""
        return getattr(self.source, "areas", None)

    def load(self) -> None:
        """Reads the image's rows and the named areas it shows (in a task), then lists them."""
        source, image, footprint = self.source, self.image, self.footprint
        if source is None:
            self.status.setText(self.tr("画像の評価の表が未設定（管理者に連絡: imageReviews）［E703］"))
            return
        client = self.context.esri()
        token = None
        named, rule = settings_for(self.context.config), self._rule()
        named_token = None

        def work(_task):
            # (With a rule: their shapes too, to light those rated that are not of it.)
            saved = load_reviews(client, source, [image.id], token, geometry=rule is not None).get(image.id, [])
            found, more, text, problem = [], False, rule.text() if rule is not None else "", ""
            if named is not None and footprint:
                try:
                    listed = areas_in(client, named, footprint, rule, named_token)
                    found, more, text = listed.found, listed.more, listed.text
                except EsriError as error:
                    problem = error_text(error)
            return saved, found, more, text, problem

        def done(result) -> None:
            self.task = None
            saved, found, more, text, problem = result
            self._fill(saved, found, more, problem, named is not None, text)

        def failed(message: str) -> None:
            self.task = None
            self.status.setText(self.tr("読み込みに失敗: {m}").format(m=message))

        self.task = run_task(self.tr("画像の評価の取得"), work, done, failed)

    def _fill(self, saved: list[ImageReview], found: list, more: bool, problem: str, named: bool, rule: str = "") -> None:
        by_key = {r.key: r for r in saved}
        choices: list[AreaChoice] = choices_of(found, self.footprint, self.points, self.unseen) if found and self.footprint else []
        share, reasons = whole_unseen(self.footprint, self.unseen) if self.footprint and self.unseen else (0.0, ())
        rows = [_Row("", "", WHOLE, self.footprint or [], by_key.pop("", None), from_unseen(share, reasons))]
        for c in choices:
            key = area_key(c.area_id, c.name)
            rows.append(_Row(key, c.area_id, c.name, c.rings, by_key.pop(key, None), from_unseen(c.unseen, c.reasons), c.records))
        # Rows saved of named areas no longer shown (moved, made inactive, not of the rule): kept in the list, to be seen and cleared.
        for r in by_key.values():
            rows.append(_Row(r.key, r.area_id, r.area_name, r.rings or [], r))
        self.rows = rows
        self.table.setRowCount(len(rows))
        drafts = 0
        for i, row in enumerate(rows):
            drafts += self._put(i, row)
        self.table.resizeColumnToContents(RATING)
        self.table.resizeColumnToContents(VISIBLE)
        self.table.resizeColumnToContents(LAST)
        notes = [self.tr("地名 {n} 件").format(n=len(rows) - 1) + (self.tr("（基準: {r}）").format(r=rule) if rule else "")]
        if not named:
            notes = [self.tr("地名の表が未設定のため画像全体だけ（管理者に連絡: namedAreas）")]
        elif not self.footprint:
            notes = [self.tr("画像の範囲が分からないため画像全体だけ")]
        if more:
            notes.append(self.tr("多いため一部のみ（検索で絞り込み）"))
        if problem:
            notes.append(self.tr("地名の取得に失敗: {m}").format(m=problem))
        if drafts:
            notes.append(self.tr("不可範囲から {n} 行に案を入れた（保存するまでは案）").format(n=drafts))
        self.status.setText("。".join(notes))
        self.save_button.setEnabled(True)
        self.outside_button.setEnabled(named and bool(self.footprint))
        self.outside_button.setToolTip(plain_tip(self.tr("評価に出す地域の基準（{r}）に合わない地名も並べる").format(r=rule)) if rule else "")
        self._filter()
        if self.table.rowCount():
            self.table.selectRow(0)

    def _show_outside(self, on: bool) -> None:
        """「基準外も表示」: the named areas not of the rule at the end (read the first time), or put away again."""
        named, rule, footprint = settings_for(self.context.config), self._rule(), self.footprint
        if not on or self.outside_read or self.outside_task is not None or named is None or rule is None or not footprint:
            self._filter()
            return
        client, before = self.context.esri(), self.status.text()
        self.status.setText(self.tr("基準外の地名の取得中…"))

        def done(listed) -> None:
            self.outside_task = None
            self.outside_read = True
            n = self._add_outside(listed.found)
            self.status.setText("。".join([before, self.tr("基準外 {n} 件").format(n=n)]
                                         + ([self.tr("多いため一部のみ（検索で絞り込み）")] if listed.more else [])))

        def failed(message: str) -> None:
            self.outside_task = None
            self.outside_button.setChecked(False)
            self.status.setText("。".join([before, self.tr("基準外の地名の取得に失敗: {m}").format(m=message)]))

        self.outside_task = run_task(self.tr("基準外の地名の取得"), lambda _t: areas_outside(client, named, footprint, rule), done, failed)

    def _add_outside(self, found: list) -> int:
        """The named areas not of the rule put after the rows (what was chosen in them stays; no first rating); how many."""
        listed = {r.key for r in self.rows}
        added = [_Row(area_key(c.area_id, c.name), c.area_id, c.name, c.rings, None, records=c.records, outside=True)
                 for c in choices_of(found, self.footprint, self.points)]
        added = [r for r in added if r.key not in listed]
        start = len(self.rows)
        self.rows += added
        self.table.setRowCount(len(self.rows))
        for i, row in enumerate(added, start):
            self._put(i, row)
        self._filter()
        if added and self.outside_button.isChecked():
            self.table.scrollToItem(self.table.item(start, NAME))  # (at the end: out of sight in a long list)
        return len(added)

    def _put(self, i: int, row: _Row) -> bool:
        """Fills one row's cells; whether it took a first rating from the 不可範囲."""
        s = row.saved
        rating, reasons, visible = (s.rating, s.reasons, s.visible) if s is not None else row.draft
        drafted = s is None and bool(rating)
        name = QTableWidgetItem(row.name + (self.tr("（記録 {n}）").format(n=row.records) if row.records else "")
                                + (self.tr("（基準外）") if row.outside else ""))
        name.setFlags(name.flags() & ~Qt.ItemFlag.ItemIsEditable)
        if row.key == "":
            font = QFont(name.font())
            font.setBold(True)
            name.setFont(font)
        if row.area_id:
            name.setToolTip(plain_tip(self.tr("管理番号 {i}").format(i=row.area_id)))
        self.table.setItem(i, NAME, name)
        buttons = _RatingButtons(rating, self.table.rowHeight(i) - 1, drafted)
        self.table.setCellWidget(i, RATING, buttons)
        seen = QComboBox()
        seen.addItem("—", None)
        for step in VISIBLE_STEPS:
            seen.addItem(f"{step}%", step)
        seen.setMaxVisibleItems(seen.count())  # all the steps at once, no scrolling
        step = visible_step(visible)
        seen.setCurrentIndex(0 if step is None else VISIBLE_STEPS.index(step) + 1)
        tip = self.tr("その地名が雲・霞・影などに隠れず見えている割合（10% 刻み）。分からなければ —")
        seen.setToolTip(tip)

        def clear_visible_draft() -> None:
            theme.tint(seen, "")
            seen.setToolTip(tip)

        if drafted and step is not None:
            seen.setToolTip(tip + self.tr("\n不可範囲からの案（保存するまでは案）"))
            theme.tint(seen, "QComboBox { font-style: italic; }")
            seen.currentIndexChanged.connect(lambda _i: clear_visible_draft())
        self.table.setCellWidget(i, VISIBLE, seen)
        # Chosen by the person (not set by the window): the other follows (tsudo 2026-12-18 「あくまで入力のときね」).
        def choose_rating(value: str) -> None:
            self._show_visible(seen, visible_for(value, seen.currentData()))
            clear_visible_draft()

        def choose_visible(_i: int) -> None:
            buttons.set_rating(rating_for(seen.currentData(), buttons.rating))
            clear_visible_draft()

        buttons.chosen.connect(choose_rating)
        seen.activated.connect(choose_visible)
        pick = MenuToolButton()
        pick.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(pick)
        for word in dict.fromkeys([*self.vocabulary, *reasons]):
            action = menu.addAction(word)
            action.setCheckable(True)
            action.setChecked(word in reasons)
            action.toggled.connect(lambda _on, b=pick, m=menu: self._reasons_text(b, m))
        pick.setMenu(menu)
        self._reasons_text(pick, menu)
        self.table.setCellWidget(i, REASONS, pick)
        note = QLineEdit(s.note if s is not None else "")
        note.setMaxLength(2000)
        self.table.setCellWidget(i, NOTE, note)
        last = QTableWidgetItem(f"{s.reviewed_by}・{time_display.text(s.reviewed_at)}" if s is not None and s.reviewed_at else "")
        last.setFlags(last.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.setItem(i, LAST, last)
        return drafted

    def _size_rating_buttons(self, i: int, _old: int, height: int) -> None:
        buttons = self.table.cellWidget(i, RATING)
        if buttons is not None:
            buttons.set_side(height - 1)
            self.table.resizeColumnToContents(RATING)

    @staticmethod
    def _reasons_text(button: QToolButton, menu: QMenu) -> None:
        chosen = [a.text() for a in menu.actions() if a.isChecked()]
        button.setText("・".join(chosen) if chosen else "—")

    # ---- looking -----------------------------------------------------------------------------------

    def rating_of(self, i: int) -> str:
        buttons = self.table.cellWidget(i, RATING)
        return buttons.rating if buttons is not None else ""

    def set_rating(self, i: int, rating: str) -> None:
        self.table.cellWidget(i, RATING).set_rating(rating)

    def visible_of(self, i: int) -> Optional[int]:
        """The row's 可視率 (%), None for —."""
        combo = self.table.cellWidget(i, VISIBLE)
        return combo.currentData() if combo is not None else None

    def set_visible(self, i: int, visible: Optional[float]) -> None:
        self._show_visible(self.table.cellWidget(i, VISIBLE), visible)

    @staticmethod
    def _show_visible(combo: QComboBox, visible: Optional[float]) -> None:
        step = visible_step(visible)
        combo.setCurrentIndex(0 if step is None else VISIBLE_STEPS.index(step) + 1)

    def row_of(self, name: str) -> int:
        return next(i for i, r in enumerate(self.rows) if r.name == name)

    def _filter(self) -> None:
        text = self.search.text().strip().casefold()
        only, outside = self.only_rated.isChecked(), self.outside_button.isChecked()
        for i, row in enumerate(self.rows):
            rated = bool(self.rating_of(i))
            hide = (bool(text) and text not in row.name.casefold() and text not in row.area_id.casefold() and row.key != "") \
                or (only and not rated) or (row.outside and not outside and not rated)  # (rated: it will be saved, so it is seen)
            self.table.setRowHidden(i, hide)

    def _light(self, i: int) -> None:
        """The row chosen lit on the map."""
        self._unlight()
        if self.canvas is None or not 0 <= i < len(self.rows) or not self.rows[i].rings:
            return
        g = rings_geometry(self.rows[i].rings)
        g.transform(from_wgs84(self.canvas.mapSettings().destinationCrs()))
        band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        band.setStrokeColor(QColor("#f59e0b"))
        band.setFillColor(QColor(245, 158, 11, 50))
        band.setWidth(2)
        band.setToGeometry(g, None)
        self.band = band

    def _unlight(self) -> None:
        band, self.band = self.band, None
        if band is None:
            return
        try:
            scene = band.scene()
            if scene is not None:
                scene.removeItem(band)
        except RuntimeError:
            pass  # the map gone with the plugin

    # ---- saving ------------------------------------------------------------------------------------

    def _as_put(self, i: int, row: _Row) -> bool:
        """Whether a row is as the window opened with it (what is saved, or the 不可範囲's suggestion): nothing of it chosen here."""
        s = row.saved
        rating, reasons, visible = (s.rating, s.reasons, s.visible) if s is not None else row.draft
        chosen = {a.text() for a in self.table.cellWidget(i, REASONS).menu().actions() if a.isChecked()}
        return (self.rating_of(i), self.visible_of(i), chosen, self.table.cellWidget(i, NOTE).text().strip()) == (
            rating, visible_step(visible), set(reasons), s.note.strip() if s is not None else "")

    def suggestions(self) -> list[str]:
        """The keys of the rows whose rating is still the 不可範囲's suggestion (not confirmed, nothing changed)."""
        return [row.key for i, row in enumerate(self.rows)
                if row.saved is None and self.table.cellWidget(i, RATING).drafted and self._as_put(i, row)]

    def wanted(self) -> tuple[list[ImageReview], list[str]]:
        """
        The rows rated (to write) and the keys put back to empty (to delete). A saved row left as it was is neither:
        someone else may have rated it again since.
        """
        image = self.image
        out, cleared = [], []
        for i, row in enumerate(self.rows):
            rating = self.rating_of(i)
            if not rating:
                if row.saved is not None:
                    cleared.append(row.key)
                continue
            if row.saved is not None and self._as_put(i, row):
                continue
            visible = self.visible_of(i)
            menu = self.table.cellWidget(i, REASONS).menu()
            out.append(ImageReview(
                image_id=image.id, rating=rating, area_id=row.area_id, area_name="" if row.key == "" else row.name,
                visible=float(visible) if visible is not None else None, reasons=tuple(a.text() for a in menu.actions() if a.isChecked()),
                note=self.table.cellWidget(i, NOTE).text().strip(), image_name=image.name or "",
                image_time=getattr(image, "time", None), satellite=getattr(image, "satellite", "") or "", rings=row.rings or None))
        return out, cleared

    def save(self, then: Optional[Callable[[], None]] = None) -> None:
        """
        「保存」: the window put away at once and the rows saved behind (a slow server, tsudo 2026-11-28); closed once
        saved, back as it was (why told) when not.
        """
        source, image = self.source, self.image
        if source is None or self.task is not None:
            return
        (wanted, cleared), suggested = self.wanted(), self.suggestions()
        client, token, user = self.context.esri(), None, edit_stamp.user_name()
        self.save_button.setEnabled(False)
        self.status.setText(self.tr("保存中…"))

        def back(text: str) -> None:
            self.save_button.setEnabled(True)
            self.status.setText(text)
            self.show()
            self.raise_()
            self._light(self.table.currentRow())
            self.sending.emit()

        def done(result) -> None:
            self.task = None
            if result.problems:
                back(self.tr("一部は保存不可: {m}").format(m="、".join(result.problems)))
                return
            self.saved.emit(image.id, list(result.rows))
            self.accept()
            self.sending.emit()
            if then:
                then()

        def failed(message: str) -> None:
            self.task = None
            back(self.tr("保存に失敗: {m}").format(m=message))

        self.task = run_task(self.tr("画像の評価の保存"),
                             lambda _t: save_reviews(client, source, image.id, wanted, cleared, token, user=user, suggested=suggested),
                             done, failed)
        self.hide()
        self._unlight()
        self.sending.emit()
