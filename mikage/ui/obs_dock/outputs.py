"""
観測記録ドックの書き出しと連携 (ui/obs_dock, docs/architecture.md 段階7): the classification file, CSV and layers, and
the windows opened from the dock (alerts, export, import, handover, events, report). A part of the dock (part.py).
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Callable, Optional

from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import QFileDialog

from ...core import classification, time_display
from ...core.obs.api import csv_file_name, observations_csv, now_ms, Observation, observation_layers, nest
from ...qgis_io.closing import delete_later
from ...qgis_io.obs_layers import observation_memory_layer
from ...qgis_io.tasks import error_text
from ..docks import save_text
from .part import Part


class OutputsPart(Part):
    """観測記録ドックの書き出しと連携."""

    def __init__(self, dock):
        super().__init__(dock)
        self.alerts = None
        self._export = None
        self.handover = None
        #: 「可動部の状態」 (ui/parts_board.py), made when first opened.
        self.parts_board = None

    def save_taxonomy_file(self) -> None:
        """The classification as `config.json`'s `observationVocabulary.taxonomy` writes it."""
        dock = self.dock
        if dock.book is None:
            return
        level = classification.of("taxonomy-json")
        path, _ = QFileDialog.getSaveFileName(dock, self.tr("分類体系の JSON 保存"), classification.file_name("observation-taxonomy.json", level),
                                              "JSON (*.json)")
        if not path:
            return
        failed = save_text(path, json.dumps(nest(dock.book.taxonomy()), ensure_ascii=False, indent=2) + "\n", what="taxonomy-json", level=level)
        if failed:
            dock.say(self.tr("分類体系の保存に失敗: {m}").format(m=failed))
            return
        dock.say(self.tr("分類体系を保存: {p}").format(p=path))

    def save_taxonomy_table_file(self, path: Optional[str] = None) -> Optional[str]:
        """The classification as a table (CSV, one row per class; 「分類体系の取り込み」 reads it back). Where it was saved."""
        dock = self.dock
        if dock.book is None:
            return None
        from ...core.obs.api import taxonomy_import

        level = classification.of("taxonomy-csv")
        if not path:
            path, _ = QFileDialog.getSaveFileName(dock, self.tr("分類体系の表に書き出し"),
                                                  classification.file_name(taxonomy_import.taxonomy_csv_name(now_ms()), level), "CSV (*.csv)")
        if not path:
            return None
        taxa = dock.book.taxonomy()
        failed = save_text(path, taxonomy_import.taxonomy_csv(taxa, dock.book.spec_fields), newline="", what="taxonomy-csv", count=len(taxa),
                           level=level)
        if failed:
            dock.say(self.tr("分類体系の書き出しに失敗: {m}").format(m=failed))
            return None
        dock.say(self.tr("分類体系を表に書き出し（{n} 分類）: {p}").format(n=len(taxa), p=path))
        return path

    def open_taxonomy_import(self):
        """Opens 「分類体系の取り込み」 (a table into the chosen store's classification; one kept while the dock lives)."""
        from ..taxonomy_import_dialog import TaxonomyImportDialog

        if getattr(self, "_taxonomy_import", None) is None:
            self._taxonomy_import = TaxonomyImportDialog(self.dock, self.dock)
        else:
            self._taxonomy_import.reset()
        self._taxonomy_import.show()
        self._taxonomy_import.raise_()
        self._taxonomy_import.activateWindow()
        return self._taxonomy_import

    def sync_record_classes(self, ask: Optional[Callable[[str], bool]] = None) -> None:
        """
        「記録の種別をそろえる」 (分類 ID, 2026-12-01): what would change looked
        at first (a shared store: in a task, its records' kinds and ids only),
        then, when the person says so, the records given
        their 分類 ID and 個体 ID and old paths made the classes' now.
        `ask(text)` instead of the question box (scripts, tests).
        """
        dock = self.dock
        if dock.book is None:
            return

        def plan(book):
            try:
                return book.plan_class_sync()
            except ValueError as error:
                return str(error)  # said here: no CLASS_ID column

        def confirm(found) -> None:
            if found is None:
                return
            if isinstance(found, str):
                dock.say(found)
                return
            if not found.changed:
                dock.say(self.tr("そろえる記録なし（{n} 件を確認）").format(n=found.looked))
                return
            lines = [self.tr("記録 {n} 件を確認しました。").format(n=found.looked), "",
                     self.tr("・分類 ID を入れる: {n} 件").format(n=found.filled),
                     self.tr("・種別を今の分類の名前にする: {n} 件").format(n=found.renamed),
                     self.tr("・個体 ID を入れる: {n} 件").format(n=found.members)]
            if found.unknown:
                top = "、".join(f"{k}（{v}）" for k, v in found.unknown.most_common(3))
                lines += ["", self.tr("分類体系にない種別の記録 {n} 件はそのまま: {k}").format(n=sum(found.unknown.values()), k=top)]
            lines += ["", self.tr("記録の修正日時・更新者は変わりません。そろえますか？")]
            text = "\n".join(lines)
            if not (ask(text) if ask is not None else self._ask_sync(text)):
                return
            dock.do(self.tr("記録の種別をそろえる"), lambda book: book.sync_classes(found))

        dock.do(self.tr("記録の種別の確認"), plan, confirm, read=True)

    def _ask_sync(self, text: str) -> bool:
        from qgis.PyQt.QtWidgets import QMessageBox

        box = QMessageBox(QMessageBox.Icon.Question, self.tr("記録の種別をそろえる"), text, parent=self.dock)
        go = box.addButton(self.tr("そろえる"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(self.tr("やめる"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is go

    def load_taxonomy_file(self, path: Optional[str] = None) -> None:
        dock = self.dock
        if dock.book is None:
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(dock, self.tr("分類体系の JSON 読み込み"), "", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8-sig") as f:
                value = json.load(f)
            items = value if isinstance(value, list) else value.get("taxonomy") if isinstance(value, dict) else None
            if not isinstance(items, list):
                raise ValueError("分類の配列なし")
        except (OSError, ValueError) as error:
            dock.say(self.tr("分類の読み込みに失敗: {e}").format(e=error_text(error)))
            return
        dock.do(self.tr("分類の読み込み"), lambda b: b.set_taxonomy(items))

    def save_csv(self, path: Optional[str] = None) -> Optional[str]:
        """Saves the records as CSV (the deleted ones too when shown)."""
        dock = self.dock
        if dock.read_now() is None:
            return None
        rows = dock.book.records if dock.manage_part.deleted_check.isChecked() else dock.book.living()
        if not rows:
            dock.say(self.tr("記録なし"))
            return None
        level = classification.of_items("observations-csv", (o.level for o in rows))
        if not path:
            path, _ = QFileDialog.getSaveFileName(dock, self.tr("CSV で保存"), classification.file_name(csv_file_name(now_ms()), level), "CSV (*.csv)")
        if not path:
            return None
        failed = save_text(path, observations_csv(rows, away=dock.book.away_ids(), names=dock.book.class_names), newline="",
                           what="observations-csv", count=len(rows), level=level)
        if failed:
            dock.say(self.tr("CSV の保存に失敗: {m}").format(m=failed))
            return None
        dock.say(self.tr("CSV を保存: {p}").format(p=path))
        return path

    def to_layers(self) -> list:
        """Adds the records as a point layer, the 不可範囲 as polygons and the flows as lines."""
        dock = self.dock
        if dock.read_now() is None:
            return []
        made = observation_layers(dock.book.records, dock.book.areas)
        if not made:
            dock.say(self.tr("記録なし"))
            return []
        layers = [observation_memory_layer(m) for m in made]
        QgsProject.instance().addMapLayers(layers)
        dock.say(self.tr("{n} をレイヤーとして追加").format(n="・".join(m.title for m in made)))
        return layers

    def open_alerts(self, tab: int = 0):
        """Opens 「通報」 (its tab 0 通報文の作成, 1 通報記録); one kept while the dock lives."""
        dock = self.dock
        from ..alert_dialog import AlertDialog

        if self.alerts is None:
            self.alerts = AlertDialog(dock, dock)
            dock.context.configChanged.connect(self.alerts.reset)
        self.alerts.tabs.setCurrentIndex(tab)
        self.alerts.show()
        self.alerts.raise_()
        self.alerts.activateWindow()
        return self.alerts

    def open_parts_board(self):
        """Opens 「可動部の状態」 (a class's things × parts now, a part's states over a period with 平常との差, the changes); one kept."""
        from ..parts_board import PartsBoardDialog

        if getattr(self, "parts_board", None) is None:
            self.parts_board = PartsBoardDialog(self.dock, self.dock)
        self.parts_board.show_again()
        return self.parts_board

    def first_day(self) -> date:
        """
        The day 書き出し・報告書's period starts at: the open image's (its records are the ones just made, however old the
        image; from today they would be none), today with no image, its time not known or later than now.
        """
        image = self.dock.book.current if self.dock.book is not None else None
        taken = time_display.wall_clock(image.time) if image is not None and image.time is not None else None
        return min(taken.date(), time_display.today()) if taken is not None else time_display.today()

    def open_export(self):
        """Opens 「観測記録の書き出し」 (one kept while the dock lives; not modal, so the map can be drawn on)."""
        dock = self.dock
        from ..obs_export_dialog import ExportDialog

        if self._export is None:
            self._export = ExportDialog(dock, dock)
            dock.context.configChanged.connect(self._export.reset)
        else:
            self._export.forget_read()
            self._export.reset()
        self._export.count()
        self._export.show()
        self._export.raise_()
        self._export.activateWindow()
        return self._export

    def open_import(self):
        """Opens 「観測記録の一括取り込み」 (a CSV or a layer into the chosen store; one kept while the dock lives)."""
        from ..record_import_dialog import RecordImportDialog

        if getattr(self, "_import", None) is None:
            self._import = RecordImportDialog(self.dock, self.dock)
        else:
            self._import.reset()
        self._import.show()
        self._import.raise_()
        self._import.activateWindow()
        return self._import

    def open_handover(self, tab: int = 0):
        """Opens 「分担と引き継ぎ」 (its tab 0 分担, 1 引き継ぎメモ); one kept while the dock lives."""
        dock = self.dock
        from ..handover_dialog import HandoverDialog

        if self.handover is None:
            self.handover = HandoverDialog(dock, dock)
            dock.context.configChanged.connect(self.handover.reset)
        elif not self.handover.isVisible():
            # Kept since: the last memo may be another person's by now.
            self.handover.read_last()
        if tab == 0 and dock.assignment_bar.source is None:
            tab = 1
        self.handover.tabs.setCurrentIndex(tab)
        if tab == 0:
            dock.assignment_bar.reload()
        self.handover.show()
        self.handover.raise_()
        self.handover.activateWindow()
        return self.handover

    def event_items(self, records: Optional[list[Observation]] = None) -> list:
        """The chosen records as items of an event."""
        dock = self.dock
        from ...core.events import LinkItem

        url = dock.store_set.config.url if dock.store_set and dock.store_set.config else "local"
        out = []
        for o in records if records is not None else dock.table_part.selected_records():
            kind = o.kind.split(">")[-1].strip() if o.kind else ""
            label = " / ".join(x for x in (o.object_name or o.object_id, kind, o.activity, o.image_name or o.image_id) if x)
            out.append(LinkItem("observation", o.id, label=label, time=o.image_time, source=url, level=o.level))
        return out

    def image_event_items(self) -> list:
        """The image shown as an item of an event: from the catalog by its id, else by its path (`listed` without its file)."""
        from ...core.events import LISTED, LinkItem
        from ...qgis_io.catalog_io import CATALOG_URL
        from ...qgis_io.obs_images import image_path

        image = self.dock.book.current if self.dock.book else None
        if image is None:
            return []
        layer = QgsProject.instance().mapLayer(image.layer_id) if image.layer_id else None
        if layer is not None and layer.customProperty(CATALOG_URL):
            source = str(layer.customProperty(CATALOG_URL))
        elif layer is not None:
            source = image_path(layer) or layer.name()
        else:
            source = LISTED
        return [LinkItem("image", image.id, label=image.name or image.id, time=image.time, source=source, level=image.level)]

    def add_image_to_event(self):
        """「⚑」: the image shown into an open event (a menu of them)."""
        dock = self.dock
        events = dock.event_linker() if dock.event_linker else None
        return events.offer(dock.images_part.image_menu_button, self.image_event_items) if events and self.image_event_items() else None

    def add_to_event(self):
        """「イベントに追加」: the chosen records into an open event (a menu of them)."""
        dock = self.dock
        events = dock.event_linker() if dock.event_linker else None
        return events.offer(dock.table_part.chosen_more_button, self.event_items) if events and dock.table_part.selected_records() else None

    def reference_targets(self, type_: str, records: Optional[list[Observation]] = None) -> list:
        """The chosen records (`observation`), or their things each once (`thing`), as items to link infos to."""
        from ...core.reference_info import OBSERVATION, LinkTarget

        out: dict[str, Any] = {}
        for o in records if records is not None else self.dock.table_part.selected_records():
            kind = o.kind.split(">")[-1].strip() if o.kind else ""
            if type_ == OBSERVATION:
                label = " / ".join(x for x in (o.object_name or o.object_id, kind, o.activity, o.image_name or o.image_id) if x)
                out.setdefault(o.id, LinkTarget(OBSERVATION, o.id, label))
            elif o.object_id:
                out.setdefault(o.object_id, LinkTarget(type_, o.object_id, " / ".join(x for x in (o.object_name or o.object_id, kind) if x)))
        return list(out.values())

    def fill_reference_menu(self, menu) -> bool:
        """`menu` filled anew with what is done with the chosen records' infos; False when nothing can be."""
        from ...core.reference_info import OBSERVATION, THING

        menu.clear()
        dock = self.dock.references() if self.dock.references else None
        records = self.dock.table_part.selected_records()
        if dock is None or not records or not dock.can_link():
            menu.addAction(self.tr("記録を選択")).setEnabled(False)
            return False
        notes = self.reference_targets(OBSERVATION, records)
        things = self.reference_targets(THING, records)
        menu.addAction(self.tr("記録を参考情報に紐付け…（{n} 件）").format(n=len(notes))).triggered.connect(
            lambda: dock.offer_link(notes, self.dock))
        thing = menu.addAction(self.tr("対象物を参考情報に紐付け…（{n} 件）").format(n=len(things)))
        thing.triggered.connect(lambda: dock.offer_link(things, self.dock))
        thing.setEnabled(bool(things))
        menu.addSeparator()
        items = [(OBSERVATION, t.item_id) for t in notes] + [(THING, t.item_id) for t in things]
        what = self.tr("記録「{n}」・その対象物").format(n=notes[0].label) if len(notes) == 1 else self.tr("記録 {n} 件・その対象物").format(n=len(notes))
        menu.addAction(self.tr("この記録・対象物の参考情報")).triggered.connect(lambda: dock.show_for_items(items, what))
        return True

    def reference_menu(self, at=None):
        """「その他 ▸ 参考情報」 on its own: link the records or their things to infos, or list theirs."""
        from qgis.PyQt.QtCore import QPoint, Qt
        from qgis.PyQt.QtWidgets import QMenu

        menu = QMenu(self.dock)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if not self.fill_reference_menu(menu):
            delete_later(menu)
            return None
        anchor = self.dock.table_part.chosen_more_button
        menu.popup(at if at is not None else anchor.mapToGlobal(QPoint(0, anchor.height())))
        self._reference_menu = menu
        return menu

    def add_to_alerts(self, records: Optional[list[Observation]] = None):
        """「通報に追加」: the chosen records (or `records`) into 「通報」, whatever the conditions say."""
        records = records if records is not None else self.dock.table_part.selected_records()
        dialog = self.open_alerts(0)
        dialog.add_records(records)
        return dialog

    def open_report(self) -> None:
        dock = self.dock
        # From 「管理」 before an image is chosen too: the records read first.
        if dock.read_now() is None:
            return
        from ..obs_report_dialog import ReportDialog

        ReportDialog(dock, dock.book, dock.canvas, dock).exec()
