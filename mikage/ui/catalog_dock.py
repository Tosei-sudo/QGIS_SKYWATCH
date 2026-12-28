"""
画像カタログ: searching the image catalogs of the settings file (over the
map's extent, an area drawn, an area saved before, a vector layer's geometry as it is, or anywhere, by dates, a free word, sensor, angle,
azimuth and SQL; 撮像日時 昨日〜今日 from the start), the list
of images found with their footprints on the map, opening them as raster
layers (a COG through /vsicurl/, a local path through `pathMappings`), the
list as a layer and 「類似画像の検索」 (新着画像 is searched on the spot in the
browser: ui/feed_web.py).

「前の画像を閉じる」 (per user): looking through images one after another,
opening the next closes the layers opened here before.

A search lists the newest `maxResults` images; 「続きを読む」 under the list
adds the next `maxResults` (older ones) of the same search (its area and
conditions as they were when searched, not as the form says now).

「ファイルなしで記録」: the images whose raw data is in another system only
go to 観測記録 as images without their files (the catalog's id, time and
footprint, so the records are the ones the image would have if opened). A
catalog of such images only (`imageFiles: false`) has this button instead
of 「開く」 (a double click too); elsewhere it is offered when an image
cannot be opened.

「投影法を画像に合わせる」・「向き」 (tsudo, 2026-11-25; ui/map_orient.py):
opening images puts the map in the first one's CRS and turns it so that
the way it was taken is up, and puts it back once they are all closed.

「すべてのカタログ」 and `group` (tsudo, 2026-12-02; core/catalog/cross.py): the catalog box offers every
catalog at once first, and a group's versions (one with image files, one without, say) as one entry; their images
are listed together, newest first, an image of several versions once, with the catalog each is from.

「保存した範囲」 (tsudo, 2026-11-19): an area drawn is kept under a name
(「保存…」 beside 「範囲を描く」) and chosen again later from 「範囲 ▸ 保存した
範囲」, newest first (core/catalog/saved_areas.py; per user, as the views).
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.core import QgsProject
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import QStringListModel, Qt, QTimer
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QAction, QLineEdit, QMenu, QPushButton, QSpinBox, QTableView, QToolButton, QVBoxLayout, QWidget,
)

from ..core import roles
from ..core.map_view import ORIENTATION_LABELS, ORIENTATIONS
from ..core.catalog.api import (
    ALL_LABEL, CatalogConfig, CatalogEntry, CatalogLayerInfo, CatalogRecord, catalog_entries, catalog_now, follow_settings, reread,
)
from ..qgis_io import training_io
from ..qgis_io.image_joins_io import keeper_of
from ..qgis_io.prefs import images as image_prefs
from ..qgis_io.file_manager import show_folder
from .catalog_model import CatalogModel
from .catalog_overlay import DrawTool, FootprintOverlay, FootprintTool
from .docks import PluginDock, plain_label
from .elided_column import ElidedColumn
from .emphasis import LIGHT, emphasize
from .external_apps import ExternalEntry, LinkBoxes
from .flow_layout import FlowLayout
from .fold import Fold
from .list_views import ListViews, MenuToolButton
from .map_orient import release_orienter, shared_orienter
from .catalog_parts.conditions import ConditionsPart
from .catalog_parts.search import SearchPart
from .catalog_parts.similar import SimilarPart
from .catalog_parts.footprints import FootprintsPart
from .catalog_parts.areas import AreasPart
from .catalog_parts.saved_areas import SavedAreasPart
from .catalog_parts.area_lists import AreaListsPart
from .catalog_parts.opening import OpeningPart
from .catalog_parts.joining import JoiningPart
from .catalog_parts.outputs import OutputsPart
from .catalog_parts.common import TITLE, _Listed


#: The layers a search can be over: vector layers with geometries.
try:
    from qgis.core import QgsMapLayerProxyModel

    _GEOMETRY_LAYERS = QgsMapLayerProxyModel.Filter.HasGeometry
except AttributeError:  # older bindings: the enum unscoped
    from qgis.core import QgsMapLayerProxyModel

    _GEOMETRY_LAYERS = QgsMapLayerProxyModel.HasGeometry


class CatalogDock(
        ConditionsPart, SearchPart, SimilarPart, FootprintsPart, AreasPart, SavedAreasPart, AreaListsPart, OpeningPart,
        JoiningPart, OutputsPart, PluginDock):
    def __init__(self, iface, context, open_settings: Callable[[], None], parent=None):
        super().__init__("SatObsImageCatalog", TITLE, context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.layers: dict[str, CatalogLayerInfo] = {}
        #: The image compared with in 「類似画像の検索」 (with its catalog); None for the usual search.
        self.reference: Optional[tuple[CatalogRecord, CatalogConfig]] = None
        self._shown_catalog: Optional[CatalogConfig] = None
        #: The entry the list is of (a catalog, a group's versions or 「すべてのカタログ」: core/catalog/cross.py).
        self._shown_entry: Optional[CatalogEntry] = None
        #: The catalog box's entries, made again when the catalogs shown change (`entries`).
        self._entries: tuple[tuple, list[CatalogEntry]] = ((), [])
        #: The search listed (「続きを読む」); None for a list that is not a search (an event's images).
        self._listed: Optional[_Listed] = None
        #: Searches (and 続き) being read.
        self._reads = 0
        self._tasks: list = []
        self._build_quick_row()
        self._build_conditions()
        self._build_more_conditions()
        self._build_similar()
        self._build_list()
        self._build_options()
        buttons = self._build_actions()
        self._build_footprints()
        self._build_options_fold(buttons)

        self.overlay: Optional[FootprintOverlay] = None
        #: Images opened or closed: their icons go and come once the layers are all there.
        self._opened_timer = QTimer(self)
        self._opened_timer.setSingleShot(True)
        self._opened_timer.setInterval(0)
        self._opened_timer.timeout.connect(self._mark_opened)
        QgsProject.instance().layersAdded.connect(self._layers_changed)
        QgsProject.instance().layersRemoved.connect(self._layers_changed)
        self.tool = FootprintTool(self.canvas, self._picked)
        self.draw_tool = DrawTool(self.canvas, self.set_drawn)
        # Another map tool chosen: the buttons pop up.
        self.tool.deactivated.connect(lambda: self.buttons["pick"].setChecked(False))
        self.draw_tool.deactivated.connect(lambda: self.draw_button.setChecked(False))
        self.visibilityChanged.connect(self._visibility)
        context.configChanged.connect(self._config_changed)
        # 結合画像 (catalog_parts/joining.py): the scenes of those read marked in the list.
        keeper_of(context).changed.connect(self._joins_changed)
        self._joins_changed()
        self._load_tolerance()
        self._config_changed()

    def _build_quick_row(self) -> None:
        """「画像 ID で開く」 and 「最近開いた画像」 (開いた画像の履歴, core/catalog/opened.py; tsudo 2026-11-18)."""
        # 「画像 ID で開く」 and 「最近開いた画像」 (開いた画像の履歴, core/catalog/opened.py; tsudo 2026-11-18).
        quick = QHBoxLayout()
        self.open_id = QLineEdit()
        self.open_id.setClearButtonEnabled(True)
        self.open_id.setPlaceholderText(self.tr("画像 ID で開く"))
        self.open_id.setToolTip(self.tr(
            "画像 ID を入力し Enter で画像を表示（前に開いた画像は前回のファイル、それ以外は画像カタログで検索）"))
        self.open_id.returnPressed.connect(lambda: self.open_image_id(self.open_id.text()))
        self._opened_model = QStringListModel()
        completer = QCompleter(self._opened_model, self.open_id)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self.open_id.setCompleter(completer)
        self.open_id.textEdited.connect(lambda text: self._refresh_opened() if len(text) <= 1 else None)
        self.recent_button = MenuToolButton()
        self.recent_button.setText(self.tr("最近開いた画像"))
        self.recent_button.setToolTip(self.tr("この PC で最近開いた画像を、前回と同じファイルで表示（確認あり）"))
        self.recent_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.recent_menu = QMenu(self.recent_button)
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self.recent_button.setMenu(self.recent_menu)
        quick.addWidget(self.open_id, 1)
        quick.addWidget(self.recent_button)
        self.body.addLayout(quick)
        self._refresh_opened()

    def _build_conditions(self) -> None:
        """What is searched: カタログ, 範囲, 撮像日時 and フリーワード."""
        form = QFormLayout()
        self.catalog_box = QComboBox()
        self.catalog_box.currentIndexChanged.connect(self._catalog_changed)
        form.addRow(self.tr("カタログ"), self.catalog_box)
        self.area_box = QComboBox()
        self.area_box.addItem(self.tr("表示範囲"), "extent")
        self.area_box.addItem(self.tr("描いた範囲"), "drawn")
        self.area_box.addItem(self.tr("保存した範囲"), "saved")
        self.area_box.addItem(self.tr("レイヤー"), "layer")
        self.area_box.addItem(self.tr("指定なし"), "none")
        self.area_box.setCurrentIndex(0)
        self.area_box.activated.connect(self._area_chosen)
        self.area_box.currentIndexChanged.connect(lambda *_: self._show_layer_row())
        self.draw_button = QPushButton(self.tr("範囲を描く"))
        self.draw_button.setCheckable(True)
        self.draw_button.setToolTip(self.tr("ドラッグで四角。クリックで頂点を追加なら多角形（描いている形は地図に表示、ダブルクリックか右クリックで確定）。Esc で取消"))
        self.draw_button.toggled.connect(self._draw_toggled)
        emphasize(self.draw_button, LIGHT)
        # 「保存…」: the area drawn kept under a name, chosen again later from 「保存した範囲」.
        self.save_area_button = QPushButton(self.tr("保存…"))
        self.save_area_button.setToolTip(self.tr("描いた範囲に名前を付けて保存。あとで「保存した範囲」から選択可能（自分の PC に保存）"))
        self.save_area_button.clicked.connect(self.ask_save_area)
        area_row = QHBoxLayout()
        area_row.addWidget(self.area_box, 1)
        area_row.addWidget(self.draw_button)
        area_row.addWidget(self.save_area_button)
        # 「保存した範囲」: the areas saved before (newest first) and what can be done with the one chosen.
        self.saved_box = QComboBox()
        self.saved_box.setToolTip(self.tr("前に保存した範囲（新しい順）。選ぶと地図に表示（見えない場所ならそこへ移動）"))
        self.saved_box.activated.connect(lambda *_: self._saved_chosen(move=True))
        self.saved_box.currentIndexChanged.connect(lambda *_: self._show_area())
        self.saved_menu_button = MenuToolButton()
        self.saved_menu_button.setText(self.tr("編集"))
        self.saved_menu_button.setToolTip(self.tr("選んだ保存範囲の移動・名前の変更・削除"))
        self.saved_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.saved_menu = QMenu(self.saved_menu_button)
        self.saved_menu.addAction(self.tr("範囲へ移動"), self.zoom_to_saved_area)
        self.saved_menu.addAction(self.tr("名前の変更…"), self.ask_rename_saved_area)
        self.saved_menu.addAction(self.tr("削除…"), self.ask_delete_saved_area)
        self.saved_menu_button.setMenu(self.saved_menu)
        self.saved_row = QWidget()
        saved_row = QHBoxLayout(self.saved_row)
        saved_row.setContentsMargins(0, 0, 0, 0)
        saved_row.addWidget(self.saved_box, 1)
        saved_row.addWidget(self.saved_menu_button)
        self.saved_row.hide()
        self._fill_saved_areas()
        # 「レイヤー」: the features of a vector layer, searched over as they are (not their extent).
        self.area_layer = QgsMapLayerComboBox()
        self.area_layer.setFilters(_GEOMETRY_LAYERS)
        self.area_layer.setAllowEmptyLayer(True)
        self.area_layer.setToolTip(self.tr("地物の形そのもの（外接矩形ではなく）と重なる画像を検索"))
        self.selected_only = QCheckBox(self.tr("選択地物のみ"))
        self.layer_row = QWidget()
        layer_row = QHBoxLayout(self.layer_row)
        layer_row.setContentsMargins(0, 0, 0, 0)
        layer_row.addWidget(self.area_layer, 1)
        layer_row.addWidget(self.selected_only)
        self.layer_row.hide()
        area_column = QVBoxLayout()
        area_column.addLayout(area_row)
        area_column.addWidget(self.saved_row)
        # 「管理番号リスト」 (2026-12-04): a list of named areas made beforehand (shown when the settings file has the lists).
        area_column.addWidget(self._build_area_list_row())
        area_column.addWidget(self.layer_row)
        form.addRow(self.tr("範囲"), area_column)
        #: The area drawn on the map (its rings of longitude / latitude, each closed: one drawn, or an area of interest's
        #: parts handed over); None before one is drawn.
        self.drawn: Optional[list] = None
        self._show_layer_row()
        self.acquired_from, self.acquired_to = QLineEdit(), QLineEdit()
        form.addRow(self.tr("撮像日時"), self._period_row(self.acquired_from, self.acquired_to))
        self.yesterday_to_today()
        # 「フリーワード」: words looked for in the catalog's image id and `fields.keywords` (shown only for a catalog that has either).
        self.keyword = QLineEdit()
        self.keyword.setClearButtonEnabled(True)
        self.keyword.returnPressed.connect(self.search)
        self.keyword_label = QLabel(self.tr("フリーワード"))
        form.addRow(self.keyword_label, self.keyword)
        self.body.addLayout(form)

    def _build_more_conditions(self) -> None:
        """「詳細条件」."""
        # 「詳細条件」 (ui/fold.py): its conditions work open or closed; closed, its heading says those set.
        self.more = Fold(self.tr("詳細条件"), "catalog/more")
        more = QFormLayout(self.more.body)
        more.setContentsMargins(0, 0, 0, 0)
        self.registered_from, self.registered_to = QLineEdit(), QLineEdit()
        more.addRow(self.tr("登録日時"), self._period_row(self.registered_from, self.registered_to))
        self.system_from, self.system_to = QLineEdit(), QLineEdit()
        more.addRow(self.tr("システム登録日時"), self._period_row(self.system_from, self.system_to))
        self.sensor_box = QComboBox()
        self.sensor_box.setEditable(True)
        self.sensor_box.setToolTip(self.tr("1 つ選ぶか入力（空はすべてのセンサー）。「、」で区切って複数（どれかのセンサーの画像）"))
        more.addRow(self.tr("センサー"), self.sensor_box)
        self.max_angle = QLineEdit()
        self.max_angle.setPlaceholderText(self.tr("上限（度）"))
        more.addRow(self.tr("角度"), self.max_angle)
        self.azimuth_from, self.azimuth_to = QLineEdit(), QLineEdit()
        more.addRow(self.tr("方位角"), self._range(self.azimuth_from, self.azimuth_to, "0", "360"))
        self.where = QLineEdit()
        self.where.setPlaceholderText(self.tr("SQL の条件"))
        more.addRow(self.tr("条件"), self.where)
        clear_more = QPushButton(self.tr("クリア"))
        clear_more.setToolTip(self.tr("詳細条件をすべて空にする"))
        clear_more.clicked.connect(self.clear_more)
        clear_row = QHBoxLayout()
        clear_row.addStretch(1)
        clear_row.addWidget(clear_more)
        more.addRow(clear_row)
        for edit in (self.registered_from, self.registered_to, self.system_from, self.system_to, self.max_angle,
                     self.azimuth_from, self.azimuth_to, self.where):
            edit.textChanged.connect(self._summarize_more)
        self.sensor_box.editTextChanged.connect(self._summarize_more)
        self.body.addWidget(self.more)

    def _build_similar(self) -> None:
        """「類似画像の検索」."""
        self.similar = QGroupBox(self.tr("類似画像の検索"))
        similar = QFormLayout(self.similar)
        self.reference_label = plain_label(QLabel())
        self.reference_label.setWordWrap(True)
        similar.addRow(self.reference_label)
        self.same_sensor = QCheckBox(self.tr("同じセンサー"))
        similar.addRow(self.same_sensor)
        self.angle_tolerance = QDoubleSpinBox()
        self.angle_tolerance.setRange(0, 90)
        self.angle_tolerance.setSuffix("°")
        self.angle_tolerance.setPrefix("±")
        similar.addRow(self.tr("角度の差"), self.angle_tolerance)
        self.azimuth_tolerance = QDoubleSpinBox()
        self.azimuth_tolerance.setRange(0, 179)
        self.azimuth_tolerance.setSuffix("°")
        self.azimuth_tolerance.setPrefix("±")
        similar.addRow(self.tr("方位角の差"), self.azimuth_tolerance)
        self.min_overlap = QSpinBox()
        self.min_overlap.setRange(0, 100)
        self.min_overlap.setSuffix("%")
        similar.addRow(self.tr("重なりの下限"), self.min_overlap)
        back = QPushButton(self.tr("通常の検索に復帰"))
        back.clicked.connect(self.normal_search)
        similar.addRow(back)
        self.similar.hide()
        self.body.addWidget(self.similar)

    def _build_list(self) -> None:
        """「検索」, the list of the images found and what goes on under it."""
        row = QHBoxLayout()
        self.search_button = emphasize(QPushButton(self.tr("検索")))
        # (A lambda: clicked's `checked` is not passed on to search.)
        self.search_button.clicked.connect(lambda: self.search())
        row.addWidget(self.search_button)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        # 分担 (`assignments`): who works which image, and only those nobody has taken.
        self.unworked_only = QCheckBox(self.tr("未着手のみ"))
        self.unworked_only.setToolTip(self.tr("まだ誰も担当にしていない画像のみ一覧に表示（分担）"))
        self.unworked_only.toggled.connect(lambda _on: self._apply_work_filter())
        row.addWidget(self.unworked_only)
        self.body.addLayout(row)

        self.model = CatalogModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.doubleClicked.connect(lambda index: self._activated(self.model.records[index.row()]))
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.model.layoutChanged.connect(self._redraw)
        self.model.layoutChanged.connect(self._apply_work_filter)
        self.body.addWidget(self.table, 1)
        # A long 画像 ID cut in the middle to the list's width (tsudo 2026-12-04).
        self.table_fit = ElidedColumn(self.table, self.id_column)
        # 「地域を表示」: a search over a 管理番号リスト with each image's areas (ui/catalog_area_tree.py), in the list's place.
        self._build_area_tree()
        row.insertWidget(row.indexOf(self.unworked_only), self.by_area)
        # 「続きを読む」: the next `maxResults` (older) images of the search listed, under the list.
        self.more_button = QPushButton()
        self.more_button.setToolTip(self.tr("この検索の続き（さらに古い画像）を一覧に追加。範囲と条件は検索したときのまま"))
        self.more_button.clicked.connect(self.read_more)
        self.more_button.hide()
        self.body.addWidget(self.more_button)
        # 「ビュー」: the columns, the sort and the search conditions kept under a name (per user).
        self.views = ListViews("catalog", self.table, {
            "catalog": self.catalog_box, "area": self.area_box, "savedArea": self.saved_box, "areaList": self.list_box, "acquiredFrom": self.acquired_from, "acquiredTo": self.acquired_to,
            "registeredFrom": self.registered_from, "registeredTo": self.registered_to, "systemFrom": self.system_from,
            "systemTo": self.system_to, "sensor": self.sensor_box, "maxAngle": self.max_angle, "azimuthFrom": self.azimuth_from,
            "azimuthTo": self.azimuth_to, "where": self.where, "unworkedOnly": self.unworked_only, "keyword": self.keyword,
            # Last, after the conditions: a view kept while 詳細条件 was a check box, unchecked (its conditions then unused),
            # reads as none (tsudo 2026-11-28); a view kept since has `true`.
            "more": (lambda: True, lambda on: None if on else self.clear_more()),
        }, self._view_applied, self)
        row.addWidget(self.views.button)
        #: The 分担 of the listed images read again every minute while the dock is shown.
        self._work_asked = 0
        self._work_timer = QTimer(self)
        # Every 3 minutes (2026-11-19: every minute, with 200 people, was 2 requests a second for this column alone).
        self._work_timer.setInterval(180_000)
        self._work_timer.timeout.connect(self.load_work)
        #: The 画像の評価 of the listed images asked (a newer list drops the answers of an older one).
        self._ratings_asked = 0

    def _build_options(self) -> None:
        """How an image opens: what closes before it, where the map goes, its CRS and its 向き."""
        # 「前の画像を閉じる」 (tsudo, 2026-11-10): looking through images one after another, the one opened before closes.
        self.close_previous = QCheckBox(self.tr("前の画像を閉じる"))
        self.close_previous.setToolTip(self.tr("画像を開く・ファイルなしで記録するとき、前にここから開いた画像を地図から外す"
                                               "（ファイルなしの画像は観測記録の一覧から外す。記録は残る。PC ごとに記憶）"))
        self.close_previous.setChecked(image_prefs.close_previous())
        self.close_previous.toggled.connect(image_prefs.set_close_previous)
        #: The layers opened last with 「前の画像を閉じる」 on (their ids), which close when the next images open.
        self.last_opened: list[str] = []
        #: The images recorded here last without their files with it on (their ids), which go off 観測記録's list then.
        self.last_listed: list[str] = []
        #: While several catalogs' images open at once (open_records_of): the layers opened and the images listed
        #: so far, closed by none of them (those opened before close once all are).
        self._together: Optional[tuple[list[str], list[str]]] = None
        #: Whether the map was turned for one of them already (「向き」: the first decides, as among a catalog's images).
        self._together_turned = False
        #: While images open that must stay with those opened before (判読の練習's two images of 変化): 「前の画像を閉じる」
        #: neither closes anything for them nor counts them as 「前の画像」 (open_from_catalogs keep_previous).
        self._keeping = False
        # 「開いた画像へ移動」 (tsudo, 2026-11-10): the map goes to the images opened (all of a record's files, or of several records).
        self.zoom_opened = QCheckBox(self.tr("開いた画像へ移動"))
        self.zoom_opened.setToolTip(self.tr("画像を開くとき、その画像の範囲へ地図を移動（PC ごとに記憶）"))
        self.zoom_opened.setChecked(image_prefs.zoom_to_opened())
        self.zoom_opened.toggled.connect(image_prefs.set_zoom_to_opened)
        # 「投影法を画像に合わせる」・「向き」 (tsudo, 2026-11-25): the map in the image's CRS, turned as it was taken (ui/map_orient.py).
        self.match_crs = QCheckBox(self.tr("投影法を画像に合わせる"))
        self.match_crs.setToolTip(self.tr(
            "画像を開くとき、地図の投影法をその画像の座標系に（経緯度の画像・GCP や RPC で置かれた画像は、画像の中心の UTM 帯）。"
            "開いた画像をすべて閉じると元に戻す（PC ごとに記憶）"))
        self.match_crs.setChecked(image_prefs.match_crs())
        self.match_crs.toggled.connect(image_prefs.set_match_crs)
        self.orientation_box = QComboBox()
        for key in ORIENTATIONS:
            self.orientation_box.addItem(self.tr(ORIENTATION_LABELS[key]), key)
        self.orientation_box.setCurrentIndex(max(0, self.orientation_box.findData(image_prefs.map_orientation())))
        self.orientation_box.setToolTip(self.tr(
            "画像を開くとき（ファイルなしで記録するときも）、地図を回してこの向きを上に（PC ごとに記憶）\n"
            "北が上: 回さない\n"
            "撮像方向が上: 衛星から地上を見る向きを上に（衛星が画面の下。光学の斜め撮りではビルが上へ倒れて見える）\n"
            "衛星が上: 衛星を画面の上に（SAR の影が下へ伸びる）\n"
            "進行方向が上: 衛星の進む向きを上に（SAR）\n"
            "方位はカタログの方位角、クイック幾何補正で入力した方角、画像のメタデータの順に探す（ファイルなしの画像はカタログの方位角だけ）。"
            "不明なとき・ほぼ真下から撮った光学画像は北が上のまま。開いた画像をすべて閉じると元に戻す"))
        self.orientation_box.currentIndexChanged.connect(lambda _i: image_prefs.set_map_orientation(self.orientation_box.currentData()))
        #: Puts the map in the image's CRS and turns it, and back when those images close (ui/map_orient.py; shared with 画像補正).
        self.orienter = shared_orienter(self.canvas, self)
        self.orienter.said.connect(self._orienter_said)

    def _build_actions(self) -> FlowLayout:
        """What is done with the images chosen, on the dock and in 「その他 ▾」."""
        # Under the list (tsudo 2026-11-28, 点検 9): 開く (or ファイルなしで記録)・範囲へ移動・地図で選択 and 「その他 ▾」;
        # the rest in 「その他」's menu and the list's right-click menu (`actions`), the options in 「▶ 開き方と表示」.
        buttons = FlowLayout()
        #: The buttons on the dock: open, record, zoom, pick, more.
        self.buttons: dict[str, QPushButton] = {}
        #: What can be done with the chosen images, in 「その他 ▾」 and the right-click menu (open, record, zoom too; not `actions`, QWidget's).
        self.image_actions: dict[str, QAction] = {}
        tips = {
            "open": self.tr("選んだ画像をラスターレイヤーとして開く（ダブルクリックでも）"),
            "zoom": self.tr("選んだ画像の範囲へ地図を移動"),
            "copy": self.tr("選んだ画像のファイルのパスをクリップボードへ"),
            "layer": self.tr("一覧の画像の範囲を地物レイヤーとして追加（属性つき）"),
            "similar": self.tr("選んだ画像と同じ場所を写した画像を探す"),
            "pick": self.tr("地図上の範囲をクリックして一覧の画像を選択"),
            "folder": self.tr("選んだ画像のフォルダをエクスプローラーで開く（パスの読み替えがあれば、読み替えた先にあるときはそちら。"
                              "画像ファイルはそのファイルを選んだ状態で）"),
            "event": self.tr("選んだ画像をイベントに追加"),
            "join": self.tr("分割されたシーンを 1 枚の画像（結合画像）にして開く。複数選ぶか、1 件選んでつながるシーンを探す。"
                            "結合はほかの人にも効き、どのシーンを開いても結合画像として開く"),
            "unjoin": self.tr("選んだシーンの結合画像を解いて、シーンを別々の画像に戻す（ほかの人にも効く）"),
            "record": self.tr("選んだ画像を、画像ファイルを開かずに観測記録の画像一覧へ（ID・撮像日時・範囲はカタログから。"
                              "生データが別システムにしかない画像に。ダブルクリックでも）。背景地図の上をクリックして記録"),
        }
        on_dock = ("open", "record", "zoom")
        for key, text, slot in [
            ("open", self.tr("開く"), lambda: self.open_records(self.chosen())),
            ("record", self.tr("ファイルなしで記録"), lambda: self.record_without_files()),
            ("zoom", self.tr("範囲へ移動"), self.zoom_to_chosen),
            ("copy", self.tr("パスをコピー"), self.copy_paths),
            ("folder", self.tr("フォルダを開く"), lambda: self.open_folders()),
            ("layer", self.tr("レイヤーとして追加"), self.add_layer),
            ("similar", self.tr("類似画像の検索"), self._similar_of_chosen),
            ("event", self.tr("イベントに追加"), self.add_to_event),
            ("join", self.tr("結合して開く"), self.join_chosen),
            ("unjoin", self.tr("結合を解く"), self.unjoin_chosen),
        ]:
            action = QAction(text, self)
            action.setToolTip(tips[key])
            action.triggered.connect(lambda _on=False, slot=slot: slot())
            self.image_actions[key] = action
            if key in on_dock:
                button = QPushButton(text)
                button.setToolTip(tips[key])
                button.clicked.connect(action.trigger)
                # The button follows its action (shown, enabled) as the catalog and the choice change.
                action.changed.connect(lambda b=button, a=action: (b.setEnabled(a.isEnabled()), b.setVisible(a.isVisible())))
                buttons.addWidget(button)
                self.buttons[key] = button
        # 外部ソフトで開く (tsudo 2026-12-18, core/external_apps.py): the chosen images' files handed to a program of
        # `externalApps` (「ENVI で開く」, or 「外部ソフトで開く ▸」 for several), after 「フォルダを開く」.
        self.external = ExternalEntry(self, lambda app: self.open_externally(app), self.tr("選んだ画像のファイル"))
        self.image_actions["external"], self.image_actions["externals"] = self.external.actions()
        pick = QPushButton(self.tr("地図で選択"))
        pick.setToolTip(tips["pick"])
        pick.setCheckable(True)
        pick.toggled.connect(self._pick_toggled)
        buttons.addWidget(pick)
        self.buttons["pick"] = pick
        self.more_menu = QMenu(self)
        for key in ("copy", "folder", "external", "externals", "layer", "similar", "event", None, "join", "unjoin"):
            if key is None:
                self.more_menu.addSeparator()
            else:
                self.more_menu.addAction(self.image_actions[key])
        more = QPushButton(self.tr("その他"))
        more.setToolTip(self.tr("パスをコピー・フォルダを開く・外部ソフトで開く・レイヤーとして追加・類似画像の検索・イベントに追加・"
                                "結合して開く・結合を解く（一覧の右クリックでも）"))
        more.setMenu(self.more_menu)
        buttons.addWidget(more)
        self.buttons["more"] = more
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._list_menu)
        # The much used (ui/emphasis.py): 「開く」 every time; 「ファイルなしで記録」 is shown instead of it
        # in a catalog of images without files (`imageFiles: false`), so it is pressed every time there.
        emphasize(self.buttons["open"])
        emphasize(self.buttons["record"])
        return buttons

    def _build_footprints(self) -> None:
        """How the listed images are drawn on the map."""
        # 「フットプリント」: how the listed images are drawn on the map (filled ones hid the images opened under them).
        self.footprint_box = QComboBox()
        for text, style in ((self.tr("塗りつぶし"), "fill"), (self.tr("枠のみ"), "outline"), (self.tr("非表示"), "hidden")):
            self.footprint_box.addItem(text, style)
        self.footprint_box.setCurrentIndex(max(0, self.footprint_box.findData(image_prefs.footprint_style())))
        self.footprint_box.setToolTip(self.tr("地図上の画像の範囲（フットプリント）の表示\n"
                                              "塗りつぶし: 範囲を薄く塗る\n"
                                              "枠だけ: 塗らずに枠線だけ（画像 ID は範囲の上端に）\n"
                                              "非表示: 中心のアイコンも含めて地図に出さない（「地図で選択」のクリックは効く）"))
        # The icons at the footprints' middle (tsudo 2026-12-25, ui/catalog_icons.py).
        self.group_icons = QCheckBox(self.tr("重なったアイコンをまとめる"))
        self.group_icons.setToolTip(self.tr("フットプリントの中心のアイコン（光学・SAR・IR）が重なるとき、1 つにまとめて件数を表示。"
                                            "オフにすると画像ごとに 1 つずつ表示（PC ごとに記憶）"))
        self.group_icons.setChecked(image_prefs.group_icons())
        self.group_icons.setEnabled(self.footprint_box.currentData() != "hidden")
        self.group_icons.toggled.connect(self.set_group_icons)
        self.footprint_box.currentIndexChanged.connect(lambda _i: self.set_footprint_style(self.footprint_box.currentData()))

    def _build_options_fold(self, buttons: FlowLayout) -> None:
        """The buttons, and the options under them in 「開き方と表示」."""
        holder = QWidget()
        holder.setLayout(buttons)
        self.body.addWidget(holder)
        # The options under the buttons, one to a row (tsudo, 2026-11-25: 「ボタンはまとめて幅に応じて並べて、
        # チェックボックスは下段に1件1行」), in 「開き方と表示」 (ui/fold.py, tsudo 2026-11-28): its closed heading says them.
        self.options_fold = Fold(self.tr("開き方と表示"), "catalog/options")
        options = QVBoxLayout(self.options_fold.body)
        options.setContentsMargins(0, 0, 0, 0)
        options.setSpacing(2)
        options.addWidget(self.close_previous)
        options.addWidget(self.zoom_opened)
        options.addWidget(self.match_crs)
        self.orientation_row = QWidget()
        orientation_row = QHBoxLayout(self.orientation_row)
        orientation_row.setContentsMargins(0, 0, 0, 0)
        orientation_row.addWidget(QLabel(self.tr("向き")))
        orientation_row.addWidget(self.orientation_box)
        orientation_row.addStretch(1)
        options.addWidget(self.orientation_row)
        footprints = QWidget()
        footprint_row = QHBoxLayout(footprints)
        footprint_row.setContentsMargins(0, 0, 0, 0)
        footprint_row.addWidget(QLabel(self.tr("フットプリント")))
        footprint_row.addWidget(self.footprint_box)
        footprint_row.addStretch(1)
        options.addWidget(footprints)
        options.addWidget(self.group_icons)
        # 「ENVI と連携」 (tsudo 2026-12-22, qgis_io/external_auto.py): the images MIKAGE opens handed to that program too.
        self.link_boxes = LinkBoxes()
        self.link_boxes.changed.connect(self._summarize_options)
        options.addWidget(self.link_boxes)
        self.body.addWidget(self.options_fold)
        for check in (self.close_previous, self.zoom_opened, self.match_crs, self.group_icons):
            check.toggled.connect(self._summarize_options)
        for box in (self.orientation_box, self.footprint_box):
            box.currentIndexChanged.connect(self._summarize_options)
        self._summarize_options()

    def _list_menu(self, at, view=None) -> None:
        """
        The list's right-click menu (`view`: the list by area, else the list): what the buttons and 「その他」 do with the
        chosen images (those shown now).
        """
        view = view or self.table
        menu = QMenu(view)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)  # (one for every right-click otherwise stays)
        for key in ("open", "record", "zoom", None, "copy", "folder", "external", "externals", "layer", "similar", "event", None,
                    "join", "unjoin"):
            if key is None:
                menu.addSeparator()
            elif self.image_actions[key].isVisible():
                menu.addAction(self.image_actions[key])
        self._menu = menu
        menu.popup(view.viewport().mapToGlobal(at))

    def _summarize_options(self, *_args) -> None:
        """「開き方と表示」's closed heading: the options changed from the first ones (those shown for the catalog), shortly."""
        if getattr(self, "options_fold", None) is None:  # the catalog chosen while the dock is still being made
            return
        parts = [text for check, on, text in ((self.close_previous, False, self.tr("前を閉じない")),
                                              (self.zoom_opened, False, self.tr("移動しない")),
                                              (self.match_crs, True, self.tr("投影法を合わせる")))
                 if not check.isHidden() and check.isChecked() == on]
        if not self.orientation_row.isHidden() and self.orientation_box.currentData() not in (None, ORIENTATIONS[0]):
            parts.append(self.orientation_box.currentText())
        if self.footprint_box.currentData() != "outline":
            parts.append(self.footprint_box.currentText())
        if not self.group_icons.isChecked():
            parts.append(self.tr("アイコンをまとめない"))
        parts += self.link_boxes.on_texts()
        self.options_fold.set_summary("・".join(parts))

    def _view_applied(self) -> None:
        """A view chosen: the list searched again with its conditions (when it was searched before)."""
        if self.model.records:
            self.search()

    # --- Form -------------------------------------------------------------------------------------

    def id_column(self) -> int:
        """The list's column of the image ID (-1 for none)."""
        return next((i for i, c in enumerate(self.model.columns) if c.key == "id"), -1)

    def catalogs(self) -> list[CatalogConfig]:
        """
        The settings file's catalogs shown now; for 判読練習の指導者 also those shown while practising only
        (imageCatalogs[].mode "training"), after them (the exercises' images: their exercises are made in production).
        """
        config = self.context.config
        practice = config.practice_catalogs if self.allows(roles.PRACTICE_CATALOGS) else []
        return [*config.image_catalogs, *practice]

    def catalog_label(self, catalog) -> str:
        """
        A catalog's name in the list: 「（練習用）」 after a practice-only one's (shown in production to 判読練習の
        指導者); an entry's (a group's versions, 「すべてのカタログ」) its own.
        """
        if isinstance(catalog, CatalogEntry):
            return catalog.label
        if any(catalog is c for c in self.context.config.practice_catalogs):
            return self.tr("{label}（練習用）").format(label=catalog.label)
        return catalog.label

    def entries(self) -> list[CatalogEntry]:
        """
        The catalog box's entries (tsudo 2026-12-02, core/catalog/cross.py): 「すべてのカタログ」 first (two or more to
        search; while practising last, the sample catalog first as the tutorial has it), then each catalog, a group's
        versions as one (its name); the practice-only ones last, as one each.
        """
        catalogs = self.catalogs()
        key = tuple(id(c) for c in catalogs)
        if self._entries[0] != key:
            practice = self.context.config.practice_catalogs
            shown = [c for c in catalogs if not any(c is p for p in practice)]
            extra = [c for c in catalogs if any(c is p for p in practice)]
            self._entries = (key, catalog_entries(shown, lambda text: self.tr(text) if text == ALL_LABEL else text,
                                                  every_last=training_io.active() is not None) +
                             catalog_entries(extra, lambda text: self.tr("{label}（練習用）").format(label=text), every=False))
        return self._entries[1]

    def entry(self) -> Optional[CatalogEntry]:
        """The entry chosen in the catalog box; None without catalogs."""
        i = self.catalog_box.currentIndex()
        entries = self.entries()
        return entries[i] if 0 <= i < len(entries) else None

    def catalog(self) -> Optional[CatalogConfig]:
        """The catalog of the entry chosen (a group's or 「すべてのカタログ」's first: where one catalog is needed)."""
        entry = self.entry()
        return entry.first if entry is not None else None

    def catalog_of(self, record: CatalogRecord) -> Optional[CatalogConfig]:
        """The catalog a listed record is of (its own; else the list's)."""
        return record.catalog or self._shown_catalog

    def catalog_now(self, catalog: CatalogConfig) -> CatalogConfig:
        """A catalog as the settings file says now (the file read again since: core/catalog/config.catalog_now); itself when gone."""
        return catalog_now(self.catalogs(), catalog) or catalog

    def _entry_now(self, entry: CatalogEntry) -> CatalogEntry:
        """An entry with its catalogs as the settings file says now; itself when they are."""
        catalogs = [self.catalog_now(c) for c in entry.catalogs]
        same = all(a is b for a, b in zip(catalogs, entry.catalogs))
        return entry if same else CatalogEntry(entry.label, catalogs, entry.kind)

    def records_now(self, records) -> list[CatalogRecord]:
        """
        Images found before the settings file was read again, put to their catalogs as they are now (in place: a list
        ミカゲと話す or an event keeps, a search answered since), so that they open by today's `imagePatterns`・`fields`.
        """
        records = list(records)
        follow_settings(records, self.catalogs())
        return records

    def _list_now(self) -> None:
        """
        The settings file was read again: the images listed stay, put to their catalogs as they are now (tsudo
        2026-12-28: 公開した設定を読み込んでも、`imagePatterns` は前のまま), as those kept for the next opening are.
        """
        if self._shown_entry is not None:
            self._shown_entry = self._entry_now(self._shown_entry)
            self._shown_catalog = self._shown_entry.first
        if self.reference is not None:
            record, catalog = self.reference
            self.records_now([record])
            now = self.catalog_now(catalog)
            if now is not catalog and record.catalog is None:
                reread(record, now)  # (read back from a layer: without its catalog)
            self.reference = (record, now)
        self.records_now(self._scene_records().values())
        changed = False
        if self._listed is not None:
            self._listed.entry = self._entry_now(self._listed.entry)
            changed = self._listed.merger.follow(self._listed.entry, self.catalogs())
        if follow_settings(self.model.records, self.catalogs()) or changed:
            self.model.records_changed()
            self._redraw()
            self.load_ratings(new_only=True)

    def _config_changed(self) -> None:
        current = self.catalog_box.currentText()
        self.catalog_box.blockSignals(True)
        self.catalog_box.clear()
        for e in self.entries():
            self.catalog_box.addItem(e.label)
        i = self.catalog_box.findText(current)
        if i > 0 and self.entries()[i].kind == "all":
            i = 0  # Practice started with 「すべてのカタログ」 chosen: the sample catalog, first, as the tutorial has it.
        self.catalog_box.setCurrentIndex(i if i >= 0 else 0)
        self.catalog_box.blockSignals(False)
        self.layers = {}
        self.image_actions["event"].setVisible(self.context.config.events is not None)
        self._show_external()
        self.unworked_only.setVisible(self.context.config.assignments is not None)
        if self.context.config.assignments is None:
            self.unworked_only.setChecked(False)
        self.search_button.setEnabled(bool(self.catalogs()))
        none = self.tr("画像カタログなし（管理者に連絡: imageCatalogs）")
        if not self.catalogs():
            self.status.setText(none)
        elif self.status.text() == none:
            # Said while the settings file was not read yet (the dock is made before it is): no longer so.
            self.status.setText("")

        self._list_now()
        if self._listed is not None:
            # 「続きを読む」 asks the catalogs as they are now (`maxResults`, the token); one no longer there has no 続き.
            for part in self._listed.parts:
                found = catalog_now(self.catalogs(), part.catalog)
                if found is None:
                    part.next_offset = None
                else:
                    part.catalog = found
            self._show_more()
        self._catalog_changed()

    def roles_changed(self) -> None:
        """
        「ファイルなしで記録」: for those who record observations; the catalogs shown while practising only:
        for 判読練習の指導者 (core/roles.py).
        """
        self._show_file_buttons()
        if [self.catalog_box.itemText(i) for i in range(self.catalog_box.count())] != [e.label for e in self.entries()]:
            self._config_changed()


    # --- Tasks ------------------------------------------------------------------------------------


    # --- Searching --------------------------------------------------------------------------------


    # --- 分担 -------------------------------------------------------------------------------------


    # --- 類似画像の検索 ---------------------------------------------------------------------------


    # --- The list and the map ---------------------------------------------------------------------


    # --- 「保存した範囲」 ---------------------------------------------------------------------------


    # --- Opening ----------------------------------------------------------------------------------


    #: The 「観測記録」 dock (plugin.py sets it).
    observations: Optional[Callable[[], object]] = None


    # --- 開いた画像の履歴・画像 ID で開く (tsudo 2026-11-18) ---------------------------------------


    #: The 「イベント」 dock (plugin.py sets it).
    event_linker: Optional[Callable[[], object]] = None
    #: The satellite's direction typed in クイック幾何補正 for a layer's image (features/images.py sets it), for 「向き」.
    typed_toward: Optional[Callable[[object], Optional[float]]] = None


    #: Shows a folder in Explorer (qgis_io/file_manager.py; tests replace it).
    show_folder = staticmethod(show_folder)
    #: 「フォルダを開く」 opens at most this many windows (several images chosen).
    MAX_FOLDERS = 5

    def close_down(self) -> None:
        # Tasks left running (a request waiting on the network) stop with the dock.
        for task in list(self._tasks):
            task.cancel()
        self.buttons["pick"].setChecked(False)
        self.draw_button.setChecked(False)
        self.draw_tool.remove()
        self._opened_timer.stop()
        for signal in (QgsProject.instance().layersAdded, QgsProject.instance().layersRemoved):
            try:
                signal.disconnect(self._layers_changed)
            except (TypeError, RuntimeError):
                pass
        try:
            self.orienter.said.disconnect(self._orienter_said)
        except (TypeError, RuntimeError):
            pass
        release_orienter(self.orienter, self)
        try:
            keeper_of(self.context).changed.disconnect(self._joins_changed)
        except (TypeError, RuntimeError):
            pass
        if self.overlay is not None:
            self.overlay.remove()
            self.overlay = None
