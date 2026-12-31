"""
「CMYK を RGB に変換」 as a Processing algorithm (tsudo 2026-12-10): a CMYK
GeoTIFF (opened in QGIS from a file GDAL reads) into a 3-band RGB GeoTIFF
with the simple formula, no ICC profile (qgis_io.cmyk_io). Batch runs come
with Processing. The result layer is named `<image>_rgb` and, when it is not
8 bits, drawn from 0 to its white (QGIS would stretch it otherwise).
"""
from __future__ import annotations

import os

from qgis.core import (
    QgsContrastEnhancement, QgsMultiBandColorRenderer, QgsProcessingAlgorithm, QgsProcessingException,
    QgsProcessingLayerPostProcessorInterface, QgsProcessingParameterBand, QgsProcessingParameterDefinition, QgsProcessingParameterEnum,
    QgsProcessingParameterNumber, QgsProcessingParameterRasterDestination, QgsProcessingParameterRasterLayer, QgsRasterLayer,
)
from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon

from ..qgis_io.cmyk_io import BYTE, KEEP, CmykError, cmyk_to_rgb
from .pansharpen_algorithm import _waiting, file_of

HERE = os.path.dirname(os.path.dirname(__file__))
TYPE_KEYS = [KEEP, BYTE]
TYPE_LABELS = ["元の型を維持（8 ビットは 8 ビット、16 ビットは 16 ビット）", "8 ビット（0〜255）"]
FOUND = {"marked": "ファイルの色情報（CMYK）から判定", "guessed": "色情報がないため、バンド 1〜4 を C・M・Y・K とみなす", "chosen": "選択したバンドを使用"}


def tr(text: str) -> str:
    return QCoreApplication.translate("Mikage", text)


class ShowRgb(QgsProcessingLayerPostProcessorInterface):
    """Names the result layer and draws its three bands as RGB from 0 to white (`full`; None: QGIS's own for 8 bits)."""

    def __init__(self, name: str, full):
        super().__init__()
        self.name = name
        self.full = full

    def postProcessLayer(self, layer, context, feedback) -> None:  # noqa: N802 (QGIS's name)
        _waiting.discard(self)
        if not isinstance(layer, QgsRasterLayer):
            return
        layer.setName(self.name)
        if self.full is None or layer.bandCount() < 3:
            return
        provider = layer.dataProvider()
        renderer = QgsMultiBandColorRenderer(provider, 1, 2, 3)
        for band, put in ((1, renderer.setRedContrastEnhancement), (2, renderer.setGreenContrastEnhancement),
                          (3, renderer.setBlueContrastEnhancement)):
            enhancement = QgsContrastEnhancement(provider.dataType(band))
            enhancement.setContrastEnhancementAlgorithm(QgsContrastEnhancement.ContrastEnhancementAlgorithm.StretchToMinimumMaximum)
            enhancement.setMinimumValue(0)
            enhancement.setMaximumValue(float(self.full))
            put(enhancement)
        layer.setRenderer(renderer)
        layer.triggerRepaint()


class CmykToRgbAlgorithm(QgsProcessingAlgorithm):
    INPUT = "INPUT"
    C_BAND = "C_BAND"
    M_BAND = "M_BAND"
    Y_BAND = "Y_BAND"
    K_BAND = "K_BAND"
    FULL = "FULL"
    DATA_TYPE = "DATA_TYPE"
    OUTPUT = "OUTPUT"

    def __init__(self):
        super().__init__()
        self._file = ""
        self._name = ""
        self._show = ("", None)
        #: What was made (for scripts and tests): the CmykResult of the last run.
        self.result = None

    def createInstance(self) -> "CmykToRgbAlgorithm":  # noqa: N802 (QGIS's name)
        return CmykToRgbAlgorithm()

    def name(self) -> str:
        return "cmyk_to_rgb"

    def displayName(self) -> str:  # noqa: N802 (QGIS's name)
        return tr("CMYK を RGB に変換")

    def icon(self) -> QIcon:
        return QIcon(os.path.join(HERE, "resources", "cmyk_to_rgb.svg"))

    def shortHelpString(self) -> str:  # noqa: N802 (QGIS's name)
        return tr(
            "CMYK（シアン・マゼンタ・イエロー・ブラック）の GeoTIFF を、3 バンドの RGB の GeoTIFF に変換。"
            "座標系・位置（ジオリファレンス・GCP・RPC）・ノーデータ・透明な箇所は引き継ぎ。\n\n"
            "色は R = (1−C)(1−K)、G = (1−M)(1−K)、B = (1−Y)(1−K) の式で計算（ICC プロファイルは不使用のため、"
            "印刷ソフトの色とは少し異なる場合がある）。\n"
            "C・M・Y・K のバンドはファイルの色情報（PHOTOMETRIC=CMYK）から判定。色情報がなければバンド 1〜4 を C・M・Y・K とみなす"
            "（詳細設定で 4 つとも選択した場合は、その順番）。\n"
            "インク 100 % の値は型から判定（8 ビットは 255、16 ビットは 65535）。出力の型は元の型、または 8 ビット。\n"
            "複数の画像をまとめて変換する場合は、右クリックの「バッチプロセスとして実行」。"
        )

    def initAlgorithm(self, config=None) -> None:  # noqa: N802 (QGIS's name)
        self.addParameter(QgsProcessingParameterRasterLayer(self.INPUT, tr("CMYK の画像")))
        advanced = [
            QgsProcessingParameterBand(self.C_BAND, tr("C（シアン）のバンド"), None, self.INPUT, True),
            QgsProcessingParameterBand(self.M_BAND, tr("M（マゼンタ）のバンド"), None, self.INPUT, True),
            QgsProcessingParameterBand(self.Y_BAND, tr("Y（イエロー）のバンド"), None, self.INPUT, True),
            QgsProcessingParameterBand(self.K_BAND, tr("K（ブラック）のバンド"), None, self.INPUT, True),
            QgsProcessingParameterNumber(self.FULL, tr("インク 100 % の値（空欄で型から判定）"), QgsProcessingParameterNumber.Type.Double,
                                         None, True, 0),
            QgsProcessingParameterEnum(self.DATA_TYPE, tr("出力の型"), [tr(x) for x in TYPE_LABELS], defaultValue=0),
        ]
        for p in advanced:
            p.setFlags(p.flags() | QgsProcessingParameterDefinition.Flag.FlagAdvanced)
            self.addParameter(p)
        self.addParameter(QgsProcessingParameterRasterDestination(self.OUTPUT, tr("RGB の画像")))

    def prepareAlgorithm(self, parameters, context, feedback) -> bool:  # noqa: N802 (QGIS's name)
        layer = self.parameterAsRasterLayer(parameters, self.INPUT, context)
        if layer is None:
            raise QgsProcessingException(tr("CMYK の画像を選択"))
        if not file_of(layer):
            raise QgsProcessingException(tr("ファイルの画像（GDAL で開いたラスター）のみ対応"))
        self._file = file_of(layer)
        self._name = f"{layer.name()}_rgb"
        return True

    def _bands(self, parameters, context):
        """The four bands chosen, None when none is; refused when only some are."""
        keys = (self.C_BAND, self.M_BAND, self.Y_BAND, self.K_BAND)
        chosen = [parameters.get(k) not in (None, "", 0) for k in keys]
        if not any(chosen):
            return None
        if not all(chosen):
            raise QgsProcessingException(tr("C・M・Y・K のバンドは 4 つとも選択（すべて空欄でファイルの色情報から判定）"))
        return tuple(self.parameterAsInt(parameters, k, context) for k in keys)

    def processAlgorithm(self, parameters, context, feedback) -> dict:  # noqa: N802 (QGIS's name)
        out = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        full = parameters.get(self.FULL)
        full = self.parameterAsDouble(parameters, self.FULL, context) if full not in (None, "") else None
        data_type = TYPE_KEYS[self.parameterAsEnum(parameters, self.DATA_TYPE, context)]
        try:
            self.result = r = cmyk_to_rgb(
                self._file, out, bands=self._bands(parameters, context), full=full, data_type=data_type,
                progress=lambda p, text: (feedback.setProgress(p), feedback.setProgressText(tr(text))),
                cancelled=feedback.isCanceled,
            )
        except CmykError as e:
            raise QgsProcessingException(tr(str(e)))
        letters = "・".join(f"{x} = {b}" for x, b in zip("CMYK", r.bands))
        feedback.pushInfo(tr("{how}変換（バンド {bands}、インク 100 % = {full}）").format(how=tr(FOUND[r.found]), bands=letters,
                                                                                   full=f"{r.full:g}"))
        if r.found == "guessed":
            feedback.reportError(tr("CMYK の色情報のない画像。色が正しくない場合は、詳細設定で C・M・Y・K のバンドを選択して再変換"), False)
        feedback.pushInfo(tr("{w} × {h} px、RGB 3 バンド（{t}）").format(w=f"{r.width:,}", h=f"{r.height:,}", t=r.data_type))
        self._show = (self._name, None if r.data_type == "Byte" else r.out_full)
        return {self.OUTPUT: out}

    def postProcessAlgorithm(self, context, feedback) -> dict:  # noqa: N802 (QGIS's name)
        for layer_id in context.layersToLoadOnCompletion():
            details = context.layerToLoadOnCompletionDetails(layer_id)
            if details.outputName == self.OUTPUT:
                post = ShowRgb(*self._show)
                _waiting.add(post)
                details.setPostProcessor(post)
        return {}


def default_inputs(layers: list, active=None) -> dict:
    """The dialog's first choice: the active image when it is a file, else the first file image with four bands or more."""
    files = [l for l in layers if isinstance(l, QgsRasterLayer) and file_of(l)]
    if active in files:
        return {CmykToRgbAlgorithm.INPUT: active.id()}
    four = [l for l in files if l.bandCount() >= 4]
    return {CmykToRgbAlgorithm.INPUT: four[0].id()} if four else {}
