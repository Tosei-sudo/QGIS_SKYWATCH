"""
「AI 学習（物体検出）」 as a Processing algorithm: a detection model trained
in QGIS on images and their labelled objects, written as an ONNX file that
「物体検出（AI）」 runs (and lists as 「学習済み」).

The labels are the observation records of each image (the boxes from their
length and heading, else the classification's 全長・全幅), with each image
looked over as a whole (its 担当 完了) as a place where everything is
labelled, less its 不可範囲; or the features of a
vector layer (points or polygons) and a class field. Classes are kinds of
the classification (分類体系), cut to a depth if asked, so what is found
can go straight back into the observation book.

Images outside the catalog come from training datasets (教師データセット,
made by 「教師データセットの作成」): image and annotation files listed by
their paths, trained on with the catalog's images or alone.

The input is the image as shown (RGB) or the values of chosen bands: one
band (単バンド) or several (マルチバンド). A model trained before can be
trained further (追加学習), new classes added to it.

Training runs on NumPy alone (see core/ai/train): nothing to install, in
the normal zip as in the Windows one. Another plugin can bring a network of
its own to the list (MIKAGE for AI: LibreYOLO26, rectangles that turn with
the object); what is trained on is the same (processing_provider/train_outside.py).
"""
from __future__ import annotations

import os
import re
import time
from typing import Callable

import numpy as np
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry, QgsPointXY, QgsProcessing,
    QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingParameterBoolean, QgsProcessingParameterDefinition,
    QgsProcessingParameterEnum, QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource, QgsProcessingParameterField,
    QgsProcessingParameterFile, QgsProcessingParameterFileDestination, QgsProcessingParameterMultipleLayers, QgsProcessingParameterNumber,
    QgsProcessingParameterString, QgsRasterLayer, QgsWkbTypes,
)
from qgis.PyQt.QtCore import QCoreApplication, QVariant
from qgis.PyQt.QtGui import QIcon

from ..core.ai.api import class_order
from ..core.ai.api import (
    TILE_SIZES, InputSpec, TrainError, TrainOptions, add_classes, band_statistics, history_entry, load_model, new_model, normalize, split, train,
)
from ..qgis_io.ai_io import band_values, check_bands, grid_of, render_rgba
from ..core.ai.api import DatasetError
from ..core.obs.api import RecordQuery
from ..qgis_io.ai_runtime import AiError
from ..qgis_io.dataset_io import DatasetImage, dataset_labels, image_grid, open_image, pixel_rows, read_datasets, whole_image
from ..qgis_io import shift_io
from ..qgis_io.pixel_place import cached_placement
from ..qgis_io.train_io import (
    Gathered, area_geometries, labels_from_book, labels_from_features, pixel_boxes, placed_by_pixels, thin, unsure_shapes, windows_of,
)
from ..qgis_io.network import on_main_thread
from ..qgis_io.outside_trainers import trainers
from ..qgis_io.tasks import error_text, wait
from ..qgis_io.train_files import turned_labels
from . import train_outside
from .detect_algorithm import image_info

HERE = os.path.dirname(os.path.dirname(__file__))
SIZES = ("small", "medium", "large")
#: The networks offered: 高精度 (residual), 軽量 (the first, plain one).
NETWORKS = ("res", "fpn4")
SOURCES = ("book", "layer")

#: The observation book of the plugin (records, areas, classification), given by the plugin.
_book: Callable[[], object] = lambda: None


def tr(text: str) -> str:
    return QCoreApplication.translate("Mikage", text)


def set_book(book: Callable[[], object]) -> None:
    """Where the algorithm finds the observation book: `() -> ObservationBook or None`."""
    global _book
    _book = book


#: チケット管理's desk (core/tickets TicketDesk; None while it cannot be used), given by the plugin.
_desk: Callable[[], object] = lambda: None


def set_desk(desk: Callable[[], object]) -> None:
    """Where the algorithm tells a ticket that its training is done: `() -> TicketDesk or None`."""
    global _desk
    _desk = desk


def _asked(title: str, ask: Callable[[], object]) -> object:
    """A request's answer: here in the algorithm's thread, or (processing.run runs it on the main one) in a task waited for."""
    return wait(title, lambda _task=None: ask()) if on_main_thread() else ask()


def current_book():
    """The observation book the plugin gave (None when there is none): 「観測記録をピクセル座標で書き出す」 reads it too."""
    return _book()


def parse_bands(text: str) -> list[int]:
    """Band numbers from `1,2,3` / `1-4` / `4 3 2`; empty for the image as shown."""
    out: list[int] = []
    for part in re.split(r"[,、，\s]+", (text or "").strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*[-‐－〜~]\s*(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            out += list(range(a, b + 1) if a <= b else range(a, b - 1, -1))
        elif part.isdigit():
            out.append(int(part))
        else:
            raise QgsProcessingException(tr("バンドは番号で指定（例 1,2,3,4 / 1-4 / 単バンドなら 1）"))
    if any(b < 1 for b in out) or len(set(out)) != len(out):
        raise QgsProcessingException(tr("バンドの番号は 1 以上で重複なし"))
    return out


def corners_of(box) -> list[tuple[float, float]]:
    """The corners of an upright box (centre x, centre y, width, height, …)."""
    cx, cy, w, h = (float(v) for v in box[:4])
    return [(cx + dx * w / 2, cy + dy * h / 2) for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def _normalized(feedback, model, windows: list) -> list:
    """The windows in the model's values (its bands' mean and deviation, worked out for a new one)."""
    if model.input.mode == "bands":
        if not model.input.mean:
            model.input.mean, model.input.std = band_statistics(windows)
            feedback.pushInfo(tr("バンドの正規化: 平均 {m}・標準偏差 {s}").format(
                m=", ".join(f"{v:.4g}" for v in model.input.mean), s=", ".join(f"{v:.4g}" for v in model.input.std)))
        windows = [normalize(w, model.input) for w in windows]
    return windows


class TrainAlgorithm(QgsProcessingAlgorithm):
    IMAGES = "IMAGES"
    DATASET = "DATASET"
    SOURCE = "SOURCE"
    LABELS = "LABELS"
    CLASS_FIELD = "CLASS_FIELD"
    KINDS = "KINDS"
    DEPTH = "DEPTH"
    BANDS = "BANDS"
    BASE_MODEL = "BASE_MODEL"
    EPOCHS = "EPOCHS"
    TILE = "TILE"
    SIZE = "SIZE"
    NETWORK = "NETWORK"
    PIXEL_SIZE = "PIXEL_SIZE"
    DEFAULT_SIZE = "DEFAULT_SIZE"
    BATCH = "BATCH"
    LEARNING_RATE = "LEARNING_RATE"
    VALIDATION = "VALIDATION"
    REMEMBER = "REMEMBER"
    TICKET = "TICKET"
    OUTPUT = "OUTPUT"
    BOXES = "BOXES"

    def createInstance(self) -> "TrainAlgorithm":  # noqa: N802 (QGIS's name)
        return TrainAlgorithm()

    def name(self) -> str:
        return "train_detector"

    def displayName(self) -> str:  # noqa: N802 (QGIS's name)
        return tr("AI 学習（物体検出）")

    def icon(self) -> QIcon:
        return QIcon(os.path.join(HERE, "resources", "ai_train.svg"))

    def shortHelpString(self) -> str:  # noqa: N802 (QGIS's name)
        return tr(
            "画像と、そこに記録した物体から物体検出モデルを学習し、ONNX で保存。保存したモデルは「物体検出（AI）」の"
            "「学習済み」で利用。\n\n"
            "画像: 地図上の画像（カタログの画像など）と、教師データセット（「教師データセットの作成」で作成する外部の画像と注釈の一覧。"
            "1 つのファイルに複数のフォルダを追記可能）。"
            "どちらか、または両方。データセットの画像はすべて注釈済みとみなし背景も学習。画素は画像と同じ"
            "（地図上にある画像なら「画素の大きさ」も適用）。\n"
            "教師データ: 観測記録の場合は各画像の記録（消失を除く）。枠の大きさは記録の長さ・向き、なければ分類体系の諸元（全長・全幅）、"
            "なければ既定の大きさ。担当が完了した画像（学習する大分類の記録がどれも作業中・差し戻しでない）は、"
            "不可範囲を除く画像全体を「すべて記録済み」とみなし背景も学習。"
            "観測記録で「誤検出」とした AI の結果は、必ずその周囲を背景として学習。"
            "ベクタレイヤーの場合は点・ポリゴンとクラスのフィールド（種別、または分類の名前・別名）。image_id のある地物はその画像のみに使用。\n"
            "クラス: 分類体系の種別。深さを指定すると上位の分類にまとめて学習（例 1 で「船舶」）。対象の種別を指定するとその配下のみ。\n"
            "バンド: 空の場合は表示と同じ（RGB）。番号を指定するとバンドの値で学習（1 つの場合は単バンド、例 1,2,3,4 でマルチバンド）。"
            "値は学習時の平均・標準偏差で正規化し、モデルに保存。\n"
            "追加学習: このプラグインで学習したモデルを指定すると、その重みから学習を継続。新しい種別はクラスとして追加。"
            "以前のクラスの精度を維持するため、以前の画像も合わせて指定すると効果的。\n"
            "ネットワーク: 高精度は残差ブロックとバッチ正規化の自作ネットワーク（GIoU・品質つき分類・重みの移動平均）。"
            "軽量は 1 回の更新が 2/3 ほどの時間で済むが精度は低め。"
            "別のプラグイン「MIKAGE for AI」をインストールした PC では、向きのある枠を学習する LibreYOLO26 も選択可能"
            "（入力は 640・1024 画素、表示と同じ RGB のみ）。\n"
            "チケット: 番号（TKT-000123）を指定すると、学習の終了時にモデルの名前と精度をチケットの履歴に記録し、"
            "きっかけが「AI の学習が終わった」の自動化を実行。\n\n"
            "追加ライブラリ不要（NumPy で学習、CPU のみ）。小さな物体は画素を小さく、大きな物体は画素を大きく。"
        )

    def initAlgorithm(self, config=None) -> None:  # noqa: N802 (QGIS's name)
        self.addParameter(QgsProcessingParameterMultipleLayers(self.IMAGES, tr("学習する画像（カタログ・地図上の画像）"),
                                                               QgsProcessing.SourceType.TypeRaster, optional=True))
        # A file, not a list of files: Processing's list of files takes only files it can open as layers.
        self.addParameter(QgsProcessingParameterFile(self.DATASET, tr("教師データセット（外部の画像と注釈、.json）"),
                                                     fileFilter=tr("教師データセット (*.json)"), optional=True))
        self.addParameter(QgsProcessingParameterEnum(self.SOURCE, tr("教師データ"),
                                                     [tr("観測記録（各画像の記録と不可範囲・誤検出）"), tr("ベクタレイヤー（下の欄）")], defaultValue=0))
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.LABELS, tr("教師データのレイヤー（点・ポリゴン）"),
            [QgsProcessing.SourceType.TypeVectorPoint, QgsProcessing.SourceType.TypeVectorPolygon], optional=True))
        self.addParameter(QgsProcessingParameterField(self.CLASS_FIELD, tr("クラスのフィールド（種別）"), parentLayerParameterName=self.LABELS,
                                                      optional=True))
        self.addParameter(QgsProcessingParameterString(self.KINDS, tr("対象の種別（カンマ区切り、空の場合はすべて）"), optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.DEPTH, tr("分類の深さ（0 で記録と同じ、1 で最上位）"),
                                                       QgsProcessingParameterNumber.Type.Integer, 0, False, 0, 10))
        self.addParameter(QgsProcessingParameterString(self.BANDS, tr("バンド（空の場合は表示と同じ RGB、例 1 / 1,2,3,4）"), optional=True))
        self.addParameter(QgsProcessingParameterFile(self.BASE_MODEL, tr("追加学習の元のモデル（空で新規）"), extension="onnx", optional=True))
        self.addParameter(QgsProcessingParameterNumber(self.EPOCHS, tr("エポック数"), QgsProcessingParameterNumber.Type.Integer, 30, False, 1, 1000))
        # The networks of other plugins (MIKAGE for AI), as they are when the tool is opened: after the tool's own, so theirs keep their numbers.
        self._trainers = trainers()
        self._tiles = [*TILE_SIZES, *sorted({t for trainer in self._trainers for t in trainer.tiles} - set(TILE_SIZES))]
        self.addParameter(QgsProcessingParameterEnum(self.TILE, tr("入力の大きさ（画素）"), [str(t) for t in self._tiles], defaultValue=1))
        self.addParameter(QgsProcessingParameterEnum(self.NETWORK, tr("ネットワーク"),
                                                     [tr("高精度（残差ネットワーク・BN）"), tr("軽量（高速・精度は低め）"), *(t.label for t in self._trainers)],
                                                     defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(self.SIZE, tr("モデルの大きさ"), [tr("小（高速）"), tr("中"), tr("大（高精度・低速）")],
                                                     defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber(self.PIXEL_SIZE, tr("画素の大きさ（画像の単位、0 で画像の画素）"),
                                                       QgsProcessingParameterNumber.Type.Double, 0, False, 0))
        advanced = [
            QgsProcessingParameterNumber(self.DEFAULT_SIZE, tr("大きさの不明な物体の枠（m）"), QgsProcessingParameterNumber.Type.Double,
                                         20, False, 0.1),
            QgsProcessingParameterNumber(self.BATCH, tr("バッチの大きさ"), QgsProcessingParameterNumber.Type.Integer, 8, False, 1, 64),
            QgsProcessingParameterNumber(self.LEARNING_RATE, tr("学習率（0 で自動）"), QgsProcessingParameterNumber.Type.Double, 0, False, 0, 0.1),
            QgsProcessingParameterNumber(self.VALIDATION, tr("検証に使用する割合（%）"), QgsProcessingParameterNumber.Type.Integer, 15, False, 0, 50),
            QgsProcessingParameterBoolean(self.REMEMBER, tr("「物体検出（AI）」のモデルに追加"), True),
            QgsProcessingParameterString(self.TICKET, tr("終了を通知するチケット（番号、例 TKT-000123）"), optional=True),
        ]
        for p in advanced:
            p.setFlags(p.flags() | QgsProcessingParameterDefinition.Flag.FlagAdvanced)
            self.addParameter(p)
        self.addParameter(QgsProcessingParameterFileDestination(self.OUTPUT, tr("学習したモデル（ONNX）"), tr("ONNX モデル (*.onnx)")))
        self.addParameter(QgsProcessingParameterFeatureSink(self.BOXES, tr("学習に使用した枠"), QgsProcessing.SourceType.TypeVectorPolygon,
                                                            optional=True, createByDefault=False))

    # ---- on the main thread ----

    def prepareAlgorithm(self, parameters, context, feedback) -> bool:  # noqa: N802 (QGIS's name)
        try:
            return self._prepare(parameters, context, feedback)
        except Exception:
            self._layers = []  # (as in processAlgorithm)
            raise

    def _prepare(self, parameters, context, feedback) -> bool:
        layers = [l for l in self.parameterAsLayerList(parameters, self.IMAGES, context) if isinstance(l, QgsRasterLayer)]
        # Several datasets: paths separated by `;` (one dataset file can also hold several folders).
        dataset_paths = [p.strip() for p in (self.parameterAsFile(parameters, self.DATASET, context) or "").split(";") if p.strip()]
        if not layers and not dataset_paths:
            raise QgsProcessingException(tr("学習する画像か教師データセットを指定"))
        try:
            self._datasets = read_datasets(dataset_paths)
        except DatasetError as e:
            raise QgsProcessingException(tr(str(e)))
        size = self.parameterAsDouble(parameters, self.PIXEL_SIZE, context)
        self._images = []
        self._layers = []
        for layer in layers:
            pixel = size if size > 0 else (layer.rasterUnitsPerPixelX() if layer.providerType() == "gdal" else 0)
            if not pixel > 0:
                pixel = max(layer.extent().width(), layer.extent().height()) / 4000
            name, image_id, _ = image_info(layer)
            # Read off the main thread: a copy of the layer, as QGIS's own map rendering algorithms do.
            self._layers.append(layer.clone())
            self._images.append({"name": name, "id": image_id, "crs": layer.crs(), "extent": layer.extent(),
                                 "pixel": pixel, "bands": layer.bandCount(), "placement": cached_placement(layer),
                                 "lined_up": bool(layer.customProperty(shift_io.SOURCE))})
        self._transform_context = context.transformContext()
        book = _book()
        taxonomy = list(book.taxonomy()) if book is not None else []
        self._taxonomy = taxonomy
        depth = self.parameterAsInt(parameters, self.DEPTH, context)
        kinds = [k.strip() for k in re.split(r"[,、，]", self.parameterAsString(parameters, self.KINDS, context) or "") if k.strip()]
        default_size = self.parameterAsDouble(parameters, self.DEFAULT_SIZE, context) or 20.0
        self._label_options = (taxonomy, depth, kinds, default_size)
        self._prepare_labels(parameters, context, book, bool(layers))
        self._base_path = self.parameterAsFile(parameters, self.BASE_MODEL, context)
        network = self.parameterAsEnum(parameters, self.NETWORK, context)
        self._trainer = train_outside.trainer_for(self._trainers[network - len(NETWORKS)] if network >= len(NETWORKS) else None, self._base_path)
        if self._trainer is not None:
            train_outside.check(self._trainer, parse_bands(self.parameterAsString(parameters, self.BANDS, context)), self._base_path)
        self._ticket = (self.parameterAsString(parameters, self.TICKET, context) or "").strip()
        self._ticket_desk = _desk() if self._ticket else None
        if self._ticket and self._ticket_desk is None:
            raise QgsProcessingException(tr("チケット管理は使用不可（設定ファイルに tickets なし、または練習モード）。チケットの欄を空にして実行"))
        return True

    def _prepare_labels(self, parameters, context, book, layers: bool) -> None:
        """What the objects of the map's images are taken from: the records or a layer."""
        taxonomy, depth, kinds, default_size = self._label_options
        source = SOURCES[self.parameterAsEnum(parameters, self.SOURCE, context)]
        if not layers:
            self._gathered = Gathered()
            self._source_label = ""
        elif source == "book":
            if book is None:
                raise QgsProcessingException(tr("観測記録の保存先が未選択（観測記録パネルで保存先を選択、またはベクタレイヤーを指定）"))
            if getattr(book, "scoped", False):
                # A shared store: the records and areas (不可範囲・誤検出) of the images are asked of it in the run (off the main thread).
                self._gathered = None
                self._label_book = book
                # The records read (around the images: the other images' too), to tell those carried from another image.
                self._label_known = list(book.records)
            else:
                self._gathered = labels_from_book(list(book.records), list(book.areas), taxonomy, depth, kinds, default_size)
            self._source_label = tr("観測記録（{label}）").format(label=book.label)
        else:
            features = self.parameterAsSource(parameters, self.LABELS, context)
            if features is None:
                raise QgsProcessingException(tr("教師データのレイヤーを指定"))
            field = self.parameterAsString(parameters, self.CLASS_FIELD, context)
            if not field:
                names = [f.name() for f in features.fields()]
                field = next((n for n in ("class", "KIND", "kind", "種別", "CLASS") if n in names), "")
            if not field:
                raise QgsProcessingException(tr("クラスのフィールドを指定"))
            try:
                self._gathered = labels_from_features(features.getFeatures(), features.fields(), features.sourceCrs(), self._transform_context,
                                                      field, taxonomy, depth, kinds, default_size)
            except ValueError as e:
                raise QgsProcessingException(tr(str(e)))
            self._source_label = tr("レイヤー（{field}）").format(field=field)

    # ---- in the algorithm's thread ----

    def processAlgorithm(self, parameters, context, feedback) -> dict:  # noqa: N802 (QGIS's name)
        try:
            return self._process(parameters, context, feedback)
        finally:
            # The layer copies go now: a refused run's algorithm lives on in QGIS's exception until exit, after GDAL.
            self._layers = []

    def _process(self, parameters, context, feedback) -> dict:
        started = time.monotonic()
        if self._ticket:  # (a wrong number is told before the hours of training, not after)
            try:
                _asked(tr("チケットの確認"), lambda: self._ticket_desk.ticket({"id": self._ticket}))
            except Exception as error:  # noqa: BLE001
                raise QgsProcessingException(tr("チケットの確認に失敗: {e}").format(e=error_text(error)))
        if self._gathered is None:
            self._gather_records()
        gathered: Gathered = self._gathered
        bands = parse_bands(self.parameterAsString(parameters, self.BANDS, context))
        options = TrainOptions(
            epochs=self.parameterAsInt(parameters, self.EPOCHS, context),
            tile=self._tiles[self.parameterAsEnum(parameters, self.TILE, context)],
            size=SIZES[self.parameterAsEnum(parameters, self.SIZE, context)],
            batch=self.parameterAsInt(parameters, self.BATCH, context),
            validation=self.parameterAsInt(parameters, self.VALIDATION, context) / 100,
        )
        rate = self.parameterAsDouble(parameters, self.LEARNING_RATE, context)
        # The datasets' annotations: read first, for their classes.
        try:
            external = dataset_labels(self._datasets, *self._label_options, self._transform_context, feedback.isCanceled)
        except DatasetError as e:
            raise QgsProcessingException(tr(str(e)))
        for path in external.missing[:10]:
            feedback.pushWarning(tr("ファイルなし（除外）: {path}").format(path=path))
        if len(external.missing) > 10:
            feedback.pushWarning(tr("他 {n} ファイルなし").format(n=len(external.missing) - 10))
        for name, n in external.read.items():
            feedback.pushInfo(tr("教師データセット「{name}」: 画像 {n}").format(name=name, n=n))
        skipped = dict(gathered.skipped)
        for why, n in external.skipped.items():
            skipped[why] = skipped.get(why, 0) + n
        for why, n in skipped.items():
            feedback.pushInfo(tr("対象外: {why} {n} 件").format(why=why, n=n))
        found = sorted({l.cls for l in gathered.labels} | external.classes)
        if not found:
            raise QgsProcessingException(tr("学習可能な物体なし（種別のある記録・地物、またはデータセットの注釈が必要）"))
        source = "・".join([s for s in [self._source_label] if s] + [tr("データセット「{name}」").format(name=n) for n in external.read])
        if self._trainer is not None:
            options.lr = rate
            return self._train_outside(parameters, context, feedback, options, gathered, external, found, source, started)

        model, new = self._model_to_train(parameters, context, feedback, bands, options, rate, found)
        model.depth = self.parameterAsInt(parameters, self.DEPTH, context)
        feedback.pushInfo(tr("クラス: {c}").format(c="・".join(model.classes)))
        feedback.pushInfo(tr("ネットワーク: {net}・{size}").format(
            net=tr("高精度（残差・BN）") if model.arch == "res" else tr("軽量"), size=model.widths))
        feedback.pushInfo(tr("入力: {input}・{t}×{t} 画素").format(
            input=tr("バンド {b} の値").format(b=", ".join(map(str, model.input.bands))) if model.input.mode == "bands" else tr("表示と同じ（RGB）"),
            t=model.tile))

        # The windows of every image.
        rng = np.random.default_rng(options.seed)
        windows = []
        counts: dict[str, int] = {}
        used_boxes = []
        names = []
        for i, image in enumerate(self._images):
            if feedback.isCanceled():
                return {}
            feedback.setProgressText(tr("画像を読み込み中… {name}").format(name=image["name"]))
            found_here, error = self._read(self._layers[i], image, model, self._labels_of(gathered, image, feedback), rng, feedback)
            if error:
                raise QgsProcessingException(error)
            feedback.setProgress(10 * (i + 1) / len(self._images))
            if found_here is None:
                continue
            part, grid, kept = found_here
            for c in kept[:, 4].astype(int):
                counts[model.classes[c]] = counts.get(model.classes[c], 0) + 1
            windows += part.windows
            names.append(image["name"])
            used_boxes.append((image, grid, kept))
        pixel = self.parameterAsDouble(parameters, self.PIXEL_SIZE, context)
        for i, external_image in enumerate(external.images):
            if feedback.isCanceled():
                return {}
            feedback.setProgressText(tr("画像を読み込み中… {name}").format(name=external_image.name))
            found_here, error = self._read_external(external_image, model, pixel, rng, feedback)
            feedback.setProgress(10 * (i + 1) / len(external.images))
            if error:
                feedback.pushWarning(error)
            if found_here is None:
                continue
            part, image, grid, kept = found_here
            for c in kept[:, 4].astype(int):
                counts[model.classes[c]] = counts.get(model.classes[c], 0) + 1
            windows += part.windows
            names.append(image["name"])
            if image["crs"].isValid():
                used_boxes.append((image, grid, kept))
        if not windows:
            raise QgsProcessingException(tr("学習可能な範囲なし。観測記録なら、記録した画像（同じ画像 ID）を指定"))
        windows = _normalized(feedback, model, windows)
        windows, dropped = thin(windows, rng)
        if dropped:
            feedback.pushWarning(tr("メモリに収まるよう範囲を {n} 件間引き").format(n=dropped))
        train_windows, check_windows = split(windows, options.validation, rng)
        feedback.pushInfo(tr("学習 {t} 範囲・検証 {c} 範囲・{e} エポック・バッチ {b}・学習率 {lr:g}").format(
            t=len(train_windows), c=len(check_windows), e=options.epochs, b=options.batch, lr=options.lr))

        try:
            run = train(model, train_windows, check_windows, options,
                        progress=lambda text, done: (feedback.setProgressText(tr(text)), feedback.setProgress(10 + 88 * done)),
                        log=lambda text: feedback.pushInfo(tr(text)), cancelled=feedback.isCanceled)
        except TrainError as e:
            raise QgsProcessingException(tr(str(e)))
        if run.stopped and run.epochs == 0:
            return {}
        if run.stopped:
            feedback.pushWarning(tr("中止。エポック {n} までの学習結果を保存").format(n=run.epochs))
        model.history.append(history_entry(run, names, counts, options, os.path.basename(self._base_path) if self._base_path else "", new))
        model.history[-1]["source"] = source

        path = self._model_path(parameters, context)
        try:
            with open(path, "wb") as f:
                f.write(model.onnx())
        except OSError as e:
            raise QgsProcessingException(tr("モデルの保存に失敗: {e}").format(e=error_text(e)))
        if run.best is not None:
            feedback.pushInfo(tr("検証（エポック {e}）: mAP50 {m50:.3f}・mAP50-95 {m:.3f}・適合率 {p:.2f}・再現率 {r:.2f}（{n} 件中）").format(
                e=run.best_epoch, m50=run.best.map50, m=run.best.map, p=run.best.precision, r=run.best.recall, n=run.best.objects))
        accuracy = f"mAP50 {run.best.map50:.3f}・mAP50-95 {run.best.map:.3f}" if run.best is not None else ""
        self._saved(parameters, context, feedback, path, started, run.stopped, accuracy)
        answer = {self.OUTPUT: path}
        rows = [(image, grid, [(corners_of(box), int(box[4])) for box in kept]) for image, grid, kept in used_boxes]
        self._write_boxes(parameters, context, model.classes, rows, answer)
        feedback.setProgress(100)
        return answer

    def _model_path(self, parameters, context) -> str:
        path = self.parameterAsFileOutput(parameters, self.OUTPUT, context)
        return path if path.lower().endswith(".onnx") else path + ".onnx"

    def _saved(self, parameters, context, feedback, path: str, started: float, stopped: bool, accuracy: str) -> None:
        """The model is there: remembered when asked (postProcessAlgorithm), and its ticket told."""
        self._remember = self.parameterAsBool(parameters, self.REMEMBER, context)
        self._path = path
        feedback.pushInfo(tr("保存: {path}（{s:.0f} 秒）").format(path=path, s=time.monotonic() - started))
        if not self._ticket or stopped:
            return
        try:
            _asked(tr("チケットに記録"), lambda: self._ticket_desk.trained({"ticket": self._ticket, "name": os.path.basename(path), "text": accuracy}))
            feedback.pushInfo(tr("チケット {no} の履歴に記録").format(no=self._ticket))
        except Exception as error:  # noqa: BLE001 (the model is saved: the training is not lost for it)
            feedback.pushWarning(tr("チケットへの記録に失敗: {e}").format(e=error_text(error)))

    def _train_outside(self, parameters, context, feedback, options: TrainOptions, gathered: Gathered, external, found: list, source: str,
                       started: float) -> dict:
        """The training by another plugin's trainer (train_outside.py)."""
        plan = train_outside.plan(self._trainer, self._base_path, options.tile, options.size, found, self._taxonomy, feedback)
        path = self._model_path(parameters, context)
        outcome = train_outside.OutsideTraining(
            list(zip(self._layers, self._images)), lambda image: self._labels_of(gathered, image, feedback, turned_labels), plan, options,
            self._transform_context, feedback, self.parameterAsInt(parameters, self.DEPTH, context),
            self.parameterAsDouble(parameters, self.PIXEL_SIZE, context)).run(external, source, path)
        if outcome is None:
            return {}
        self._saved(parameters, context, feedback, path, started, outcome.stopped, outcome.accuracy)
        answer = {self.OUTPUT: path}
        rows = [(image, grid, [(o.ring, o.cls) for o in objects]) for image, grid, objects in outcome.boxes]
        self._write_boxes(parameters, context, plan.classes, rows, answer)
        feedback.setProgress(100)
        return answer

    def _write_boxes(self, parameters, context, classes: list, used_boxes: list, answer: dict) -> None:
        """The boxes trained on (by image: the image, its grid, and each box' corners in its pixels and class), as a layer."""
        sink_crs = self._images[0]["crs"] if self._images else (used_boxes[0][0]["crs"] if used_boxes else QgsCoordinateReferenceSystem())
        fields = QgsFields()
        for name, kind in (("class", QVariant.String), ("image", QVariant.String)):
            fields.append(QgsField(name, kind))
        sink, dest = self.parameterAsSink(parameters, self.BOXES, context, fields, QgsWkbTypes.Type.Polygon, sink_crs)
        if sink is not None:
            for image, grid, boxes in used_boxes:
                to = QgsCoordinateTransform(image["crs"], sink_crs, self._transform_context)
                for ring, c in boxes:
                    corners = [grid.to_map(float(x), float(y)) for x, y in ring]
                    g = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in [*corners, corners[0]]]])
                    g.transform(to)
                    f = QgsFeature(fields)
                    f.setGeometry(g)
                    f.setAttributes([classes[c], image["name"]])
                    sink.addFeature(f, QgsFeatureSink.Flag.FastInsert)
            answer[self.BOXES] = dest

    def _model_to_train(self, parameters, context, feedback, bands, options: TrainOptions, rate, found: list) -> tuple:
        """The model, the classes new to it: trained on from a file, or new."""
        # The model: trained on from a file, or new.
        if self._base_path:
            try:
                with open(self._base_path, "rb") as f:
                    model = load_model(f.read())
            except OSError as e:
                raise QgsProcessingException(tr("元のモデルの読み込みに失敗: {e}").format(e=error_text(e)))
            except TrainError as e:
                raise QgsProcessingException(tr(str(e)))
            if bands and (model.input.mode != "bands" or model.input.bands != bands):
                raise QgsProcessingException(tr("バンドの指定が元のモデル（{was}）と異なる。空欄の場合は元のモデルと同じ").format(
                    was=", ".join(map(str, model.input.bands)) if model.input.mode == "bands" else "表示と同じ RGB"))
            if options.tile != model.tile:
                feedback.pushInfo(tr("入力の大きさは元のモデルの {t} 画素を維持").format(t=model.tile))
            options.tile = model.tile
            options.size = model.widths
            classes = class_order(found, self._taxonomy, model.classes)
            new = add_classes(model, classes)
            options.lr = rate or 1e-3
            feedback.pushInfo(tr("追加学習: {base}（{n} クラス{new}）").format(
                base=os.path.basename(self._base_path), n=len(model.classes),
                new=tr("、新しいクラス {c}").format(c="・".join(new)) if new else ""))
        else:
            classes = class_order(found, self._taxonomy)
            spec = InputSpec("bands", bands) if bands else InputSpec()
            try:
                model = new_model(classes, spec, options.tile, options.size, self.parameterAsInt(parameters, self.DEPTH, context),
                                  arch=NETWORKS[self.parameterAsEnum(parameters, self.NETWORK, context)])
            except TrainError as e:
                raise QgsProcessingException(tr(str(e)))
            options.lr = rate or options.lr
            new = []
        return model, new

    def _gather_records(self) -> None:
        """The labels of the records of the images chosen (観測記録)."""
        book, ids = self._label_book, tuple(dict.fromkeys(i["id"] for i in self._images if i["id"]))
        try:
            def fetch(_task=None) -> tuple:
                return book.fetch(RecordQuery(image_ids=ids)), book.fetch_areas(image_ids=ids)

            if not ids:
                records, areas = [], []
            elif on_main_thread():
                # processing.run (a script, the Python console) runs the algorithm here, where requests are
                # refused (qgis_io/network.py): asked in a task, waited for.
                records, areas = wait(tr("観測記録の取得"), fetch)
            else:
                records, areas = fetch()
        except Exception as error:  # noqa: BLE001
            raise QgsProcessingException(tr("観測記録の取得に失敗: {e}").format(e=error_text(error)))
        self._gathered = labels_from_book(records, areas, *self._label_options, known=self._label_known)

    def _labels_of(self, gathered: Gathered, image: dict, feedback=None, boxes_of: Callable = pixel_boxes) -> Callable:
        """The objects (as `boxes_of` gives them) and background of a map image, in a grid's pixels (records that know their pixel in the file there)."""
        placed, moved = placed_by_pixels(gathered.labels, image["id"], image.get("placement"), image.get("lined_up", False))
        if moved and feedback is not None:
            feedback.pushInfo(tr("{name}: 記録のピクセル位置で配置した物体 {n} 件").format(name=image["name"], n=moved))

        unsure, _moved = placed_by_pixels(gathered.unsure, image["id"], image.get("placement"), image.get("lined_up", False))

        def labels(grid, classes):
            return (boxes_of(placed, grid, image["crs"], self._transform_context, classes, image["id"]),
                    area_geometries(gathered.areas, grid, image["crs"], self._transform_context, image["id"]),
                    area_geometries(gathered.areas, grid, image["crs"], self._transform_context, image["id"], hard=True),
                    unsure_shapes(unsure, grid, image["crs"], self._transform_context, image["id"]))
        return labels

    def _read_external(self, external: DatasetImage, model, pixel_size: float, rng, feedback) -> tuple:
        """
        The windows of a dataset's image: ((windows, image, grid, boxes kept)
        or None, why it is left out). The image is opened here and dropped
        before returning; errors are given, not raised.
        """
        try:
            layer = open_image(external.item.image)
            native, grid = image_grid(layer, pixel_size)
        except (DatasetError, AiError) as e:
            return None, tr("{name}: {e}（除外）").format(name=external.name, e=e)
        image = {"name": external.name, "id": None, "crs": layer.crs(), "extent": layer.extent(), "pixel": grid.size_x,
                 "bands": layer.bandCount(), "background": True}
        if external.labels is not None:
            labels = lambda g, classes: (pixel_boxes(external.labels.labels, g, image["crs"], self._transform_context, classes, None),  # noqa: E731
                                         [whole_image(g)], [],
                                         unsure_shapes(external.labels.unsure, g, image["crs"], self._transform_context, None))
        else:
            labels = lambda g, classes: (pixel_rows(external.boxes, native, g, classes), [whole_image(g)])  # noqa: E731
        found, error = self._read(layer, image, model, labels, rng, feedback, grid)
        del layer
        if error:
            return None, error + tr("（除外）")
        if found is None:
            return None, ""
        part, grid, kept = found
        return (part, image, grid, kept), ""

    def _read(self, layer, image: dict, model, labels: Callable, rng, feedback, grid=None) -> tuple:
        """
        The windows of one image: ((windows, grid, boxes kept) or None when it
        has no objects, '' ) or (None, why it cannot be read). Errors are given,
        not raised, so no frame holding the layer outlives the run.
        """
        try:
            grid = grid or grid_of(image["extent"], image["pixel"])
            if model.input.mode == "bands":
                check_bands(layer, model.input.bands)
        except AiError as e:
            return None, tr("{name}: {e}").format(name=image["name"], e=e)
        if model.input.mode == "bands":
            read = lambda extent, w, h: band_values(layer, model.input.bands, extent, w, h)  # noqa: E731
        else:
            read = lambda extent, w, h: render_rgba(layer, extent, w, h, image["crs"], self._transform_context)  # noqa: E731
        got = labels(grid, model.classes)
        boxes, areas = got[0], got[1]
        # The wrong AI results recorded in the review (誤検出): a window of background each.
        hard = got[2] if len(got) > 2 else []
        # What the AI alone says (点検で自動継続): no data in the windows, neither an object nor background.
        blank = got[3] if len(got) > 3 else []
        if not len(boxes) and not image.get("background") and not hard:
            feedback.pushWarning(tr("{name}: 物体なし（この画像の記録・地物なし）").format(name=image["name"]))
            return None, ""
        part = windows_of(read, grid, boxes, areas, model.tile, rng, image["name"], feedback.isCanceled, hard, blank)
        if part.too_big:
            feedback.pushWarning(tr("{name}: 入力より大きな物体 {n} 件を除外（画素を大きく、または入力を大きく）").format(name=image["name"], n=part.too_big))
        kept = boxes[(boxes[:, 2] <= model.tile * 0.9) & (boxes[:, 3] <= model.tile * 0.9)]
        feedback.pushInfo(tr("{name}: 物体 {objects} 件・範囲 {windows}（背景のみ {neg}）・画素 {px:g}").format(
            name=image["name"], objects=len(kept), windows=len(part.windows), neg=part.negatives + part.hard, px=image["pixel"]))
        if part.hard:
            feedback.pushInfo(tr("{name}: 誤検出として確認した {n} 件の周囲を背景として学習").format(name=image["name"], n=part.hard))
        return (part, grid, kept), ""

    def postProcessAlgorithm(self, context, feedback) -> dict:  # noqa: N802 (QGIS's name)
        if getattr(self, "_remember", False) and getattr(self, "_path", ""):
            from ..qgis_io.prefs.ai import remember_trained_model

            remember_trained_model(os.path.splitext(os.path.basename(self._path))[0], self._path)
        return {}


def default_inputs(layers: list, active=None) -> dict:
    """The dialog's first choice: the active image (else the visible images)."""
    images = [l for l in layers if isinstance(l, QgsRasterLayer)]
    if not images:
        return {}
    return {TrainAlgorithm.IMAGES: [active.id()] if active in images else [images[0].id()]}

