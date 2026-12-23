"""
The AI results of the image recorded on (「AI 結果」): what another AI system
found in it, read from the settings file's `aiResultSources` (Esri feature
layers of points or polygons, by the image id), and what the plugin's own
「物体検出（AI）」 found (its layers in the project); drawn on the map, matched
with the things of the images before and after, and recorded as observations
(観測記録), a polygon at its point inside with its long side as the length.
What is listed is shown by 観測記録 (ui/obs_dock/ai.py) and, until it goes,
by the dock 「AI 結果」 (ui/ai_results_dock.py): this holds no widget.

A detection run shows its image's results here when its layer comes; the
layer is the list's own (no copy): choosing there chooses here, and what the
person changes in it (a class corrected, a false one deleted) is what is
recorded.

It follows the image: when an image is opened from the catalog, or a layer
opened from it becomes the active one, its results are read (once per
image; 「最新を取得」 reads them again) and the layers of the image before
are replaced. A result already recorded (the AI columns of a record) is
取り込み済み and is not recorded again.

Review first what the AI is least sure of (能動学習, core/ai/review): the
results neither recorded nor rejected under 「確認不要の確信度」 (要確認),
least sure first. One recorded is right; 誤検出 records a small area around it
as nothing there. Both are training data for 「AI 学習（物体検出）」 (a labelled
object, a window of background around what the model mistook);
「確認結果で追加学習…」 opens it on the image and the model, to train it further.

Each result not yet recorded is matched with the things of the images
before and after (継続, core/obs/continuation): a sure one is recorded as
that thing (`continued`, tier AUTO), an unsure one offers the things it may be
(recorded as a new thing unless one is chosen: `picks`). A result where this
image has a record already (made by hand, or from another source's result) is
that record's (`recorded`): recorded again, one thing would be two.

The `detectionOutputs` tables (「検出結果を DB へ転記」, the plugin's and the
viewer's) are read too (core/ai_results.result_sources), so what one person
detected and sent is reviewed by others. A result the person's own
detection layer sent there is listed once, as the layer's; recorded (or
rejected) from either, it is 取り込み済み (誤) in both: the record's AI columns
name the table's row too, and one recorded from the layer before it was sent is
known by its run and place.

The results follow the image's 位置ずらし (ai_shift_io, tsudo 2026-12-02):
another system's, placed by the image's own file, are drawn and recorded
moved as far as the image is (their pixel the file's, as before); a detection
layer is moved with its image, and its rows read again.

The viewer has no such list (its AI only writes results, 「DB へ転記」).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Optional

from qgis.core import (
    QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsVectorLayer, QgsWkbTypes,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QObject, QTimer, pyqtSignal

from ..core import buildings as bl
from ..core import roles
from ..core.ai.api import DetectModelConfig
from ..core.ai.api import SURE_SCORE, is_rejection, queue, rejected_tags, review_order, state_of
from ..core.ai_results import (
    AiResult, AiResultSource, detected_kind, import_entry, kind_for, origin_for, recorded_tags, result_sources, result_tag, rules_for, same_run,
)
from ..core.obs.api import AUTO, SAME_IMAGE_RULES, CarryOver, Continuation, ContinuationFound as Found, Observation, continuations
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
from . import last_inputs
from .class_choice import ask_class_names

#: The edits of a detection layer that read its results again.
EDITS = ("featureAdded", "featuresDeleted", "attributeValueChanged", "geometryChanged", "editingStopped")
#: The list's orders: for review (要確認 first, least sure first), as read.
ORDERS = ("確認優先（確信度の低い順）", "取得順")
#: What AI_CONTINUATION says of a thing chosen by a person to be continued (not the one matched).
BY_HAND = "選択継続"
#: A table's point result is the one recorded from a detection layer this near (m).
SAME_POINT_M = 2.0


def _tr(text: str) -> str:
    return QCoreApplication.translate("AiResults", text)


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


def _score_in(value: Any, default: float, most: float) -> float:
    """A score kept or typed, in 0–`most`; `default` when it is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return min(max(float(value), 0.0), most)


class AiResultsFeed(QObject):
    """The image's AI results (external, and the plugin's own detection), and what records them as observations."""

    #: The results listed anew (another image, read again, the lowest score changed, a detection layer edited).
    listed = pyqtSignal()
    #: What is recorded or recorded as wrong of them, or what they continue, changed (the same rows).
    judged = pyqtSignal()
    #: The building each result is in, read.
    placed = pyqtSignal()
    #: The rows chosen changed (`selected_rows`).
    chosenChanged = pyqtSignal()
    #: The image changed, or whether there is one.
    imageChanged = pyqtSignal()
    #: What is said of them (`status`).
    said = pyqtSignal(str)
    #: Results came by themselves for an image opened (or a detection run ended): worth showing.
    arrived = pyqtSignal()

    def __init__(self, iface, context, observations: Callable[[], Any], allows: Callable[[str], bool] = lambda _feature: True,
                 parent: Optional[QObject] = None):
        super().__init__(parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.context = context
        #: The observations dock (its book and `do`).
        self.observations = observations
        #: Whether the roles in use have a feature (core/roles.py).
        self.allows = allows
        #: What was said last.
        self.status = ""
        self.image_id: Optional[str] = None
        #: Results by image id, read once: each source's results (or why it could not be read).
        self.cache: dict[str, list[tuple[AiResultSource, list[AiResult], Optional[str]]]] = {}
        #: The results shown: (source, result), by row.
        self.rows: list[tuple[AiResultSource, AiResult]] = []
        #: The rows chosen.
        self.chosen: list[int] = []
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
        #: The record of this image each row (not recorded yet) is where, by row (made by hand, or from another result).
        self.recorded: dict[int, Observation] = {}
        #: The thing chosen to continue, by result tag ("" for a new thing), when not the one matched.
        self.picks: dict[str, str] = {}
        #: One more each time what the rows are changes (listed anew, recorded, matched, another thing chosen).
        self.version = 0
        #: Another dock draws the results on the map (観測記録): the layers' own labels are off.
        self.drawn_elsewhere = False
        #: The things continued by the last results recorded (their names), by row.
        self.saved_as: dict[int, str] = {}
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
        #: How many results the image has, whatever their score.
        self.total = 0
        #: The sources that could not be read for the image, and why.
        self.problems: list[str] = []
        #: What the detection layers followed sent to the detectionOutputs tables (_sent_maps), as last read.
        self._sent: dict[str, list[tuple[AiResultSource, dict[str, str]]]] = {}
        #: The read in flight (one at a time), and the image it reads.
        self._task = None
        self._reading: Optional[str] = None
        self._syncing = False
        #: Why no results are shown now (判読の練習: they would tell the answers); "" when they are.
        self.withheld = ""
        self._image_before: Optional[str] = None
        #: The book the matches were last worked out for (_book_key).
        self._matched_for: Optional[tuple] = None
        self._reading_around: Optional[str] = None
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
        #: As it would be recorded, the same (seen).
        self._seen: dict[int, tuple] = {}
        #: The tags being read, and the read in flight.
        self._building_asked: set[str] = set()
        self._building_task = None

        # 確信度の下限, 確認不要の確信度 and the order as last set (入力の初期値の記憶).
        kept, review = last_inputs.read("ai_results"), last_inputs.read("ai_results_review")
        self.least = _score_in(kept.get("min_score"), 0.0, 1.0)
        self.sure = _score_in(review.get("sure"), SURE_SCORE, 1.01)
        self.review_first = review.get("order") != ORDERS[1]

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

    @property
    def reading(self) -> bool:
        """Whether the image's results are being read now."""
        return self._task is not None and self._reading == self.image_id

    def say(self, text: str) -> None:
        self.status = text
        self.said.emit(text)

    def denied(self, feature: str) -> bool:
        """True (and why is said) when the roles in use do not have `feature`."""
        if self.allows(feature):
            return False
        self.say(roles.refusal(feature))
        return True

    # ---- what is shown ---------------------------------------------------------

    def set_least(self, score: float) -> None:
        """「確信度の下限」: results below it are not shown (kept for next time)."""
        self.least = _score_in(score, 0.0, 1.0)
        last_inputs.write("ai_results", {**last_inputs.read("ai_results"), "min_score": self.least})
        self.show_results()

    def set_sure(self, score: float) -> None:
        """「確認不要の確信度」: results from it up are not 要確認 (kept for next time)."""
        self.sure = _score_in(score, SURE_SCORE, 1.01)
        self._keep_review()

    def set_review_first(self, on: bool) -> None:
        """The order: 要確認 first, least sure first (`on`), or as read (kept for next time)."""
        self.review_first = bool(on)
        self._keep_review()

    def _keep_review(self) -> None:
        last_inputs.write("ai_results_review", {**last_inputs.read("ai_results_review"), "sure": self.sure,
                                                "order": ORDERS[0 if self.review_first else 1]})
        self.show_results()

    # ---- the image ---------------------------------------------------------

    def sources(self) -> list[AiResultSource]:
        """aiResultSources, and the detectionOutputs tables read back."""
        return result_sources(self.context.config)

    def _config_changed(self) -> None:
        self.cache.clear()
        self.imageChanged.emit()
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
        chosen = {self.rows[i][1].tag for i in self.chosen if i < len(self.rows)} if keep else set()
        self.show_results()
        if chosen:
            self.choose([i for i, (_s, r) in enumerate(self.rows) if r.tag in chosen])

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
        self._no_rows()
        self.layers = []
        self.hidden = self.total = 0
        self.imageChanged.emit()
        self.listed.emit()
        self.say(_tr("画像 {id} を閉じたため、その結果の表示を終了").format(id=image_id))

    def _no_rows(self) -> None:
        self.rows, self.local_rows, self.continued, self.recorded, self.saved_as, self.chosen = [], {}, {}, {}, {}, []
        self.problems = []
        self._matched_for = None
        self.version += 1

    def load(self, image_id: Optional[str], again: bool = False, reveal: bool = False) -> None:
        """Shows the results of an image (read from every source, once unless `again`)."""
        if not image_id:
            return
        self.image_id = image_id
        self.imageChanged.emit()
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
        self.say(_tr("{id} の結果を取得中").format(id=image_id))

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
                self.say(_tr("取得に失敗: {m}").format(m=message))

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
            self.imageChanged.emit()
            self.say("")

    # ---- the results and their layers ----------------------------------------------

    def _book(self):
        dock = self.observations()
        return getattr(dock, "book", None) if dock is not None else None

    def _read_around(self, image_id: str) -> None:
        """The records around an image read (a shared store, in a task); then what is recorded and what the rows continue shown again."""
        dock = self.observations()
        if dock is None or self._reading_around == image_id:
            return
        self._reading_around = image_id

        def done(_said) -> None:
            self._reading_around = None
            book = self._book()
            if image_id != self.image_id or book is None or book.needs_around(image_id):
                return  # another image now, or it could not be read (asked again later)
            self._refresh_imported()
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
        return state_of(self.rows[row][1], self.imported, self.rejected, self.sure)

    def review_queue(self) -> list[int]:
        """The rows to look at, least sure first."""
        return queue([r for _s, r in self.rows], self.imported, self.rejected, self.sure)

    def show_results(self, reveal: bool = False) -> None:
        """The cached results of the image, those at or above the lowest score, listed and drawn."""
        if self.withheld:
            self._no_rows()
            self._replace_layers([])
            self.listed.emit()
            self.say(self.withheld)
            return
        found = self.cache.get(self.image_id or "", [])
        least = self.least
        self._refresh_imported(expand=False)
        self._sent = self._sent_maps()
        # Every result kept: (source, result, its source's index (external) or its layer and feature (own)).
        read: list[tuple[AiResultSource, AiResult, Any]] = []
        self.problems = problems = []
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
        self._places, self._seen = {}, {}
        # Recorded or rejected (by the AI columns of the records and areas) before the order: the decided go last.
        self._expand_states()
        if self.review_first:
            # For review: what to look at first, least sure first.
            read = [read[i] for i in review_order([r for _s, r, _w in read], self.imported, self.rejected, self.sure)]
            self.rows = [(source, r) for source, r, _w in read]
            self.local_rows = {row: where for row, (_s, _r, where) in enumerate(read) if isinstance(where, tuple)}
        per_source: list[tuple[AiResultSource, list[AiResult], list[int]]] = []
        for index, (source, _results, _error) in enumerate(found):
            rows = [row for row, (_s, _r, where) in enumerate(read) if not isinstance(where, tuple) and where == index]
            per_source.append((source, [self.rows[row][1] for row in rows], rows))
        self.chosen, self.saved_as = [], {}
        self._match(tell=False)
        self._ask_buildings()
        self._replace_layers(per_source)
        self.total = total = sum(len(results) for _s, results, _e in found) + local_total - self.hidden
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
        self.listed.emit()
        self.say(text)
        if reveal and self.rows:
            self.arrived.emit()

    def _moved(self, r: AiResult, rasters: list) -> AiResult:
        """Another system's result where it is drawn on its image moved by 位置ずらし (as read kept, by its tag)."""
        g = geometry_of(r.geometry)
        if g is None or g.isEmpty():
            return r
        self.as_read[r.tag] = r
        return replace(r, geometry=ai_shift_io.shown(g, rasters))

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

    def seen(self, row: int):
        """A result as it would be recorded (its place, kind, size…; without its pixel or what it continues): to show; None without a place."""
        source, r = self.rows[row]
        kept = self._seen.get(id(r))
        if kept is None or kept[0] is not r:
            place = self._place(r)
            kept = (r, import_entry(r, source, *place, sent=self._sent_as(row)) if place is not None else None, ring_of(r))
            self._seen[id(r)] = kept
        if kept[1] is not None:
            kept[1].kind = self._kind(r, source)
        return kept[1]

    def _kind(self, r: AiResult, source: AiResultSource) -> str:
        """The class a result is recorded as: its own, else the one chosen for its class name (as it is, while it has none)."""
        kind = kind_for(r, source)
        book = self._book()
        return book.settled_kind(self.class_kinds.get(kind, kind)) if book is not None else kind

    def kind_text(self, row: int) -> str:
        """The class a result is recorded as, to show; one the classification does not have said so (asked when recorded)."""
        source, r = self.rows[row]
        kind = self._kind(r, source)
        book = self._book()
        if book is None or not book.kind_problem(kind):
            return kind
        return _tr("{k}（分類体系になし）").format(k=kind) if kind else _tr("分類なし")

    def _classes_asked(self, made: list[tuple[int, Any]]) -> list[tuple[int, Any]]:
        """
        The results to be recorded (`entries`) that have a class: which class each class name the classification does not
        have is asked once (class_choice.py), and those left without one are not recorded. One continuing a thing with a
        class is of the thing's.
        """
        book = self._book()

        def needs(e) -> bool:
            return bool(book.kind_problem(e.kind)) and (e.carry is None or book.unclassed(e.carry))

        names: dict[str, int] = {}
        for _row, e in made:
            if needs(e):
                names[e.kind] = names.get(e.kind, 0) + 1
        if not names:
            return made
        said = self.ask_classes(self.observations(), list(names.items()), book.offered_taxonomy()) or {}
        self.class_kinds.update(said)
        for _row, e in made:
            e.kind = said.get(e.kind, e.kind)
        if said:
            # The rest listed and matched as what they are now.
            self._match()
        return [(row, e) for row, e in made if not needs(e)]

    def ring(self, row: int) -> Optional[list]:
        """The outline of a result that is a polygon (longitude / latitude), None for a point."""
        self.seen(row)
        return self._seen[id(self.rows[row][1])][2]

    def option(self, row: int, object_id: str):
        """What a row may continue (a ContinueOption) that is this thing; None when it is not one of them."""
        c = self.continued.get(row)
        return next((o for o in c.options if o.object_id == object_id), None) if c is not None else None

    def check_score(self, row: int) -> Optional[float]:
        """
        How sure a result must be for the thing matched to it to be 継続 in 「点検して完了」 too (`checkScore` of its source
        or of `aiContinuation`); None: never without a person's 「継続」.
        """
        return rules_for(self.rows[row][0], self.context.config).check_score

    def checks(self) -> bool:
        """Whether the settings file has matches 継続 in 「点検して完了」 (of some source)."""
        config = self.context.config
        return any(rules_for(s, config).check_score is not None for s in [*self.sources(), AiResultSource(label="", url="", fields={})])

    def settles(self, row: int, source) -> bool:
        """
        Whether 「点検して完了」 has the thing of a record (`source`, of an image before or after) 継続 by this result:
        matched to it without asking, as sure as the settings file says, and no known individual (who it is, is for a
        person to say) nor one without a class that the AI does not say either (分類の必須化: the form asks for one).
        """
        book, e = self._book(), self.seen(row)
        if book is None or e is None or book.unclassed(source) and book.kind_problem(e.kind):
            return False
        c, score, least = self.continued.get(row), self.rows[row][1].score, self.check_score(row)
        return (least is not None and score is not None and score >= least and not source.member_id and c is not None
                and c.pick is not None and c.pick.object_id == source.object_id)

    def _match(self, tell: bool = True) -> None:
        """
        What the rows not recorded yet are: a record of this image already (`recorded`), or what they continue of the
        images before and after (`continued`).
        """
        self.continued, self.recorded = {}, {}
        self._matched_for = None
        book = self._book()
        image_id = self.image_id
        if book is None or not book.loaded or not image_id or not any(i.id == image_id for i in book.images):
            return self._told(tell)
        carried = book.carried_for(image_id)
        self._matched_for = self._book_key(book, carried)
        if book.needs_around(image_id):
            # A shared store: the records around this image are read first (its own, and the things near it then).
            self._read_around(image_id)
            return self._told(tell)
        rows, found = [], []
        rules_of: dict[int, Any] = {}
        for row, (source, r) in enumerate(self.rows):
            if r.tag in self.imported or r.tag in self.rejected:
                continue
            # The source's own matching, else the settings file's aiContinuation, else as before rules could be set.
            rules = rules_of.setdefault(id(source), rules_for(source, self.context.config))
            entry = self.seen(row)
            if entry is None:
                continue
            ring = self.ring(row) or outline_of(entry.lon, entry.lat, entry.length, entry.width, entry.heading)
            rows.append(row)
            found.append(Found(entry.lon, entry.lat, entry.kind, entry.length, entry.heading, score=r.score, ring=ring, rules=rules))
        if not found:
            return self._told(tell)
        taxonomy = book.kept_taxonomy()
        # Where this image has a record already: that thing, not another one.
        here = [CarryOver(o, "before") for o in living(book.records) if o.image_id == image_id and o.present]
        if here:
            for row, c in zip(rows, continuations([replace(f, rules=SAME_IMAGE_RULES) for f in found], here, taxonomy)):
                if c.pick is not None:
                    self.recorded[row] = c.pick.source
        left = [(row, f) for row, f in zip(rows, found) if row not in self.recorded and f.rules.on]
        if left:
            for (row, _f), c in zip(left, continuations([f for _r, f in left], carried, taxonomy)):
                if c.options:
                    self.continued[row] = c
        self._told(tell)

    def _told(self, tell: bool) -> None:
        self.version += 1
        if tell:
            self.judged.emit()

    def _book_key(self, book, carried: Optional[list] = None) -> Optional[tuple]:
        """
        What the matches depend on in the book, as it is now: the records of the image, the things carried over into it
        (`carried`, else asked of the book) and its 誤検出.
        """
        if book is None or not book.loaded or not self.image_id:
            return None
        image_id = self.image_id
        if carried is None:
            carried = book.carried_for(image_id)
        return (id(book), image_id, len(book.images), book.needs_around(image_id),
                frozenset((o.id, o.updated_at, o.deleted_at) for o in book.records if o.image_id == image_id),
                frozenset((c.source.id, c.source.updated_at) for c in carried),
                frozenset((a.id, a.updated_at, a.deleted_at) for a in book.areas if a.image_id == image_id))

    def follow_book(self, carried: Optional[list] = None) -> bool:
        """
        The matches worked out again when the book changed since (a record made, changed or deleted in 観測記録); whether
        it did. `carried`: what is carried over into the image, when the caller has it already.
        """
        if self.withheld or not self.rows:
            return False
        if self._book_key(self._book(), carried) == self._matched_for:
            return False
        before = set(self.imported)
        self._refresh_imported()
        self._match(tell=False)
        rows = {i for i, (_s, r) in enumerate(self.rows) if r.tag in self.imported and r.tag not in before}
        for layer in self.layers if rows else []:
            mark_imported(layer, rows)
        self.judged.emit()
        return True

    def _model_kinds(self, model: str) -> dict:
        """The `kinds` of the settings file's detection model of this label."""
        for m in self.context.config.ai_models:
            if isinstance(m, DetectModelConfig) and m.label == model:
                return m.kinds
        return {}

    def pick(self, tag: str, object_id: str) -> None:
        """What a result (its tag) is recorded as continuing: a thing's id, "" for a new thing (not the one matched)."""
        self.picks[tag] = object_id
        self.version += 1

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
            layer.setLabelsEnabled(not self.drawn_elsewhere)
            add_above(layer, image, project)
            layer.selectionChanged.connect(lambda *_a, lyr=layer: self._map_selected(lyr))
            self.layers.append(layer)

    def set_drawn_elsewhere(self, on: bool) -> None:
        """Another dock draws the results (their labels too): the labels of this one's layers off."""
        if on == self.drawn_elsewhere:
            return
        self.drawn_elsewhere = on
        for layer in self.layers:
            try:
                layer.setLabelsEnabled(not on)
                layer.triggerRepaint()
            except RuntimeError:
                pass  # taken out of the project meanwhile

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

    def choose(self, rows) -> None:
        """The rows chosen (in a list): their features chosen on the map too."""
        rows = sorted({r for r in rows if 0 <= r < len(self.rows)})
        if rows == self.chosen or self._syncing:
            return
        self.chosen = rows
        self._syncing = True
        try:
            for layer, ids in self._features_of(set(rows)):
                layer.selectByIds(ids)
        finally:
            self._syncing = False
        self.chosenChanged.emit()

    def _map_selected(self, _layer: QgsVectorLayer) -> None:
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
        self.chosen = sorted(rows)
        self.chosenChanged.emit()

    def selected_rows(self) -> list[int]:
        return list(self.chosen)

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

    def unrecorded(self) -> list[int]:
        """The rows neither recorded nor recorded as wrong."""
        self._refresh_imported()
        return [i for i, (_s, r) in enumerate(self.rows) if r.tag not in self.imported and r.tag not in self.rejected]

    @staticmethod
    def _own_placements(book, image_id: str) -> list:
        """How the image's own files place it (before any 位置ずらし); [] when not open."""
        try:
            image = next((i for i in book.images if i.id == image_id), None)
            return [p for p in (original_placement(layer) for layer in image_layers(image)) if p is not None]
        except Exception:  # noqa: BLE001 (recorded without pixels then)
            return []

    def ready_book(self):
        """The book the image's results are recorded in now; None (and why is said) when they cannot be."""
        dock = self.observations()
        book = self._book()
        if dock is None or book is None:
            self.say(_tr("観測記録は使用不可"))
            return None
        if not book.loaded:
            self.say(_tr("観測記録の取得待ち"))
            return None
        image_id = self.image_id
        if not image_id or not any(i.id == image_id for i in book.images):
            if background_layer(image_id or "") is not None:
                # Open, but without a time it is taken as a background (操作性点検 1, 2026-11-23).
                self.say(_tr("画像 {id} は撮像日時が読み込み不可のため背景として扱い中（レイヤーを右クリック ▸ 「観測記録の画像にする」）").format(
                    id=image_id))
            else:
                self.say(_tr("画像 {id} が観測記録の画像一覧になし（画像を開いて）").format(id=image_id or ""))
            return None
        return book

    def entries(self, rows) -> tuple[list[tuple[int, Any]], int, int]:
        """
        The results of these rows (those not recorded yet, with a place) as observations to be made: (row, entry) each;
        how many have no place, and how many are recorded as wrong (誤検出: delete that to take it back).
        """
        book = self._book()
        image_id = self.image_id or ""
        levels = {c.label for c in book.confidences()} if book is not None else set()
        out, skipped, wrong = [], 0, 0
        own = None
        for row in rows:
            if not (0 <= row < len(self.rows)):
                continue
            source, r = self.rows[row]
            if r.tag in self.imported:
                continue
            if r.tag in self.rejected:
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
                entry.pixel = pixel_in(own, at[0], at[1]) if own and at else None
            if entry.confidence and entry.confidence not in levels:
                entry.confidence = ""
            entry.carry = self.chosen_carry(row)
            known = self.building_at.get(r.tag)
            entry.building = known.id if known is not None else ""
            if entry.carry is not None:
                c = self.continued[row]
                how = c.tag if c.pick is not None and c.pick.object_id == entry.carry.object_id else BY_HAND
                entry.ai = replace(entry.ai, continuation=how)
            out.append((row, entry))
        return out, skipped, wrong

    def import_rows(self, rows: list[int], then: Optional[Callable[[], None]] = None, watch: bool = False) -> list:
        """
        Records the results of these rows (those not recorded yet, with a place) as observations of the image; `then`
        after. `watch`: the 通報 conditions checked after, as for the records a person makes one by one.
        """
        if self.denied("ai_results.import"):
            return []
        book = self.ready_book()
        if book is None:
            return []
        dock = self.observations()
        image_id = self.image_id
        missing = book.ai_missing()
        if missing:
            self.say(_tr("{s} には AI の結果は記録不可（管理者に連絡: 列 {c} を追加）［E704］").format(
                s=book.store.label, c="・".join(missing)))
            return []
        self._refresh_imported()
        made, skipped, wrong = self.entries(rows)
        if not made:
            self.say(_tr("取り込む結果なし（取り込み済み・誤検出か、位置なし）") if rows else _tr("結果を選択"))
            return []

        def after(saved) -> None:
            if not saved:
                return
            continued = self.mark_recorded(made, saved)
            text = _tr("{n} 件を観測記録に取り込み").format(n=len(saved))
            if continued:
                text += _tr("（継続 {k} 件）").format(k=continued)
            if skipped:
                text += _tr("（位置なし {k} 件は除外）").format(k=skipped)
            if wrong:
                text += _tr("（誤検出 {k} 件は除外）").format(k=wrong)
            if without:
                text += _tr("（分類なし {k} 件は除外）").format(k=without)
            self.say(text + self._review_text())
            if then is not None:
                then()

        # On one's 担当 of the image (tsudo 2026-12-05): taken now, or one's 担当 on another image closed first (then again).
        if not dock.owns(dock.image_named(image_id), lambda: self.import_rows(rows, then, watch)):
            return []
        asked = len(made)
        made = self._classes_asked(made)
        without = asked - len(made)
        if not made:
            self.say(_tr("取り込みなし: 分類が未選択（{k} 件）").format(k=without))
            return []
        entries = [e for _row, e in made]
        if len(entries) == 1 and dock.holds():
            # One, confirmed in the list: shown now (送信中), sent behind the screen, as 継続 and the form's records are.
            saved = [h.record for h in dock.hold(lambda b: b.add_many(entries, image=image_id, hold=True)) or []]
            after(saved)
            return saved
        result = dock.do(_tr("AI 結果の取り込み"), lambda b: b.add_many(entries, image=image_id), after, watch=watch)
        return result or []

    def mark_recorded(self, made: list[tuple[int, Any]], saved: list) -> int:
        """The rows of `made` (`entries`) recorded as `saved`; how many of them continue a thing."""
        here = {o.object_id for o in saved}
        names = {row: e.carry.object_name for row, e in made if e.carry is not None and e.carry.object_id in here}
        self.saved_as.update(names)
        # Not those left out (an individual recorded on the image already: book.add_many).
        kept = recorded_tags(saved)
        rows = {row for row, e in made if row < len(self.rows) and (e.ai is None or result_tag(e.ai.layer, e.ai.result_id) in kept)}
        self.imported |= {self.rows[row][1].tag for row in rows}
        for layer in self.layers:
            mark_imported(layer, rows)
        # What the rest may continue, without the things now in this image.
        self._match()
        return len(names)

    # ---- 建物台帳: the building each result is in (段階 3) -------------------------------------

    def _ask_buildings(self) -> None:
        """
        The building of 建物台帳 each result's point is in (the smallest, not demolished), read behind the screen for the
        results not asked yet; recorded with it (BUILDING_ID). Nothing without the ledger.
        """
        s = self.context.config.buildings
        if s is None:
            return
        wanted: dict[str, tuple[float, float]] = {}
        for _source, r in self.rows:
            if r.tag in self.building_at or r.tag in self._building_asked or r.tag in wanted:
                continue
            place = self._place(r)
            if place is None:
                self.building_at[r.tag] = None
                continue
            wanted[r.tag] = (place[0], place[1])
        if wanted and self._building_task is None:
            self._read_buildings(s, [(tag, x, y) for tag, (x, y) in wanted.items()])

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
            self.placed.emit()
            # Those listed meanwhile are asked next.
            self._ask_buildings()

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            self._building_task = None
            self._building_asked -= set(tags)
            # Not asked again until 最新を取得.
            self.building_at.update({t: None for t in tags})
            self.say(self.status + " / " + _tr("建物: {m}").format(m=message))

        self._building_task = run_task(_tr("AI 結果の建物の取得"), work, done, failed, hidden=True)

    # ---- the review (能動学習) ---------------------------------------------------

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
            self.choose([])
            self.say(_tr("要確認の結果なし") + self._review_text())
            return None
        self.choose([todo[0]])
        self.zoom_to([todo[0]])
        return todo[0]

    def accept_rows(self, rows: list[int]) -> list:
        """Records the chosen results as right (observations), then goes to the next one to look at."""
        if not rows:
            self.say(_tr("結果を選択"))
            return []
        return self.import_rows(rows, then=self.next_to_review)

    def reject_rows(self, rows: list[int], then: Optional[Callable[[], Any]] = None) -> list:
        """
        Records the chosen results as wrong: an area (誤検出) around each, its
        AI columns naming the result; `then` after.
        """
        if self.denied("ai_results.import"):
            return []
        book = self.ready_book()
        if book is None:
            return []
        dock = self.observations()
        image_id = self.image_id
        missing = book.ai_missing(areas=True)
        if missing:
            self.say(_tr("{s} には AI の誤検出は記録不可（管理者に連絡: 不可範囲・誤検出のレイヤーに列 {c} を追加）［E704］").format(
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
            self.say(_tr("誤検出にする結果なし（取り込み済み・誤検出済か、位置なし）") if rows else _tr("結果を選択"))
            return []

        def after(saved) -> None:
            if not saved:
                return
            self.rejected |= set(tags)
            self._match()
            self.say(_tr("{n} 件を誤検出として記録").format(n=len(saved)) + self._review_text())
            if then is not None:
                then()

        if not dock.owns(dock.image_named(image_id), lambda: self.reject_rows(rows, then)):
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
