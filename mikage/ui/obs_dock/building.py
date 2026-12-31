"""
観測記録ドックの「建物」 (ui/obs_dock; 建物台帳 段階 2, 2026-11-29): the building of
建物台帳 (core/buildings.py) a record is at, in the record's form.

A new record takes the building its point is inside (the smallest, not
demolished), looked up behind the screen as the form opens; a thing carried
over keeps its last record's unless its point is inside another one; a record
changed keeps its own. 「選ぶ ▾」 offers the buildings within NEAR_M of the
point, nearest first (the aircraft in front of a hangar), and 「外す」 takes it
off. The row shows only with the settings file's `buildings` and a store that
keeps BUILDING_ID.

The port's records_of_building gives 「建物」's dock the records at a building.
A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from ...core import buildings as bl
from ...core.obs.api import NO_BUILDING, RecordQuery
from qgis.PyQt.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QMenu, QToolButton, QWidget
from ...qgis_io.tasks import run_task
from ..docks import plain_label
from ..list_views import MenuToolButton
from .part import Part


class BuildingPart(Part):
    """観測記録ドックの「建物」."""

    # ---- building

    def build_building_row(self, fd: QFormLayout) -> None:
        """建物 (建物台帳 段階 2, 2026-11-29): the building the record is at."""
        tr = self.tr
        self._init_building()
        self.building_label = QLabel(tr("建物"))
        self.building_row = QWidget()
        building_line = QHBoxLayout(self.building_row)
        building_line.setContentsMargins(0, 0, 0, 0)
        self.building_text = plain_label(QLabel())
        self.building_text.setWordWrap(True)
        self.building_button = MenuToolButton()
        self.building_button.setText(tr("選択"))
        self.building_button.setToolTip(tr("近くの建物から選択・解除（格納庫の前の機体など）"))
        self.building_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.building_menu = QMenu(self.building_button)
        self.building_menu.aboutToShow.connect(self._fill_building_menu)
        self.building_button.setMenu(self.building_menu)
        building_line.addWidget(self.building_text, 1)
        building_line.addWidget(self.building_button)
        fd.addRow(self.building_label, self.building_row)
        self.building_label.hide()
        self.building_row.hide()

    def _init_building(self) -> None:
        #: The building said in the form: None not said (as the record has it / carries it over), "" taken off, else its id.
        self._building: Optional[str] = None
        #: The building the record has (a record changed) or carries over (継続), as the form opened.
        self._building_start = ""
        #: Whether the building said was taken because the point is inside it.
        self._building_auto = False
        #: The buildings near the point (building, m), nearest first, as read; None while being read.
        self._building_near: Optional[list] = None
        #: The names of the buildings seen, by id.
        self._building_names: dict[str, str] = {}

    def _building_settings(self):
        return self.dock.context.config.buildings

    def building_kept(self) -> bool:
        """Whether the form shows 「建物」: the ledger set and a store that keeps BUILDING_ID."""
        return self._building_settings() is not None and self.dock.book is not None and self.dock.book.keeps_building()

    def building_now(self) -> str:
        """The building the record will be at ('' none)."""
        return self._building if self._building is not None else self._building_start

    def building_value(self) -> str:
        """The form's FormValues.building: '' not said, NO_BUILDING taken off, else the id."""
        if not self.building_row.isVisibleTo(self.dock.form_part.detail_page) or self._building is None:
            return ""
        return self._building or NO_BUILDING

    def building_opened(self, lon: float, lat: float, editing, source) -> None:
        """The form opened at a point: its building looked up (a new record, a thing carried over), the row shown."""
        shown = self.building_kept()
        for w in (self.building_label, self.building_row):
            w.setVisible(shown)
        self._building, self._building_auto, self._building_near = None, False, None
        known = editing or source
        self._building_start = known.building_id if known is not None else ""
        if not shown:
            return
        self._render_building()
        self._read_buildings_near(lon, lat, auto=editing is None)

    def _read_buildings_near(self, lon: float, lat: float, auto: bool) -> None:
        form_part = self.dock.form_part
        s = self._building_settings()
        client = self.dock.context.esri()
        at = (lon, lat)

        def work(_task):
            return bl.nearest(bl.load_in_box(client, s, bl.near_box(lon, lat)), lon, lat)

        def done(found: list) -> None:
            if form_part.pending is None or (form_part.pending[0], form_part.pending[1]) != at:
                return
            self._building_near = list(found)
            self._building_names.update({b.id: b.label for b, _d in found})
            if auto and self._building is None:
                inside = next((b for b, d in found if d == 0 and not b.demolished), None)
                if inside is not None and inside.id != self._building_start:
                    unchanged = getattr(form_part, "filled", None) == form_part.form_values()
                    self._building, self._building_auto = inside.id, True
                    if unchanged:
                        # Not typed by the person: changing images asks nothing about it (_keep_typing).
                        form_part.filled = form_part.form_values()
            self._render_building()

        def failed(message: str) -> None:
            if form_part.pending is not None and (form_part.pending[0], form_part.pending[1]) == at:
                self._building_near = []
                self._render_building(self.tr("近くの建物は取得不可: {m}").format(m=message))

        run_task(self.tr("近くの建物の取得"), work, done, failed, hidden=True)

    def _render_building(self, problem: str = "") -> None:
        now = self.building_now()
        if now:
            name = self._building_names.get(now, "")
            text = f"{name}（{now}）" if name and name != now else now
            if self._building_auto:
                text += self.tr("・点が建物の中")
        else:
            text = self.tr("なし")
        if self._building_near is None:
            text += self.tr("（近くの建物を取得中…）")
        self.building_text.setText(problem or text)
        self.building_text.setToolTip(self.tr("建物台帳の建物。点を置くと、点を含む建物を自動で入力（解体済みは除く）。"
                                              "「選択」で近く（{m:g} m 以内）の建物に変更・解除").format(m=bl.NEAR_M))
        self.dock.form_part.render_form_tabs()

    def _fill_building_menu(self) -> None:
        menu = self.building_menu
        menu.clear()
        now = self.building_now()
        near = self._building_near
        if near is None:
            menu.addAction(self.tr("近くの建物を取得中…")).setEnabled(False)
        for b, d in (near or [])[:15]:
            where = self.tr("中") if d == 0 else f"{d:.0f} m"
            action = menu.addAction(f"{b.label}（{where}）" + (self.tr("・解体済み") if b.demolished else ""))
            action.setCheckable(True)
            action.setChecked(b.id == now)
            action.triggered.connect(lambda _on=False, b=b: self.choose_building(b.id))
        if near == []:
            menu.addAction(self.tr("{m:g} m 以内に建物なし").format(m=bl.NEAR_M)).setEnabled(False)
        menu.addSeparator()
        off = menu.addAction(self.tr("解除"))
        off.setEnabled(bool(now))
        off.triggered.connect(lambda _on=False: self.take_building_off())

    def choose_building(self, building_id: str) -> None:
        """The record's building chosen (「選ぶ ▾」)."""
        self._building, self._building_auto = building_id, False
        self._render_building()

    def take_building_off(self) -> None:
        """The record at no building (「外す」)."""
        self._building, self._building_auto = "", False
        self._render_building()

    def restore_building(self, said: str) -> None:
        """The form opened again with what was said (a save that did not go through, a draft)."""
        said = (said or "").strip()
        if said:
            self._building, self._building_auto = ("" if said == NO_BUILDING else said), False
            self._render_building()

    # ---- the port: 「建物」's records ----------------------------------------------------------

    def records_of_building(self, building_id: str, then: Callable[[list], Any], failed: Callable[[str], Any]) -> bool:
        """
        The records at a building (BUILDING_ID), not deleted, the newest image first (`then`), from the store chosen;
        False without one.
        """
        dock = self.dock
        if dock.book is None or not building_id:
            return False

        def got(found) -> None:
            if dock.book is not None and not dock.book.keeps_building():
                failed(self.tr("{s}に建物 ID の項目なし（管理者に連絡: BUILDING_ID）").format(s=dock.book.store.label))
                return
            then(sorted(found or [], key=lambda o: -(o.image_time or o.created_at or 0)))

        dock.fetch(self.tr("建物の観測記録の取得"), lambda b: b.fetch(RecordQuery(building_ids=(building_id,), living=True)), got, failed)
        return True
