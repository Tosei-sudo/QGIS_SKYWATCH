"""
「関心地域・地点」 ▸ 「共有」 (tsudo, 2026-11-24; 「組織」 until 2026-11-30): the organisation's areas of
interest, kept in the named area layer (core/named_areas.py,
qgis_io/org_areas_io.py), which everyone may edit (tsudo 11:20Z).

The list shows the rows by カテゴリー (the category table's tree; an area under
its 上位の地域 when that is shown too, 2026-12-03), by 上位の地域 (PARENT_ID) or as one list, narrowed by a word (名前・よみがな・別名・管理
番号・メモ), by 用途 (関心地域 by default: the place names are thousands) and by
国. A chosen row is edited in the form below: every attribute the layer has
(an attribute the layer lacks has no field), and its shape: 「地図で描き直す」
(a polygon drawn), 「部分を足す」 / 「部分を消す」 (an area of several parts apart, tsudo
2026-12-03: a polygon drawn added, merged with the parts it overlaps; a part clicked taken away),
「選択した地物から」 (the features selected in the current layer, several as one area's parts) or 「頂点を編集」 (QGIS's vertex tool on a copy of the shape, taken
back when the button is let go or the area saved; also when the copy's layer
is removed or another project opened, never dropped unasked: tsudo 2026-12-02). 「新しい地域」 draws a new
one, which waits in the form until it has a name. 管理番号 left empty is given
on saving (NA-000123); 「管理番号のない n 件に付番…」 numbers the rows from
before. 「地図に表示」 keeps the areas of interest as the layer 「共有の関心地域」.
種類 is picked from the settings' `namedAreas.kinds` (tsudo 2026-12-05), its
English shown beside it and written on saving; 「種類の英語名をそろえる（n 件）…」
writes it on the rows whose English differs (the list's English changed later).
「取り込み…」 (ui/area_import_dialog.py) adds and updates areas from a file or a
layer; 「一括編集（n 件）…」 (ui/area_bulk_dialog.py) sets items on the chosen
areas (a category's row: the areas under it), 「元に戻す」 right after
(tsudo 2026-12-07).

The chosen areas are selected on 「共有の関心地域」 and the form's shape drawn
only while the tab is in view (tsudo 2026-12-05 「選択が残る」): the other tab
or the dock closed takes them off the map (a selection the person made since
is left) and lets go of the tab's map tools; they come back with the tab. The
list's choice is kept while the narrowing hides its rows, and QGIS's vertex
tool, taken for 「頂点を編集」, gives the map back to the tool in use before
when the editing ends (its selected vertices stayed on the map).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Optional

from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsVectorLayer, QgsWkbTypes
from qgis.gui import QgsColorButton, QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QBrush, QColor, QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QCompleter, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..qgis_io.closing import delete_later
from . import theme
from ..core import time_display
from ..core import area_rules
from ..core.organizations import NAMED_AREA
from ..core.request.api import area_links, links_of
from ..core.named_areas import (
    AREA_USES, ORG_ROLES, PRIORITY_DEFAULT, PRIORITY_MAX, USE_BOTH, USE_INTEREST, USE_PLACE, OrgArea, alias_text, aliases_of,
    area_tree, blank_count, category_names, category_tree, kind_en_differs,
)
from ..core.shapes import part_at, polygons_of, without_part
from ..qgis_io import map_tools, qsettings
from ..qgis_io.area_parts import add_parts, joined
from ..qgis_io.geometry import clicked_place, from_wgs84, no_click_text, place_of, shape_of, shape_rings, to_wgs84
from ..qgis_io.org_areas_io import (
    OrgAreaBook, box_of, geometry_of, layer_of, remove_layer, select_on_map, show_layer, unselect_on_map,
)
from ..qgis_io.tasks import run_task
from .catalog_overlay import DrawTool
from .docks import ask_no, plain_label, plain_tip
from .empty_note import EmptyNote, quoted, why_empty
from .flow_layout import FlowLayout
from .more_menu import MoreMenu
from .org_widgets import OrgField

#: Whether the areas of interest are kept on the map (the person's choice; off until turned on).
ON_MAP_KEY = "orgAreasOnMap"
#: The list's ways (並び).
BY_CATEGORY, BY_PARENT, FLAT = "category", "parent", "flat"
WAYS = ((BY_CATEGORY, "カテゴリー別"), (BY_PARENT, "上位の地域別"), (FLAT, "一覧"))
#: 用途 shown: the areas of interest (関心地域・両方), the place names (地名・両方) or all.
SHOW_INTEREST, SHOW_PLACE, SHOW_ALL = "interest", "place", "all"
SHOWS = ((SHOW_INTEREST, "関心地域"), (SHOW_PLACE, "地名"), (SHOW_ALL, "すべて"))
COLUMNS = ("名前", "管理番号", "用途", "カテゴリー", "国", "種類", "担当チーム", "重要度", "依頼", "更新日時")
_REQUESTS = COLUMNS.index("依頼")
USE_TIPS = {USE_PLACE: "地名だけ（通報・観測記録の場所の名前。関心地域の一覧やカードには出ない）",
            USE_INTEREST: "関心地域だけ（新着画像のカードと地図に出る。通報・観測記録の場所の名前には使わない）",
            USE_BOTH: "地名にも関心地域にも使う"}
#: The vertex tool's copy of the shape (taken back into the form).
EDIT_LAYER = "mikage/orgAreaEditing"
#: A category's row in the list (カテゴリー別): its category's id (casefolded; "" for （カテゴリーなし）).
CATEGORY_ROLE = Qt.ItemDataRole.UserRole + 1
#: The form's rows on its tab 「詳細」 (the rest on 「基本」).
DETAIL_ROLES = frozenset({"alias", "id", "parent", "ownerGroup", "priority", "color", "active", "nameEn", "note"})


def _local(ms: Optional[int]) -> str:
    return time_display.text(ms) if ms else ""


def _same(a: OrgArea, b: OrgArea) -> bool:
    keys = ("id", "name", "use", "kana", "aliases", "kind", "country", "category", "parent", "owner_group", "priority", "color",
            "note", "name_en", "kind_en", "active")
    return all(getattr(a, k) == getattr(b, k) for k in keys)


class OrgAreasPanel(QWidget):
    """The 「共有」 tab: the list, its buttons and the form."""

    def __init__(self, iface, context, book: OrgAreaBook, reveal: Callable[[QWidget], None] = lambda _w: None, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.context = context
        self.book = book
        self.reveal = reveal
        self.shown: list[OrgArea] = []
        self.draft: Optional[OrgArea] = None
        #: The area as it was put in the form: 保存 writes only what differs from it.
        self._opened: Optional[OrgArea] = None
        self.shape_changed = False
        #: What the last save did (with its requests made to follow the area), said with the counts until another area is chosen.
        self.saved_text = ""
        self._saving = False
        self._removing = False
        self._tool_for: Optional[str] = None
        self._edit_layer: Optional[QgsVectorLayer] = None
        #: QGIS's vertex tool taken for 「頂点を編集」 and the tool in use before it (given the map back when the editing ends).
        self._vertex_tool = None
        self._tool_before = None
        #: The list's choice (keys), kept while the narrowing hides its rows (they are chosen again when shown).
        self._chosen_keys: list[str] = []
        self.group_names: list[str] = []
        self._groups_asked = False
        self._ledger_asked = False
        self._items: dict[str, QTreeWidgetItem] = {}
        self._picked_name = ""
        self._picked_count = 0
        self.dialog = None
        #: 「取り込み…」's window (one, kept while open) and what the last 一括編集 did (「元に戻す」).
        self.import_dialog = None
        self.bulk_dialog = None
        self.bulk_result = None
        self._bulk_running = False
        #: What followed the last save (its requests made to follow, its records' rules run), said after it.
        self._more_of = ""
        self._more: dict[str, str] = {}
        #: Runs of the records' rules going on (each save's own: core/area_rules.py).
        self._rules_running = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("名前・よみがな・別名・管理番号・メモで絞り込み"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.render())
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.setToolTip(self.tr("地名のレイヤーとカテゴリーの最新を取得（他の PC や ArcGIS Pro での変更も）"))
        self.reload_button.clicked.connect(lambda: (self._forget_bulk(), self.book.load()))
        top.addWidget(self.search, 1)
        top.addWidget(self.reload_button)
        layout.addLayout(top)
        filters = FlowLayout()
        self.show_select = QComboBox()
        for key, text in SHOWS:
            self.show_select.addItem(self.tr(text), key)
        self.show_select.setToolTip(self.tr("用途で絞り込み（関心地域・地名は「両方」の地域を含む）"))
        self.way_select = QComboBox()
        for key, text in WAYS:
            self.way_select.addItem(self.tr(text), key)
        self.country_select = QComboBox()
        self.country_select.setToolTip(self.tr("国で絞り込み"))
        for w in (self.show_select, self.way_select, self.country_select):
            w.currentIndexChanged.connect(lambda _i: self.render())
            filters.addWidget(w)
        filter_row = QWidget()
        filter_row.setLayout(filters)
        layout.addWidget(filter_row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels([self.tr(c) for c in COLUMNS])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setStretchLastSection(True)
        self.tree.itemSelectionChanged.connect(self._chosen_changed)
        self.tree.itemDoubleClicked.connect(lambda _i, _c: self.zoom())
        self.tree.setMinimumHeight(160)
        layout.addWidget(self.tree, 1)
        self.empty = EmptyNote(self.tree)

        self.buttons: dict[str, QPushButton] = {}
        flow = FlowLayout()
        for key, text, tip, slot, checkable in [
            ("new", self.tr("新しい地域"), self.tr("地図に範囲を描いて新しい共有の関心地域。クリックで頂点、ダブルクリックか右クリックで確定（ドラッグなら四角）、Esc でやり直し"),
             self._new_mode, True),
            ("selection", self.tr("選択した地物から"), self.tr("作業中のレイヤーで選んだ面の地物の形から新しく作成"), self.from_selection, False),
            ("import", self.tr("取り込み…"), self.tr("ファイル（Shapefile・GeoJSON・KML・GeoPackage など）やプロジェクトのレイヤーの地物から、"
                                                  "地域をまとめて追加・更新（管理番号が同じ地域を更新）"), self.open_import, False),
            ("bulk", self.tr("一括編集…"), self.tr("選んだ地域（Ctrl・Shift + クリックで複数。カテゴリーの行はその下の地域すべて）の"
                                                 "カテゴリー・種類・国などをまとめて変更"), self.open_bulk, False),
            ("request", self.tr("撮像依頼…"), self.tr("選んだ地域（Ctrl・Shift + クリックで複数）の撮像依頼を作成。名前・範囲・チーム・"
                                                     "優先度は地域のもの。地域の形が直されたら依頼の範囲も合わせる"), self.make_requests, False),
            ("lists", self.tr("管理番号リストに追加…"), self.tr("選んだ地域（Ctrl・Shift + クリックで複数）を管理番号リストに追加"
                                                         "（画像カタログの範囲「管理番号リスト」で検索）"), self.add_chosen_to_list, False),
            ("zoom", self.tr("範囲へ移動"), self.tr("選んだ地域へ地図を移動（ダブルクリックでも）"), self.zoom, False),
            ("map", self.tr("地図に表示"), self.tr("関心地域を「共有の関心地域」のレイヤーとして地図に表示（次に QGIS を開いたときも）"),
             self._map_toggled, True),
            ("categories", self.tr("カテゴリー…"), self.tr("地域のカテゴリー（建物の用途も同じ）の一覧と追加・変更（全員が編集可能。メニュー「基礎情報」からも）"), self.open_categories, False),
            ("number", self.tr("付番…"), self.tr("管理番号のない行に番号を付ける（NA-000123 の形で、最大の番号の次から）"),
             self.number_blanks, False),
            ("kindEn", self.tr("種類の英語名をそろえる…"),
             self.tr("種類（英語）が設定ファイルの英語名と違う行を、設定の英語名にする（英語名のない種類・設定にない種類は空）"),
             self.align_kind_en, False),
            ("rules", self.tr("観測記録の属性ルールを動かす…"),
             self.tr("選んだ地域の中の観測記録を値を変えずに更新し、サーバーの属性ルール（記録の地名など）を計算し直す。"
                     "ArcGIS Pro などで形を直したとき用（MIKAGE で保存したときは自動）"), self.rerun_rules_chosen, False),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            if checkable:
                b.toggled.connect(lambda on, slot=slot: slot(on))
            else:
                b.clicked.connect(lambda _on=False, slot=slot: slot())
            self.buttons[key] = b
        # 「新しい地域」「範囲へ移動」 on the row, the rest in 「その他 ▾」 and the list's right-click
        # (tsudo 2026-12-01, 同時に出る UI を減らす).
        self.more = MoreMenu(self, [self.buttons[k] if k else None for k in
                                    ("selection", "import", None, "request", "lists", None, "map", "categories", "number", "kindEn", "rules")])
        # 「一括編集…」 on the row while several areas are chosen (tsudo 2026-12-07).
        for key in ("new", "zoom", "bulk"):
            flow.addWidget(self.buttons[key])
        flow.addWidget(self.more.button)
        self.more.add_to(self.tree, [self.buttons["zoom"], self.buttons["bulk"]])
        holder = QWidget()
        holder.setLayout(flow)
        layout.addWidget(holder)

        self._build_form()
        layout.addWidget(self.form)
        status_row = QHBoxLayout()
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        #: The drawing hint shown there now, "" for none (`_hint`).
        self._hinted = ""
        status_row.addWidget(self.status, 1)
        # 「元に戻す」 of the last 一括編集 (until the next save, 一括編集 or 最新を取得).
        self.bulk_undo_button = QPushButton(self.tr("元に戻す"))
        self.bulk_undo_button.setToolTip(self.tr("直前の一括編集の前の値に戻す"))
        self.bulk_undo_button.clicked.connect(lambda: self.bulk_undo())
        self.bulk_undo_button.hide()
        status_row.addWidget(self.bulk_undo_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(status_row)

        self.draw_tool = DrawTool(self.canvas, self._drawn)
        # 「部分を消す」: a click on the part.
        self.pick_tool = QgsMapToolEmitPoint(self.canvas)
        self.pick_tool.canvasClicked.connect(self._part_clicked)
        self.band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.band.setStrokeColor(QColor("#0ea5e9"))
        self.band.setFillColor(QColor(14, 165, 233, 40))
        self.band.setWidth(2)
        self.band.setLineStyle(Qt.PenStyle.DashLine)
        self.band.setZValue(955)

        project = QgsProject.instance()
        self._hooks = [(project.layersWillBeRemoved, self._layers_going), (project.readProject, self._project_changed),
                       (iface.newProjectCreated, self._project_changed), (self.canvas.mapToolSet, self._tool_changed)]
        for signal, slot in self._hooks:
            signal.connect(slot)
        book.changed.connect(self._book_changed)
        context.configChanged.connect(self._config_changed)
        self._config_changed()
        if self.wanted_on_map() and book.settings is not None:
            book.want()

    # ---- the form ------------------------------------------------------------------------------

    def _build_form(self) -> None:
        self.form = QGroupBox()
        outer = QVBoxLayout(self.form)
        # Tabs 基本・詳細 (tsudo 2026-12-01, 同時に出る UI を減らす, as 観測記録): opened on 基本; 「詳細 3」 says how
        # many are filled in there.
        self.form_tabs = QTabWidget()
        self.form_tabs.setDocumentMode(True)
        outer.addWidget(self.form_tabs)
        forms: dict[str, QFormLayout] = {}
        for key, name in (("basic", self.tr("基本")), ("detail", self.tr("詳細"))):
            page = QWidget()
            f = QFormLayout(page)
            f.setContentsMargins(0, 6, 0, 0)
            # In a narrow dock the field goes under its name (nothing cut off at the right).
            f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            forms[key] = f
            self.form_tabs.addTab(page, name)
        self.rows: dict[str, tuple[QLabel, QWidget]] = {}

        def row(role: str, label: str, widget: QWidget, tip: str = "") -> QWidget:
            text = QLabel(self.tr(label))
            if tip:
                text.setToolTip(tip)
                widget.setToolTip(tip)
            forms["detail" if role in DETAIL_ROLES else "basic"].addRow(text, widget)
            self.rows[role] = (text, widget)
            return widget

        self.name = row("name", "名前", QLineEdit(), self.tr("カード・地図・依頼に出る名前"))
        self.kana = row("kana", "よみがな", QLineEdit(), self.tr("ひらがな（並べ替えと検索に使う）"))
        self.alias = row("alias", "別名", QLineEdit(), self.tr("カンマ区切りでいくつでも（略称・旧名・英語の通称など。検索に使う）"))
        self.area_id = row("id", "管理番号", QLineEdit(), self.tr("組織の管理番号（依頼・記録との紐付けに使う。全体で重ならない）。空なら保存時に自動で付番"))
        self.area_id.setPlaceholderText(self.tr("空なら保存時に自動で付番（NA-000123）"))
        self.use = row("use", "用途", QComboBox())
        for u in AREA_USES:
            self.use.addItem(u, u)
            self.use.setItemData(self.use.count() - 1, self.tr(USE_TIPS[u]), Qt.ItemDataRole.ToolTipRole)
        # 種類: picked from the settings' list (tsudo 2026-12-05), its English beside it (written on saving).
        kind_row = QWidget()
        kind_layout = QHBoxLayout(kind_row)
        kind_layout.setContentsMargins(0, 0, 0, 0)
        self.kind = QComboBox()
        self.kind_en = plain_label(QLabel())
        theme.tint(self.kind_en, "color: #6b7280")
        self.kind_en.setToolTip(self.tr("種類（英語）。設定ファイルの英語名が保存で入る（なければ空）"))
        kind_layout.addWidget(self.kind, 1)
        kind_layout.addWidget(self.kind_en)
        row("kind", "種類", kind_row, self.tr("階層の管理（都道府県・市町村・港・施設など）。設定ファイルの namedAreas.kinds から選ぶ。"
                                             "通報の placeKinds にも使う"))
        self.category = row("category", "カテゴリー", QComboBox(), self.tr("地域のカテゴリー（「カテゴリー…」で追加・変更）"))
        country_row = QWidget()
        country_layout = QHBoxLayout(country_row)
        country_layout.setContentsMargins(0, 0, 0, 0)
        self.country = QComboBox()
        self.country.setEditable(True)
        self.country_button = QPushButton(self.tr("形から"))
        self.country_button.setToolTip(self.tr("形の中の点がある国を国のレイヤーから入力"))
        self.country_button.clicked.connect(lambda _on=False: self.country_from_shape())
        country_layout.addWidget(self.country, 1)
        country_layout.addWidget(self.country_button)
        row("country", "国", country_row, self.tr("国コード（国のレイヤーの COUNTRY_CODE）。1 地域に 1 つ"))
        self.parent_area = row("parent", "上位の地域", QComboBox(), self.tr("この地域を含む地域（その管理番号を入れる）。一覧の「上位の地域別」の木になる"))
        self.parent_area.setEditable(True)
        self.owner_group = row("ownerGroup", "担当チーム", QComboBox(), self.tr("この地域を受け持つチーム（地域から撮像依頼を出すときの既定）"))
        self.owner_group.setEditable(True)
        self.priority = row("priority", "重要度", QSpinBox(), self.tr("1（最も高い）〜1000。空なら依頼の既定と同じ 500"))
        self.priority.setRange(0, PRIORITY_MAX)
        self.priority.setSpecialValueText(self.tr("既定（{n}）").format(n=PRIORITY_DEFAULT))
        self.color = row("color", "色", QgsColorButton(), self.tr("地図とカードの色。なしならカテゴリーの色"))
        self.color.setAllowOpacity(False)
        self.color.setShowNoColor(True)
        self.color.setNoColorString(self.tr("カテゴリーの色"))
        self.active = row("active", "有効", QCheckBox(self.tr("使用中")), self.tr("外すと関心地域・地名のどちらにも使わない（行は残る）"))
        self.name_en = row("nameEn", "英語名", QLineEdit())
        self.memo = row("note", "メモ", QPlainTextEdit())
        self.memo.setMaximumHeight(60)
        shape_row = QWidget()
        shape_layout = QVBoxLayout(shape_row)
        shape_layout.setContentsMargins(0, 0, 0, 0)
        self.shape = plain_label(QLabel())
        self.redraw_button = QPushButton(self.tr("形を描き直す"))
        self.redraw_button.setCheckable(True)
        self.redraw_button.setToolTip(self.tr("地図に多角形を描き直す（保存で決まる）"))
        self.redraw_button.toggled.connect(lambda on: self._use_tool("redraw" if on else None))
        self.add_part_button = QPushButton(self.tr("部分を追加"))
        self.add_part_button.setCheckable(True)
        self.add_part_button.setToolTip(self.tr("離れた位置に多角形を描いて、この地域の部分として追加（重なる部分は 1 つに結合。保存で確定）"))
        self.add_part_button.toggled.connect(lambda on: self._use_tool("add" if on else None))
        self.remove_part_button = QPushButton(self.tr("部分を削除"))
        self.remove_part_button.setCheckable(True)
        self.remove_part_button.setToolTip(self.tr("地図で削除する部分をクリック（部分が 2 つ以上のとき。保存で確定）"))
        self.remove_part_button.toggled.connect(lambda on: self._use_tool("remove" if on else None))
        self.reselect_button = QPushButton(self.tr("選択した地物から"))
        self.reselect_button.setToolTip(self.tr("作業中のレイヤーで選んだ面の地物の形にする（いくつか選べば全部を部分に。保存で決まる）"))
        self.reselect_button.clicked.connect(lambda _on=False: self.shape_from_selection())
        self.vertex_button = QPushButton(self.tr("頂点を編集"))
        self.vertex_button.setCheckable(True)
        self.vertex_button.setToolTip(self.tr("QGIS の頂点ツールで頂点を移動・追加・削除。終わったらもう一度押す（保存でも確定）"))
        self.vertex_button.toggled.connect(self._vertex_mode)
        shape_layout.addWidget(self.shape)
        shape_buttons = FlowLayout()
        for b in (self.redraw_button, self.add_part_button, self.remove_part_button, self.reselect_button, self.vertex_button):
            shape_buttons.addWidget(b)
        shape_layout.addLayout(shape_buttons)
        row("shape", "形", shape_row)
        for w in (self.name, self.kana, self.alias, self.area_id, self.name_en):
            w.textEdited.connect(lambda _t: self._form_edited())
        self.name.returnPressed.connect(self.save)
        for w in (self.use, self.kind, self.category):
            w.currentIndexChanged.connect(lambda _i: self._form_edited())
        for w in (self.country, self.parent_area, self.owner_group):
            w.editTextChanged.connect(lambda _t: self._form_edited())
            w.currentIndexChanged.connect(lambda _i: self._form_edited())
        self.priority.valueChanged.connect(lambda _v: self._form_edited())
        self.color.colorChanged.connect(lambda _c: self._form_edited())
        self.active.toggled.connect(lambda _on: self._form_edited())
        self.memo.textChanged.connect(self._form_edited)
        # 組織 (組織台帳, 2026-11-30): the organisations of the area (拠点・管理・使用), saved at once (not with 「保存」).
        self.org_label = QLabel(self.tr("組織"))
        self.org_field = OrgField(lambda: self.organizations(),
                                  add_tip=self.tr("この地域を組織に紐付ける（拠点・管理・使用など。すぐ保存）"))
        forms["detail"].addRow(self.org_label, self.org_field)
        self.org_label.hide()
        actions = QHBoxLayout()
        self.problem = plain_label(QLabel())
        theme.tint(self.problem, "color: #b91c1c")
        self.problem.setWordWrap(True)
        self.save_button = QPushButton(self.tr("保存"))
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(lambda _on=False: self.save())
        self.cancel_button = QPushButton(self.tr("取消"))
        self.cancel_button.setToolTip(self.tr("新しいものは破棄、選択したものは保存した状態に戻す"))
        self.cancel_button.clicked.connect(lambda _on=False: self.cancel())
        actions.addWidget(self.problem, 1)
        actions.addWidget(self.save_button)
        actions.addWidget(self.cancel_button)
        outer.addLayout(actions)
        self.form.setVisible(False)

    def _fill_choices(self) -> None:
        """The form's lists: kinds (the settings'), categories, countries, areas and groups as read."""
        areas = self.book.areas or []
        self.kind.blockSignals(True)
        chosen = self.kind.currentData()
        self.kind.clear()
        self.kind.addItem(self.tr("（なし）"), "")
        s = self.settings
        for k in (s.kinds if s is not None else ()):
            self.kind.addItem(k.name, k.name)
            if k.en:
                self.kind.setItemData(self.kind.count() - 1, k.en, Qt.ItemDataRole.ToolTipRole)
        self._show_kind(chosen or "")
        self.kind.blockSignals(False)
        text = self.owner_group.currentText()
        self.owner_group.blockSignals(True)
        self.owner_group.clear()
        self.owner_group.addItem("")
        self.owner_group.addItems(sorted({*(a.owner_group for a in areas if a.owner_group), *self.group_names}))
        self.owner_group.setEditText(text)
        self.owner_group.blockSignals(False)
        self.category.blockSignals(True)
        chosen = self.category.currentData()
        self.category.clear()
        self.category.addItem(self.tr("（なし）"), "")
        for depth, c in category_tree(self.book.categories):
            self.category.addItem("　" * depth + c.name + ("" if c.active else self.tr("（停止）")), c.id)
        self._show_category(chosen or "")
        self.category.blockSignals(False)
        self.country.blockSignals(True)
        text = self.country.currentText()
        self.country.clear()
        self.country.addItem("", "")
        for code, name in (self.book.list.countries if self.book.list is not None else []):
            self.country.addItem(f"{code} {name}" if name != code else code, code)
        self.country.setEditText(text)
        self.country.blockSignals(False)
        self.parent_area.blockSignals(True)
        text = self.parent_area.currentText()
        self.parent_area.clear()
        self.parent_area.addItem("", "")
        for a in areas:
            if a.id:
                self.parent_area.addItem(f"{a.id} {a.name}", a.id)
        completer = QCompleter(self.parent_area.model(), self.parent_area)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.parent_area.setCompleter(completer)
        self.parent_area.setEditText(text)
        self.parent_area.blockSignals(False)

    @staticmethod
    def _code(combo: QComboBox) -> str:
        """The value of an editable list: the chosen item's, or the first word typed (an id or a code)."""
        text = combo.currentText().strip()
        i = combo.findText(text)
        if i >= 0 and combo.itemData(i) is not None:
            return str(combo.itemData(i))
        return text.split()[0] if text else ""

    def _show_category(self, value: str) -> None:
        """Chooses the category `value`; one not in the table is kept as 「X（カテゴリーの表になし）」 (never emptied unasked)."""
        if value and self.category.findData(value) < 0:
            self.category.addItem(self.tr("{id}（カテゴリーの表になし）").format(id=value), value)
        self.category.setCurrentIndex(max(0, self.category.findData(value)))

    def _show_kind(self, value: str) -> None:
        """Chooses the 種類 `value`; one not in the settings' list is kept as 「X（設定にない）」 (saved as it is when not changed)."""
        i = self.kind.findData(value)
        if i < 0:
            self.kind.addItem(self.tr("{k}（設定になし）").format(k=value), value)
            i = self.kind.count() - 1
        self.kind.setCurrentIndex(i)
        self._show_kind_en()

    def _show_kind_en(self) -> None:
        """The chosen 種類's English as saving writes it (the settings'; nothing for one without)."""
        s = self.settings
        self.kind_en.setText(s.kind_en(self.kind.currentData() or "") if s is not None else "")

    @staticmethod
    def _show_code(combo: QComboBox, value: str) -> None:
        i = combo.findData(value) if value else 0
        if i >= 0:
            combo.setCurrentIndex(i)
            combo.setEditText(combo.itemText(i))
        else:
            combo.setEditText(value)

    def _fill(self, area: OrgArea, shape_changed: bool = False) -> None:
        if self.draft is None or area.key != self.draft.key:
            self.saved_text = ""
            self.form_tabs.setCurrentIndex(0)
            if self._tool_for in ("redraw", "add", "remove"):
                self._use_tool(None)  # the tool was for the area in the form before
        self.draft, self._opened = area, area
        self.shape_changed = shape_changed
        saved = area.oid is not None
        self.form.setTitle(self.tr("「{name}」の編集").format(name=area.name) if saved else self.tr("新しい共有の関心地域"))
        widgets = (self.name, self.kana, self.alias, self.area_id, self.use, self.kind, self.category, self.country, self.parent_area,
                   self.owner_group, self.priority, self.color, self.active, self.name_en, self.memo)
        for w in widgets:
            w.blockSignals(True)
        self.name.setText(area.name)
        self.kana.setText(area.kana)
        self.alias.setText(alias_text(area.aliases))
        self.area_id.setText(area.id)
        self.use.setCurrentIndex(max(0, self.use.findData(area.use)))
        self._show_kind(area.kind)
        self._show_category(area.category)
        self._show_code(self.country, area.country)
        self._show_code(self.parent_area, area.parent)
        self.owner_group.setEditText(area.owner_group)
        self.priority.setValue(area.priority or 0)
        if area.color and QColor(area.color).isValid():
            self.color.setColor(QColor(area.color))
        else:
            self.color.setToNoColor()
        self.active.setChecked(area.active)
        self.name_en.setText(area.name_en)
        self.memo.setPlainText(area.note)
        for w in widgets:
            w.blockSignals(False)
        self.problem.setText("")
        self._render_org(area)
        self._count_detail()
        self._show_shape()
        self._update_buttons()
        if not saved:
            self.reveal(self.form)
            self.name.setFocus()

    def _read_form(self) -> Optional[OrgArea]:
        d = self.draft
        if d is None:
            return None
        colour = self.color.color()
        return replace(
            d, name=self.name.text().strip(), kana=self.kana.text().strip(), aliases=aliases_of(self.alias.text()),
            id=self.area_id.text().strip(), use=self.use.currentData() or USE_PLACE, kind=self.kind.currentData() or "",
            category=self.category.currentData() or "", country=self._code(self.country), parent=self._code(self.parent_area),
            owner_group=self.owner_group.currentText().strip(), priority=self.priority.value() or None,
            color=colour.name() if colour.isValid() and colour.alpha() > 0 else "", active=self.active.isChecked(),
            name_en=self.name_en.text().strip(), note=self.memo.toPlainText().strip())

    def _form_edited(self) -> None:
        if self.draft is None:
            return
        self.draft = self._read_form()
        self.problem.setText("")
        self._show_kind_en()
        self._count_detail()
        self._update_buttons()

    def _count_detail(self) -> None:
        """「詳細」 named with how many are filled in there (the inactive switch counts when off)."""
        n = sum(bool(t) for t in (self.alias.text().strip(), self.area_id.text().strip(), self.parent_area.currentText().strip(),
                                  self.owner_group.currentText().strip(), self.name_en.text().strip(),
                                  self.memo.toPlainText().strip()))
        colour = self.color.color()
        n += (self.priority.value() > 0) + (colour.isValid() and colour.alpha() > 0) + (not self.active.isChecked())
        self.form_tabs.setTabText(1, self.tr("詳細 {n}").format(n=n) if n else self.tr("詳細"))

    def _clear_form(self) -> None:
        self._end_vertex_edit(keep=False)
        self.draft = None
        self.saved_text = ""
        self.shape_changed = False
        self._use_tool(None)
        self._show_shape()
        self._update_buttons()

    def _changed(self) -> bool:
        d = self.draft
        if d is None:
            return False
        if self._vertices_edited():
            return True  # 「保存」 takes the copy's shape (it said 「保存でも確定」 but stayed grey, tsudo 2026-12-02)
        saved = self.book.find(d.key) if d.oid is not None else None
        if saved is None:
            return True
        return self.shape_changed or not _same(d, saved)

    def _show_shape(self, shown: bool = False) -> None:
        """The form's shape as a dashed line on the map, while the tab is in view (`shown`: it is being brought up)."""
        d = self.draft
        self.shape.setText(self.tr(d.shape_text()) if d is not None else "")
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if not (shown or self.isVisible()):
            return
        if d is None or not d.has_shape or (not self.shape_changed and layer_of() is not None and d.is_interest):
            return
        g = geometry_of(d)
        if g is None:
            return
        g = QgsGeometry(g)
        g.transform(from_wgs84(self.canvas.mapSettings().destinationCrs()))
        self.band.setToGeometry(g, None)

    # ---- state ---------------------------------------------------------------------------------

    @property
    def settings(self):
        return self.book.settings

    def say(self, text: str) -> None:
        self.status.setText(text)

    def editable(self) -> bool:
        lst = self.book.list
        return self.settings is not None and lst is not None and lst.editable

    @staticmethod
    def wanted_on_map() -> bool:
        return qsettings.value(ON_MAP_KEY, False, type=bool)

    def chosen(self) -> list[OrgArea]:
        out = []
        for item in self.tree.selectedItems():
            key = item.data(0, Qt.ItemDataRole.UserRole)
            a = self.book.find(key) if key else None
            if a is not None and a not in out:
                out.append(a)
        return out

    def choose(self, key: str) -> None:
        it = self._items.get(key)
        if it is not None:
            self.tree.setCurrentItem(it)
            self.tree.scrollToItem(it)

    def _config_changed(self) -> None:
        s = self.settings
        if s is None:
            self.note.setText(self.tr("共有の関心地域は使用不可（管理者に連絡: namedAreas）［E703］"))
        else:
            self._note()
        self._unchoose()
        self._clear_form()
        self.render()
        if s is not None and self.isVisible():
            self.book.want()

    def _note(self) -> None:
        s, lst = self.settings, self.book.list
        if s is None:
            return
        parts = [self.tr("共有の関心地域（地名のレイヤーに保存。全員が編集可能）") if s.own
                 else self.tr("地名のレイヤー（通報の設定 alertReports.namedAreas）を共有の関心地域として使用")]
        if lst is not None:
            missing = lst.missing(s.areas.fields, ORG_ROLES)
            if missing:
                parts.append(self.tr("地名のレイヤーに {f} がないので、その入力欄は出さない（管理者に連絡: 地名のレイヤーに項目を追加）").format(
                    f="・".join(missing)))
            if not lst.editable:
                parts.append(self.tr("地名のレイヤーがマップサービスなので変更不可（管理者に連絡: namedAreas に …/FeatureServer/<n>）"))
            if s.categories is None:
                parts.append(self.tr("カテゴリーの表なし（管理者に連絡: namedAreas.categories）"))
            elif lst.category_failure:
                parts.append(self.tr("カテゴリーは取得不可: {m}").format(m=lst.category_failure))
        self.note.setText("。".join(parts))

    def shown_now(self) -> None:
        """The tab came into view: read when not read yet; the chosen areas and the form's shape on the map again."""
        self._ledger_asked = False
        self.book.want()
        self._want_groups()
        self.render()
        marked = self._marked()
        if marked:
            select_on_map(marked)
        self._show_shape(shown=True)

    def hidden_now(self) -> None:
        """
        The tab out of view (the other tab chosen or the dock closed): the
        tab's map tools let go and its marks taken off the map (the chosen
        areas' selection, when it is still theirs, and the form's shape); the
        form and the list's choice stay for when it is shown again. 「頂点を編集」
        goes on (its copy is a layer of its own).
        """
        self._use_tool(None)
        unselect_on_map(self._marked())
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)

    def _marked(self) -> list[str]:
        """The areas selected on the map: the list's choice; nothing chosen, the saved area in the form (its row hidden by the narrowing)."""
        if self._chosen_keys:
            return list(self._chosen_keys)
        saved = self._saved(self.draft)
        return [saved.key] if saved is not None else []

    def _mark_on_map(self) -> None:
        """The chosen areas selected on 「共有の関心地域」, while the tab is in view."""
        if self.isVisible():
            select_on_map(self._marked())

    def _book_changed(self) -> None:
        if self.draft is not None and self.draft.oid is not None and self.book.areas is not None and self._saved(self.draft) is None:
            self._clear_form()  # gone meanwhile (found by its object id: its 管理番号 may be the one being typed)
        self._note()
        self._fill_choices()
        now = self._saved(self.draft)
        if (now is not None and self._opened is not None and not self.shape_changed and not self._vertices_edited()
                and _same(self.draft, self._opened) and not _same(now, self._opened)):
            # Changed elsewhere, nothing typed here: as it is now.
            self._fill(replace(now, rings=now.rings if now.rings is not None else self.draft.rings))
        self.render()
        self._place_layer(True)

    def _want_groups(self) -> None:
        """The 依頼グループ names, as hints for 担当グループ (read once; a failure only leaves no hints)."""
        if self._groups_asked:
            return
        store = next((s for s in self.context.config.request_stores if s.groups), None)
        if store is None:
            return
        self._groups_asked = True
        from ..core.request.api import load_groups

        client, token = self.context.esri(), None

        def work(_task):
            return [g.name for g in load_groups(client, store.groups, store.group_fields, token) if g.active]

        def done(names) -> None:
            self.group_names = list(names)
            self._fill_choices()

        run_task(self.tr("チームの取得"), work, done, lambda _m: None)

    # ---- the list ------------------------------------------------------------------------------

    def _wanted(self, a: OrgArea, show: str, country: str) -> bool:
        if show == SHOW_INTEREST and not a.is_interest:
            return False
        if show == SHOW_PLACE and not a.is_place:
            return False
        if country and a.country.casefold() != country.casefold():
            return False
        return a.matches(self.search.text())

    def _fill_countries(self) -> None:
        codes = sorted({a.country for a in self.book.areas or [] if a.country})
        names = dict(self.book.list.countries) if self.book.list is not None else {}
        now = self.country_select.currentData()
        self.country_select.blockSignals(True)
        self.country_select.clear()
        self.country_select.addItem(self.tr("すべての国"), "")
        for c in codes:
            self.country_select.addItem(f"{c} {names[c]}" if c in names and names[c] != c else c, c)
        self.country_select.setCurrentIndex(max(0, self.country_select.findData(now)))
        self.country_select.blockSignals(False)

    def render(self) -> None:
        book = self.book
        # The list's choice chosen again, also rows the narrowing hid a moment ago (nothing chosen: the saved area in the
        # form, so its row comes back chosen; tsudo 2026-12-05 「選択が残る」: the form and the map kept it, the list not).
        self._chosen_keys = [k for k in self._chosen_keys if book.find(k) is not None]
        keep = set(self._marked())
        keep_categories = {it.data(0, CATEGORY_ROLE) for it in self.tree.selectedItems() if it.data(0, CATEGORY_ROLE) is not None}
        self._fill_countries()
        show, way, country = self.show_select.currentData(), self.way_select.currentData(), self.country_select.currentData() or ""
        self.shown = [a for a in book.areas or [] if self._wanted(a, show, country)]
        names = category_names(book.categories)
        countries = dict(book.list.countries) if book.list is not None else {}
        self._items = {}
        links = self.links()
        self.tree.setColumnHidden(_REQUESTS, links is None)
        self.tree.blockSignals(True)
        self.tree.clear()
        grey = QBrush(QColor("#6b7280"))

        def area_item(a: OrgArea) -> QTreeWidgetItem:
            count = links_of(links, a.id) if links is not None and a.id else None
            cells = [a.name, a.id or self.tr("（未付番）"), a.use, names.get(a.category.casefold(), a.category), a.country, a.kind,
                     a.owner_group, str(a.priority) if a.priority else "", count.text() if count is not None and count.total else "",
                     _local(a.updated_at)]
            it = QTreeWidgetItem(cells)
            if count is not None and count.total:
                it.setToolTip(_REQUESTS, self.tr("有効な依頼 {a} 件・全部で {t} 件（うち地域の形に合わせる {f} 件）").format(
                    a=count.active, t=count.total, f=count.following))
            it.setData(0, Qt.ItemDataRole.UserRole, a.key)
            colour = QColor(book.color(a))
            if colour.isValid():
                it.setIcon(0, _swatch(colour))
            tips = [a.name, *(t for t in (a.kana, alias_text(a.aliases)) if t)]
            if a.note:
                tips.append(a.note)
            if a.updated_by:
                tips.append(self.tr("更新: {who} {when}").format(who=a.updated_by, when=_local(a.updated_at)))
            it.setToolTip(0, plain_tip("\n".join(tips)))
            if a.country in countries:
                it.setToolTip(4, plain_tip(countries[a.country]))
            if not a.active:
                for c in range(len(COLUMNS)):
                    it.setForeground(c, grey)
                it.setToolTip(0, plain_tip(self.tr("停止中") + "\n" + "\n".join(tips)))
            self._items[a.key] = it
            return it

        bold = QFont()
        bold.setBold(True)
        if way == BY_CATEGORY:
            # Each area under its 上位の地域 when that one is shown too, whatever its own category (tsudo 2026-12-03
            # 「上位の共有の関心地域があるとき、そのツリーぶら下がりとして関心地域をだせないかな」): the top ones by their category,
            # the category's count the areas under it with those hanging from them.
            known = {c.id.casefold() for c in book.categories}
            tops: list[tuple[OrgArea, list[tuple[int, OrgArea]]]] = []
            for depth, a in area_tree(self.shown):
                if depth == 0:
                    tops.append((a, []))
                else:
                    tops[-1][1].append((depth, a))
            by: dict[str, list[tuple[OrgArea, list[tuple[int, OrgArea]]]]] = {}
            for a, below in tops:
                by.setdefault(a.category.casefold() if a.category.casefold() in known else "", []).append((a, below))

            def add_with_below(node: QTreeWidgetItem, a: OrgArea, below: list[tuple[int, OrgArea]]) -> None:
                stack = [area_item(a)]
                node.addChild(stack[0])
                for depth, child in below:
                    del stack[depth:]
                    it = area_item(child)
                    stack[-1].addChild(it)
                    stack.append(it)
            nodes: dict[str, QTreeWidgetItem] = {}
            tree = category_tree(book.categories)
            counts: dict[str, int] = {}
            parents = {c.id.casefold(): c.parent.casefold() for c in book.categories}
            for key, areas in by.items():
                k, seen = key, set()
                n = sum(1 + len(below) for _a, below in areas)
                while k and k not in seen:
                    seen.add(k)
                    counts[k] = counts.get(k, 0) + n
                    k = parents.get(k, "")
            for depth, c in tree:
                k = c.id.casefold()
                if not counts.get(k):
                    continue
                node = QTreeWidgetItem([f"{c.name}（{counts[k]}）"])
                node.setData(0, CATEGORY_ROLE, k)
                node.setFont(0, bold)
                if c.color:
                    node.setIcon(0, _swatch(QColor(c.color)))
                p = parents.get(k, "")
                (nodes[p].addChild(node) if p in nodes else self.tree.addTopLevelItem(node))
                nodes[k] = node
            for k, node in nodes.items():  # the categories under a category first, then its areas
                for a, below in by.get(k, []):
                    add_with_below(node, a, below)
                node.setSelected(k in keep_categories)
            if by.get(""):
                node = QTreeWidgetItem([self.tr("（カテゴリーなし）（{n}）").format(n=sum(1 + len(b) for _a, b in by[""]))])
                node.setData(0, CATEGORY_ROLE, "")
                node.setFont(0, bold)
                self.tree.addTopLevelItem(node)
                node.setSelected("" in keep_categories)
                for a, below in by[""]:
                    add_with_below(node, a, below)
            self.tree.expandAll()
        elif way == BY_PARENT:
            stack: list[QTreeWidgetItem] = []
            for depth, a in area_tree(self.shown):  # in a loop of parents: at the top
                it = area_item(a)
                del stack[depth:]
                (stack[-1].addChild(it) if depth and stack else self.tree.addTopLevelItem(it))
                stack.append(it)
            self.tree.expandAll()
        else:
            for a in self.shown:
                self.tree.addTopLevelItem(area_item(a))
        for key in keep:
            if key in self._items:
                self._items[key].setSelected(True)
        self.tree.blockSignals(False)
        if book.settings is None:
            self.say("")
        elif book.loading:
            self.say(self.tr("取得中…"))
        elif book.list is None and book.failure:
            self.say(self.tr("取得に失敗: {m}").format(m=book.failure))
        elif book.list is not None and not self._saving:
            interest = sum(1 for a in book.areas if a.is_interest)
            counts = self.tr("表示 {n} 件（関心地域 {i} 件・地名のレイヤー全体 {all} 件）").format(n=len(self.shown), i=interest, all=len(book.areas))
            self.say("。".join(t for t in (self.saved_text, counts) if t))
        self.empty.say(self._why_empty(show, country))
        self._update_buttons()

    def _why_empty(self, show: str, country: str) -> str:
        book = self.book
        kinds = self.tr("表示「{s}」").format(s=self.show_select.currentText()) if show != SHOW_ALL else ""
        none = self.tr("地域の登録なし（「新しい地域」「取り込み…」で登録）") if self.editable() else ""
        return why_empty(self.tr("地域"), missing=self.tr("共有の関心地域は使用不可（管理者に連絡）") if book.settings is None else "",
                         read=book.list is not None, loading=book.loading, failure=book.failure, total=len(book.areas or []),
                         narrowed=(kinds, self.tr("国 {c}").format(c=country) if country else "", quoted(self.search.text())), none=none)

    def _update_buttons(self) -> None:
        s = self.settings
        ready = s is not None and self.book.list is not None
        editing = ready and self.editable()
        chosen = self.chosen()
        idle = not self._saving
        for key in ("new", "selection"):
            self.buttons[key].setVisible(editing or not ready)
            self.buttons[key].setEnabled(editing and idle)
        targets = len(self.bulk_targets())
        self.buttons["zoom"].setEnabled(bool(targets) or (self.draft is not None and self.draft.has_shape))
        self.buttons["import"].setVisible(editing or not ready)
        self.buttons["import"].setEnabled(editing and idle)
        targets = targets if editing else 0
        self.buttons["bulk"].setVisible(editing and targets >= 2)
        self.buttons["bulk"].setText(self.tr("一括編集（{n} 件）…").format(n=targets))
        self.buttons["bulk"].setEnabled(idle and not self._bulk_running and not self._editing_vertices())
        self.bulk_undo_button.setVisible(self.bulk_result is not None)
        self.bulk_undo_button.setEnabled(not self._bulk_running)
        port = self.requests()
        self.buttons["request"].setVisible(port is not None and port.store is not None)
        self.buttons["request"].setEnabled(bool(chosen) and idle)
        self.buttons["lists"].setVisible(self.add_to_area_list is not None and s is not None and s.lists is not None)
        self.buttons["lists"].setEnabled(bool(chosen))
        self.buttons["rules"].setVisible(ready and bool(self.book.rule_stores()))
        self.buttons["rules"].setEnabled(bool(targets) and idle and not self._rules_running)
        # 管理番号: not changed while requests are linked to the area (they find it by it).
        linked = self._linked(self.draft)
        self.area_id.setEnabled(not linked)
        self.area_id.setToolTip(self.tr("撮像依頼 {n} 件がつながっているので変更不可").format(n=linked) if linked
                                else self.tr("組織の管理番号（依頼・記録との紐付けに使う。全体で重ならない）。空なら保存時に自動で付番"))
        self.buttons["map"].setEnabled(s is not None)
        self.buttons["map"].blockSignals(True)
        self.buttons["map"].setChecked(layer_of() is not None)
        self.buttons["map"].blockSignals(False)
        self.buttons["categories"].setEnabled(ready and s.categories is not None)
        blanks = blank_count(self.book.areas or []) if ready and "id" in s.areas.fields and s.areas.fields["id"] in self.book.list.fields else 0
        self.buttons["number"].setVisible(editing and blanks > 0)
        self.buttons["number"].setText(self.tr("管理番号のない {n} 件に付番…").format(n=blanks))
        self.buttons["number"].setEnabled(idle)
        differ = (len(kind_en_differs(self.book.areas or [], s))
                  if ready and all(r in s.areas.fields and s.areas.fields[r] in self.book.list.fields for r in ("kind", "kindEn")) else 0)
        self.buttons["kindEn"].setVisible(editing and differ > 0)
        self.buttons["kindEn"].setText(self.tr("種類の英語名をそろえる（{n} 件）…").format(n=differ))
        self.buttons["kindEn"].setEnabled(idle)
        self.reload_button.setEnabled(s is not None and not self.book.loading)
        self.form.setVisible(self.draft is not None)
        if self.book.list is not None and s is not None:
            have = self.book.list.fields
            for role, (label, widget) in self.rows.items():
                on = role in ("shape",) or (role in s.areas.fields and s.areas.fields[role] in have)
                if role == "kind":
                    on = on and bool(s.kinds)  # 種類 is picked from the settings' list only
                label.setVisible(on)
                widget.setVisible(on)
        self.save_button.setVisible(editing)
        self.save_button.setEnabled(self.draft is not None and idle and self._changed())
        for b in (self.redraw_button, self.add_part_button, self.remove_part_button, self.reselect_button, self.vertex_button):
            b.setVisible(editing)
            b.setEnabled(self.draft is not None and idle)
        self.add_part_button.setEnabled(self.add_part_button.isEnabled() and self.draft.has_shape)
        self.remove_part_button.setEnabled(self.remove_part_button.isEnabled() and len(polygons_of(self.draft.rings or [])) > 1)
        self.country_button.setVisible(editing and s is not None and s.countries is not None)
        self.country_button.setEnabled(self.draft is not None and self.draft.has_shape and idle)

    def _render_org(self, area: Optional[OrgArea]) -> None:
        """The area's 「組織」: shown for a saved area with its 管理番号 and the ledger's links."""
        shown = self.org_field.usable() and area is not None and area.oid is not None and bool(area.id)
        self.org_label.setVisible(shown)
        if shown:
            self.org_field.set_item(NAMED_AREA, area.id, area.name)
        else:
            self.org_field.setVisible(False)

    def _chosen_changed(self) -> None:
        chosen = self.chosen()
        self._chosen_keys = [a.key for a in chosen]
        if self._editing_vertices():
            # The form stays on the area being edited (its copy is not dropped by a click in the list).
            if self.draft is not None and any(a.key != self.draft.key for a in chosen):
                self.say(self.tr("「{name}」の頂点を編集中。ほかの地域は「頂点を編集」をもう一度押して（または保存して）から選ぶ")
                         .format(name=self.draft.name or self.tr("新しい地域")))
        elif len(chosen) == 1:
            self._fill(replace(chosen[0]))
        elif self.draft is not None and self.draft.oid is not None and not chosen:
            self._clear_form()
        self._mark_on_map()
        self._update_buttons()

    def _unchoose(self) -> None:
        """Nothing chosen in the list (also no row the narrowing hides)."""
        self._chosen_keys = []
        self.tree.clearSelection()

    # ---- 撮像依頼 (the requests made from the areas) ------------------------------------------------

    #: The 「撮像依頼」 dock (ui/ports.RequestsPort, None without it): features/images.py sets it.
    requests: Callable[[], Optional[object]] = staticmethod(lambda: None)
    #: 組織台帳 (ui/ports.OrganizationsPort, None without it): features/images.py sets it.
    organizations: Callable[[], Optional[object]] = staticmethod(lambda: None)
    #: 「管理番号リストに追加…」: the 管理番号 of the areas chosen added to a list (features/images.py sets it).
    add_to_area_list: Optional[Callable[[list], None]] = None

    def add_chosen_to_list(self) -> None:
        """「管理番号リストに追加…」: the chosen areas (those with a 管理番号) added to a list asked for."""
        chosen = self.chosen()
        if self.add_to_area_list is None or not chosen:
            return
        unnumbered = [a.name for a in chosen if not a.id]
        if unnumbered:
            self.say(self.tr("管理番号のない地域は先に付番（{names}）").format(names="、".join(unnumbered[:3])))
        ids = [a.id for a in chosen if a.id]
        if ids:
            self.add_to_area_list(ids)

    def links(self) -> Optional[dict]:
        """Each area's requests (core/request/area_link.AreaLinks by 管理番号), None while the ledger is not read or there is none."""
        port = self.requests()
        if port is None or port.store is None:
            return None
        if not port.loaded:
            if self.isVisible() and not self._ledger_asked:
                self._ledger_asked = True
                port.reload()
            return None
        return area_links(port.requests)

    def _linked(self, area: Optional[OrgArea]) -> int:
        """How many requests are linked to a saved area (by its 管理番号 as saved)."""
        saved = self._saved(area)
        if saved is None:
            return 0
        area_id = saved.id
        links = self.links() if area_id else None
        return links_of(links, area_id).total if links is not None else 0

    def _saved(self, area: Optional[OrgArea]) -> Optional[OrgArea]:
        """The area as read (by its object id: its 管理番号 may be the one being changed)."""
        if area is None or area.oid is None:
            return None
        return next((a for a in self.book.areas or [] if a.oid == area.oid), None)

    def requests_read(self) -> None:
        """The ledger was read in 撮像依頼: each area's requests counted again."""
        try:
            if self.book.list is not None:
                self.render()
        except RuntimeError:  # the panel is gone
            pass

    def make_requests(self):
        """「撮像依頼…」: the chosen areas' requests in the 「撮像依頼」 form (one each)."""
        port = self.requests()
        chosen = [a for a in self.chosen() if a.active]
        if port is None or not chosen:
            if self.chosen() and not chosen:
                self.say(self.tr("停止中の地域からは依頼を作らない"))
            return None
        unnumbered = [a.name for a in chosen if not a.id]
        if unnumbered:
            self.say(self.tr("管理番号のない地域は先に付番（{names}）").format(names="、".join(unnumbered[:3])))
            return None
        return port.requests_from_areas(chosen)

    # ---- 取り込み・一括編集 (tsudo 2026-12-07) ----------------------------------------------------------

    def open_import(self) -> None:
        """「取り込み…」: the window (one, kept while open; its lists as read now), once the rows are read."""
        if self.settings is None:
            return
        if self.book.list is None:
            self.say(self.tr("取得中…"))
            self.book.when_read(self.open_import)
            return
        from .area_import_dialog import AreaImportDialog

        d = self.import_dialog
        if d is None or sip.isdeleted(d):
            d = self.import_dialog = AreaImportDialog(self, self.window())
        if not d.isVisible():
            d.reset()
        d.show()
        d.raise_()
        d.activateWindow()

    def imported(self, result) -> None:
        """A 取り込み saved (the rows read again): said, the areas chosen, the requests of the areas whose shape changed made to follow."""
        self._forget_bulk()
        text = result.text()
        if not self._changed() and not self._editing_vertices():
            self.choose_keys([a.key for a in result.added + result.updated])
        # (After the choice: one area chosen fills the form, which forgets what was said.)
        self.saved_text = text
        self.render()
        self._follow(result.moved, text)
        self._rerun_rules(result.changes, text)

    def import_undone(self, result) -> None:
        """
        「今回の取り込みを取り消し」 done: said, the requests of the areas whose
        shape went back made to follow again, their records' rules run again.
        """
        self._forget_bulk()
        text = self.tr("今回の取り込みを取り消し")
        self.saved_text = text
        self.render()
        self._follow(result.moved, text)
        self._rerun_rules([c.undone() for c in result.changes], text)

    def _follow(self, ids, text: str) -> None:
        """地域の形に合わせる: the requests linked to these areas (管理番号) follow their shapes; said after `text`."""
        port = self.requests()
        if ids and port is not None and getattr(port, "store", None) is not None:
            port.follow_area(list(ids), lambda result: self._followed(text, result))

    def choose_keys(self, keys) -> None:
        """These areas chosen in the list (those shown), as a person would."""
        self.tree.blockSignals(True)
        self.tree.clearSelection()
        first = None
        for key in keys:
            it = self._items.get(key)
            if it is not None:
                it.setSelected(True)
                first = first or it
        self.tree.blockSignals(False)
        if first is not None:
            self.tree.scrollToItem(first)
        self._chosen_changed()

    def bulk_targets(self) -> list[OrgArea]:
        """The areas 一括編集 changes: those chosen, and every area under a category's row chosen (shown ones), each once."""
        out: list[OrgArea] = []
        seen: set[str] = set()

        def add(item: QTreeWidgetItem, under: bool) -> None:
            key = item.data(0, Qt.ItemDataRole.UserRole)
            a = self.book.find(key) if key else None
            if a is not None and a.key not in seen:
                seen.add(a.key)
                out.append(a)
            if under:
                for i in range(item.childCount()):
                    add(item.child(i), True)

        for item in self.tree.selectedItems():
            add(item, not item.data(0, Qt.ItemDataRole.UserRole))
        return out

    def open_bulk(self) -> None:
        """「一括編集（n 件）…」: what to set on the areas asked for, then confirmed and saved."""
        from ..core.area_bulk import ITEMS as BULK_ITEMS
        from .area_bulk_dialog import AreaBulkDialog

        s, lst, targets = self.settings, self.book.list, self.bulk_targets()
        if s is None or lst is None or len(targets) < 2 or self._bulk_running or self._saving:
            return
        roles = [r for r, _l in BULK_ITEMS if r in s.areas.fields and s.areas.fields[r] in lst.fields]
        d = AreaBulkDialog(len(targets), roles, kinds=s.kind_names(), categories=self.book.categories, countries=self.book.countries,
                           from_shape=s.countries is not None, areas=self.book.areas or [], teams=self.group_names or None, parent=self)
        self.bulk_dialog = d
        d.accepted.connect(lambda: self.bulk_edit(d.change(), targets, value_text=d.value_text))
        d.finished.connect(lambda _r: setattr(self, "bulk_dialog", None))
        d.open()

    def bulk_edit(self, change, targets=None, ask: bool = True, value_text=None) -> bool:
        """The change set on the areas (the chosen ones when not given), after a confirmation with what happens."""
        from ..core.area_bulk import describe

        targets = list(targets) if targets is not None else self.bulk_targets()
        if not targets or not change.roles() or self._bulk_running or self._saving:
            return False
        lines = describe(change, value_text or (lambda _r, v: str(v)))
        warnings = []
        if change.values.get("active") is False:
            stopping = [a for a in targets if a.active]
            links = self.links()
            linked = sum(links_of(links, a.id).active for a in stopping if a.id) if links is not None else 0
            if stopping:
                warnings.append(self.tr("停止する {n} 件は関心地域・地名のどちらにも使わなくなる").format(n=len(stopping)) + (
                    self.tr("（つながる有効な撮像依頼 {r} 件はそのまま。止めるかは担当が決める）").format(r=linked) if linked else ""))
        use = change.values.get("use")
        if use == USE_INTEREST:
            n = sum(1 for a in targets if a.use != USE_INTEREST and a.is_place)
            if n:
                warnings.append(self.tr("{n} 件が地名でなくなる（通報・観測記録の場所の名前に使わない）").format(n=n))
        elif use == USE_PLACE:
            n = sum(1 for a in targets if a.use != USE_PLACE and a.is_interest)
            if n:
                warnings.append(self.tr("{n} 件が関心地域でなくなる（新着画像のカードと地図に出ない）").format(n=n))
        text = (self.tr("選んだ {n} 件の地域を変更する。").format(n=len(targets)) + "\n" + "\n".join("・" + t for t in lines)
                + ("\n\n" + "\n".join("⚠ " + w for w in warnings) if warnings else "")
                + "\n\n" + self.tr("直後なら「元に戻す」で取り消し可能"))
        if ask and not ask_no(self, self.tr("共有の関心地域の一括編集"), text, yes=self.tr("変更")):
            return False
        self._forget_bulk()
        self._bulk_running = True
        self.say(self.tr("一括編集中…"))
        self._update_buttons()

        def done(result) -> None:
            self._bulk_running = False
            self.bulk_result = result if result.saved else None
            self.saved_text = result.text()
            self.render()
            self._rerun_rules(area_rules.bulk_changes(result), self.saved_text)

        def failed(message: str) -> None:
            self._bulk_running = False
            self.say(self.tr("一括編集に失敗: {m}").format(m=message))
            self._update_buttons()

        self.book.bulk_edit(targets, change, done, failed)
        return True

    def bulk_undo(self) -> bool:
        """「元に戻す」: the last 一括編集's items as each area had them."""
        result = self.bulk_result
        if result is None or self._bulk_running:
            return False
        self.bulk_result = None
        self._bulk_running = True
        self.say(self.tr("元に戻しています…"))
        self._update_buttons()

        def done(undone) -> None:
            self._bulk_running = False
            self.saved_text = undone.text(undo=True)
            self.render()
            self._rerun_rules(area_rules.bulk_changes(undone), self.saved_text)

        def failed(message: str) -> None:
            self._bulk_running = False
            self.bulk_result = result
            self.say(self.tr("取り消しに失敗: {m}").format(m=message))
            self._update_buttons()

        self.book.bulk_undo(result, done, failed)
        return True

    def _forget_bulk(self) -> None:
        """The last 一括編集 no longer undone (another save, 一括編集, 取り込み or 最新を取得 since)."""
        if self.bulk_result is not None:
            self.bulk_result = None
            self._update_buttons()

    # ---- saving --------------------------------------------------------------------------------

    def save(self) -> None:
        if self._editing_vertices():
            self._end_vertex_edit(keep=True)
        d = self._read_form()
        if d is None or self._saving:
            return
        self.draft = d
        from ..core.named_areas import check_area

        problems = check_area(d, self.book.areas or [], self.settings)
        saved = self._saved(d)
        linked = self._linked(d)
        if saved is not None and linked and d.id.strip().upper() != saved.id.strip().upper():
            problems.append(self.tr("撮像依頼 {n} 件がつながっているので管理番号は変更不可").format(n=linked))
        if problems:
            self.problem.setText("、".join(problems))
            # The tab of a field named in a problem forward (the problem is under the tabs).
            on_detail = any(self.rows[r][0].text() in p for r in DETAIL_ROLES if r in self.rows for p in problems)
            on_basic = any(self.rows[r][0].text() in p for r in self.rows if r not in DETAIL_ROLES for p in problems)
            if on_detail and not on_basic:
                self.form_tabs.setCurrentIndex(1)
            elif on_basic:
                self.form_tabs.setCurrentIndex(0)
            return
        self._forget_bulk()
        self._saving = True
        self.say(self.tr("保存中…"))
        self._update_buttons()
        # 地域の形に合わせる: the shape of an area with requests changed: they follow it at once.
        moved = d.oid is not None and self.shape_changed
        # 観測記録の属性ルール: the area as it was (its shape before, when read) for the records around it.
        before, shape_moved = self._saved(d), self.shape_changed
        opened = self._opened

        def done(saved: OrgArea) -> None:
            self._saving = False
            if self.draft is d:
                self.draft = None
                self.shape_changed = False
                self.render()
                self.choose(saved.key)
                kept = self.book.find(saved.key)
                if kept is not None:
                    self._fill(replace(kept))
                self._show_shape()
            else:
                # Another area chosen (or the form typed in) while it was saved: the list and the form left as they are
                # (the list jumped back to the saved one, tsudo 2026-12-05 「選択が残る」).
                if self.draft is not None and self._opened is opened:
                    self._typed_since(saved, d)
                self.render()
            numbered = not d.id and saved.id
            text = self.tr("「{name}」を保存").format(name=saved.name) + (
                self.tr("（管理番号 {id}）").format(id=saved.id) if numbered else "")
            self.saved_text = text
            self.say(text)
            port = self.requests()
            if moved and saved.id and port is not None and getattr(port, "store", None) is not None:
                port.follow_area(saved.id, lambda result: self._followed(text, result))
            change = area_rules.changed(before, saved, shape_moved)
            if change is not None:
                self._rerun_rules([change], text)

        def failed(message: str) -> None:
            self._saving = False
            self._update_buttons()
            self.problem.setText(self.tr("保存に失敗: {m}").format(m=message))
            self.say("")

        self.book.save(d, self.shape_changed or d.oid is None, done, failed, self._opened if d.oid is not None else None)

    def _typed_since(self, saved: OrgArea, sent: OrgArea) -> None:
        """The form typed in while its area was saved: still that area (a new one was added again by the next 保存), the rest to be saved."""
        self._opened = saved
        self.draft = replace(self.draft, oid=saved.oid, id=self.draft.id or saved.id)
        if self.draft.rings is sent.rings:
            self.shape_changed = False
        self.area_id.setText(self.draft.id)
        self.form.setTitle(self.tr("「{name}」の編集").format(name=saved.name))
        self._update_buttons()

    def _followed(self, text: str, result) -> None:
        """The area's requests made to follow its new shape (地域の形に合わせる): said after the save."""
        more = result.text() if result is not None else self.tr("依頼を地域の形に合わせられなかった（撮像依頼ドックに理由）")
        self._said_more(text, "follow", more)

    def _said_more(self, text: str, key: str, more: str) -> None:
        """
        What followed a save (`text`: its requests made to follow, its
        records' rules run: `key`) said after it, while it is still the last
        thing said.
        """
        if not text or not self.saved_text.startswith(text):
            return
        if self._more_of != text or self.saved_text == text:
            # (Another save, or the same words said again by the next save: what followed the last one is not this one's.)
            self._more_of, self._more = text, {}
        self._more[key] = more
        self.saved_text = "。".join(t for t in (text, *(self._more.get(k, "") for k in ("follow", "rules"))) if t)
        self.say(self.saved_text)

    # ---- 観測記録の属性ルール (core/area_rules.py, tsudo 2026-12-08) ----------------------------------

    def _rerun_rules(self, changes, text: str, by_hand: bool = False) -> bool:
        """
        The records around the changed areas updated as they are, so that the
        server's attribute rules run on them again (only stores with
        `rerunRulesOnAreaChange`); asked first when many. Said after `text`.
        """
        changes = list(changes or [])
        if not changes:
            return False

        def failed(message: str) -> None:
            self._rules_running -= 1
            self._said_more(text, "rules", self.tr("観測記録の属性ルールを動かせなかった: {m}").format(m=message))
            self._update_buttons()

        def found(stores: list, result) -> None:
            n = sum(len(f.records) for f in stores)
            if not n:
                self._rules_running -= 1
                self._said_more(text, "rules", result.text() or (self.tr("中に観測記録なし") if by_hand else ""))
                self._update_buttons()
                return
            many = n > area_rules.ASK_OVER
            if (by_hand or many) and not ask_no(self, self.tr("観測記録の属性ルール"), self.tr(
                    "地域の中の観測記録 {n} 件を値を変えずに更新し、サーバーの属性ルールを計算し直す").format(n=f"{n:,}") + (
                    self.tr("。件数が多いので時間がかかる（裏で進み、ほかの作業も可能）") if many else ""), yes=self.tr("動かす")):
                self._rules_running -= 1
                self._said_more(text, "rules", self.tr(
                    "観測記録 {n} 件の属性ルールは未実行（その他 ▸ 観測記録の属性ルールを動かす… でいつでも）").format(n=f"{n:,}"))
                self._update_buttons()
                return
            self._said_more(text, "rules", self.tr("観測記録 {n} 件の属性ルールを動かしています…").format(n=f"{n:,}"))

            def done(result) -> None:
                self._rules_running -= 1
                self._said_more(text, "rules", result.text())
                self._update_buttons()

            self.book.rerun_rules(stores, result, done, failed)

        self._rules_running += 1
        if by_hand:
            self._said_more(text, "rules", self.tr("観測記録を探しています…"))
        if not self.book.find_rule_records(changes, found, failed):
            self._rules_running -= 1
            return False
        self._update_buttons()
        return True

    def rerun_rules_chosen(self) -> bool:
        """「観測記録の属性ルールを動かす…」: the chosen areas' records (their shapes now), for areas changed outside MIKAGE."""
        areas = [a for a in self.bulk_targets() if a.oid is not None]
        if not areas or self._rules_running:
            return False
        text = self.tr("選んだ {n} 件の地域").format(n=len(areas)) if len(areas) > 1 else self.tr("「{name}」").format(name=areas[0].name)
        self.saved_text = text
        self.say(text)
        return self._rerun_rules([area_rules.AreaChange(a.name, a.oid, a.rings) for a in areas], text, by_hand=True)

    def cancel(self) -> None:
        self._end_vertex_edit(keep=False)
        self._use_tool(None)
        d = self.draft
        saved = self._saved(d)  # (by its object id: its 管理番号 may be the one typed)
        if saved is None:
            self._clear_form()
            self.say(self.tr("新しい地域を取り消し") if d is not None else "")
        else:
            self._fill(replace(saved))

    def start_new(self, name: str = "", rings: Optional[list] = None, color: str = "", note: str = "") -> None:
        """A new area in the form (as from a person's own area: 「共有の地域にする…」), waiting for its name and save."""
        if self.settings is None:
            return
        self._unchoose()
        self._fill(OrgArea(name=name, use=USE_INTEREST, rings=rings, color=color, note=note), shape_changed=True)
        self._mark_on_map()
        self.say(self.tr("カテゴリーなどを入れて保存（管理番号は空なら自動で付番）"))

    def number_blanks(self, ask: bool = True) -> None:
        n = blank_count(self.book.areas or [])
        if not n or self._saving:
            return
        if ask and not ask_no(self, self.tr("管理番号の付番"), self.tr(
                "管理番号のない {n} 件に、最大の番号の次から番号を付ける（地名だけの行も。付けた番号は通報・記録の place.id に出る）").format(n=n),
                yes=self.tr("付番")):
            return
        self._saving = True
        self.say(self.tr("付番中…"))
        self._update_buttons()

        def done(count: int, problems: list) -> None:
            self._saving = False
            self.say(self.tr("{n} 件に付番").format(n=count) + ("。" + " / ".join(problems[:3]) if problems else ""))
            self._update_buttons()

        def failed(message: str) -> None:
            self._saving = False
            self.say(self.tr("付番に失敗: {m}").format(m=message))
            self._update_buttons()

        self.book.number_blanks(done, failed)

    def align_kind_en(self, ask: bool = True) -> None:
        s = self.settings
        n = len(kind_en_differs(self.book.areas or [], s)) if s is not None else 0
        if not n or self._saving:
            return
        if ask and not ask_no(self, self.tr("種類の英語名をそろえる"), self.tr(
                "種類（英語）が設定ファイルの英語名と違う {n} 件を、設定の英語名にする（英語名のない種類・設定にない種類は空。"
                "通報の placeKind.en に出る）").format(n=n), yes=self.tr("そろえる")):
            return
        self._saving = True
        self.say(self.tr("種類の英語名をそろえています…"))
        self._update_buttons()

        def done(count: int, problems: list) -> None:
            self._saving = False
            self.say(self.tr("{n} 件の種類の英語名をそろえた").format(n=count) + ("。" + " / ".join(problems[:3]) if problems else ""))
            self._update_buttons()

        def failed(message: str) -> None:
            self._saving = False
            self.say(self.tr("種類の英語名の統一に失敗: {m}").format(m=message))
            self._update_buttons()

        self.book.align_kind_en(done, failed)

    def country_from_shape(self) -> None:
        d, s = self.draft, self.settings
        if d is None or not d.has_shape or s is None or s.countries is None:
            return
        g = geometry_of(d)
        if g is None:
            return
        p = g.pointOnSurface().asPoint()
        client, source = self.context.esri(), s.countries
        token = None
        from ..core.obs.api import areas_at

        def work(_task):
            return [a.code for a in areas_at(client, source, [(p.x(), p.y())], token) if a.code]

        def done(codes) -> None:
            if not codes:
                self.say(self.tr("形の中の点はどの国にも該当なし"))
                return
            if self.draft is not None:
                self._show_code(self.country, codes[0])
                self._form_edited()
                self.say(self.tr("国を {c} に").format(c=codes[0]))

        run_task(self.tr("国の判定"), work, done, lambda m: self.say(self.tr("国は判定不可: {m}").format(m=m)))

    # ---- drawing -------------------------------------------------------------------------------

    def _use_tool(self, which: Optional[str]) -> None:
        """One of the map tools on ("new", "redraw", "add": a polygon drawn; "remove": a part clicked), the other buttons off; or none."""
        self._tool_for = which
        for key, button in (("new", self.buttons["new"]), ("redraw", self.redraw_button), ("add", self.add_part_button),
                            ("remove", self.remove_part_button)):
            if button.isChecked() != (key == which):
                button.blockSignals(True)
                button.setChecked(key == which)
                button.blockSignals(False)
        if which is None:
            for tool in (self.draw_tool, self.pick_tool):
                if self.canvas.mapTool() is tool:
                    self.canvas.unsetMapTool(tool)
            if self._hinted and self.status.text() == self._hinted:
                self.say("")  # what to click goes with the tool (it stayed after the button was let go)
            self._hinted = ""
            return
        self._end_vertex_edit(keep=True)
        if which == "remove":
            map_tools.take(self.canvas, self.pick_tool)
            self._hint(self.tr("削除する部分を地図でクリック（Esc かボタンで終了）"))
            return
        map_tools.take(self.canvas, self.draw_tool)
        self._hint(self.tr("追加する部分を地図に描く。頂点をクリック、ダブルクリックか右クリックで確定。ドラッグなら四角（Esc でやり直し）") if which == "add"
                 else self.tr("地図で頂点をクリック、ダブルクリックか右クリックで確定。ドラッグなら四角（Esc でやり直し）"))

    def _hint(self, text: str) -> None:
        """What to do on the map with the tool taken: said until the tool is let go."""
        self._hinted = text
        self.say(text)

    def _new_mode(self, on: bool) -> None:
        if on:
            self._let_go_of_saved()
        self._use_tool("new" if on else None)

    def _let_go_of_saved(self) -> None:
        """
        The area chosen out of the form (when nothing in it is unsaved) before a new one is drawn: a name typed for the
        new one before its shape was finished renamed the one chosen, for everyone (2026-12-28).
        """
        if self.draft is not None and self.draft.oid is not None and not self._changed():
            self._unchoose()
            self._clear_form()

    def _tool_changed(self, new_tool, _old=None) -> None:
        if new_tool not in (self.draw_tool, self.pick_tool) and self._tool_for is not None:
            self._use_tool(None)

    def _drawn(self, corners: list) -> None:
        rings = [[list(p) for p in corners] + [list(corners[0])]]
        which = self._tool_for
        self._use_tool(None)
        if which in ("redraw", "add") and self.draft is not None:
            before = len(polygons_of(self.draft.rings or []))
            shape = add_parts(self.draft.rings, rings) if which == "add" else rings
            self.draft = replace(self._read_form(), rings=shape)
            self.shape_changed = True
            self._show_shape()
            self._update_buttons()
            if which == "add":
                after = len(polygons_of(shape))
                self.say(self.tr("部分を追加（{n} か所。保存で確定）").format(n=after) if after > before
                         else self.tr("重なる部分と結合（{n} か所。保存で確定）").format(n=after))
            return
        self.start_new(rings=rings)
        self.say(self.tr("名前を入力して保存"))

    def _selected_rings(self) -> Optional[list]:
        """The shape of the polygons selected in the current layer (several: one area of their parts, the overlapping ones merged)."""
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer) or not layer.selectedFeatureCount():
            self.say(self.tr("作業中のレイヤーで面の地物を選んでから"))
            return None
        transform = to_wgs84(layer.crs())
        shapes, names = [], []
        for feature in layer.getSelectedFeatures():
            shape = shape_of(feature.geometry(), transform)
            if shape is None or not shape.polygons:
                continue
            shapes.append(shape_rings(shape))
            names.append(next((str(feature[f]) for f in ("name", "NAME", "名前", "名称") if f in feature.fields().names() and feature[f]), ""))
        if not shapes:
            self.say(self.tr("面（ポリゴン）の地物を選択"))
            return None
        self._picked_name = next((n for n in names if n), "")
        self._picked_count = len(shapes)
        return shapes[0] if len(shapes) == 1 else joined(shapes)

    def _picked_text(self, rings: list) -> str:
        """「（選択 3 件を 1 つの地域に: 2 か所）」 when several features were taken; "" for one."""
        if self._picked_count < 2:
            return ""
        return self.tr("（選択 {n} 件を 1 つの地域に: {p} か所）").format(n=self._picked_count, p=len(polygons_of(rings)))

    def from_selection(self) -> None:
        rings = self._selected_rings()
        if rings is None:
            return
        self.start_new(name=self._picked_name, rings=rings)
        self.say(self.tr("名前を確認して保存") + self._picked_text(rings))

    def shape_from_selection(self) -> None:
        if self.draft is None:
            return
        rings = self._selected_rings()
        if rings is None:
            return
        self.draft = replace(self._read_form(), rings=rings)
        self.shape_changed = True
        self._show_shape()
        self._update_buttons()
        self.say(self.tr("形を選んだ地物にした（保存で決まる）") + self._picked_text(rings))

    def _part_clicked(self, point, _button=None) -> None:
        """「部分を消す」: the part clicked taken away (not the last one); the button stays on for another."""
        d = self.draft
        if d is None or not d.has_shape:
            self._use_tool(None)
            return
        crs = self.canvas.mapSettings().destinationCrs()
        p = clicked_place(self.canvas, point)
        if p is None:
            self.say(no_click_text(self.canvas))
            return
        # A click a few pixels beside a part still takes it.
        edge = place_of(crs, QgsPointXY(point.x() + self.canvas.mapUnitsPerPixel() * 8, point.y())) or p
        reach = abs(edge.x() - p.x()) + abs(edge.y() - p.y())
        index = part_at(d.rings, p.x(), p.y(), reach)
        if index is None:
            self.say(self.tr("その位置に部分なし。削除する部分の中をクリック"))
            return
        if len(polygons_of(d.rings)) < 2:
            self._use_tool(None)
            self.say(self.tr("最後の部分は削除不可（形を変更するときは「形を描き直す」）"))
            return
        self.draft = replace(self._read_form(), rings=without_part(d.rings, index))
        self.shape_changed = True
        self._show_shape()
        left = len(polygons_of(self.draft.rings))
        if left < 2:
            self._use_tool(None)
        self._update_buttons()
        self.say(self.tr("部分を削除（残り {n} か所。保存で確定）").format(n=left))

    # ---- 頂点を編集: QGIS's vertex tool on a copy ---------------------------------------------------

    def _editing_vertices(self) -> bool:
        return self._edit_layer is not None

    def _vertices_edited(self) -> bool:
        """Whether the copy being edited was changed (so 「保存」 has something to save)."""
        layer = self._edit_layer
        try:
            return layer is not None and layer.isModified()
        except RuntimeError:
            return False

    def _vertex_mode(self, on: bool) -> None:
        if not on:
            self._end_vertex_edit(keep=True)
            return
        d = self.draft
        if d is None:
            self.vertex_button.setChecked(False)
            return
        if not d.has_shape:
            # A place name's shape (not read with the list): read, then edited.
            self.say(self.tr("形を取得中…"))

            def got(area: OrgArea) -> None:
                if self.draft is not None and self.draft.key == area.key:
                    self.draft = replace(self.draft, rings=area.rings)
                    # Not started when 「頂点を編集」 was pressed again (cancelled) while it was read.
                    if self.vertex_button.isChecked():
                        self._start_vertex_edit()

            self.book.shape(d, got, lambda m: (self.vertex_button.setChecked(False), self.say(self.tr("形は取得不可: {m}").format(m=m))))
            return
        self._start_vertex_edit()

    def _start_vertex_edit(self) -> None:
        d = self.draft
        if d is None or not d.has_shape or self._edit_layer is not None:
            return
        self._use_tool(None)
        layer = QgsVectorLayer("MultiPolygon?crs=EPSG:4326", self.tr("編集中: {name}").format(name=d.name or self.tr("新しい地域")), "memory")
        layer.setCustomProperty(EDIT_LAYER, 1)
        layer.setCustomProperty("skipMemoryLayersCheck", 1)
        g = QgsGeometry(geometry_of(d))
        if not g.isMultipart():
            g.convertToMultiType()
        f = QgsFeature(layer.fields())
        f.setGeometry(g)
        layer.dataProvider().addFeatures([f])
        project = QgsProject.instance()
        project.addMapLayer(layer, False)
        project.layerTreeRoot().insertLayer(0, layer)
        layer.startEditing()
        self._edit_layer = layer
        # 「保存」 usable as soon as a vertex moved (and grey again when undone to the start).
        layer.layerModified.connect(self._update_buttons)
        self.iface.setActiveLayer(layer)
        action = getattr(self.iface, "actionVertexTool", None)
        if callable(action) and action() is not None:
            before = self.canvas.mapTool()
            action().trigger()
            self._vertex_tool, self._tool_before = self.canvas.mapTool(), before
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        # QGIS's vertex tool moves click, click (a drag draws a box that picks vertices).
        self.say(self.tr("頂点はクリックで掴んで移動先でクリック・辺をダブルクリックで追加・選んで Delete で削除・Ctrl+Z で戻す。"
                         "終わったら「頂点を編集」をもう一度押すか「保存」"))

    def _end_vertex_edit(self, keep: bool, gone: bool = False) -> bool:
        """The copy's shape into the form (keep) and the copy's layer removed (unless it is going already: gone).

        True when the shape taken differs from the form's.
        """
        layer, self._edit_layer = self._edit_layer, None
        if layer is None:
            return False
        # Before the copy goes: QGIS's vertex tool would keep the vertices it selected on it on the map.
        self._let_go_vertex_tool()
        moved = False
        try:
            if keep and self.draft is not None:
                feature = next(layer.getFeatures(), None)
                shape = shape_of(feature.geometry(), to_wgs84(layer.crs())) if feature is not None else None
                rings = shape_rings(shape) if shape is not None and shape.polygons else None
                if rings and rings != self.draft.rings:
                    self.draft = replace(self._read_form(), rings=rings)
                    self.shape_changed = moved = True
            layer.rollBack()
            if not gone:
                QgsProject.instance().removeMapLayer(layer.id())
        except RuntimeError:
            pass
        self.vertex_button.blockSignals(True)
        self.vertex_button.setChecked(False)
        self.vertex_button.blockSignals(False)
        self._show_shape()
        self._update_buttons()
        return moved

    def _let_go_vertex_tool(self) -> None:
        """
        QGIS's vertex tool, taken for 「頂点を編集」, off the map when it is still
        the map's tool: the tool in use before back (QGIS's pan when that was
        none or one of the plugin's). Turned off, it lets go of the vertices it
        selected (and of its vertex editor); the tool was in use already: off
        and on again.
        """
        tool, before = self._vertex_tool, self._tool_before
        self._vertex_tool = self._tool_before = None
        if tool is None or sip.isdeleted(tool) or self.canvas.mapTool() is not tool:
            return  # another tool taken meanwhile
        if before is tool:
            self.canvas.unsetMapTool(tool)
            self.canvas.setMapTool(tool)
            return
        if before is not None and not sip.isdeleted(before) and not map_tools.is_ours(before):
            try:
                self.canvas.setMapTool(before)
                return
            except RuntimeError:  # gone with its plugin
                pass
        pan = getattr(self.iface, "actionPan", None)
        if callable(pan) and pan() is not None:
            pan().trigger()
        else:
            self.canvas.unsetMapTool(tool)

    # ---- moving, the map -----------------------------------------------------------------------

    def zoom(self) -> None:
        """「範囲へ移動」: the chosen areas (a category's row: the areas under it), else the form's shape."""
        areas = self.bulk_targets() or ([self.draft] if self.draft is not None else [])
        missing = [a for a in areas if not a.has_shape and a.oid is not None]
        if missing:
            self.book.shapes(missing, lambda _a: self.zoom(), lambda m: self.say(self.tr("形は取得不可: {m}").format(m=m)))
            return
        box = box_of(self.book, areas) if areas and areas[0] is not self.draft else (
            geometry_of(self.draft).boundingBox() if self.draft is not None and self.draft.has_shape else None)
        if box is None:
            return
        g = QgsGeometry.fromRect(box)
        g.transform(from_wgs84(self.canvas.mapSettings().destinationCrs()))
        extent = g.boundingBox()
        extent.scale(1.3)
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    def _map_toggled(self, on: bool) -> None:
        qsettings.set_value(ON_MAP_KEY, on)
        if on:
            self._place_layer(False)
        else:
            self._removing = True
            try:
                remove_layer()
            finally:
                self._removing = False
        self._update_buttons()

    def _place_layer(self, auto: bool) -> None:
        if self.settings is None or not self.wanted_on_map():
            self._update_buttons()
            return
        if self.book.list is None:
            self.book.want()
            return
        if auto and layer_of() is None and not self.book.interest_areas():
            self._update_buttons()
            return
        project = QgsProject.instance()
        clean = not project.isDirty()
        show_layer(self.book)
        self._mark_on_map()  # (filled again: the selection went with the old features)
        if auto and clean:
            from ..qgis_io.startup_layers import leave_unchanged
            leave_unchanged()
        self._show_shape()
        self._update_buttons()

    def _project_changed(self, *_args) -> None:
        if self._edit_layer is not None:  # (its shape was taken back when its layer went, in _layers_going)
            self._end_vertex_edit(keep=False, gone=True)
        QTimer.singleShot(0, lambda: None if sip.isdeleted(self) else self._place_layer(True))

    def _layers_going(self, ids) -> None:
        edit = self._edit_layer
        if edit is not None:
            try:
                going = edit.id() in set(ids)
            except RuntimeError:
                going = True
            if going:
                # Removed by hand (or with the project): what was done so far kept in the form, not dropped.
                moved = self._end_vertex_edit(keep=True, gone=True)
                self.say(self.tr("編集中のレイヤーが消えたので、そこまでの形をフォームに入れた（「保存」で決まる。「取消」で元の形）")
                         if moved else self.tr("編集中のレイヤーが消えたので頂点の編集を終了（形の変更なし）"))
        layer = layer_of()
        if self._removing or layer is None or layer.id() not in set(ids):
            return
        if len(ids) < len(QgsProject.instance().mapLayers()):
            qsettings.set_value(ON_MAP_KEY, False)
        QTimer.singleShot(0, self._update_buttons)

    def open_categories(self) -> None:
        from .area_category_dialog import AreaCategoryDialog

        if self.dialog is None:
            self.dialog = AreaCategoryDialog(self.book, self.window())
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.render()

    def close_down(self) -> None:
        for signal, slot in self._hooks:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._end_vertex_edit(keep=False)
        self._use_tool(None)
        self.canvas.scene().removeItem(self.band)
        self.draw_tool.remove()
        # The windows under QGIS's window go with the plugin (the 取り込み window's layer list answered the project's
        # signals after unload, the sequence audit of 2026-12-16).
        for name in ("dialog", "import_dialog", "bulk_dialog"):
            d = getattr(self, name)
            setattr(self, name, None)
            if d is not None and not sip.isdeleted(d):
                d.close()
                delete_later(d)


def _swatch(colour: QColor):
    from qgis.PyQt.QtGui import QIcon, QPixmap

    pix = QPixmap(12, 12)
    pix.fill(colour)
    return QIcon(pix)
