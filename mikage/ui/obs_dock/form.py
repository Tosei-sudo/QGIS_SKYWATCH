"""
観測記録ドックの入力欄 (ui/obs_dock, docs/architecture.md 段階7): the form of a record: its kind, activity, numbers,
candidates and confidence, and its submission. A part of the dock (part.py).
"""
from __future__ import annotations

import re
from dataclasses import asdict, replace
from typing import Any, Callable, Optional

from qgis.PyQt.QtCore import QEvent, Qt
from qgis.PyQt.QtWidgets import (
    QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QTabWidget, QToolButton, QVBoxLayout,
    QWidget,
)

from .. import theme
from ...core import classification, time_display
from ...core.obs.api import (
    FormValues, KindCandidate, MatchCandidate, js_round, AWAY, now_ms, UNSEEN, Observation, unseen_label, find, kind_of, member_names,
    member_specs_at, name_label_of, origin_text, path_of, quantity_of, read_quantity, size_candidate_text, spec_text, specs_at, time_key,
    within,
)
from ...core.util import read_number
from ...qgis_io.prefs import observations as obs_prefs
from ..docks import plain_label, plain_tip, settle_layouts
from ..flow_layout import FlowLayout
from ..form_section import ACTIVITY_HUE, FormSection, Hue, KIND_HUE
from ..kind_levels import KindLevels, chip_button, kind_level_rows
from ..pick_list import PickItem, PickList
from .activity_rows import ACTIVITY_KEYS, ActivityRows
from ..emphasis import LIGHT, emphasize
from ..fit import close_hidden_rows
from ..level_fields import LevelFields
from ..list_views import MenuToolButton
from ..note_assist import NoteAssist
from ..text_assist_ui import NoteFields, NoteTidy
from .common import button, completer
from .thing_removal import TIP as THING_REMOVAL_TIP
from .part import Part


#: Known individuals shown as buttons at most, the others in 「ほか n ▾」's list (also with 「分類の選択肢が多いとき」 at
#: 「ボタン」: tsudo 2026-12-25 「個体のその他は残してほしい」「あくまで分類のステップだけ」).
MEMBER_CHIPS_MAX = 24


class FormPart(Part):
    """観測記録ドックの入力欄."""

    #: The form kept where it opened (_hold_form), and the tallest it has been at a dock's width: (width, height).
    _form_held = False
    _form_tallest = (0, 0)
    #: 「ほか n ▾」 after the individuals' buttons (when there are more), the list it opened last, and what it lists.
    member_more: Optional[QToolButton] = None
    member_list: Optional[PickList] = None
    _member_rows: tuple = ((), [], "", [])
    #: Whether the red line asks for a class (_ask_class).
    _class_asked = False
    #: The individuals' buttons: (name, button).
    _member_chips: list = []

    def __init__(self, dock):
        super().__init__(dock)
        #: The form's place and what it is about: (lon, lat, the record changed, the thing carried over).
        self.pending: Optional[tuple] = None
        #: What the form said when opened (to tell whether anything was typed since).
        self.filled: Optional[FormValues] = None
        #: The name in 「対象物」 whose thing's kind and activity were put in last (_object_typed: again only when changed).
        self.object_said = ""
        #: The image the form is about (FormPart.open_form), None when it is closed.
        self.form_image = None
        #: The kept record (保存できなかった記録) the form is open on again, '' for none.
        self.draft_id = ""
        self.offered: list[MatchCandidate] = []
        #: 「対象物」 as given (its name, its class then) and as put there since (follow_class): a name given after the
        #: class is after the one chosen now.
        self.name_given = ("", "", "")
        #: The 同一候補 chosen in a new record's form: the record is saved as that thing's 継続 (while 「対象物」 says its name).
        self.picked: Optional[MatchCandidate] = None
        #: 長さからの候補 shown (ui/obs_dock/form.py _render_size_candidates).
        self.size_offered: list = []
        #: What 「地図で測る」 measured for the open form (drawn until it closes).
        self.form_measure = None

    # ---- building

    def build_form(self) -> None:
        """
        The record's form: 「基本」 is all a record needs (Enter saves it from there); 「詳細」 and 「可動部」 hold what is
        recorded more deeply (tsudo 2026-12-01). It opens on 「基本」; a tab's name counts what is filled in it.
        """
        dock = self.dock
        tr = self.tr
        self.form = QGroupBox()
        form_box = QVBoxLayout(self.form)
        self.form_tabs = QTabWidget()
        self.form_tabs.setObjectName("obsFormTabs")
        self.form_tabs.setDocumentMode(True)
        self.basic_page = QWidget()
        f = QFormLayout(self.basic_page)
        f.setContentsMargins(0, 6, 0, 0)
        self.detail_page = QWidget()
        fd = QFormLayout(self.detail_page)
        fd.setContentsMargins(0, 6, 0, 0)
        self.parts_page = QWidget()
        fp = QVBoxLayout(self.parts_page)
        fp.setContentsMargins(0, 6, 0, 0)
        self.form_tabs.addTab(self.basic_page, tr("基本"))
        self.form_tabs.addTab(self.detail_page, tr("詳細"))
        self.form_tabs.addTab(self.parts_page, tr("可動部"))
        form_box.addWidget(self.form_tabs)
        self._build_thing(f)
        self._build_kind(f)
        dock.movable_part.build_parts_editor(fp)
        self._build_quantity(fd)
        dock.building_part.build_building_row(fd)
        dock.organization_part.build_record_organization(fd)
        self._build_measures(fd)
        self._build_note(f)
        self._build_levels(fd)
        self._build_buttons(form_box)
        # The rows shown only sometimes (建物, 組織, 長さ・幅・向き, 備考's proposals, 出どころ…) leave no blank while hidden
        # (Qt 5 kept 6 px for each: 42 px above 備考 for a point, 2026-11-30).
        for rows in (f, fd, self.kind_section.rows, self.activity_section.rows):
            close_hidden_rows(rows)
        for edit in (self.object_input, self.kind_input, self.activity_input, self.quantity_input, self.length_input, self.width_input,
                     self.heading_input, self.note_input):
            edit.returnPressed.connect(lambda: self.submit(True))
        # Below the list (added after it): the record chosen there opens under it.
        self.form.hide()

    def _build_thing(self, f: QFormLayout) -> None:
        """「対象物」, what is said of the name typed, and the candidates."""
        tr = self.tr
        self.object_label = QLabel(tr("対象物"))
        self.object_input = QLineEdit()
        self.object_input.setPlaceholderText(tr("空欄で新規"))
        self.objects_model = completer(self.dock, self.object_input)
        self.object_input.textChanged.connect(lambda _t: self.render_title())
        self.object_input.textEdited.connect(lambda _t: self.object_typed())
        self.object_input.editingFinished.connect(self.object_typed)
        f.addRow(self.object_label, self.object_input)
        # An other name of a known individual typed: said, with a button for its own name (one click, never by itself).
        self.member_hint = QWidget()
        hint = QHBoxLayout(self.member_hint)
        hint.setContentsMargins(0, 0, 0, 0)
        self.member_hint_label = plain_label(QLabel())
        self.member_hint_label.setWordWrap(True)
        hint.addWidget(self.member_hint_label, 1)
        self.member_hint_button = button("", "", self.use_member_name)
        hint.addWidget(self.member_hint_button)
        self.member_hint.hide()
        f.addRow(self.member_hint)
        self.dock.one_thing_part.build_thing_hint(f)
        self.candidates_box = QWidget()
        self.candidates_layout = FlowLayout(self.candidates_box)
        f.addRow(self.candidates_box)
        # 長さからの候補 (tsudo 2026-12-02): a new record's classes and individuals by the length measured (form.py).
        self.size_box = QWidget()
        self.size_box.setObjectName("obsSizeCandidates")
        self.size_layout = FlowLayout(self.size_box)
        f.addRow(self.size_box)
        self.size_box.hide()

    def _build_kind(self, f: QFormLayout) -> None:
        """分類, 活動 and 確度."""
        dock = self.dock
        tr = self.tr
        self.kind_input = QLineEdit()
        self.kind_input.setPlaceholderText("船舶 > 支援船 > 〇〇級")
        self.kinds_model = completer(dock, self.kind_input)
        self.kind_input.textChanged.connect(lambda _t: self.render_title())
        self.kind_input.textEdited.connect(lambda _t: self.kind_changed())
        # 「候補」 after it and the row of the candidates under it (候補の種別, 2026-12-10; ui/obs_dock/kind_candidates.py).
        # The kind and the activity each in a strip of their colour, the field first and its buttons under it (tsudo
        # 2026-12-25: 「どこが活動の選択で分類がどこかわかりにくくなった」; ui/form_section.py).
        self.kind_section = FormSection(tr("分類"), KIND_HUE)
        self.activity_section = FormSection(tr("活動"), ACTIVITY_HUE)
        dock.kind_candidates_part.init_kind_candidates(self.kind_section)
        # 「見分け方 n」: the articles of ナレッジ for the class or the candidates (ui/obs_dock/knowledge.py).
        dock.knowledge_part.init_knowledge(self.kind_section)
        # One row per level (大分類, 種別, 級…), each with its choices and the chosen one pressed.
        self.kind_path_box = QWidget()
        self.kind_path_layout = QVBoxLayout(self.kind_path_box)
        self.kind_path_layout.setContentsMargins(0, 0, 0, 0)
        self.kind_levels = KindLevels(hue=KIND_HUE)
        # The individuals' row (form.py) counted in the captions' width: the buttons stay where they are when it comes.
        self.kind_levels.more_captions = ("個体",)
        self.kind_levels.chosen.connect(self.choose_kind)
        dock.kind_candidates_part.wire_kind_candidates()
        self.kind_path_layout.addWidget(self.kind_levels)
        # 「組織」 above 大分類 (組織で絞る, 2026-12-02; ui/obs_dock/organization.py).
        dock.organization_part.init_org_filter()
        self.kind_section.add(self.kind_path_box)
        self.specs_label = plain_label(QLabel())
        self.specs_label.setWordWrap(True)
        self.kind_section.add(self.specs_label)
        f.addRow(self.kind_section)
        # The activities by heading (ui/obs_dock/activity_rows.py).
        self.chips_box = ActivityRows(lambda word: (self.put_activity(word), self.settle_held()), hue=ACTIVITY_HUE)
        self.activity_input = QLineEdit()
        self.activities_model = completer(dock, self.activity_input)
        self.activity_input.textEdited.connect(lambda _t: self._render_chips())
        self.activity_section.set_field(self.activity_input)
        self.activity_section.add(self.chips_box)
        f.addRow(self.activity_section)
        self.confidence_select = QComboBox()
        self.confidence_select.currentIndexChanged.connect(lambda _i: self._render_confidence())
        f.addRow(tr("確度"), self.confidence_select)

    def _build_quantity(self, fd: QFormLayout) -> None:
        """数量 (tsudo 2026-11-24): how many things of the kind this one record stands for (a group not placed one by one)."""
        tr = self.tr
        self.quantity_input = QLineEdit()
        self.quantity_input.setPlaceholderText("1")
        self.quantity_input.setMaximumWidth(self.dock.fontMetrics().horizontalAdvance("0") * 9)
        self.quantity_input.setToolTip(tr("この記録 1 件が表す対象物の数（空欄は 1）\n"
                                          "同じ種別がまとまって並ぶとき（駐車場の車両 30 台など）に、1 つずつ置かずに 1 件で記録"))
        self.quantity_input.textEdited.connect(lambda _t: self.render_form_tabs())
        self.quantity_label = QLabel(tr("数量"))
        self.quantity_hint = QLabel(tr("空欄は 1。まとめて 1 件で記録するときの数"))
        theme.tint(self.quantity_hint, "color: #6b7280;")
        # Wrapped: one line of it made the form (and the dock) wider than a narrow dock, its right edge cut off.
        self.quantity_hint.setWordWrap(True)
        self.quantity_row = QWidget()
        quantity_line = QHBoxLayout(self.quantity_row)
        quantity_line.setContentsMargins(0, 0, 0, 0)
        quantity_line.addWidget(self.quantity_input)
        quantity_line.addWidget(self.quantity_hint, 1)
        fd.addRow(self.quantity_label, self.quantity_row)

    def _build_measures(self, fd: QFormLayout) -> None:
        """長さ, 幅 and 向き, typed or measured on the map."""
        tr = self.tr
        self.length_input = QLineEdit()
        self.length_input.textEdited.connect(lambda _t: (self.render_measure(), self.render_candidates(), self.render_form_tabs()))
        self.heading_input = QLineEdit()
        self.heading_input.setToolTip(tr("北から時計回り、後端→前端"))
        self.heading_input.textEdited.connect(lambda _t: (self.render_candidates(), self.render_form_tabs()))
        self.width_input = QLineEdit()
        self.width_input.setToolTip(tr("側面から側面まで（向きに直角）"))
        self.width_input.textEdited.connect(lambda _t: (self.render_measure(), self.render_size_candidates(), self.render_form_tabs()))
        self.length_label = QLabel(tr("長さ（m）"))
        self.heading_label = QLabel(tr("向き（°）"))
        self.width_label = QLabel(tr("幅（m）"))
        fd.addRow(self.length_label, self.length_input)
        fd.addRow(self.width_label, self.width_input)
        fd.addRow(self.heading_label, self.heading_input)
        # The length and width against the class's 全長・全幅 (_render_measure).
        self.size_note = plain_label(QLabel())
        self.size_note.setWordWrap(True)
        fd.addRow(self.size_note)
        # 「地図で測る」 (tsudo 2026-12-02): a thing carried over (or a record) measured on the map, the form staying open.
        self.measure_button = QToolButton()
        self.measure_button.setText(tr("地図で測る"))
        self.measure_button.setToolTip(tr("地図で後端 → 前端 → 側面をクリックして、長さ・幅・向きを入力（M）\n"
                                          "点数はドックの点数（1 点のときは 3 点）。▼ で点数を選択\n記録の位置は測った中心に移動"))
        self.measure_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.measure_button.clicked.connect(lambda _on=False: self.dock.map_input_part.measure_form())
        measure_menu = QMenu(self.measure_button)
        for n, label in ((2, tr("2 点（長さ・向き）")), (3, tr("3 点（＋片側面）")), (4, tr("4 点（＋両側面）"))):
            measure_menu.addAction(label, lambda n=n: self.dock.map_input_part.measure_form(n))
        self.measure_button.setMenu(measure_menu)
        self.measure_hint = plain_label(QLabel(tr("2〜4 点の記録では地図から自動で入力。手入力も可能")))
        self.measure_hint.setWordWrap(True)
        theme.tint(self.measure_hint, "color: #6b7280;")
        measure_line = QHBoxLayout()
        measure_line.setContentsMargins(0, 0, 0, 0)
        measure_line.addWidget(self.measure_button)
        measure_line.addWidget(self.measure_hint, 1)
        fd.addRow(measure_line)

    def _build_note(self, f: QFormLayout) -> None:
        """備考 and its help."""
        dock = self.dock
        tr = self.tr
        self.note_input = QLineEdit()
        self.note_tidy = NoteTidy(self.note_input, dock.context.text_assist, dock.context.glossary, self.kind_input.text,
                                  lambda: (path_of(self.kind_input.text()) or [""])[0], dock)
        # 項目の提案 (`textAssist.tasks.noteFields`): the fields read from the 備考, for those still empty (tsudo 2026-11-19).
        self.note_fields = NoteFields(self.note_input, dock.context.text_assist, dock.table_part, dock)
        f.addRow(tr("備考"), self.note_tidy.row(self.note_fields.button))
        # The classification's individuals and their other names are offered too (never pointed out as other spellings).
        self.note_assist = NoteAssist(self.note_input, dock.context.glossary, lambda: (path_of(self.kind_input.text()) or [""])[0], dock,
                                      dock.note_words)
        f.addRow(self.note_assist.notice)
        f.addRow(self.note_tidy.panel)
        f.addRow(self.note_fields.panel)

    def _build_levels(self, fd: QFormLayout) -> None:
        """機密区分, 情報の種類 and 出どころ."""
        tr = self.tr
        # 機密区分 (tsudo 2026-12-23「観測記録にも」, 2026-12-24「詳細の方に」): its image's, to be raised (ui/obs_dock/form.py _fill_level).
        self.level_label = QLabel(tr("機密区分"))
        self.level_fields = LevelFields(self.dock, tr("画像の区分を自動で設定。画像と表の区分より下は選択不可"))
        self.level_select = self.level_fields.select
        self.level_select.setObjectName("obsLevel")
        self.level_fields.changed.connect(self.render_form_tabs)
        fd.addRow(self.level_label, self.level_select)
        # Its kinds of information (tsudo 2026-12-24「レベルと、営業情報・技術情報・特許の組み合わせ」).
        self.category_label = QLabel(tr("情報の種類"))
        fd.addRow(self.category_label, self.level_fields.checks)
        for w in (self.level_label, self.level_select, self.category_label, self.level_fields.checks):
            w.hide()
        # 出どころ (2026-11-27): the AI result a record was made from (SOURCE, AI_LAYER…), shown, never typed.
        self.origin_label = QLabel(tr("出どころ"))
        self.origin_text = plain_label(QLabel())
        self.origin_text.setWordWrap(True)
        self.origin_text.setToolTip(tr("この記録の作成に使用した AI の結果（記録を編集しても変わらない）"))
        fd.addRow(self.origin_label, self.origin_text)

    def _build_buttons(self, form_box: QVBoxLayout) -> None:
        """What cannot be read, and 「記録」「消失」「不可」…."""
        tr = self.tr
        # What cannot be read (a number, a part's value): said under the tabs, whichever is open.
        self.measure_note = plain_label(QLabel())
        self.measure_note.setWordWrap(True)
        theme.tint(self.measure_note, "color: #b91c1c;")
        self.measure_note.hide()
        form_box.addWidget(self.measure_note)
        actions = QHBoxLayout()
        self.submit_button = button(tr("記録（Enter）"), "", lambda: self.submit(True))
        self.absent_button = button(tr("消失"), tr("この画像での消失（見当たらず）を記録"), lambda: self.submit(False))
        # 「不可」 (tsudo 2026-11-19): could not be seen in this image (a cloud, a shadow…); ▼ picks why.
        self.unseen_button = QToolButton()
        self.unseen_button.setText(tr("不可"))
        self.unseen_button.setToolTip(tr("雲や影で、この画像では判読不可のこと（不可）を記録。消失にはしない\n▼ で理由を選択"))
        self.unseen_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.unseen_menu = QMenu(self.unseen_button)
        self.unseen_button.setMenu(self.unseen_menu)
        self.unseen_button.clicked.connect(lambda _on=False: self.submit(False, unseen=self._unseen_reason()))
        # The much used (ui/emphasis.py): 「記録」 every time, 「消失」「不可」 often; 「削除」 plain.
        emphasize(self.submit_button)
        emphasize(self.absent_button, LIGHT)
        emphasize(self.unseen_button, LIGHT)
        # Less often (a record changed): 「その他 ▾」.
        self.form_more_button = MenuToolButton()
        self.form_more_button.setText(tr("その他"))
        self.form_more_button.setToolTip(tr("この記録の削除・対象物ごと削除・通報・実例に追加"))
        self.form_more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.form_more_menu = QMenu(self.form_more_button)
        self.form_more_menu.setToolTipsVisible(True)
        self.form_more_button.setMenu(self.form_more_menu)
        self.delete_button = self.form_more_menu.addAction(tr("この記録を削除"))
        self.delete_button.setToolTip(tr("この記録を削除（「管理 ▸ 削除済みも表示」で復元可能）"))
        self.delete_button.triggered.connect(lambda _on=False: self._delete_pending())
        # 対象物ごと削除 (tsudo 2026-12-16): a thing recorded by mistake, with its records on the other images (not 消失).
        self.remove_thing_button = self.form_more_menu.addAction(tr("対象物ごと削除…"))
        self.remove_thing_button.setToolTip(tr(THING_REMOVAL_TIP))
        self.remove_thing_button.triggered.connect(lambda _on=False: self.dock.thing_removal_part.remove_form_thing())
        self.alert_button = self.form_more_menu.addAction(tr("この記録を通報文に追加"))
        self.alert_button.setToolTip(tr("この記録を通報文に追加（通報の条件に合わなくても）"))
        self.alert_button.triggered.connect(
            lambda _on=False: self.dock.outputs_part.add_to_alerts([self.pending[2]]) if self.pending and self.pending[2] else None)
        self.example_button = self.form_more_menu.addAction(tr("実例としてナレッジに追加…"))
        self.example_button.setToolTip(tr("この記録の画像を切り抜いて、見分け方などの記事の「実例」に追加"))
        self.example_button.triggered.connect(lambda _on=False: self.dock.knowledge_part.add_example(self.pending[2]) if self.pending and self.pending[2] else None)
        for w in (self.submit_button, self.absent_button, self.unseen_button, button(tr("取消（Esc）"), "", self.close_form),
                  self.form_more_button):
            actions.addWidget(w)
        actions.setStretchFactor(self.submit_button, 1)
        form_box.addLayout(actions)

    def watch(self, b: QVBoxLayout) -> None:
        """The layout the form opens in, whose room keeps the form where it opened (_hold_form), once all of it is there."""
        self.work_layout = b
        self.form.installEventFilter(self)

    def open_form(self, lon: float, lat: float, editing: Optional[Observation] = None, source: Optional[Observation] = None,
                  measured: Optional[tuple] = None, found: Optional[Any] = None) -> None:
        """
        Opens the form for a new record at a place, a record to change, or a thing carried over. `found`: the AI result
        there (core/ai_results.ImportEntry): what it says filled in, its AI columns kept with the record (ui/obs_dock/ai.py).
        """
        dock = self.dock
        one_thing_part = dock.one_thing_part
        if dock.book is None or dock.look_only_part.refused():
            return
        if dock.map_input_part.measuring:
            dock.modes_part.clear_points()
        self.form_measure = None
        self.pending = (lon, lat, editing, source)
        self.picked = None
        dock.ai_part.form_found = found
        # Kept every few seconds while open (QGIS closed half way: ui/obs_dock/ownership.py).
        dock.ownership_part.start_backup()
        #: The image the form is about (its record goes there, asked about when the image changes: _keep_typing).
        self.form_image = dock.book.current
        self.draft_id = ""
        known = editing or source
        self._fill_measures(measured, found, known)
        # 長さ・幅・向き are always on 「詳細」 (typed there by hand, or put there by 2–4 points on the map).
        self.measure_note.clear()
        self.measure_note.hide()
        self._class_asked = False
        # A new record: empty, or (「管理 ▸ 設定」, tsudo 2026-12-02: opt-in) the last record's kind, activity and 確度; its
        # 確度 as the settings file says when it does.
        carry = obs_prefs.carry_last_values()
        last = dock.book.last if carry else FormValues()
        note = known.note if known else ""
        # No class put in by itself (分類の必須化, 2026-12-24): the last one only when it is still a class.
        kind, activity = (known.kind, known.activity) if known else (self._a_class(last.kind), last.activity)
        if found is not None and known is None:
            last, note = FormValues(object=found.object, confidence=found.confidence), found.note
            kind, activity = self._a_class(found.kind), found.activity
        elif found is not None:
            # As 継続 in the list makes it (book.add_many): the thing's class unless the AI says it, or one below it.
            said = self._a_class(found.kind)
            kind = said if said and (within(said, path_of(kind)) or dock.book.kind_problem(kind)) else kind
            activity, note = found.activity or activity, found.note or note
        self.object_input.setText(known.object_name if known else last.object)
        self.kind_input.setText(kind)
        self.note_name(known.kind if known else kind)
        one_thing_part.kind_brought, one_thing_part.apart_name = kind, ""
        # 候補の種別: the record's (or the thing carried over's) while not settled (ui/obs_dock/kind_candidates.py).
        dock.kind_candidates_part.open_kind_candidates(editing, source)
        self.activity_input.setText(activity)
        if not known:
            self._fit_activity()
        # 備考: a record's own; a thing carried over, its last record's (tsudo 2026-12-17: 「継続のとき、備考とか活動とか
        # そのへんも引き継いて欲しい」), to keep, change or clear (消失・不可: not kept unless changed, book.record_from).
        self.note_input.setText(note)
        # The AI result the record came from (a record changed keeps it; a thing carried over by hand is the person's), or
        # the one the form is opened with.
        origin = origin_text(editing.ai if editing is not None else found.ai if found is not None else None)
        self.origin_text.setText(origin)
        for w in (self.origin_label, self.origin_text):
            w.setVisible(bool(origin))
        if known is None and found is None:
            # A new record: 確度の初期値 of the settings file, else the last record's (ui/obs_dock/first_confidence.py).
            dock.first_confidence_part.put_first_confidence(last.confidence)
        else:
            self.fill_confidence((known.confidence or "") if known else last.confidence)
        self._fill_level(editing)
        # 可動部: a record's own; a thing carried over from here (継続 in the form), its last values to look at.
        dock.movable_part.open_parts(editing, source)
        # 数量: a group's (継続 too, from the record carried over); a new record is of one thing until typed.
        many = quantity_of(known) if known else 1
        self.quantity_input.setText(str(many) if many >= 2 else "")
        for w in (self.quantity_label, self.quantity_row):
            w.setVisible(dock.book.keeps_quantity())
        dock.building_part.building_opened(lon, lat, editing, source)
        dock.organization_part.render_record_org()
        self.delete_button.setVisible(editing is not None)
        self._render_form_buttons(editing, known)
        # 「不可」: a thing known (carried over, or a record changed) that this image does not show.
        self.unseen_button.setVisible(known is not None and dock.book.keeps_unseen())
        self.unseen_menu.clear()
        for reason in dock.book.vocabulary.unseen_reasons:
            self.unseen_menu.addAction(reason, lambda r=reason: self.submit(False, unseen=r))
        self.submit_button.setText(self.tr("更新（Enter）") if editing else self.tr("継続（Enter）") if source else self.tr("記録（Enter）"))
        self.render_title()
        # Always 「基本」 first: what a record needs; the other tabs say by their names what is in them.
        self.form_tabs.setCurrentIndex(0)
        self.render_form_tabs()
        self.form.show()
        typed = self.object_input.text().strip()
        self.render_member_hint(typed, one_thing_part.member_typed(typed))
        one_thing_part.render_thing_hint()
        self._render_chips()
        dock.knowledge_part.form_opened()
        self.render_kind_path()
        self.render_candidates()
        dock.overlay_part.draw()
        # A new thing gets its name typed; a known one is saved with Enter (or 1–9 picks its activity first).
        dock.many.render()
        # Brought into view once filled and laid out (its rows are shown by Qt after this), and kept where it is then.
        dock.reveal(self.form)
        dock.raise_()
        (self.submit_button if known else self.object_input).setFocus()
        self.filled = self.form_values()
        self.object_said = self.object_input.text().strip()
        if editing is not None:
            dock.refresh(force=True)

    def render_title(self) -> None:
        """
        The form's heading: the thing as it is said by itself, 「分類名(名前)」, as the form says it now (tsudo 2026-12-28:
        「モノを選び直しても、オブジェクトタイトルは変わらない」).
        """
        book, known = self.dock.book, (self.pending[2] or self.pending[3]) if self.pending is not None else None
        if book is None or self.pending is None:
            return
        if known is None:
            self.form.setTitle(self.tr("新規の記録"))
            return
        kind = book.settled_kind(self.kind_input.text().strip())
        title = book.class_names.title(known.kind if book.kind_problem(kind) else kind, self.object_input.text().strip() or known.object_name)
        self.form.setTitle(f"{title}（{unseen_label(known.unseen)}）" if self.pending[2] is not None and known.unseen else title)

    def note_name(self, kind: str) -> None:
        """「対象物」 as it is now given with a class `kind` (follow_class)."""
        name = self.object_input.text().strip()
        self.name_given = (name, kind, name)

    def follow_class(self) -> None:
        """The class chosen again: 「対象物」's name given after the class (none was typed) is after the new one; its own stays."""
        book, text, kind = self.dock.book, self.object_input.text().strip(), self.kind_input.text().strip()
        name, was, shown = self.name_given
        if book is None or not text or book.kind_problem(kind):
            return
        if text != shown:
            # (typed, or a thing chosen, since)
            name, was = text, kind
        now = book.thing_name(name, was, kind)
        self.name_given = (name, was, now)
        if now != text:
            if self.picked is not None and self.picked.name == text:
                self.picked = replace(self.picked, name=now)  # (the 同一候補 chosen still)
            self.object_said = now
            self.object_input.setText(now)

    def _render_form_buttons(self, editing: Optional[Observation], known: Optional[Observation]) -> None:
        """The buttons of a thing known: 対象物ごと削除・通報・「消失」or「不在」."""
        dock = self.dock
        # 対象物ごと削除: a thing known (a record changed, a white mark of the images before).
        self.remove_thing_button.setVisible(known is not None and bool(known.object_id))
        self.alert_button.setVisible(editing is not None and dock.context.config.alert_reports is not None)
        self.example_button.setVisible(dock.knowledge_part.can_add_example(editing))
        self.form_more_button.setVisible(any(a.isVisible() for a in (self.delete_button, self.remove_thing_button, self.alert_button, self.example_button)))
        self.absent_button.setVisible(known is not None)
        if known is not None:
            # 「消失」 when the record of it just before says it was there (it went), else 「不在」 (a white mark of an image
            # after: not come yet; a record after its 消失: still away). tsudo 2026-12-18, cards 「場面で言い分ける」「画面と出力で不在に」.
            image = dock.book.current
            at = time_key(editing) if editing is not None else image.time if image is not None and image.time is not None else now_ms()
            word = dock.book.absent_word(known.object_id, at, editing.id if editing is not None else "")
            self.absent_button.setText(self.tr(word))
            self.absent_button.setToolTip(self.tr("この画像での不在（いない）を記録。消失は、見えたあとの最初の 1 回のみ") if word == AWAY
                                          else self.tr("この画像での消失（見当たらず）を記録"))

    def _fill_measures(self, measured: Optional[tuple], found: Optional[Any], known: Optional[Observation]) -> None:
        """長さ・幅・向き: measured on the map, else what is known of it; what the AI measured first."""
        length = measured[0] if measured else (known.length if known else None)
        heading = measured[1] if measured else (known.heading if known else None)
        width = (measured[2] if len(measured) > 2 else None) if measured else (known.width if known else None)
        if found is not None:
            # What the AI measured, else the thing's as it was.
            length = length if found.length is None else found.length
            heading = heading if found.heading is None else found.heading
            width = width if found.width is None else found.width
        self.length_input.setText("" if length is None else f"{length:.1f}")
        self.heading_input.setText("" if heading is None else f"{heading:.1f}")
        self.width_input.setText("" if width is None else f"{width:.1f}")

    def _detail_count(self) -> int:
        """
        How many of 「詳細」's fields say something (数量, 長さ, 幅, 向き, 建物; 機密区分 raised above what is put by itself, its
        list's first; 組織 is the ledger's, not the form's).
        """
        n = sum(1 for e in (self.length_input, self.width_input, self.heading_input) if e.text().strip())
        if self.quantity_input.isVisibleTo(self.detail_page) and self.quantity_input.text().strip():
            n += 1
        if self.dock.building_part.building_row.isVisibleTo(self.detail_page) and self.dock.building_part.building_now():
            n += 1
        if self.level_select.isVisibleTo(self.detail_page) and self.level_fields.raised():
            n += 1
        return n

    def render_form_tabs(self) -> None:
        """The form's tab names with how much is in them (「詳細 2」「可動部 1」), 「可動部」 there while the class has parts."""
        tabs = self.form_tabs
        n = self._detail_count()
        tabs.setTabText(tabs.indexOf(self.detail_page), self.tr("詳細 {n}").format(n=n) if n else self.tr("詳細"))
        parts = self.dock.movable_part.parts_editor.said()
        at = tabs.indexOf(self.parts_page)
        if parts:
            k = len(self.dock.movable_part.parts_editor.values())
            tabs.setTabText(at, self.tr("可動部 {n}").format(n=k) if k else self.tr("可動部"))
        elif tabs.currentIndex() == at:
            tabs.setCurrentIndex(0)
        tabs.setTabVisible(at, parts)

    def _show_form_tab(self, widget: QWidget) -> None:
        """The form's tab holding `widget` brought to the front (a field that cannot be read)."""
        for page in (self.basic_page, self.detail_page, self.parts_page):
            if page is widget or page.isAncestorOf(widget):
                self.form_tabs.setCurrentWidget(page)
                return

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 (Qt's name)
        # The parts editor shown or hidden (its class has parts, or none): its tab with it.
        if watched is getattr(self.dock.movable_part, "parts_editor", None) and event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent):
            self.render_form_tabs()
        # The form grown (a level chosen, candidates…): the room the next one is opened with.
        if watched is getattr(self, "form", None) and event.type() == QEvent.Type.Resize and self._form_held:
            self._note_form_height()
        return super().eventFilter(watched, event)

    def _note_form_height(self) -> int:
        """The tallest the form has been at the dock's width (another width: from now; not the form's own width,
        which the dock's scroll bar coming and going changes)."""
        width, tallest = self._form_tallest
        if width != self.dock.width():
            tallest = 0
        self._form_tallest = (self.dock.width(), max(tallest, self.form.height()))
        return self._form_tallest[1]

    def form_shown(self) -> None:
        """The form just opened, laid out: kept where it is (_hold_form) and scrolled into view."""
        try:
            if self.pending is None or not self.form.isVisible():
                return
            self._hold_form()
            self.dock.scroll_to(self.form)
        except RuntimeError:  # the dock closed meanwhile
            pass

    def _hold_form(self) -> None:
        """
        The form kept where it opens while it is open (tsudo 2026-12-02:
        「分類の選択肢の数によって、同じモノでも選択ボタンの位置が変わるのが非常に
        ストレス」). The list above it fills the room the dock has, so the form
        sat at the dock's bottom: a row coming (a level chosen, its choices on
        two lines, candidates) pushed all of the form up, by how many choices
        there were. Now the list keeps the height it has when the form opens,
        and what the form gains or loses goes under it. The list leaves room
        for the tallest form seen at this width, so a record's form opens
        where the last one did (and fits once grown) unless the dock changed.
        """
        self._release_form()
        if not self.form.isVisible() or not self.dock.isVisible():
            return
        settle_layouts()
        now = self.form.height()
        tallest = self._note_form_height()
        table = self.dock.table_part.table
        # The list as it is now, less what the tallest form needs more; not below its usual size (a dock too short
        # for the list and the form scrolls anyway: the list smaller would only move the form).
        natural = table.height()
        room = min(natural, max(table.sizeHint().height(), natural - (tallest - now)))
        table.setFixedHeight(room)
        b = self.work_layout
        b.setStretchFactor(table, 0)
        b.setStretch(b.count() - 1, 1)
        self._form_held = True

    def _release_form(self) -> None:
        """The list filling the room again (the form closed)."""
        if not self._form_held:
            return
        self._form_held = False
        table = self.dock.table_part.table
        table.setMinimumHeight(0)
        table.setMaximumHeight(16777215)  # QWIDGETSIZE_MAX
        b = self.work_layout
        b.setStretch(b.count() - 1, 0)
        b.setStretchFactor(table, 1)

    def close_form(self) -> None:
        dock = self.dock
        if self.pending is None and not self.form.isVisible():
            return
        if dock.map_input_part.measuring:
            dock.modes_part.clear_points()
        self.form_measure = None
        self.pending = None
        self.picked = None
        dock.ai_part.form_found = None
        self.form_image = None
        dock.ownership_part.stop_backup()
        self._hide_form()
        self._release_form()
        dock.knowledge_part.form_closed()
        dock.many.render()
        self.offered = []
        self._clear(self.candidates_layout)
        self.candidates_box.hide()
        self._clear(self.size_layout)
        self.size_offered = []
        self.size_box.hide()
        dock.overlay_part.draw()

    def _hide_form(self) -> None:
        """
        The form hidden, the keys it had given to the map (Space pans, Esc and Enter come back here: obs_tool.py). Qt
        would hand them to whatever comes next in the window: the 画像補正 dock, 「補正」 on the toolbar (Space: off).
        """
        dock = self.dock
        window = dock.window()
        # (The window's, not QApplication's: also while another window is in front.)
        focused = window.focusWidget()
        had = focused is not None and self.form.isAncestorOf(focused)
        self.form.hide()
        if had and dock.canvas.window() is window:
            # (A floating dock is a window of its own: the keys stay in it.)
            dock.canvas.setFocus()

    def form_values(self) -> FormValues:
        dock = self.dock
        return FormValues(object=self.object_input.text(), kind=self.kind_input.text(), activity=self.activity_input.text(),
                          note=self.note_input.text(), confidence=self.confidence_select.currentData() or "",
                          length=self.length_input.text(), heading=self.heading_input.text(), width=self.width_input.text(),
                          quantity=self.quantity_input.text() if self.quantity_input.isVisibleTo(self.detail_page) else "",
                          building=dock.building_part.building_value(), parts=dock.movable_part.parts_text(),
                          candidates=dock.kind_candidates_part.candidates_said(),
                          level=self.level_value(), apart=dock.one_thing_part.apart_said())

    def _unseen_reason(self) -> str:
        """Why the thing in the form could not be seen: the 不可範囲's reason where it is, else the first offered."""
        dock = self.dock
        if dock.book is None or self.pending is None:
            return UNSEEN
        lon, lat = self.pending[0], self.pending[1]
        reasons = dock.book.vocabulary.unseen_reasons
        return dock.book.unseen_reason_at(lon, lat) or (reasons[0] if reasons else UNSEEN)

    def submit(self, present: bool = True, unseen: str = "", image=None) -> None:
        """
        Records what the form says (a new record, a change, or a thing carried
        over; `unseen`: 「不可」, why) on the image it was opened on (`image`:
        that one, the image recorded on now otherwise), whatever image is
        recorded on when a shared store gets to it.
        """
        dock = self.dock
        ai_part = dock.ai_part
        if dock.book is None or self.pending is None:
            return
        current, opened_on = dock.book.current, self.form_image
        target = image if image is not None else (
            current if opened_on is None or (current is not None and current.id == opened_on.id) else opened_on)
        lon, lat, editing, source = self.pending
        if editing is None and source is None:
            source = self.picked_source()
        if not self._numbers_readable():
            return
        if not dock.movable_part.parts_readable():
            self._show_form_tab(dock.movable_part.parts_editor)
            return
        if not self._class_chosen(editing):
            return
        # Saved on one's own 担当 of the image (taken now; one's 担当 on another image closed first: the form waits).
        if image is None and not dock.ownership_part.owns(target, lambda: self.submit(present, unseen, target) if self.pending is not None else None,
                                                          records=[editing] if editing is not None else ()):
            return
        values = self.form_values()
        # One thing stays one: asked what the record would do to it (ui/obs_dock/one_thing.py), the form open meanwhile.
        if image is None and not dock.one_thing_part.whole_thing_first(values, editing, source, lambda: self.submit(present, unseen)):
            return
        settled = dock.one_thing_part.one_thing(target, values, editing, source)
        if settled is None:
            return
        values, editing, source = settled
        draft = self.draft_id
        found = ai_part.found_now(lon, lat, source) if editing is None and present and not unseen else None
        # Offered first by the next new record, in later sessions too.
        dock.book.remember(values.kind, values.activity if present else None, values.confidence)
        self.close_form()
        # 「記録したらクリック記録を停止」 (管理 ▸ 設定, opt-in): the map's own tool back, to move the map at once
        # (not in 連続・並べる, made for many in a row; nor when saved on the way to something else, `image`: 保存 asked).
        if image is None and dock.active and not dock.many.mode and obs_prefs.stop_after_record():
            dock.modes_part.set_active(False)

        opened_with = found
        go_on = ai_part.judged([found.tag]) if found is not None else None  # 「次の要確認へ」 goes on by itself (ui/obs_dock/ai.py)

        def kept(record) -> None:
            dock.many.use_record(record)
            if go_on is not None:
                go_on()

        def lost(message: str) -> None:
            # Not saved (the network, the token, a conflict): the form comes back as it was typed.
            self.restore_form(lon, lat, editing, source, values, image=target)
            ai_part.form_found = opened_with if self.pending is not None else None
            dock.refresh(force=True)
            dock.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(self.tr(
                "記録の保存に失敗。送信待ちに保管: {m}").format(m=message)))

        if dock.holds() and not dock.book.touches_rest(values, editing, source):
            # A shared store: listed and drawn now (送信中), sent behind the screen (a slow server, tsudo 2026-11-28);
            # a typed name of an individual not read here is looked for as it is sent. One that changes the thing's other
            # records too (its name, its 大分類): in a task, all of them read first.
            held = dock.hold(lambda b: b.hold_submit(lon, lat, values, present, editing, source, draft=draft or None, unseen=unseen,
                                                     image=target, found=found))
            if held is not None:
                kept(held.record)
            return
        dock.do(self.tr("記録"), lambda b: b.submit(lon, lat, values, present, editing, source, draft=draft or None, unseen=unseen,
                                                  image=target, found=found),
                lambda saved: lost(dock.status.text()) if saved is None else kept(saved), watch=True, failed=lost)

    def _a_class(self, kind: str) -> str:
        """A kind to put in the form by itself ('' when the classification does not have it: chosen by the person)."""
        return "" if self.dock.book.kind_problem(kind) else kind

    def _class_chosen(self, editing: Optional[Observation]) -> bool:
        """
        The form says a class of the classification (tsudo 2026-12-24: 「分類の選択は必須に」), a 大分類 alone too; one
        typed short is written out (護衛艦 → 船舶 > 護衛艦). Otherwise the form stays open and says so.
        """
        dock = self.dock
        kind = dock.book.said_kind(self.form_values(), editing)
        problem = dock.book.kind_problem(kind)
        if not problem:
            if not dock.kind_candidates_part.form_cands and kind != self.kind_input.text().strip():
                self.kind_input.setText(kind)
            return True
        self.ask_class(problem)
        return False

    def ask_class(self, problem: str) -> None:
        """The form open, asking for a class: said in red until one is chosen (_kind_changed), 「種別」 with the focus."""
        self.measure_note.setText(problem)
        self.measure_note.setVisible(True)
        self._class_asked = True
        self._show_form_tab(self.kind_input)
        self.kind_input.setFocus()
        self.kind_input.selectAll()
        self.settle_held()

    def _numbers_readable(self) -> bool:
        """
        The typed length, width, heading and 数量 can be read (full-width
        digits and a unit such as 120 m, 30° or 30 台 can; a 数量 is a whole
        number of 1 or more): otherwise the form stays open and says which,
        rather than saving the record without it (or, editing, dropping the
        value it had).
        """
        if self.quantity_input.isVisibleTo(self.detail_page):
            try:
                read_quantity(self.quantity_input.text())
            except ValueError:
                self.measure_note.setText(self.tr("数量は 1 以上の整数で入力（「{text}」は読み込み不可）").format(text=self.quantity_input.text().strip()))
                self.measure_note.setVisible(True)
                self._show_form_tab(self.quantity_input)
                self.quantity_input.setFocus()
                self.quantity_input.selectAll()
                return False
        for edit, label in ((self.length_input, self.length_label), (self.width_input, self.width_label), (self.heading_input, self.heading_label)):
            try:
                read_number(edit.text())
            except ValueError:
                self.measure_note.setText(self.tr("{label}は数字で入力（「{text}」は読み込み不可）").format(label=label.text(), text=edit.text().strip()))
                self.measure_note.setVisible(True)
                self._show_form_tab(edit)
                edit.setFocus()
                edit.selectAll()
                return False
        return True

    def restore_form(self, lon: float, lat: float, editing: Optional[Observation], source: Optional[Observation], values: FormValues,
                     image=None) -> None:
        """
        The form opened again with what was typed (a save that did not go
        through), unless another one is open: about `image` (the one it was
        recorded on, whatever image is recorded on now), when given.
        """
        dock = self.dock
        if dock.book is None or self.pending is not None:
            return
        self.open_form(lon, lat, editing=editing, source=source)
        if image is not None:
            self.form_image = image
        self.draft_id = dock.book.last_draft_id
        self.object_input.setText(values.object)
        self.object_said = values.object.strip()
        dock.one_thing_part.apart_name = values.object.strip() if values.apart else ""
        self.kind_input.setText(values.kind)
        self.note_name(values.kind)
        dock.kind_candidates_part.restore_kind_candidates(values.candidates)
        self.activity_input.setText(values.activity)
        self.note_input.setText(values.note)
        self.fill_confidence(values.confidence)
        self.level_fields.choose(values.level)
        self.quantity_input.setText(values.quantity)
        dock.building_part.restore_building(values.building)
        dock.movable_part.restore_parts(values.parts)
        dock.one_thing_part.render_thing_hint()
        for edit, text in ((self.length_input, values.length), (self.heading_input, values.heading), (self.width_input, values.width)):
            edit.setText(text)
            if text:
                edit.setVisible(True)
        self._render_chips()
        self.render_kind_path()
        kept = dock.book.draft(self.draft_id) if self.draft_id else None
        if kept is not None and kept.values == asdict(values):
            # Kept in 「保存できなかった観測記録」 as typed: closed unchanged, nothing asked (tsudo 2026-11-28).
            self.filled = self.form_values()

    def _delete_pending(self) -> None:
        if self.pending is None or self.pending[2] is None:
            return
        record = self.pending[2]
        self.close_form()
        self.dock.records_part.remove([record])

    @staticmethod
    def _clear(layout: FlowLayout) -> None:
        layout.clear()

    def _chip_button(self, text: str, tip: str, run: Callable, pressed: bool = False, hue: Optional[Hue] = None) -> QToolButton:
        return chip_button(text, tip, lambda: (run(), self.settle_held()), pressed, hue)

    def settle_held(self) -> None:
        """After a click in the held form (_hold_form), its new rows laid out before the screen is drawn: the dock
        grows under the form at once, never squeezing it upwards for a moment."""
        if self._form_held:
            settle_layouts()

    def _fit_activity(self) -> None:
        """The activity left out when the kind's class has its own activities and they do not include it."""
        dock = self.dock
        if dock.book is None:
            return
        kind, value = self.kind_input.text(), self.activity_input.text().strip()
        _offered, at = dock.book.activities_for(kind)
        if at and value and value not in dock.book.activity_words(kind):
            self.activity_input.clear()

    def _render_chips(self) -> None:
        dock = self.dock
        rows = []
        if dock.book is not None:
            kind = self.kind_input.text()
            _offered, at = dock.book.activities_for(kind)
            rows = dock.book.activity_rows(kind)
            self.activities_model.setStringList([w for r in rows for w in r.words])
            self.activity_input.setPlaceholderText(self.tr("{c}の活動").format(c=at[-1]) if at else "")
            self.chips_box.setToolTip(plain_tip(self.tr("分類「{c}」の活動（分類の編集で変更）").format(c=kind_of(at))) if at else self.tr("既定の活動"))
        # The first ones have a key (1–9) and show it; the ones after are only pressed (tsudo 2026-12-25).
        self.chips_box.render(rows, self.activity_input.text())
        self._line_up_sections()

    def _line_up_sections(self) -> None:
        """The kind's and the activity's fields start where the buttons under them do."""
        spacing = self.kind_levels.grid.horizontalSpacing()
        self.kind_section.line_up(self.kind_levels.captions_width(), spacing)
        self.activity_section.line_up(self.chips_box.captions_width(), spacing)

    def put_activity(self, word: str) -> None:
        self.activity_input.setText(word)
        self._render_chips()

    def activity_words(self) -> list[str]:
        """The activities offered for the form's kind (its buttons)."""
        return self.dock.book.activity_words(self.kind_input.text()) if self.dock.book is not None else []

    def pick_activity(self, word: str) -> None:
        """An activity chosen, as when its button is pressed."""
        self.put_activity(word)

    def chip(self, n: int) -> None:
        words = self.activity_words()
        if self.form.isVisible() and 0 < n <= min(len(words), ACTIVITY_KEYS):
            self.put_activity(words[n - 1])

    def kind_changed(self) -> None:
        """The kind typed or chosen; for a new record, also what the next new record starts with."""
        dock = self.dock
        if dock.book is not None and self.pending is not None and self.pending[2] is None and self.pending[3] is None:
            dock.book.remember(kind=self.kind_input.text())
        self.follow_class()
        self._fit_activity()
        self._render_chips()
        self.render_kind_path()
        self.render_candidates()
        dock.one_thing_part.render_thing_hint()

    def _class_answered(self) -> None:
        """The red line asking for a class gone once one is chosen."""
        if self._class_asked and self.dock.book is not None and not self.dock.book.kind_problem(self.kind_input.text()):
            self._class_asked = False
            self.measure_note.hide()

    def kind_level_rows(self) -> list[tuple[str, list[str], str]]:
        """The kind selector's rows: (the level's name, its choices, the chosen one or ""), narrowed by 「組織」."""
        dock = self.dock
        if dock.book is None:
            return []
        scope = dock.organization_part.org_scope()
        return kind_level_rows(dock.book.offered_taxonomy(), self.kind_input.text(), scope.keeps_class if scope is not None else None)

    def choose_kind(self, path: list[str]) -> None:
        kind_candidates_part = self.dock.kind_candidates_part
        if kind_candidates_part.form_cands and kind_of(path) == kind_candidates_part.cands_kind:
            # Back up to the candidates' class (its pressed button below it clicked): the levels show it, the candidates stay.
            kind_candidates_part.cands_view = kind_of(path)
        self.kind_input.setText(kind_of(path))
        self.kind_changed()
        self.settle_held()

    def render_kind_path(self) -> None:
        """The kind's levels, one row each from 大分類 down (ui/kind_levels.py: a click picks at that level, a click on the
        pressed one clears it); then the class's known individuals. With 「組織」 (above 大分類), the classes the
        organisation has, and its individuals anywhere below the kind (a click brings the individual's class)."""
        dock = self.dock
        kind_candidates_part = dock.kind_candidates_part
        self.member_more, self._member_chips = None, []
        dock.organization_part.render_record_org()  # 「組織」 follows the kind: the class's when the record has no other (分類, 2026-12-03)
        if dock.book is None:
            self.kind_levels.clear()
            self.kind_levels.show_head(False)
            self.kind_path_box.hide()
            return
        self._class_answered()
        taxa = dock.book.offered_taxonomy()
        # The levels of the kind, or while there are candidates of the class clicked last (kind_candidates.py).
        view = kind_candidates_part.kind_view()
        path = path_of(self.kind_input.text())
        scope = dock.organization_part.render_org_filter(taxa)
        self.kind_levels.render(taxa, view, only=scope.keeps_class if scope is not None else None)
        kind_path, path = path, path_of(view)
        label = name_label_of(taxa, path)
        if not path:
            # No 大分類 chosen (cleared after an individual, tsudo 2026-12-02: 「大分類を選択外すと、個体がすべて列挙される」):
            # no individuals, with 「組織」 too (they are offered from a class down).
            members = []
        elif scope is not None:
            members = scope.members_under(taxa, path)
        else:
            here = find(taxa, path)
            members = [(list(here.path), m) for m in here.members or []] if here is not None else []
        if members:
            chips = QWidget()
            flow = FlowLayout(chips)
            for at, m in members[:MEMBER_CHIPS_MAX]:
                b = self._chip_button(m, self._member_tip(taxa, path, at, m), lambda m=m, at=list(at): self._pick_member(m, at),
                                      hue=KIND_HUE)
                flow.addWidget(b)
                self._member_chips.append((m, b))
            rest = members[MEMBER_CHIPS_MAX:]
            if rest:
                # 「ほか n ▾」 (tsudo 2026-12-02: 「かなり量が多い個体があるとき、その他でまとめられると選べない」): every
                # individual of the row in a list narrowed by name or other name; its text never changes, so nothing moves.
                more = chip_button(self.tr("ほか {n} ▾").format(n=len(rest)), "", self.open_member_list)
                more.setObjectName("obsMemberMore")
                flow.addWidget(more)
                self.member_more = more
            self._member_rows = (taxa, path, label, members)
            self._mark_member()
            self.kind_levels.add_row(label or "個体", chips)
        kind_candidates_part.mark_kind_candidates(self._member_chips)
        kind_candidates_part.render_kind_candidates()
        self.kind_path_box.setVisible(self.kind_levels.rows > 0 or self.kind_levels.head_shown())
        self.chips_box.line_up(self.kind_levels.caption_room)
        self._line_up_sections()
        label = name_label_of(taxa, kind_path)
        self.object_label.setText(f"対象物（{label}）" if label else "対象物")
        path = kind_path
        self._render_specs(taxa, path)
        self.render_measure()
        dock.movable_part.render_parts()
        dock.knowledge_part.render_knowledge()

    def set_kind_buttons(self, on: bool) -> None:
        """「分類の選択肢が多いとき」 chosen: 「ボタン」 or 「リスト」 (kept for next time, per PC); the levels shown drawn again."""
        dock = self.dock
        obs_prefs.set_kind_buttons(on)
        (dock.manage_part.kind_buttons_radio if on else dock.manage_part.kind_list_radio).setChecked(True)
        # The form's height with the other way says nothing now (_hold_form).
        self._form_tallest = (0, 0)
        if self.pending is not None:
            self.render_kind_path()
            self.settle_held()
        dock.records_part.render_rekind()

    def _member_tip(self, taxa, path: list[str], at: list[str], m: str) -> str:
        """An individual's button's tooltip: its class when not the kind's, its other names and own specifications."""
        t = find(taxa, at)
        others = member_names(t, m, self.dock.book.known_fields())
        own = {k: v for k, v in (t.member(m).specs or {}).items() if k not in ("別名",)}
        tip = f"{m} として記録" + (f"（{kind_of(at)}）" if at != path else "") + (f"（別名: {'、'.join(others)}）" if others else "")
        if own:
            tip += "\n" + "・".join(f"{k} {v}" for k, v in list(own.items())[:6])
        return tip

    def _pick_member(self, name: str, at: Optional[list] = None) -> None:
        """An individual chosen (its button, or 「ほか n ▾」's list): its name in 「対象物」, its class as the kind; a candidate
        while picking them (Ctrl held, 「候補」 pressed)."""
        if self.dock.kind_candidates_part.member_candidate(name, at):
            return
        self.put_member(name)

    def put_member(self, name: str) -> None:
        """An individual's name in 「対象物」, its class as the kind."""
        self.object_input.setText(name)
        self.object_typed(chosen=True)

    def _mark_member(self) -> None:
        """The individual in 「対象物」 pressed in its row: its button, else 「ほか n ▾」 when it is one of the list's (only one
        pressed; a name typed too)."""
        typed = self.object_input.text().strip()
        try:
            for m, b in self._member_chips:
                b.setChecked(m == typed)
            more = self.member_more
            if more is None:
                return
            _taxa, _path, label, members = self._member_rows
            chosen = typed if typed in {m for _at, m in members[MEMBER_CHIPS_MAX:]} else ""
            more.setChecked(bool(chosen))
            more.setProperty("chosen", bool(chosen))
            tip = self.tr("{label}をすべて（{all} 件）一覧から選択。名前・別名で絞り込み可能").format(label=label or "個体", all=len(members))
            more.setToolTip(plain_tip(tip + (self.tr("\n選択中: {m}").format(m=chosen) if chosen else "")))
        except RuntimeError:
            # The row was let go (drawn again later in this click).
            pass

    def open_member_list(self) -> Optional[PickList]:
        """「ほか n ▾」: the row's individuals, all of them, in a list under it narrowed by what is typed (name, other names,
        class); a pick is as the individual's button. The list opened, else None."""
        more = self.member_more
        if more is None or self.dock.book is None:
            return None
        # Pressed only while one of the list is the chosen individual (a click does not change that).
        more.setChecked(bool(more.property("chosen")))
        taxa, path, label, members = self._member_rows
        items = []
        for at, m in members:
            t = find(taxa, at)
            others = member_names(t, m, self.dock.book.known_fields())
            items.append(PickItem(m + (f"（{'、'.join(others)}）" if others else ""), m, keys=[m, *others],
                                  note=at[-1] if at != path else "", tip=self._member_tip(taxa, path, at, m)))
        typed = self.object_input.text().strip()
        self.member_list = PickList(items, lambda m: (self._pick_member(m), self.settle_held()), more.window(),
                                    self.tr("{label}・別名で絞り込み").format(label=label or "名前"),
                                    typed if typed in {m for _at, m in members} else None)
        self.member_list.open_under(more)
        return self.member_list

    def typed_member(self, path: list[str]) -> Optional[str]:
        """The known individual of the class at `path` whose name (or other name) is in 「対象物」, else None."""
        hit = self.dock.book.find_member(self.object_input.text(), kind_of(path)) if self.dock.book and path else None
        return hit.name if hit is not None and kind_of(hit.path) == kind_of(path) else None

    def _specs_here(self, taxa, path: list[str]) -> dict:
        """The specifications shown: the known individual's own first (when 「対象物」 names one of the class), then the class's."""
        if not path:
            return {}
        member = self.typed_member(path)
        return member_specs_at(taxa, path, member) if member else specs_at(taxa, path)

    def _render_specs(self, taxa, path: list[str]) -> None:
        specs = self._specs_here(taxa, path) if path else {}
        member = self.typed_member(path) if path else None
        # The fields of the class (or the individual) in their order; a value of a field it does not use (この分類以下では
        # 使わない) is not shown, one of a field set nowhere is (last).
        used = {x.field.name: x.field for x in self.dock.book.fields_for(path, member)} if path else {}
        known = {f.name for f in self.dock.book.known_fields()}
        own = [k for k in specs if member and specs[k][1][-1:] == [member]]
        order = [*[k for k in used if k in own], *[k for k in own if k not in used and k not in known],
                 *[k for k in used if k not in own], *[k for k in specs if k not in used and k not in known and k not in own]]
        text = "・".join(f"{k} {spec_text(used.get(k), specs[k][0])}" for k in order if k in specs)
        self.specs_label.setText(text)
        self.specs_label.setVisible(bool(text))

    def render_measure(self) -> None:
        """The measured length and width against the class's 全長 and 全幅, when known."""
        import re

        path = path_of(self.kind_input.text())
        specs = self._specs_here(self.dock.book.taxonomy(), path) if self.dock.book and path else {}
        parts = []
        for edit, name in ((self.length_input, "全長"), (self.width_input, "全幅")):
            try:
                size = read_number(edit.text()) or 0
            except ValueError:
                size = 0
            spec = specs.get(name)
            try:
                full = float(re.sub(r"[^\d.]", "", spec[0])) if spec else 0
            except ValueError:
                full = 0
            if size > 0 and full > 0:
                parts.append(f"{name} {spec[0]} m（{spec[1][-1]}）の {js_round(size / full * 100)}%")
        self.size_note.setText("・".join(parts))
        self.size_note.setVisible(bool(parts))

    def object_typed(self, chosen: bool = False) -> None:
        """A known thing's name typed: its kind and latest activity come with it; a known individual's name (or one of its
        other names) brings its class, and an other name is offered its individual's own name (one click). Only a name
        changed does that (or one `chosen`: a candidate, an individual's button), not leaving 「対象物」 as it was."""
        dock = self.dock
        one_thing_part = dock.one_thing_part
        if dock.book is None or not self.form.isVisible():
            return
        name = self.object_input.text().strip()
        # 「いずも（DDH-183）」 chosen from the list: the individual's own name.
        picked = re.match(r"^(.+)（(.+)）$", name)
        if picked:
            hit = dock.book.find_member(picked.group(2))
            if hit is not None and hit.name == picked.group(1).strip():
                name = hit.name
                self.object_input.setText(name)
        hit = one_thing_part.member_typed(name)
        self.render_member_hint(name, hit)
        self._mark_member()
        dock.organization_part.render_record_org()
        one_thing_part.render_thing_hint()
        if name == self.object_said and not chosen:
            # Left (the focus out, Enter) as it was (tsudo 2026-12-02, 更新していないのに保存・破棄を聞かれる): the kind and
            # activity stay as the record has them or as chosen since, not those of the thing's latest record.
            return
        self.object_said = name
        flow = one_thing_part.flow_typed(name)
        if flow is None:
            if hit is not None and kind_of(hit.path) != self.kind_input.text().strip() and one_thing_part.may_bring(hit.path):
                self.kind_input.setText(kind_of(hit.path))
                one_thing_part.kind_brought = kind_of(hit.path)
                self.render_kind_path()
            else:
                path = path_of(self.kind_input.text())
                self._render_specs(dock.book.taxonomy(), path)
                self.render_measure()
                dock.movable_part.render_parts()  # an individual with a plan of its own named (or no more)
                dock.knowledge_part.render_knowledge()  # and with articles of its own
            self.render_candidates()
            return
        if not dock.book.kind_problem(flow.kind) or not self.kind_input.text().strip():
            # (a thing without a class, an older record's: the class chosen here stays)
            self.kind_input.setText(flow.kind)
            one_thing_part.kind_brought = flow.kind
            one_thing_part.render_thing_hint()
        self.render_kind_path()
        self._fit_activity()
        if not self.activity_input.text():
            self.activity_input.setText(flow.activity)
        self._render_chips()
        self.render_candidates()

    def render_member_hint(self, typed: str, hit) -> None:
        """Under 「対象物」: an other name (or another way of writing) of a known individual typed, with a button for its own name."""
        if hit is None or hit.name == typed or not self.dock.one_thing_part.may_bring(hit.path):
            # (one of another 大分類 than the class chosen: said by _render_thing_hint)
            self.member_hint.hide()
            return
        kind = self.dock.book.class_names.of(hit.path)
        if hit.alias:
            text = self.tr("「{t}」は「{n}」の別名（{k}）").format(t=typed, n=hit.name, k=kind)
        else:
            text = self.tr("「{t}」は既知の個体「{n}」（{k}）").format(t=typed, n=hit.name, k=kind)
        self.member_hint_label.setText(text)
        self.member_hint_button.setText(self.tr("{n} にする").format(n=hit.name))
        self.member_hint_button.setToolTip(plain_tip(self.tr("対象物の名前を既知の個体の名前「{n}」に（表記を統一）").format(n=hit.name)))
        self._hinted_member = hit.name
        self.member_hint.show()

    def use_member_name(self) -> None:
        """The hint's button: 「対象物」 set to the known individual's own name."""
        name = getattr(self, "_hinted_member", None)
        if name:
            self.object_input.setText(name)
            self.object_typed(chosen=True)

    def _number(self, edit: QLineEdit) -> Optional[float]:
        try:
            return read_number(edit.text())
        except ValueError:
            return None

    def render_candidates(self) -> None:
        """The things offered as the same one, under 「対象物」 in a new record's form (and what it may be, by its length)."""
        self._clear(self.candidates_layout)
        p = self.pending
        if self.dock.book is None or p is None or p[2] is not None or p[3] is not None:
            self.offered = []
            self.candidates_box.hide()
            self.render_size_candidates()
            return
        self.offered = self.dock.book.candidates(p[0], p[1], self.kind_input.text(), self._number(self.length_input),
                                                 self._number(self.heading_input))
        typed = self.object_input.text().strip()
        picked = self.picked_source()
        self.candidates_layout.addWidget(QLabel(self.tr("同一候補:")))
        for i, c in enumerate(self.offered):
            tip = f"{c.kind or '種別なし'}・{'・'.join(c.reasons)}・{time_display.text(c.source.image_time)} の記録（Alt+{i + 1}）"
            # The one chosen pressed (things of a class share its name: 車両), else those of the name typed.
            pressed = c.object_id == picked.object_id if picked is not None else typed == c.name
            self.candidates_layout.addWidget(self._chip_button(f"{i + 1} {c.name}", tip, lambda c=c: self.pick_candidate(c), pressed))
        self.candidates_box.setVisible(bool(self.offered))
        self.render_size_candidates()

    def pick_candidate(self, c: MatchCandidate) -> None:
        """
        A candidate chosen: the record is of that thing, saved as its 継続 (its
        kind, activity and note come with it). A thing told apart only by 継続 and
        同一候補 (車両: its name is its class's) too, not only an individual.
        """
        dock = self.dock
        self.picked = c
        self.object_input.setText(c.name)
        self.object_typed(chosen=True)
        if dock.book is not None and c.kind and getattr(dock.one_thing_part.flow_typed(c.name), "object_id", None) != c.object_id:
            self.kind_input.setText(c.kind)
            dock.one_thing_part.kind_brought = c.kind
            self.render_kind_path()
            self._fit_activity()
            if not self.activity_input.text():
                self.activity_input.setText(c.source.activity)
            self._render_chips()
            self.render_candidates()
        self.note_name(c.kind)
        # Its note as 継続's (nothing typed yet).
        if not self.note_input.text().strip():
            self.note_input.setText(c.source.note)
        self.submit_button.setFocus()

    def picked_source(self) -> Optional[Observation]:
        """The record of the 同一候補 chosen, while 「対象物」 still says its name (another name typed: not that thing)."""
        c = self.picked
        return c.source if c is not None and self.object_input.text().strip() == c.name else None

    def render_size_candidates(self) -> None:
        """
        長さからの候補 (tsudo 2026-12-02): under 「対象物」 in a new record's form
        with a length, the classes and known individuals whose 全長 is near it
        (at most 3, under the 大分類 chosen and within the 所属組織 filter:
        `org_keeps`), one click each. Not for a record changed or carried over,
        nor once 「対象物」 names a thing already recorded (a 同一候補 chosen, an
        individual's name typed: it is that thing).
        """
        dock = self.dock
        self._clear(self.size_layout)
        p = self.pending
        name = self.object_input.text().strip()
        length = self._number(self.length_input)
        new = dock.book is not None and p is not None and p[2] is None and p[3] is None
        if (not new or not length or length <= 0
                or name and (any(c.name == name for c in self.offered) or dock.one_thing_part.flow_typed(name) is not None)):
            self.size_offered = []
            self.size_box.hide()
            return
        width = self._number(self.width_input)
        self.size_offered = dock.book.size_candidates(self.kind_input.text(), length, width, getattr(dock.organization_part, "org_keeps", None))
        if not self.size_offered:
            self.size_box.hide()
            return
        self.size_layout.addWidget(QLabel(self.tr("長さから:")))
        kind = kind_of(path_of(self.kind_input.text()))
        said = {c.key() for c in dock.kind_candidates_part.form_cands}
        for c in self.size_offered:
            chosen = kind == c.kind and (c.member == name if c.member else True) and not said
            text = size_candidate_text(c, dock.book.class_names)
            if KindCandidate(c.kind, member=c.member or "").key() in said:
                text = "？" + text
            self.size_layout.addWidget(self._chip_button(text, self._size_tip(c, length, width),
                                                         lambda c=c: self.pick_size_candidate(c), chosen))
        if len(self.size_offered) > 1 and dock.book.keeps_candidates():
            # 候補の種別 (2026-12-10): A か B か分からないとき, all of them at once.
            every = QToolButton()
            every.setObjectName("obsSizeAllCandidates")
            every.setText(self.tr("すべて候補に"))
            every.setToolTip(self.tr("長さからの候補をすべて「候補の種別」にする（種別は共通の上の分類）"))
            every.clicked.connect(lambda _on=False: dock.kind_candidates_part.all_size_candidates())
            self.size_layout.addWidget(every)
        self.size_box.show()

    def _size_tip(self, c, length: float, width: Optional[float]) -> str:
        lines = [c.kind + (self.tr(" の {m}").format(m=c.member) if c.member else ""),
                 self.tr("全長 {f:g} m・測った長さ {n:g} m").format(f=c.length, n=round(length, 1))]
        if c.width:
            lines.append(self.tr("全幅 {f:g} m").format(f=c.width) + (self.tr("・測った幅 {n:g} m").format(n=round(width, 1)) if width else ""))
        if c.members:
            lines.append(self.tr("同じ全長の個体: {m}").format(m="、".join(c.members)))
        lines.append(self.tr("押すと種別と対象物の名前を入力") if c.member else self.tr("押すと種別を入力"))
        return "\n".join(lines)

    def pick_size_candidate(self, c) -> None:
        """A 長さからの候補 chosen: the record's kind is its class (an individual's name goes to 「対象物」 too); while picking
        候補の種別, it added to them or taken off."""
        if self.dock.kind_candidates_part.picking_candidates():
            self.dock.kind_candidates_part.toggle_kind_candidate(c.kind, c.member or "")
            return
        if c.member:
            self.object_input.setText(c.member)
        self.kind_input.setText(c.kind)
        self.kind_changed()
        if c.member:
            self.object_typed()
        self.submit_button.setFocus()

    def submit_key(self) -> None:
        """Ctrl+Enter: the open form saved, wherever in the dock the focus is (Enter alone only in its text boxes)."""
        dock = self.dock
        if self.form.isVisible():
            self.submit(True)
        elif dock.map_input_part.area_form.isVisible():
            dock.map_input_part.submit_area()
        else:
            dock.many.entered()

    def map_entered(self) -> bool:
        """Enter with the map focused (the dock's keys are not active then): the open form or area saved."""
        map_input_part = self.dock.map_input_part
        if self.form.isVisible() and self.pending is not None:
            self.submit(True)
            return True
        if map_input_part.area_mode and map_input_part.area_form.isVisible():
            map_input_part.submit_area()
            return True
        return self.dock.many.entered()

    def candidate_key(self, n: int) -> None:
        if self.form.isVisible() and 0 < n <= len(self.offered):
            self.pick_candidate(self.offered[n - 1])

    def fill_confidence(self, value: str) -> None:
        dock = self.dock
        dock.first_confidence_part.first_put = None
        self.confidence_select.blockSignals(True)
        self.confidence_select.clear()
        self.confidence_select.addItem(self.tr("確度なし"), "")
        levels = dock.book.confidences() if dock.book else []
        for c in levels:
            self.confidence_select.addItem(c.label, c.label)
            if c.note:
                self.confidence_select.setItemData(self.confidence_select.count() - 1, c.note, Qt.ItemDataRole.ToolTipRole)
        if value and not any(c.label == value for c in levels):
            self.confidence_select.addItem(value, value)
        self.confidence_select.setCurrentIndex(max(0, self.confidence_select.findData(value)))
        self.confidence_select.blockSignals(False)
        self._render_confidence()

    def _fill_level(self, editing: Optional[Observation]) -> None:
        """
        「機密区分」 and 「情報の種類」: the image's (a record changed: its own), and those above it to choose. A thing carried over
        takes this image's, not its last record's. Hidden without `classification`, or in a store that does not keep them.
        """
        book, levels = self.dock.book, classification.current()
        there = bool(levels) and book is not None and book.keeps_level()
        kinds = False
        if there:
            image = editing.image_id if editing is not None else self.form_image.id if self.form_image is not None else ""
            self.level_fields.fill(book.level_floor(image, editing), editing.level if editing is not None else "", book.keeps_category())
            kinds = bool(self.level_fields.boxes)
        else:
            self.level_fields.clear()
        for w, shown in ((self.level_label, there), (self.level_select, there), (self.category_label, kinds), (self.level_fields.checks, kinds)):
            w.setVisible(shown)

    def level_value(self) -> str:
        """The 機密区分 chosen by hand ('' : left as the form opened)."""
        return self.level_fields.said()

    def _render_confidence(self) -> None:
        value = self.confidence_select.currentData()
        level = next((c for c in (self.dock.book.confidences() if self.dock.book else []) if c.label == value), None)
        self.confidence_select.setToolTip(plain_tip(level.note or "") if level else "")
        theme.tint(self.confidence_select, f"QComboBox {{ border-left: 4px solid {level.color}; }}" if level and level.color else "")
