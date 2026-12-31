"""
「通報」: the notable observation records as one line each (core/obs/alerts.py).

Tab 「通報文の作成」: a format (the settings file's default first), the
period (登録日時 or 撮像日時), then 「抽出」 reads the rules, the geofences
and what was already reported from Esri (in a task) and lists a line per
record, highest importance score first (the score in the first column,
its parts in the tooltip): untick one to leave it out, 「選択を一覧から削除」 to
take rows off the list, edit a line by hand. 「通報」 copies the text
(header, lines, footer) and writes the file, as the format says, then adds
the lines to the Esri log table behind the screen (a slow server does not
hold the 通報 back, tsudo 2026-11-28); when that fails, 「再記録」 tries
again (the rows that went in are not added twice). 「コピーのみ」 copies
without recording anything.

A line with a named area the record is only near (近傍, a field's `nearKm`;
tsudo 2026-12-25: the text says it as one holding the record, the screen
draws attention) is orange with 「近傍」 and how far it is, and the count of
those ticked is said over the list. A near country (2026-12-28) is said in the tooltip only.

With 建物台帳 (tsudo 2026-11-30 「通報の方にも入れようやっぱり」,
core/obs/alert_buildings.py): 「抽出」 lists, with the records, the buildings
meeting a geofence whose state became 建設中・解体済み in the period
(「建物の状態の変化も抽出」); 通知 ▸ 建物's 「通報に追加」 adds those chosen
(`add_changes`). Their rows open the building in 「建物」.

Tab 「通報記録」: the log table's rows of a period (and a format): copy
them, go to their record (or building), or delete them so their records can be reported again.
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import QDateTime, Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel,
    QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ..core import audit, classification, edit_stamp, errors
from ..core.esri import EsriError
from ..core.obs.api import (
    OBJECT_LAYERS, OWN_NAMES, AlertItem, AlertSettings, LogRow, Moment, build_lines, earlier_query, history_query, layer_key_problems, load_geofences,
    load_rules, manual_items, name_places, new_alert_batch, object_keys, report_text, reported_ids, score_note, alert_select as select,
    uses_source, alert_write_file as write_file, alert_change_items, alert_pick_changes, alert_ranked, alert_read_sensors,
    alert_sensor_needs, alert_sensor_note, alert_corrected, reported_times,
    alert_item_level as item_level, near_countries_in, near_in,
)
from ..core.obs.api import living
from ..core.obs.api import areas_at, points_of
from ..core.obs.api import AlertLogRepository, RecordQuery, reviews as rv
from ..core.time_zone import format_time
from ..qgis_io.tasks import run_task
from .time_edit import NowBoxes, ZoneTimeEdit
from . import theme
from .docks import ask_no, plain_label, plain_tip
from .fit import fit_text
from .list_views import column_menus
from .text_assist_ui import NoteTranslator

DAY_MS = 86_400_000
#: A line with a named area the record is near, not in (its background and text; 通報済み is yellow elsewhere).
NEAR_ROW, NEAR_TEXT = "#fed7aa", "#7c2d12"


def layer_fields(client, s: AlertSettings, tokens: dict) -> dict[str, list[str]]:
    """The attribute names of the layers the formats' `country.code`… read (those that cannot be read left out)."""
    out = {}
    for name in dict.fromkeys(OBJECT_LAYERS[what][0] for _w, _s, what, _k in object_keys(s, fixed=True) if what in OBJECT_LAYERS):
        source = getattr(s, name)
        if source is None:
            continue
        try:
            out[name] = list(client.layer(source.url, tokens.get(name), refresh=True).field_types)
        except EsriError:
            pass
    return out


def sensor_reader(context, s: Optional[AlertSettings]) -> Optional[Callable]:
    """
    What reads the sensors of the records' images (センサーの種類, core/obs/alert_sensors.py; call it in a task with
    the client and the items: what could not be read comes back) when a format writes them (`sensorKind`,
    `satellite.<key>`, `satellite`); None when none does (nothing is read).
    """
    if not any(alert_sensor_needs(s)):
        return None
    config = context.config
    sats, images = list(config.satellite_catalogs), [*config.image_catalogs, *config.practice_catalogs]

    def read(client, items) -> list[str]:
        return alert_read_sensors(client, items, s, sats, images, lambda: context.satellite_names(client))

    return read


def _ms(edit: ZoneTimeEdit) -> int:
    return edit.ms()


def _time_edit(ms: int) -> ZoneTimeEdit:
    """A time box in the person's zone (日本時間・UTC, ui/time_edit.py)."""
    e = ZoneTimeEdit(ms)
    e.setCalendarPopup(True)
    return e


class AlertDialog(QDialog):
    """「通報」 (kept by the observation dock, one at a time)."""

    def __init__(self, dock, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.dock = dock
        self.setWindowTitle(self.tr("通報"))
        self.resize(900, 600)
        self.items: list[AlertItem] = []
        self.log_rows: list[LogRow] = []
        #: The reported records as they are now (通報後に訂正あり), by id.
        self.log_records: dict = {}
        #: The rows shown: (record id, the line as made) and the format they were made in.
        self._shown_lines: list[tuple[str, str]] = []
        self._shown_format = ""
        #: The rows shown with a named area the record is only near (近傍).
        self._near_rows: set[int] = set()
        self._filling = False
        #: 通報 put out but not in the log table yet (its write failed): (format, items, lines, moment, batch), for 「再記録」.
        self._unlogged: list[tuple] = []
        #: 通報 put out whose write to the log table is under way (same shape as `_unlogged`).
        self._writing: list[tuple] = []
        layout = QVBoxLayout(self)
        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        # 通報文の作成.
        make = QWidget()
        m = QVBoxLayout(make)
        form = QFormLayout()
        self.format_select = QComboBox()
        self.format_select.currentIndexChanged.connect(lambda _i: self._render_lines())
        form.addRow(self.tr("フォーマット"), self.format_select)
        now = QDateTime.currentMSecsSinceEpoch()
        self.by_select = QComboBox()
        self.by_select.addItem(self.tr("登録日時"), "created")
        self.by_select.addItem(self.tr("撮像日時"), "imageTime")
        self.start_edit, self.end_edit = _time_edit(now - DAY_MS), _time_edit(now)
        self.period_now = NowBoxes(self, (self.start_edit, lambda: QDateTime.currentMSecsSinceEpoch() - DAY_MS),
                                   (self.end_edit, QDateTime.currentMSecsSinceEpoch))
        period = QHBoxLayout()
        period.addWidget(self.by_select)
        period.addWidget(self.start_edit, 1)
        period.addWidget(QLabel("〜"))
        period.addWidget(self.end_edit, 1)
        form.addRow(self.tr("期間"), period)
        self.again_check = QCheckBox(self.tr("通報済みを含む"))
        self.again_check.setToolTip(self.tr("通報の表に登録済みの記録も抽出（再通報）"))
        form.addRow(self.again_check)
        # 建物台帳's state changes too (tsudo 2026-11-30): shown with a ledger's changes table and 通報's geofences.
        self.buildings_check = QCheckBox(self.tr("建物の状態の変化も抽出"))
        self.buildings_check.setChecked(True)
        self.buildings_check.setToolTip(self.tr("ジオフェンスに該当する建物のうち、期間内に建設中・解体済みなどに変わったもの（変更の記録日時で判定）も行に追加"))
        form.addRow(self.buildings_check)
        m.addLayout(form)
        row = QHBoxLayout()
        self.pick_button = QPushButton(self.tr("抽出"))
        self.pick_button.setToolTip(self.tr("通報の条件と通報済みの記録を読み込み、条件に合う記録を抽出"))
        self.pick_button.clicked.connect(self.pick)
        row.addWidget(self.pick_button)
        # 英訳 (`textAssist.tasks.translate`): the 備考 in English for a format that writes `note.en` (tsudo 2026-11-19).
        self.translator = NoteTranslator(dock.context.text_assist, self._say, self)
        self.translate_button = QPushButton(self.tr("備考を英訳"))
        self.translate_button.setToolTip(self.tr("一覧の記録の備考を英語に翻訳（この PC の生成 AI）。訳は行で確認してから送信"))
        self.translate_button.clicked.connect(lambda _on=False: self.translate_notes())
        row.addWidget(self.translate_button)
        row.addStretch(1)
        self.drop_button = QPushButton(self.tr("選択を一覧から削除"))
        self.drop_button.setToolTip(self.tr("選択した行を送信せずに一覧から除外（条件に合う記録は次の「抽出」で再び表示）"))
        self.drop_button.clicked.connect(lambda _on=False: self.drop_rows())
        row.addWidget(self.drop_button)
        m.addLayout(row)
        self.near_note = plain_label(QLabel())
        self.near_note.setWordWrap(True)
        theme.tint(self.near_note, "color: #b45309;")
        self.near_note.hide()
        m.addWidget(self.near_note)
        self.lines_table = QTableWidget(0, 2)
        self.lines_table.setHorizontalHeaderLabels([self.tr("通報・重要度"), self.tr("行（編集可）")])
        self.lines_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.lines_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.lines_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.lines_table.itemChanged.connect(lambda _item: self._render_text())
        self.lines_table.itemSelectionChanged.connect(self._update_drop)
        self.lines_table.cellDoubleClicked.connect(lambda r, _c: self._open_item(self.items[r]) if r < len(self.items) else None)
        m.addWidget(self.lines_table, 2)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlaceholderText(self.tr("通報文（ヘッダー・行・フッター）"))
        m.addWidget(self.preview, 1)
        row = QHBoxLayout()
        # Named for what it does with the format chosen (tsudo 2026-11-28, 点検 14: 「通報」 read as sending): `_name_send`.
        self.send_button = QPushButton(self.tr("記録してコピー"))
        self.send_button.clicked.connect(lambda: self.send(record=True))
        self.copy_button = QPushButton(self.tr("記録せずにコピー"))
        self.copy_button.setToolTip(self.tr("通報の表に記録せず、クリップボードへコピー"))
        self.copy_button.clicked.connect(lambda: self.send(record=False))
        self.relog_button = QPushButton(self.tr("再記録"))
        self.relog_button.setToolTip(self.tr("通報の表への記録に失敗した出力済みの通報を再度記録（記録するまで、他の人には通報済みと表示されない）"))
        self.relog_button.clicked.connect(lambda _on=False: self.log_again())
        self.relog_button.hide()
        row.addWidget(self.relog_button)
        row.addStretch(1)
        row.addWidget(self.copy_button)
        row.addWidget(self.send_button)
        m.addLayout(row)
        self.tabs.addTab(make, self.tr("通報文の作成"))

        # 通報記録.
        log = QWidget()
        g = QVBoxLayout(log)
        form = QFormLayout()
        self.log_start, self.log_end = _time_edit(now - 7 * DAY_MS), _time_edit(now + DAY_MS)
        self.log_now = NowBoxes(self, (self.log_start, lambda: QDateTime.currentMSecsSinceEpoch() - 7 * DAY_MS),
                                (self.log_end, lambda: QDateTime.currentMSecsSinceEpoch() + DAY_MS))
        period = QHBoxLayout()
        period.addWidget(self.log_start, 1)
        period.addWidget(QLabel("〜"))
        period.addWidget(self.log_end, 1)
        form.addRow(self.tr("通報日時"), period)
        self.log_format = QComboBox()
        self.log_format.currentIndexChanged.connect(lambda _i: self._render_log())
        form.addRow(self.tr("フォーマット"), self.log_format)
        g.addLayout(form)
        row = QHBoxLayout()
        self.log_button = QPushButton(self.tr("取得"))
        self.log_button.clicked.connect(self.read_log)
        row.addWidget(self.log_button)
        row.addStretch(1)
        g.addLayout(row)
        self.log_table = QTableWidget(0, 6)
        self.log_table.setHorizontalHeaderLabels([self.tr("通報日時"), self.tr("フォーマット"), self.tr("通報者"), self.tr("行"), self.tr("観測ID"),
                                                  self.tr("通報後")])
        self.log_table.horizontalHeaderItem(5).setToolTip(self.tr("通報後に記録が修正された（訂正あり）・削除された（削除あり）"))
        for c in (0, 1, 2):
            self.log_table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self.log_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.log_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.log_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.log_table.cellDoubleClicked.connect(lambda r, _c: self._open_log(self._shown_log()[r]))
        g.addWidget(self.log_table, 1)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.log_columns = column_menus("alert-log", self.log_table, self)
        row = QHBoxLayout()
        self.log_copy = QPushButton(self.tr("選択をコピー"))
        self.log_copy.clicked.connect(self.copy_log)
        self.log_remove = QPushButton(self.tr("選択を削除"))
        self.log_remove.clicked.connect(lambda _on=False: self.remove_log())
        row.addStretch(1)
        row.addWidget(self.log_copy)
        row.addWidget(self.log_remove)
        g.addLayout(row)
        self.tabs.addTab(log, self.tr("通報記録"))

        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.reset()

    # ---- settings ------------------------------------------------------------

    @property
    def settings(self) -> Optional[AlertSettings]:
        return self.dock.context.config.alert_reports

    def _token(self, source) -> Optional[str]:
        return None

    def building_settings(self):
        """建物台帳's settings when its state changes go to 通報 too: its changes table, and 通報's geofences; else None."""
        s, b = self.settings, self.dock.context.config.buildings
        return b if s is not None and s.geofences is not None and b is not None and b.changes is not None else None

    def _categories(self) -> dict:
        names = self.dock.building_categories
        return (names() or {}) if names is not None else {}

    def log_repository(self) -> AlertLogRepository:
        """The alert log's reads and writes (データ窓口), its token as it is now."""
        return AlertLogRepository(self.dock.context.esri(), self.settings, self._token(self.settings.table))

    def reset(self) -> None:
        """The formats of the settings file (again), the default chosen."""
        s = self.settings
        for select_, everything in ((self.format_select, False), (self.log_format, True)):
            was = select_.currentData()
            select_.blockSignals(True)
            select_.clear()
            if everything:
                select_.addItem(self.tr("すべて"), "")
            for f in s.formats if s else []:
                select_.addItem(f.name + (self.tr("（既定）") if f.name == s.default else ""), f.name)
            i = select_.findData(was) if was else -1
            if i < 0 and not everything and s:
                i = select_.findData(s.default)
            select_.setCurrentIndex(max(0, i))
            select_.blockSignals(False)
        # The line says only what is missing, and who sets it (tsudo 2026-11-28: no server's tables on the screen);
        # what the conditions look at goes in 「抽出」's tooltip.
        tip = self.tr("通報の条件と通報済みの記録を読み込み、条件に合う記録を抽出")
        if s is None:
            self.note.setText(self.tr("通報の設定なし（管理者に連絡: alertReports）"))
        else:
            uses = [w for w, on in ((self.tr("ジオフェンス"), s.geofences), (self.tr("地名"), s.named_areas), (self.tr("国"), s.countries)) if on]
            if uses:
                tip += self.tr("（{w}も対象）").format(w="・".join(uses))
            self.note.setText("" if s.table else self.tr("通報済みを記録する表がないため、通報済みの管理なし（管理者に連絡: alertReports.table）"))
        self.note.setVisible(bool(self.note.text()))
        self.pick_button.setToolTip(tip)
        self.buildings_check.setVisible(self.building_settings() is not None)
        for w in (self.pick_button, self.send_button, self.copy_button, self.format_select):
            w.setEnabled(s is not None)
        for w in (self.log_button, self.log_copy, self.log_remove):
            w.setEnabled(bool(s and s.table))
        self._render_lines()

    def _format(self):
        s = self.settings
        return s.format(self.format_select.currentData() or "") if s else None

    def _say(self, text: str) -> None:
        self.status.setText(text)

    def _go(self, record_id: str, read: bool = False) -> None:
        book = self.dock.book
        if book is not None and book.scoped and not read:
            # As it is on the server now.
            self._say(self.tr("観測記録を取得中…"))
            self.dock.fetch(self.tr("観測記録の取得"), lambda b: b.fetch(RecordQuery(ids=(record_id,))),
                            lambda _r: self._go(record_id, True), lambda m: self._say(m))
            return
        if book is not None and not book.scoped and not self.dock.records_ready(lambda: self._go(record_id)):
            self._say(self.tr("観測記録を取得中…"))
            return
        o = book.record(record_id) if book else None
        if o is None:
            self._say(self.tr("観測記録が見つからない（別の保存先か削除済み）: {i}").format(i=record_id))
            return
        self.dock.open_record(o)

    def _open_item(self, item: AlertItem) -> None:
        """A line's record, or its building in 「建物」 (a building's state change)."""
        if item.change is not None:
            self._open_change(item.change.change.id, item.change.change.building)
        else:
            self._go(item.record.id)

    def _open_log(self, row: LogRow) -> None:
        if row.building_change:
            self._open_change(row.obs_id)
        elif row.obs_id:
            self._go(row.obs_id)

    def _open_change(self, change_id: str, building_id: str = "") -> None:
        opener = self.dock.open_building_change
        if opener is None:
            self._say(self.tr("建物の状態の変化（{i}）: 建物ドックは使用不可").format(i=building_id or change_id))
            return
        opener(change_id, building_id)

    # ---- making ---------------------------------------------------------------

    def pick(self) -> None:
        """Reads the rules, geofences and log (in a task), then lists the notable records."""
        s, book = self.settings, self.dock.book
        if s is None or book is None:
            self._say(self.tr("観測記録の保存先なし"))
            return
        if not book.scoped and not self.dock.records_ready(self.pick):
            # Not read yet (no image chosen in 「観測記録」): picked once they are.
            self._say(self.tr("観測記録を取得中…（取得後に抽出）"))
            return
        client = self.dock.context.esri()
        records, levels = list(book.records), book.confidences()
        self.period_now.refresh()
        start, end, by = _ms(self.start_edit), _ms(self.end_edit), self.by_select.currentData()
        again = self.again_check.isChecked()
        held = self._not_logged()
        tokens = {k: self._token(getattr(s, k)) for k in ("rules", "geofences", "named_areas", "countries", "table")}
        scoped = book.scoped
        ledger = self.building_settings() if self.buildings_check.isChecked() else None
        categories = self._categories() if ledger is not None else {}
        sensors = sensor_reader(self.dock.context, s)

        def work(_task):
            rules = load_rules(client, s.rules, tokens["rules"], book.rule_now) if s.rules else None
            fences = load_geofences(client, s.geofences, tokens["geofences"]) if s.geofences else []
            # When each was reported (訂正: changed since, taken again with the format's correctionText).
            times = reported_times(client, s, tokens["table"]) if s.table else {}
            done = set() if again else set(times) | held
            period, history, earlier = records, records, []
            if scoped:
                # A shared store: the records of the period, and those before them around them (for the rarity).
                period = book.fetch(RecordQuery(basis="image" if by == "imageTime" else "created", start=start, end=end, living=True))
                if times:
                    # Those changed in the period (a 訂正 of one reported before, whenever it was made).
                    have = {o.id for o in period}
                    period += [o for o in book.fetch(RecordQuery(basis="updated", start=start, end=end, living=True))
                               if o.id not in have and o.id in times]
                wanted = history_query(living(period), s.score)
                history = book.fetch(wanted) if wanted is not None else period
                # A rule asking how a movable part was before (起立になった): the things' earlier records.
                wanted = earlier_query(living(period), rules)
                earlier = book.fetch(wanted) if wanted is not None else []
            picked = select(period, s, rules, fences, levels, done, start, end, by, history=history, earlier=earlier, reported_at=times)
            if ledger is not None:
                # The buildings meeting a geofence whose state changed in the period (when the change was written).
                picked = alert_ranked(picked + alert_pick_changes(client, ledger, s, fences, start, end, done, categories=categories))
            # The places and countries of the records picked: from the squares kept (place_cache), the server
            # asked only for squares not kept; 抽出 asks whether the layers changed since (`fresh`).
            points = points_of(picked)
            named = areas_at(client, s.named_areas, points, tokens["named_areas"], fresh=True, near_km=s.near_km)
            countries = areas_at(client, s.countries, points, tokens["countries"], fresh=True, near_km=s.near_country_km)
            name_places(picked, named, countries, levels, s)
            # What took their images (センサーの種類) when a format writes it.
            notes = sensors(client, picked) if sensors is not None else []
            return picked, rules, layer_key_problems(s, layer_fields(client, s, tokens)), notes

        def finished(result) -> None:
            self.pick_button.setEnabled(True)
            picked, rules, problems, notes = result
            if not again:
                # Put out while this was read (not in the log table yet): not listed again.
                out = self._not_logged()
                picked = [i for i in picked if i.record.id not in out]
            ids = {i.record.id for i in picked}
            # Records added by hand stay first (unless picked by the conditions too); those picked follow, highest score first.
            self.items = [i for i in self.items if i.manual and i.record.id not in ids] + picked
            self._render_lines()
            rule_note = "" if rules is None else self.tr("（条件 {n} 件）").format(n=len(rules))
            changes = sum(1 for i in self.items if i.change is not None)
            said = self.tr("{n} 件を抽出{r}").format(n=len(self.items), r=rule_note) + (
                self.tr("。うち建物の状態の変化 {n} 件").format(n=changes) if changes else "")
            if problems:
                # country.CODE… the layer has no attribute for: written empty (a typo, or a field not added yet).
                said += self.tr("。フォーマットの属性に注意: ") + " / ".join(problems)
                self.dock.iface.messageBar().pushWarning(self.tr("通報"), plain_tip(" / ".join(problems)))
            if notes:
                # A satellite catalog not read, satellite.X no row has: written empty.
                said += self.tr("。センサーの種類に注意: ") + " / ".join(notes)
            self._say(said)

        def failed(message: str) -> None:
            self.pick_button.setEnabled(True)
            self._say(self.tr("抽出に失敗: {m}").format(m=message))

        self.pick_button.setEnabled(False)
        self._say(self.tr("抽出中…"))
        run_task(self.tr("通報の抽出"), work, finished, failed)

    def add_records(self, records) -> None:
        """
        Adds records by hand (「通報に追加」), whether or not they meet the
        conditions: their geofences and whether they were reported are read in a task.
        """
        s = self.settings
        records = [o for o in records if o.deleted_at is None and all(i.record.id != o.id for i in self.items)]
        if s is None or not records:
            self._say(self.tr("追加する記録なし（一覧に追加済みの記録は対象外）") if s else self.tr("通報の設定なし（管理者に連絡: alertReports）"))
            return
        self.tabs.setCurrentIndex(0)
        client = self.dock.context.esri()
        tokens = {k: self._token(getattr(s, k)) for k in ("geofences", "named_areas", "countries", "table")}
        book = self.dock.book
        history, levels = (list(book.records), book.confidences()) if book else ([], [])
        scoped = book is not None and book.scoped
        held = self._not_logged()
        sensors = sensor_reader(self.dock.context, s)

        def work(_task):
            nonlocal history
            if scoped:
                wanted = history_query(records, s.score)
                history = book.fetch(wanted) if wanted is not None else records
            fences = load_geofences(client, s.geofences, tokens["geofences"]) if s.geofences else []
            times = reported_times(client, s, tokens["table"], ids=[o.id for o in records]) if s.table else {}
            done = set(times) | held
            points = points_of(records)
            named = areas_at(client, s.named_areas, points, tokens["named_areas"], near_km=s.near_km)
            countries = areas_at(client, s.countries, points, tokens["countries"], near_km=s.near_country_km)
            items = manual_items(records, fences, s, levels, history, named, countries)
            for i in items:
                i.correction = alert_corrected(i.record, times)
            notes = sensors(client, items) if sensors is not None else []
            return items, done, notes

        def finished(result) -> None:
            added, done, notes = result
            added = self.add_items(added)
            again = sum(1 for i in added if i.record.id in done)
            note = self.tr("（うち通報済み {n} 件）").format(n=again) if again else ""
            said = self.tr("手動で {n} 件を追加{a}").format(n=len(added), a=note)
            self._say(said + (self.tr("。センサーの種類に注意: ") + " / ".join(notes) if notes else ""))

        def failed(message: str) -> None:
            # Added all the same: only the geofence names are missing.
            self.items = manual_items(records, (), s, levels, history) + self.items
            self._render_lines()
            self._say(self.tr("手動で {n} 件を追加（ジオフェンス・地名・国・通報済みの確認に失敗: {m}）").format(n=len(records), m=message))

        self._say(self.tr("追加中…"))
        run_task(self.tr("通報への追加"), work, finished, failed)

    def add_changes(self, notices) -> None:
        """
        Adds buildings' state changes by hand (通知 ▸ 建物's 「通報に追加」; core/buildings.StateNotice): the geofences
        they meet, their places and whether they were reported read in a task.
        """
        s = self.settings
        if s is None:
            self._say(self.tr("通報の設定なし（管理者に連絡: alertReports）"))
            return
        categories = self._categories()
        have = {i.record.id for i in self.items}
        first = [i for i in alert_change_items(notices, (), None, categories, manual=True) if i.record.id not in have]
        if not first:
            self._say(self.tr("追加する建物の変化なし（一覧に追加済みのものは対象外）"))
            return
        self.tabs.setCurrentIndex(0)
        client = self.dock.context.esri()
        tokens = {k: self._token(getattr(s, k)) for k in ("geofences", "named_areas", "countries", "table")}
        chosen = [i.change for i in first]
        held = self._not_logged()
        sensors = sensor_reader(self.dock.context, s)

        def work(_task):
            fences = load_geofences(client, s.geofences, tokens["geofences"]) if s.geofences else []
            done = reported_ids(client, s, tokens["table"], ids=[i.record.id for i in first]) | held if s.table else set()
            items = alert_change_items(chosen, fences, s, categories, manual=True)
            points = points_of(items)
            named = areas_at(client, s.named_areas, points, tokens["named_areas"], near_km=s.near_km)
            countries = areas_at(client, s.countries, points, tokens["countries"], near_km=s.near_country_km)
            name_places(items, named, countries, settings=s)
            if sensors is not None:
                sensors(client, items)  # (the image the change was seen on: the image catalog's sensor)
            return items, done

        def finished(result) -> None:
            items, done = result
            added = self.add_items(items)
            again = sum(1 for i in added if i.record.id in done)
            note = self.tr("（うち通報済み {n} 件）").format(n=again) if again else ""
            self._say(self.tr("建物の状態の変化 {n} 件を追加{a}").format(n=len(added), a=note))

        def failed(message: str) -> None:
            added = self.add_items(first)
            self._say(self.tr("建物の状態の変化 {n} 件を追加（ジオフェンス・地名・国・通報済みの確認に失敗: {m}）").format(n=len(added), m=message))

        self._say(self.tr("追加中…"))
        run_task(self.tr("通報への追加"), work, finished, failed)

    def add_items(self, items: list[AlertItem]) -> list[AlertItem]:
        """Puts records (already chosen) at the top of the list, those not there yet; the ones added."""
        ids = {i.record.id for i in self.items}
        added = [i for i in items if i.record.id not in ids]
        self.items = added + self.items
        self._render_lines()
        return added

    def _chosen_rows(self) -> list[int]:
        """The rows selected in the list (those of a record)."""
        return sorted({i.row() for i in self.lines_table.selectedIndexes() if i.row() < len(self.items)})

    def _update_drop(self) -> None:
        self.drop_button.setEnabled(bool(self._chosen_rows()))

    def drop_rows(self, rows: Optional[list[int]] = None) -> None:
        """
        「選択を一覧から削除」: the selected rows (or `rows`) out of the list,
        not sent; nothing is written. The rows left keep their ticks and edits;
        a record meeting the conditions is listed again by the next 「抽出」.
        """
        rows = self._chosen_rows() if rows is None else sorted({r for r in rows if 0 <= r < len(self.items)})
        if not rows:
            self._say(self.tr("一覧から削除する行なし（行を選択）"))
            return
        gone = set(rows)
        self.items = [i for r, i in enumerate(self.items) if r not in gone]
        self._render_lines()
        self._say(self.tr("{n} 件を一覧から削除（通報の表はそのまま）").format(n=len(rows)))

    def _moment(self, count: int) -> Moment:
        book = self.dock.book
        return Moment(now=QDateTime.currentMSecsSinceEpoch(), user=edit_stamp.user_name(), count=count,
                      names=book.class_names if book is not None else OWN_NAMES)

    def _kept_rows(self) -> dict[str, tuple[bool, Optional[str]]]:
        """
        What the person did to the rows shown, by record: unticked, and the
        line edited by hand (kept while the format is the same), so that adding
        records or picking again does not undo it.
        """
        kept: dict[str, tuple[bool, Optional[str]]] = {}
        same_format = self._shown_format == (self.format_select.currentData() or "")
        for r, (record_id, line) in enumerate(self._shown_lines):
            check, cell = self.lines_table.item(r, 0), self.lines_table.item(r, 1)
            if check is None or cell is None:
                continue
            edited = cell.text() if same_format and cell.text() != line else None
            kept[record_id] = (check.checkState() == Qt.CheckState.Checked, edited)
        return kept

    def _needs_english(self) -> bool:
        fmt = self._format()
        return fmt is not None and uses_source(fmt, "note.en")

    def translate_notes(self) -> bool:
        """「備考を英訳」: the 備考 of the records listed in English (`note.en`), then the lines again; 「英訳を中止」 while it runs."""
        t = self.translator
        if t.running:
            t.cancel()
            return False

        def done() -> None:
            self.translate_button.setText(self.tr("備考を英訳"))
            self._render_lines()

        def failed(message: str) -> None:
            self.translate_button.setText(self.tr("備考を英訳"))
            self._say(self.tr("英訳を中止") if message == "取消" else self.tr("英訳に失敗: {m}").format(m=message))

        started = t.translate([i.record.note for i in self.items], done, failed)
        if started and t.running:
            self.translate_button.setText(self.tr("英訳を中止"))
        return started

    def _name_send(self, fmt) -> None:
        """The send button's name and tooltip: what it does with the format (通報の表, clipboard, file); nothing is sent out."""
        table = bool(self.settings and self.settings.table)
        outs = [w for w, on in ((self.tr("コピー"), fmt is None or fmt.clipboard), (self.tr("ファイルに保存"), fmt is not None and fmt.file)) if on]
        if len(outs) == 2:
            outs = [self.tr("コピー・保存")]
        what = (self.tr("記録して") if table else "") + "".join(outs) if outs else self.tr("記録")
        self.send_button.setText(what)
        steps = ([self.tr("通報の表に記録")] if table else []) + \
                ([self.tr("クリップボードへコピー")] if fmt is None or fmt.clipboard else []) + \
                ([self.tr("ファイルに保存")] if fmt is not None and fmt.file else [])
        self.send_button.setToolTip(self.tr("チェックした記録を{s}。外部へは送信しない（送信は貼り付け先で行う）").format(s="・".join(steps) or self.tr("記録")))

    def _render_lines(self) -> None:
        fmt = self._format()
        self._name_send(fmt)
        english = self._needs_english() and self.translator.offered
        self.translate_button.setVisible(english)
        for item in self.items:
            item.note_en = self.translator.known.get(item.record.note.strip(), "") if item.record.note else ""
        missing = bool(self.translator.missing(i.record.note for i in self.items))
        # 「英訳を中止」 while it runs; else only while some 備考 has no English yet.
        self.translate_button.setEnabled(self.translator.running or missing)
        if english and missing and not self.translator.running:
            self._say(self.tr("このフォーマットは備考の英訳（note.en）を使用: 「備考を英訳」で作成（未作成の行は空）"))
        kept = self._kept_rows()
        self._filling = True
        self.lines_table.blockSignals(True)
        self.lines_table.setRowCount(0)
        at = self._moment(len(self.items))
        lines = build_lines(self.items, fmt, at) if fmt else []
        self._near_rows = set()
        self._shown_lines = [(i.record.id, line) for i, line in zip(self.items, lines)]
        self._shown_format = self.format_select.currentData() or ""
        for r, line in enumerate(lines):
            self.lines_table.insertRow(r)
            item = self.items[r] if r < len(self.items) else None
            ticked, edited = kept.get(item.record.id, (True, None)) if item is not None else (True, None)
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            check.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
            self.lines_table.setItem(r, 0, check)
            cell = QTableWidgetItem(edited if edited is not None else line)
            near, tips = self._near_said(item, fmt, at)
            marks = [self.tr("近傍")] if near else []
            if near:
                self._near_rows.add(r)
            if item is not None and item.change is not None:
                marks.append(self.tr("建物"))
                tips.append(self.tr("建物の状態の変化: {b} {n}（ダブルクリックで建物ドックを表示）").format(b=item.record.object_name, n=item.record.note))
            if item is not None and item.manual:
                tips.append(self.tr("手動で追加（条件に関係なく通報）"))
                marks.append(self.tr("手動"))
            if item is not None and item.correction:
                marks.append(self.tr("訂正"))
                tips.append(self.tr("訂正: 通報後に修正した記録（行に「{t}」）").format(t=fmt.correction_text))
            if item is not None and rv.unconfirmed(item.record):
                # 確認の流れ (tsudo 2026-12-05): 作業中 records go too, marked.
                marks.append(self.tr("未確認"))
                tips.append(self.tr("未確認（{s}）: まだ確認されていない記録").format(s=item.record.review_state))
            if item is not None and english and item.note_en:
                check_note = self.translator.checks.get(item.record.note.strip())
                tips.append(self.tr("備考の英訳（生成 AI）: {e}").format(e=item.note_en) + (self.tr("（確認: {c}）").format(c=check_note) if check_note else ""))
            if item is not None and item.parts_met:
                tips.append(self.tr("可動部: {p}").format(p="・".join(item.parts_met)))
            if item is not None and item.sensor is not None:
                tips.append(alert_sensor_note(item.sensor))
            if item is not None and item.score is not None:
                marks.append(f"{item.score:g}")
                tips.append(self.tr("重要度 {s}: {p}").format(s=f"{item.score:g}", p=score_note(item)))
            if marks:
                check.setText(" ".join(marks))
            if tips:
                check.setToolTip(plain_tip("\n".join(tips)))
                cell.setToolTip(plain_tip("\n".join(tips)))
            if near:
                for c in (check, cell):
                    c.setBackground(QColor(NEAR_ROW))
                    c.setForeground(QColor(NEAR_TEXT))
            self.lines_table.setItem(r, 1, cell)
        self.lines_table.blockSignals(False)
        self._filling = False
        self._update_drop()
        self._render_text()

    def _near_said(self, item: Optional[AlertItem], fmt, at: Moment) -> tuple[bool, list[str]]:
        """Whether a line has a named area the record is only near (近傍: its row orange), and what is said of the areas and countries it is near."""
        if item is None:
            return False, []
        near, abroad = near_in(item, fmt, at), near_countries_in(item, fmt, at)
        tips = []
        if near:
            tips.append(self.tr("近傍の地域: {n}（記録は範囲の外。通報文では区別なし）").format(n="、".join(n.text() for n in near)))
        if abroad:
            # (Said, not coloured: a ship is outside the land of any country.)
            tips.append(self.tr("近傍の国: {n}（記録は範囲の外。通報文では区別なし）").format(n="、".join(n.text() for n in abroad)))
        return bool(near), tips

    def chosen(self) -> tuple[list[AlertItem], list[str]]:
        """The ticked records and their lines (as edited)."""
        items, lines = [], []
        for r, item in enumerate(self.items):
            check, cell = self.lines_table.item(r, 0), self.lines_table.item(r, 1)
            if check is not None and check.checkState() == Qt.CheckState.Checked:
                items.append(item)
                lines.append(cell.text() if cell else "")
        return items, lines

    def text(self, at: Optional[Moment] = None) -> str:
        fmt = self._format()
        items, lines = self.chosen()
        return report_text(lines, fmt, at or self._moment(len(items))) if fmt else ""

    def _render_text(self) -> None:
        if not self._filling:
            self.preview.setPlainText(self.text().replace("\r\n", "\n"))
            self._render_near()

    def _render_near(self) -> None:
        """How many of the lines ticked have a named area the record is only near (近傍)."""
        n = sum(1 for r in self._near_rows if self.lines_table.item(r, 0).checkState() == Qt.CheckState.Checked)
        self.near_note.setText(self.tr("近傍の地域を使用した行 {n} 件（橙）: 記録は範囲の外。地域と距離は行にマウスポインタを合わせて確認").format(n=n) if n else "")
        self.near_note.setVisible(bool(n))

    def send(self, record: bool = True, after: Optional[Callable[[str], None]] = None) -> None:
        """
        「記録してコピー」 and the like (`_name_send`): the clipboard and the file as the format says, at once, then the
        lines to the log table (in a task: a slow server does not hold the 通報 back, tsudo 2026-11-28; when it fails,
        「再記録」); 「記録せずにコピー」 (record False): the clipboard only. `after`: what was said once all is done.
        """
        s, fmt = self.settings, self._format()
        items, lines = self.chosen()
        if s is None or fmt is None:
            return
        if not items:
            self._say(self.tr("通報する記録なし（抽出してチェック）"))
            return
        at = self._moment(len(items))
        text = report_text(lines, fmt, at)
        # The text and its file are as the receivers' format says: the 機密区分 in the audit log only.
        level = classification.of_items("alert-text", (item_level(i) for i in items))
        if not record:
            QApplication.clipboard().setText(text)
            audit.record("copy", "alert-text", count=len(items), detail=classification.detail(level), text=text)
            self._say(self.tr("{n} 件をクリップボードへコピー（通報の表には記録せず）").format(n=len(items)))
            return
        said = []
        if fmt.clipboard:
            QApplication.clipboard().setText(text)
            audit.record("copy", "alert-text", count=len(items), detail=classification.detail(level), text=text)
            said.append(self.tr("クリップボードへコピー"))
        if fmt.file:
            try:
                path, replaced = write_file(text, fmt, at)
                audit.record("export", "alert-text", path, count=len(items), detail=classification.detail(level), file=path)
                said.append(self.tr("ファイル {p}").format(p=path))
                if replaced:
                    said.append(self.tr("{enc} で書き込み不可の文字を ? に置き換え").format(enc=fmt.file.encoding))
            except (OSError, ValueError) as error:
                reason, detail = errors.describe(error)
                said.append(self.tr("ファイルの書き込みに失敗: {e}").format(e=reason))
                audit.error("file-save", getattr(error, "filename", None) or "", reason, detail={"what": "alert-text", "said": detail})
        if not s.table:
            message = self.tr("{n} 件を通報: ").format(n=len(items)) + "・".join(said or [self.tr("出力先なし")])
            self._say(message)
            if after:
                after(message)
            return
        # Put out: off the list now (pressed again, not put out twice); others see it 通報済み once logged.
        sent = {i.record.id for i in items}
        self.items = [i for i in self.items if i.record.id not in sent]
        self._render_lines()
        self._say(self.tr("{n} 件を出力: ").format(n=len(items)) + "・".join(said or [self.tr("出力先なし")]) +
                  self.tr("（通報の表へ記録中）"))
        self._log((fmt, items, lines, at, new_alert_batch()), said, after)

    def _log(self, job: tuple, said: Optional[list[str]] = None, after: Optional[Callable[[str], None]] = None) -> None:
        """A 通報 put out written to the log table (in a task); kept for 「再記録」 when it fails."""
        fmt, items, lines, at, batch = job
        again = said is None
        repo = self.log_repository()
        self._writing.append(job)

        def logged(n: int) -> None:
            self._writing.remove(job)
            if job in self._unlogged:
                self._unlogged.remove(job)
            self._render_relog()
            self.dock.mark_reported({i.record.id for i in items})
            parts = [self.tr("通報の表に {n} 件").format(n=n), *(said or [])]
            message = self.tr("{n} 件を通報: ").format(n=len(items)) + "・".join(parts)
            self._say(message)
            if after:
                after(message)

        def failed(message: str) -> None:
            self._writing.remove(job)
            if job not in self._unlogged:
                self._unlogged.append(job)
            self._render_relog()
            text = self.tr("{n} 件は出力済み。通報の表への記録に失敗: {m}（「再記録」で再試行。記録するまで、他の人には通報済みと表示されない）").format(
                n=len(items), m=message)
            self._say(text)
            self.dock.iface.messageBar().pushWarning(self.tr("通報"), plain_tip(text))
            self.dock.refresh_reported()  # some rows may have gone in
            if after:
                after(text)

        write = repo.write_log_again if again else repo.write_log
        run_task(self.tr("通報の記録"), lambda _t: write(fmt, items, lines, at, batch), logged, failed)

    def _not_logged(self) -> set[str]:
        """
        The records put out whose lines are not in the log table yet (being written, or the write failed): 抽出 and
        「通報に追加」 take them as 通報済み (the server does not know them yet), so they are not put out twice.
        """
        return {i.record.id for job in (*self._writing, *self._unlogged) for i in job[1]}

    def log_again(self) -> None:
        """「再記録」: each 通報 put out and not logged written to the log table again (its rows that went in not added twice)."""
        jobs = list(self._unlogged)
        if not jobs:
            return
        self._say(self.tr("通報 {n} 件分を通報の表へ記録中").format(n=len(jobs)))
        for job in jobs:
            self._log(job)

    def _render_relog(self) -> None:
        n = len(self._unlogged)
        self.relog_button.setVisible(bool(n))
        self.relog_button.setText(self.tr("再記録") if n <= 1 else self.tr("再記録（{n} 回分）").format(n=n))

    # ---- the log ------------------------------------------------------------

    def read_log(self) -> None:
        s = self.settings
        if s is None or s.table is None:
            return
        repo = self.log_repository()
        self.log_now.refresh()
        start, end = _ms(self.log_start), _ms(self.log_end)

        def finished(rows) -> None:
            self.log_button.setEnabled(True)
            self.log_rows = rows
            self._render_log()
            self._read_log_records(rows)
            self._say(self.tr("通報記録 {n} 件").format(n=len(rows)))

        def failed(message: str) -> None:
            self.log_button.setEnabled(True)
            self._say(self.tr("通報記録の取得に失敗: {m}").format(m=message))

        self.log_button.setEnabled(False)
        run_task(self.tr("通報記録の取得"), lambda _t: repo.load_log(start, end), finished, failed)

    def _read_log_records(self, rows: list[LogRow]) -> None:
        """The records reported, read now (whether they were changed after: 通報後に訂正あり, tsudo 2026-12-05)."""
        book = getattr(self.dock, "book", None)
        ids = sorted({r.obs_id for r in rows if r.obs_id and not r.building_change})
        if book is None or not ids:
            return

        def found(records) -> None:
            self.log_records = {o.id: o for o in records}
            self._render_log()

        self.dock.do(self.tr("通報した記録の取得"), lambda b: b.read_ids(ids), after=found, failed=lambda _m: None, read=True)

    def after_report(self, row: LogRow) -> str:
        """「訂正あり」 when the record was changed after it was reported, 「削除あり」 when deleted; '' otherwise."""
        o = self.log_records.get(row.obs_id)
        if o is None or row.reported_at is None:
            return ""
        if o.deleted_at is not None and o.deleted_at > row.reported_at:
            return self.tr("削除あり")
        if o.updated_at is not None and o.updated_at > row.reported_at:
            return self.tr("訂正あり")
        return ""

    def _shown_log(self) -> list[LogRow]:
        name = self.log_format.currentData() or ""
        return [r for r in self.log_rows if not name or r.format == name]

    def _render_log(self) -> None:
        s = self.settings
        fmt = s.format() if s else None
        self.log_table.setRowCount(0)
        for r, row in enumerate(self._shown_log()):
            self.log_table.insertRow(r)
            when = "" if row.reported_at is None or fmt is None else str(format_time(row.reported_at, "%Y-%m-%d %H:%M:%S", fmt.time_zone))
            after = self.after_report(row)
            for c, v in enumerate((when, row.format, row.reported_by, row.text, row.obs_id, after)):
                cell = QTableWidgetItem(v)
                if c == 4 and row.building_change:
                    cell.setToolTip(self.tr("建物の状態の変化（変更 ID）。ダブルクリックで建物ドックを表示"))
                if c == 5 and after:
                    cell.setForeground(QColor("#c2410c"))
                    cell.setToolTip(self.tr("通報後に記録の変更あり。現在の記録はダブルクリックで表示"))
                self.log_table.setItem(r, c, cell)

    def _selected_log(self) -> list[LogRow]:
        shown = self._shown_log()
        rows = sorted({i.row() for i in self.log_table.selectedIndexes()})
        return [shown[r] for r in rows if r < len(shown)]

    def copy_log(self) -> None:
        rows = self._selected_log() or self._shown_log()
        text = "".join(r.text + "\r\n" for r in rows)
        QApplication.clipboard().setText(text)
        audit.record("copy", "alert-log", count=len(rows), detail=classification.detail(classification.of_items("alert-log", (r.level for r in rows))), text=text)
        self._say(self.tr("{n} 行をクリップボードへコピー").format(n=len(rows)))

    def remove_log(self, confirm: bool = True) -> None:
        s, rows = self.settings, self._selected_log()
        if s is None or not rows:
            self._say(self.tr("削除する行を選択"))
            return
        if confirm and not ask_no(self, self.tr("通報記録の削除"),
                                  self.tr("選択した {n} 行を通報済みから削除（その記録は次の抽出で再び表示）").format(n=len(rows)), yes=self.tr("削除")):
            return
        repo = self.log_repository()

        def finished(n: int) -> None:
            gone = {id(r) for r in rows}
            self.log_rows = [r for r in self.log_rows if id(r) not in gone]
            self._render_log()
            self.dock.refresh_reported()  # another format's row may keep a record reported
            self._say(self.tr("通報記録 {n} 行を削除").format(n=n))

        run_task(self.tr("通報記録の削除"), lambda _t: repo.remove_log(rows), finished,
                 lambda m: self._say(self.tr("通報記録の削除に失敗: {m}").format(m=m)))
