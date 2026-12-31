"""
画像カタログドックの検索条件 (ui/catalog_parts, docs/architecture.md): the form: the catalog chosen and what it offers, the
periods, the conditions typed and what is wrong with them. A part of CatalogDock (ui/catalog_dock.py): its methods
as they were, on the dock's widgets and state.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Optional

from qgis.PyQt.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QWidget

from ...core.catalog.api import CatalogEntry, CatalogSearch, sensors_of
from ...core.plan.api import natural_key
from ...core import time_display
from ...core.util import read_day_time, read_number
from ...qgis_io.geometry import view_box
from .common import _number, _is_clock, _period, PERIOD_TIP, without_zone


class ConditionsPart:
    """画像カタログドックの検索条件."""

    def _period_row(self, a: QLineEdit, b: QLineEdit) -> QWidget:
        """A period's two boxes: a day, or a day and a time (PERIOD_TIP)."""
        for box in (a, b):
            box.setToolTip(self.tr(PERIOD_TIP))
        return self._range(a, b, "YYYY-MM-DD [hh:mm]", "YYYY-MM-DD [hh:mm]")

    def yesterday_to_today(self) -> None:
        """
        撮像日時 昨日〜今日 (the days of the person's zone, core/time_display.py): the dock starts with it (tsudo
        2026-12-02 「撮像時間をデフォルトで昨日から今日とかで」).
        """
        today = time_display.today()
        self.acquired_from.setText((today - timedelta(days=1)).isoformat())
        self.acquired_to.setText(today.isoformat())

    def _range(self, a: QLineEdit, b: QLineEdit, pa: str = "YYYY-MM-DD", pb: str = "YYYY-MM-DD") -> QWidget:
        a.setPlaceholderText(pa)
        b.setPlaceholderText(pb)
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(a)
        h.addWidget(QLabel("〜"))
        h.addWidget(b)
        return w

    def _catalog_changed(self) -> None:
        self.sensor_box.clear()
        self.sensor_box.addItem("")
        entry = self.entry()
        self._show_keyword(entry)
        self._show_file_buttons()
        #: The sensors the entry's catalogs list (ミカゲと話す's SAR・光学 and satellites); None without a sensor attribute.
        self._sensor_values = None
        catalogs = [c for c in entry.catalogs if c.fields.get("sensor")] if entry is not None else []
        if not catalogs:
            return
        self._sensor_values = []
        client = self.context.esri()
        token = None

        def listed(sensors: list) -> None:
            if self.entry() is not entry:
                return  # another catalog chosen since
            if not self._sensor_values:
                self._sensor_values = list(sensors)
                self.sensor_box.addItems(sensors)
                return
            # Several catalogs: their sensors together, each once (what is typed kept).
            typed = self.sensor_box.currentText()
            self._sensor_values = sorted(set(self._sensor_values) | set(sensors), key=natural_key)
            self.sensor_box.blockSignals(True)
            self.sensor_box.clear()
            self.sensor_box.addItem("")
            self.sensor_box.addItems(self._sensor_values)
            self.sensor_box.setEditText(typed)
            self.sensor_box.blockSignals(False)

        for catalog in catalogs:
            self._start(self.tr("センサーの取得"), lambda task, catalog=catalog: sensors_of(client, catalog, token), listed, lambda m: None)

    def sensor_values(self) -> Optional[list]:
        """The sensors the catalog chosen lists (none before they are read, or when it can not list them); None without a sensor attribute."""
        values = getattr(self, "_sensor_values", None)
        return None if values is None else list(values)

    def has_files(self) -> bool:
        """Whether the list's catalog (else the one chosen) has image files to open (not `imageFiles: false`; several: any)."""
        entry = getattr(self, "_shown_entry", None) or self.entry()
        return entry is None or entry.image_files

    def _show_file_buttons(self) -> None:
        """
        A catalog without image files: 「ファイルなしで記録」 instead of 「開く」, and no paths to copy, folders to open nor
        files for 外部ソフト.
        A list of several catalogs with and without files: 「開く」 (each image as its catalog: opened, or recorded
        without its file).
        """
        files = self.has_files()
        for key in ("open", "copy", "folder"):
            self.image_actions[key].setVisible(files)
        for option in (self.zoom_opened, self.match_crs):
            option.setVisible(files)
        # 「向き」 for images recorded without their files too (tsudo 2026-12-03: 画像なしのカタログのときも、地図の回転だけは):
        # the map turned by their catalog's 方位角 (no image CRS to match, the map always goes to them).
        self.orientation_row.setVisible(files or self.allows("catalog.record"))
        # 「前の画像を閉じる」 for images recorded without their files too (tsudo 2026-11-25).
        self.close_previous.setVisible(files or self.allows("catalog.record"))
        self.image_actions["record"].setVisible(not files and self.allows("catalog.record"))
        # 結合画像: those who record join scenes (opened, or recorded without their files).
        self.image_actions["join"].setText(self.tr("結合して開く") if files else self.tr("結合して記録"))
        self.image_actions["join"].setVisible(self.allows("catalog.join"))
        self.image_actions["unjoin"].setVisible(self.allows("catalog.join"))
        self._show_external()
        self._summarize_options()

    def _show_keyword(self, entry: Optional[CatalogEntry]) -> None:
        """「フリーワード」 only for a catalog with an image id or `fields.keywords` (several: any), its hint naming them."""
        shown = entry is not None and entry.keyword_fields
        self.keyword_label.setVisible(shown)
        self.keyword.setVisible(shown)
        if not shown:
            return
        labels = "・".join(entry.keyword_labels())
        self.keyword.setPlaceholderText(self.tr("{labels} に部分一致").format(labels=labels))
        self.keyword.setToolTip(self.tr(
            "{labels} のいずれかに入力した語を含む画像を検索。空白で区切ると、すべての語を含む画像を検索。大文字・小文字、ひらがな・カタカナ、全角・半角は区別しない。Enter で検索").format(labels=labels))

    def conditions(self) -> CatalogSearch:
        """
        The search the form describes (the free word only when the catalog has keyword fields). 詳細条件's
        conditions open or closed (tsudo 2026-11-28, ui/fold.py): its closed heading says those set.
        """
        entry = self.entry()
        keyword = self.keyword.text().strip() if entry is not None and entry.keyword_fields else ""
        acquired = _period(self.acquired_from, self.acquired_to)
        search = CatalogSearch(acquired_from=acquired[0], acquired_to=acquired[1], keyword=keyword)
        registered, system = _period(self.registered_from, self.registered_to), _period(self.system_from, self.system_to)
        return replace(search, registered_from=registered[0], registered_to=registered[1],
                       system_registered_from=system[0], system_registered_to=system[1],
                       sensor=self.sensor_box.currentText().strip(), max_angle=_number(self.max_angle),
                       azimuth_from=_number(self.azimuth_from), azimuth_to=_number(self.azimuth_to), where=self.where.text().strip())

    def input_problem(self, days: bool = True) -> Optional[str]:
        """
        Why a typed condition can't be read (a day such as 2026-02-30, a time
        such as 25:00, an angle with letters), or a period that ends before it
        starts (nothing could be found, as if there were no images), or None.
        The search stops and says so, rather than quietly asking without that
        condition (the whole period, every angle).
        """
        periods = [(self.tr("撮像日時"), self.acquired_from, self.acquired_to)] if days else []
        if days:
            periods += [(self.tr("登録日時"), self.registered_from, self.registered_to),
                        (self.tr("システム登録日時"), self.system_from, self.system_to)]
        numbers = [(self.tr("角度"), self.max_angle)]
        numbers += [(self.tr("方位角"), e) for e in (self.azimuth_from, self.azimuth_to)]

        def unread(label: str, edit: QLineEdit, kind: str) -> str:
            return self.tr("{label}の「{text}」は読み込み不可。{kind}入力").format(label=label, text=edit.text().strip(), kind=kind)

        for label, start, end in periods:
            try:
                first = read_day_time(without_zone(start.text()))
            except ValueError:
                return unread(label, start, self.tr("日付は 2026-11-09、時刻も指定する場合は 2026-11-09 10:30 の形式で"))
            try:
                read_day_time(without_zone(end.text()), first[:10])
            except ValueError:
                alone = not first and bool(end.text().strip()) and _is_clock(end.text())
                kind = (self.tr("時刻のみの場合は左に日付を") if alone
                        else self.tr("日付は 2026-11-09、時刻も指定する場合は 2026-11-09 10:30 の形式で"))
                return unread(label, end, kind)
            a, b = _period(start, end)
            if b and a[:len(b)] > b:
                return self.tr("{label}の終了が開始より前").format(label=label)
        for label, edit in numbers:
            try:
                read_number(edit.text())
            except ValueError:
                return unread(label, edit, self.tr("数字で"))
        return None

    def clear_more(self) -> None:
        """「詳細条件 ▸ クリア」: every condition of 詳細条件 emptied."""
        for edit in (self.registered_from, self.registered_to, self.system_from, self.system_to, self.max_angle,
                     self.azimuth_from, self.azimuth_to, self.where):
            edit.clear()
        self.sensor_box.setEditText("")

    def _summarize_more(self, *_args) -> None:
        """詳細条件's heading while it is closed: the conditions set in it, shortly (「登録日時・角度 20° まで」)."""
        parts = []
        for label, a, b in ((self.tr("登録日時"), self.registered_from, self.registered_to),
                            (self.tr("システム登録日時"), self.system_from, self.system_to)):
            if a.text().strip() or b.text().strip():
                parts.append(label)
        sensor = self.sensor_box.currentText().strip()
        if sensor:
            parts.append(sensor)
        if self.max_angle.text().strip():
            angle = _number(self.max_angle)
            parts.append(self.tr("角度 {a}° まで").format(a=f"{angle:g}") if angle is not None else self.tr("角度"))
        if self.azimuth_from.text().strip() or self.azimuth_to.text().strip():
            parts.append(self.tr("方位角"))
        if self.where.text().strip():
            parts.append(self.tr("条件"))
        self.more.set_summary("・".join(parts))

    def extent(self) -> Optional[list[float]]:
        """The map's extent in WGS 84 ([xmin, ymin, xmax, ymax]); None when it shows nothing yet (QGIS just started, no layer)."""
        box = view_box(self.canvas)
        if box.isNull():
            return None
        return [box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()]
