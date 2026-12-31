"""
「SAR シミュレーション」 (tsudo 2026-12-07; cards 「この設計で作る」, 「上限なし（注意だけ
出す）」, 「PC が読んで送る（今の案）」, 「海と陸をどう分けますか」): the area (the map's
view or a box drawn), the satellite's direction (an image's, an imaging plan's
candidate's, or typed), 分解能・反射の回数・細かさ・スペックル, the water layer, the
materials (詳細条件, kept as last set), and where it is computed (this PC, or
the server's web tool of `sarSimService`). 「計算」 runs it in a task
(qgis_io/sar_sim_io.py) and the result comes as a group of layers.

Opened also from an image's right-click (「この画像の向きで SAR シミュレーション」:
`use_layer`), an imaging plan candidate's (「この撮像で SAR シミュレーション」:
`use_opportunity`) and a building's (「この建物のまわりを SAR シミュレーション」:
`use_place`). Past ss.WARN_PIXELS pixels the estimate is shown and asked first.
"""
from __future__ import annotations

import math
import threading
from typing import Callable, Optional

from qgis.core import QgsRectangle
from qgis.gui import QgsMapToolExtent, QgsRubberBand
from qgis.PyQt.QtCore import QCoreApplication, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QPushButton, QRadioButton,
    QSpinBox, QWidget,
)

from ..core import sar_sim as ss
from ..core.geo_fix import compass
from ..qgis_io import map_tools
from ..qgis_io import sar_sim_io as io
from ..qgis_io.context import PluginContext
from ..qgis_io.geometry import from_wgs84, to_wgs84
from ..qgis_io.tasks import Cancelled, run_task
from .docks import PluginDock, ask_no
from .fold import Fold
from .last_inputs import InputMemory

try:  # Qt5 / Qt6
    from qgis.core import QgsWkbTypes
    POLYGON = QgsWkbTypes.GeometryType.PolygonGeometry
except AttributeError:  # pragma: no cover
    from qgis.core import Qgis
    POLYGON = Qgis.GeometryType.Polygon

#: The side of the box around a building (m).
AROUND = 400.0
_FIELDS = (("diffuse", "拡散", 3, 0.01), ("mirror", "鏡面", 2, 0.05), ("spread", "広がり", 1, 1.0))


def _tr(text: str) -> str:
    return QCoreApplication.translate("SarSimDock", text)


class SarSimDock(PluginDock):
    """The dock 「SAR シミュレーション」."""

    def __init__(self, iface, context: PluginContext, open_settings: Callable[[], None], parent: Optional[QWidget] = None,
                 keeper: Callable[[], object] = lambda: None):
        super().__init__("SatObsSarSim", _tr("SAR シミュレーション"), context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        #: クイック幾何補正's corrections (the direction typed for an image).
        self.keeper = keeper
        #: The box drawn (west, south, east, north; WGS 84), and where the direction came from.
        self.drawn: Optional[tuple] = None
        self.look_from = _tr("手入力")
        self.task = None
        self.last_folder = ""
        self._said = ""
        self._said_lock = threading.Lock()
        self._setting = False

        intro = QLabel(_tr("建物と地形から、指定した向きの衛星が撮像する SAR 画像を計算し、反射の要素ごとのレイヤーで地図に表示"))
        intro.setWordWrap(True)
        self.body.addWidget(intro)

        form = QFormLayout()
        # 範囲
        self.in_view = QRadioButton(_tr("地図の範囲"))
        self.in_box = QRadioButton(_tr("描いた四角"))
        self.in_view.setChecked(True)
        area = QButtonGroup(self)
        area.addButton(self.in_view)
        area.addButton(self.in_box)
        self.draw_button = QPushButton(_tr("四角を描く"))
        self.draw_button.setCheckable(True)
        self.draw_button.setToolTip(_tr("地図をドラッグして計算範囲を描く"))
        self.draw_button.toggled.connect(self._draw_toggled)
        row = QHBoxLayout()
        for w in (self.in_view, self.in_box, self.draw_button):
            row.addWidget(w)
        row.addStretch(1)
        form.addRow(_tr("範囲"), row)
        self.area_label = QLabel()
        self.area_label.setWordWrap(True)
        form.addRow("", self.area_label)
        # 衛星の向き
        self.incidence = QDoubleSpinBox()
        self.incidence.setRange(5, 80)
        self.incidence.setDecimals(1)
        self.incidence.setSuffix("°")
        self.incidence.setValue(35)
        self.incidence.setToolTip(_tr("入射角（鉛直から）"))
        self.toward = QDoubleSpinBox()
        self.toward.setRange(0, 359.9)
        self.toward.setDecimals(1)
        self.toward.setWrapping(True)
        self.toward.setSuffix("°")
        self.toward.setValue(90)
        self.toward.setToolTip(_tr("地面から見た衛星の方位（北から時計回り）"))
        self.from_image = QPushButton(_tr("選択した画像から"))
        self.from_image.setToolTip(_tr("レイヤーパネルで選択した SAR 画像の入射角と衛星の方位を、クイック幾何補正と同じ方法で読み取って入力"))
        self.from_image.clicked.connect(lambda: self.use_layer(self.iface.activeLayer()))
        angles = QHBoxLayout()
        angles.addWidget(QLabel(_tr("入射角")))
        angles.addWidget(self.incidence)
        angles.addWidget(QLabel(_tr("衛星の方位")))
        angles.addWidget(self.toward)
        angles.addStretch(1)
        form.addRow(_tr("衛星の向き"), angles)
        self.look_label = QLabel()
        self.look_label.setWordWrap(True)
        look_row = QHBoxLayout()
        look_row.addWidget(self.from_image)
        look_row.addWidget(self.look_label, 1)
        form.addRow("", look_row)
        for w in (self.incidence, self.toward):
            w.valueChanged.connect(self._typed)
        # 条件
        self.resolution = QDoubleSpinBox()
        self.resolution.setRange(0.3, 20)
        self.resolution.setDecimals(1)
        self.resolution.setSingleStep(0.5)
        self.resolution.setSuffix(" m")
        self.resolution.setValue(1.0)
        self.bounces = QSpinBox()
        self.bounces.setRange(1, 5)
        self.bounces.setValue(3)
        self.bounces.setToolTip(_tr("光線を追う反射の回数（2 回目が二回反射、3 回目からが多重反射）"))
        self.quality = QComboBox()
        self.quality.addItems(list(ss.QUALITIES))
        self.quality.setCurrentText("標準")
        self.quality.setToolTip(_tr("1 画素あたりの光線: 粗い 4 本・標準 9 本・細かい 16 本（時間もほぼその比）"))
        cond = QHBoxLayout()
        cond.addWidget(self.resolution)
        cond.addWidget(QLabel(_tr("反射")))
        cond.addWidget(self.bounces)
        cond.addWidget(QLabel(_tr("回")))
        cond.addWidget(self.quality)
        cond.addStretch(1)
        form.addRow(_tr("分解能"), cond)
        self.speckle = QCheckBox(_tr("スペックルを付ける（2 ルックの乱数）"))
        form.addRow("", self.speckle)
        self.body.addLayout(form)

        # 詳細条件: the materials.
        self.details = Fold(_tr("詳細条件（材質）"), "sar_sim_materials")
        grid = QGridLayout(self.details.body)
        grid.setContentsMargins(0, 0, 0, 0)
        for c, (_key, label, _d, _s) in enumerate(_FIELDS, 1):
            grid.addWidget(QLabel(_tr(label)), 0, c)
        self.material_boxes: dict = {}
        defaults = ss.default_materials()
        for r, name in enumerate(ss.MATERIAL_NAMES, 1):
            grid.addWidget(QLabel(_tr(name)), r, 0)
            for c, (key, _label, decimals, step) in enumerate(_FIELDS, 1):
                box = QDoubleSpinBox()
                low, high = ss.MATERIAL_LIMITS[key]
                box.setRange(low, high)
                box.setDecimals(decimals)
                box.setSingleStep(step)
                if key == "spread":
                    box.setSuffix("°")
                box.setValue(getattr(defaults[name], key))
                grid.addWidget(box, r, c)
                self.material_boxes[(name, key)] = box
        reset = QPushButton(_tr("既定に戻す"))
        reset.clicked.connect(self.reset_materials)
        grid.addWidget(reset, len(ss.MATERIAL_NAMES) + 1, 0, 1, 2)
        tip = QLabel(_tr("拡散: 四方へ散乱する強さ。鏡面: 鏡のように反射する割合。広がり: 鏡面反射の広がり"))
        tip.setWordWrap(True)
        grid.addWidget(tip, len(ss.MATERIAL_NAMES) + 2, 0, 1, 4)
        self.body.addWidget(self.details)

        # 計算する場所
        self.on_pc = QRadioButton(_tr("この PC"))
        self.on_server = QRadioButton(_tr("サーバー"))
        self.on_pc.setChecked(True)
        where = QButtonGroup(self)
        where.addButton(self.on_pc)
        where.addButton(self.on_server)
        place = QHBoxLayout()
        place.addWidget(QLabel(_tr("計算する場所")))
        place.addWidget(self.on_pc)
        place.addWidget(self.on_server)
        place.addStretch(1)
        self.body.addLayout(place)
        self.estimate_label = QLabel()
        self.estimate_label.setWordWrap(True)
        self.body.addWidget(self.estimate_label)

        buttons = QHBoxLayout()
        self.run_button = QPushButton(_tr("計算"))
        self.run_button.clicked.connect(self.run)
        self.stop_button = QPushButton(_tr("中止"))
        self.stop_button.clicked.connect(self.stop)
        self.folder_button = QPushButton(_tr("結果のフォルダを開く"))
        self.folder_button.setToolTip(_tr("計算の結果（GeoTIFF と条件）を保存したフォルダ"))
        self.folder_button.clicked.connect(self.open_folder)
        for b in (self.run_button, self.stop_button, self.folder_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.body.addLayout(buttons)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        self.body.addStretch(1)

        widgets = {"resolution": self.resolution, "bounces": self.bounces, "quality": self.quality, "speckle": self.speckle,
                   "server": self.on_server}
        widgets.update({f"{name}.{key}": box for (name, key), box in self.material_boxes.items()})
        self.memory = InputMemory("sar_sim", widgets)
        self.memory.restore()
        self.memory.watch()

        self.extent_tool = QgsMapToolExtent(self.canvas)
        self.extent_tool.extentChanged.connect(self._extent_drawn)
        self.band: Optional[QgsRubberBand] = None
        self.ticker = QTimer(self)
        self.ticker.setInterval(300)
        self.ticker.timeout.connect(self._show_said)
        for signal in (self.resolution.valueChanged, self.bounces.valueChanged, self.quality.currentIndexChanged,
                       self.in_view.toggled, self.on_server.toggled):
            signal.connect(lambda *_: self.update_estimate())
        self.canvas.extentsChanged.connect(self.update_estimate)
        context.configChanged.connect(self._config_changed)
        self._config_changed()
        self._show_look()
        self._update_buttons()

    # ---- the inputs ------------------------------------------------------------------------------

    def _config_changed(self) -> None:
        service = getattr(self.context.config, "sar_sim_service", None)
        self.on_server.setEnabled(service is not None)
        self.on_server.setToolTip(_tr("サーバーの Web ツールで区画を同時に計算（同時に {n} 区画）").format(n=service.jobs) if service
                                  else _tr("設定ファイルに sarSimService（SAR シミュレーションの Web ツール）がないため使用不可"))
        if service is None and self.on_server.isChecked():
            self.on_pc.setChecked(True)
        self.update_estimate()

    def look(self) -> ss.Look:
        return ss.Look(float(self.incidence.value()), float(self.toward.value()) % 360)

    def options(self) -> ss.Options:
        materials = {name: ss.Material(*(float(self.material_boxes[(name, key)].value()) for key, *_ in _FIELDS))
                     for name in ss.MATERIAL_NAMES}
        return ss.Options(float(self.resolution.value()), int(self.bounces.value()), self.quality.currentText(), self.speckle.isChecked(),
                          materials)

    def reset_materials(self) -> None:
        for name, m in ss.default_materials().items():
            for key, *_ in _FIELDS:
                self.material_boxes[(name, key)].setValue(getattr(m, key))

    def _typed(self) -> None:
        if not self._setting:
            self.look_from = _tr("手入力")
        self._show_look()
        self.update_estimate()

    def set_look(self, incidence: float, toward: float, origin: str) -> None:
        self._setting = True
        try:
            self.incidence.setValue(max(5.0, min(80.0, float(incidence))))
            self.toward.setValue(float(toward) % 360)
        finally:
            self._setting = False
        self.look_from = origin
        self._show_look()
        self.update_estimate()

    def _show_look(self) -> None:
        look = self.look()
        self.look_label.setText(_tr("衛星は{d}（{a:.0f}°）・{o}").format(d=compass(look.toward), a=look.toward, o=self.look_from))

    def use_layer(self, layer) -> None:
        """The direction of an image (its right-click, 「選択した画像から」), read as クイック幾何補正 reads it (a task: the file may be far)."""
        from qgis.core import QgsRasterLayer

        self._show_dock()
        if not isinstance(layer, QgsRasterLayer):
            self.say(_tr("レイヤーパネルで SAR 画像を選択してから押す"))
            return
        name = layer.name()
        keeper = self.keeper()

        def done(look) -> None:
            if look is None:
                self.say(_tr("「{n}」から入射角と衛星の方位は読み込み不可（手入力が必要）").format(n=name))
                return
            self.set_look(look.incidence, look.toward, _tr("画像「{n}」").format(n=name))
            self.say(_tr("「{n}」の向きを入力").format(n=name))

        run_task(_tr("SAR 画像の向きの読み込み"), lambda _task: io.look_of_layer(layer, keeper), done,
                 lambda m: self.say(m), hidden=True)

    def use_opportunity(self, op, name: str = "", centre: Optional[tuple] = None) -> None:
        """
        An imaging plan candidate's look (its incidence and the direction to
        the satellite, squint included) and, with its target's middle (lon,
        lat), a box of AROUND m about it.
        """
        self._show_dock()
        self.set_look(op.incidence, op.azimuth, _tr("撮像計画「{n}」").format(n=name) if name else _tr("撮像計画の候補"))
        if centre is not None:
            self._set_box(_around(*centre))
            self.say(_tr("撮像計画の候補の向きと、目標の周囲 {m:.0f} m 四方を入力").format(m=AROUND))
        else:
            self.say(_tr("撮像計画の候補の向きを入力。範囲を設定して「計算」"))

    def use_place(self, lon: float, lat: float, name: str = "") -> None:
        """A box of AROUND m about a place (a building's middle)."""
        self._show_dock()
        self._set_box(_around(lon, lat))
        self.say(_tr("「{n}」の周囲 {m:.0f} m 四方を範囲に設定").format(n=name or _tr("建物"), m=AROUND))

    def _show_dock(self) -> None:
        self.show()
        self.raise_()

    # ---- the area -----------------------------------------------------------------------------------

    def box(self) -> Optional[tuple]:
        """The area (west, south, east, north; WGS 84): the box drawn, else the map's view."""
        if self.in_box.isChecked() and self.drawn is not None:
            return self.drawn
        extent = self.canvas.extent()
        if extent.isEmpty():
            return None
        try:
            b = to_wgs84(self.canvas.mapSettings().destinationCrs()).transformBoundingBox(extent)
        except Exception:  # noqa: BLE001 (a view the CRS cannot turn)
            return None
        return (b.xMinimum(), b.yMinimum(), b.xMaximum(), b.yMaximum())

    def _draw_toggled(self, on: bool) -> None:
        if on:
            map_tools.take(self.canvas, self.extent_tool)
            self.say(_tr("地図をドラッグして範囲を描く"))
        else:
            map_tools.give_back(self.canvas, self.extent_tool)

    def _extent_drawn(self, extent: QgsRectangle) -> None:
        if extent.isEmpty():
            return
        try:
            b = to_wgs84(self.canvas.mapSettings().destinationCrs()).transformBoundingBox(extent)
        except Exception:  # noqa: BLE001
            return
        self.draw_button.setChecked(False)
        self._set_box((b.xMinimum(), b.yMinimum(), b.xMaximum(), b.yMaximum()))

    def _set_box(self, box: tuple) -> None:
        self.drawn = box
        self.in_box.setChecked(True)
        self._show_band()
        self.update_estimate()

    def _show_band(self) -> None:
        if self.band is None:
            self.band = QgsRubberBand(self.canvas, POLYGON)
            self.band.setColor(QColor(255, 140, 26, 230))
            self.band.setFillColor(QColor(255, 140, 26, 25))
            self.band.setWidth(2)
        self.band.reset(POLYGON)
        if self.drawn is None:
            return
        w, s, e, n = self.drawn
        rect = QgsRectangle(w, s, e, n)
        try:
            rect = from_wgs84(self.canvas.mapSettings().destinationCrs()).transformBoundingBox(rect)
        except Exception:  # noqa: BLE001
            return
        from qgis.core import QgsGeometry

        self.band.setToGeometry(QgsGeometry.fromRect(rect), None)

    def size_of(self, box: tuple) -> tuple:
        """The area's width and height (m)."""
        w, s, e, n = box
        lat = math.radians((s + n) / 2)
        return (e - w) * 111320.0 * math.cos(lat), (n - s) * 110574.0

    def update_estimate(self) -> None:
        box = self.box()
        if box is None:
            self.area_label.setText(_tr("地図の範囲が読み込み不可"))
            self.estimate_label.clear()
            return
        width, height = self.size_of(box)
        o = self.options()
        pixels = int(math.ceil(width / o.resolution)) * int(math.ceil(height / o.resolution))
        tiles = max(1, math.ceil(width / ss.TILE)) * max(1, math.ceil(height / ss.TILE))
        self.area_label.setText(_tr("{w:,.0f} m × {h:,.0f} m・{p}").format(w=width, h=height, p=_pixels(pixels)))
        seconds = ss.estimate_seconds(pixels, o, self.look(), tiles, ss.BOUNCE_REACH)
        service = getattr(self.context.config, "sar_sim_service", None)
        if self.on_server.isChecked() and service is not None:
            at_once = min(service.jobs, tiles)
            text = _tr("見込み: {t} 区画、サーバーで最長約 {s}（同時に {n} 区画。サーバーの速さで変わる）").format(
                t=tiles, s=_duration(seconds / at_once + tiles * 2), n=at_once)
        else:
            text = _tr("見込み: {t} 区画、この PC で最長約 {s}").format(t=tiles, s=_duration(seconds))
        self.estimate_label.setText(text)

    # ---- the run ------------------------------------------------------------------------------------

    def run(self) -> None:
        if self.task is not None:
            return
        if self.denied("SAR シミュレーション"):
            return
        box = self.box()
        if box is None:
            self.say(_tr("範囲が読み込み不可（地図を表示するか、四角を描く）"))
            return
        width, height = self.size_of(box)
        o = self.options()
        pixels = int(math.ceil(width / o.resolution)) * int(math.ceil(height / o.resolution))
        if pixels > ss.WARN_PIXELS:
            # (card 「上限なし（注意だけ出す）」: no limit, the time said first.)
            if not ask_no(self, _tr("SAR シミュレーション"),
                          _tr("{p}を計算。{e}。区画に分けて計算するためメモリーは不足しないが、時間がかかる。開始しますか？").format(
                              p=_pixels(pixels), e=self.estimate_label.text().replace(_tr("見込み: "), _tr("見込みは "))),
                          _tr("計算")):
                return
        request = io.Request(box, self.look(), o, self.on_server.isChecked() and self.on_server.isEnabled(), self.look_from)

        def work(task):
            try:
                return io.compute(self.context, request, task, self._say_later)
            except ss.Cancelled:
                raise Cancelled() from None  # 中止: no error (the simulation's own stop, the tasks' Cancelled)

        def done(outcome: io.Outcome) -> None:
            self.task = None
            self.ticker.stop()
            self.last_folder = outcome.folder
            io.add_layers(outcome)
            notes = "。".join(outcome.notes)
            self.say(_tr("計算完了（{s}）。{n}").format(s=_duration(outcome.seconds), n=notes))
            self._update_buttons()

        def failed(message: str) -> None:
            self.task = None
            self.ticker.stop()
            self.say(_tr("中止") if message == "取消" else _tr("計算に失敗: {m}").format(m=message))
            self._update_buttons()

        self.say(_tr("計算中…"))
        self.task = run_task(_tr("SAR シミュレーション"), work, done, failed)
        self.ticker.start()
        self._update_buttons()

    def stop(self) -> None:
        if self.task is not None:
            try:
                self.task.cancel()
            except RuntimeError:
                pass
            self.say(_tr("中止中…"))

    def open_folder(self) -> None:
        import os

        from ..qgis_io.file_manager import show_folder

        folder = self.last_folder or io.result_root()
        os.makedirs(folder, exist_ok=True)
        show_folder(folder)

    def _say_later(self, text: str) -> None:
        """From the task's thread: shown by the ticker."""
        with self._said_lock:
            self._said = text

    def _show_said(self) -> None:
        with self._said_lock:
            text, self._said = self._said, ""
        if text and self.task is not None:
            self.say(text)

    def say(self, text: str) -> None:
        self.status.setText(text)

    def _update_buttons(self) -> None:
        running = self.task is not None
        self.run_button.setEnabled(not running)
        self.stop_button.setEnabled(running)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if self.draw_button.isChecked():
            self.draw_button.setChecked(False)
        super().closeEvent(event)

    def unload(self) -> None:
        self.stop()
        map_tools.forget(self.canvas, self.extent_tool)
        try:
            self.canvas.extentsChanged.disconnect(self.update_estimate)
        except (TypeError, RuntimeError):
            pass
        if self.band is not None:
            try:
                self.band.reset(POLYGON)
                scene = self.band.scene()
                if scene is not None:
                    scene.removeItem(self.band)
            except RuntimeError:
                pass
            self.band = None


def _around(lon: float, lat: float) -> tuple:
    """A box of AROUND m about a place (west, south, east, north)."""
    dlat = AROUND / 2 / 110574.0
    dlon = AROUND / 2 / (111320.0 * math.cos(math.radians(lat)))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def _pixels(n: int) -> str:
    return f"{n / 10000:,.0f} 万画素" if n >= 10000 else f"{n:,} 画素"


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds / 5) * 5):.0f} 秒"
    if seconds < 5400:
        return f"{seconds / 60:.0f} 分"
    return f"{seconds / 3600:.1f} 時間"
