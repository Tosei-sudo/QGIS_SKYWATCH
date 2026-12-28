"""
「参考情報の取り込み（JSON）」 (core/reference_import.py): a JSON file of infos
(the shape: resources/schemas/reference-info.schema.json), tried at once
(what each row would become: 新規・更新・変更なし・重複・エラー, with what
changes and why), then 「取り込み」 into the info layer. The dock then lists
the infos imported on their own.

「地名の対応」 (tsudo, 2026-11-30: 「一致する地名がないときに新規で作ったり、
既存と繋ぎ変えたりしたいな〜」): the ways the file writes `area`, one line
each, open at once when some come to no area. On the lines chosen:
「既存の地名に繋ぐ…」 (similar names first; a text found by itself too: 繋ぎ
変え), 「新しい地名を作る…」 (ui/new_area_dialog.py; only for a text found
nowhere), 「地名なしで取り込む」, 「元に戻す」. Each choice tries the file
again; the choices stay while the window is open (another file too). A text
found nowhere and linked is added to the area's 別名 on importing (the
check, on at first). Nothing is written before 「取り込み」.

地名なしでも取り込む (tsudo, 2026-12-07): a text found nowhere or twice no
longer stops its rows; they go in without an area, the text kept in メモ
(core/reference_import.py). 地名の対応 still opens on such texts, in the
warning colour, to link them or make an area if wanted.
"""
from __future__ import annotations

import os
from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)
from qgis.PyQt import sip

from . import theme
from ..core import reference_import as ri
from ..core.reference_info import local_text
from .docks import plain_label, plain_tip
from .fit import fit_text
from .flow_layout import FlowLayout
from .fold import Fold
from .table_fill import filling

COLUMNS = ("行", "動作", "題名", "出来事の日時", "場所", "内容")
AREA_COLUMNS = ("ファイルの書き方", "行", "対応")
#: The lines 地名の対応 shows without scrolling.
AREA_ROWS = 5
#: How a row's area was settled by hand, after its name in 「場所」.
AREA_HOW = {ri.LINKED: "（紐付け変更）", ri.MADE: "（取り込みで作成）"}
#: The actions' colours in the table.
COLOURS = {ri.NEW: "#15803d", ri.UPDATE: "#1d4ed8", ri.SAME: "#6b7280", ri.DUPLICATE: "#6b7280", ri.ERROR: "#b91c1c"}
WARNING_COLOUR = "#b45309"
#: Rows shown in the table (all are counted and imported).
SHOWN_ROWS = 2000
FILE_FILTER = "JSON (*.json);;すべてのファイル (*)"


class ReferenceImportDialog(QDialog):
    def __init__(self, dock, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.dock = dock
        self.path = ""
        self.data: Optional[ri.ImportFile] = None
        self.plan: Optional[ri.ImportPlan] = None
        self.result: Optional[ri.ImportResult] = None
        self._running = False
        #: 地名の対応 by hand (ri.AreaChoice by ri.area_key(text)), kept while the window is open.
        self.choices: dict = {}
        self._new_area: Optional[QDialog] = None
        self._again = False
        self.setWindowTitle(self.tr("参考情報の取り込み（JSON）"))
        self.resize(940, 600)
        main = QVBoxLayout(self)
        intro = plain_label(QLabel(self.tr(
            "JSON ファイルの参考情報をまとめて登録・更新します。id が同じものは更新（書いたキーだけ）、id のないものは"
            "題名・出来事の日時・出典が同じなら重複として飛ばします。形は JSON Schema "
            "mikage/resources/schemas/reference-info.schema.json のとおり。")))
        intro.setWordWrap(True)
        main.addWidget(intro)
        row = QHBoxLayout()
        self.file_edit = QLineEdit()
        self.file_edit.setReadOnly(True)
        self.file_edit.setPlaceholderText(self.tr("取り込む JSON ファイル"))
        choose = QPushButton(self.tr("参照"))
        choose.clicked.connect(lambda: self.choose_file())
        self.try_button = QPushButton(self.tr("再試行"))
        self.try_button.setToolTip(self.tr("ファイルを読み直して、現在の参考情報と照らし合わせる（保存はしない）"))
        self.try_button.clicked.connect(lambda: self.try_run())
        self.try_button.setEnabled(False)
        row.addWidget(self.file_edit, 1)
        row.addWidget(choose)
        row.addWidget(self.try_button)
        main.addLayout(row)
        self.summary = plain_label(QLabel())
        theme.tint(self.summary, "font-weight: bold;")
        self.summary.setWordWrap(True)
        main.addWidget(self.summary)
        self.notes = plain_label(QLabel())
        self.notes.setWordWrap(True)
        theme.tint(self.notes, f"color: {WARNING_COLOUR};")
        self.notes.hide()
        main.addWidget(self.notes)
        self._build_areas(main)
        self.problems_only = QCheckBox(self.tr("エラー・注意の行のみ"))
        self.problems_only.toggled.connect(lambda _on: self._render())
        main.addWidget(self.problems_only)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        for column, width in ((2, 160), (4, 185)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(column, width)
        header.setStretchLastSection(True)
        main.addWidget(self.table, 1)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        main.addWidget(self.status)
        buttons = QDialogButtonBox()
        self.import_button = buttons.addButton(self.tr("取り込み"), QDialogButtonBox.ButtonRole.AcceptRole)
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(lambda: self.run_import())
        close = buttons.addButton(self.tr("閉じる"), QDialogButtonBox.ButtonRole.RejectRole)
        close.clicked.connect(self.reject)
        main.addWidget(buttons)
        self.finished.connect(self._closed)

    def _build_areas(self, main: QVBoxLayout) -> None:
        self.areas_fold = Fold(self.tr("地名の対応"))
        box = QVBoxLayout(self.areas_fold.body)
        box.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.areas_hint = plain_label(QLabel())
        self.areas_hint.setWordWrap(True)
        self.unsettled_only = QCheckBox(self.tr("未確定のみ"))
        self.unsettled_only.setChecked(True)
        self.unsettled_only.toggled.connect(lambda _on: self._render_areas())
        top.addWidget(self.areas_hint, 1)
        top.addWidget(self.unsettled_only)
        box.addLayout(top)
        self.area_table = QTableWidget(0, len(AREA_COLUMNS))
        self.area_table.setHorizontalHeaderLabels([self.tr(c) for c in AREA_COLUMNS])
        self.area_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.area_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.area_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.area_table.verticalHeader().hide()
        header = self.area_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.area_table.setColumnWidth(0, 180)
        header.setStretchLastSection(True)
        self.area_table.itemSelectionChanged.connect(self._update_area_buttons)
        self.area_table.itemDoubleClicked.connect(lambda _i: self.link_chosen())
        box.addWidget(self.area_table)
        buttons = FlowLayout()
        self.link_button = QPushButton(self.tr("既存の地名に紐付け…"))
        self.link_button.setToolTip(self.tr("選んだ書き方を、選んだ地名にする（似た名前が候補として上に出ます）"))
        self.link_button.clicked.connect(lambda _on=False: self.link_chosen())
        self.make_button = QPushButton(self.tr("新しい地名を作成…"))
        self.make_button.setToolTip(self.tr("見つからない書き方を新しい地名にする（保存は「取り込み」のとき）"))
        self.make_button.clicked.connect(lambda _on=False: self.make_chosen())
        self.none_button = QPushButton(self.tr("地名なしで取り込み"))
        self.none_button.setToolTip(self.tr("選んだ書き方を地名なしにする（新規は地名なし、更新は今の地名のまま。書き方はメモに残す）"))
        self.none_button.clicked.connect(lambda _on=False: self.set_choice(self.chosen_lines(), ri.AreaChoice(ri.NONE)))
        self.reset_button = QPushButton(self.tr("元に戻す"))
        self.reset_button.setToolTip(self.tr("決めた対応をやめて、ファイルどおりに探す"))
        self.reset_button.clicked.connect(lambda _on=False: self.set_choice(self.chosen_lines(), None))
        for b in (self.link_button, self.make_button, self.none_button, self.reset_button):
            buttons.addWidget(b)
        box.addLayout(buttons)
        self.alias_check = QCheckBox(self.tr("見つからなかった書き方は、紐付けた地名の別名に追加（次回から自動で一致）"))
        self.alias_check.setChecked(True)
        self.alias_check.toggled.connect(lambda _on: self.try_run())
        box.addWidget(self.alias_check)
        self.areas_fold.hide()
        main.addWidget(self.areas_fold)
        self._update_area_buttons()

    # ---- 地名の対応 -----------------------------------------------------------------------------

    def _shown_lines(self) -> list:
        plan = self.plan
        if plan is None:
            return []
        return [a for a in plan.areas if not self.unsettled_only.isChecked() or not a.settled or a.key in self.choices]

    def _render_areas(self) -> None:
        plan = self.plan
        lines = plan.areas if plan is not None else []
        checked = bool(lines) and any(a.state != ri.UNCHECKED for a in lines)
        self.areas_fold.setVisible(checked)
        if not checked:
            self.area_table.setRowCount(0)
            return
        unsettled = plan.unsettled
        rows = sum(len(a.rows) for a in unsettled)
        self.areas_fold.set_summary(self.tr("一致しない {n} つ・{r} 行は地名なし").format(n=len(unsettled), r=rows) if unsettled
                                    else self.tr("すべて決まっている {n} つ").format(n=len(lines)))
        if unsettled:
            self.areas_hint.setText(self.tr("一致しない書き方 {n} つ（{r} 行）は地名なしで取り込みます（書き方はメモに残る）。"
                                            "地名を付けるなら選んで下のボタンで").format(n=len(unsettled), r=rows))
        else:
            self.areas_hint.setText(self.tr("ファイルの地名の書き方 {n} つ。選んで「既存の地名に紐付け…」で紐付けを変更").format(n=len(lines)))
        chosen = {a.key for a in self.chosen_lines()}
        shown = self._shown_lines()
        self.area_table.blockSignals(True)
        with filling(self.area_table):
            self.area_table.setRowCount(len(shown))
            for i, a in enumerate(shown):
                for j, v in enumerate((a.text, str(len(a.rows)), a.text_of_state)):
                    item = QTableWidgetItem(v)
                    item.setData(Qt.ItemDataRole.UserRole, a.key)
                    if j == 1:
                        item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                    if j == 2:
                        item.setToolTip(plain_tip(a.why if not a.settled else v))
                        if not a.settled:
                            item.setForeground(QBrush(QColor(WARNING_COLOUR)))
                        elif a.state in (ri.LINKED, ri.MADE, ri.NO_AREA):
                            item.setForeground(QBrush(QColor(COLOURS[ri.UPDATE])))
                    self.area_table.setItem(i, j, item)
                if a.key in chosen:
                    self.area_table.selectRow(i)
        self.area_table.blockSignals(False)
        # As high as its lines (a few), at most AREA_ROWS of them: the rows' table keeps the room.
        rows_high = sum(self.area_table.rowHeight(i) for i in range(min(len(shown), AREA_ROWS))) or self.area_table.verticalHeader().defaultSectionSize()
        self.area_table.setFixedHeight(self.area_table.horizontalHeader().height() + rows_high + 2 * self.area_table.frameWidth() + 2)
        if unsettled:
            self.areas_fold.set_open(True)
        self.alias_check.setVisible(plan.can_alias)
        self._update_area_buttons()

    def chosen_lines(self) -> list:
        """The lines of 地名の対応 chosen in its table."""
        plan = self.plan
        if plan is None:
            return []
        keys = {self.area_table.item(i.row(), 0).data(Qt.ItemDataRole.UserRole)
                for i in self.area_table.selectionModel().selectedRows() if self.area_table.item(i.row(), 0) is not None}
        return [a for a in plan.areas if a.key in keys]

    def _update_area_buttons(self) -> None:
        lines = self.chosen_lines()
        idle = not self._running
        self.link_button.setEnabled(idle and bool(lines))
        self.make_button.setEnabled(idle and bool(lines) and all(a.natural == ri.MISSING for a in lines))
        self.make_button.setToolTip(self.tr("見つからない書き方を新しい地名にする（保存は「取り込み」のとき）") if lines and all(
            a.natural == ri.MISSING for a in lines) else self.tr("作成可能なのは、どの地名にも一致しなかった書き方だけ"))
        self.none_button.setEnabled(idle and bool(lines))
        self.reset_button.setEnabled(idle and any(a.key in self.choices for a in lines))

    def set_choice(self, lines, choice: Optional["ri.AreaChoice"]) -> bool:
        """Settles the lines (None: as the file writes them) and tries the file again."""
        if not lines or self._running:
            return False
        for a in lines:
            if choice is None:
                self.choices.pop(a.key, None)
            else:
                self.choices[a.key] = choice
        return self.try_run()

    def link_chosen(self, area=None) -> bool:
        """「既存の地名に繋ぐ…」: an area chosen (candidates first) for the lines chosen; `area` given: that one."""
        lines = self.chosen_lines()
        book = self.dock.area_book()
        if not lines or book is None or self._running:
            return False
        if area is None:
            from .area_pick_dialog import AreaPickDialog

            first = []
            for a in lines:
                first += [c for c in a.candidates if c not in first]
                if a.state in (ri.FOUND, ri.LINKED) and a.area is not None and a.area not in first:
                    first.append(a.area)
            texts = "、".join(f"「{a.text}」" for a in lines[:3]) + (self.tr(" 他 {n} つ").format(n=len(lines) - 3) if len(lines) > 3 else "")
            dialog = AreaPickDialog(book, self, self.tr("既存の地名に紐付け"), first=first,
                                    intro=self.tr("ファイルの書き方 {t} を、選んだ地名にします").format(t=texts))
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("この地名に紐付け"))
            if dialog.exec() != QDialog.DialogCode.Accepted or dialog.chosen() is None:
                return False
            area = dialog.chosen()
        return self.set_choice(lines, ri.AreaChoice(ri.LINK, area))

    def make_chosen(self):
        """「新しい地名を作る…」: the window of the new area (or areas) for the lines chosen (found nowhere)."""
        lines = [a for a in self.chosen_lines() if a.natural == ri.MISSING]
        book = self.dock.area_book()
        if not lines or self._running:
            return None
        from .new_area_dialog import NewAreaDialog

        if self._new_area is not None and not sip.isdeleted(self._new_area):
            self._new_area.close()
        drafts = {k: c.area for k, c in self.choices.items() if c.kind == ri.MAKE}
        prefix = book.settings.id_prefix if book is not None and book.settings is not None else ""
        self._new_area = NewAreaDialog(book, self.dock.canvas, self.dock.iface, lines, self._made, drafts, prefix, self)
        self._new_area.show()
        return self._new_area

    def _made(self, drafts: dict) -> None:
        if sip.isdeleted(self):
            return
        lines = [a for a in (self.plan.areas if self.plan is not None else []) if a.key in drafts]
        for a in lines:
            self.choices[a.key] = ri.AreaChoice(ri.MAKE, drafts[a.key])
        self.try_run()

    def _closed(self, _result=None) -> None:
        if self._new_area is not None and not sip.isdeleted(self._new_area):
            self._new_area.close()

    # ---- the file and the dry run --------------------------------------------------------------

    def choose_file(self, path: Optional[str] = None) -> bool:
        """The file to import (asked when not given), tried at once."""
        if path is None:
            start = os.path.dirname(self.path) if self.path else ""
            path, _f = QFileDialog.getOpenFileName(self, self.tr("取り込む参考情報（JSON）"), start, self.tr(FILE_FILTER))
            if not path:
                return False
        self.path = path
        self.file_edit.setText(path)
        self.try_button.setEnabled(True)
        return self.try_run()

    def _clear(self) -> None:
        self.plan = None
        self.result = None
        self.import_button.setEnabled(False)
        self.import_button.setText(self.tr("取り込み"))
        self.notes.hide()
        self.table.setRowCount(0)
        self._update_area_buttons()

    def try_run(self) -> bool:
        """What the import would do (the file read again; nothing saved). False when it could not start."""
        if not self.path:
            return False
        if self._running:
            # A choice made while a try runs (the new area's window is modeless): tried again after it.
            self._again = True
            return False
        self._clear()
        self.data = ri.read_file(self.path)
        if not self.data.usable:
            self.areas_fold.hide()
            self.summary.setText(self.tr("このファイルは取り込み不可"))
            self.notes.setText("\n".join(self.data.problems[:20]) + (self.tr("\n他 {n} 件").format(n=len(self.data.problems) - 20)
                                                                    if len(self.data.problems) > 20 else ""))
            theme.tint(self.notes, f"color: {COLOURS[ri.ERROR]};")
            self.notes.show()
            self.status.setText("")
            return False
        self._running = True
        self.try_button.setEnabled(False)
        self.summary.setText(self.tr("{n} 件を試行中…").format(n=len(self.data.rows)))
        self.status.setText(self.tr("既存の参考情報と照合中（保存しない）"))

        def done(plan: ri.ImportPlan) -> None:
            if sip.isdeleted(self):
                return
            self._running = False
            self.try_button.setEnabled(True)
            self._show(plan)
            if self._again:
                self._again = False
                self.try_run()

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            self._running = False
            self._again = False
            self.try_button.setEnabled(True)
            self._update_area_buttons()
            self.summary.setText(self.tr("試行不可"))
            self.status.setText(message)

        self.dock.run_import(self.data, False, done, failed, self.choices, self.alias_check.isChecked())
        return True

    def _show(self, plan: ri.ImportPlan) -> None:
        self.plan = plan
        self.summary.setText(plan.summary() + (self.tr("　一致しない地名 {n} つは地名なし").format(n=len(plan.unsettled)) if plan.unsettled else ""))
        theme.tint(self.notes, f"color: {WARNING_COLOUR};")
        self.notes.setText("\n".join(plan.notes))
        self.notes.setVisible(bool(plan.notes))
        n = len(plan.to_save)
        errors = plan.counts()[ri.ERROR]
        self.import_button.setText(self.tr("取り込み（{n} 件）").format(n=n) if n else self.tr("取り込み"))
        self.import_button.setEnabled(n > 0)
        if n:
            self.status.setText(self.tr("試行では未保存。「取り込み」で保存") +
                                (self.tr("（エラーの {e} 件は取り込まない）").format(e=errors) if errors else ""))
        else:
            self.status.setText(self.tr("取り込む項目なし"))
        self._render_areas()
        self._render()

    def _render(self) -> None:
        plan = self.plan
        if plan is None:
            self.table.setRowCount(0)
            return
        rows = [p for p in plan.rows if not self.problems_only.isChecked() or p.action == ri.ERROR or p.warnings]
        shown = rows[:SHOWN_ROWS]
        with filling(self.table):
            self.table.setRowCount(len(shown))
            for i, p in enumerate(shown):
                info = p.info
                place = ""
                if info is not None:
                    parts = []
                    if p.area is not None and (p.area_how or not info.area_id):
                        parts.append(p.area.name + self.tr(AREA_HOW.get(p.area_how, "")))
                    elif info.area_id:
                        parts.append(self.dock.area_name(info.area_id) or info.area_id)
                    elif p.area_how == ri.NO_AREA:
                        parts.append(self.tr("地名なし"))
                    if info.has_place:
                        parts.append(f"{info.lat:.4f}, {info.lon:.4f}")
                    place = "　".join(parts)
                values = (str(p.number), self.tr(p.label), p.title, local_text(p.time), place, p.text)
                for j, v in enumerate(values):
                    item = QTableWidgetItem(v)
                    if j == 1:
                        item.setForeground(QBrush(QColor(COLOURS[p.action])))
                    if j in (2, 4, 5):
                        item.setToolTip(plain_tip(v))
                    if j == 5:
                        if p.action == ri.ERROR:
                            item.setForeground(QBrush(QColor(COLOURS[ri.ERROR])))
                        elif p.warnings:
                            item.setForeground(QBrush(QColor(WARNING_COLOUR)))
                    if j == 0:
                        item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                    self.table.setItem(i, j, item)
        if len(rows) > SHOWN_ROWS:
            self.status.setText(self.tr("表は初めの {n} 行だけ（取り込むのはすべて）").format(n=SHOWN_ROWS))

    # ---- the import ----------------------------------------------------------------------------

    def run_import(self) -> bool:
        """Saves what the dry run showed (the file planned again against what is there now)."""
        if self.plan is None or not self.plan.to_save or self._running or self.data is None:
            return False
        self._running = True
        self.import_button.setEnabled(False)
        self.try_button.setEnabled(False)
        self._update_area_buttons()
        self.status.setText(self.tr("取り込み中…"))

        def done(result: ri.ImportResult) -> None:
            if sip.isdeleted(self):
                return
            self._running = False
            self.try_button.setEnabled(True)
            self.result = result
            self.plan = result.plan
            # The areas made are there now (found by their names), the texts linked are their 別名: those choices are done with.
            for text in [t for t, _a, _there in result.areas_made] + [t for t, _a in result.aliases]:
                self.choices.pop(ri.area_key(text), None)
            self._render_areas()
            self._render()
            self.summary.setText(self.tr("取り込み済み: {s}").format(s=result.summary()))
            lines = []
            if result.areas_made:
                lines.append(self.tr("地名: ") + "、".join(
                    f"{a.name}（{a.id}）" + (self.tr("…同じ名前の地名があったのでそれを使用") if there else "") for _t, a, there in result.areas_made))
            if result.aliases:
                lines.append(self.tr("別名を追加: ") + "、".join(f"{a.name} ← {t}" for t, a in result.aliases))
            lines += result.notes
            if result.failures:
                lines.append(self.tr("保存できなかったもの（もう一度取り込めば続きから入る）:"))
                lines += [self.tr("行 {n}: {m}").format(n=n, m=m) if n else m for n, m in result.failures[:10]]
            if lines:
                theme.tint(self.notes, f"color: {COLOURS[ri.ERROR] if result.failures else WARNING_COLOUR};")
                self.notes.setText("\n".join(lines))
                self.notes.show()
            self.import_button.setText(self.tr("取り込み"))
            self.status.setText(self.tr("ドック「参考情報」に取り込んだものを出しています（「すべてに戻す」で期間の一覧）"))

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            self._running = False
            self.try_button.setEnabled(True)
            self.import_button.setEnabled(True)
            self._update_area_buttons()
            self.status.setText(self.tr("取り込み不可: {m}").format(m=message))

        self.dock.run_import(self.data, True, done, failed, self.choices, self.alias_check.isChecked())
        return True
