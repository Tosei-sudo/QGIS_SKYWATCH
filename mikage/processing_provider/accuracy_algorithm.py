"""
「AI 検出の精度評価」 as a Processing algorithm (tsudo 2026-12-16: 「AI結果と
観測記録から precision・recall・F1 を計算したい。外部データの検証もしたいので
IoU・正解レイヤー・検出レイヤー・クラス整合フラグのパラメーターを持つツールに」
「PR カーブも。確信度フィールドを選ぶパラメーターで」).

A detection layer (the plugin's 物体検出, external AI results, any layer of
polygons or points) matched with the right answers (正解): a layer, or when
none is given the observation records of the detection layer's images (their
outline when measured with a width, else their point; the detections in a
不可範囲 not counted). core/ai/accuracy.py matches and counts,
qgis_io/accuracy_io.py finds the pairs. Writes the numbers of all and of each
class, the detections and the right answers with their judgement (to look at
on the map), the PR curve's steps, and a report (HTML) with the PR curve.

`mikage:detection_accuracy`. Reads only: nothing of the records or the AI
results is changed.
"""
from __future__ import annotations

import os
import time
from dataclasses import replace
from typing import Optional

from qgis.core import (
    QgsCategorizedSymbolRenderer, QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsFillSymbol, QgsGeometry, QgsMarkerSymbol,
    QgsProcessing, QgsProcessingAlgorithm, QgsProcessingException, QgsProcessingLayerPostProcessorInterface,
    QgsProcessingOutputNumber, QgsProcessingParameterBoolean, QgsProcessingParameterDefinition, QgsProcessingParameterExtent,
    QgsProcessingParameterFeatureSink, QgsProcessingParameterFeatureSource, QgsProcessingParameterField,
    QgsProcessingParameterFileDestination, QgsProcessingParameterNumber, QgsProcessingParameterString, QgsRendererCategory,
    QgsVectorLayer, QgsWkbTypes,
)
from qgis.PyQt.QtCore import QCoreApplication, QVariant
from qgis.PyQt.QtGui import QIcon

from ..core.ai.api import (
    ACCURACY_ALL, accuracy_summary, by_top_class, Evaluation, FN, FP, JUDGEMENT_CODES, match, number_text, report_html, TP,
)
from ..core.obs.api import RecordQuery
from ..qgis_io.accuracy_io import (
    CLASS_FIELDS, first_field, IMAGE_FIELD, in_extent, inside_any, layer_shapes, pairs_of, Read, record_shapes, SCORE_FIELDS,
    unseen_areas, WGS84,
)
from ..qgis_io.ai_results_io import RESULTS_OF
from ..qgis_io.detection_results import is_detection_layer
from ..qgis_io.network import on_main_thread
from ..qgis_io.tasks import error_text, wait
from . import train_algorithm

HERE = os.path.dirname(os.path.dirname(__file__))
#: The judgements' colours on the map: 正検出 green, 誤検出 red, 見落とし orange.
COLOURS = {"TP": "22,163,74", "FP": "220,38,38", "FN": "249,115,22"}
#: The fields an id is read from (an AI result's own id, a record's 観測 ID), else the feature id.
ID_FIELDS = ("result_id", "obs_id")
#: Post-processors waiting for their layer (QGIS keeps only a pointer).
_waiting: set = set()
#: The last run's evaluation (scripts, tests: Processing runs a copy of the algorithm).
_last: Optional[Evaluation] = None


def last_result() -> Optional[Evaluation]:
    return _last


def tr(text: str) -> str:
    return QCoreApplication.translate("Mikage", text)


def is_ai_layer(layer) -> bool:
    """A layer of AI results: the plugin's detection, or the external AI results of an image."""
    return isinstance(layer, QgsVectorLayer) and (is_detection_layer(layer) or bool(layer.customProperty(RESULTS_OF)))


def _fields(*pairs: tuple[str, QVariant.Type]) -> QgsFields:
    fields = QgsFields()
    for name, kind in pairs:
        fields.append(QgsField(name, kind))
    return fields


TABLE_FIELDS = _fields(("class", QVariant.String), ("truths", QVariant.Int), ("detections", QVariant.Int), ("tp", QVariant.Int),
                       ("fp", QVariant.Int), ("fn", QVariant.Int), ("precision", QVariant.Double), ("recall", QVariant.Double),
                       ("f1", QVariant.Double), ("mean_iou", QVariant.Double), ("ap", QVariant.Double))
DETECTION_FIELDS = _fields(("det_id", QVariant.String), ("class", QVariant.String), ("score", QVariant.Double), ("image_id", QVariant.String),
                           ("result", QVariant.String), ("judgement", QVariant.String), ("iou", QVariant.Double),
                           ("truth_id", QVariant.String), ("truth_class", QVariant.String))
TRUTH_FIELDS = _fields(("truth_id", QVariant.String), ("class", QVariant.String), ("name", QVariant.String), ("image_id", QVariant.String),
                       ("shape", QVariant.String), ("result", QVariant.String), ("judgement", QVariant.String), ("iou", QVariant.Double),
                       ("det_id", QVariant.String), ("det_class", QVariant.String), ("det_score", QVariant.Double))
CURVE_FIELDS = _fields(("class", QVariant.String), ("score", QVariant.Double), ("detections", QVariant.Int), ("tp", QVariant.Int),
                       ("fp", QVariant.Int), ("fn", QVariant.Int), ("precision", QVariant.Double), ("recall", QVariant.Double),
                       ("f1", QVariant.Double))
#: The fields' names on the screen.
ALIASES = {
    "class": "クラス", "truths": "正解", "detections": "検出", "tp": TP, "fp": FP, "fn": FN, "precision": "適合率", "recall": "再現率",
    "f1": "F1", "mean_iou": "平均IoU", "ap": "AP", "det_id": "検出ID", "score": "確信度", "image_id": "画像ID", "result": "判定（記号）",
    "judgement": "判定", "iou": "IoU", "truth_id": "正解ID", "truth_class": "正解のクラス", "name": "対象物", "shape": "形",
    "det_class": "検出のクラス", "det_score": "検出の確信度",
}


class JudgedLook(QgsProcessingLayerPostProcessorInterface):
    """A judged layer on the map: coloured by its judgement (outlines only, the image shows through), its fields named in Japanese."""

    def __init__(self, name: str, codes: tuple[str, ...]):
        super().__init__()
        self.name = name
        self.codes = codes

    def postProcessLayer(self, layer, context, feedback) -> None:  # noqa: N802 (QGIS's name)
        _waiting.discard(self)
        if not isinstance(layer, QgsVectorLayer):
            return
        layer.setName(self.name)
        name_fields(layer)
        if layer.geometryType() == QgsWkbTypes.GeometryType.NullGeometry:
            return
        names = {"TP": TP, "FP": FP, "FN": FN}
        categories = []
        for code in self.codes:
            colour = COLOURS[code]
            if layer.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                symbol = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": colour + ",255", "outline_width": "0.6"})
            else:
                symbol = QgsMarkerSymbol.createSimple({"name": "circle", "color": colour + ",255", "outline_color": "255,255,255,255",
                                                       "outline_width": "0.4", "size": "3"})
            categories.append(QgsRendererCategory(code, symbol, names[code]))
        layer.setRenderer(QgsCategorizedSymbolRenderer("result", categories))
        layer.triggerRepaint()


class TableLook(QgsProcessingLayerPostProcessorInterface):
    def __init__(self, name: str):
        super().__init__()
        self.name = name

    def postProcessLayer(self, layer, context, feedback) -> None:  # noqa: N802 (QGIS's name)
        _waiting.discard(self)
        if isinstance(layer, QgsVectorLayer):
            layer.setName(self.name)
            name_fields(layer)


def name_fields(layer: QgsVectorLayer) -> None:
    for i, f in enumerate(layer.fields()):
        if f.name() in ALIASES:
            layer.setFieldAlias(i, ALIASES[f.name()])


def _rounded(value: Optional[float], digits: int = 4) -> Optional[float]:
    return None if value is None else round(value, digits)


class AccuracyAlgorithm(QgsProcessingAlgorithm):
    DETECTIONS = "DETECTIONS"
    TRUTHS = "TRUTHS"
    IOU = "IOU"
    SAME_CLASS = "SAME_CLASS"
    TOP_CLASS = "TOP_CLASS"
    SCORE_FIELD = "SCORE_FIELD"
    MIN_SCORE = "MIN_SCORE"
    DETECTION_CLASS = "DETECTION_CLASS"
    TRUTH_CLASS = "TRUTH_CLASS"
    IMAGE_FIELD = "IMAGE_FIELD"
    NEAR = "NEAR"
    EXTENT = "EXTENT"
    OUTPUT = "OUTPUT"
    JUDGED_DETECTIONS = "JUDGED_DETECTIONS"
    JUDGED_TRUTHS = "JUDGED_TRUTHS"
    CURVE = "CURVE"
    REPORT = "REPORT"
    NUMBERS = ("PRECISION", "RECALL", "F1", "AP", "TP", "FP", "FN")

    def __init__(self):
        super().__init__()
        self._looks: dict[str, QgsProcessingLayerPostProcessorInterface] = {}

    def createInstance(self) -> "AccuracyAlgorithm":  # noqa: N802 (QGIS's name)
        return AccuracyAlgorithm()

    def name(self) -> str:
        return "detection_accuracy"

    def displayName(self) -> str:  # noqa: N802 (QGIS's name)
        return tr("AI 検出の精度評価")

    def icon(self) -> QIcon:
        return QIcon(os.path.join(HERE, "resources", "ai_accuracy.svg"))

    def shortHelpString(self) -> str:  # noqa: N802 (QGIS's name)
        return tr(
            "AI の検出結果を正解と照らし合わせ、適合率（precision）・再現率（recall）・F1・AP を全体とクラスごとに算出する。PR カーブは報告（HTML）に出力する。観測記録・AI 結果は変更しない。"
            "\n\n"
            "検出レイヤー: 物体検出（AI）の結果、外部 AI 結果のレイヤー、他のツールの結果（多角形・点）。\n"
            "正解レイヤー: 空の場合は観測記録（検出レイヤーの画像の記録）。長さ・幅・向きのある記録は外形の矩形、その他は記録の点。"
            "消失・不可・数量 2 以上・削除済みの記録は正解に含めない。不可範囲内の検出は集計しない。"
            "観測記録と比較する場合は、AI のクラスを観測記録の種別に読み替え（設定ファイルの aiModels の kinds、分類体系の名前・別名）。\n"
            "判定: 確信度の高い検出から順に、未対応の正解のうち最も重なりの大きいものと 1 対 1 で対応付ける（COCO と同じ）。"
            "多角形どうしは IoU がしきい値以上、点は相手の多角形の内側、点どうしは一致の距離以内で対応付ける。\n"
            "クラス整合: オンの場合、クラスが同じか上下の関係（「船舶」と「船舶 > 貨物船」）のときのみ対応付ける。大文字・小文字は区別しない。\n"
            "報告は大分類のみ: オンの場合、報告（HTML）の表と PR カーブを大分類（「船舶 > 貨物船」は「船舶」）に集計する。"
            "判定と全体の数は変わらず、結果の表・判定つきのレイヤーは細かいクラスのまま。\n"
            "確信度の列: PR カーブ・AP と確信度の下限に使用（空の場合は score）。\n"
            "画像 ID の列: 両方のレイヤーにあれば画像ごとに比較し、検出のない画像の正解は集計しない。\n"
            "出力: 結果の表（クラスごと）、判定つきの検出・正解（緑: 正検出、赤: 誤検出、橙: 見落とし）、PR カーブの表、報告（HTML）。"
        )

    def initAlgorithm(self, config=None) -> None:  # noqa: N802 (QGIS's name)
        shapes = [QgsProcessing.SourceType.TypeVectorPolygon, QgsProcessing.SourceType.TypeVectorPoint]
        self.addParameter(QgsProcessingParameterFeatureSource(self.DETECTIONS, tr("検出レイヤー（AI 結果）"), shapes))
        self.addParameter(QgsProcessingParameterFeatureSource(self.TRUTHS, tr("正解レイヤー（空なら観測記録）"), shapes, optional=True))
        iou = QgsProcessingParameterNumber(self.IOU, tr("IoU のしきい値"), QgsProcessingParameterNumber.Type.Double, 0.5, False, 0.01, 1.0)
        iou.setMetadata({"widget_wrapper": {"decimals": 2}})
        self.addParameter(iou)
        self.addParameter(QgsProcessingParameterBoolean(self.SAME_CLASS, tr("クラスが一致した場合のみ正解（クラス整合）"), True))
        self.addParameter(QgsProcessingParameterBoolean(self.TOP_CLASS, tr("報告は大分類のみ（「船舶 > 貨物船」は「船舶」に集計）"), False))
        self.addParameter(QgsProcessingParameterField(self.SCORE_FIELD, tr("確信度の列（PR カーブ。空なら score）"), parentLayerParameterName=self.DETECTIONS,
                                                      type=QgsProcessingParameterField.DataType.Numeric, optional=True))
        advanced = [
            QgsProcessingParameterNumber(self.MIN_SCORE, tr("確信度の下限（0 ですべて）"), QgsProcessingParameterNumber.Type.Double, 0, False, 0),
            QgsProcessingParameterField(self.DETECTION_CLASS, tr("検出のクラスの列（空なら kind・class）"), parentLayerParameterName=self.DETECTIONS,
                                        optional=True),
            QgsProcessingParameterField(self.TRUTH_CLASS, tr("正解のクラスの列（空なら kind・class）"), parentLayerParameterName=self.TRUTHS,
                                        optional=True),
            QgsProcessingParameterString(self.IMAGE_FIELD, tr("画像 ID の列（両方にあれば画像ごとに比較）"), IMAGE_FIELD, optional=True),
            QgsProcessingParameterNumber(self.NEAR, tr("点どうしの一致の距離（m）"), QgsProcessingParameterNumber.Type.Double, 10, False, 0),
            QgsProcessingParameterExtent(self.EXTENT, tr("評価する範囲（指定なしで全体）"), optional=True),
        ]
        advanced[0].setMetadata({"widget_wrapper": {"decimals": 2}})
        advanced[4].setMetadata({"widget_wrapper": {"decimals": 1}})
        for p in advanced:
            p.setFlags(p.flags() | QgsProcessingParameterDefinition.Flag.FlagAdvanced)
            self.addParameter(p)
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUTPUT, tr("結果の表"), QgsProcessing.SourceType.TypeVector))
        self.addParameter(QgsProcessingParameterFeatureSink(self.JUDGED_DETECTIONS, tr("判定つきの検出"), QgsProcessing.SourceType.TypeVectorAnyGeometry,
                                                            optional=True, createByDefault=True))
        self.addParameter(QgsProcessingParameterFeatureSink(self.JUDGED_TRUTHS, tr("判定つきの正解"), QgsProcessing.SourceType.TypeVectorPoint,
                                                            optional=True, createByDefault=True))
        self.addParameter(QgsProcessingParameterFeatureSink(self.CURVE, tr("PR カーブの表"), QgsProcessing.SourceType.TypeVector,
                                                            optional=True, createByDefault=False))
        self.addParameter(QgsProcessingParameterFileDestination(self.REPORT, tr("報告（HTML、PR カーブつき）"), tr("HTML (*.html)"),
                                                                optional=True, createByDefault=True))
        for name, text in zip(self.NUMBERS, (tr("適合率"), tr("再現率"), "F1", "AP", tr("正検出"), tr("誤検出"), tr("見落とし"))):
            self.addOutput(QgsProcessingOutputNumber(name, text))

    # ---- on the main thread ----

    def prepareAlgorithm(self, parameters, context, feedback) -> bool:  # noqa: N802 (QGIS's name)
        dets = self.parameterAsVectorLayer(parameters, self.DETECTIONS, context)
        if dets is None:
            raise QgsProcessingException(tr("検出レイヤーを指定"))
        truths = self.parameterAsVectorLayer(parameters, self.TRUTHS, context)
        image_field = (self.parameterAsString(parameters, self.IMAGE_FIELD, context) or "").strip()
        names = dets.fields().names()
        self._det_name = dets.name()
        self._det_image_field = first_field(names, [image_field]) if image_field else ""
        self._det_image = str(dets.customProperty(RESULTS_OF) or "")
        self._det_id_field = first_field(names, ID_FIELDS)
        self._det_class_field = self._field(parameters, self.DETECTION_CLASS, context, names, CLASS_FIELDS)
        self._score_field = self._field(parameters, self.SCORE_FIELD, context, names, SCORE_FIELDS)
        self._detection_layer = is_detection_layer(dets)
        self._book = None
        self._records = None
        self._areas: list = []
        self._kinds = {}
        self._taxonomy: list = []
        if truths is not None:
            tnames = truths.fields().names()
            self._truth_name = truths.name()
            self._truth_image_field = first_field(tnames, [image_field]) if image_field else ""
            self._truth_id_field = first_field(tnames, ID_FIELDS)
            self._truth_class_field = self._field(parameters, self.TRUTH_CLASS, context, tnames, CLASS_FIELDS)
            self._ids: tuple = ()
            return True
        # The observation records of the detection layer's images.
        book = train_algorithm.current_book()
        if book is None:
            raise QgsProcessingException(tr("観測記録の保存先が未選択（観測記録パネルで保存先を選択するか、正解レイヤーを指定）"))
        if self._det_image_field:
            index = dets.fields().indexOf(self._det_image_field)
            ids = sorted(str(v).strip() for v in dets.uniqueValues(index) if v is not None and str(v).strip() and str(v) != "NULL")
        else:
            ids = [self._det_image] if self._det_image else []
        if not ids:
            raise QgsProcessingException(tr("検出レイヤーに画像 ID なし（画像 ID の列を指定するか、正解レイヤーを指定）"))
        self._ids = tuple(ids)
        self._truth_name = tr("観測記録（{label}）").format(label=getattr(book, "label", "") or tr("保存先"))
        self._taxonomy = list(book.taxonomy())
        if self._detection_layer and self._det_class_field.lower() == "class":
            # The plugin's detection: its classes as the records' kinds (the model's `kinds`, else the classification).
            from .detect_algorithm import detect_models

            self._kinds = {m.label: dict(m.kinds) for m in detect_models()[0]}
        if getattr(book, "scoped", False):
            self._book = book  # a shared store: asked in the run (off the main thread)
        else:
            self._records = [o for o in book.records if o.image_id in self._ids]
            self._areas = [a for a in book.areas if a.image_id in self._ids]
        return True

    def _field(self, parameters, name: str, context, names: list, auto: tuple) -> str:
        """The field chosen, else the first of `auto` the layer has ('' none)."""
        if name not in parameters:
            chosen = []
        elif hasattr(self, "parameterAsStrings"):  # QGIS 3.32 and later (parameterAsFields deprecated)
            chosen = self.parameterAsStrings(parameters, name, context)
        else:
            chosen = self.parameterAsFields(parameters, name, context)
        if chosen and chosen[0]:
            if chosen[0] not in names:
                raise QgsProcessingException(tr("レイヤーに列がない: {f}").format(f=chosen[0]))
            return chosen[0]
        return first_field(names, auto)

    # ---- in the algorithm's thread ----

    def processAlgorithm(self, parameters, context, feedback) -> dict:  # noqa: N802 (QGIS's name)
        started = time.monotonic()
        transform = context.transformContext()
        notes: list[str] = []
        source = self.parameterAsSource(parameters, self.DETECTIONS, context)
        if source is None:
            raise QgsProcessingException(self.invalidSourceError(parameters, self.DETECTIONS))
        kind_of = self._kind_reader(source.fields())
        det_read = layer_shapes(source.getFeatures(), source.sourceCrs(), transform, self._det_class_field, self._score_field,
                                self._det_image_field, self._det_image, kind_of, feedback.isCanceled, self._det_id_field)
        dets = det_read.shapes
        least = self.parameterAsDouble(parameters, self.MIN_SCORE, context)
        if least > 0:
            if not self._score_field:
                raise QgsProcessingException(tr("確信度の下限には確信度の列が必要（確信度の列を指定）"))
            low = [d for d in dets if d.score is not None and d.score < least]
            dets = [d for d in dets if d.score is None or d.score >= least]
            if low:
                notes.append(tr("確信度 {s:g} 未満の検出 {n} 件は対象外").format(s=least, n=len(low)))
        feedback.setProgress(10)
        if self._ids:
            (truth_read, unsure), areas = self._read_records()
            by_image = True
        else:
            tsource = self.parameterAsSource(parameters, self.TRUTHS, context)
            if tsource is None:
                raise QgsProcessingException(self.invalidSourceError(parameters, self.TRUTHS))
            truth_read = layer_shapes(tsource.getFeatures(), tsource.sourceCrs(), transform, self._truth_class_field, "",
                                      self._truth_image_field, "", None, feedback.isCanceled, self._truth_id_field)
            areas, unsure = [], []
            by_image = bool(self._truth_image_field) and (bool(self._det_image_field) or bool(self._det_image))
        truths = truth_read.shapes
        for what, read in ((tr("検出"), det_read), (tr("正解"), truth_read)):
            for why, n in sorted(read.skipped.items()):
                notes.append(tr("{what}にしない地物: {why} {n} 件").format(what=what, why=why, n=n))
        dets, truths = self._compared(parameters, context, notes, dets, areas, by_image, truths)
        feedback.setProgress(20)
        iou_min = self.parameterAsDouble(parameters, self.IOU, context)
        same_class = self.parameterAsBool(parameters, self.SAME_CLASS, context)
        near = self.parameterAsDouble(parameters, self.NEAR, context)
        feedback.setProgressText(tr("重なりを計算中…"))
        pairs = pairs_of(dets, truths, iou_min, near, by_image, transform, feedback.isCanceled)
        if feedback.isCanceled():
            return {}
        if unsure:
            # Where only a record nobody looked at is (点検で自動継続): neither right nor wrong.
            matched = {p.det for p in pairs}
            there = {p.det for p in pairs_of(dets, unsure, iou_min, near, by_image, transform, feedback.isCanceled)} - matched
            if there:
                kept = [i for i in range(len(dets)) if i not in there]
                at = {i: n for n, i in enumerate(kept)}
                dets, pairs = [dets[i] for i in kept], [replace(p, det=at[p.det]) for p in pairs]
                notes.append(tr("点検で自動継続の記録の場所の検出 {n} 件は対象外").format(n=len(there)))
        feedback.setProgress(80)
        det_items, truth_items = [d.item() for d in dets], [t.item() for t in truths]
        evaluation = match(det_items, truth_items, pairs, same_class)
        top_class = self.parameterAsBool(parameters, self.TOP_CLASS, context)
        global _last
        _last = evaluation
        if self._score_field and evaluation.unscored:
            notes.append(tr("確信度のない検出 {n} 件は PR カーブに含めない").format(n=evaluation.unscored))
        if not self._score_field:
            notes.append(tr("確信度の列なし: PR カーブ・AP なし"))
        results = self._write(parameters, context, evaluation, dets, truths)
        conditions = self._conditions(dets, least, by_image, truths, iou_min, same_class, top_class)
        report = self.parameterAsFileOutput(parameters, self.REPORT, context)
        if report:
            if not os.path.splitext(report)[1]:
                report += ".html"
            try:
                os.makedirs(os.path.dirname(os.path.abspath(report)), exist_ok=True)
                # The report alone by 大分類 (the same judgements): the table and the judged layers keep their classes.
                shown = by_top_class(evaluation, det_items, truth_items) if top_class else evaluation
                with open(report, "w", encoding="utf-8", newline="\n") as f:
                    f.write(report_html(shown, conditions, notes, level=tr("大分類") if top_class else tr("クラス")))
            except OSError as error:
                raise QgsProcessingException(tr("報告の書き出しに失敗: {e}").format(e=error))
            results[self.REPORT] = report
        self._tell(feedback, started, notes, dets, truths, evaluation)
        results.update(numbers(evaluation))
        feedback.setProgress(100)
        return results

    def _tell(self, feedback, started, notes: list[str], dets: list, truths: list, evaluation) -> None:
        """What came out, into the log."""
        for note in notes:
            feedback.pushInfo(note)
        feedback.pushInfo(tr("検出 {d} 件（{dn}）・正解 {t} 件（{tn}）").format(d=f"{len(dets):,}", dn=self._det_name, t=f"{len(truths):,}",
                                                                          tn=self._truth_name))
        feedback.pushInfo(accuracy_summary(evaluation))
        best = evaluation.best()
        if best is not None:
            feedback.pushInfo(tr("F1 が最大になる確信度: {s:.3f} 以上（適合率 {p}・再現率 {r}・F1 {f}）").format(
                s=best.score, p=number_text(best.precision), r=number_text(best.recall), f=number_text(best.f1)))
        for label, c in list(evaluation.by_class.items())[:12]:
            feedback.pushInfo(tr("  {label}: 正解 {t}・検出 {d}・適合率 {p}・再現率 {r}・F1 {f}").format(
                label=label, t=c.truths, d=c.detections, p=number_text(c.precision), r=number_text(c.recall), f=number_text(c.f1)))
        feedback.pushInfo(tr("{s:.1f} 秒").format(s=time.monotonic() - started))
        if not truths:
            feedback.pushWarning(tr("正解なし（観測記録・正解レイヤーを確認）"))
        if not dets:
            feedback.pushWarning(tr("検出なし（検出レイヤー・確信度の下限を確認）"))

    def _conditions(self, dets: list, least, by_image, truths: list, iou_min, same_class, top_class) -> list:
        """What the numbers were made with, for the report."""
        conditions = [
            (tr("検出レイヤー"), self._det_name),
            (tr("正解"), self._truth_name if self._ids else tr("{name}（レイヤー）").format(name=self._truth_name)),
            (tr("IoU のしきい値"), f"{iou_min:g}"),
            (tr("クラス整合"), tr("オン（同じか上下の関係のクラスのみ）") if same_class else tr("オフ（クラスを区別しない）")),
            (tr("確信度の列"), self._score_field or tr("なし")),
            (tr("比較方法"), tr("画像ごと（{n} 枚）").format(n=len({d.image for d in dets} | {t.image for t in truths})) if by_image else tr("全体で")),
        ]
        if least > 0:
            conditions.append((tr("確信度の下限"), f"{least:g}"))
        if top_class:
            conditions.append((tr("報告のクラス"), tr("大分類のみ")))
        return conditions

    def _compared(self, parameters, context, notes: list[str], dets: list, areas, by_image, truths: list) -> tuple:
        """
        The detections and truths compared: of the images looked at, in the extent, outside 不可範囲; the rest told in `notes`.
        """
        if by_image:
            images = {d.image for d in dets}
            elsewhere = [t for t in truths if t.image not in images]
            if elsewhere:
                truths = [t for t in truths if t.image in images]
                notes.append(tr("検出のない画像の正解 {n} 件は対象外").format(n=len(elsewhere)))
        extent = self.parameterAsExtent(parameters, self.EXTENT, context, WGS84) if parameters.get(self.EXTENT) else None
        if extent is not None and not extent.isNull() and not extent.isEmpty():
            out_d = [d for d in dets if not in_extent(d, extent)]
            out_t = [t for t in truths if not in_extent(t, extent)]
            dets = [d for d in dets if in_extent(d, extent)]
            truths = [t for t in truths if in_extent(t, extent)]
            if out_d or out_t:
                notes.append(tr("評価する範囲の外: 検出 {d} 件・正解 {t} 件").format(d=len(out_d), t=len(out_t)))
        if areas:
            hidden = [d for d in dets if inside_any(d, areas)]
            if hidden:
                dets = [d for d in dets if not inside_any(d, areas)]
                notes.append(tr("不可範囲の中の検出 {n} 件は対象外").format(n=len(hidden)))
        if not dets and not truths:
            raise QgsProcessingException(tr("比較する検出も正解もなし（レイヤー・範囲・画像 ID の列を確認）"))
        return dets, truths

    def _kind_reader(self, fields):
        """
        `kind_of(class, feature)` for the plugin's detection compared with the records: its class as the 種別 it is
        recorded as (the model's `kinds`, else the classification); None otherwise (the class as it is).
        """
        if not self._taxonomy or not self._detection_layer or self._det_class_field.lower() != "class":
            return None
        from ..core.ai_results import detected_kind

        model_index = fields.indexOf("model")
        kinds, taxonomy = self._kinds, self._taxonomy

        def kind_of(cls: str, feature) -> str:
            model = str(feature[model_index]) if model_index >= 0 and feature[model_index] is not None else ""
            return detected_kind(cls, kinds.get(model, {}), taxonomy)

        return kind_of

    def _read_records(self) -> tuple[tuple[Read, list], list]:
        """The records (record_shapes) and 不可範囲 of the detection layer's images: as read, or asked of a shared store."""
        records, areas = self._records, self._areas
        if self._book is not None:
            book, ids = self._book, self._ids

            def ask(_task=None):
                return book.fetch(RecordQuery(image_ids=ids)), book.fetch_areas(ids)

            try:
                records, areas = wait(tr("観測記録の取得"), ask) if on_main_thread() else ask()
            except Exception as error:  # noqa: BLE001
                raise QgsProcessingException(tr("観測記録の取得に失敗: {e}").format(e=error_text(error)))
        return record_shapes(records or []), unseen_areas(areas or [])

    def _write(self, parameters, context, evaluation: Evaluation, dets: list, truths: list) -> dict:
        out: dict = {}
        self._looks = {}
        sink, dest = self.parameterAsSink(parameters, self.OUTPUT, context, TABLE_FIELDS, QgsWkbTypes.Type.NoGeometry, WGS84)
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))
        rows = [(ACCURACY_ALL, evaluation.total), *evaluation.by_class.items()]
        for label, c in rows:
            f = QgsFeature(TABLE_FIELDS)
            f.setAttributes([label, c.truths, c.detections, c.tp, c.fp, c.fn, _rounded(c.precision), _rounded(c.recall), _rounded(c.f1),
                             _rounded(c.mean_iou), _rounded(c.ap)])
            sink.addFeature(f, QgsFeatureSink.Flag.FastInsert)
        out[self.OUTPUT] = dest
        self._looks[dest] = TableLook(tr("精度評価の結果"))

        polygon = any(not d.is_point for d in dets)
        kind = QgsWkbTypes.Type.MultiPolygon if polygon else QgsWkbTypes.Type.MultiPoint
        sink, dest = self.parameterAsSink(parameters, self.JUDGED_DETECTIONS, context, DETECTION_FIELDS, kind, WGS84)
        if sink is not None:
            for d, j in zip(dets, evaluation.detections):
                if d.is_point == polygon:
                    continue  # (a point among polygons: not drawn)
                g = QgsGeometry(d.geometry)
                g.convertToMultiType()
                other = truths[j.other] if j.other is not None else None
                f = QgsFeature(DETECTION_FIELDS)
                f.setGeometry(g)
                f.setAttributes([d.key, d.cls, d.score, d.image, JUDGEMENT_CODES[j.judgement], j.text, _rounded(j.iou),
                                 other.key if other else None, other.cls if other else None])
                sink.addFeature(f, QgsFeatureSink.Flag.FastInsert)
            out[self.JUDGED_DETECTIONS] = dest
            self._looks[dest] = JudgedLook(tr("判定つきの検出"), ("TP", "FP"))

        sink, dest = self.parameterAsSink(parameters, self.JUDGED_TRUTHS, context, TRUTH_FIELDS, QgsWkbTypes.Type.Point, WGS84)
        if sink is not None:
            for t, j in zip(truths, evaluation.truths):
                other = dets[j.other] if j.other is not None else None
                f = QgsFeature(TRUTH_FIELDS)
                f.setGeometry(QgsGeometry.fromPointXY(t.place()))
                f.setAttributes([t.key, t.cls, t.name or None, t.image, tr("点") if t.is_point else tr("外形"), JUDGEMENT_CODES[j.judgement],
                                 j.text, _rounded(j.iou), other.key if other else None, other.cls if other else None,
                                 other.score if other else None])
                sink.addFeature(f, QgsFeatureSink.Flag.FastInsert)
            out[self.JUDGED_TRUTHS] = dest
            self._looks[dest] = JudgedLook(tr("判定つきの正解"), ("TP", "FN"))

        sink, dest = self.parameterAsSink(parameters, self.CURVE, context, CURVE_FIELDS, QgsWkbTypes.Type.NoGeometry, WGS84)
        if sink is not None:
            for label, curve in [(ACCURACY_ALL, evaluation.curve), *evaluation.curves.items()]:
                for p in curve:
                    f = QgsFeature(CURVE_FIELDS)
                    f.setAttributes([label, p.score, p.detections, p.tp, p.fp, p.fn, _rounded(p.precision), _rounded(p.recall), _rounded(p.f1)])
                    sink.addFeature(f, QgsFeatureSink.Flag.FastInsert)
            out[self.CURVE] = dest
            self._looks[dest] = TableLook(tr("PR カーブ"))
        return out

    def postProcessAlgorithm(self, context, feedback) -> dict:  # noqa: N802 (QGIS's name)
        for layer_id in context.layersToLoadOnCompletion():
            look = self._looks.get(layer_id)
            if look is not None:
                details = context.layerToLoadOnCompletionDetails(layer_id)
                _waiting.add(look)
                details.setPostProcessor(look)
        return {}


def default_inputs(layers: list, active=None) -> dict:
    """
    The dialog's first choice: the active layer when it is AI results, else
    the AI results of the active image (else the first AI layer); its score
    field when it has one. The right answers left empty (観測記録).
    """
    from qgis.core import QgsRasterLayer

    ai = [l for l in layers if is_ai_layer(l)]
    if not ai:
        return {}
    layer = active if active in ai else None
    if layer is None and isinstance(active, QgsRasterLayer):
        from .detect_algorithm import image_info

        image_id = image_info(active)[1]
        layer = next((l for l in ai if image_id and str(l.customProperty(RESULTS_OF) or "") == image_id), None)
    layer = layer or ai[0]
    answer = {AccuracyAlgorithm.DETECTIONS: layer.id()}
    score = first_field(layer.fields().names(), SCORE_FIELDS)
    if score:
        answer[AccuracyAlgorithm.SCORE_FIELD] = score
    return answer


def numbers(evaluation: Evaluation) -> dict:
    """The run's numbers as the algorithm returns them."""
    t = evaluation.total
    return {"PRECISION": t.precision, "RECALL": t.recall, "F1": t.f1, "AP": t.ap, "TP": t.tp, "FP": t.fp, "FN": t.fn}

