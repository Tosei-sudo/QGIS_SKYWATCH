"""
観測記録ドックの表示 (ui/obs_dock, docs/architecture.md 段階7): what the dock shows: the list, the idle note, the
image's records, an object's flow. A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Optional

from qgis.core import Qgis, QgsCoordinateReferenceSystem, QgsGeometry, QgsMessageLog, QgsPointXY, QgsProject
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QTableWidget, QTableWidgetItem,
    QToolButton, QVBoxLayout, QWidget,
)

from ...core import classification, time_display
from ...core.obs.api import (
    absent_word, absent_word_of, area_label, CarryOver, flow_of, heading_text, time_key, km_text, is_mine, my_names, Observation, state_text,
    unseen_label, kind_label, kind_of, member_names, origin_label, origin_text, parts_text, quantity_mark, quantity_of, front_of, match_parts,
    part_changed, path_of, reviews as rv,
)
from ...core import edit_stamp
from ...qgis_io.tasks import LOG_TAG, run_task
from ..obs_overlay import UNSEEN_COLOR
from ..parts_chart import PartsChart, parts_summary
from .common import FlowStrip, NO_IMAGE, button
from ..docks import plain_label, plain_tip
from .. import theme
from ..emphasis import LIGHT, emphasize
from ..flow_layout import FlowLayout
from ..list_views import column_menus
from ..plan_view import PlanView
from .part import Part


#: 画像の欠け: an image that could not be read is asked again after these times (ms), then no more until it changes.
GAPS_AGAIN_MS = (3_000, 15_000, 60_000)


def _offer_words(book, dock, objects, taxa) -> None:
    """
    What the form offers: things' names, the known individuals' (and 「いずも（DDH-183）」 for each other name), the classes and
    activities.
    """
    # Things' names, then the known individuals' (and 「いずも（DDH-183）」 for each other name: chosen, its own name goes in).
    known = []
    for t in taxa:
        for m in t.members or []:
            known.append(m)
            known.extend(f"{m}（{a}）" for a in member_names(t, m, book.known_fields()))
    dock.form_part.objects_model.setStringList(list(dict.fromkeys([*(f.name for f in objects if f.name), *known])))
    dock.form_part.kinds_model.setStringList([kind_of(t.path) for t in book.offered_taxonomy()])
    dock.form_part.activities_model.setStringList(book.activity_words(dock.form_part.kind_input.text()))


class ViewPart(Part):
    """観測記録ドックの表示."""

    def __init__(self, dock):
        super().__init__(dock)
        #: Whether the dock shows only its note (no image chosen, or no store): None before the first render.
        self.idle: Optional[bool] = None
        #: The list shown last (the image), whose chosen rows are chosen again.
        self.shown_as: Optional[tuple] = None
        self._gaps_reading: Optional[str] = None
        self._gaps_asked: Optional[tuple] = None
        # An image that could not be read: asked again a little later, a few times (what was asked, how often it failed).
        self._gaps_failed: tuple = (None, 0)
        self.gaps_timer = QTimer(self.dock)
        self.gaps_timer.setSingleShot(True)
        self.gaps_timer.timeout.connect(self._gaps_again)

    # ---- building

    def build_record_page(self) -> QWidget:
        """The 「記録」 tab: a note without an image, else the work on it."""
        # No image chosen (tsudo 2026-11-10): only this note. What follows (recording, the lists, the forms) waits
        # for an image, and the records are not read until then.
        self.idle_note = plain_label(QLabel())
        self.idle_note.setWordWrap(True)
        self.idle_note.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        theme.tint(self.idle_note, "QLabel { color: #57534e; padding: 6px 2px; }")
        self.idle_note.hide()
        record_page = QWidget()
        rp = QVBoxLayout(record_page)
        rp.setContentsMargins(0, 4, 0, 0)
        rp.addWidget(self.idle_note, 1)
        self.work_area = QWidget()
        rp.addWidget(self.work_area, 1)
        return record_page

    def build_carry_rows(self, b: QVBoxLayout) -> None:
        """What was there before: carried over or gone, all at once (those in a 不可範囲 on a line of their own)."""
        records_part = self.dock.records_part
        tr = self.tr
        row = QHBoxLayout()
        self.carry_label = QLabel()
        # Its notes (「（範囲外 2 件）」「・選択 2 件」「（画像の欠けの…）」) wrap rather than widen a narrow dock.
        self.carry_label.setWordWrap(True)
        self.carry_all_button = button(tr("すべて継続"), tr("前後の画像の対象物（白抜きの印）を、この画像でも継続として一括記録。不可範囲内のものは除く"),
                                       records_part.carry_all)
        emphasize(self.carry_all_button, LIGHT)
        self.absent_all_button = button(tr("すべて消失"), tr("前後の画像の対象物（白抜きの印）を、この画像での消失として一括記録。不可範囲内のものは除く"),
                                        records_part.absent_all)
        # 自動位置補正 (tsudo 2026-12-05): the image moved under the things of the images before (ui/obs_dock/lineup.py).
        self.lineup_button = button(tr("自動位置補正"), tr(
            "この画像のずれを推定して位置ずらし（画像と AI 結果を動かす。継続の記録は動かさない）\n"
            "補正基準: 前後の画像の対象物と AI 結果の並び → 前の画像の模様 → 背景地図（写真・地図の輪郭）\n"
            "戻すにはメッセージの「元に戻す」"), self.dock.lineup_part.auto_lineup)
        self.unseen_inside_button = button("", tr("不可範囲内で記録のない前後の画像の対象物を、この画像で「不可」として一括記録"),
                                           records_part.mark_unseen)
        row.addWidget(self.carry_label, 1)
        row.addWidget(self.carry_all_button)
        row.addWidget(self.absent_all_button)
        row.addWidget(self.lineup_button)
        b.addLayout(row)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.unseen_inside_button)
        b.addLayout(row)

    def build_heading(self, b: QVBoxLayout) -> None:
        """
        The list's heading: this image's records only (tsudo 2026-11-18: the 「モノ」 and 「分類」 tabs went; a thing's flow
        opens below from its row's 「流れ」, and the classes are edited in 「分類体系の編集」). A FlowLayout: in a narrow dock
        「自分の記録のみ」 goes under it, rather than the dock scrolling sideways.
        """
        tr = self.tr
        self.class_filter_row = QWidget()
        row = FlowLayout(self.class_filter_row, spacing=8)
        row.setContentsMargins(0, 0, 0, 0)
        #: How many records the list shows (「この画像 4 件」, of how many when some are left out).
        self.count_label = plain_label(QLabel())
        theme.tint(self.count_label, "font-weight: bold;")
        row.addWidget(self.count_label)
        row.addWidget(self.dock.records_part.build_root_filter())
        # 「この画像」: only one's own records (記録者 is oneself: the 「記録者」 name or the user name).
        self.mine_only = QCheckBox(tr("自分の記録のみ"))
        self.mine_only.setToolTip(tr("自分の記録だけを表示"))
        self.mine_only.toggled.connect(lambda _on: self.render())
        row.addWidget(self.mine_only)
        b.addWidget(self.class_filter_row)

    def build_flow(self, b: QVBoxLayout) -> None:
        """The flow of the thing whose 「流れ」 was pressed (pressed again, or ×, it closes)."""
        dock = self.dock
        tr = self.tr
        self.flow_box = QGroupBox()
        fl = QVBoxLayout(self.flow_box)
        head = QHBoxLayout()
        self.flow_summary = plain_label(QLabel())
        self.flow_summary.setWordWrap(True)
        head.addWidget(self.flow_summary, 1)
        self.flow_close = QToolButton()
        self.flow_close.setText("×")
        self.flow_close.setToolTip(tr("流れを閉じる"))
        self.flow_close.clicked.connect(lambda: dock.records_part.choose(None))
        head.addWidget(self.flow_close, 0, Qt.AlignmentFlag.AlignTop)
        self.flow_strip = FlowStrip()
        self.steps_table = QTableWidget(0, 4)
        self.steps_table.setHorizontalHeaderLabels([tr("期間"), tr("活動"), tr("画像"), tr("移動")])
        self.steps_table.verticalHeader().hide()
        self.steps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.steps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.steps_table.horizontalHeader().setStretchLastSection(True)
        self.steps_table.setToolTip(tr("クリックでその画像へ移動して記録の場所を表示。ダブルクリックで記録を編集"))
        self.steps_table.cellClicked.connect(self._step_clicked)
        self.steps_table.cellDoubleClicked.connect(self._step_double_clicked)
        self.steps_columns = column_menus("observation-steps", self.steps_table, dock)
        # 可動部の推移 (2026-12-01): the thing's plan as its latest record says it, and its parts along its images
        # (shown when it has some).
        self.flow_parts_label = plain_label(QLabel())
        theme.tint(self.flow_parts_label, "font-weight: bold;")
        self.flow_plan = PlanView(max_height=150, min_height=80)
        self.flow_plan.hide()
        self.flow_parts = PartsChart()
        fl.addLayout(head)
        fl.addWidget(self.flow_strip)
        fl.addWidget(self.flow_parts_label)
        fl.addWidget(self.flow_plan)
        fl.addWidget(self.flow_parts)
        fl.addWidget(self.steps_table)
        dock.records_part.build_flow_more(fl)
        self.flow_box.hide()
        b.addWidget(self.flow_box)

    def render(self) -> None:
        """Shows the book as it is now: with no image chosen, only a note (and the records not read)."""
        dock = self.dock
        images_part = dock.images_part
        dock.drafts_part.render_drafts()
        images_part.show_footprints()
        book = dock.book
        image = book.current if book else None
        images_part.drawn_images = images_part.images_drawn()
        self.hold_level()
        # The images.
        images_part.image_select.blockSignals(True)
        images_part.image_select.clear()
        names = [e.name for e in book.images] if book else []
        for e in book.images if book else []:
            files = len(e.layer_ids)
            # A joined image (結合画像): its scenes counted rather than its files.
            notes = [x for x in (e.satellite, f"{len(e.scenes)} シーン" if len(e.scenes) > 1 else "",
                                 "ファイルなし" if not e.file else f"{files} ファイル" if files > 1 and len(e.scenes) <= 1 else "") if x]
            twin = QgsProject.instance().mapLayer(e.layer_id) if names.count(e.name) > 1 and e.layer_id else None
            if twin is not None:
                notes.append(twin.name())  # files of the same name in other folders: told apart by their layers
            note = f"（{'・'.join(notes)}）" if notes else ""
            # The time and the notes kept whole, the name (a long image ID) cut in its middle when the box is narrow.
            images_part.image_select.add_parts(f"{time_display.text(e.time) if e.time is not None else '日時不明'}  ", e.name, note)
            images_part.image_select.setItemData(images_part.image_select.count() - 1, images_part.image_tip(e), Qt.ItemDataRole.ToolTipRole)
        if book and image in book.images:
            images_part.image_select.setCurrentIndex(book.images.index(image))
        images_part.image_select.blockSignals(False)
        many = bool(book and len(book.images) > 1)
        images_part.prev_button.setEnabled(many)
        images_part.next_button.setEnabled(many)
        records = not dock.look_only_part.looks_only
        images_part.time_row.setVisible(records and image is not None and image.time is None)
        images_part.satellite_row.setVisible(records and image is not None and not image.satellite and book.keeps_satellite())
        images_part.image_select.setToolTip(plain_tip(images_part.image_tip(image)))
        # 分担 and 画像の評価 are of those who record.
        dock.assignment_bar.show_image(image if records else None)
        dock.review_bar.show_image(image if records else None)
        dock.reference_line.show_image(image)
        images_part.image_event_button.setVisible(records and image is not None and dock.context.config.events is not None)
        dock.manage_part.clear_button.setEnabled(bool(book and dock.store_set and not dock.store_set.remote and book.can_clear()))
        dock.overlay_part.only.setEnabled(image is not None)
        images_part.list_button.setEnabled(book is not None)
        if book is None or image is None:
            self._render_idle()
            return
        # 確度の初期値 by the kind of the image's sensor (first_confidence.py): the kinds read ahead of the form, and the
        # open form's level again (the image's 衛星名 found or typed since).
        dock.first_confidence_part.read_sensor_rows()
        dock.first_confidence_part.first_confidence_again()
        if self.idle is not False:
            self.idle = False
            self.idle_note.hide()
            self.work_area.show()
        if not book.loaded:
            # An image chosen: its records (and the others', for what carries over) are read now.
            dock.read_records()
            if book.loaded:
                return  # the local store: read and shown at once
        elif book.needs_around():
            # Another image of a shared store: its records and those around it are read now (shown once read).
            dock.read_around()
        # The records carried into an image lined up (位置ずらし・クイック幾何補正): their pixels follow.
        images_part.lineups_later()
        if not dock.status.text() and book.status:
            dock.status.setText(book.status)
        # The flows, the classification and what carries over: worked out once for the list, the form and the map.
        outer, self.memo = getattr(self, "memo", None), {}
        try:
            self._render_shown(book, image)
        finally:
            self.memo = outer

    def hold_level(self) -> None:
        """The screen's 機密区分 goes up to the records' (and the images') while an image is recorded on (the dock not closed)."""
        book = self.dock.book
        if book is None or book.current is None or self.dock.isHidden() or not classification.current():
            classification.hold("観測記録")
            return
        classification.hold("観測記録", {*(o.level for o in book.records if o.deleted_at is None),
                                     *(a.level for a in book.areas if a.deleted_at is None), *(e.level for e in book.images)})

    def render_carry_buttons(self) -> None:
        """
        「すべて継続」「すべて消失」 (「すべて不在」 for things of images after only, 「すべて消失・不在」 for both:
        absent_word_of), or with several rows chosen among which things of the images before and after,
        「選択を継続」「選択を消失」 that record just those (tsudo 2026-12-11; one row chosen: 「すべて」 still), or with
        things out of the map's view left out of the list, 「範囲内を継続」「範囲内を消失」 (in_view.py). There
        while something they record is left: those in a 不可範囲 are left to 「不可範囲内 n 件を不可に」.
        """
        dock = self.dock
        tr = self.tr
        carried, hidden, text = getattr(self, "carry_now", ([], [], ""))
        chosen = dock.records_part.carry_chosen()
        if chosen is not None:
            chosen &= {c.source.object_id for c in carried}
        hidden_ids = {id(c) for c in hidden}
        rest = [c for c in carried if id(c) not in hidden_ids and (not chosen or c.source.object_id in chosen)]
        # 「すべて不在」 when all are of images after (not come yet), 「すべて消失・不在」 when both (tsudo 2026-12-18).
        word = tr(absent_word_of(rest))
        as_word = (tr("この画像での消失（前の画像の対象物）・不在（後の画像だけの対象物）として一括記録") if "・" in word
                   else tr("この画像での{w}として一括記録").format(w=word))
        if chosen:
            self.carry_label.setText(text + tr("・選択 {n} 件").format(n=len(chosen)))
            self.carry_all_button.setText(tr("選択を継続"))
            self.carry_all_button.setToolTip(tr("一覧で選んだ前後の画像の対象物（白抜きの印）だけを、この画像でも継続として一括記録。不可範囲内のものは除く\n"
                                                "選択を 1 行以下にすると「すべて継続」"))
            self.absent_all_button.setText(tr("選択を{w}").format(w=word))
            self.absent_all_button.setToolTip(tr("一覧で選んだ前後の画像の対象物（白抜きの印）だけを、{a}。不可範囲内のものは除く\n"
                                                 "選択を 1 行以下にすると「すべて{w}」").format(a=as_word, w=word))
        elif dock.in_view_part.out_of_view_carried:
            # 「一覧は地図の表示範囲の記録だけ」 (in_view.py) left some out: those in view only (tsudo 2026-12-15 「範囲内だけ」).
            self.carry_label.setText(text)
            self.carry_all_button.setText(tr("範囲内を継続"))
            self.carry_all_button.setToolTip(tr("地図の表示範囲にある前後の画像の対象物（白抜きの印）だけを、この画像でも継続として一括記録。"
                                                "範囲外と不可範囲内のものは除く\n地図を動かすと範囲が変わる。画像全体は 管理 ▸ 設定"))
            self.absent_all_button.setText(tr("範囲内を{w}").format(w=word))
            self.absent_all_button.setToolTip(tr("地図の表示範囲にある前後の画像の対象物（白抜きの印）だけを、{a}。"
                                                 "範囲外と不可範囲内のものは除く\n地図を動かすと範囲が変わる。画像全体は 管理 ▸ 設定").format(a=as_word))
        else:
            self.carry_label.setText(text)
            self.carry_all_button.setText(tr("すべて継続"))
            self.carry_all_button.setToolTip(tr("前後の画像の対象物（白抜きの印）を、この画像でも継続として一括記録。不可範囲内のものは除く"))
            self.absent_all_button.setText(tr("すべて{w}").format(w=word))
            self.absent_all_button.setToolTip(tr("前後の画像の対象物（白抜きの印）を、{a}。不可範囲内のものは除く").format(a=as_word))
        self.carry_all_button.setVisible(bool(rest) and not dock.look_only_part.looks_only)
        self.absent_all_button.setVisible(bool(rest) and not dock.look_only_part.looks_only)

    def _gaps_later(self, book, image) -> None:
        """
        画像の欠け (core/obs/gaps.py): the places of the things that may be in
        the image, not read yet, read in a task (each set once); shown again
        when it is done, the things in the gap left out. Until then they are
        shown; also when the image cannot be read (tsudo 2026-12-24: 「失敗時は
        すべて出す」), which is then tried again (GAPS_AGAIN_MS).
        """
        dock = self.dock
        if image is None or not image.file or not book.loaded or self._gaps_reading is not None:
            return
        forgot = dock.prepare_gaps(book)
        places = book.gaps.unknown(image.id, [c.source for c in dock.overlay_part.carried_now(book)]) if not forgot else book.unknown_gaps(image.id)
        asked = (id(book), image.id, book.gaps.look_of(image.id), tuple(places))
        if not places or asked == self._gaps_asked:
            if forgot:
                QTimer.singleShot(0, self.render)
            return
        self._gaps_asked = asked
        self._gaps_reading = image.id

        def done(found) -> None:
            self._gaps_reading = None
            if dock.book is not book:
                return
            why = book.gaps.failed(image.id)
            self._gaps_read(book, image, why)
            if found or forgot or why:
                self.render()

        def failed(_message) -> None:
            self._gaps_reading = None

        run_task(self.tr("画像の欠けの確認"), lambda _task: book.find_gaps(image.id), done, failed, hidden=True)

    def _gaps_read(self, book, image, why: str) -> None:
        """An image's gap was read, or could not be (`why`): said once in the log, and asked again a little later."""
        what = (id(book), image.id, book.gaps.look_of(image.id))
        if not why:
            if self._gaps_failed[0] == what:
                self._gaps_failed = (None, 0)
                self.gaps_timer.stop()
            return
        times = self._gaps_failed[1] if self._gaps_failed[0] == what else 0
        if not times:
            QgsMessageLog.logMessage(self.tr("{name} の画像の欠けは確認できず、前後の画像の対象物をすべて表示（読み込みに失敗: {why}）").format(
                name=image.name, why=why), LOG_TAG, Qgis.MessageLevel.Warning, notifyUser=False)
        self._gaps_failed = (what, times + 1)
        if times < len(GAPS_AGAIN_MS):
            self.gaps_timer.start(GAPS_AGAIN_MS[times])

    def _gaps_again(self) -> None:
        """The image recorded on asked for its gap again (it could not be read a moment ago)."""
        book = self.dock.book
        self._gaps_asked = None
        if book is not None and book.current is not None:
            self._gaps_later(book, book.current)

    def _render_shown(self, book, image) -> None:
        """The image's list, its counts and buttons, the form's offers, the flow and the map (render, an image chosen)."""
        dock = self.dock
        ai_part = dock.ai_part
        in_view_part = dock.in_view_part
        look_only_part = dock.look_only_part
        overlay_part = dock.overlay_part
        records_part = dock.records_part
        table_part = dock.table_part
        # The AI results as the records are now (ui/obs_dock/ai.py).
        ai_part.follow_ai_of(book, image)
        # The map's view the list keeps to (「一覧は地図の表示範囲の記録だけ」, in_view.py; None: the whole image).
        view = in_view_part.in_view_now = in_view_part.view_test()
        # Only what the list shows (大分類, 自分の記録のみ, the view), which is all 「すべて継続」「すべて消失」 record.
        filtered = records_part.carry_shown(view=False)
        carry_listed = [c for c in overlay_part.carried_now(book) if filtered is None or filtered(c)]
        carried = [c for c in carry_listed if view is None or view.carried(c)]
        in_view_part.out_of_view_carried = len(carry_listed) - len(carried)
        hidden = [c for c in book.unseen_carried(carried) if not book.unclassed(c.source)]
        shown_carry = records_part.carry_shown()
        self._render_carry(book, image, carried, hidden, shown_carry)
        self.render_carry_buttons()
        self.unseen_inside_button.setVisible(bool(hidden) and not look_only_part.looks_only)
        self.unseen_inside_button.setText(self.tr("不可範囲内 {n} 件を不可に").format(n=len(hidden)))
        dock.modes_part.unseen_area_button.setVisible(book.keeps_unseen_areas() and not look_only_part.looks_only)
        shown = book.records if dock.manage_part.deleted_check.isChecked() else overlay_part.once("living", book.living)
        here = sorted((o for o in shown if image and o.image_id == image.id), key=lambda o: o.object_name)
        objects = overlay_part.once("flows", book.flows)
        taxa = overlay_part.once("taxonomy", book.taxonomy)
        every = len([o for o in here if o.deleted_at is None])
        # 「自動位置補正」: an image open as a file, with things of the images before (to carry, or carried here).
        self.lineup_button.setVisible(not look_only_part.looks_only and dock.lineup_part.can_line_up(image, len(carried), every))
        _offer_words(book, dock, objects, taxa)
        records_part.render_root_filter(taxa)
        deeper = bool(records_part.class_filter) and len(records_part.class_filter) > 1
        records_part.class_filter_label.setText(self.tr("分類: {k} 以下").format(k=kind_of(records_part.class_filter)) if deeper else "")
        records_part.unfilter_button.setVisible(bool(records_part.class_filter))
        if records_part.class_filter:
            here = [o for o in here if records_part.shown_kind(o.kind, taxa)]
        if self.mine_only.isChecked():
            mine = self.my_names()
            here = [o for o in here if is_mine(o.recorded_by, mine)]
        # The view (in_view.py): what the map shows of them; noted with the rest, to tell when the map shows others.
        areas = self._areas_listed(book)
        in_view_part.view_note([*((f"o:{o.id}", o) for o in here), *((f"c:{c.source.object_id}", c) for c in carry_listed),
                                *((f"r:{ai_part.feed.rows[r][1].tag}", ai_part.feed.seen(r)) for r in ai_part.ai_new_shown(view=False)),
                                *((f"a:{a.id}", a) for a in areas)], view)
        found = ai_part.ai_new_shown()
        out_of_view = 0
        if view is not None:
            inside = [o for o in here if view.record(o)]
            out_of_view = len([o for o in here if o.deleted_at is None]) - len([o for o in inside if o.deleted_at is None])
            here = inside
            areas = [a for a in areas if view.area(a)]
        self._render_counts(here, every, out_of_view)
        shown_as = ("image", image.id if image is not None else None)
        kept = table_part.chosen_rows() if shown_as == self.shown_as else None
        scrolled = table_part.table.verticalScrollBar().value()
        # The columns sized once when filled: sized to the contents as each cell is set, a list of a few hundred
        # rows (a car park: 2026-11-18, 300 rows took 20 s) costs a pass over every row per cell.
        header = table_part.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        table_part.table.setUpdatesEnabled(False)
        try:
            self._render_image(here, carried, hidden, areas, len(in_view_part.view_shown) < len(in_view_part.view_items), found)
        finally:
            header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            table_part.table.setUpdatesEnabled(True)
        self.shown_as = shown_as
        if kept is not None:
            table_part.choose_rows(*kept)
            # Where the list was scrolled to, too (shown anew, it starts at the top).
            table_part.table.updateGeometries()
            table_part.table.verticalScrollBar().setValue(scrolled)
        else:
            table_part.table.verticalScrollBar().setValue(0)
        # The rows chosen again: 「選択を継続」 or 「すべて継続」 as they are.
        self.render_carry_buttons()
        ai_part.render_ai_bar()
        self._render_flow()
        dock.many.follow_book()
        dock.show_offline()
        dock.changed.emit()
        overlay_part.draw()

    def _render_counts(self, here: list, every: int, out_of_view: int) -> None:
        """The list's counts (大分類・「自分の記録のみ」・表示範囲 and the 数量)."""
        listed = len([o for o in here if o.deleted_at is None])
        counted = [quantity_of(o) for o in here if o.deleted_at is None]
        text = (self.tr("表示範囲 {n} / この画像 {all} 件").format(n=listed, all=every) if out_of_view else
                self.tr("この画像 {n} 件").format(n=every) if listed == every else
                self.tr("この画像 {n} / {all} 件").format(n=listed, all=every))
        # 数量 (2026-11-24): the things the records listed stand for, when one stands for several.
        self.count_label.setText(text + (self.tr("（数量 計 {n}）").format(n=f"{sum(counted):,}") if any(n >= 2 for n in counted) else "")
                                 + (self.tr("・削除済みも表示") if self.dock.manage_part.deleted_check.isChecked() else ""))
        self.count_label.setToolTip(self.tr("この画像の記録の件数（大分類・「自分の記録のみ」で絞り込み中は 表示 / 全体）\n"
                                            "表示範囲: 地図に見えている範囲の記録だけを一覧に表示中（管理 ▸ 設定の「一覧は地図の表示範囲の記録だけ」）\n"
                                            "数量 計: 表示中の記録が表す対象物の数の合計（数量のない記録は 1、消失・不可は 0）"))

    def _render_carry(self, book, image, carried: list, hidden: list, shown_carry) -> None:
        """What the images before have that is not here yet, in words (carry_now)."""
        in_view_part = self.dock.in_view_part
        overlay_part = self.dock.overlay_part
        # Those in the image's gap (画像の欠け) are not carried into it: only counted, so that it is seen they were left out.
        gaps = len([c for c in overlay_part.carried_now(book, gaps=True) if shown_carry is None or shown_carry(c)])
        gap_note = self.tr("（画像の欠けの {n} 件を除く）").format(n=gaps) if gaps else ""
        out_note = self.tr("（範囲外 {n} 件）").format(n=in_view_part.out_of_view_carried) if in_view_part.out_of_view_carried else ""
        self.carry_now = (carried, hidden, self.tr("前後の画像の対象物 {n} 件").format(n=len(carried)) + gap_note + out_note
                          if carried or gaps or out_note else "")
        self._gaps_later(book, image)

    def _render_idle(self) -> None:
        """
        No image chosen (or no store): only a note (tsudo 2026-11-10). What was
        being done on an image ends; the lists, the forms and recording wait
        for an image.
        """
        dock = self.dock
        modes_part = dock.modes_part
        if self.idle is False:
            dock.status.clear()  # said of the image no longer chosen
        self.idle = True
        if dock.map_input_part.area_mode:
            modes_part.set_area_mode(False)
        if dock.many.mode:
            modes_part.set_many_mode("")
        if dock.active:
            modes_part.set_active(False)
        dock.form_part.close_form()
        self.work_area.hide()
        self.shown_as = None
        self.render_idle_note()
        self.idle_note.show()
        dock.changed.emit()
        dock.overlay_part.draw()

    def render_idle_note(self) -> None:
        dock = self.dock
        tr = self.tr
        if dock.book is None:
            text = tr("保存先なし") if dock.context.config.local_observations else \
                tr("保存先なし（管理者に連絡: observationStores）［E703］")
        else:
            text = tr("画像が未選択\n"
                      "画像カタログで画像を開くか、「ファイルなしで記録」を押すと、ここに記録の一覧と入力欄を表示")
        said = dock.status.text()
        self.idle_note.setText(text + (f"\n\n{said}" if said and said != NO_IMAGE else ""))

    def _areas_listed(self, book) -> list:
        """The image's 不可範囲・誤検出 the list shows before the map's view (「自分の記録のみ」: one's own)."""
        areas = book.image_areas(deleted=self.dock.manage_part.deleted_check.isChecked())
        if self.mine_only.isChecked():
            mine = self.my_names()
            areas = [a for a in areas if is_mine(a.recorded_by, mine)]
        return areas

    def _render_image(self, here: list[Observation], carried: list[CarryOver], hidden: Optional[list[CarryOver]] = None,
                      areas: Optional[list] = None, out_of_view: bool = False, found: Optional[list[int]] = None) -> None:
        """
        The list: the image's records, the things carried over, the AI results that are none of them (`found`, ui/obs_dock/ai.py),
        the 不可範囲・誤検出 (`out_of_view`: the view left some out).
        """
        dock = self.dock
        ai_part, records_part, table_part = dock.ai_part, dock.records_part, dock.table_part
        tr = self.tr
        book = dock.book
        if areas is None:
            areas = self._areas_listed(book)
        # 可動部 (2026-12-01): a column of its own while a record of this image says some.
        with_parts = any(o.parts for o in here)
        extra = [""] if with_parts else []
        # 出どころ next to the name while there are AI results to read there (at the dock's usual width the rest is off to the right).
        self._origin_from, self._origin_first = 6 if with_parts else 5, ai_part.ai_lists() and bool(ai_part.feed.total)
        table_part.set_head(*self.laid([tr("対象物"), tr("種別"), tr("活動"), *([tr("可動部")] if with_parts else []), tr("長さ（× 幅）・向き"), tr("備考"),
                       tr("出どころ"), tr("記録者"), tr("更新"), ""]), rows=len(here) + len(carried) + len(found or []) + len(areas))

        def parts(o: Observation) -> list:
            if not with_parts:
                return []
            return [parts_text(o.parts, book.parts_of(o)) if o.parts else ""]
        mine = self.my_names() if self.mine_only.isChecked() else None

        def measure(o: Observation) -> str:
            if o.length is None:
                return ""
            size = f"{km_text(o.length)} × {km_text(o.width)}" if o.width is not None else km_text(o.length)
            return f"{size}・{heading_text(o.heading)}"

        waiting = dock.waiting_ids()
        sending = dock.sending_ids()
        # 「消失」 the first time its thing was not there after a sighting, 「不在」 otherwise (not come yet, still away; 2026-12-18).
        away = dock.overlay_part.once("away", book.away_ids)
        for o in here:
            gone = o.deleted_at is not None
            buttons = table_part.small((tr("復元"), tr("削除した記録を復元"), lambda o=o: dock.thing_removal_part.restore_row(o))) if gone else \
                table_part.small((tr("流れ"), tr("この対象物の流れ（帯グラフ・表・地図の軌跡）を一覧の下に表示。もう一度押すと閉じる"),
                                  lambda o=o: records_part.toggle_flow(o.object_id), o.object_id == records_part.chosen))
            # 判読の種別 (2026-12-05) after the kind (同定) when it was read as another.
            # 候補の種別 (2026-12-10) while not settled, or when found out to be none of them: 「護衛艦（候補: あさぎり型・むらさめ型）」.
            kind = kind_label(o, book.class_names) + (tr("（判読: {k}）").format(k=o.read_kind) if o.read_kind and path_of(o.read_kind) != path_of(o.kind) else "")
            table_part.row(self.laid([o.object_name + quantity_mark(o), kind, o.activity if o.present else tr(state_text(o, o.id in away)), *parts(o),
                                      measure(o), o.note, origin_label(o.ai) or ai_part.ai_origin_here(o), self._made_by(o), self._updated(o), ""]),
                           None if gone else (lambda o=o: self.open_row(o, editing=o)),
                           style="deleted" if gone else "unseen" if o.unseen else "", buttons=buttons, records=[] if gone else [o],
                           reported=o.id in dock.alerts_part.reported,
                           waiting=o.id in waiting, sending=o.id in sending, key=f"o:{o.id}")
            self.origin_tip(origin_text(o.ai))
        hidden_ids = {id(c) for c in hidden or []}
        ai = ai_part.ai_now()
        for c in carried:
            s = c.source
            # A thing of an image after only (not come yet): 「不在」, not 「消失」 (tsudo 2026-12-18).
            absent = (tr("不在"), tr("この画像での不在（まだ来ていない）を記録")) if c.side == "after" else (tr("消失"), tr("この画像での消失を記録"))
            buttons = table_part.small((tr("継続"), tr("AI が見つけた位置・大きさで継続として記録") if ai.records and s.object_id in ai.matched else
                                  tr("この画像でも継続として記録"), lambda s=s: records_part.carry(s.object_id, True)),
                                 (*absent, lambda s=s: records_part.carry(s.object_id, False)))
            side = tr("前") if c.side == "before" else tr("後")
            said, tip = ai_part.ai_origin(s)
            table_part.row(self.laid([s.object_name + quantity_mark(s), s.kind, f"{s.activity}（{side}の画像 {time_display.text(s.image_time)}）", *extra,
                                      measure(s), tr("不可範囲内（記録なし）") if id(c) in hidden_ids else "", said, s.recorded_by, "", ""]),
                           lambda s=s: self.open_row(s, source=s),
                           style="unseen" if id(c) in hidden_ids else "sure" if s.object_id in ai.sure else "ghost", buttons=buttons, key=f"c:{s.object_id}")
            self.origin_tip(tip)
        ai_part.ai_rows(found or [], extra, measure)
        for a in areas:
            gone = a.deleted_at is not None
            what = tr("不可範囲") if a.unseen else tr("誤検出")
            buttons = table_part.small((tr("復元"), tr("削除した{what}を復元").format(what=what), lambda a=a: records_part.restore_areas([a]))) if gone else \
                table_part.small((tr("削除"), tr("この不可範囲を削除（中の「不可」の記録も削除）") if a.unseen else tr("この誤検出を削除（誤検出の判定を取り消し）"),
                                  lambda a=a: records_part.remove_areas([a])))
            table_part.row(self.laid([area_label(a), "", "", *extra, "", a.note, origin_label(a.ai), a.recorded_by, time_display.text(a.updated_at), ""]),
                           lambda a=a: records_part.fit_area(a), style="deleted" if gone else "unseen" if a.unseen else "area",
                           buttons=buttons, key=f"a:{a.id}")
            self.origin_tip(origin_text(a.ai))
        table_part.end_rows()
        if table_part.table.rowCount() == 0:
            every = len([o for o in book.records if o.image_id == (book.current.id if book.current else None) and o.deleted_at is None])
            table_part.row([tr("表示範囲に記録なし（この画像 {n} 件）。地図を動かすか縮小すると表示").format(n=every) if out_of_view else
                            tr("自分の記録なし。「自分の記録のみ」を外すと全員の記録を表示") if mine else
                            tr("該当する記録なし（大分類の絞り込み中）") if records_part.class_filter else tr("記録なし") if dock.look_only_part.looks_only else
                            tr("記録なし。「クリック記録」を押して地図をクリック")])

    def laid(self, cells: list) -> list:
        """A row's cells (the list's names) in the order shown: 出どころ after the name while there are AI results."""
        if self._origin_first:
            cells.insert(1, cells.pop(self._origin_from))
        return cells

    def origin_tip(self, text: str) -> None:
        """The 出どころ cell of the row just added says all of it when pointed at (the model, the score, the result's id)."""
        item = self.dock.table_part.table.item(self.dock.table_part.rows_filled - 1, 1 if self._origin_first else self._origin_from) if text else None
        if item is not None:
            item.setToolTip(plain_tip(text))

    def _updated(self, o: Observation) -> str:
        """「更新」 of a row: when, and the 確認の状態 while it is not looked over (tsudo 2026-12-05)."""
        when = time_display.text(o.updated_at)
        return f"{when}・{self.tr(o.review_state)}" if rv.unconfirmed(o) else when

    def _made_by(self, o: Observation) -> str:
        """「記録者」 of a row: who made the record, and who changed it last when someone else did."""
        made = o.recorded_by.strip()
        by = o.updated_by.strip()
        if by and made and by.casefold() != made.casefold() and o.updated_at > o.created_at:
            return self.tr("{made}（更新 {by}）").format(made=made, by=by)
        return made or by

    def my_names(self) -> list[str]:
        """Oneself: the 「記録者」 name and the user name the edits are stamped with (分担 holds it too)."""
        return my_names(self.dock.observer_shown(), edit_stamp.user_name())

    def ensure_active(self) -> None:
        if not self.dock.active:
            self.dock.modes_part.set_active(True, quiet=True)

    def open_row(self, o, editing=None, source=None) -> None:
        """
        A row of the list chosen: its record (or the thing carried over) in the
        form, the map on it; something typed in another form asked about first
        (操作性点検の再検証 R3), the same one kept as typed. For someone who only
        looks (look_only.py): the map on it.
        """
        dock = self.dock
        images_part = dock.images_part
        if not dock.look_only_part.looks_only and not images_part.form_holds(editing=editing, source=source):
            if not images_part.let_form_go(self.tr("「{n}」を開く").format(n=images_part.named(o))):
                return
            self.ensure_active()
            if source is not None:
                dock.ai_part.open_carried(source)
            else:
                dock.form_part.open_form(o.lon, o.lat, editing=editing)
        dock.records_part.center(o)

    def _render_flow(self) -> None:
        dock = self.dock
        records_part = dock.records_part
        book = dock.book
        rows = [o for o in dock.overlay_part.once("living", book.living) if o.object_id == records_part.chosen] if records_part.chosen else []
        show = bool(rows)
        self.flow_box.setVisible(show)
        if not show:
            return
        flow = flow_of(rows)
        tr = self.tr
        self.flow_box.setTitle(f"{flow.name}（{flow.kind or tr('種別なし')}・{flow.object_id}）")
        latest = (flow.activity or tr("活動の記録なし")) if flow.present else tr(absent_word(flow.away))
        if flow.unseen:
            latest += tr("（最新の画像では{u}）").format(u=unseen_label(flow.unseen))
        counts = flow.quantities()
        # 数量 as it went (30 → 22 → 31), for a group; the middle left out when it changed many times.
        shown = counts if len(counts) <= 6 else [*counts[:2], "…", *counts[-2:]]
        many = tr("・数量 {q}").format(q=" → ".join(str(n) for n in shown)) if counts else ""
        self.flow_summary.setText(f"{time_display.text(flow.first)} 〜 {time_display.text(flow.last)}・{flow.seen} 画像で確認・移動 {km_text(flow.distance)}{many}・最新: {latest}")
        self.flow_strip.set_flow(flow)
        last = flow.observations[-1] if flow.observations else None
        plan = book.plan_for(flow.kind, flow.name, last.member_id if last is not None else "") if book.keeps_parts() else None
        defs = plan.recorded() if plan is not None else []
        shown = self.flow_parts.set_records(rows, defs)
        summary = parts_summary(rows, defs) if shown else ""
        self.flow_parts_label.setText(tr("可動部の推移") + (f"（{summary}）" if summary else ""))
        self.flow_parts_label.setVisible(shown)
        self.flow_parts.setVisible(shown)
        # The thing's plan as its latest record says it, its parts changed from the one before marked 「!」.
        seen = sorted((o for o in rows if o.present and o.deleted_at is None and o.parts), key=time_key)
        if shown and seen:
            now = match_parts(seen[-1].parts, defs)
            before = match_parts(seen[-2].parts, defs) if len(seen) >= 2 else {}
            self.flow_plan.set_plan(plan, front_of(path_of(flow.kind)))
            self.flow_plan.set_values(now, [d.id for d in defs if part_changed(now.get(d.id), before.get(d.id))], before)
            self.flow_plan.setToolTip(tr("現在の平面図（{t} の記録。! は前の記録から変わった部品）").format(t=time_display.text(time_key(seen[-1]))))
        self.flow_plan.setVisible(bool(shown and seen))
        self.steps_table.setRowCount(0)
        self._steps = flow.steps
        for s in flow.steps:
            r = self.steps_table.rowCount()
            self.steps_table.insertRow(r)
            cells = [time_display.text(s.start) if s.start == s.end else f"{time_display.text(s.start)} 〜 {time_display.text(s.end)}",
                     tr(unseen_label(s.unseen)) if s.unseen else ((s.activity or "—") + (f" ×{s.quantity}" if s.quantity >= 2 else "")) if s.present
                     else tr(absent_word(s.away)),
                     str(s.count),
                     km_text(s.moved) if s.moved is not None and s.moved > 0 else ""]
            for i, c in enumerate(cells):
                item = QTableWidgetItem(c)
                if s.unseen:
                    item.setForeground(QColor(UNSEEN_COLOR))
                elif not s.present:
                    item.setForeground(QColor("#dc2626"))
                self.steps_table.setItem(r, i, item)
        if self.flow_box.property("object") != flow.object_id:
            self.flow_box.setProperty("object", flow.object_id)
            records_part.rename_input.setText(flow.name)
            records_part.rekind_input.setText(flow.kind)
        # The classification may have changed (分類体系の編集); what is typed stays.
        records_part.render_rekind()
        records_part.merge_select.clear()
        records_part.merge_select.addItem(tr("統合先の対象物…"), "")
        for f in dock.overlay_part.once("flows", book.flows):
            if dock.one_thing_part.may_merge(flow, f):
                records_part.merge_select.addItem(f"{f.name}（{f.kind}・{time_display.text(f.last)}）", f.object_id)
        dock.kind_candidates_part.render_flow_candidates(rows)

    def _step_clicked(self, row: int, _col: int) -> None:
        """
        A row of the thing's flow clicked: its image shown and its record
        flashed on the map, nothing more (tsudo 2026-11-18 asked why a click
        there started 「クリック記録」 with the record in the form: a look at
        the flow is not an edit). A double click opens the record.
        """
        dock = self.dock
        steps = getattr(self, "_steps", [])
        if not 0 <= row < len(steps):
            return
        o = steps[row].observations[0]
        if dock.records_part.go_to_record(o):
            if 0 <= row < self.steps_table.rowCount():
                self.steps_table.selectRow(row)  # the flow was shown anew for the other image
            self._flash(o)
            when = time_display.text(time_key(o))
            dock.say((self.tr("{when} の画像へ移動") if dock.look_only_part.looks_only else self.tr("{when} の画像へ移動。ダブルクリックでこの記録を編集")).format(when=when))

    def _step_double_clicked(self, row: int, _col: int) -> None:
        steps = getattr(self, "_steps", [])
        if 0 <= row < len(steps):
            self.dock.records_part.open_record(steps[row].observations[0])

    def _flash(self, o: Observation) -> None:
        """A record's place flashed on the map."""
        try:
            self.dock.canvas.flashGeometries([QgsGeometry.fromPointXY(QgsPointXY(o.lon, o.lat))], QgsCoordinateReferenceSystem("EPSG:4326"))
        except Exception:  # noqa: BLE001 (only a hint)
            pass
