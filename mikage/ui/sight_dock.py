"""
The 「見通し」 dock (tsudo, 2026-11-29: 「独立したドックにして、そこから依頼ドックに
飛ばせるようにしたい」): a point behind an opening (a door, a window, the gap
under the eaves) and what stands in front of it, typed in or from an example;
the window of the sky it is seen through (天空図); the passes of the imaging
plan's satellites that come from it; and 「臨時依頼を作成」, which opens the
「撮像依頼」 form with the orbit direction, look side and incidence that bring
the same passes, and a note of why (core/plan/sight.py).
"""
from __future__ import annotations

import math
import time
from typing import Callable, Optional

from qgis.core import QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapToolEmitPoint, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtCore import QCoreApplication, QDate, QDateTime, QPointF, QSize, Qt, QTime, QTimer
from qgis.PyQt.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QSizePolicy, QSpinBox, QTableView, QWidget,
)

from ..core.plan.api import PlanOptions, PlanTarget, attach, leave_out, squint_text, squint_title, squinting
from ..core.plan.api import (
    SIGHT_TEMPLATES, SightBox, asks_of, compass, depth_text, pass_time, sight_pass, sight_search, swung, window_profile, window_text,
)
from ..core.request.api import system_names
from ..qgis_io import map_tools
from ..qgis_io.geometry import WGS84, from_wgs84, line_of, to_wgs84
from ..qgis_io.tasks import run_task
from .docks import PluginDock, ask_no
from .fold import Fold
from .last_inputs import InputMemory
from .list_views import column_menus
from .satellite_tree import SatelliteTree

#: The days a search covers at most, and at first.
MAX_DAYS = 30
DAYS = 14
#: Metres in a degree of latitude, and of longitude at the equator (for the opening drawn on the map).
M_LAT = 110574.0
M_LON = 111320.0
COLUMNS = ("日時", "衛星", "軌道・向き", "入射角", "視線の方位", "前後の傾き", "届く奥行き", "日差し")
#: The column of 前後の傾き (hidden when no satellite chosen looks forward or back).
SQUINT_COLUMN = COLUMNS.index("前後の傾き")


def _now_ms() -> float:
    return time.time() * 1000


class SkyChart(QWidget):
    """
    天空図: the sky seen from the point, north up, the zenith in the middle
    and the horizon round the edge. The window shaded; the passes as dots (in
    the window orange, outside grey, those chosen ringed).
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list = []
        #: [(azimuth, elevation, inside, chosen)].
        self.dots: list = []
        self.setMinimumSize(200, 200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(QCoreApplication.translate("SightDock", "天空図: 点から見た空（上が北、中心が真上、外周が地平線）。"
                                                   "青は点が見える方向（窓）、橙は窓に入る撮像機会、灰は窓の外の撮像機会"))

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt's name)
        return QSize(240, 240)

    def set_window(self, rows: list) -> None:
        self.rows = rows
        self.update()

    def set_dots(self, dots: list) -> None:
        self.dots = dots
        self.update()

    def _xy(self, cx: float, cy: float, radius: float, azimuth: float, elevation: float) -> QPointF:
        r = radius * (90 - max(0.0, min(90.0, elevation))) / 90
        a = azimuth * math.pi / 180
        return QPointF(cx + r * math.sin(a), cy - r * math.cos(a))

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt's name)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height())
        cx, cy = self.width() / 2, self.height() / 2
        radius = side / 2 - 18
        p.fillRect(self.rect(), QColor("#ffffff"))
        grid = QPen(QColor("#b8c0cc"))
        p.setPen(grid)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for elevation in (0, 30, 60):
            r = radius * (90 - elevation) / 90
            p.drawEllipse(QPointF(cx, cy), r, r)
        for azimuth in (0, 90, 180, 270):
            p.drawLine(self._xy(cx, cy, radius, azimuth, 90), self._xy(cx, cy, radius, azimuth, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(37, 99, 235, 90)))
        for azimuth, low, high in self.rows:
            p.drawPolygon(QPolygonF([self._xy(cx, cy, radius, azimuth - 0.5, high), self._xy(cx, cy, radius, azimuth + 0.5, high),
                                     self._xy(cx, cy, radius, azimuth + 0.5, low), self._xy(cx, cy, radius, azimuth - 0.5, low)]))
        p.setPen(QPen(QColor("#3e4c59")))
        for text, azimuth in (("北", 0), ("東", 90), ("南", 180), ("西", 270)):
            at = self._xy(cx, cy, radius + 10, azimuth, 0)
            p.drawText(int(at.x() - 7), int(at.y() + 5), text)
        for azimuth, elevation, inside, chosen in sorted(self.dots, key=lambda d: (d[2], d[3])):
            at = self._xy(cx, cy, radius, azimuth, elevation)
            p.setBrush(QBrush(QColor("#ea580c" if inside else "#9aa5b1")))
            p.setPen(QPen(QColor("#111111"), 2) if chosen else QPen(QColor("#ffffff"), 1))
            r = 6 if chosen else (4 if inside else 3)
            p.drawEllipse(at, r, r)
        p.end()


class SightOverlay:
    """The point and its opening on the map while the dock is open (nothing in the project)."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.items: list = []

    def clear(self) -> None:
        for item in self.items:
            self.canvas.scene().removeItem(item)
        self.items = []

    def draw(self, lon: float, lat: float, box: SightBox) -> None:
        self.clear()
        to_map = from_wgs84(self.canvas.mapSettings().destinationCrs())
        marker = QgsVertexMarker(self.canvas)
        marker.setCenter(to_map.transform(QgsPointXY(lon, lat)))
        marker.setColor(QColor("#ffffff"))
        marker.setFillColor(QColor("#dc2626"))
        marker.setIconType(QgsVertexMarker.IconType.ICON_CIRCLE)
        marker.setIconSize(10)
        marker.setPenWidth(2)
        marker.setZValue(1500)
        self.items.append(marker)
        k = max(0.01, math.cos(lat * math.pi / 180))

        def at(east: float, north: float) -> list:
            return [lon + east / (M_LON * k), lat + north / M_LAT]

        f = box.facing * math.pi / 180
        out = (math.sin(f), math.cos(f))
        across = (math.cos(f), -math.sin(f))
        d, w = max(0.0, box.depth), box.width / 2
        mid = (out[0] * d, out[1] * d)
        opening = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.LineGeometry)
        opening.setStrokeColor(QColor("#2563eb"))
        opening.setWidth(3)
        opening.setZValue(1400)
        opening.addGeometry(line_of([at(mid[0] - across[0] * w, mid[1] - across[1] * w), at(mid[0] + across[0] * w, mid[1] + across[1] * w)]), WGS84)
        self.items.append(opening)
        if box.blocked:
            g = d + max(0.0, box.block_distance)
            wall = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.LineGeometry)
            wall.setStrokeColor(QColor("#52606d"))
            wall.setWidth(2)
            wall.setZValue(1400)
            far = (out[0] * g, out[1] * g)
            span = max(w, box.block_distance) * 1.5
            wall.addGeometry(line_of([at(far[0] - across[0] * span, far[1] - across[1] * span),
                                      at(far[0] + across[0] * span, far[1] + across[1] * span)]), WGS84)
            self.items.append(wall)


class SightDock(PluginDock):
    """見通し."""

    def __init__(self, iface, context, open_settings, imaging_plan, parent=None):
        super().__init__("SatObsSight", QCoreApplication.translate("SightDock", "見通し"), context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        #: The imaging plan dock, whose satellites (its catalog, or the samples) are used here too.
        self.imaging_plan = imaging_plan
        self.overlay = SightOverlay(self.canvas)
        self.task = None
        #: The last search: {"box", "lon_lat", "label", "sats", "passes" (SightPass, every pass), "start", "end"}.
        self.result: Optional[dict] = None
        #: The requests still to open, after the form open now is closed (request): (SightAsk, passes).
        self._pending: list = []
        #: The passes listed (in the window), in the list's order.
        self.shown: list = []
        #: 「臨時依頼を作成」: (ops, sats, targets, fill) → the request form (set by the plan feature).
        self.make_requests: Optional[Callable[[list, list, list, dict], object]] = None
        self._build()
        self.visibilityChanged.connect(self._visibility)
        context.configChanged.connect(self._config_changed)
        #: The inputs last used are offered first (入力の初期値の記憶).
        self.memory = InputMemory("sight", {
            "name": self.name, "lon": self.lon, "lat": self.lat, "facing": self.facing, "width": self.wide, "bottom": self.low,
            "top": self.high, "depth": self.deep, "height": self.point_height, "blocked": self.blocked, "block_distance": self.block_distance,
            "block_height": self.block_height, "days": self.days, "sun_inside": self.sun_inside,
        })
        self.memory.restore()
        self.memory.watch()
        self.box_changed()

    # --- The form ---------------------------------------------------------------------------

    def _build(self) -> None:
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText(self.tr("例: 倉庫の軒下"))
        form.addRow(self.tr("名前"), self.name)
        self.lon = self._number(-180, 180, 6, "")
        self.lat = self._number(-90, 90, 6, "")
        self.lon.setValue(139.7671)
        self.lat.setValue(35.6812)
        self.pick = QPushButton(self.tr("地図で選ぶ"))
        self.pick.setCheckable(True)
        self.pick.setToolTip(self.tr("地図をクリックして見たい点を選ぶ"))
        self.pick.toggled.connect(self._pick_toggled)
        place = QHBoxLayout()
        place.addWidget(QLabel(self.tr("経度")))
        place.addWidget(self.lon, 1)
        place.addWidget(QLabel(self.tr("緯度")))
        place.addWidget(self.lat, 1)
        place.addWidget(self.pick)
        form.addRow(self.tr("見たい点"), place)
        self.template = QComboBox()
        self.template.addItem(self.tr("（選ぶと下の値を入れる）"), None)
        for i, (label, _box, hint) in enumerate(SIGHT_TEMPLATES):
            self.template.addItem(self.tr(label), i)
            self.template.setItemData(i + 1, self.tr(hint), Qt.ItemDataRole.ToolTipRole)
        self.template.activated.connect(self._use_template)
        form.addRow(self.tr("ひな形"), self.template)
        self.body.addLayout(form)

        # Always shown: what the window is made of (a Fold opened before the dock is first shown would not draw).
        opening = QGroupBox(self.tr("口と遮蔽物"))
        box_form = QFormLayout(opening)
        self.facing = QSpinBox()
        self.facing.setRange(0, 359)
        self.facing.setWrapping(True)
        self.facing.setSuffix("°")
        self.facing.setToolTip(self.tr("口が外へ向いている方位（北 0°、東 90°、南 180°、西 270°）"))
        self.facing_text = QLabel()
        facing_row = QHBoxLayout()
        facing_row.addWidget(self.facing, 1)
        facing_row.addWidget(self.facing_text)
        box_form.addRow(self.tr("口の向き"), facing_row)
        self.wide = self._number(0.1, 1000, 1, " m")
        self.low = self._number(-100, 1000, 1, " m")
        self.high = self._number(0, 1000, 1, " m")
        size_row = QHBoxLayout()
        size_row.addWidget(self.wide, 1)
        size_row.addWidget(QLabel(self.tr("高さ")))
        size_row.addWidget(self.low, 1)
        size_row.addWidget(QLabel("〜"))
        size_row.addWidget(self.high, 1)
        box_form.addRow(self.tr("口の幅"), size_row)
        self.deep = self._number(0, 1000, 1, " m")
        self.deep.setToolTip(self.tr("口から点までの奥行き（口の面から建物の中へ。0 は口の面の上）"))
        self.point_height = self._number(-100, 1000, 1, " m")
        self.point_height.setToolTip(self.tr("点の高さ（地面から。口の下端・上端と同じ基準）"))
        point_row = QHBoxLayout()
        point_row.addWidget(self.deep, 1)
        point_row.addWidget(QLabel(self.tr("点の高さ")))
        point_row.addWidget(self.point_height, 1)
        box_form.addRow(self.tr("口から奥へ"), point_row)
        self.blocked = QCheckBox(self.tr("口の前に遮蔽物（隣の建物・塀）"))
        self.blocked.setToolTip(self.tr("口と平行に、横に長く続く壁として扱う（実際より見える方向が狭くなる側）"))
        box_form.addRow(self.blocked)
        self.block_distance = self._number(0, 10000, 1, " m")
        self.block_height = self._number(0, 1000, 1, " m")
        block_row = QHBoxLayout()
        block_row.addWidget(self.block_distance, 1)
        block_row.addWidget(QLabel(self.tr("高さ")))
        block_row.addWidget(self.block_height, 1)
        self.block_label = QLabel(self.tr("口からの距離"))
        box_form.addRow(self.block_label, block_row)
        self._put(SIGHT_TEMPLATES[0][1])
        self.body.addWidget(opening)
        for w in (self.facing, self.wide, self.low, self.high, self.deep, self.point_height, self.block_distance, self.block_height):
            w.valueChanged.connect(self.box_changed)
        self.blocked.toggled.connect(self.box_changed)
        self.lon.valueChanged.connect(self._draw_map)
        self.lat.valueChanged.connect(self._draw_map)

        self.chart = SkyChart()
        self.body.addWidget(self.chart)
        self.window_label = QLabel()
        self.window_label.setWordWrap(True)
        self.body.addWidget(self.window_label)

        search = QFormLayout()
        self.start = QDateEdit(QDate.currentDate())
        self.start.setCalendarPopup(True)
        self.start.setDisplayFormat("yyyy-MM-dd")
        self.days = QSpinBox()
        self.days.setRange(1, MAX_DAYS)
        self.days.setValue(DAYS)
        self.days.setSuffix(self.tr(" 日間"))
        period = QHBoxLayout()
        period.addWidget(self.start, 1)
        period.addWidget(self.days)
        search.addRow(self.tr("期間"), period)
        self.sun_inside = QCheckBox(self.tr("光学は中まで日が差すときだけ"))
        self.sun_inside.setToolTip(self.tr("光学衛星の撮像機会のうち、太陽も窓の中にあるもの（点まで日が差す）だけを出す"))
        self.sun_inside.toggled.connect(lambda _on: self._list())
        search.addRow(self.sun_inside)
        self.body.addLayout(search)
        self.sats = Fold(self.tr("衛星"), "sight_satellites")
        sats_layout = QHBoxLayout(self.sats.body)
        sats_layout.setContentsMargins(0, 0, 0, 0)
        self.tree = SatelliteTree(remember_as="sight")
        self.tree.changed.connect(self._sats_changed)
        sats_layout.addWidget(self.tree)
        self.body.addWidget(self.sats)

        actions = QHBoxLayout()
        self.run_button = QPushButton(self.tr("計算"))
        self.run_button.setToolTip(self.tr("期間中の撮像機会のうち、視線が窓に入るものを探す"))
        self.run_button.clicked.connect(self.run)
        actions.addStretch(1)
        actions.addWidget(self.run_button)
        self.body.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)

        self.model = QStandardItemModel(0, len(COLUMNS))
        self.model.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(160)
        self.table.selectionModel().selectionChanged.connect(self._chosen_changed)
        self.body.addWidget(self.table, 1)
        self.table_columns = column_menus("sight-passes", self.table, self)
        buttons = QHBoxLayout()
        self.request_button = QPushButton(self.tr("臨時依頼を作成"))
        self.request_button.setToolTip(self.tr("選んだ撮像機会（選んでいなければ一覧のすべて）で撮像依頼のフォームを開く。"
                                               "軌道方向・観測方向・入射角を、同じ角度で来るパスが選ばれるように入れる"))
        self.request_button.clicked.connect(self.request)
        buttons.addStretch(1)
        buttons.addWidget(self.request_button)
        self.body.addLayout(buttons)

        self.map_tool = QgsMapToolEmitPoint(self.canvas)
        self.map_tool.canvasClicked.connect(self._map_clicked)
        self.map_tool.deactivated.connect(lambda: self.pick.setChecked(False))
        self._update_buttons()

    @staticmethod
    def _number(low: float, high: float, decimals: int, suffix: str) -> QDoubleSpinBox:
        box = QDoubleSpinBox()
        box.setRange(low, high)
        box.setDecimals(decimals)
        box.setSuffix(suffix)
        return box

    def _put(self, box: SightBox) -> None:
        """Puts a box's values in the form (one redraw)."""
        widgets = (self.facing, self.wide, self.low, self.high, self.deep, self.point_height, self.block_distance, self.block_height, self.blocked)
        for w in widgets:
            w.blockSignals(True)
        try:
            self.facing.setValue(int(round(box.facing)) % 360)
            self.wide.setValue(box.width)
            self.low.setValue(box.bottom)
            self.high.setValue(box.top)
            self.deep.setValue(box.depth)
            self.point_height.setValue(box.height)
            self.blocked.setChecked(box.blocked)
            if box.blocked:
                self.block_distance.setValue(box.block_distance)
                self.block_height.setValue(box.block_height)
        finally:
            for w in widgets:
                w.blockSignals(False)

    def _use_template(self, index: int) -> None:
        i = self.template.itemData(index)
        if i is None:
            return
        self._put(SIGHT_TEMPLATES[i][1])
        self.memory.save()
        self.template.setCurrentIndex(0)
        self.box_changed()

    def box(self) -> SightBox:
        """The opening, the point and what stands in front, as the form says."""
        blocked = self.blocked.isChecked()
        return SightBox(float(self.facing.value()), self.wide.value(), self.low.value(), self.high.value(), self.deep.value(),
                        self.point_height.value(), self.block_distance.value() if blocked else None,
                        self.block_height.value() if blocked else None)

    def set_box(self, box: SightBox) -> None:
        """Puts an opening, point and obstacle in the form (scripts and tests)."""
        self._put(box)
        self.memory.save()
        self.box_changed()

    def lon_lat(self) -> tuple:
        return (self.lon.value(), self.lat.value())

    def label(self) -> str:
        return self.name.text().strip() or self.tr("見通しの点")

    def box_changed(self, *_args) -> None:
        """The window drawn again for the form's values; passes found for other values are no longer listed."""
        for w in (self.block_label, self.block_distance, self.block_height):
            w.setEnabled(self.blocked.isChecked())
        box = self.box()
        self.facing_text.setText(self.tr("{c}向き").format(c=compass(box.facing)))
        self.chart.set_window(window_profile(box))
        text = window_text(box)
        if text == "なし":
            self.window_label.setText(self.tr("窓なし: この口からは点が見えない（口の高さ・点の高さ・遮蔽物を確認）"))
        else:
            self.window_label.setText(self.tr("窓: {w}").format(w=text))
        if self.result is not None and self.result["box"] != box:
            self.result = None
            self._list()
            self.status.setText(self.tr("口や点の値が変わった。「計算」で撮像機会を探し直す"))
        self._draw_map()

    def _draw_map(self, *_args) -> None:
        if self.isVisible():
            self.overlay.draw(self.lon.value(), self.lat.value(), self.box())
            self.canvas.refresh()

    # --- The point on the map -----------------------------------------------------------------

    def _pick_toggled(self, on: bool) -> None:
        if on:
            map_tools.take(self.canvas, self.map_tool)
        else:
            map_tools.give_back(self.canvas, self.map_tool)

    def _map_clicked(self, point: QgsPointXY, _button=None) -> None:
        p = to_wgs84(self.canvas.mapSettings().destinationCrs()).transform(point)
        self.set_point(p.x(), p.y())
        self.pick.setChecked(False)

    def set_point(self, lon: float, lat: float) -> None:
        """Makes a point (WGS84) the one to see."""
        self.lon.setValue(lon)
        self.lat.setValue(lat)
        if self.result is not None and self.result["lon_lat"] != self.lon_lat():
            self.result = None
            self._list()
        self.status.setText(self.tr("見たい点を {lat}, {lon} に設定。口と遮蔽物を入れて「計算」").format(lat=f"{lat:.5f}", lon=f"{lon:.5f}"))

    def sight_at(self, lon: float, lat: float) -> None:
        """Opens the dock with a point (WGS84) to see (the map's right-click menu)."""
        self.show()
        self.raise_()
        self.set_point(lon, lat)

    # --- The satellites ------------------------------------------------------------------------

    def _visibility(self, visible: bool) -> None:
        if visible:
            self.load()
            self._draw_map()
        else:
            self.cancel()
            if self.pick.isChecked():
                self.pick.setChecked(False)
            self.overlay.clear()
            self.canvas.refresh()

    def _config_changed(self) -> None:
        if self.isVisible():
            self.load()

    def load(self, then: Optional[Callable[[], None]] = None) -> None:
        """Lists the imaging plan's satellites (reading its catalog first when needed)."""
        def loaded() -> None:
            self.list_sats()
            if then:
                then()

        self.imaging_plan.load_catalog(loaded, lambda m: self.status.setText(self.tr("衛星カタログの取得に失敗: {m}").format(m=m)))

    def list_sats(self) -> None:
        """Lists the satellites; those chosen last time are chosen again (at first all)."""
        before = {l.key for l in self.tree.items()}
        self.tree.set(self.imaging_plan.catalog_sats)
        if self.tree.restore_kept({l.key for l in self.tree.items()} - before):
            self.tree.refresh()
        self._sats_changed()

    def _sats_changed(self) -> None:
        self.sats.set_summary(self.tr("{n} 機").format(n=len(self.tree.checked())))

    # --- Searching ---------------------------------------------------------------------------

    def cancel(self) -> None:
        if self.task is not None:
            task, self.task = self.task, None
            task.cancel()
            self.run_button.setEnabled(True)

    def run(self) -> None:
        """The passes of the chosen satellites over the point in the period, and which of them come through the window (a task)."""
        if self.task is not None:
            return
        if not self.tree.items():
            self.load(self.run)
            return
        sats = self.tree.checked()
        if not sats:
            self.sats.set_open(True)
            self.status.setText(self.tr("衛星が未選択（「衛星」で選択）"))
            return
        box = self.box()
        if window_text(box) == "なし":
            self.status.setText(self.tr("窓がないため計算しない（口の高さ・点の高さ・遮蔽物を確認）"))
            return
        lon_lat = self.lon_lat()
        start = QDateTime(self.start.date(), QTime(0, 0)).toMSecsSinceEpoch()
        end = start + self.days.value() * 86400000
        label = self.label()
        target = PlanTarget(label, lon_lat, [])
        options = PlanOptions(start=start, end=end, now=_now_ms())
        client = self.context.esri()
        systems = system_names(self.context.config.request_exports)
        self.status.setText(self.tr("{n} 機の撮像機会を計算中…").format(n=len(sats)))

        def work(task):
            def progress(done: float) -> None:
                task.check()
                task.progress(done * 100)

            outages, _problem = self.context.read_outages(client, task.isCanceled)
            planned = attach(sats, outages, systems)
            # Satellites that look forward or back (前後の傾き) are planned again with the window as the condition.
            ops, problems = sight_search(planned, target, options, box, progress, lambda result, of: leave_out(result, of, _now_ms()))
            passes = [sight_pass(box, op, planned[op.satellite], lon_lat) for op in ops]
            return planned, passes, problems

        def done(out):
            if self.task is not task:
                return
            self.task = None
            self.run_button.setEnabled(True)
            planned, passes, problems = out
            self.result = {"box": box, "lon_lat": lon_lat, "label": label, "sats": planned, "passes": passes,
                           "start": start, "end": end, "problems": problems}
            self._list()

        def failed(message: str):
            if self.task is not task:
                return
            self.task = None
            self.run_button.setEnabled(True)
            self.status.setText(self.tr("計算の取消") if message == "取消" else self.tr("計算に失敗: {m}").format(m=message))

        task = run_task(self.tr("見通しの計算"), work, done, failed)
        self.task = task
        self.run_button.setEnabled(False)

    def _list(self) -> None:
        """The passes in the window in the list and on the chart; how many there were in the status."""
        self.model.removeRows(0, self.model.rowCount())
        self.shown = []
        result = self.result
        if result is None:
            self._pending = []
            self.chart.set_dots([])
            self._update_buttons()
            return
        every = result["passes"]
        inside = [p for p in every if p.inside]
        sun_only = self.sun_inside.isChecked()
        shown = [p for p in inside if not (sun_only and p.sun is not None and p.sun != "中まで")]
        self.shown = shown
        for p in shown:
            op = p.op
            way = ("昇交" if op.ascending else "降交") + "・" + ("右" if op.side == "right" else "左")
            sat = f"{p.sat.name}（{p.sat.mode}）" if getattr(p.sat, "mode", "") else p.sat.name
            angle = f"{op.incidence:.1f}°" + (self.tr("（縁）") if p.edge else "")
            row = [pass_time(op.time), sat, way, angle, f"{op.azimuth:.0f}°", squint_text(op, p.sat), depth_text(p.depth), p.sun or "—"]
            items = [QStandardItem(v) for v in row]
            if p.edge:
                items[3].setToolTip(self.tr("窓の縁から 1° 以内。軌道の誤差で外れることがある"))
            items[SQUINT_COLUMN].setToolTip(squint_title(op, p.sat))
            self.model.appendRow(items)
        swings = squinting(result["sats"])
        self.table.setColumnHidden(SQUINT_COLUMN, not swings)
        self.table.resizeColumnsToContents()
        hidden = len(inside) - len(shown)
        when = f"{pass_time(result['start'])} 〜 {pass_time(result['end'])}"
        text = self.tr("撮像機会 {n} 回のうち、窓に入るのは {k} 回（{when}）").format(n=len(every), k=len(inside), when=when)
        turned = sum(1 for p in inside if swung(p.op))
        if turned:
            text += self.tr("。うち {m} 回は前後に振って窓に入れる").format(m=turned)
        if hidden:
            text += self.tr("。中まで日が差さない {h} 回は除外").format(h=hidden)
        if not inside and every and not swings:
            text += self.tr("。真横でしか撮らない衛星では、口の向きによっては窓に入らない（前後に振れる衛星なら入ることがある）")
        if result["problems"]:
            text += self.tr("。{p}").format(p="、".join(result["problems"]))
        self.status.setText(text)
        self._chosen_changed()
        self._update_buttons()

    def chosen(self) -> list:
        """The passes chosen in the list (all of them when none is)."""
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.shown[r] for r in rows if r < len(self.shown)] or list(self.shown)

    def _chosen_changed(self, *_args) -> None:
        if self.result is None:
            return
        rows = {i.row() for i in self.table.selectionModel().selectedRows()}
        chosen = {id(self.shown[r]) for r in rows if r < len(self.shown)}
        self.chart.set_dots([(p.op.azimuth, p.op.elevation, p.inside, id(p) in chosen) for p in self.result["passes"]])

    def _update_buttons(self) -> None:
        self.request_button.setEnabled(bool(self.shown) and self.make_requests is not None)

    # --- To a request ------------------------------------------------------------------------

    def request(self):
        """
        The 「撮像依頼」 form with a 臨時 request for the passes chosen (their
        conditions and a note). Passes across the track and passes looking
        forward or back are two requests (asked first): the second form opens
        when the first is closed.
        """
        if not self.shown or self.make_requests is None or self.denied("requests.edit"):
            return None
        picks = [p for p in self.chosen() if p.inside]
        result = self.result
        asks = asks_of(result["box"], result["label"], picks)
        if not asks:
            return None
        if len(asks) > 1 and not ask_no(self, self.tr("臨時依頼を作成"), self.tr(
                "真横の機会と前後に振る機会で 2 件に分けて作ります。前後に振る機会は真横の角度が窓の外のため、"
                "入射角の条件を入れると日次の撮像計画ファイルで外れてしまう。真横の依頼のフォームを閉じると、前後に振る依頼のフォームが開く"),
                yes=self.tr("2 件に分けて作成")):
            return None
        groups = [[p for p in picks if not swung(p.op)], [p for p in picks if swung(p.op)]]
        self._pending = list(zip(asks, [g for g in groups if g]))
        return self._open_next()

    def _open_next(self):
        """The form of the next request made from the passes chosen (request)."""
        if not self._pending or self.result is None:
            self._pending = []
            return None
        ask, picks = self._pending.pop(0)
        result = self.result
        target = PlanTarget(result["label"], result["lon_lat"], [])
        ops = [p.op for p in picks]
        for op in ops:
            op.target = 0
        if ask.swung:
            text = self.tr("前後に振る撮像機会 {n} 回で臨時依頼のフォームを開いた（軌道方向 {o}・観測方向 {s}・時刻 {a}〜{b}。"
                           "角度の条件は入れず、前後の傾きは備考に）").format(
                n=len(picks), o=ask.orbit_dir, s=ask.look_side, a=ask.time_from, b=ask.time_to)
        else:
            text = self.tr("撮像機会 {n} 回で臨時依頼のフォームを開いた（軌道方向 {o}・観測方向 {s}・入射角 {a}〜{b}°）").format(
                n=len(picks), o=ask.orbit_dir, s=ask.look_side, a=f"{ask.incidence_min:g}", b=f"{ask.incidence_max:g}")
        if self._pending:
            text += self.tr("。閉じると前後に振る機会の依頼のフォームを開く")
        self.status.setText("".join(ask.warnings) + ("。" if ask.warnings else "") + text)
        form = self.make_requests(ops, result["sats"], [target], ask.fill())
        if form is not None and self._pending and hasattr(form, "finished"):
            # After the first is closed (saved or not), its own form closes before the next opens.
            form.finished.connect(lambda _r: QTimer.singleShot(0, self._open_next))
        elif form is None:
            self._pending = []
        return form

    def close_down(self) -> None:
        self.cancel()
        self.overlay.clear()
        map_tools.forget(self.canvas, self.map_tool)

