"""
The dock 「AI 結果」: what another AI system found in the image opened
from the image catalog, read from the settings file's `aiResultSources`
(Esri feature layers of points or polygons, by the image id), and what the
plugin's own 「物体検出（AI）」 found (its layers in the project), listed
and drawn on the map, and the chosen ones recorded as observations (観測記録),
a polygon at its point inside with its long side as the length.

A detection run shows its image's results here when its layer comes; the
layer is the list's own (no copy): choosing there chooses here, and what the
person changes in it (a class corrected, a false one deleted) is what is
recorded.

It follows the image: when an image is opened from the catalog, or a layer
opened from it becomes the active one, its results are read (once per
image; 「最新を取得」 reads them again) and the layers of the image before
are replaced. A result already recorded (its tag in a record's note) is
marked 取り込み済み and is not recorded again.

Review first what the AI is least sure of (能動学習, core/ai/review): the
list puts first the results neither recorded nor rejected under 「確認不要の
確信度」 (要確認), least sure first. 「正（記録して次へ）」 records the chosen
one, 「誤検出（次へ）」 records a small area (誤検出) around it as nothing
there, and both move to the next one to look at. Both are training data for
「AI 学習（物体検出）」 (a labelled object, a window of background around what
the model mistook); 「確認結果で追加学習…」 opens it on the image and the
model, to train it further.

Each result not yet recorded is matched with the things of the images
before and after (継続, core/obs/continuation): a sure one is recorded as
that thing (「継続: 船舶-3」 chosen in the 継続 column), an unsure one offers
the things it may be (recorded as a new thing unless one is chosen).

The `detectionOutputs` tables (「検出結果を DB へ転記」, the plugin's and the
viewer's) are read too (core/ai_results.result_sources), so what one person
detected and sent is reviewed by others. A result the person's own
detection layer sent there is listed once, as the layer's; recorded (or
rejected) from either, it is 取り込み済み (誤) in both: the record's note carries
the table's tag too, and one recorded from the layer before it was sent is
known by its run and place.

The results follow the image's 位置ずらし (ai_shift_io, tsudo 2026-12-02):
another system's, placed by the image's own file, are drawn and recorded
moved as far as the image is (their pixel the file's, as before); a detection
layer is moved with its image, and its rows read again.

The viewer has no such dock (its AI only writes results, 「DB へ転記」).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Optional

from qgis.core import (
    QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsVectorLayer, QgsWkbTypes,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QSize, QTimer
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QWidget,
)

from ..core import buildings as bl
from ..core.ai.api import DetectModelConfig
from ..core.ai.api import ACCEPTED, REJECTED_STATE, SURE_SCORE, TO_REVIEW, is_rejection, queue, rejected_tags, review_order, state_of
from ..core.ai_results import (
    AiResult, AiResultSource, detected_kind, import_entry, kind_for, origin_for, recorded_tags, result_sources, result_tag, rules_for,
    same_run,
)
from ..core.obs.api import AUTO, CANDIDATE, Continuation, ContinuationFound as Found, continuations, score_text
from ..core.obs.api import living, of_layer_run, outline_of
from ..qgis_io import ai_shift_io, shift_io
from ..qgis_io.image_joins_io import keeper_of
from ..qgis_io.ai_results_io import RESULTS_OF, ROW, add_above, fetch, geometry_of, mark_imported, place_of, results_layer, ring_of
from ..qgis_io.ai_transfer_io import sent_ids
from ..qgis_io.catalog_io import CATALOG_URL, images_closed, results_of_closed
from ..qgis_io.detection_results import detection_layers, detection_results, image_ids_of, is_detection_layer, local_source
from ..qgis_io.obs_images import IMAGE_ID, background_layer, image_layers, observed_image, scenes_open
from ..qgis_io.pixel_place import original_placement, pixel_in
from ..qgis_io.review_io import rejection_ring
from ..qgis_io.tasks import Cancelled, current_feedback, error_text, run_task
from .class_choice import ask_class_names
from .docks import PluginDock, ask_no, plain_label, plain_tip
from .emphasis import LIGHT, emphasize
from .flow_layout import FlowLayout
from .last_inputs import InputMemory
from .list_views import column_menus

TITLE = "AI 結果"
#: The edits of a detection layer that read its results again.
EDITS = ("featureAdded", "featuresDeleted", "attributeValueChanged", "geometryChanged", "editingStopped")
#: The list's orders: for review (要確認 first, least sure first), as read.
ORDERS = ("確認優先（確信度の低い順）", "取得順")
#: 「未取り込みをすべて取り込み」 asks first above this many.
ASK_OVER = 20
#: The list's column of the review state.
REVIEW_COLUMN = 7
#: The list's column of the building each result is in (建物台帳, 段階 3).
BUILDING_COLUMN = 8
#: A table's point result is the one recorded from a detection layer this near (m).
SAME_POINT_M = 2.0


def _tr(text: str) -> str:
    return QCoreApplication.translate("AiResultsDock", text)


def _continue_tip(c: Continuation) -> str:
    """The 継続 column's tip: why it continues without asking (the rule that holds), or that it may."""
    if c.tier != AUTO:
        rules = sorted({o.rule.text for o in c.options if o.rule is not None and not o.rule.default})
        if rules:
            return _tr("継続の候補あり（ルール「{r}」に当てはまるが、紛らわしいものがある）: 選ぶと継続として記録").format(r="」「".join(rules))
        return _tr("継続の候補あり（近いが不確か）: 選ぶと継続として記録")
    rule = c.pick.rule if c.pick is not None else None
    if rule is None or rule.default:
        return _tr("自動で継続（近く、分類と長さが合い、紛らわしいものなし）")
    return _tr("自動で継続（ルール「{r}」に当てはまる）").format(r=rule.text)


def catalog_image_id(layer) -> Optional[str]:
    """The catalog's image id of a layer opened from the catalog; None for other layers."""
    if not isinstance(layer, QgsRasterLayer):
        return None
    image_id = layer.customProperty(IMAGE_ID)
    return str(image_id) if image_id and layer.customProperty(CATALOG_URL) else None


def source_image_id(layer) -> Optional[str]:
    """
    The id to ask the external AI results of: the catalog's for a layer opened
    from the catalog, else the observation book's (its file name) for an image
    file opened by hand; None for other layers (a basemap, a web service).
    """
    found = catalog_image_id(layer)
    if found or not isinstance(layer, QgsRasterLayer) or layer.providerType() != "gdal":
        return found
    return raster_image_id(layer)


def raster_image_id(layer) -> Optional[str]:
    """The id the observation book (and so the plugin's detection) gives an image layer."""
    if not isinstance(layer, QgsRasterLayer):
        return None
    try:
        return observed_image(layer).id
    except Exception:  # noqa: BLE001 (a layer the book cannot read)
        return None


class AiResultsDock(PluginDock):
    """The image's AI results (external, and the plugin's own detection), and what records them as observations."""

    def __init__(self, iface, context, open_settings: Callable[[], None], observations: Callable[[], Any],
                 parent: Optional[QWidget] = None):
        super().__init__("SatObsAiResults", _tr(TITLE), context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        #: The observations dock (its book and `do`).
        self.observations = observations
        self.image_id: Optional[str] = None
        #: Results by image id, read once: each source's results (or why it could not be read).
        self.cache: dict[str, list[tuple[AiResultSource, list[AiResult], Optional[str]]]] = {}
        #: The rows of the list: (source, result).
        self.rows: list[tuple[AiResultSource, AiResult]] = []
        self.layers: list[QgsVectorLayer] = []
        self.imported: set[str] = set()
        #: The results recorded as wrong (誤検出, an area around each), by tag.
        self.rejected: set[str] = set()
        #: The classes chosen for class names the classification does not have (「ship」), by name: asked once, until QGIS
        #: closes (分類の必須化, 2026-12-24); and the window that asks.
        self.class_kinds: dict[str, str] = {}
        self.ask_classes = ask_class_names
        #: What each row (not recorded yet) may continue, by row.
        self.continued: dict[int, Continuation] = {}
        #: The thing chosen to continue, by result tag ("" for a new thing), when not the one matched.
        self.picks: dict[str, str] = {}
        #: The rows of the plugin's own detection: the layer and the feature, by row.
        self.local_rows: dict[int, tuple[QgsVectorLayer, int]] = {}
        #: Another system's results as they came (where the image's file puts them), by tag, for those drawn moved with
        #: their image (位置ずらし): their pixel is found from it.
        self.as_read: dict[str, AiResult] = {}
        #: The detection layers followed (their edits read the list again), by layer id.
        self.watched: dict[str, tuple[QgsVectorLayer, list]] = {}
        #: The tags of results of detection layers recorded on the image, with the run and the point (or ring).
        self._run_marks: list[tuple[str, Optional[int], QgsPointXY]] = []
        self._run_rejects: list[tuple[str, Optional[int], QgsGeometry]] = []
        #: Results of a detectionOutputs table not listed (the person's own layer has them), in the last list.
        self.hidden = 0
        #: What the detection layers followed sent to the detectionOutputs tables (_sent_maps), as last read.
        self._sent: dict[str, list[tuple[AiResultSource, dict[str, str]]]] = {}
        #: The read in flight (one at a time), and the image it reads.
        self._task = None
        self._reading: Optional[str] = None
        self._syncing = False
        #: Why no results are shown now (判読の練習: they would tell the answers); "" when they are.
        self.withheld = ""
        self._image_before: Optional[str] = None
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.setInterval(200)
        self._again.timeout.connect(self._show_again)
        #: The rows chosen are chosen again when the list is next read again (the image moved: the same results, moved).
        self._keep_chosen = False
        #: The result layers of images closed, taken out a moment later (not while the project removes the images).
        self._going: list[str] = []
        #: Those images (not shown again meanwhile as a layer of theirs is chosen).
        self._closed: set[str] = set()
        self._close_later = QTimer(self)
        self._close_later.setSingleShot(True)
        self._close_later.setInterval(0)
        self._close_later.timeout.connect(self._remove_closed)
        #: The building of 建物台帳 each result is in (None: none), by result tag, as read (建物台帳 段階 3).
        self.building_at: dict[str, Optional[bl.LedgerBuilding]] = {}
        #: place_of each result read (by id, with the result itself): worked out once (_place).
        self._places: dict[int, tuple] = {}
        #: The tags being read, and the read in flight.
        self._building_asked: set[str] = set()
        self._building_task = None

        head = QHBoxLayout()
        self.image_label = plain_label(QLabel())
        self.image_label.setWordWrap(True)
        self.reload_button = QPushButton(_tr("最新を取得"))
        self.reload_button.setToolTip(_tr("この画像の最新の結果を取得"))
        self.reload_button.clicked.connect(lambda: self.load(self.image_id, again=True))
        head.addWidget(self.image_label, 1)
        head.addWidget(self.reload_button)
        self.body.addLayout(head)

        filters = QHBoxLayout()
        filters.addWidget(QLabel(_tr("確信度の下限")))
        self.min_score = QDoubleSpinBox()
        self.min_score.setRange(0, 1)
        self.min_score.setSingleStep(0.05)
        self.min_score.setDecimals(2)
        self.min_score.setToolTip(_tr("これより低い結果は一覧と地図から除外（確信度のない結果は常に表示）"))
        # The lower limit last set is kept (入力の初期値の記憶).
        InputMemory("ai_results", {"min_score": self.min_score}).restore()
        self.min_score.valueChanged.connect(lambda _v: self.show_results())
        self.min_score_memory = InputMemory("ai_results", {"min_score": self.min_score}).watch()
        filters.addWidget(self.min_score)
        filters.addStretch(1)
        self.body.addLayout(filters)

        review = QHBoxLayout()
        review.addWidget(QLabel(_tr("並び")))
        self.order = QComboBox()
        for text in ORDERS:
            self.order.addItem(_tr(text), text)
        self.order.setToolTip(_tr("確認優先: 要確認（未取り込み・誤検出でもなく確信度が「確認不要」未満）を確信度の低い順に先頭へ"))
        review.addWidget(self.order)
        review.addWidget(QLabel(_tr("確認不要の確信度")))
        self.sure = QDoubleSpinBox()
        self.sure.setRange(0, 1.01)
        self.sure.setSingleStep(0.05)
        self.sure.setDecimals(2)
        self.sure.setValue(SURE_SCORE)
        self.sure.setToolTip(_tr("これ以上の結果は AI を信頼して要確認に含めない（1.01 ですべて要確認）"))
        review.addWidget(self.sure)
        review.addStretch(1)
        self.body.addLayout(review)
        memory = {"order": self.order, "sure": self.sure}
        InputMemory("ai_results_review", memory).restore()
        self.order.currentIndexChanged.connect(lambda _i: self.show_results())
        self.sure.valueChanged.connect(lambda _v: self.show_results())
        self.review_memory = InputMemory("ai_results_review", memory).watch()

        self.list = QTreeWidget()
        self.list.setHeaderLabels([_tr("取り込み"), _tr("出どころ"), _tr("クラス"), _tr("確信度"), _tr("種別"), _tr("名前"), _tr("継続"), _tr("確認"), _tr("建物")])
        self.list.setRootIsDecorated(False)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.itemSelectionChanged.connect(self._list_selected)
        self.list.itemDoubleClicked.connect(lambda item, _c: self.zoom_to([self.list.indexOfTopLevelItem(item)]))
        self.body.addWidget(self.list, 1)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.list_columns = column_menus("ai-results", self.list, self)

        buttons = QHBoxLayout()
        self.import_button = QPushButton(_tr("選択を観測記録へ取り込み"))
        self.import_button.setToolTip(_tr("一覧か地図で選んだ結果を、この画像の観測記録（ポイント）として記録。ポリゴンは内側の点と長辺・短辺（長さ・幅）で記録"))
        self.import_button.clicked.connect(lambda: self.import_rows(self.selected_rows()))
        self.import_all_button = QPushButton(_tr("未取り込みをすべて取り込み"))
        self.import_all_button.setToolTip(_tr("取り込み済み・誤検出を除く結果をすべて観測記録に（多いときは確認）"))
        self.import_all_button.clicked.connect(lambda: self.import_all())
        for b in (self.import_button, self.import_all_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.body.addLayout(buttons)

        # Wraps at a narrow dock (in a row, the dock at its usual width scrolled sideways).
        judge = FlowLayout()
        self.next_button = emphasize(QPushButton(_tr("次の要確認へ")), LIGHT)
        self.next_button.setToolTip(_tr("要確認のうち確信度の最も低い結果を選んで表示"))
        self.next_button.clicked.connect(lambda: self.next_to_review())
        self.accept_button = emphasize(QPushButton(_tr("正（記録して次へ）")))
        self.accept_button.setToolTip(_tr("選んだ結果を観測記録として記録（学習の教師データになる）し、次の要確認へ"))
        self.accept_button.clicked.connect(lambda: self.accept_rows(self.selected_rows()))
        self.reject_button = emphasize(QPushButton(_tr("誤検出（次へ）")))
        self.reject_button.setToolTip(_tr("選んだ結果を誤検出として、その周り（何もない所）を記録し、次の要確認へ。"
                                          "学習ではその周りを背景として学習。観測記録の一覧で誤検出を削除すると取り消し"))
        self.reject_button.clicked.connect(lambda: self.reject_rows(self.selected_rows()))
        self.train_button = QPushButton(_tr("確認結果で追加学習…"))
        self.train_button.setToolTip(_tr("この画像と、検出に使った学習済みモデル（あれば追加学習の元に）で「AI 学習（物体検出）」を開く"))
        self.train_button.clicked.connect(lambda: self.open_training())
        for b in (self.next_button, self.accept_button, self.reject_button, self.train_button):
            judge.addWidget(b)
        self.body.addLayout(judge)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)

        project = QgsProject.instance()
        project.layersAdded.connect(self._layers_added)
        project.layersWillBeRemoved.connect(self._layers_removed)
        self.iface.currentLayerChanged.connect(self._layer_chosen)
        context.configChanged.connect(self._config_changed)
        # 位置ずらし: the results follow their image (another system's drawn again, a detection layer read again once moved).
        shift_io.signals().moved.connect(self._image_moved)
        ai_shift_io.signals().followed.connect(self._layer_followed)
        for layer in detection_layers(project):
            self._watch(layer)
        self._render_head()

    # ---- the image ---------------------------------------------------------

    def sources(self) -> list[AiResultSource]:
        """aiResultSources, and the detectionOutputs tables read back."""
        return result_sources(self.context.config)

    def _config_changed(self) -> None:
        self.cache.clear()
        self._render_head()
        if self.image_id:
            self.load(self.image_id)

    def _layers_added(self, layers) -> None:
        found = []
        for layer in layers:
            if is_detection_layer(layer):
                self._watch(layer)
                # A detection run: its image's results.
                found += image_ids_of(layer)[:1]
        ids = [i for i in (source_image_id(layer) for layer in layers) if i] if self.sources() else []
        ids += found
        if ids:
            # The last image opened, or detected.
            self.load(ids[-1], reveal=True)

    def _detected_ids(self) -> set[str]:
        out: set[str] = set()
        for layer, _slots in self.watched.values():
            try:
                out.update(image_ids_of(layer))
            except RuntimeError:
                pass
        return out

    def _layer_chosen(self, layer) -> None:
        image_id = source_image_id(layer) if self.sources() else None
        if image_id is None and layer is not None and layer.id() in self.watched:
            ids = image_ids_of(layer)
            image_id = ids[0] if ids and self.image_id not in ids else None
        if image_id is None and self.watched:
            # An image the plugin's detection has results of.
            own = raster_image_id(layer)
            image_id = own if own and own in self._detected_ids() else None
        if image_id and image_id != self.image_id and image_id not in self._closed:
            self.load(image_id)

    def _image_moved(self, layer_id: str) -> None:
        """An image moved by 位置ずらし: the image shown, its results drawn again where it lies (a moment later: a group's all moved)."""
        layer = QgsProject.instance().mapLayer(layer_id)
        if self.image_id and isinstance(layer, QgsRasterLayer) and self.image_id in (ai_shift_io.image_id_of(layer), catalog_image_id(layer)):
            self._keep_chosen = True
            self._again.start()

    def _layer_followed(self, layer_id: str) -> None:
        """A detection layer moved with its image (its data changed, not in its edit buffer): read again."""
        if layer_id in self.watched and self.image_id:
            self._keep_chosen = True
            self._again.start()

    def _show_again(self) -> None:
        """The list read again (a detection layer edited, the image moved: then the rows chosen stay chosen)."""
        keep, self._keep_chosen = self._keep_chosen, False
        if not self.image_id:
            return
        chosen = {self.rows[i][1].tag for i in self.selected_rows() if i < len(self.rows)} if keep else set()
        self.show_results()
        for i, (_s, r) in enumerate(self.rows):
            if r.tag in chosen:
                item = self.list.topLevelItem(i)
                if item is not None:
                    item.setSelected(True)

    def _watch(self, layer: QgsVectorLayer) -> None:
        if layer.id() in self.watched:
            return
        slots = []
        for name in EDITS:
            slot = lambda *_a: self._again.start()  # noqa: E731
            getattr(layer, name).connect(slot)
            slots.append((name, slot))
        selected = lambda *_a, lyr=layer: self._map_selected(lyr)  # noqa: E731
        layer.selectionChanged.connect(selected)
        slots.append(("selectionChanged", selected))
        self.watched[layer.id()] = (layer, slots)

    def _unwatch(self, layer_id: str) -> None:
        layer, slots = self.watched.pop(layer_id, (None, []))
        for name, slot in slots:
            try:
                getattr(layer, name).disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def _layers_removed(self, ids) -> None:
        gone = set(ids)
        self.layers = [layer for layer in self.layers if layer.id() not in gone]
        shown = {layer.id() for layer, _fid in self.local_rows.values()}
        for layer_id in gone & set(self.watched):
            self._unwatch(layer_id)
        if gone & shown:
            self.local_rows = {}
            self._again.start()
        self._images_going(gone)

    def _images_going(self, gone: set[str]) -> None:
        """
        Images closed (their layers removed from the project, by hand or
        otherwise) take the result layers this dock drew for them with them
        (tsudo 2026-11-27 「画像をアンロードしたらそこから読み込んだやつも消して
        ほしい」), as 「前の画像を閉じる」 does: not while another layer of the
        same image stays open, nor one with changes not saved yet. The plugin's
        own 「物体検出（AI）」 layers stay (not read by this dock: their results
        may not be saved anywhere else). The image shown: nothing listed until
        another is opened or chosen.
        """
        project = QgsProject.instance()
        rasters = [i for i in gone if isinstance(project.mapLayer(i), QgsRasterLayer)]
        closed = images_closed(rasters, project) if rasters else set()
        if not closed:
            return
        self._going += [i for i in results_of_closed(rasters, project, detections=False) if i not in gone]
        self._closed |= closed
        self._close_later.start()
        if self._image_before in closed:
            self._image_before = None
        if self.image_id in closed:
            self._forget(self.image_id)

    def _remove_closed(self) -> None:
        going, self._going = self._going, []
        self._closed = set()
        project = QgsProject.instance()
        there = [i for i in dict.fromkeys(going) if project.mapLayer(i) is not None]
        if there:
            project.removeMapLayers(there)

    def _forget(self, image_id: str) -> None:
        """The image shown closed: its rows no longer listed (its layers go with it)."""
        self._stop_reading()
        self._again.stop()
        self.image_id = None
        self.rows, self.local_rows, self.continued = [], {}, {}
        self.layers = []
        self.hidden = 0
        self._syncing = True
        try:
            self.list.clear()
        finally:
            self._syncing = False
        self._render_head()
        self.status.setText(_tr("画像 {id} を閉じたため、その結果の表示を終了").format(id=image_id))

    def _render_head(self) -> None:
        if self.image_id:
            self.image_label.setText(_tr("画像: {id}").format(id=self.image_id))
        elif self.sources():
            self.image_label.setText(_tr("画像を開くか「物体検出（AI）」を実行すると、その画像の結果を表示（カタログ外の画像はファイル名で検索）"))
        else:
            self.image_label.setText(_tr("「物体検出（AI）」を実行すると、その画像の結果を表示"))
        self.reload_button.setEnabled(bool(self.image_id))

    def load(self, image_id: Optional[str], again: bool = False, reveal: bool = False) -> None:
        """Shows the results of an image (read from every source, once unless `again`)."""
        if not image_id:
            return
        self.image_id = image_id
        self._render_head()
        if again:
            # The ledger may have changed too: its buildings asked again.
            self.building_at = {}
        if self.withheld:
            self.show_results()
            return
        if image_id in self.cache and not again:
            # Read before: the read of the image left stops, as when one not read yet is chosen (it went on, its
            # results kept for nothing shown; 最新を取得 of this one goes on).
            self._stop_reading(keep=image_id)
            self.show_results(reveal=reveal)
            return
        sources = self.sources()
        if not sources:
            # Only the plugin's own detection, read from the project's layers (a read of sources no longer set stops).
            self._stop_reading()
            self.cache[image_id] = []
            self.show_results(reveal=reveal)
            return
        self._stop_reading()
        client = self.context.esri()
        tokens = {s.url: None for s in sources}
        # A joined image (結合画像): the results of every scene (each asked by its own catalog id), as the image's.
        join = keeper_of(self.context).of(image_id)
        asked = list(join.scenes) if join is not None and join.id == image_id else scenes_open(image_id) or [image_id]
        self.status.setText(_tr("{id} の結果を取得中").format(id=image_id))

        def work(task):
            feedback = current_feedback()
            out = []
            for s in sources:
                try:
                    found = []
                    for one in asked:
                        found += fetch(client, s, one, tokens[s.url], cancelled=feedback.isCanceled if feedback else None)
                    out.append((s, found, None))
                except Cancelled:
                    raise
                except Exception as error:  # noqa: BLE001 (said per source)
                    out.append((s, [], error_text(error)))
                if task.isCanceled():
                    # Another image chosen meanwhile (or this one again): nothing kept. Said per source (「取消」, or
                    # 「想定外のエラー［E901］」 when the network stopped it), the read cancelled was kept as the image's
                    # results and shown when it was chosen again, nothing listed until 最新を取得.
                    raise Cancelled()
            return out

        def done(found) -> None:
            if self._task is reading:
                self._task = None
            self.cache[image_id] = found
            if image_id == self.image_id:
                self.show_results(reveal=reveal)

        def failed(message: str) -> None:
            # (A read cancelled by the next one ends after it started: that one stays the dock's.)
            if self._task is reading:
                self._task = None
            if image_id == self.image_id:
                self.status.setText(_tr("取得に失敗: {m}").format(m=message))

        self._task = reading = run_task(_tr("AI 結果の取得"), work, done, failed)
        self._reading = image_id

    def _stop_reading(self, keep: Optional[str] = None) -> None:
        """The read in flight cancelled (its answer no longer the dock's), unless it reads `keep`."""
        if self._task is None or (keep is not None and self._reading == keep):
            return
        try:
            self._task.cancel()
        except RuntimeError:
            pass  # already ended and deleted by the task manager
        self._task = None

    def withhold(self, why: str) -> None:
        """
        No results listed or drawn while `why` is said (判読の練習: they would tell the answers); when it is "", those
        of the image shown before (the exercise's images are closed by then).
        """
        if why == self.withheld:
            return
        if why and not self.withheld:
            self._image_before = self.image_id
        self.withheld = why
        if why:
            self._stop_reading()
            self.show_results()
            return
        before, self._image_before = self._image_before, None
        if before:
            self.load(before)
        else:
            self.image_id = None
            self._render_head()
            self.status.setText("")

    # ---- the list and the layers ----------------------------------------------

    def _book(self):
        dock = self.observations()
        return getattr(dock, "book", None) if dock is not None else None

    def _read_around(self, image_id: str) -> None:
        """The records around an image read (a shared store, in a task); then what is recorded and what the rows continue shown again."""
        dock = self.observations()
        if dock is None or getattr(self, "_reading_around", None) == image_id:
            return
        self._reading_around = image_id

        def done(_said) -> None:
            self._reading_around = None
            book = self._book()
            if image_id != self.image_id or book is None or book.needs_around(image_id):
                return  # another image now, or it could not be read (asked again later)
            self._refresh_imported()
            for row in range(len(self.rows)):
                self._render_state(row)
            self._match()

        def failed(_message: str) -> None:
            self._reading_around = None

        # (Read already for 観測記録, as when it is asked for both at once: nothing read, 観測記録 not drawn again.)
        dock.fetch(_tr("まわりの記録の取得"), lambda b: b.read_around(image_id), done, failed, changed=lambda said: said is not None)

    def _refresh_imported(self, expand: bool = True) -> None:
        """What is recorded (and recorded as wrong) on the image; `expand`: and which rows that makes 取り込み済み (誤) too."""
        book = self._book()
        records = living(book.records) if book is not None else []
        here = [o for o in records if o.image_id == self.image_id]
        # By the AI columns of the records and 誤検出 (2026-11-27: not their notes).
        self.imported = recorded_tags(here)
        areas = [a for a in (book.areas if book is not None else []) if a.deleted_at is None and a.image_id == self.image_id]
        self.rejected = rejected_tags(areas)
        tables = self._table_labels()
        # Those made from a detection layer's feature (not a table's row yet): known by its run and id, and by place in a table.
        self._run_marks = [(o.ai, QgsPointXY(o.lon, o.lat)) for o in here
                           if o.ai is not None and not o.ai.from_reading and o.ai.layer not in tables]
        self._run_rejects = []
        for a in areas:
            if is_rejection(a) and a.ai.layer not in tables and len(a.ring) >= 3:
                ring = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y, *_rest in a.ring]])
                self._run_rejects.append((a.ai, ring))
        if expand:
            self._sent = self._sent_maps()
            self._expand_states()

    def _sent_maps(self) -> dict[str, list[tuple[AiResultSource, dict[str, str]]]]:
        """What each detection layer followed sent to each detectionOutputs table (feature id → object id there), by layer id."""
        tables = [s for s in self.sources() if s.detections]
        out: dict[str, list[tuple[AiResultSource, dict[str, str]]]] = {}
        if not tables:
            return out
        for layer_id, (layer, _slots) in list(self.watched.items()):
            try:
                out[layer_id] = [(s, sent_ids(layer, s.url)) for s in tables]
            except RuntimeError:
                pass
        return out

    def _table_labels(self) -> set[str]:
        """The labels of the tables results are read from (an AI_LAYER naming none of them is a detection layer)."""
        try:
            return {s.label for s in self.sources()}
        except Exception:  # noqa: BLE001 (none then)
            return set()

    def _sent_to(self, row: int) -> list[tuple[str, str]]:
        """The detectionOutputs tables (their labels) and rows a row of a detection layer was sent to."""
        where = self.local_rows.get(row)
        if where is None:
            return []
        layer, fid = where
        try:
            sent = self._sent.get(layer.id(), [])
        except RuntimeError:
            return []
        return [(s.label, ids[str(fid)]) for s, ids in sent if str(fid) in ids]

    def _sent_as(self, row: int) -> Optional[tuple[str, str]]:
        """The table's row a detection layer's row is recorded as (the first it was sent to), None when not sent."""
        sent = self._sent_to(row)
        return sent[0] if sent else None

    def _aliases(self, row: int) -> list[str]:
        """The keys a row of a detection layer has in the detectionOutputs tables it was sent to."""
        return [result_tag(label, oid) for label, oid in self._sent_to(row)]

    def _expand_states(self) -> None:
        """
        The same result listed in one place but recorded (or rejected) from
        another: a detection layer's row sent to a table, recorded from the
        table (its tag there); a table's row recorded from the layer it came
        from (the layer's tag in the record; before it was sent, its run and place).
        """
        tables = self._table_labels()
        for row, (source, r) in enumerate(self.rows):
            if r.tag in self.imported or r.tag in self.rejected:
                continue
            if source.local:
                # Recorded from this feature of the layer (its run and id), before it was sent to a table.
                if any(of_layer_run(ai, r.key, r.detected_at, tables, source.label) for ai, _p in self._run_marks):
                    self.imported.add(r.tag)
                    continue
                if any(of_layer_run(ai, r.key, r.detected_at, tables, source.label) for ai, _ring in self._run_rejects):
                    self.rejected.add(r.tag)
                    continue
            aliases = self._aliases(row)
            if any(a in self.imported for a in aliases):
                self.imported.add(r.tag)
                continue
            if any(a in self.rejected for a in aliases):
                self.rejected.add(r.tag)
                continue
            if not source.detections or not (self._run_marks or self._run_rejects):
                continue
            g = geometry_of(r.geometry)
            if g is None or g.isEmpty():
                continue
            point = g.type() == QgsWkbTypes.GeometryType.PointGeometry
            box = g.boundingBox()
            if point:
                # About SAME_POINT_M around (degrees; latitude kept).
                box.grow(SAME_POINT_M / 111_000)
            if any(same_run(r.detected_at, ai.detected_at) and box.contains(p) and (point or g.contains(QgsGeometry.fromPointXY(p)))
                   for ai, p in self._run_marks):
                self.imported.add(r.tag)
                continue
            inside = g.pointOnSurface() if not point else g
            if any(same_run(r.detected_at, ai.detected_at) and ring.contains(inside) for ai, ring in self._run_rejects):
                self.rejected.add(r.tag)

    def state(self, row: int) -> str:
        """A row's review state (core/ai/review)."""
        return state_of(self.rows[row][1], self.imported, self.rejected, self.sure.value())

    def review_queue(self) -> list[int]:
        """The rows to look at, least sure first."""
        return queue([r for _s, r in self.rows], self.imported, self.rejected, self.sure.value())

    def show_results(self, reveal: bool = False) -> None:
        """The cached results of the image, those at or above the lowest score, listed and drawn."""
        if self.withheld:
            self.rows, self.local_rows = [], {}
            self._syncing = True
            try:
                self.list.clear()
            finally:
                self._syncing = False
            self._replace_layers([])
            self.status.setText(self.withheld)
            return
        found = self.cache.get(self.image_id or "", [])
        least = self.min_score.value()
        self._refresh_imported(expand=False)
        self._sent = self._sent_maps()
        # Every result kept: (source, result, its source's index (external) or its layer and feature (own)).
        read: list[tuple[AiResultSource, AiResult, Any]] = []
        problems = []
        book = self._book()
        taxonomy = book.kept_taxonomy() if book is not None and book.loaded else []
        # What the person's own detection layers sent to each table: listed as the layers' (they may still correct them).
        own: dict[str, set[str]] = {}
        for sent in self._sent.values():
            for s, ids in sent:
                own.setdefault(s.url, set()).update(ids.values())
        self.hidden = 0
        # 位置ずらし: another system's results (placed by the image's own file) drawn as far moved as the image.
        rasters = ai_shift_io.rasters_of(self.image_id or "") if found else []
        moved = ai_shift_io.any_moved(rasters)
        self.as_read = {}
        for index, (source, results, error) in enumerate(found):
            if error:
                problems.append(f"{source.label}: {error}")
            if moved:
                results = [self._moved(r, rasters) for r in results]
            if source.detections:
                # The classes as the plugin's own detection records them (the model's kinds, else the classification).
                mine = own.get(source.url, set())
                kept = [r for r in results if r.key not in mine]
                self.hidden += len(results) - len(kept)
                results = [r if r.kind else replace(r, kind=detected_kind(r.cls, self._model_kinds(r.model), taxonomy)) for r in kept]
            read += [(source, r, index) for r in results if r.score is None or r.score >= least]
        # The plugin's own detection, from its layers (as they are now).
        local_total = 0
        for layer, _slots in list(self.watched.values()):
            try:
                found_here = detection_results(layer, self.image_id or "", self._model_kinds, taxonomy)
            except RuntimeError:
                continue
            if not found_here:
                continue
            local_total += len(found_here)
            source = local_source(layer)
            read += [(source, r, (layer, fid)) for r, fid in found_here if r.score is None or r.score >= least]
        self.rows = [(source, r) for source, r, _w in read]
        self.local_rows = {row: where for row, (_s, _r, where) in enumerate(read) if isinstance(where, tuple)}
        self._places = {}
        # Recorded or rejected (by the AI columns of the records and areas) before the order: the decided go last.
        self._expand_states()
        if self.order.currentData() == ORDERS[0]:
            # For review: what to look at first, least sure first.
            read = [read[i] for i in review_order([r for _s, r, _w in read], self.imported, self.rejected, self.sure.value())]
            self.rows = [(source, r) for source, r, _w in read]
            self.local_rows = {row: where for row, (_s, _r, where) in enumerate(read) if isinstance(where, tuple)}
        per_source: list[tuple[AiResultSource, list[AiResult], list[int]]] = []
        for index, (source, _results, _error) in enumerate(found):
            rows = [row for row, (_s, _r, where) in enumerate(read) if not isinstance(where, tuple) and where == index]
            per_source.append((source, [self.rows[row][1] for row in rows], rows))
        self._syncing = True
        try:
            self.list.clear()
            for row, (source, r) in enumerate(self.rows):
                item = QTreeWidgetItem(["", source.label, r.cls, score_text(r.score), self._kind_text(r, source), r.name, "", "", ""])
                if r.geometry is None:
                    item.setToolTip(1, _tr("位置なし（取り込み不可）"))
                self.list.addTopLevelItem(item)
                self._render_state(row)
            self._match()
            self._show_buildings()
            for i in range(self.list.columnCount()):
                self.list.resizeColumnToContents(i)
        finally:
            self._syncing = False
        self._replace_layers(per_source)
        total = sum(len(results) for _s, results, _e in found) + local_total - self.hidden
        text = _tr("{n} 件（全 {total} 件）・取り込み済み {done} 件").format(
            n=len(self.rows), total=total, done=sum(1 for _s, r in self.rows if r.tag in self.imported))
        if self.hidden:
            text += _tr("・転記先の {k} 件は自分の検出レイヤーで表示").format(k=self.hidden)
        text += self._review_text()
        auto = sum(1 for c in self.continued.values() if c.tier == AUTO)
        maybe = len(self.continued) - auto
        if auto or maybe:
            text += _tr("・継続 {auto} 件・継続の候補 {maybe} 件").format(auto=auto, maybe=maybe)
        if problems:
            text += " / " + " / ".join(problems)
        self.status.setText(text)
        if reveal and self.rows and not self.isVisible():
            self.show()
            if not self._behind_another():
                self.raise_()

    def _moved(self, r: AiResult, rasters: list) -> AiResult:
        """Another system's result where it is drawn on its image moved by 位置ずらし (as read kept, by its tag)."""
        g = geometry_of(r.geometry)
        if g is None or g.isEmpty():
            return r
        self.as_read[r.tag] = r
        return replace(r, geometry=ai_shift_io.shown(g, rasters))

    def _behind_another(self) -> bool:
        """
        Whether a dock of the same tabs is in front (観測記録 being worked in):
        results come in as a tab then, not over it (2026-11-23: they came over
        観測記録 just opened, once its records were read after them).
        """
        main = self.parentWidget()
        try:
            siblings = main.tabifiedDockWidgets(self) if main is not None else []
        except (AttributeError, RuntimeError):
            return False
        return any(d.isVisible() for d in siblings)

    def _place(self, r: AiResult):
        """
        place_of(r), worked out once for each result read: a polygon's is
        measured in a projection of its own (a few ms each, for every row at
        each look at the list; 2026-12-15, the screen stopped meanwhile).
        """
        kept = self._places.get(id(r))
        if kept is None or kept[0] is not r:
            kept = (r, place_of(r))
            self._places[id(r)] = kept
        return kept[1]

    def _match(self) -> None:
        """What the rows not recorded yet continue (the things of the images before and after), shown in the 継続 column."""
        self.continued = {}
        for i in range(self.list.topLevelItemCount()):
            item = self.list.topLevelItem(i)
            if self.list.itemWidget(item, 6) is not None:
                self.list.removeItemWidget(item, 6)
                item.setSizeHint(6, QSize())
        book = self._book()
        image_id = self.image_id
        if book is None or not book.loaded or not image_id or not any(i.id == image_id for i in book.images):
            return
        if book.needs_around(image_id):
            # A shared store: the records around this image are read first (its own, and the things near it then).
            self._read_around(image_id)
            return
        rows, found = [], []
        rules_of: dict[int, Any] = {}
        for row, (source, r) in enumerate(self.rows):
            if r.tag in self.imported:
                continue
            # The source's own matching, else the settings file's aiContinuation, else as before rules could be set.
            rules = rules_of.setdefault(id(source), rules_for(source, self.context.config))
            if not rules.on:
                continue
            place = self._place(r)
            if place is None:
                continue
            entry = import_entry(r, source, place[0], place[1], place[2], place[3])
            entry.kind = self._kind(r, source)
            ring = ring_of(r) or outline_of(entry.lon, entry.lat, entry.length, entry.width, entry.heading)
            rows.append(row)
            found.append(Found(entry.lon, entry.lat, entry.kind, entry.length, entry.heading, score=r.score, ring=ring, rules=rules))
        if not found:
            return
        for row, c in zip(rows, continuations(found, book.carried_for(image_id), book.kept_taxonomy())):
            if c.options:
                self.continued[row] = c
        for row, c in self.continued.items():
            item = self.list.topLevelItem(row)
            if item is None:
                continue
            box = QComboBox()
            box.addItem(_tr("新規（候補あり）") if c.tier == CANDIDATE else _tr("新規"), "")
            for o in c.options:
                box.addItem(_tr("継続: {t}").format(t=o.text), o.object_id)
            tag = self.rows[row][1].tag
            chosen = self.picks.get(tag, c.pick.object_id if c.pick else "")
            box.setCurrentIndex(max(0, box.findData(chosen)))
            box.setToolTip(_continue_tip(c))
            box.currentIndexChanged.connect(lambda _i, b=box, t=tag: self.picks.__setitem__(t, b.currentData() or ""))
            self.list.setItemWidget(item, 6, box)
            # The row as high and the column as wide as the box (Qt sizes them by the cell's text, here none).
            item.setSizeHint(6, box.sizeHint())
        if self.continued:
            self.list.resizeColumnToContents(6)

    def _kind(self, r: AiResult, source: AiResultSource) -> str:
        """The class a result is recorded as: its own, else the one chosen for its class name (as it is, while it has none)."""
        kind = kind_for(r, source)
        book = self._book()
        return book.settled_kind(self.class_kinds.get(kind, kind)) if book is not None else kind

    def _kind_text(self, r: AiResult, source: AiResultSource) -> str:
        """The 種別 column: the class it is recorded as; one the classification does not have said so (asked when recorded)."""
        kind = self._kind(r, source)
        book = self._book()
        if book is None or not book.kind_problem(kind):
            return kind
        return _tr("{k}（分類体系になし）").format(k=kind) if kind else _tr("分類なし")

    def _classes_asked(self, entries: list, rows: list[int]) -> int:
        """
        The results whose class the classification does not have: which class each class name is asked once
        (class_choice.py), those left without one taken out of what is recorded (`entries`, `rows`). How many were.
        One continuing a thing with a class is of the thing's.
        """
        book = self._book()

        def needs(e) -> bool:
            return bool(book.kind_problem(e.kind)) and (e.carry is None or book.unclassed(e.carry))

        names: dict[str, int] = {}
        for e in entries:
            if needs(e):
                names[e.kind] = names.get(e.kind, 0) + 1
        if not names:
            return 0
        said = self.ask_classes(self, list(names.items()), book.offered_taxonomy()) or {}
        self.class_kinds.update(said)
        for e in entries:
            e.kind = said.get(e.kind, e.kind)
        for i, (source, r) in enumerate(self.rows):
            item = self.list.topLevelItem(i)
            if item is not None and said:
                item.setText(4, self._kind_text(r, source))
        kept = [(e, row) for e, row in zip(entries, rows) if not needs(e)]
        left = len(entries) - len(kept)
        entries[:], rows[:] = [e for e, _r in kept], [row for _e, row in kept]
        return left

    def _model_kinds(self, model: str) -> dict:
        """The `kinds` of the settings file's detection model of this label."""
        for m in self.context.config.ai_models:
            if isinstance(m, DetectModelConfig) and m.label == model:
                return m.kinds
        return {}

    def chosen_carry(self, row: int):
        """The record of the thing a row is recorded as continuing (継続), None for a new thing."""
        c = self.continued.get(row)
        if c is None:
            return None
        tag = self.rows[row][1].tag
        chosen = self.picks.get(tag, c.pick.object_id if c.pick else "")
        return next((o.source for o in c.options if o.object_id == chosen), None)

    def _replace_layers(self, per_source) -> None:
        project = QgsProject.instance()
        stale = [layer.id() for layer in project.mapLayers().values() if layer.customProperty(RESULTS_OF) is not None]
        for layer in self.layers:
            try:
                if layer.id() not in stale and project.mapLayer(layer.id()) is not None:
                    stale.append(layer.id())
            except RuntimeError:
                pass
        self.layers = []
        if stale:
            project.removeMapLayers(stale)
        image = self._image_layer() if any(results for _s, results, _r in per_source) else None
        for source, results, rows in per_source:
            if not results:
                continue
            layer = results_layer(results, rows, source, self.image_id or "", self.imported)
            add_above(layer, image, project)
            layer.selectionChanged.connect(lambda *_a, lyr=layer: self._map_selected(lyr))
            self.layers.append(layer)

    def _features_of(self, rows: set[int]):
        for layer in self.layers:
            index = layer.fields().indexOf(ROW)
            ids = [f.id() for f in layer.getFeatures() if f[index] in rows]
            yield layer, ids
        own: dict[str, tuple[QgsVectorLayer, list[int]]] = {}
        for row, (layer, fid) in self.local_rows.items():
            entry = own.setdefault(layer.id(), (layer, []))
            if row in rows:
                entry[1].append(fid)
        yield from own.values()

    def _list_selected(self) -> None:
        if self._syncing:
            return
        rows = set(self.selected_rows())
        self._syncing = True
        try:
            for layer, ids in self._features_of(rows):
                layer.selectByIds(ids)
        finally:
            self._syncing = False

    def _map_selected(self, layer: QgsVectorLayer) -> None:
        if self._syncing:
            return
        rows: set[int] = set()
        for lyr in self.layers:
            index = lyr.fields().indexOf(ROW)
            rows |= {f[index] for f in lyr.getSelectedFeatures()}
        chosen: dict[str, set[int]] = {}
        for row, (lyr, fid) in self.local_rows.items():
            ids = chosen.setdefault(lyr.id(), set(lyr.selectedFeatureIds()))
            if fid in ids:
                rows.add(row)
        self._syncing = True
        try:
            for i in range(self.list.topLevelItemCount()):
                self.list.topLevelItem(i).setSelected(i in rows)
        finally:
            self._syncing = False

    def selected_rows(self) -> list[int]:
        return sorted(self.list.indexOfTopLevelItem(item) for item in self.list.selectedItems())

    def zoom_to(self, rows: list[int]) -> None:
        box: Optional[QgsRectangle] = None
        for layer, ids in self._features_of(set(rows)):
            if not ids:
                continue
            to = QgsCoordinateTransform(layer.crs(), self.canvas.mapSettings().destinationCrs(), QgsProject.instance())
            for f in layer.getFeatures(QgsFeatureRequest().setFilterFids(ids)):
                if f.hasGeometry():
                    b = to.transformBoundingBox(f.geometry().boundingBox())
                    if box is None:
                        box = b
                    else:
                        box.combineExtentWith(b)
        if box is None:
            return
        if box.width() < 1e-9 or box.height() < 1e-9:
            self.canvas.setCenter(box.center())
        else:
            box.scale(3)
            self.canvas.setExtent(box)
        self.canvas.refresh()

    # ---- recording -----------------------------------------------------------

    def roles_changed(self) -> None:
        """Recording the results (取り込み・正・誤検出) for observers, 追加学習 for those who train (core/roles.py)."""
        recording = self.allows("ai_results.import")
        for b in (self.import_button, self.import_all_button, self.accept_button, self.reject_button):
            b.setVisible(recording)
        self.train_button.setVisible(self.allows("ai_results.train"))

    def import_all(self, confirm: bool = True) -> list:
        """「未取り込みをすべて取り込み」: every result not recorded nor rejected; more than ASK_OVER asked first."""
        self._refresh_imported()
        todo = [i for i, (_s, r) in enumerate(self.rows) if r.tag not in self.imported and r.tag not in self.rejected]
        if confirm and len(todo) > ASK_OVER:
            if not ask_no(self, _tr("未取り込みをすべて取り込み"), _tr("未取り込み {n} 件を観測記録に取り込み（誤検出は除外）").format(n=len(todo)),
                          yes=_tr("取り込み")):
                return []
        return self.import_rows(todo)

    @staticmethod
    def _own_placements(book, image_id: str) -> list:
        """How the image's own files place it (before any 位置ずらし); [] when not open."""
        try:
            image = next((i for i in book.images if i.id == image_id), None)
            return [p for p in (original_placement(layer) for layer in image_layers(image)) if p is not None]
        except Exception:  # noqa: BLE001 (recorded without pixels then)
            return []

    def import_rows(self, rows: list[int], then: Optional[Callable[[], None]] = None) -> list:
        """Records the results of these rows (those not recorded yet, with a place) as observations of the image; `then` after."""
        if self.denied("ai_results.import"):
            return []
        dock = self.observations()
        book = self._book()
        if dock is None or book is None:
            self.status.setText(_tr("観測記録は使用不可"))
            return []
        if not book.loaded:
            self.status.setText(_tr("観測記録の取得待ち"))
            return []
        image_id = self.image_id
        if not image_id or not any(i.id == image_id for i in book.images):
            if background_layer(image_id or "") is not None:
                # Open, but without a time it is taken as a background (操作性点検 1, 2026-11-23).
                self.status.setText(_tr("画像 {id} は撮像日時が読み込み不可のため背景として扱い中（レイヤーを右クリック ▸ 「観測記録の画像にする」）").format(
                    id=image_id))
            else:
                self.status.setText(_tr("画像 {id} が観測記録の画像一覧になし（画像を開いて）").format(id=image_id or ""))
            return []
        missing = book.ai_missing()
        if missing:
            self.status.setText(_tr("{s} には AI の結果は記録不可（管理者に連絡: 列 {c} を追加）［E704］").format(
                s=book.store.label, c="・".join(missing)))
            return []
        self._refresh_imported()
        levels = {c.label for c in book.confidences()}
        entries, done_rows, skipped, wrong = [], [], 0, 0
        own = None
        for row in rows:
            if not (0 <= row < len(self.rows)):
                continue
            source, r = self.rows[row]
            if r.tag in self.imported:
                continue
            if r.tag in self.rejected:
                # Recorded as wrong (誤検出): not recorded as a thing too (delete its 誤検出 to take that back).
                wrong += 1
                continue
            place = self._place(r)
            if place is None:
                skipped += 1
                continue
            entry = import_entry(r, source, place[0], place[1], place[2], place[3], sent=self._sent_as(row))
            entry.kind = self._kind(r, source)
            if not source.local:
                # Another system's result is placed by the file's own georeferencing: its pixel too, from where it came
                # (recorded where it is shown, moved with the image by 位置ずらし; its pixel not the image's as corrected now).
                if own is None:
                    own = self._own_placements(book, image_id)
                came = self.as_read.get(r.tag)
                at = self._place(came) if came is not None else place
                found = pixel_in(own, at[0], at[1]) if own and at else None
                entry.pixel = found
            if entry.confidence and entry.confidence not in levels:
                entry.confidence = ""
            entry.carry = self.chosen_carry(row)
            known = self.building_at.get(r.tag)
            entry.building = known.id if known is not None else ""
            if entry.carry is not None:
                c = self.continued[row]
                how = c.tag if c.pick is not None and c.pick.object_id == entry.carry.object_id else "選択継続"
                entry.ai = replace(entry.ai, continuation=how)
            entries.append(entry)
            done_rows.append(row)
        if not entries:
            self.status.setText(_tr("取り込む結果なし（取り込み済み・誤検出か、位置なし）") if rows else _tr("結果を選択"))
            return []

        carried_ids = {e.carry.object_id for e in entries if e.carry is not None}

        def after(saved) -> None:
            if not saved:
                return
            continued = {o.object_id for o in saved if o.object_id in carried_ids}
            saved_names = {i: _tr("継続: {n}").format(n=e.carry.object_name) for i, e in zip(done_rows, entries)
                           if e.carry is not None and e.carry.object_id in continued}
            self.imported |= {self.rows[i][1].tag for i in done_rows if i < len(self.rows)}
            for layer in self.layers:
                mark_imported(layer, set(done_rows))
            for i in done_rows:
                item = self.list.topLevelItem(i)
                if item is not None:
                    self._render_state(i)
                    item.setText(6, saved_names.get(i, ""))
            # What the rest may continue, without the things now in this image.
            self._match()
            text = _tr("{n} 件を観測記録に取り込み").format(n=len(saved))
            if continued:
                text += _tr("（継続 {k} 件）").format(k=len(continued))
            if skipped:
                text += _tr("（位置なし {k} 件は除外）").format(k=skipped)
            if wrong:
                text += _tr("（誤検出 {k} 件は除外）").format(k=wrong)
            if without:
                text += _tr("（分類なし {k} 件は除外）").format(k=without)
            self.status.setText(text + self._review_text())
            if then is not None:
                then()

        # On one's 担当 of the image (tsudo 2026-12-05): taken now, or one's 担当 on another image closed first (then again).
        if not dock.owns(dock.image_named(image_id), lambda: self.import_rows(rows, then)):
            return []
        without = self._classes_asked(entries, done_rows)
        if not entries:
            self.status.setText(_tr("取り込みなし: 分類が未選択（{k} 件）").format(k=without))
            return []
        result = dock.do(_tr("AI 結果の取り込み"), lambda b: b.add_many(entries, image=image_id), after)
        return result or []

    # ---- 建物台帳: the building each result is in (段階 3) -------------------------------------

    def _show_buildings(self) -> None:
        """
        The column 「建物」: the building of 建物台帳 each result's point is in (the smallest, not demolished), read behind
        the screen for the results not asked yet; recorded with it (BUILDING_ID). Empty without the ledger (the column
        hidden from the header's menu, as any).
        """
        s = self.context.config.buildings
        if s is None:
            return
        wanted: list[tuple[str, float, float]] = []
        for row, (_source, r) in enumerate(self.rows):
            self._render_building(row)
            if r.tag in self.building_at or r.tag in self._building_asked or any(t == r.tag for t, _x, _y in wanted):
                continue
            place = self._place(r)
            if place is None:
                self.building_at[r.tag] = None
                continue
            wanted.append((r.tag, place[0], place[1]))
        if wanted and self._building_task is None:
            self._read_buildings(s, wanted)

    def _read_buildings(self, s: bl.BuildingSettings, wanted: list[tuple[str, float, float]]) -> None:
        client = self.context.esri()
        tags = [t for t, _x, _y in wanted]
        self._building_asked |= set(tags)

        def work(_task):
            return bl.buildings_holding(client, s, [(x, y) for _t, x, y in wanted])

        def done(found: list) -> None:
            if sip.isdeleted(self):
                return
            self._building_task = None
            self._building_asked -= set(tags)
            if s is not self.context.config.buildings:
                return
            self.building_at.update(zip(tags, found))
            # Those listed meanwhile are asked next.
            self._show_buildings()

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            self._building_task = None
            self._building_asked -= set(tags)
            # Not asked again until 最新を取得.
            self.building_at.update({t: None for t in tags})
            self.status.setText(self.status.text() + " / " + _tr("建物: {m}").format(m=message))

        self._building_task = run_task(_tr("AI 結果の建物の取得"), work, done, failed, hidden=True)

    def _render_building(self, row: int) -> None:
        item = self.list.topLevelItem(row)
        if item is None or not (0 <= row < len(self.rows)):
            return
        b = self.building_at.get(self.rows[row][1].tag)
        item.setText(BUILDING_COLUMN, b.label if b is not None else "")
        item.setToolTip(BUILDING_COLUMN, plain_tip(_tr("{n}（{id}）の中。取り込むと観測記録の建物になる").format(n=b.label, id=b.id)) if b is not None else "")

    # ---- the review (能動学習) ---------------------------------------------------

    def _render_state(self, row: int) -> None:
        item = self.list.topLevelItem(row)
        if item is None or not (0 <= row < len(self.rows)):
            return
        state = self.state(row)
        item.setText(0, _tr("済") if state == ACCEPTED else _tr("誤") if state == REJECTED_STATE else "")
        if state == REJECTED_STATE:
            item.setToolTip(0, _tr("誤検出として記録済み（観測記録の一覧で誤検出を削除すると取り消し）"))
        item.setText(REVIEW_COLUMN, _tr("要確認") if state == TO_REVIEW else "")
        item.setBackground(REVIEW_COLUMN, QBrush(QColor(255, 210, 90, 110)) if state == TO_REVIEW else QBrush())

    def _review_text(self) -> str:
        if not self.rows:
            return ""
        left = len(self.review_queue())
        wrong = sum(1 for _s, r in self.rows if r.tag in self.rejected and r.tag not in self.imported)
        if not left and not wrong:
            return ""
        return _tr("・要確認 {n} 件・誤検出 {k} 件").format(n=left, k=wrong)

    def next_to_review(self) -> Optional[int]:
        """Chooses (and shows) the least sure result still to look at; None when none is left."""
        todo = self.review_queue()
        if not todo:
            self.list.clearSelection()
            self.status.setText(_tr("要確認の結果なし") + self._review_text())
            return None
        row = todo[0]
        self.list.clearSelection()
        item = self.list.topLevelItem(row)
        if item is not None:
            item.setSelected(True)
            self.list.scrollToItem(item)
        self.zoom_to([row])
        return row

    def accept_rows(self, rows: list[int]) -> list:
        """Records the chosen results as right (observations), then goes to the next one to look at."""
        if not rows:
            self.status.setText(_tr("結果を選択"))
            return []
        return self.import_rows(rows, then=self.next_to_review)

    def reject_rows(self, rows: list[int]) -> list:
        """
        Records the chosen results as wrong: an area (誤検出) around each, its
        AI columns naming the result, then goes to the next one to look at.
        """
        if self.denied("ai_results.import"):
            return []
        dock = self.observations()
        book = self._book()
        if dock is None or book is None:
            self.status.setText(_tr("観測記録は使用不可"))
            return []
        if not book.loaded:
            self.status.setText(_tr("観測記録の取得待ち"))
            return []
        image_id = self.image_id
        if not image_id or not any(i.id == image_id for i in book.images):
            self.status.setText(_tr("画像 {id} が観測記録の画像一覧になし（画像を開いて）").format(id=image_id or ""))
            return []
        missing = book.ai_missing(areas=True)
        if missing:
            self.status.setText(_tr("{s} には AI の誤検出は記録不可（管理者に連絡: 不可範囲・誤検出のレイヤーに列 {c} を追加）［E704］").format(
                s=book.area_store.label, c="・".join(missing)))
            return []
        self._refresh_imported()
        specs, tags = [], []
        for row in rows:
            if not (0 <= row < len(self.rows)):
                continue
            source, r = self.rows[row]
            if r.tag in self.rejected or r.tag in self.imported:
                continue
            ring = rejection_ring(r)
            if ring is None:
                continue
            specs.append((ring, origin_for(r, source, self._sent_as(row), rejected=True)))
            tags.append(r.tag)
        if not specs:
            self.status.setText(_tr("誤検出にする結果なし（取り込み済み・誤検出済か、位置なし）") if rows else _tr("結果を選択"))
            return []

        def after(saved) -> None:
            if not saved:
                return
            self.rejected |= set(tags)
            for i in range(len(self.rows)):
                self._render_state(i)
            self._match()
            self.status.setText(_tr("{n} 件を誤検出として記録").format(n=len(saved)) + self._review_text())
            self.next_to_review()

        if not dock.owns(dock.image_named(image_id), lambda: self.reject_rows(rows)):
            return []
        result = dock.do(_tr("AI誤検出の記録"), lambda b: b.add_rejections(specs, image=image_id), after)
        return result or []

    def _image_layer(self) -> Optional[QgsRasterLayer]:
        """The image of the list on the map."""
        for layer in QgsProject.instance().mapLayers().values():
            if isinstance(layer, QgsRasterLayer) and self.image_id in (raster_image_id(layer), catalog_image_id(layer)):
                return layer
        return None

    def training_inputs(self) -> dict:
        """What 「AI 学習（物体検出）」 opens with: this image, and the trained model that found its results (to train further)."""
        from ..processing_provider.train_algorithm import TrainAlgorithm
        from ..qgis_io.prefs.ai import trained_models

        out: dict = {TrainAlgorithm.SOURCE: 0}
        layer = self._image_layer()
        if layer is not None:
            out[TrainAlgorithm.IMAGES] = [layer.id()]
        used = {r.model for _s, r in self.rows if r.model}
        trained = {_tr("学習済み: {label}").format(label=label): path for label, path in trained_models()}
        trained.update({f"学習済み: {label}": path for label, path in trained_models()})
        base = next((trained[m] for m in used if m in trained), None)
        if base:
            out[TrainAlgorithm.BASE_MODEL] = base
        return out

    def open_training(self) -> None:
        import processing

        if self.denied("ai_results.train"):
            return
        processing.execAlgorithmDialog("mikage:train_detector", self.training_inputs())

    def close_down(self) -> None:
        """Called when the plugin unloads."""
        self._stop_reading()
        self._again.stop()
        self._close_later.stop()
        for layer_id in list(self.watched):
            self._unwatch(layer_id)
        project = QgsProject.instance()
        for signal, slot in ((project.layersAdded, self._layers_added), (project.layersWillBeRemoved, self._layers_removed),
                             (self.iface.currentLayerChanged, self._layer_chosen), (self.context.configChanged, self._config_changed),
                             (shift_io.signals().moved, self._image_moved), (ai_shift_io.signals().followed, self._layer_followed)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

