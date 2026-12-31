"""
「分類体系の編集」 (the viewer's taxonomy-editor.ts): the classification of
the observations' kinds as a tree to edit in place — drag a class onto
another to put it below, between two to put it before or after; rename it
where it stands (F2 or a double click), add a class below (＋, Insert),
delete one with its branch (two presses), Alt+↑↓ to reorder, search by name,
known individual or specification. The chosen class's own settings are
beside it: its branch's level names, what an individual is called, its
known individuals, its specifications (諸元; the fields are the user's,
under 「諸元の項目」) and reference photos (files kept in the local
GeoPackage, or URLs).

Known individuals (既知の個体) are rows of the tree under their class (◆):
chosen, their own form is beside it — name, class, other names (別名),
their own specifications (the class's show faintly until they say
otherwise), photos and a note (2026-11-27). Renamed with F2, dragged to
another class or place, deleted in two presses like a class.

Every change goes through the 観測記録 dock's book, so renaming, moving or
deleting a class rewrites the kinds of the records under it, and is kept
where that store keeps its classification.
"""
from __future__ import annotations

import re

import mimetypes
import os
from dataclasses import replace
from typing import Callable, Optional

from qgis.PyQt.QtCore import pyqtSignal, QByteArray, QPointF, QTimer, Qt, QUrl
from qgis.PyQt.QtGui import QBrush, QColor, QIcon, QPainter, QPixmap, QPolygonF
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from . import theme
from ..core.obs.api import LOCAL_LABEL, LocalPhotoStore, is_local_photo, photo_url
from ..core.obs.api import (
    ALIAS_FIELD, ClassNames, SpecField, Taxon, activities_at, activity_entries, activity_text, children_of, find, inherited_fields, kind_of,
    level_name, member_names, member_photos_at, member_specs_at, name_label_of, path_of, photos_at, same_name, spec_text, specs_at, within, front_of, Plan, plan_at, plan_diff, state_sets, template_of,
)
from ..core.organizations import CLASS, MEMBER
from ..qgis_io import browser_io
from ..qgis_io.context import PluginContext
from . import shortcuts
from .class_choice import ask_class
from .docks import PluginDock, plain_label, plain_tip
from .empty_note import EmptyNote, quoted, why_empty
from .knowledge_rules import RulesButton
from .list_views import MenuToolButton
from .more_menu import MoreMenu
from .org_widgets import OrgField
from .parent_names import ParentNameLevels
from .plan_editor import PlanEditorDialog
from .plan_view import PlanView
from .flow_layout import FlowLayout
from .lines_edit import LinesEdit
from .spec_fields_dialog import SpecFieldsDialog, where_tip

KIND_ROLE = Qt.ItemDataRole.UserRole
ADDING_ROLE = Qt.ItemDataRole.UserRole + 1
#: A known individual's row: its name (KIND_ROLE is its class's kind).
MEMBER_ROLE = Qt.ItemDataRole.UserRole + 2
FIELD_TYPES = [("text", "文字"), ("number", "数値"), ("list", "複数（読点区切り）"), ("url", "URL")]
FIELD_USES = [("both", "分類・個体"), ("class", "分類のみ"), ("member", "個体のみ")]
#: How known individuals' rows look apart from classes.
MEMBER_COLOR = "#0f766e"
#: A class with more known individuals than this is folded when first shown.
MEMBERS_UNFOLDED = 50


def member_icon() -> QIcon:
    """The ◆ before a known individual's row."""
    pix = QPixmap(14, 14)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QBrush(QColor(MEMBER_COLOR)))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(QPolygonF([QPointF(7, 1), QPointF(13, 7), QPointF(7, 13), QPointF(1, 7)]))
    p.end()
    return QIcon(pix)


def _split(text: str) -> list[str]:
    import re

    return [w.strip() for w in re.split(r"[,、\n]", text) if w.strip()]


class ClassTree(QTreeWidget):
    """The tree; a drop calls `dropped(kind dragged, kind of the row, 'before' | 'after' | 'inside' | 'root', individual
    dragged or None, individual of the row or None)` instead of moving rows itself."""

    def __init__(self, dropped: Callable[..., None], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._dropped = dropped
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        #: Why it is empty, said in it.
        self.empty = EmptyNote(self)

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        source = self.currentItem()
        try:
            pos = event.position().toPoint()
        except AttributeError:  # Qt5
            pos = event.pos()
        target = self.itemAt(pos)
        where = self.dropIndicatorPosition()
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()
        if source is None:
            return
        kind = source.data(0, KIND_ROLE)
        member = source.data(0, MEMBER_ROLE)
        if target is None or where == QAbstractItemView.DropIndicatorPosition.OnViewport:
            self._dropped(kind, None, "root", member, None)
            return
        zone = {QAbstractItemView.DropIndicatorPosition.AboveItem: "before", QAbstractItemView.DropIndicatorPosition.BelowItem: "after"}.get(where, "inside")
        self._dropped(kind, target.data(0, KIND_ROLE), zone, member, target.data(0, MEMBER_ROLE))


def _give_id(book, path: list[str], name: str):
    """An individual saved as it is (its note set again), which gives it an id when it has none."""
    t = find(book.taxonomy(), path)
    return book.update_member(path, name, note=(t.member(name).note or "") if t is not None else "")


#: The individuals' specification that 組織台帳 took over (tsudo 2026-11-30): kept as text, read only, once it is there.
AFFILIATION = "所属"


class TaxonomyDock(PluginDock):
    """Editing the classification of the chosen observation store."""

    #: 組織台帳's port (ui/ports.Ports.organizations; set by features/observations.py), None without it.
    organizations: Optional[Callable[[], object]] = None
    #: 分類の統合 in 統合データ分析's 「データ管理」 (tsudo 2026-12-30), at a class by its 分類 ID ("" none): set by
    #: features/observations.py, None without the page; whether the person may (担当「管理者」).
    open_merge: Optional[Callable[[str], object]] = None
    may_merge: Callable[[], bool] = staticmethod(lambda: False)
    #: The class chosen is drawn again below the tree.
    detailed = pyqtSignal()

    def __init__(self, iface, context: PluginContext, open_settings: Callable[[], None], observations, parent: Optional[QWidget] = None):
        super().__init__("SatObsTaxonomy", "分類体系の編集", context, open_settings, parent)
        self.iface = iface
        self.obs = observations
        self.selected: Optional[str] = None
        #: The chosen known individual (of the class `selected`), else None.
        self.member: Optional[str] = None
        self.folded: set[str] = set()
        #: The classes with many individuals folded once already (unfolded since by the person, they stay so).
        self._many_seen: set[str] = set()
        self._member_spec_inputs: dict[str, QLineEdit] = {}
        self._member_armed: Optional[tuple[str, str]] = None
        self._rendering = False
        self._armed: Optional[str] = None
        #: What the classification's table lacks to keep 「上の分類名も表示」 ('' nothing).
        self._parent_names_missing = ""
        #: The window that asks which class the records of a 大分類 deleted go to.
        self.ask_class = ask_class
        self._spec_inputs: dict[str, QLineEdit] = {}
        #: The class or individual in the form (another one opens on the tab 基本).
        self._form_for: Optional[tuple] = None
        self._build()
        observations.changed.connect(self._changed)
        observations.said.connect(self._say)
        self.visibilityChanged.connect(lambda on: on and self.render())

    @property
    def book(self):
        return self.obs.book

    # ---- building --------------------------------------------------------

    def _button(self, text: str, tip: str, slot: Callable) -> QPushButton:
        b = QPushButton(text)
        b.setToolTip(tip)
        b.setAutoDefault(False)
        b.clicked.connect(lambda _on=False: slot())
        return b

    def _build(self) -> None:
        tr = self.tr
        bar = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setPlaceholderText(tr("分類・個体名の検索"))
        self.query.textChanged.connect(lambda _t: self.render())
        bar.addWidget(self.query, 1)
        bar.addWidget(self._button(tr("＋ 大分類"), tr("大分類の追加（「船舶 > 支援船」で階層ごと）"), lambda: self.start_add("")))
        # The 分類のルール of ナレッジ while the classes are edited (tsudo 2026-12-30, docs/features/knowledge.md).
        rules = RulesButton(lambda: self.selected or "", self)
        self.detailed.connect(rules.render_rules)
        bar.addWidget(rules)
        # 展開・折りたたみ・最新を取得 in 「その他 ▾」 at the foot and the tree's right-click (tsudo 2026-12-01, 同時に出る UI を減らす).
        self.expand_button = self._button(tr("展開"), tr("すべて展開"), self._expand_all)
        self.fold_button = self._button(tr("折りたたみ"), tr("すべて折りたたみ"), self._fold_all)
        self.reload_button = self._button(tr("最新を取得"), tr("最新の分類体系を取得（他の人の編集も）"), lambda: self.obs.reload_taxonomy())
        self.body.addLayout(bar)

        split = QSplitter(Qt.Orientation.Vertical)
        self.tree = ClassTree(self._dropped)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels([tr("分類"), tr("階層"), tr("件数")])
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed | QAbstractItemView.EditTrigger.DoubleClicked)
        self.tree.currentItemChanged.connect(self._current_changed)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemExpanded.connect(lambda item: self.folded.discard(item.data(0, KIND_ROLE)))
        self.tree.itemCollapsed.connect(lambda item: self.folded.add(item.data(0, KIND_ROLE)))
        self.tree.itemDelegate().closeEditor.connect(self._editor_closed)
        split.addWidget(self.tree)
        for name, label, keys, slot in (("TaxonUp", "上へ", "Alt+Up", lambda: self.reorder(-1)),
                                        ("TaxonDown", "下へ", "Alt+Down", lambda: self.reorder(1)),
                                        ("TaxonAdd", "下に追加", "Ins", self._add_below), ("TaxonDelete", "削除", "Del", self._delete_key)):
            shortcuts.dock_key(self.tree, name, f"分類体系の編集（一覧内）: {label}", keys, slot, widget_only=True)
        self._build_form(split)
        self._build_foot()

    def _build_form(self, split: QSplitter) -> None:
        """The chosen class, on tabs."""
        tr = self.tr
        # The chosen class.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        detail = QWidget()
        self.detail = QVBoxLayout(detail)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.detail.addWidget(self.hint)
        # Tabs 基本・諸元・可動部・写真 (tsudo 2026-12-01, 同時に出る UI を減らす, as 観測記録): opened on 基本 for each
        # class; 「諸元 2」「写真 1」 say how many are there. 「変更」 and the rest below the tabs.
        self.form = QGroupBox()
        form_layout = QVBoxLayout(self.form)
        self.form_tabs = QTabWidget()
        self.form_tabs.setDocumentMode(True)
        form_layout.addWidget(self.form_tabs)
        basic = QWidget()
        f = QFormLayout(basic)
        f.setContentsMargins(0, 6, 0, 0)
        self.form_tabs.addTab(basic, tr("基本"))
        self.levels_note = QLabel()
        self.levels_note.setWordWrap(True)
        f.addRow(self.levels_note)
        self.name_input = QLineEdit()
        self.parent_select = QComboBox()
        self.levels_input = QLineEdit()
        self.levels_input.setPlaceholderText("大分類、種別、級")
        self.levels_input.setToolTip(tr("大分類から順に、読点区切り。この分類より下の枝はここが優先"))
        self.label_input = QLineEdit()
        self.label_input.setPlaceholderText("艦名・機番")
        self.label_input.setToolTip(tr("最下位の個体（実名）の呼び方"))
        members = QWidget()
        ml = QHBoxLayout(members)
        ml.setContentsMargins(0, 0, 0, 0)
        self.members_line = QLabel()
        self.members_line.setWordWrap(True)
        self.members_line.setToolTip(tr("この分類の既知の個体（実名）。記録時に対象物欄へ名前か別名を入力で分類も自動入力。"
                                        "別名・諸元はツリーで個体を選択して編集"))
        ml.addWidget(self.members_line, 1)
        self.add_members_button = self._button(tr("＋ 個体を追加…"), tr("既知の個体を追加（1 行に 1 つ、読点区切りも可）"), self.ask_members)
        ml.addWidget(self.add_members_button)
        f.addRow(tr("名前"), self.name_input)
        f.addRow(tr("上位"), self.parent_select)
        f.addRow(tr("この枝の階層名"), self.levels_input)
        # 上の分類名も表示 (2026-12-26): the levels whose classes are called with the class above.
        self.parent_names_label = QLabel(tr("上の分類名も表示"))
        self.parent_names = ParentNameLevels()
        self.parent_names.changed.connect(self._render_parent_example)
        self.levels_input.textChanged.connect(self._levels_typed)
        f.addRow(self.parent_names_label, self.parent_names)
        f.addRow(tr("個体名の呼称"), self.label_input)
        self.members_label = QLabel(tr("既知の個体"))
        f.addRow(self.members_label, members)
        # A line per heading (core/obs/activities.py); Enter is a new line here.
        self.activities_input = LinesEdit()
        self.activities_input.setToolTip(tr("この分類以下で選択可能な活動、読点区切り（大分類に設定すれば大分類ごとに切り替え）。空欄なら上位の分類、なければ既定の活動。\n"
                                            "「停止: 停泊、錨泊」のように前に見出しを付けると、記録のボタンが見出しごとの行に分かれる（1 行に見出し 1 つ）"))
        f.addRow(tr("活動"), self.activities_input)
        # 組織 (2026-12-02): the organisations that use this type (and the classes below it), for the classes whose
        # individuals are not known one by one; 観測記録's 「組織」 narrows to them (core/obs/org_scope.py).
        self.class_org_label = QLabel(tr("組織"))
        self.class_org = OrgField(lambda: self._org_ledger(), add_tip=tr(
            "この分類を使用する組織を紐付け（個体を登録しない型など。下位の分類にも適用）。観測記録の「組織」で絞り込むと表示"))
        f.addRow(self.class_org_label, self.class_org)
        self.class_org_label.hide()
        # 可動部 (2026-12-01, 作り直し): the class's plan (平面図) and its movable parts, or the one of a class above it.
        self.parts_box = QWidget()
        self.parts_box.setToolTip(tr("この分類（と、自分の平面図のない下位の分類）の対象物を上から見た図と、その動く部分"
                                     "（ドア・ハッチ・ブームなど）。記録のフォームで部品を押して状態を入力"))
        self.parts_layout = QVBoxLayout(self.parts_box)
        self.parts_layout.setContentsMargins(0, 6, 0, 0)
        self.plan_preview = PlanView(max_height=160, min_height=70)
        self.plan_preview.hide()
        self.parts_layout.addWidget(self.plan_preview)
        self.parts_text = plain_label(QLabel())
        self.parts_text.setWordWrap(True)
        self.parts_layout.addWidget(self.parts_text)
        self.parts_note = QLabel()
        self.parts_note.setWordWrap(True)
        theme.tint(self.parts_note, "color: #57606a;")
        self.parts_layout.addWidget(self.parts_note)
        row = QHBoxLayout()
        self.edit_plan_button = self._button(tr("平面図を作成…"), tr("ひな形（船・航空機・車両・建物）から平面図を描き、部品と状態を設定"),
                                             self.edit_plan)
        self.remove_plan_button = self._button(tr("この分類の平面図を削除"), tr("この分類の平面図を削除（上位の分類に平面図があればそれを使用。"
                                                                          "記録済みの値は残る）"), self.remove_plan)
        row.addWidget(self.edit_plan_button)
        row.addWidget(self.remove_plan_button)
        row.addStretch(1)
        self.parts_layout.addLayout(row)
        self.parts_layout.addStretch(1)
        #: The class's own plan as shown (saved with 「変更」, and at once when it is drawn or removed).
        self._own_plan = None
        # 諸元: the class's fields (全体's, those of the classes above, its own) and 「項目の追加・整理…」 (2026-12-02).
        self.specs_box = QWidget()
        sl = QVBoxLayout(self.specs_box)
        sl.setContentsMargins(0, 6, 0, 0)
        self.specs_form = QFormLayout()
        sl.addLayout(self.specs_form)
        row = QHBoxLayout()
        self.class_fields_button = self._button(tr("項目の追加・整理…"), tr("この分類以下で使う諸元の項目を追加・除外（大分類に追加すると大分類ごとの項目）"),
                                                lambda: self.edit_fields("class"))
        row.addWidget(self.class_fields_button)
        row.addStretch(1)
        sl.addLayout(row)
        sl.addStretch(1)
        self.form_tabs.addTab(self.specs_box, tr("諸元"))
        self.form_tabs.addTab(self.parts_box, tr("可動部"))
        self.photos_box = QWidget()
        pl = QVBoxLayout(self.photos_box)
        pl.setContentsMargins(0, 6, 0, 0)
        self.photo_list = QWidget()
        self.photo_layout = FlowLayout(self.photo_list)
        pl.addWidget(self.photo_list)
        row = QHBoxLayout()
        self.photo_url = QLineEdit()
        self.photo_url.setPlaceholderText(tr("画像の URL（共有向け）"))
        self.photo_url.returnPressed.connect(self._add_photo_url)
        row.addWidget(self.photo_url, 1)
        row.addWidget(self._button(tr("URL 追加"), "", self._add_photo_url))
        row.addWidget(self._button(tr("ファイル追加"), tr("このコンピューターの画像（ローカルの GeoPackage のみに保存）"), self._add_photo_files))
        pl.addLayout(row)
        self.photo_note = QLabel()
        self.photo_note.setWordWrap(True)
        pl.addWidget(self.photo_note)
        pl.addStretch(1)
        self.form_tabs.addTab(self.photos_box, tr("写真"))
        actions = QHBoxLayout()
        actions.addWidget(self._button(tr("変更"), "", self.apply))
        actions.addWidget(self._button(tr("この画像で絞り込み"), tr("観測記録の一覧（この画像）を、この分類以下の記録のみに"), self._filter_obs))
        actions.addWidget(self._button(tr("下位分類の追加"), tr("下位分類の追加（Insert）"), self._add_below))
        self.delete_button = self._button(tr("削除"), "", self._delete_key)
        actions.addWidget(self.delete_button)
        form_layout.addLayout(actions)
        for edit in (self.name_input, self.levels_input, self.label_input):
            edit.returnPressed.connect(self.apply)
        self.detail.addWidget(self.form)
        self._build_member_form()
        self.detail.addWidget(self.member_form)
        self.detail.addStretch(1)
        scroll.setWidget(detail)
        split.addWidget(scroll)
        self.body.addWidget(split, 1)

    def _build_foot(self) -> None:
        """What is said, and the buttons at the foot."""
        tr = self.tr
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)

        foot = QHBoxLayout()
        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        # The note gives way (wraps) before the buttons are squeezed.
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        foot.addWidget(self.note, 1)
        # 「取り込み ▾」「書き出し ▾」 (tsudo 2026-11-22: the table import and export beside the JSON ones).
        self.import_button = self._menu_button(tr("取り込み"), tr("分類体系の取り込み（表・JSON）"), [
            (tr("表から取り込み（CSV・Excel・レイヤー）…"), tr("大分類から階層ごとの列がある表を取り込む（試行してから保存）"),
             lambda: self.obs.outputs_part.open_taxonomy_import()),
            (tr("JSON から取り込み（現在の分類体系と置き換え）…"), tr("分類体系を JSON から取り込み（現在の分類と置き換え）"), lambda: self.obs.outputs_part.load_taxonomy_file()),
        ])
        self.export_button = self._menu_button(tr("書き出し"), tr("分類体系の書き出し（表・JSON）"), [
            (tr("表に書き出し（CSV。取り込みのひな形にも）…"), tr("1 行 1 分類、階層ごとの列の CSV（Excel で編集して取り込み可能）"),
             lambda: self.obs.outputs_part.save_taxonomy_table_file()),
            (tr("JSON で保存（設定ファイルの形）"), tr("分類体系の JSON 保存（config.json の observationVocabulary.taxonomy に記載可）"),
             lambda: self.obs.outputs_part.save_taxonomy_file()),
        ])
        # 「その他 ▾」 (also the tree's right-click): 展開・折りたたみ・最新を取得, 記録の種別を統一 (分類 ID, 2026-12-01).
        self.sync_button = self._button(tr("記録の種別を統一…"), tr("記録に分類 ID・個体 ID を入力し、古い名前のままの種別を現在の名前に変更（件数を確認してから実行）"),
                                        lambda: self.obs.outputs_part.sync_record_classes())
        # 全体の諸元の項目 (the fields every class and individual uses; a class's own in its 諸元 tab, 2026-12-02).
        self.whole_fields_button = self._button(tr("全体の諸元の項目…"), tr("すべての分類・個体で使用する諸元の項目（大分類ごと・分類ごとの項目は、分類の「諸元」タブで）"),
                                                lambda: self.edit_fields("all"))
        self.merge_button = self._button(tr("分類の統合…（ブラウザ）"), tr("統合データ分析の「データ管理」を開き、選択した分類を他の分類に統合（件数を確認してから実行）"), self._merge)
        self.merge_button.hide()
        self.more = MoreMenu(self, [self.expand_button, self.fold_button, None, self.reload_button, None, self.whole_fields_button,
                                    self.sync_button, self.merge_button])
        self.more.add_to(self.tree)
        foot.addWidget(self.import_button)
        foot.addWidget(self.export_button)
        foot.addWidget(self.more.button)
        self.body.addLayout(foot)

    def _merge(self) -> None:
        """「分類の統合…」: the page's 「データ管理」 at the class chosen."""
        here = find(self.book.taxonomy(), path_of(self.selected)) if self.book is not None and self.selected else None
        if self.open_merge is not None:
            self.open_merge(here.id or "" if here is not None else "")

    def _show_merge(self) -> None:
        """「分類の統合…」 for those who may, of the classification 「データ管理」 changes only (it has the tables of the changes: setup.store_sets)."""
        changed_there = self.book is not None and getattr(self.book.taxonomy_store, "changes", None) is not None
        self.merge_button.setVisible(changed_there and self.open_merge is not None and self.may_merge())

    def _menu_button(self, text: str, tip: str, entries: list) -> QToolButton:
        """A button whose menu has the entries (text, tip, slot)."""
        b = MenuToolButton()
        b.setText(text)
        b.setToolTip(tip)
        b.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        menu = QMenu(b)
        menu.setToolTipsVisible(True)
        for label, hint, slot in entries:
            action = menu.addAction(label)
            action.setToolTip(hint)
            action.triggered.connect(lambda _on=False, slot=slot: slot())
        b.setMenu(menu)
        return b

    def _build_member_form(self) -> None:
        """The chosen known individual's form: name, class, other names, its own specifications, photos and note."""
        tr = self.tr
        # Tabs 基本・諸元・写真, as the class's.
        self.member_form = QGroupBox()
        member_layout = QVBoxLayout(self.member_form)
        self.member_tabs = QTabWidget()
        self.member_tabs.setDocumentMode(True)
        member_layout.addWidget(self.member_tabs)
        basic = QWidget()
        f = QFormLayout(basic)
        f.setContentsMargins(0, 6, 0, 0)
        self.member_tabs.addTab(basic, tr("基本"))
        self.member_note = QLabel()
        self.member_note.setWordWrap(True)
        theme.tint(self.member_note, "color: palette(placeholder-text);")
        f.addRow(self.member_note)
        self.member_name_input = QLineEdit()
        self.member_name_input.setToolTip(tr("正式な名前（記録の対象物の名前に使用）。変更すると、古い名前を使用した記録があれば古い名前を別名に残す"))
        f.addRow(tr("名前"), self.member_name_input)
        self.member_class_select = QComboBox()
        self.member_class_select.setToolTip(tr("この個体の分類（変更すると移動。記録の種別はそのまま）"))
        f.addRow(tr("分類"), self.member_class_select)
        self.member_alias_input = QLineEdit()
        self.member_alias_input.setPlaceholderText(tr("艦番号・英名・旧名など"))
        self.member_alias_input.setToolTip(tr("他の名前（読点区切り）。観測記録の対象物欄にこの名前で入力しても、この個体として認識"))
        f.addRow(tr("別名（読点区切り）"), self.member_alias_input)
        self.member_specs_box = QWidget()
        self.member_specs_box.setToolTip(tr("空欄は分類の値"))
        ml = QVBoxLayout(self.member_specs_box)
        ml.setContentsMargins(0, 6, 0, 0)
        self.member_specs_form = QFormLayout()
        ml.addLayout(self.member_specs_form)
        row = QHBoxLayout()
        self.member_fields_button = self._button(tr("この個体の項目…"), tr("この個体のみの諸元の項目を追加・分類の項目を除外"),
                                                 lambda: self.edit_fields("member"))
        row.addWidget(self.member_fields_button)
        row.addStretch(1)
        ml.addLayout(row)
        ml.addStretch(1)
        # 組織 (組織台帳, 2026-11-30): the individual's 所属 and other organisations, with their dates.
        self.member_org_label = QLabel(tr("組織"))
        self.member_org = OrgField(lambda: self._org_ledger(),
                                   add_tip=tr("この個体を組織に紐付ける（所属など。所属が変わったときは前の紐付けに「終了」を入力して新しく追加）"))
        f.addRow(self.member_org_label, self.member_org)
        self.member_org_label.hide()
        self.member_photos_box = QWidget()
        pl = QVBoxLayout(self.member_photos_box)
        pl.setContentsMargins(0, 6, 0, 0)
        self.member_photo_list = QWidget()
        self.member_photo_layout = FlowLayout(self.member_photo_list)
        pl.addWidget(self.member_photo_list)
        row = QHBoxLayout()
        self.member_photo_url = QLineEdit()
        self.member_photo_url.setPlaceholderText(tr("画像の URL（共有向け）"))
        self.member_photo_url.returnPressed.connect(self._add_photo_url)
        row.addWidget(self.member_photo_url, 1)
        row.addWidget(self._button(tr("URL 追加"), "", self._add_photo_url))
        row.addWidget(self._button(tr("ファイル追加"), tr("このコンピューターの画像（ローカルの GeoPackage のみに保存）"), self._add_photo_files))
        pl.addLayout(row)
        self.member_photo_note = QLabel()
        self.member_photo_note.setWordWrap(True)
        pl.addWidget(self.member_photo_note)
        pl.addStretch(1)
        # 可動部 (tsudo 2026-12-23: 「個体ごとに平面図を変えられるように」): the class's plan, or the individual's own.
        self.member_parts_box = QWidget()
        self.member_parts_box.setToolTip(tr("この個体を上から見た図と、その動く部分。自分の平面図がなければ分類の平面図を使用"))
        pl = QVBoxLayout(self.member_parts_box)
        pl.setContentsMargins(0, 6, 0, 0)
        self.member_plan_preview = PlanView(max_height=160, min_height=70)
        self.member_plan_preview.hide()
        pl.addWidget(self.member_plan_preview)
        self.member_parts_text = plain_label(QLabel())
        self.member_parts_text.setWordWrap(True)
        pl.addWidget(self.member_parts_text)
        self.member_parts_note = QLabel()
        self.member_parts_note.setWordWrap(True)
        theme.tint(self.member_parts_note, "color: #57606a;")
        pl.addWidget(self.member_parts_note)
        row = QHBoxLayout()
        self.member_edit_plan_button = self._button(tr("この個体用に作成…"), "", self.edit_plan)
        self.member_remove_plan_button = self._button(tr("分類の平面図に戻す"), tr("この個体の平面図を削除し、分類の平面図を使用（記録済みの値は残る）"),
                                                      self.remove_plan)
        row.addWidget(self.member_edit_plan_button)
        row.addWidget(self.member_remove_plan_button)
        row.addStretch(1)
        pl.addLayout(row)
        pl.addStretch(1)
        self.member_tabs.addTab(self.member_specs_box, tr("諸元"))
        self.member_tabs.addTab(self.member_parts_box, tr("可動部"))
        self.member_tabs.addTab(self.member_photos_box, tr("写真"))
        self.member_note_input = QPlainTextEdit()
        self.member_note_input.setFixedHeight(52)
        self.member_note_input.setToolTip(tr("この個体の備考（識別のメモなど）"))
        f.addRow(tr("備考"), self.member_note_input)
        actions = QHBoxLayout()
        actions.addWidget(self._button(tr("変更"), "", self.apply_member))
        actions.addWidget(self._button(tr("個体を追加…"), tr("この個体の分類に既知の個体を追加"), self.ask_members))
        self.member_delete_button = self._button(tr("削除"), "", self._delete_key)
        actions.addWidget(self.member_delete_button)
        actions.addStretch(1)
        member_layout.addLayout(actions)
        for edit in (self.member_name_input, self.member_alias_input):
            edit.returnPressed.connect(self.apply_member)
        self.member_form.hide()

    # ---- what changes ----------------------------------------------------

    def _say(self, message: str) -> None:
        self.status.setText(message)

    def _changed(self) -> None:
        if self.isVisible() and self.tree.state() != QAbstractItemView.State.EditingState:
            self.render()

    def select(self, path: Optional[list], member: Optional[str] = None) -> None:
        """Chooses a class (None: none), or a known individual of it."""
        self.selected = kind_of(path) if path else None
        self.member = member if path else None
        if path and member:
            self.folded.discard(kind_of(path))
        self.render()
        item = self.tree.currentItem()
        if item is not None:
            self.tree.scrollToItem(item)
            self.tree.setFocus()

    def move(self, path: list[str], parent: list[str], before: Optional[list[str]]) -> None:
        """Moves a class below `parent` ([] the top), before a sibling (None: last); the records under it follow."""
        if parent and within(kind_of(parent), path):
            self._say(self.tr("自分の下位には移動不可"))
            return
        self.selected = kind_of([*parent, path[-1]])
        self.member = None
        self.obs.do(self.tr("分類の移動"), lambda b: b.update_class(path, parent=parent, before=before))

    def move_member(self, path: list[str], name: str, dst: list[str], before: Optional[str] = None) -> None:
        """Moves a known individual to a class (or another place in its own), before one of its individuals (None: last)."""
        self.selected, self.member = kind_of(dst), name
        self.folded.discard(kind_of(dst))
        self.obs.do(self.tr("個体の移動"), lambda b: b.move_member(path, name, dst, before))

    def _dropped(self, kind: str, target: Optional[str], zone: str, member: Optional[str] = None,
                 target_member: Optional[str] = None) -> None:
        if self.book is None or not kind:
            return
        path = path_of(kind)
        if member:
            # An individual: onto a class, into it (last); before or after another individual, there.
            if not target:
                return
            to = path_of(target)
            if not target_member or zone == "inside":
                self.move_member(path, member, to)
                return
            if zone == "before":
                self.move_member(path, member, to, target_member)
                return
            t = find(self.book.taxonomy(), to)
            others = [m for m in ((t.members if t else None) or []) if not (kind_of(to) == kind and m == member)]
            i = others.index(target_member) if target_member in others else len(others)
            self.move_member(path, member, to, others[i + 1] if i + 1 < len(others) else None)
            return
        if target_member:
            self._say(self.tr("分類は個体の下には配置不可"))
            return
        if zone == "root":
            self.move(path, [], None)
            return
        to = path_of(target or "")
        if within(target or "", path):
            self._say(self.tr("自分の下位には移動不可"))
            return
        if zone == "inside":
            self.folded.discard(kind_of(to))
            self.move(path, to, None)
            return
        parent = to[:-1]
        if zone == "before":
            self.move(path, parent, to)
            return
        # After: before the next sibling other than itself, else last.
        siblings = [t for t in children_of(self.book.taxonomy(), parent) if kind_of(t.path) != kind]
        i = next((n for n, t in enumerate(siblings) if kind_of(t.path) == kind_of(to)), len(siblings))
        nxt = siblings[i + 1] if i + 1 < len(siblings) else None
        self.move(path, parent, list(nxt.path) if nxt else None)

    def reorder(self, by: int) -> None:
        """Alt+↑↓: the chosen class one place up or down among its siblings (a known individual, among its class's)."""
        if self.book is None or not self.selected:
            return
        if self.member:
            path = path_of(self.selected)
            names = list((self._taxon().members if self._taxon() else None) or [])
            i = names.index(self.member) if self.member in names else -1
            if by < 0 and i > 0:
                self.move_member(path, self.member, path, names[i - 1])
            elif by > 0 and 0 <= i < len(names) - 1:
                self.move_member(path, self.member, path, names[i + 2] if i + 2 < len(names) else None)
            return
        current = path_of(self.selected)
        parent = current[:-1]
        siblings = children_of(self.book.taxonomy(), parent)
        i = next((n for n, t in enumerate(siblings) if kind_of(t.path) == self.selected), -1)
        if by < 0 and i > 0:
            self.move(current, parent, list(siblings[i - 1].path))
        elif by > 0 and 0 <= i < len(siblings) - 1:
            after = siblings[i + 2] if i + 2 < len(siblings) else None
            self.move(current, parent, list(after.path) if after else None)

    def start_add(self, kind: str) -> None:
        """Starts adding a class below one ('' the top): a row to type its name in."""
        if self.book is None:
            return
        parent_item = self._item_of(kind) if kind else None
        if kind:
            self.folded.discard(kind)
        taxa = self.book.taxonomy()
        parent = path_of(kind)
        self._rendering = True
        item = QTreeWidgetItem()
        item.setData(0, ADDING_ROLE, kind)
        item.setData(0, KIND_ROLE, "")
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        item.setToolTip(0, plain_tip(f"{level_name(taxa, parent, len(parent)) or ('下位分類' if parent else '大分類')}の名前（Enter で追加、「A > B」で階層ごと）"))
        if parent_item is not None:
            parent_item.addChild(item)
            parent_item.setExpanded(True)
        else:
            self.tree.addTopLevelItem(item)
        self._rendering = False
        self.tree.setCurrentItem(item)
        self.tree.editItem(item, 0)

    def _item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._rendering or column != 0 or self.book is None:
            return
        text = item.text(0).strip()
        adding = item.data(0, ADDING_ROLE)
        if adding is not None:
            names = path_of(text)
            if not names:
                return
            path = [*path_of(adding), *names]
            self.selected = kind_of(path)
            self.obs.do(self.tr("分類の追加"), lambda b: b.add_class(path))
            self.render()
            return
        kind = item.data(0, KIND_ROLE)
        path = path_of(kind)
        member = item.data(0, MEMBER_ROLE)
        if member:
            if text and text != member:
                self.selected, self.member = kind, text
                self.obs.do(self.tr("個体の変更"), lambda b: b.update_member(path, member, new_name=text))
            else:
                self.render()
            return
        if text and text != path[-1]:
            self.selected = kind_of([*path[:-1], text])
            self.obs.do(self.tr("分類の変更"), lambda b: b.update_class(path, name=text))
        else:
            self.render()

    def _editor_closed(self, *_args) -> None:
        # A row for a new class left empty goes away.
        QTimer.singleShot(0, lambda: self.render() if self._has_empty_adder() else None)

    def _has_empty_adder(self) -> bool:
        def walk(item) -> bool:
            for i in range(item.childCount()):
                c = item.child(i)
                if c.data(0, ADDING_ROLE) is not None or walk(c):
                    return True
            return False

        return walk(self.tree.invisibleRootItem())

    def _add_below(self) -> None:
        if self.member:
            self.ask_members()
        elif self.selected:
            self.start_add(self.selected)

    def ask_members(self) -> None:
        """「＋ 個体を追加…」: names typed (one a line, or 読点区切り) added to the chosen class."""
        t = self._taxon()
        if t is None:
            return
        label = name_label_of(self.book.taxonomy(), list(t.path)) or self.tr("個体名")
        text, ok = QInputDialog.getMultiLineText(self, self.tr("個体の追加"),
                                                 self.tr("「{k}」に追加する{l}（1 行に 1 つ、読点区切りも可）").format(k=kind_of(t.path), l=label))
        if ok:
            self.add_members(list(t.path), _split(text))

    def add_members(self, path: list[str], names: list[str]) -> None:
        """Adds known individuals to a class; the first one added is chosen."""
        if not names:
            return
        self.selected = kind_of(path)
        self.folded.discard(self.selected)

        def after(added) -> None:
            if added:
                self.member = added[0]
                self.render()

        self.obs.do(self.tr("個体の追加"), lambda b: b.add_members(path, names), after)

    def _delete_key(self) -> None:
        """Two presses delete a class and its branch (the records under it keep the class above), or a known individual."""
        if self.book is None or not self.selected:
            return
        if self.member:
            key = (self.selected, self.member)
            if self._member_armed != key:
                self._member_armed = key
                count = sum(1 for o in self.book.living() if o.object_name == self.member)
                self.member_delete_button.setText(self.tr("削除?"))
                self._say(self.tr("再度押すと個体「{m}」を削除（その名前の記録 {n} 件はそのまま）").format(m=self.member, n=count))
                QTimer.singleShot(4000, self._disarm)
                return
            self._member_armed = None
            path, name = path_of(self.selected), self.member
            self.member = None
            self.obs.do(self.tr("個体の削除"), lambda b: b.remove_member(path, name))
            return
        path = path_of(self.selected)
        if self._armed != self.selected:
            self._armed = self.selected
            count = sum(1 for o in self.book.living() if within(o.kind, path))
            self.delete_button.setText(self.tr("削除?"))
            if len(path) == 1:
                # A 大分類 (分類の必須化, 2026-12-24): its records are not left without a class.
                self._say(self.tr("再度押すと大分類「{k}」を削除（記録があれば、移動先の分類を選択）").format(k=self.selected))
            elif self.book.scoped:
                # A shared store: every record under it follows (asked of it then), not only those read here.
                self._say(self.tr("再度押すと「{k}」を削除（その分類の記録の種別は上位の分類に）").format(k=self.selected))
            else:
                self._say(self.tr("再度押すと「{k}」を削除（記録 {n} 件の種別は上位の分類に）").format(k=self.selected, n=count))
            QTimer.singleShot(4000, self._disarm)
            return
        self._armed = None
        if len(path) == 1:
            self.obs.fetch(self.tr("分類「{k}」の記録の確認").format(k=self.selected), lambda b: b.class_records(path),
                           lambda n: self._delete_root(path, n))
            return
        self.selected = kind_of(path[:-1]) or None
        self.obs.do(self.tr("分類の削除"), lambda b: b.remove_class(path))

    def _delete_root(self, path: list[str], count: int) -> None:
        """A 大分類 deleted: with records (`count`), the class they go to asked first (none left without a class)."""
        into: list[str] = []
        if count:
            others = [t for t in self.book.kept_taxonomy() if not within(kind_of(t.path), path)]
            if not others:
                self._say(self.tr("「{k}」に記録 {n} 件あり。移動先の分類を先に追加").format(k=kind_of(path), n=count))
                return
            into = path_of(self.ask_class(self, self.tr("大分類の削除"), self.tr("「{k}」の記録 {n} 件の移動先の分類（大分類のみでも可能）").format(
                k=kind_of(path), n=count), others, self.tr("移動して削除")))
            if not into:
                return
        self.selected = kind_of(into) or None
        self.obs.do(self.tr("分類の削除"), lambda b: b.remove_class(path, into or None))

    def _disarm(self) -> None:
        self._armed = None
        self._member_armed = None
        self.delete_button.setText(self.tr("削除"))
        self.member_delete_button.setText(self.tr("削除"))

    # ---- 可動部 (2026-12-01) ---------------------------------------------------

    @staticmethod
    def _count_tabs(tabs: QTabWidget, counts: list[int]) -> None:
        """Each tab's name with how many are there (「諸元 2」), none: its name."""
        for i, n in enumerate(counts):
            name = tabs.tabText(i).split(" ")[0]
            tabs.setTabText(i, f"{name} {n}" if n else name)

    def _render_parts(self, taxa, t: Taxon) -> None:
        """The class's plan: its own (編集・消す), else the one of the nearest class above it (shown, made its own here)."""
        path = list(t.path)
        self._own_plan = t.plan
        plan, at = plan_at(taxa, path)
        mine = plan is not None and kind_of(at) == kind_of(path)
        self.plan_preview.set_plan(plan, front_of(path))
        self.plan_preview.setVisible(plan is not None)
        if plan is None:
            self.parts_text.setText(self.tr("なし"))
        else:
            parts = plan.recorded()
            listed = "、".join(f"{p.name}（{p.summary()}）" for p in parts) or self.tr("記録する部品なし")
            whose = "" if mine else self.tr("上位の分類「{c}」の平面図。").format(c=kind_of(at))
            self.parts_text.setText(f"{whose}{listed}")
        self.edit_plan_button.setText(self.tr("平面図を編集…") if mine else self.tr("この分類用に作成…") if plan is not None
                                      else self.tr("平面図を作成…"))
        self.edit_plan_button.setToolTip(
            self.tr("平面図と部品・状態を編集") if mine else
            self.tr("上位の分類の平面図をもとに、この分類（と下位の分類）のみの平面図を作成（部品の ID を引き継ぐため、記録は上位の分類と一緒に集計）")
            if plan is not None else self.tr("ひな形（船・航空機・車両・建物）から平面図を描き、部品と状態を設定"))
        self.remove_plan_button.setVisible(mine)
        self._note_parts(self.parts_note, "")

    def _render_member_parts(self, taxa, t: Taxon, name: str) -> None:
        """The individual's plan: its own (how it differs from its class's now, 編集・分類の平面図に戻す), else its class's."""
        path = list(t.path)
        own = t.member(name).plan
        base, at = plan_at(taxa, path)
        plan = own if own is not None else base
        self.member_plan_preview.set_plan(plan, front_of(path))
        self.member_plan_preview.setVisible(plan is not None)
        if plan is None:
            text = self.tr("なし（分類「{c}」にも平面図なし）").format(c=kind_of(path))
        else:
            text = "、".join(f"{p.name}（{p.summary()}）" for p in plan.recorded()) or self.tr("記録する部品なし")
            if own is None:
                text = self.tr("分類「{c}」の平面図。{p}").format(c=kind_of(at), p=text)
            elif base is None:
                text = self.tr("この個体の平面図。{p}").format(p=text)
            else:
                text = self.tr("この個体の平面図。{p}\n分類「{c}」との違い: {d}").format(
                    p=text, c=kind_of(at), d=plan_diff(own, base).text() or self.tr("なし"))
        self.member_parts_text.setText(text)
        self.member_edit_plan_button.setText(self.tr("平面図を編集…") if own is not None else self.tr("この個体用に作成…"))
        self.member_edit_plan_button.setToolTip(
            self.tr("この個体の平面図と部品・状態を編集") if own is not None else
            self.tr("分類の平面図の写しをもとに、この個体のみの平面図を作成（部品の ID を引き継ぐため、記録は分類と一緒に集計。作成後に分類の平面図を編集しても、"
                    "この個体の平面図は変わらない）") if base is not None else
            self.tr("ひな形（船・航空機・車両・建物）から、この個体のみの平面図を描く"))
        kept = self.book.members_kept
        self.member_edit_plan_button.setEnabled(kept)
        self.member_remove_plan_button.setVisible(own is not None)
        self.member_remove_plan_button.setText(self.tr("分類の平面図に戻す") if base is not None else self.tr("この個体の平面図を削除"))
        self.member_remove_plan_button.setEnabled(kept)
        self._note_parts(self.member_parts_note, name)

    def _note_parts(self, label: QLabel, member: str) -> None:
        """What keeps a class's (or its individual's, `member`) plan from being kept, or from being used in the record form."""
        notes = []
        try:
            missing = self.book.plan_lacking(member=bool(member))
        except Exception:  # noqa: BLE001 (said when saved)
            missing = None
        if missing:
            notes.append(self.tr("{f}がないため、平面図は保存されない（管理者に連絡）").format(f=missing.strip()))
        if not self.book.keeps_parts():
            notes.append(self.tr("観測記録の保存先に可動部の表（parts）がないため、記録のフォームには表示されない（管理者に連絡: TBL_OBS_PART）"))
        label.setText("\n".join(notes))
        label.setVisible(bool(notes))

    def edit_plan(self) -> None:
        """「平面図を作る…・編集…・この分類用（この個体用）に作る…」: the plan drawn, saved at once (a class's with what is typed
        in its form)."""
        t = self._taxon()
        if self.book is None or t is None:
            return
        taxa, name = self.book.taxonomy(), self.member
        path = list(t.path)
        photos = []
        refs, _whose = member_photos_at(taxa, path, name) if name else photos_at(taxa, path)
        for i, ref in enumerate(refs):
            pixmap = self._pixmap(ref)
            if pixmap is not None:
                photos.append((self.tr("参考写真 {n}").format(n=i + 1), pixmap))
        plan, _at = plan_at(taxa, path, name or "")
        base, at = plan_at(taxa, path) if name else (None, [])
        dialog = PlanEditorDialog(plan, name or kind_of(path), front_of(path), template_of(path), state_sets(taxa), photos, self,
                                  base=base, base_name=kind_of(at))
        if not dialog.exec():
            return
        drawn = dialog.result_plan()
        if not name:
            self._own_plan = drawn
            self.apply()
        elif t.member(name).plan is None and base is not None and not plan_diff(drawn, base):
            self._say(self.tr("分類の平面図と同じため、「{n}」の平面図は作成しない").format(n=name))
        else:
            self._save_member_plan(path, name, drawn)

    def remove_plan(self) -> None:
        if self.member:
            self._save_member_plan(path_of(self.selected or ""), self.member, None)
            return
        self._own_plan = None
        self.apply()

    def _save_member_plan(self, path: list[str], name: str, plan) -> None:
        """An individual's own plan kept (None: its class's again)."""
        self.obs.do(self.tr("個体の平面図"), lambda b: b.update_member(path, name, plan=plan if plan is not None else Plan()))

    def _filter_obs(self) -> None:
        """「この画像で絞り込み」: 観測記録's list limited to this class and below."""
        if self.selected:
            self.obs.show()
            self.obs.raise_()
            self.obs.records_part.filter_class(path_of(self.selected))

    def apply(self) -> None:
        """「変更」: the chosen class's name, parent, levels, individuals and specifications."""
        if self.book is None or not self.selected:
            return
        path = path_of(self.selected)
        name = self.name_input.text().strip() or path[-1]
        parent = path_of(self.parent_select.currentData() or "")
        specs = {k: e.text().strip() for k, e in self._spec_inputs.items() if e.text().strip()}
        own = {"levels": _split(self.levels_input.text()), "parent_name_levels": self.parent_names.chosen(), "name_label": self.label_input.text().strip(), "specs": specs,
               "activities": activity_entries(self.activities_input.toPlainText()), "plan": self._own_plan}
        self.selected = kind_of([*parent, name])
        self.obs.do(self.tr("分類の変更"), lambda b: b.update_class(path, name=name, parent=parent, **own))

    def apply_member(self) -> None:
        """「変更」 of a known individual: its name, class, other names, specifications and note."""
        t = self._taxon()
        if self.book is None or t is None or not self.member or self.member not in (t.members or []):
            return
        path, name = list(t.path), self.member
        new_name = self.member_name_input.text().strip() or name
        dst = path_of(self.member_class_select.currentData() or kind_of(path))
        kept = self.book.members_kept
        specs = None
        note = None
        if kept:
            specs = {k: e.text().strip() for k, e in self._member_spec_inputs.items() if e.text().strip()}
            aliases = _split(self.member_alias_input.text())
            if aliases:
                specs[ALIAS_FIELD] = "、".join(dict.fromkeys(aliases))
            note = self.member_note_input.toPlainText()
        self.selected, self.member = kind_of(path), new_name

        def done(to) -> None:
            if to and kind_of(dst) != kind_of(path):
                self.move_member(path, to, dst)

        self.obs.do(self.tr("個体の変更"), lambda b: b.update_member(path, name, new_name=new_name, specs=specs, note=note), done)

    # ---- 組織 (組織台帳, 2026-11-30) ------------------------------------------

    def _org_ledger(self):
        return self.organizations() if self.organizations is not None else None

    def _render_class_org(self, taxa: list, t) -> None:
        """The class's 「組織」: its own links, else those of the nearest class above that has some."""
        shown = self.class_org.usable() and bool(t.id)
        self.class_org_label.setVisible(shown)
        if shown:
            above = [find(taxa, t.path[:d]) for d in range(len(t.path) - 1, 0, -1)]
            levels = [(CLASS, a.id, self.tr("上位「{c}」").format(c=a.path[-1])) for a in above if a is not None and a.id]
            self.class_org.set_item(CLASS, t.id, kind_of(t.path), levels)
        else:
            self.class_org.setVisible(False)

    def _render_member_org(self, path: list[str], name: str, said) -> None:
        shown = self.member_org.usable()
        self.member_org_label.setVisible(shown)
        if shown:
            self.member_org.set_item(MEMBER, said.id or "", name, ensure_id=self._member_id_giver(path, name))

    def _member_id_giver(self, path: list[str], name: str):
        """An individual without an id (one written before 2026-11-12): saved once, which gives it one, then linked."""
        def give(then: Callable[[str], None], failed: Callable[[str], None]) -> None:
            def after(_to) -> None:
                t = find(self.book.taxonomy(), path) if self.book is not None else None
                member_id = t.member(name).id if t is not None else None
                then(member_id) if member_id else failed(self.tr("個体「{n}」に ID なし（保存先に個体の表がない可能性）").format(n=name))

            self.obs.do(self.tr("個体の ID"), lambda b: _give_id(b, path, name), after, failed=failed)
        return give

    # ---- photos ------------------------------------------------------------

    def _photos(self) -> LocalPhotoStore:
        return LocalPhotoStore(self.context.gpkg())

    def _own_photos(self) -> Optional[list[str]]:
        """The chosen class's (or known individual's) own photos; None when nothing is chosen."""
        t = self._taxon()
        if t is None:
            return None
        if self.member:
            return list(t.member(self.member).photos or [])
        return list(t.photos or [])

    def _save_photos(self, photos: list[str], done: str) -> None:
        path = path_of(self.selected or "")
        if not path:
            return

        def after(to) -> None:
            if to:
                self._say(done)

        name = self.member
        if name:
            self.obs.do(self.tr("参考写真の保存"), lambda b: b.update_member(path, name, photos=photos), after)
        else:
            self.obs.do(self.tr("参考写真の保存"), lambda b: b.update_class(path, photos=photos), after)

    def _add_photo_url(self) -> None:
        edit = self.member_photo_url if self.member else self.photo_url
        value = edit.text().strip()
        own = self._own_photos()
        if own is None:
            return
        if not value.lower().startswith(("http://", "https://")):
            self._say(self.tr("写真の URL は http(s):// で指定"))
            return
        edit.clear()
        self._save_photos([*own, value], self.tr("参考写真を追加"))

    def add_photo_files(self, paths: list[str]) -> None:
        own = self._own_photos()
        if own is None:
            return
        refs = []
        for p in paths:
            mime = mimetypes.guess_type(p)[0] or ""
            if not mime.startswith("image/"):
                continue
            with open(p, "rb") as f:
                refs.append(self._photos().add(f.read(), os.path.basename(p), mime))
        if refs:
            self._save_photos([*own, *refs], self.tr("参考写真 {n} 枚を追加").format(n=len(refs)))

    def _add_photo_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, self.tr("参考写真の追加"), "", self.tr("画像 (*.png *.jpg *.jpeg *.gif *.webp *.bmp)"))
        if paths:
            self.add_photo_files(paths)

    def _remove_photo(self, ref: str) -> None:
        own = self._own_photos()
        if own is None:
            return
        self._save_photos([r for r in own if r != ref], self.tr("参考写真を削除"))
        self._photos().remove(ref)

    def _pixmap(self, ref: str) -> Optional[QPixmap]:
        """A photo kept locally or written in the classification (data:); URLs are not fetched (only opened when clicked)."""
        data = self._photos().get(ref) if is_local_photo(ref) else None
        if data is None and ref.startswith("data:image/"):
            import base64

            try:
                data = base64.b64decode(ref.split(",", 1)[1])
            except (IndexError, ValueError):
                data = None
        if data is None:
            return None
        pixmap = QPixmap()
        pixmap.loadFromData(QByteArray(data))
        return None if pixmap.isNull() else pixmap

    def _photo_widget(self, ref: str, title: str, own: bool) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        pixmap = self._pixmap(ref)
        thumb = QToolButton()
        if pixmap is not None:
            from qgis.PyQt.QtGui import QIcon

            thumb.setIcon(QIcon(pixmap))
            thumb.setIconSize(pixmap.scaled(96, 72, Qt.AspectRatioMode.KeepAspectRatio).size())
            thumb.clicked.connect(lambda _on=False: self._show_photo(pixmap, title))
        else:
            thumb.setText(self.tr("URL を開く"))
            # Only a web page: a photo is shared text, and a file, a UNC path or another scheme would be run by the system.
            web = photo_url(ref) or ""
            if re.match(r"^https?://", web, re.IGNORECASE):
                thumb.clicked.connect(lambda _on=False, web=web: browser_io.open_url(QUrl(web)))
            else:
                thumb.setEnabled(False)
        thumb.setToolTip(plain_tip(title if pixmap is not None else f"{title}: {ref}"))
        lay.addWidget(thumb)
        if own:
            remove = QToolButton()
            remove.setText("×")
            remove.setToolTip(self.tr("写真の削除"))
            remove.clicked.connect(lambda _on=False: self._remove_photo(ref))
            lay.addWidget(remove)
        return box

    def _show_photo(self, pixmap: QPixmap, title: str) -> None:
        from qgis.PyQt.QtWidgets import QDialog

        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        lay = QVBoxLayout(dialog)
        label = QLabel()
        label.setPixmap(pixmap.scaled(900, 700, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(label)
        dialog.exec()

    # ---- 「諸元の項目」 ------------------------------------------------------

    def fields_dialog(self, where: str) -> Optional[SpecFieldsDialog]:
        """
        The small window of the fields set at one place (`where`): 全体 ("all"),
        the chosen class ("class") or the chosen individual ("member"). None
        when nothing is chosen there.
        """
        book = self.book
        if book is None:
            return None
        if where == "all":
            return SpecFieldsDialog(self.tr("全体の諸元の項目"), book.spec_fields, None, False, None,
                                    self.tr("すべての分類・個体で使用する項目。大分類ごと・分類ごとの項目は、分類を選択して「諸元」タブの"
                                            "「項目の追加・整理…」で追加"), self)
        t = self._taxon()
        if t is None:
            return None
        path = list(t.path)
        taxa = book.taxonomy()
        if where == "member":
            if not self.member or self.member not in (t.members or []):
                return None
            name = self.member
            return SpecFieldsDialog(self.tr("諸元の項目: {m}（{c}）").format(m=name, c=kind_of(path)), t.member(name).fields or [],
                                    inherited_fields(book.spec_fields, taxa, path, name), True, book.fields_lacking(member=True),
                                    self.tr("個体「{m}」のみに追加する項目と、分類から引き継ぐ項目のうちこの個体で使用しないもの").format(m=name), self)
        return SpecFieldsDialog(self.tr("諸元の項目: {c}").format(c=kind_of(path)), t.fields or [], inherited_fields(book.spec_fields, taxa, path),
                                False, book.fields_lacking(),
                                self.tr("「{c}」とその下の分類・個体で使用する項目。大分類に追加すると、その大分類のみの項目になる").format(c=kind_of(path)), self)

    def edit_fields(self, where: str) -> None:
        """「項目の追加・整理…」「この個体の項目…」「全体の諸元の項目…」: the small window, saved with 「保存」."""
        dialog = self.fields_dialog(where)
        if dialog is not None and dialog.exec():
            self.save_fields(where, dialog.fields())

    def save_fields(self, where: str, fields: list[SpecField]) -> None:
        """Saves the fields set at one place (as fields_dialog)."""
        if where == "all":
            self.obs.do(self.tr("諸元の項目の保存"), lambda b: b.set_spec_fields(fields))
            return
        t = self._taxon()
        if t is None:
            return
        path = list(t.path)
        if where == "member" and self.member:
            name = self.member
            self.obs.do(self.tr("個体の諸元の項目の保存"), lambda b: b.set_member_fields(path, name, fields))
        elif where == "class":
            self.obs.do(self.tr("分類の諸元の項目の保存"), lambda b: b.set_class_fields(path, fields))

    # ---- showing -------------------------------------------------------------

    def _taxon(self) -> Optional[Taxon]:
        return find(self.book.taxonomy(), path_of(self.selected)) if self.book and self.selected else None

    def _item_of(self, kind: str) -> Optional[QTreeWidgetItem]:
        def walk(item) -> Optional[QTreeWidgetItem]:
            for i in range(item.childCount()):
                c = item.child(i)
                if c.data(0, KIND_ROLE) == kind:
                    return c
                found = walk(c)
                if found is not None:
                    return found
            return None

        return walk(self.tree.invisibleRootItem())

    def _expand_all(self) -> None:
        self.folded.clear()
        self.render()

    def _fold_all(self) -> None:
        if self.book:
            taxa = self.book.taxonomy()
            self.folded = {kind_of(t.path) for t in taxa if children_of(taxa, t.path)}
        self.render()

    def _current_changed(self, current, _previous) -> None:
        if self._rendering or current is None:
            return
        kind = current.data(0, KIND_ROLE)
        member = current.data(0, MEMBER_ROLE) or None
        if kind and (kind != self.selected or member != self.member):
            self.selected, self.member = kind, member
            self._render_detail()

    def render(self) -> None:
        """The tree and the chosen class."""
        book = self.book
        # Not read yet (no image chosen in 「観測記録」): read first (the classification, and the records the classes
        # count); from an Esri store the tree is shown once they are (its classes; only the records around the image).
        waiting = book is not None and not self.obs.records_ready(self.render)
        self._show_merge()
        self._rendering = True
        try:
            self.tree.clear()
            if book is None:
                self.note.setText(self.tr("保存先なし"))
                self.tree.empty.say(self.tr("分類体系の保存先なし（「観測記録」で保存先を選択）"))
                return
            if waiting:
                self.note.setText(self.tr("観測記録を取得中…"))
                self.tree.empty.say(why_empty(self.tr("分類体系"), read=False, loading=True))
                return
            taxa = book.taxonomy()
            if self.selected and find(taxa, path_of(self.selected)) is None:
                self.selected = None
            here = find(taxa, path_of(self.selected)) if self.selected else None
            if self.member and (here is None or self.member not in (here.members or [])):
                self.member = None
            self.note.setText(self.tr("保存先: {s}・{n} 分類").format(s=book.taxonomy_store.label, n=len(taxa))
                              + (self.tr("（対象物と記録の数は取得した分だけ: 開いた画像とその周辺）") if book.scoped else ""))
            failure = book.classes_failure
            if failure:
                self.note.setText(self.tr("分類体系の取得に失敗: {why}。設定ファイルの分類を表示中（「その他 ▾」の「最新を取得」で再取得）").format(why=failure))
            flows = book.flows()
            records = book.living()
            q = self.query.text().strip().lower()
            qn = same_name(q)

            def member_hit(t: Taxon, m: str) -> bool:
                said = t.member(m)
                words = [m, *member_names(t, m, book.known_fields()), *((said.specs or {}).values()), said.note or ""]
                return any(q in w.lower() or (qn and qn in same_name(w)) for w in words)

            hits = {kind_of(t.path): [m for m in t.members or [] if member_hit(t, m)] for t in taxa} if q else {}
            matches = [t for t in taxa if any(q in v.lower() for v in [t.path[-1], *((t.specs or {}).values())]) or hits.get(kind_of(t.path))] if q else taxa
            shown = {kind_of(t.path) for t in taxa if any(within(kind_of(m.path), t.path) for m in matches)} if q else None
            current = None
            icon = member_icon()
            teal = QBrush(QColor(MEMBER_COLOR))
            named: dict[str, int] = {}
            for o in records:
                if o.object_name:
                    named[o.object_name] = named.get(o.object_name, 0) + 1

            def walk(parent_item, parent: list[str]) -> None:
                nonlocal current
                for t in children_of(taxa, parent):
                    kind = kind_of(t.path)
                    if shown is not None and kind not in shown:
                        continue
                    depth = len(t.path) - 1
                    things = sum(1 for f in flows if within(f.kind, t.path))
                    count = sum(1 for o in records if within(o.kind, t.path))
                    counts = f"対象物 {things}・記録 {count}" if things or count else ""
                    if t.members:
                        counts += f"{'・' if counts else ''}個体 {len(t.members)}"
                        if len(t.members) > MEMBERS_UNFOLDED and kind not in self._many_seen:
                            # Many individuals: folded when first shown (unfolded by the person, it stays so).
                            self._many_seen.add(kind)
                            if not (kind == self.selected and self.member):
                                self.folded.add(kind)
                    item = QTreeWidgetItem([t.path[depth], level_name(taxa, t.path, depth), counts])
                    item.setData(0, KIND_ROLE, kind)
                    item.setToolTip(0, plain_tip(f"{kind}（ダブルクリック・F2 で名前の変更）"))
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsDragEnabled | Qt.ItemFlag.ItemIsDropEnabled)
                    if q and t in matches:
                        font = item.font(0)
                        font.setBold(True)
                        item.setFont(0, font)
                    if parent_item is None:
                        self.tree.addTopLevelItem(item)
                    else:
                        parent_item.addChild(item)
                    if kind == self.selected and not self.member:
                        current = item
                    walk(item, list(t.path))
                    label = name_label_of(taxa, list(t.path))
                    # Searching: all of a class found by its own name or specifications, else those found.
                    own_hit = q and any(q in v.lower() for v in [t.path[-1], *((t.specs or {}).values())])
                    for m in t.members or []:
                        if q and not own_hit and m not in hits.get(kind, []):
                            continue
                        said = t.member(m)
                        n = named.get(m, 0)
                        row = QTreeWidgetItem([m, f"{label}（個体）" if label else "個体", f"記録 {n}" if n else ""])
                        row.setIcon(0, icon)
                        row.setForeground(0, teal)
                        row.setForeground(1, teal)
                        row.setData(0, KIND_ROLE, kind)
                        row.setData(0, MEMBER_ROLE, m)
                        others = member_names(t, m, book.known_fields())
                        tip = f"{kind} の個体「{m}」" + (f"（別名: {'、'.join(others)}）" if others else "")
                        if said.note:
                            tip += f"\n{said.note}"
                        row.setToolTip(0, plain_tip(tip + "\nダブルクリック・F2 で名前の変更、ドラッグで別の分類へ"))
                        row.setFlags((row.flags() | Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsDragEnabled) & ~Qt.ItemFlag.ItemIsDropEnabled)
                        if q and m in hits.get(kind, []):
                            font = row.font(0)
                            font.setBold(True)
                            row.setFont(0, font)
                        item.addChild(row)
                        if kind == self.selected and m == self.member:
                            current = row
                    item.setExpanded(bool(q) or kind not in self.folded)

            walk(None, [])
            self.tree.empty.say(why_empty(self.tr("分類") if taxa else self.tr("分類体系"), read=bool(taxa) or not failure, failure=failure, total=len(taxa),
                                     narrowed=[quoted(self.query.text())], none=self.tr("分類の登録なし（「＋ 大分類」で追加）")))
            if current is not None:
                self.tree.setCurrentItem(current)
        finally:
            self._rendering = False
        self._render_detail()

    def _render_detail(self) -> None:
        self.detailed.emit()
        book = self.book
        t = self._taxon()
        if t is not None and self.member and self.member not in (t.members or []):
            self.member = None
        self.form.setVisible(t is not None and not self.member)
        self.member_form.setVisible(t is not None and bool(self.member))
        if book is None:
            return
        if t is not None and self.member:
            self.hint.hide()
            self._render_member(t, self.member)
            return
        if t is None:
            self.hint.setText(self.tr("分類・個体（◆）の選択で詳細を表示（対象物 {n}）。ドラッグで移動（行の間で前後、行の上で下位）、Alt+↑↓ で並べ替え、F2 で名前の変更、Insert で下位分類の追加").format(n=len(book.flows())))
            self.hint.show()
            return
        self.hint.hide()
        taxa = book.taxonomy()
        path = list(t.path)
        depth = len(path) - 1
        if self._form_for != ("class", self.selected):
            self._form_for = ("class", self.selected)
            self.form_tabs.setCurrentIndex(0)
        if self._armed != self.selected:
            self._disarm()
        levels = [level_name(taxa, path, i) or "—" for i in range(len(path))]
        i = len(path)
        while level_name(taxa, path, i):
            levels.append(level_name(taxa, path, i))
            i += 1
        label = name_label_of(taxa, path)
        self.form.setTitle(f"{kind_of(path)}（{level_name(taxa, path, depth) or f'第 {depth + 1} 階層'}）")
        self.levels_note.setText(f"階層: {' › '.join(levels)}{f' › {label}' if label else ''}")
        self.name_input.setText(path[-1])
        self.levels_input.setText("、".join(t.levels or []))
        self._render_parent_names(t)
        self.label_input.setText(t.name_label or "")
        members = t.members or []
        self.members_label.setText(self.tr("既知の個体（{n}）").format(n=len(members)) if members else self.tr("既知の個体"))
        shown = "・".join(members[:12]) + (self.tr(" 他 {n}").format(n=len(members) - 12) if len(members) > 12 else "")
        self.members_line.setText(shown or self.tr("なし（{l}を登録すると、記録の対象物欄で選択可能）").format(l=label or self.tr("個体名")))
        self.activities_input.setPlainText(activity_text(t.activities))
        self._render_class_org(taxa, t)
        self._render_parts(taxa, t)
        above, at = activities_at(taxa, path[:-1])
        self.activities_input.setPlaceholderText(f"{activity_text(above)}（{at[-1]}）" if above else activity_text(book.vocabulary.activities) + "（既定）")
        self.parent_select.clear()
        self.parent_select.addItem(self.tr("（なし: 大分類）"), "")
        for x in taxa:
            if not within(kind_of(x.path), path):
                self.parent_select.addItem(kind_of(x.path), kind_of(x.path))
        self.parent_select.setCurrentIndex(max(0, self.parent_select.findData(kind_of(path[:-1]))))
        # Specifications: a field per row; what a class above says shows faintly until this class says otherwise.
        while self.specs_form.rowCount():
            self.specs_form.removeRow(0)
        inherited = specs_at(taxa, path)
        self._spec_inputs = {}
        for f, tip in self._spec_rows(book.fields_for(path), t.specs or {}):
            box = QLineEdit((t.specs or {}).get(f.name, ""))
            above = inherited.get(f.name)
            if above and kind_of(above[1]) != kind_of(path):
                box.setPlaceholderText(f"{spec_text(f, above[0])}（{above[1][-1]}）")
                box.setToolTip(plain_tip(f"上位の分類「{kind_of(above[1])}」の値。入力でこの分類以下を上書き"))
            elif f.type == "list":
                box.setPlaceholderText("読点区切り")
            box.returnPressed.connect(self.apply)
            self.specs_form.addRow(self._spec_label(f, tip), box)
            self._spec_inputs[f.name] = box
        if not self._spec_inputs:
            self.specs_form.addRow(QLabel(self.tr("項目なし（「項目の追加・整理…」で追加）")))
        n = len(t.fields or [])
        self.class_fields_button.setText(self.tr("項目の追加・整理…（この分類 {n}）").format(n=n) if n else self.tr("項目の追加・整理…"))
        # Photos: its own (× takes one away), or those of a class above.
        self.photo_layout.clear()
        own = list(t.photos or [])
        above_photos, source = ([], []) if own else photos_at(taxa, path)
        for n, ref in enumerate(own or above_photos):
            where = kind_of(path if own else source)
            title = f"{where} の参考写真 {n + 1}{'（ローカルのみ）' if is_local_photo(ref) else ''}"
            self.photo_layout.addWidget(self._photo_widget(ref, title, bool(own)))
        shared = book.taxonomy_store.label != LOCAL_LABEL
        if above_photos:
            note = f"上位の分類「{kind_of(source)}」の写真（追加でこの分類のものに）"
        elif not own:
            note = "写真なし（クリックで拡大）"
        elif shared and any(is_local_photo(r) for r in own):
            note = "ファイルの写真はこの QGIS のみ（共有には URL）"
        else:
            note = "クリックで拡大"
        self.photo_note.setText(note)
        plan, _at = plan_at(taxa, path)
        self._count_tabs(self.form_tabs, [0, sum(bool(str(v).strip()) for v in (t.specs or {}).values()),
                                          len(plan.recorded()) if plan is not None else 0, len(own or above_photos)])

    def _render_parent_names(self, t: Taxon) -> None:
        """「上の分類名も表示」: the boxes of the levels the chosen class names, as kept."""
        try:
            missing = self.book.parent_names_lacking()
        except Exception:  # noqa: BLE001 (said when saved)
            missing = None
        self._parent_names_missing = missing or ""
        self.parent_names.show_for(t.levels or [], t.parent_name_levels or [], usable=not missing)
        self._render_parent_example()

    def _levels_typed(self, text: str) -> None:
        """「この枝の階層名」 typed: its levels' boxes follow."""
        self.parent_names.follow(_split(text))
        self._render_parent_example()

    def _render_parent_example(self) -> None:
        """
        Under the boxes, how a class of this branch is called with them as they are now (not saved yet): one called with
        the class above when there is one, the deepest, with a known individual's name; hidden for a class that names no levels.
        """
        t, w = self._taxon(), self.parent_names
        shown = t is not None and (len(t.path) == 1 or bool(w.boxes))
        self.parent_names_label.setVisible(shown)
        w.setVisible(shown)
        if not shown:
            return
        if self._parent_names_missing:
            w.note.setText(self.tr("{f}がないため使用不可（管理者に連絡）").format(f=self._parent_names_missing))
            return
        if not w.boxes:
            w.note.setText(self.tr("階層名を入力すると、階層ごとに選択可能"))
            return
        typed = replace(t, levels=_split(self.levels_input.text()), parent_name_levels=w.chosen())
        taxa = self.book.taxonomy()
        names = ClassNames([typed if x.path == t.path else x for x in taxa])
        below = [x for x in taxa if len(x.path) > 1 and within(kind_of(x.path), t.path)]
        x = max(below, key=lambda x: (bool(names.above(x.path)), len(x.path), bool(x.members)), default=None)
        w.note.setText(self.tr("例: {t}").format(t=names.title(kind_of(x.path), (x.members or [""])[0])) if x is not None else "")

    def _spec_rows(self, used: list, values: dict) -> list[tuple[SpecField, str]]:
        """
        The rows of a 諸元 tab: the fields used there (where each is set in
        its tip), then the values of fields not used there (taken off, or
        set nowhere): kept, so shown as text.
        """
        rows = [(x.field, where_tip(x)) for x in used]
        names = {x.field.name for x in used}
        known = {f.name for f in self.book.known_fields()} if self.book is not None else set()
        for k in values:
            if k not in names:
                tip = self.tr("ここでは使用しない項目（入力済みの値）") if k in known else self.tr("どの項目にも該当しない値（取り込みなどで登録）")
                rows.append((SpecField(k, "text"), tip))
        return rows

    @staticmethod
    def _spec_label(f: SpecField, tip: str) -> QLabel:
        label = QLabel(f"{f.name}（{f.unit}）" if f.unit else f.name)
        label.setToolTip(plain_tip(tip))
        return label

    def _render_member(self, t: Taxon, name: str) -> None:
        """The chosen known individual's form: its own values, the class's faintly where it says nothing."""
        book = self.book
        taxa = book.taxonomy()
        path = list(t.path)
        said = t.member(name)
        kept = book.members_kept
        if self._member_armed != (self.selected, name):
            self._member_armed = None
            self.member_delete_button.setText(self.tr("削除"))
        if self._form_for != ("member", self.selected, name):
            self._form_for = ("member", self.selected, name)
            self.member_tabs.setCurrentIndex(0)
        label = name_label_of(taxa, path)
        self.member_form.setTitle(f"{kind_of(path)} ▸ {name}（{label or self.tr('個体')}）")
        note = self.tr("分類「{c}」の個体。記録の対象物欄にこの名前か別名を入力すると、この個体・分類で記録").format(c=path[-1])
        if not kept:
            note += self.tr("。保存先（{s}）に個体の表がないため、別名・諸元・写真・備考は保存不可（管理者に連絡: taxonomyTable.members）").format(
                s=book.taxonomy_store.label)
        self.member_note.setText(note)
        self.member_name_input.setText(name)
        self.member_class_select.clear()
        for x in taxa:
            self.member_class_select.addItem(kind_of(x.path), kind_of(x.path))
        self.member_class_select.setCurrentIndex(max(0, self.member_class_select.findData(kind_of(path))))
        own = said.specs or {}
        self.member_alias_input.setText(own.get(ALIAS_FIELD, ""))
        while self.member_specs_form.rowCount():
            self.member_specs_form.removeRow(0)
        inherited = member_specs_at(taxa, path, name)
        self._member_spec_inputs = {}
        orgs = self.member_org.usable()
        for f, tip in self._spec_rows([x for x in book.fields_for(path, name) if x.field.name != ALIAS_FIELD],
                                      {k: v for k, v in own.items() if k != ALIAS_FIELD}):
            if f.name == AFFILIATION and orgs and not own.get(f.name):
                continue  # 組織 below
            box = QLineEdit(own.get(f.name, ""))
            above = inherited.get(f.name)
            if above and kind_of(above[1]) != kind_of([*path, name]):
                box.setPlaceholderText(f"{spec_text(f, above[0])}（{above[1][-1]}）")
                box.setToolTip(plain_tip(f"分類「{kind_of(above[1])}」の値。入力でこの個体のみ上書き"))
            elif f.type == "list":
                box.setPlaceholderText("読点区切り")
            box.returnPressed.connect(self.apply_member)
            box.setEnabled(kept)
            if f.name == AFFILIATION and orgs:
                # Written before (2026-11-30: not a default item now), shown as it is: the organisation is the link below.
                box.setReadOnly(True)
                box.setToolTip(self.tr("以前に文字で入力した所属（読み取り専用）。組織は下の「組織」で紐付ける"))
            self.member_specs_form.addRow(self._spec_label(f, tip), box)
            self._member_spec_inputs[f.name] = box
        if not self._member_spec_inputs:
            self.member_specs_form.addRow(QLabel(self.tr("項目なし（「この個体の項目…」で追加）")))
        n = len(said.fields or [])
        self.member_fields_button.setText(self.tr("この個体の項目…（{n}）").format(n=n) if n else self.tr("この個体の項目…"))
        self.member_fields_button.setEnabled(kept)
        for w in (self.member_alias_input, self.member_note_input, self.member_photos_box):
            w.setEnabled(kept)
        self.member_note_input.setPlainText(said.note or "")
        self._render_member_org(path, name, said)
        self.member_photo_layout.clear()
        photos, source = member_photos_at(taxa, path, name)
        mine = kind_of(source) == kind_of([*path, name])
        for n, ref in enumerate(photos):
            title = f"{kind_of(source) if not mine else name} の参考写真 {n + 1}{'（ローカルのみ）' if is_local_photo(ref) else ''}"
            self.member_photo_layout.addWidget(self._photo_widget(ref, title, mine))
        if photos and not mine:
            self.member_photo_note.setText(self.tr("この個体の写真なし。分類「{c}」の写真を表示（追加でこの個体のものに）").format(c=source[-1]))
        elif not photos:
            self.member_photo_note.setText(self.tr("写真なし（クリックで拡大）"))
        elif book.taxonomy_store.label != LOCAL_LABEL and any(is_local_photo(r) for r in photos):
            self.member_photo_note.setText(self.tr("ファイルの写真はこの QGIS のみ（共有には URL）"))
        else:
            self.member_photo_note.setText(self.tr("クリックで拡大"))
        self._render_member_parts(taxa, t, name)
        plan, _at = plan_at(taxa, path, name)
        self._count_tabs(self.member_tabs, [0, sum(bool(str(v).strip()) for k, v in own.items() if k != ALIAS_FIELD),
                                            len(plan.recorded()) if plan is not None else 0, len(photos)])
