"""
観測記録ドックの一覧 (ui/obs_dock, docs/architecture.md 段階7): the list of records: its rows, the selection, the
summary, the fields offered and the bulk edit. A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QItemSelection, QItemSelectionModel, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QKeySequence
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QHeaderView, QMenu, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout,
)

from ...core import classification
from ...core.obs.api import Observation, class_by_name, find, kind_of, path_of, quantity_of, read_quantity
from ...qgis_io.closing import delete_later
from ..text_assist_ui import SummaryDialog
from ..obs_overlay import AI_COLOR, UNSEEN_COLOR
from ..row_buttons import RowButton, RowButtons
from .common import AI_SURE_ROW, REPORTED_ROW, WAITING_ROW, button
from ..docks import SENDING_ROW
from ..list_views import ListViews, MenuToolButton
from .part import Part

try:
    from qgis.PyQt.QtGui import QShortcut
except ImportError:  # Qt 5
    from qgis.PyQt.QtWidgets import QShortcut


class TablePart(Part):
    """観測記録ドックの一覧."""

    def __init__(self, dock):
        super().__init__(dock)
        #: What a click and a double click do, row by row.
        self._row_actions: list[tuple[Callable, Optional[Callable]]] = []
        #: The record each row stands for (none for a thing carried over or an area), for 「一括編集」.
        self.row_records: list[list[Observation]] = []
        #: What each row stands for (`o:` a record, `c:` a thing carried over, `a:` a 不可範囲 or 誤検出),
        #: so the rows chosen stay chosen when the list is shown again (a read in a task, a refresh).
        self.row_keys: list[str] = []

    # ---- building

    def build_table(self, b: QVBoxLayout) -> None:
        """The list and, under it, what is done with the rows chosen."""
        self.table = QTableWidget()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Ctrl / Shift + click chooses several records, for 「一括編集」.
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellClicked.connect(self._row_clicked)
        self.table.cellDoubleClicked.connect(self._row_double_clicked)
        #: The rows' 「流れ」「継続」「消失」「復元」「削除」, painted in the last column (no widget per row).
        self.row_buttons = RowButtons(self.table)
        b.addWidget(self.table, 1)
        self._build_chosen(b)

    def _build_chosen(self, b: QVBoxLayout) -> None:
        """What is done with the rows chosen: 「一括編集…」, 「その他 ▾」 and 「ビュー」."""
        dock = self.dock
        outputs_part, records_part = dock.outputs_part, dock.records_part
        tr = self.tr
        self.bulk_button = button(tr("一括編集…"), tr("選択した記録（Ctrl・Shift + クリックで複数）の種別・活動・確度をまとめて変更"),
                                  lambda: self.bulk_edit())
        self.bulk_button.hide()
        # The rest of what is done with the records chosen: 「その他 ▾」, also the list's right-click.
        self.chosen_more_button = MenuToolButton()
        self.chosen_more_button.setText(tr("その他"))
        self.chosen_more_button.setToolTip(tr("選択した記録の削除・対象物ごと削除・通報・イベント・参考情報・まとめ・実例に追加（一覧の右クリックでも可）"))
        self.chosen_more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.chosen_menu = QMenu(self.chosen_more_button)
        self.chosen_menu.setToolTipsVisible(True)
        self.chosen_more_button.setMenu(self.chosen_menu)
        self.chosen_more_button.hide()
        self.remove_chosen_button = self.chosen_menu.addAction(tr("選択した記録を削除…（Delete）"))
        self.remove_chosen_button.setToolTip(tr("選択した記録（Ctrl・Shift + クリックで複数）をまとめて削除"))
        self.remove_chosen_button.triggered.connect(lambda _on=False: dock.remove_selected())
        # 対象物ごと削除 (tsudo 2026-12-16): the things of the rows chosen, the white ones (前後の画像の対象物) too.
        self.remove_things_button = self.chosen_menu.addAction(tr("対象物ごと削除…"))
        self.remove_things_button.setToolTip(tr("選択した行の対象物を、他の画像の記録も含めてすべて削除（誤って記録したとき。"
                                                "いたものがいなくなったときは「消失」）"))
        self.remove_things_button.triggered.connect(lambda _on=False: dock.thing_removal_part.remove_chosen_things())
        self.remove_things_button.setVisible(False)
        delete_key = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table)
        delete_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete_key.activated.connect(lambda: dock.thing_removal_part.delete_key())
        self.alert_add_button = self.chosen_menu.addAction(tr("通報に追加"))
        self.alert_add_button.setToolTip(tr("選択した記録を通報文に追加（通報の条件に合わなくても）"))
        self.alert_add_button.triggered.connect(lambda _on=False: outputs_part.add_to_alerts())
        self.event_add_button = self.chosen_menu.addAction(tr("イベントに追加…"))
        self.event_add_button.setToolTip(tr("選択した記録を対応中のイベント（地震対応など）に追加"))
        self.event_add_button.triggered.connect(lambda _on=False: outputs_part.add_to_event())
        # 参考情報 (referenceInfo.links): the records and their things linked to infos, and their infos listed.
        self.reference_submenu = self.chosen_menu.addMenu(tr("参考情報"))
        self.reference_submenu.setToolTipsVisible(True)
        self.reference_submenu.aboutToShow.connect(lambda: outputs_part.fill_reference_menu(self.reference_submenu))
        self.reference_button = self.reference_submenu.menuAction()
        self.reference_button.setToolTip(tr("選択した記録・その対象物を参考情報に紐付ける、紐付けた参考情報を表示"))
        # まとめ (`textAssist.tasks.summary`): a few sentences on the records chosen (tsudo 2026-11-19).
        self.summary_button = self.chosen_menu.addAction(tr("要約…"))
        self.summary_button.setToolTip(tr("選択した記録を数文にまとめて下書きを作成（この PC の生成 AI）"))
        self.summary_button.triggered.connect(lambda _on=False: self.summarize())
        # 実例としてナレッジに追加 (2026-12-30, ui/knowledge_example.py): one record's picture into an article.
        self.example_add_button = self.chosen_menu.addAction(tr("実例としてナレッジに追加…"))
        self.example_add_button.setToolTip(tr("選択した記録（1 件）の画像を切り抜いて、見分け方などの記事の「実例」に追加"))
        self.example_add_button.triggered.connect(lambda _on=False: dock.knowledge_part.add_example(self._one_chosen()))
        for action in (self.remove_chosen_button, self.alert_add_button, self.event_add_button, self.reference_button, self.summary_button,
                       self.example_add_button):
            action.setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(lambda at: self.chosen_context_menu(self.table.viewport().mapToGlobal(at)))
        self.table.itemSelectionChanged.connect(self._selection_changed)
        chosen = QHBoxLayout()
        chosen.addWidget(self.bulk_button)
        chosen.addWidget(self.chosen_more_button)
        chosen.addStretch(1)
        # 「ビュー」: the list's columns and the 大分類 shown, kept under a name (per user). The key is the one
        # 「この画像」 had while there were tabs, so the views saved then still apply.
        self.views = ListViews("observations-0", self.table, {
            "classes": (lambda: list(records_part.class_filter) if records_part.class_filter else None, records_part.set_class_filter),
        }, None, dock)
        chosen.addWidget(self.views.button)
        b.addLayout(chosen)

    def set_head(self, *names: str, rows: int = 0) -> None:
        """
        The list emptied with these columns, room made for `rows` rows at
        once (added one by one, each row cost a pass of the list: 300 rows
        took a third of a second, tsudo 2026-11-26); `_end_rows` drops the
        room not filled.
        """
        self.table.clear()
        self.table.setColumnCount(len(names))
        self.table.setHorizontalHeaderLabels(list(names))
        self.table.setRowCount(0)
        self.table.setRowCount(rows)
        # (Its own name: as `_filled`, the form's values when opened, a list drawn again made every form open look typed:
        # 保存・破棄 asked with nothing changed, tsudo 2026-11-28.)
        self.rows_filled = 0
        self.row_buttons.clear()
        self._row_actions = []
        self.row_records = []
        self.row_keys = []
        self.bulk_button.hide()
        self.remove_chosen_button.setVisible(False)
        self.remove_things_button.setVisible(False)
        self.alert_add_button.setVisible(False)
        self._render_chosen_more()

    def end_rows(self) -> None:
        """The rows made room for and not filled dropped (those left out: another 大分類, someone else's)."""
        if self.table.rowCount() > self.rows_filled:
            self.table.setRowCount(self.rows_filled)

    def row(self, cells: list, on_click: Optional[Callable] = None, on_double: Optional[Callable] = None,
            style: str = "", buttons: Optional[list[RowButton]] = None, selected: bool = False,
            records: Optional[list[Observation]] = None, reported: bool = False, waiting: bool = False, key: str = "",
            sending: bool = False) -> None:
        r = getattr(self, "rows_filled", self.table.rowCount())
        if r >= self.table.rowCount():
            self.table.insertRow(r)
        self.rows_filled = r + 1
        # Each cell a copy of the row's look made once (2026-12-15, tsudo 「最近カクカクするのが増えた」): a font and colours
        # set on every cell were half the time of a list of 300 records drawn again (~12 ms of ~25).
        look = self._row_look(style, reported, sending, waiting)
        for i, c in enumerate(cells):
            item = look.clone()
            item.setText("" if c is None else str(c))
            self.table.setItem(r, i, item)
            # The list's now: Python lets go of its side of it. Nothing tells Python that such a copy was deleted, and what it
            # kept for each cell stayed for as long as QGIS ran (21,000 of them after 120 images, 2026-12-26).
            sip.setdeleted(item)
        if buttons:
            self.row_buttons.set_row(r, buttons)
        self._row_actions.append((on_click, on_double))
        self.row_records.append(list(records or []))
        self.row_keys.append(key)
        if selected:
            self.table.selectRow(r)

    def _row_look(self, style: str, reported: bool, sending: bool, waiting: bool) -> QTableWidgetItem:
        """A cell of a row of this look (its font, colours and tip), made once and copied for each cell."""
        looks = self.__dict__.setdefault("_row_looks", {})
        key = (style, reported and style != "deleted", sending, waiting and not sending)
        item = looks.get(key)
        if item is not None:
            return item
        item = looks[key] = QTableWidgetItem()
        if style == "deleted":
            font = item.font()
            font.setStrikeOut(True)
            item.setFont(font)
            item.setForeground(QColor("#888888"))
        elif style in ("ghost", "sure"):
            item.setForeground(QColor("#555555"))
            font = item.font()
            font.setItalic(True)
            item.setFont(font)
            if style == "sure":
                # A thing a sure AI result is matched to (ui/obs_dock/ai.py): to see at a glance.
                item.setBackground(QColor(AI_SURE_ROW))
                item.setForeground(QColor("#14532d"))
        elif style == "ai":
            item.setForeground(QColor(AI_COLOR))
        elif style == "area":
            item.setForeground(QColor("#0f766e"))
        elif style == "unseen":
            # 不可 (a record, a thing in a 不可範囲, the area): grey.
            item.setForeground(QColor(UNSEEN_COLOR))
        if key[1]:
            item.setBackground(QColor(REPORTED_ROW))
            item.setForeground(QColor("#1f2937"))
            item.setToolTip(self.tr("通報済み"))
        if sending:
            # Confirmed and listed at once, the server not answered yet (a slow server: sent behind the screen).
            item.setBackground(QColor(SENDING_ROW))
            item.setForeground(QColor("#075985"))
            item.setToolTip(self.tr("送信中（サーバーの応答待ち。そのまま記録を継続可能）"))
        elif waiting:
            # Not the local store: saved offline, on its way to this store's server.
            item.setBackground(QColor(WAITING_ROW))
            item.setForeground(QColor("#1e3a8a"))
            item.setToolTip(self.tr("送信待ち（未送信）"))
        return item

    def chosen_rows(self) -> tuple[set[str], str]:
        """What the rows chosen now stand for, and the current row (where the keyboard and Shift + click go on from)."""
        keys = self.row_keys
        rows = {i.row() for i in self.table.selectionModel().selectedRows()}
        current = self.table.currentRow()
        return ({keys[r] for r in rows if 0 <= r < len(keys) and keys[r]},
                keys[current] if 0 <= current < len(keys) else "")

    def choose_rows(self, keys: set[str], current: str = "") -> None:
        """
        The rows standing for `keys` chosen again after the list was shown
        anew (else a click on a record let go of it as soon as the record was
        read again in a task, and Ctrl + click choices went at every refresh).
        """
        model, last = self.table.model(), self.table.columnCount() - 1
        chosen = QItemSelection()
        for r, key in enumerate(self.row_keys):
            if key and key in keys:
                chosen.select(model.index(r, 0), model.index(r, last))
        sel = self.table.selectionModel()
        if not chosen.isEmpty():
            sel.select(chosen, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        if current and current in self.row_keys:
            sel.setCurrentIndex(model.index(self.row_keys.index(current), 0), QItemSelectionModel.SelectionFlag.NoUpdate)

    def show_row(self, key: str) -> None:
        """
        The row standing for `key` chosen alone and scrolled into view: a
        record opened from its mark on the map is the one chosen in the list
        too (操作性点検 4, tsudo 2026-11-23: the form opened, no row chosen).
        """
        if key and key not in self.row_keys:
            # The list keeping to the map's view not following it yet (in_view.py): it does now.
            self.dock.in_view_part.view_flush()
        if not key or key not in self.row_keys:
            return
        r = self.row_keys.index(key)
        index = self.table.model().index(r, 0)
        flags = QItemSelectionModel.SelectionFlag
        self.table.selectionModel().setCurrentIndex(index, flags.ClearAndSelect | flags.Rows)
        self.table.scrollTo(index)

    def _row_clicked(self, row: int, _col: int) -> None:
        if QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return  # choosing several, not opening one
        if 0 <= row < len(self._row_actions) and self._row_actions[row][0]:
            self._row_actions[row][0]()

    def _row_double_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._row_actions) and self._row_actions[row][1]:
            self._row_actions[row][1]()

    def selected_records(self) -> list[Observation]:
        """The living records of the rows chosen (a thing's row: all its records), each once."""
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        out: dict[str, Observation] = {}
        for r in rows:
            for o in self.row_records[r] if 0 <= r < len(self.row_records) else []:
                if o.deleted_at is None:
                    out.setdefault(o.id, o)
        return list(out.values())

    def _selection_changed(self) -> None:
        dock = self.dock
        rows = {i.row() for i in self.table.selectionModel().selectedRows()} if not dock.look_only_part.looks_only else set()
        self.bulk_button.setVisible(len(rows) > 1 and bool(self.selected_records()))
        self.remove_chosen_button.setVisible(len(rows) > 1 and bool(self.selected_records()))
        # 対象物ごと削除: the things of the rows chosen, a white row's (a thing of the images before) too.
        self.remove_things_button.setVisible(bool(rows) and bool(dock.thing_removal_part.chosen_things()))
        self.alert_add_button.setVisible(bool(rows) and dock.context.config.alert_reports is not None and bool(self.selected_records()))
        self.event_add_button.setVisible(bool(rows) and dock.context.config.events is not None and bool(self.selected_records()))
        refs = dock.context.config.reference_info
        self.reference_button.setVisible(bool(rows) and refs is not None and refs.links is not None and bool(self.selected_records()))
        self.summary_button.setVisible(bool(rows) and dock.context.text_assist.has("summary") and bool(self.selected_records()))
        self.example_add_button.setVisible(bool(rows) and dock.knowledge_part.can_add_example(self._one_chosen()))
        self._render_chosen_more()
        # Several things of the images before and after chosen: 「選択を継続」「選択を消失」 (one row: 「すべて」).
        dock.view_part.render_carry_buttons()
        # Several new AI results chosen: 「選択を記録」.
        dock.ai_part.render_ai_bar()
        # The rows chosen show on the map (a yellow edge, ui/obs_overlay.py): drawn again once the choice settles (a list
        # drawn anew lets go of its rows and chooses them again), only when it changed.
        timer = getattr(self, "_chosen_timer", None)
        if timer is None:
            timer = self._chosen_timer = QTimer(dock)
            timer.setSingleShot(True)
            timer.setInterval(0)
            timer.timeout.connect(self._draw_chosen)
        timer.start()

    def _one_chosen(self) -> Optional[Observation]:
        """The record chosen in the list, None for none or several."""
        records = self.selected_records()
        return records[0] if len(records) == 1 else None

    def _draw_chosen(self) -> None:
        """The map drawn again when what is chosen in the list is not what it shows."""
        overlay_part = self.dock.overlay_part
        if overlay_part.chosen_keys() != getattr(overlay_part, "chosen_drawn", None):
            overlay_part.draw()
            self.dock.ai_part.ai_choose()

    def _render_chosen_more(self) -> None:
        """「その他 ▾」 under the list: there while something in it can be done with the records chosen."""
        self.chosen_more_button.setVisible(any(a.isVisible() for a in self._chosen_actions()))

    def _chosen_actions(self) -> list:
        return [self.remove_chosen_button, self.remove_things_button, self.alert_add_button, self.event_add_button, self.reference_button,
                self.summary_button, self.example_add_button]

    def chosen_context_menu(self, at) -> None:
        """The list's right-click: what 「その他 ▾」 offers (and 「一括編集…」 with several chosen), where it was clicked."""
        from qgis.PyQt.QtWidgets import QMenu

        menu = QMenu(self.dock)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)  # (one for every right-click otherwise stays)
        menu.setToolTipsVisible(True)
        if self.dock.ai_part.ai_actions(menu):
            menu.addSeparator()
        if menu.isEmpty() and not any(a.isVisible() for a in self._chosen_actions()):
            delete_later(menu)
            return
        if self.bulk_button.isVisible():
            menu.addAction(self.bulk_button.text(), lambda: self.bulk_edit()).setToolTip(self.bulk_button.toolTip())
            menu.addSeparator()
        for action in self._chosen_actions():
            if action.isVisible():
                menu.addAction(action)
        menu.popup(at)
        self._chosen_context = menu

    def summarize(self, records: Optional[list[Observation]] = None) -> Optional[SummaryDialog]:
        """「まとめ…」: the records chosen (or `records`) in a few sentences, written in a window (文章の手伝い)."""
        dock = self.dock
        records = self.selected_records() if records is None else records
        if not records or not dock.context.text_assist.has("summary"):
            return None
        from ...core import time_display

        dialog = SummaryDialog(dock.context.text_assist, records, time_display.text, self.tr("選択した記録"), dock)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        dialog.start()
        self._summary = dialog
        return dialog

    def fields_choices(self) -> dict:
        """What the model may choose from for the record's fields: the kinds, each 大分類's activities, the 確度 levels."""
        book = self.dock.book
        taxa = book.offered_taxonomy() if book is not None else []
        roots = [t.path[0] for t in taxa if len(t.path) == 1]

        def resolve(text: str) -> Optional[list[str]]:
            path = path_of(text)
            if path and find(taxa, path):
                return list(path)
            return class_by_name(taxa, text) if text.strip() else None

        return {
            # All of them: the model is named those the 備考 names and the 大分類's first (text_tasks.kinds_for).
            "kinds": [kind_of(t.path) for t in taxa],
            "activities": {r: book.activities_for(r)[0] for r in roots} if book is not None else {},
            "confidences": [c.label for c in book.confidences()] if book is not None else [],
            "resolve_kind": resolve,
            "activities_of": lambda kind: book.activity_words(kind) if book is not None else [],
        }

    def fields_values(self) -> dict:
        """The record form's fields as they are (for 項目の提案: only the empty ones are filled; 確度の初期値 counts as empty)."""
        form_part = self.dock.form_part
        sure = form_part.confidence_select.currentData() or ""
        return {"kind": form_part.kind_input.text().strip(), "activity": form_part.activity_input.text().strip(),
                "confidence": "" if self.dock.first_confidence_part.confidence_from_settings() else sure,
                "length": form_part.length_input.text().strip(), "width": form_part.width_input.text().strip(), "heading": form_part.heading_input.text().strip(),
                "object": form_part.object_input.text().strip()}

    def apply_fields(self, values: dict) -> None:
        """Puts the values taken from 項目の提案 in the form (as if chosen; nothing saved)."""
        form_part = self.dock.form_part
        if "kind" in values:
            form_part.choose_kind(list(values["kind"]))
        if "activity" in values:
            form_part.put_activity(values["activity"])
        if "confidence" in values:
            i = form_part.confidence_select.findData(values["confidence"])
            if i >= 0:
                form_part.confidence_select.setCurrentIndex(i)
        for key, edit in (("length", form_part.length_input), ("width", form_part.width_input), ("heading", form_part.heading_input)):
            if key in values:
                edit.setText(f"{values[key]:g}")
        if any(k in values for k in ("length", "width", "heading")):
            form_part.render_measure()
            form_part.render_candidates()
        if "object" in values:
            form_part.object_input.setText(values["object"])
            form_part.object_typed(chosen=True)

    def bulk_edit(self, records: Optional[list[Observation]] = None):
        """Asks what to set on the chosen records (the kind, the activity, the 確度, the 機密区分, the 数量), then saves it on all of them."""
        dock = self.dock
        from ..bulk_edit_dialog import BulkEditDialog, BulkField

        book = dock.book
        records = self.selected_records() if records is None else records
        if book is None or not records:
            return None
        # Records of one image: on one's 担当 of it, asked before the window (several images: as a correction, without).
        if not dock.ownership_part.owns(dock.ownership_part.image_of_records(records), lambda: self.bulk_edit(records), records=records):
            return None
        things = len({o.object_id for o in records})
        first = records[0]
        fields = [
            BulkField("kind", self.tr("種別"), words=dock.form_part.kinds_model.stringList(), value=first.kind,
                      tip=self.tr("分類体系にある分類（下のボタンでも選択可能。大分類のみでも可能）"), check=book.kind_problem, taxonomy=book.offered_taxonomy()),
            BulkField("activity", self.tr("活動"), words=book.activity_words(first.kind), value=first.activity,
                      tip=self.tr("消失の記録は活動なしのまま")),
            BulkField("confidence", self.tr("確度"), choices=["", *(c.label for c in book.confidences())], value=first.confidence),
        ]
        levels = classification.current().levels
        if levels and book.keeps_level():
            lowest = classification.current().of_table("TBL_OBSERVATION")
            fields.append(BulkField("level", self.tr("機密区分"), choices=[v.name for v in levels[lowest.rank if lowest is not None else 0:]],
                                    value=classification.own("TBL_OBSERVATION", first.level, part="level"),
                                    tip=self.tr("画像と表の区分より下にはならない（それより低い区分を選択すると、画像の区分）")))
            if classification.current().categories and book.keeps_category():
                fields.append(BulkField("category", self.tr("情報の種類に追加"), choices=[c.name for c in classification.current().categories],
                                        tip=self.tr("選択した記録の情報の種類に追加（既存のものは残る）")))
        if book.keeps_quantity():
            many = quantity_of(first)
            fields.append(BulkField("quantity", self.tr("数量"), value=str(many) if many >= 2 else "",
                                    tip=self.tr("この記録 1 件が表す対象物の数（空欄・1 で 1 つずつに戻す）。消失・不可の記録は数量なしのまま"),
                                    check=self._quantity_problem))
        if book.keeps_parts():
            # 可動部 (2026-12-01): the states of the parts the chosen records' classes have (a record of another class keeps its own).
            NONE = self.tr("（記録なし）")
            seen: dict[str, object] = {}
            for o in records:
                for d in book.parts_of(o):
                    if d.states:
                        seen.setdefault(d.id, d)
            for d in seen.values():
                fields.append(BulkField(f"part:{d.id}", self.tr("{p}の状態").format(p=d.name), choices=[*d.states, NONE],
                                        tip=self.tr("{p} のある対象物の記録のみ（消失・不可・数量 2 以上は変更しない）。角度・数値はそのまま").format(p=d.name)))
        what = self.tr("選択した記録 {n} 件（対象物 {m} 件）").format(n=len(records), m=things)
        dialog = BulkEditDialog(self.tr("観測記録の一括編集"), what, fields, dock)
        ids = [o.id for o in records]
        dialog.accepted.connect(lambda: self.apply_bulk(ids, dialog.values()))
        dialog.finished.connect(lambda _r: delete_later(dialog))
        dialog.open()
        return dialog

    def apply_bulk(self, ids: list[str], values: dict, across: str = "") -> Any:
        """
        Sets the values on the records (in a task for an Esri store); what went through and what not is told. `across`: what
        was answered about things that would be of two 大分類 (ui/obs_dock/one_thing.py), asked when some would be.
        """
        dock = self.dock
        said, none = values, self.tr("（記録なし）")
        parts = {k[len("part:"):]: ("" if v == none else v) for k, v in values.items() if k.startswith("part:")}
        values = {k: v for k, v in values.items() if k in ("kind", "activity", "confidence", "level", "category", "quantity")}
        if parts:
            values["parts"] = parts
        if "quantity" in values:
            try:
                values["quantity"] = read_quantity(values["quantity"]) or 1
            except ValueError:
                dock.say(self._quantity_problem(values["quantity"]))
                return None
        if not values:
            return None
        again: list = []

        def after(outcome) -> None:
            if outcome is not None and outcome.across and not across:
                again.append(dock.one_thing_part.bulk_across(ids, said, outcome))

        done = dock.do(self.tr("観測記録の一括編集"), lambda book: book.update_many(ids, across=across, **values), after, watch=True)
        return again[0] if again and again[0] is not None else done

    def _quantity_problem(self, text: str) -> str:
        """What is wrong with a 数量 typed ('' when it reads)."""
        try:
            read_quantity(text)
            return ""
        except ValueError:
            return self.tr("数量は 1 以上の整数で入力（「{text}」は読み込み不可）").format(text=text.strip())

    def small(self, *buttons: tuple) -> list[RowButton]:
        """
        A row's buttons (text, tip, slot, and for a toggle like 「流れ」 whether it is pressed), painted in its last cell.
        For someone who only looks, only the toggles: the others record, change or delete.
        """
        looks_only = self.dock.look_only_part.looks_only
        return [RowButton(text, tip, slot, bool(on[0]) if on else None) for text, tip, slot, *on in buttons if on or not looks_only]
