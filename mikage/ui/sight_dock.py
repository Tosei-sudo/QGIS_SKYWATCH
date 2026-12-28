"""
The 「見通し」 dock (tsudo, 2026-11-29: 「独立したドックにして、そこから依頼ドックに
飛ばせるようにしたい」): a point behind an opening (a door, a window, the gap
under the eaves) and what stands in front of it, typed in or from an example;
the window of the sky it is seen through (天空図); the passes of the imaging
plan's satellites that come from it; and 「臨時依頼を作成」, which opens the
「撮像依頼」 form with the orbit direction, look side and incidence that bring
the same passes, and a note of why (core/plan/sight.py).

With the settings file's `sight` (core/plan/sight_data.py): the targets
(対象) and openings (口) saved in their tables, an opening drawn on the map
(2 clicks along the wall, 1 outside), and the buildings around the point
(their footprints and heights, or their 3D with an LOD3's holes as
openings) making the window instead of the obstacle typed in, with what
overlaps the point for SAR (重なり). Without it, the targets are kept on this
PC and the window is the one typed in.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import replace
from typing import Callable, Optional

from qgis.core import QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapToolEmitPoint, QgsRubberBand, QgsVertexMarker
from qgis.PyQt.QtCore import QCoreApplication, QDate, QDateTime, QPointF, QSize, Qt, QTime, QTimer
from qgis.PyQt.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QSizePolicy, QSpinBox, QTableView, QTabWidget, QVBoxLayout, QWidget,
)

from . import theme
from ..core import classification
from ..core.plan.api import PlanOptions, PlanTarget, attach, leave_out, squint_text, squint_title, squinting
from ..core.plan.api import (
    SIGHT_TEMPLATES, SightBox, asks_of, compass, depth_text, is_box, overlap_text, pass_time, sight_pass, sight_search, swung,
    window_profile, window_text,
)
from ..core.plan.api import (
    CLOSED, OPEN_STATES, OPENING_KINDS, UNKNOWN, BuildingsRead, Opening, OpeningRect, SightTarget, delete_opening, delete_target,
    line_of_rect, load_buildings, load_openings, load_targets, new_sight_id, opening_rect, save_opening, save_target, unsaved_holes,
    target_from_dict, targets_through, window_of,
)
from ..core.esri import EsriError
from ..core.named_areas import areas_by_id, settings_for
from ..core.request.api import system_names
from ..qgis_io import map_tools, qsettings
from ..qgis_io.geometry import WGS84, clip_to_map, crs_name, line_of, map_point, place_of, polygon_of
from ..qgis_io.tasks import run_task
from .docks import PluginDock, ask_no, plain_tip
from .flow_layout import FlowLayout
from .fold import Fold
from .last_inputs import InputMemory
from .list_views import column_menus
from .satellite_tree import SatelliteTree
from .time_edit import NowBoxes

#: The days a search covers at most, and at first.
MAX_DAYS = 30
DAYS = 14
#: Metres in a degree of latitude, and of longitude at the equator (for the opening drawn on the map).
M_LAT = 110574.0
M_LON = 111320.0
COLUMNS = ("日時", "衛星", "軌道・向き", "入射角", "視線の方位", "前後の傾き", "届く奥行き", "日差し", "重なり")
#: The column of 前後の傾き (hidden when no satellite chosen looks forward or back).
SQUINT_COLUMN = COLUMNS.index("前後の傾き")
#: The column of 重なり (SAR through a window made from buildings; hidden otherwise).
OVERLAP_COLUMN = COLUMNS.index("重なり")
#: Milliseconds after the point stops moving before the buildings around it are read, and after a value before the window is made.
READ_WAIT = 800
WINDOW_WAIT = 150
#: A click this close (m) to a building's wall is put on it (開口部を描く).
SNAP = 2.0
#: The targets kept on this PC without `sight.targets` (JSON).
LOCAL_TARGETS = "sight/targets"
#: The opening list's entries: typed in, none (the open, among the buildings), saved, a 3D building's hole, drawn (not saved).
MANUAL, OUTDOOR, SAVED, HOLE, DRAWN = "manual", "outdoor", "saved", "hole", "drawn"


def _now_ms() -> float:
    return time.time() * 1000


def _local(origin, lon: float, lat: float) -> tuple:
    """lon, lat → metres east and north of `origin` (as core/plan/sight_sky.py)."""
    k = M_LON * math.cos(origin[1] * math.pi / 180)
    return (lon - origin[0]) * k, (lat - origin[1]) * M_LAT


def _lon_lat(origin, x: float, y: float) -> tuple:
    k = M_LON * max(0.01, math.cos(origin[1] * math.pi / 180))
    return origin[0] + x / k, origin[1] + y / M_LAT


def _snap(x: float, y: float, outlines: list) -> tuple:
    """A point (local m) put on the nearest wall within SNAP: (x, y, building id), the id "" when none is near."""
    best = None
    for bid, ring in outlines:
        n = len(ring)
        for i in range(n):
            (ax, ay), (bx, by) = ring[i][:2], ring[(i + 1) % n][:2]
            dx, dy = bx - ax, by - ay
            length = dx * dx + dy * dy
            t = 0.0 if length < 1e-12 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length))
            px, py = ax + t * dx, ay + t * dy
            d = math.hypot(px - x, py - y)
            if d <= SNAP and (best is None or d < best[0]):
                best = (d, px, py, bid)
    return (best[1], best[2], best[3]) if best else (x, y, "")


def _inside(p: tuple, ring: list) -> bool:
    """Whether a point (local m) is inside a ring (even-odd)."""
    x, y = p
    inside = False
    n = len(ring)
    for i in range(n):
        (x1, y1), (x2, y2) = ring[i][:2], ring[(i + 1) % n][:2]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def facing_of(a: tuple, b: tuple, outside: tuple) -> float:
    """The azimuth (°) square to the line a–b towards `outside` (local m)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    nx, ny = dy, -dx
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    if (outside[0] - mx) * nx + (outside[1] - my) * ny < 0:
        nx, ny = -nx, -ny
    return math.degrees(math.atan2(nx, ny)) % 360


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
    """The point, its opening and the buildings read around it on the map while the dock is open (nothing in the project)."""

    def __init__(self, canvas):
        self.canvas = canvas
        self.items: list = []

    def clear(self) -> None:
        for item in self.items:
            self.canvas.scene().removeItem(item)
        self.items = []

    def _shape(self, band: QgsRubberBand, g) -> None:
        """A shape (WGS84) on a band: what the map can show of it (QGIS puts a place a UTM map cannot show at inf)."""
        g = clip_to_map(g, self.canvas.mapSettings().destinationCrs())
        if g is not None:
            band.addGeometry(g, WGS84)

    def _band(self, kind, color: str, width: int, z: int) -> QgsRubberBand:
        band = QgsRubberBand(self.canvas, kind)
        band.setStrokeColor(QColor(color))
        band.setWidth(width)
        band.setZValue(z)
        self.items.append(band)
        return band

    def draw(self, lon: float, lat: float, box: SightBox, line: Optional[tuple] = None, outlines: tuple = (),
             blocker: bool = True, clicks: tuple = (), shown: bool = True) -> None:
        """
        The point, the opening (its line when it has one, else as the box puts
        it), the obstacle typed in (`blocker`), the outlines of the buildings
        (lon, lat rings) and the clicks of an opening being drawn; no opening
        when not `shown` (a point in the open).
        """
        self.clear()
        if outlines:
            walls = self._band(QgsWkbTypes.GeometryType.PolygonGeometry, "#52606d", 1, 1300)
            walls.setFillColor(QColor(82, 96, 109, 40))
            for ring in outlines:
                self._shape(walls, polygon_of([ring]))
        crs = self.canvas.mapSettings().destinationCrs()
        at_point = map_point(crs, lon, lat)
        if at_point is not None:
            marker = QgsVertexMarker(self.canvas)
            marker.setCenter(at_point)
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
        opening = self._band(QgsWkbTypes.GeometryType.LineGeometry, "#2563eb", 3, 1400) if shown else None
        if opening is None:
            pass
        elif line:
            self._shape(opening, line_of([list(line[0]), list(line[1])]))
        else:
            self._shape(opening, line_of([at(mid[0] - across[0] * w, mid[1] - across[1] * w),
                                          at(mid[0] + across[0] * w, mid[1] + across[1] * w)]))
        if box.blocked and blocker:
            g = d + max(0.0, box.block_distance)
            wall = self._band(QgsWkbTypes.GeometryType.LineGeometry, "#52606d", 2, 1400)
            far = (out[0] * g, out[1] * g)
            span = max(w, box.block_distance) * 1.5
            self._shape(wall, line_of([at(far[0] - across[0] * span, far[1] - across[1] * span),
                                       at(far[0] + across[0] * span, far[1] + across[1] * span)]))
        for c_lon, c_lat in clicks:
            c = map_point(crs, c_lon, c_lat)
            if c is None:
                continue
            dot = QgsVertexMarker(self.canvas)
            dot.setCenter(c)
            dot.setColor(QColor("#2563eb"))
            dot.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
            dot.setIconSize(12)
            dot.setPenWidth(2)
            dot.setZValue(1500)
            self.items.append(dot)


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
        #: 「建物ドックで開く」: a building's id → shown in the 「建物」 dock (set by the plan feature); None: no such dock.
        self.open_building: Optional[Callable[[str], object]] = None
        #: 見通し's tables (the settings file's `sight`); None: typed in only, the targets kept on this PC.
        self.sight = None
        #: The buildings read around `buildings_at` (None: not read, none there or no table) and the openings saved near it.
        self.buildings: Optional[BuildingsRead] = None
        self.buildings_at: Optional[tuple] = None
        self.openings: list = []
        #: The opening chosen (saved, a 3D building's hole or drawn: it has a line); None when typed in or none (OUTDOOR).
        self.opening: Optional[Opening] = None
        self.opening_kind = MANUAL
        #: The openings listed, in the list's order: (kind, Opening or Hole or None).
        self._choices: list = [(MANUAL, None)]
        #: The targets saved (TBL_SIGHT_TARGET, or this PC's) and the one chosen.
        self.targets: list = []
        self.target: Optional[SightTarget] = None
        #: The window the passes are looked for through (the box typed in, or a SkyWindow made from the buildings) and its inputs.
        self.window = None
        self.window_key = None
        self.read_task = None
        self.window_task = None
        self.write_task = None
        #: After the buildings are read: the opening (its id) to choose (a target's).
        self._want_opening = ""
        self._read_again = False
        #: 「計算」 asked while the buildings or the window were still coming: run once they are.
        self._run_after = False
        #: The clicks of an opening being drawn (lon, lat).
        self._clicks: list = []
        self._targets_read = False
        self._read_timer = QTimer(self)
        self._read_timer.setSingleShot(True)
        self._read_timer.setInterval(READ_WAIT)
        self._read_timer.timeout.connect(self.read_buildings)
        self._window_timer = QTimer(self)
        self._window_timer.setSingleShot(True)
        self._window_timer.setInterval(WINDOW_WAIT)
        self._window_timer.timeout.connect(self._make_window)
        self._build()
        self.visibilityChanged.connect(self._visibility)
        # Drawn again in the map's new CRS (the marker and bands keep map coordinates).
        self.canvas.destinationCrsChanged.connect(self._draw_map)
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

    def _say_window(self, text: str) -> None:
        """What the window is, under the chart and on the tab 開口部."""
        self.window_label.setText(text)
        self.window_note.setText(text)

    def _build(self) -> None:
        # Tabs 基本・開口部 (tsudo 2026-12-01, 同時に出る UI を減らす, as 観測記録): the point, the window, the period and
        # the passes on 基本; the buildings, the openings and what stands in front of them on 開口部 (its window said there too).
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        basic_page = QWidget()
        basic = QVBoxLayout(basic_page)
        basic.setContentsMargins(0, 4, 0, 0)
        self.opening_page = QWidget()
        openings = QVBoxLayout(self.opening_page)
        openings.setContentsMargins(0, 4, 0, 0)
        self.tabs.addTab(basic_page, self.tr("基本"))
        self.tabs.addTab(self.opening_page, self.tr("開口部"))
        self.body.addWidget(self.tabs, 1)
        form = QFormLayout()
        self.target_combo = QComboBox()
        self.target_combo.setToolTip(self.tr("保存した見たい点（対象）。選ぶと名前・点・高さ・開口部・遮蔽物を入れる。"
                                             "「（新しい対象）」のまま「保存」で新しく保存し、選んでから「保存」でその対象を書き換える"))
        self.target_combo.activated.connect(self._target_chosen)
        self.target_save = QPushButton(self.tr("保存"))
        self.target_save.setToolTip(self.tr("名前・点・高さ・開口部・遮蔽物を対象として保存する（設定ファイルに sight.targets がなければこの PC に）"))
        self.target_save.clicked.connect(self.save_target)
        self.target_delete = QPushButton(self.tr("削除"))
        self.target_delete.clicked.connect(self.delete_target)
        target_row = QHBoxLayout()
        target_row.addWidget(self.target_combo, 1)
        target_row.addWidget(self.target_save)
        target_row.addWidget(self.target_delete)
        form.addRow(self.tr("対象"), target_row)
        self.name = QLineEdit()
        self.name.setPlaceholderText(self.tr("例: 倉庫の軒下"))
        form.addRow(self.tr("名前"), self.name)
        self.lon = self._number(-180, 180, 6, "")
        self.lat = self._number(-90, 90, 6, "")
        self.lon.setValue(139.7671)
        self.lat.setValue(35.6812)
        self.pick = QPushButton(self.tr("地図で選択"))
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
        self.template.addItem(self.tr("（選択で下の値を入力）"), None)
        for i, (label, _box, hint) in enumerate(SIGHT_TEMPLATES):
            self.template.addItem(self.tr(label), i)
            self.template.setItemData(i + 1, self.tr(hint), Qt.ItemDataRole.ToolTipRole)
        self.template.activated.connect(self._use_template)
        form.addRow(self.tr("ひな形"), self.template)
        basic.addLayout(form)
        self._build_places(openings)
        self._build_opening(openings)
        self._build_chart(basic)
        self._build_search(basic)
        self._build_run_row(basic)
        self._build_table(basic)
        self._build_map_tools()

    def _build_places(self, openings: QVBoxLayout) -> None:
        """The buildings around the point and the openings saved."""
        # The buildings around the point and the openings saved, drawn or in their 3D (with the settings file's `sight`).
        places = QGroupBox(self.tr("建物と開口部"))
        places_form = QFormLayout(places)
        self.buildings_label = QLabel()
        self.buildings_label.setWordWrap(True)
        self.reread = QPushButton(self.tr("最新を取得"))
        self.reread.setToolTip(self.tr("点のまわりの建物と開口部の最新を取得"))
        self.reread.clicked.connect(self.read_buildings)
        # The wrapped text on a row of its own: a form row with a button gives it one line only.
        places_form.addRow(self.buildings_label)
        self.use_buildings = QCheckBox(self.tr("建物で窓を作る（遮蔽物の入力は使わない）"))
        self.use_buildings.setChecked(True)
        self.use_buildings.setToolTip(self.tr("点のまわりの建物（3D か平面形と高さ）の面に視線が当たらない方向を窓にする。"
                                              "外すと下の開口部と遮蔽物の値だけで計算する"))
        self.use_buildings.toggled.connect(self.box_changed)
        # The building holding the point, in the building ledger's dock (set by the plan feature with the 「建物」 dock).
        self.building_button = QPushButton(self.tr("建物ドックで開く"))
        self.building_button.setToolTip(self.tr("点のある建物を「建物」ドックで開く（名前・用途・状態・高さ・変更の記録）"))
        self.building_button.clicked.connect(lambda: self.show_building())
        self.building_button.hide()
        # Wraps at a narrow dock (in a row, the dock at its usual width scrolled sideways).
        buildings_row = FlowLayout()
        buildings_row.addWidget(self.use_buildings)
        buildings_row.addWidget(self.building_button)
        buildings_row.addWidget(self.reread)
        places_form.addRow(buildings_row)
        self.opening_combo = QComboBox()
        self.opening_combo.setToolTip(self.tr("見通す開口部: 手入力（下の値）・開口部なし（建物のあいだの屋外の点）・保存した開口部・3D の建物の穴（LOD3 の扉や窓）・描いた開口部"))
        self.opening_combo.activated.connect(self._opening_chosen)
        self.draw_button = QPushButton(self.tr("開口部を描く"))
        self.draw_button.setCheckable(True)
        self.draw_button.setToolTip(self.tr("地図で壁に沿って開口部の両端をクリックし、最後に開口部の外側をクリックする（建物の壁の近くなら壁の上に置く）"))
        self.draw_button.toggled.connect(self._draw_toggled)
        opening_row = QHBoxLayout()
        opening_row.addWidget(self.opening_combo, 1)
        opening_row.addWidget(self.draw_button)
        places_form.addRow(self.tr("開口部"), opening_row)
        self.kind = QComboBox()
        self.kind.addItems(list(OPENING_KINDS))
        self.state = QComboBox()
        self.state.addItems(list(OPEN_STATES))
        self.state.setCurrentText(UNKNOWN)
        self.state.setToolTip(self.tr("開口部が開いているか（最後に確かめたときの）。変えると確認日を今にする"))
        self.state_source = QLineEdit()
        self.state_source.setPlaceholderText(self.tr("確認のもと（例: 画像 ID・現地の報告）"))
        kind_row = QHBoxLayout()
        kind_row.addWidget(self.kind)
        kind_row.addWidget(QLabel(self.tr("開閉")))
        kind_row.addWidget(self.state)
        kind_row.addWidget(self.state_source, 1)
        places_form.addRow(self.tr("種類"), kind_row)
        self.kind.activated.connect(self._opening_edited)
        self.state.activated.connect(lambda _i: self._opening_edited(state=True))
        self.state_source.editingFinished.connect(self._opening_edited)
        self.opening_save = QPushButton(self.tr("開口部を保存"))
        self.opening_save.setToolTip(self.tr("開口部（線・向き・高さ・種類・開閉）を開口部の表に保存する"))
        self.opening_save.clicked.connect(self.save_opening)
        self.opening_delete = QPushButton(self.tr("開口部を削除"))
        self.opening_delete.clicked.connect(self.delete_opening)
        opening_buttons = QHBoxLayout()
        opening_buttons.addStretch(1)
        opening_buttons.addWidget(self.opening_save)
        opening_buttons.addWidget(self.opening_delete)
        places_form.addRow(opening_buttons)
        # (the warning of a closed opening under the window, on 基本 where the passes are)
        self.closed_label = QLabel()
        self.closed_label.setWordWrap(True)
        theme.tint(self.closed_label, "color: #b91c1c;")
        self.closed_label.hide()
        openings.addWidget(places)

    def _build_opening(self, openings: QVBoxLayout) -> None:
        """開口部 and what stands before it."""
        # Always shown: what the window is made of (a Fold opened before the dock is first shown would not draw).
        opening = QGroupBox(self.tr("開口部と遮蔽物"))
        box_form = QFormLayout(opening)
        self.facing = QSpinBox()
        self.facing.setRange(0, 359)
        self.facing.setWrapping(True)
        self.facing.setSuffix("°")
        self.facing.setToolTip(self.tr("開口部が外へ向いている方位（北 0°、東 90°、南 180°、西 270°）"))
        self.facing_text = QLabel()
        facing_row = QHBoxLayout()
        facing_row.addWidget(self.facing, 1)
        facing_row.addWidget(self.facing_text)
        box_form.addRow(self.tr("開口部の向き"), facing_row)
        self.wide = self._number(0.1, 1000, 1, " m")
        self.low = self._number(-100, 1000, 1, " m")
        self.high = self._number(0, 1000, 1, " m")
        size_row = QHBoxLayout()
        size_row.addWidget(self.wide, 1)
        size_row.addWidget(QLabel(self.tr("高さ")))
        size_row.addWidget(self.low, 1)
        size_row.addWidget(QLabel("〜"))
        size_row.addWidget(self.high, 1)
        box_form.addRow(self.tr("開口部の幅"), size_row)
        self.deep = self._number(0, 1000, 1, " m")
        self.deep.setToolTip(self.tr("開口部から点までの奥行き（開口部の面から建物の中へ。0 は開口部の面の上）"))
        self.point_height = self._number(-100, 1000, 1, " m")
        self.point_height.setToolTip(self.tr("点の高さ（地面から。開口部の下端・上端と同じ基準）"))
        point_row = QHBoxLayout()
        point_row.addWidget(self.deep, 1)
        point_row.addWidget(QLabel(self.tr("点の高さ")))
        point_row.addWidget(self.point_height, 1)
        box_form.addRow(self.tr("開口部からの奥行き"), point_row)
        self.offset_text = QLabel()
        self.offset_text.setWordWrap(True)
        self.offset_text.hide()
        box_form.addRow(self.offset_text)
        self.blocked = QCheckBox(self.tr("開口部の前に遮蔽物（隣の建物・塀）"))
        self.blocked.setToolTip(self.tr("開口部と平行に、横に長く続く壁として扱う（実際より見える方向が狭くなる側）"))
        box_form.addRow(self.blocked)
        self.block_distance = self._number(0, 10000, 1, " m")
        self.block_height = self._number(0, 1000, 1, " m")
        block_row = QHBoxLayout()
        block_row.addWidget(self.block_distance, 1)
        block_row.addWidget(QLabel(self.tr("高さ")))
        block_row.addWidget(self.block_height, 1)
        self.block_label = QLabel(self.tr("開口部からの距離"))
        box_form.addRow(self.block_label, block_row)
        self._put(SIGHT_TEMPLATES[0][1])
        openings.addWidget(opening)
        self.window_note = QLabel()
        self.window_note.setWordWrap(True)
        openings.addWidget(self.window_note)
        openings.addStretch(1)
        for w in (self.facing, self.wide, self.low, self.high, self.deep, self.point_height, self.block_distance, self.block_height):
            w.valueChanged.connect(self.box_changed)
        self.blocked.toggled.connect(self.box_changed)
        self.lon.valueChanged.connect(self._point_moved)
        self.lat.valueChanged.connect(self._point_moved)

    def _build_chart(self, basic: QVBoxLayout) -> None:
        """The sky seen from the point."""
        self.chart = SkyChart()
        basic.addWidget(self.chart)
        self.window_label = QLabel()
        self.window_label.setWordWrap(True)
        basic.addWidget(self.window_label)
        basic.addWidget(self.closed_label)

    def _build_search(self, basic: QVBoxLayout) -> None:
        """The period and the satellites."""
        search = QFormLayout()
        self.start = QDateEdit(QDate.currentDate())
        self.start_now = NowBoxes(self, (self.start, QDate.currentDate))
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
        self.sun_inside = QCheckBox(self.tr("光学は日が差し込むときのみ"))
        self.sun_inside.setToolTip(self.tr("光学衛星の撮像機会のうち、太陽も窓の中にあるもの（点まで日が差す）のみ表示"))
        self.sun_inside.toggled.connect(lambda _on: self._list())
        search.addRow(self.sun_inside)
        basic.addLayout(search)
        self.sats = Fold(self.tr("衛星"), "sight_satellites")
        sats_layout = QHBoxLayout(self.sats.body)
        sats_layout.setContentsMargins(0, 0, 0, 0)
        self.tree = SatelliteTree(remember_as="sight")
        self.tree.changed.connect(self._sats_changed)
        sats_layout.addWidget(self.tree)
        basic.addWidget(self.sats)

    def _build_run_row(self, basic: QVBoxLayout) -> None:
        """「計算」."""
        actions = QHBoxLayout()
        self.run_button = QPushButton(self.tr("計算"))
        self.run_button.setToolTip(self.tr("期間中の撮像機会のうち、視線が窓に入るものを探す"))
        self.run_button.clicked.connect(self.run)
        actions.addStretch(1)
        actions.addWidget(self.run_button)
        basic.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        basic.addWidget(self.status)

    def _build_table(self, basic: QVBoxLayout) -> None:
        """The list of the passes."""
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
        basic.addWidget(self.table, 1)
        self.table_columns = column_menus("sight-passes", self.table, self)
        buttons = QHBoxLayout()
        self.request_button = QPushButton(self.tr("臨時依頼を作成"))
        self.request_button.setToolTip(self.tr("選んだ撮像機会（選んでいなければ一覧のすべて）で撮像依頼のフォームを開く。"
                                               "軌道方向・観測方向・入射角を、同じ角度で来るパスが選ばれるように入れる"))
        self.request_button.clicked.connect(self.request)
        buttons.addStretch(1)
        buttons.addWidget(self.request_button)
        basic.addLayout(buttons)

    def _build_map_tools(self) -> None:
        """The map's tools."""
        self.map_tool = QgsMapToolEmitPoint(self.canvas)
        self.map_tool.canvasClicked.connect(self._map_clicked)
        self.map_tool.deactivated.connect(lambda: self.pick.setChecked(False))
        self.draw_tool = QgsMapToolEmitPoint(self.canvas)
        self.draw_tool.canvasClicked.connect(self._draw_clicked)
        self.draw_tool.deactivated.connect(lambda: self.draw_button.setChecked(False))
        self._fill_openings()
        self._fill_targets()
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
        """
        The opening, the point and what stands in front, as the form says: an
        opening with a line (saved, a hole or drawn) puts its width, and the
        point's depth and offset behind it, from where they are.
        """
        blocked = self.blocked.isChecked() and not self._sky()
        width, depth, offset = self.wide.value(), self.deep.value(), 0.0
        rect = self._opening_rect(self.lon_lat())
        if rect is not None:
            width, depth, offset = rect.width, max(0.0, rect.depth_of(0.0, 0.0)), rect.offset_of(0.0, 0.0)
        return SightBox(float(self.facing.value()), width, self.low.value(), self.high.value(), depth,
                        self.point_height.value(), self.block_distance.value() if blocked else None,
                        self.block_height.value() if blocked else None, offset=offset)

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
        """
        The window made again for the form's values (at once from the values,
        in a task from the buildings); passes found for other values are no
        longer listed.
        """
        self._update_building_button()
        if self.opening is not None and self.facing.isEnabled():
            # The opening's own values as typed (its line stays).
            self.opening = replace(self.opening, facing=float(self.facing.value()), bottom=self.low.value(), top=self.high.value())
        self._sync_form()
        box = self.box()
        self.facing_text.setText(self.tr("{c}向き").format(c=compass(box.facing)))
        key = self._key(box)
        if self._sky():
            if key != self.window_key:
                self._say_window(self.tr("窓を建物から計算中…"))
                self._window_timer.start()
        else:
            self._window_timer.stop()
            self.window, self.window_key = box, key
            self._show_window()
        if self.result is not None and self.result["key"] != key:
            self.result = None
            self._list()
            self.status.setText(self.tr("開口部や点の値が変わった。「計算」で撮像機会を探し直す"))
        self._draw_map()

    def _show_window(self) -> None:
        window = self.window
        if window is None:
            return
        self.chart.set_window(window_profile(window))
        text = window_text(window)
        if text == "なし":
            why = self.tr("開口部の高さ・点の高さ・遮蔽物を確認") if is_box(window) else self.tr("建物に囲まれている。開口部・点の高さを確認")
            self._say_window(self.tr("窓なし: この開口部からは点が見えない（{why}）").format(why=why))
        elif is_box(window):
            self._say_window(self.tr("窓: {w}").format(w=text))
        else:
            self._say_window(self.tr("窓: {w}（建物 {b} から）").format(w=text, b=window.made_from or "—"))

    def _draw_map(self, *_args) -> None:
        if not self.isVisible():
            return
        outlines = []
        if self.buildings is not None and self.buildings_at is not None:
            at = self.buildings_at
            outlines = [[_lon_lat(at, p[0], p[1]) for p in list(b.outline) + list(b.outline[:1])]
                        for b in self.buildings.buildings if len(b.outline) >= 3]
        line = self.opening.line if self.opening is not None and self.opening.line else None
        outdoor = self._sky() and self.opening_kind == OUTDOOR
        self.overlay.draw(self.lon.value(), self.lat.value(), self.box(), line, tuple(outlines), not self._sky(), tuple(self._clicks),
                          shown=not outdoor)
        self.canvas.refresh()

    # --- The point on the map -----------------------------------------------------------------

    def _pick_toggled(self, on: bool) -> None:
        if on:
            map_tools.take(self.canvas, self.map_tool)
        else:
            map_tools.give_back(self.canvas, self.map_tool)

    def _map_clicked(self, point: QgsPointXY, _button=None) -> None:
        p = self._place(point)
        if p is None:
            return
        self.set_point(p.x(), p.y())
        self.pick.setChecked(False)

    def _place(self, point: QgsPointXY) -> Optional[QgsPointXY]:
        """A click on the map as a place (WGS84); None (and why) off the earth the map shows."""
        crs = self.canvas.mapSettings().destinationCrs()
        p = place_of(crs, point)
        if p is None:
            self.status.setText(self.tr("地図の投影法（{crs}）では位置の読み込み不可の場所").format(crs=crs_name(crs)))
        return p

    def set_point(self, lon: float, lat: float) -> None:
        """Makes a point (WGS84) the one to see."""
        self.lon.setValue(lon)
        self.lat.setValue(lat)
        self.status.setText(self.tr("見たい点を {lat}, {lon} に設定。開口部と遮蔽物を入れて「計算」").format(lat=f"{lat:.5f}", lon=f"{lon:.5f}"))

    def sight_at(self, lon: float, lat: float) -> None:
        """Opens the dock with a point (WGS84) to see (the map's right-click menu)."""
        self.show()
        self.raise_()
        self.set_point(lon, lat)

    # --- The buildings, the openings and the window made from them ---------------------------

    def _reads(self) -> bool:
        """Whether the settings file's `sight` has a table of buildings or openings to read around the point."""
        s = self.sight
        return s is not None and (s.has_buildings or s.openings is not None)

    def _moved(self, at: tuple) -> bool:
        x, y = _local(at, *self.lon_lat())
        return math.hypot(x, y) > 0.5

    def _sky(self) -> bool:
        """Whether the window is made from the buildings read around the point (else from the values typed in)."""
        b = self.buildings
        return (b is not None and bool(b.buildings) and self.use_buildings.isChecked() and self.buildings_at is not None
                and not self._moved(self.buildings_at))

    def _opening_rect(self, origin: tuple) -> Optional[OpeningRect]:
        """The opening with a line as a rectangle about `origin` (lon, lat); None for one typed in or none."""
        if self.opening is None or not self.opening.line:
            return None
        return opening_rect(self.opening, origin)

    def _sky_rect(self, box: SightBox) -> Optional[OpeningRect]:
        """The opening the window is made through, about the buildings' origin (the point): its line, else as typed in."""
        if self.opening_kind == OUTDOOR:
            return None
        rect = self._opening_rect(self.buildings_at)
        if rect is not None:
            return rect
        f = box.facing * math.pi / 180
        out, across, d, w = (math.sin(f), math.cos(f)), (math.cos(f), -math.sin(f)), max(0.0, box.depth), box.width / 2
        mid = (out[0] * d, out[1] * d)
        return OpeningRect((mid[0] - across[0] * w, mid[1] - across[1] * w), (mid[0] + across[0] * w, mid[1] + across[1] * w),
                           box.bottom, box.top, box.facing)

    def _key(self, box: SightBox) -> tuple:
        """What the window is made of (a search for other inputs is no longer listed)."""
        sky = self._sky()
        rect = self._sky_rect(box) if sky else None
        return (box, tuple(round(v, 7) for v in self.lon_lat()), sky, id(self.buildings) if sky else 0,
                None if rect is None else (rect.a, rect.b, rect.bottom, rect.top, rect.facing))

    def _sync_form(self) -> None:
        """The values the opening or the buildings set are shown and not typed (its width, the depth), the obstacle off with buildings."""
        sky = self._sky()
        lined = self.opening is not None and bool(self.opening.line)
        outdoor = sky and self.opening_kind == OUTDOOR
        for w in (self.facing, self.low, self.high):
            w.setEnabled(not outdoor)
        self.wide.setEnabled(not lined and not outdoor)
        self.deep.setEnabled(not lined and not outdoor)
        self.blocked.setEnabled(not sky)
        for w in (self.block_label, self.block_distance, self.block_height):
            w.setEnabled(self.blocked.isChecked() and not sky)
        self.blocked.setToolTip(self.tr("建物で窓を作るときは使わない（建物そのものが遮蔽物）") if sky else
                                self.tr("開口部と平行に、横に長く続く壁として扱う（実際より見える方向が狭くなる側）"))
        rect = self._opening_rect(self.lon_lat())
        if rect is not None:
            for w, v in ((self.wide, rect.width), (self.deep, max(0.0, rect.depth_of(0.0, 0.0)))):
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
            depth, offset = rect.depth_of(0.0, 0.0), rect.offset_of(0.0, 0.0)
            if depth < 0:
                self.offset_text.setText(self.tr("点が開口部の外側（{d:.1f} m 前）にある。点か開口部の向きを確認").format(d=-depth))
            else:
                side = self.tr("右") if offset >= 0 else self.tr("左")
                self.offset_text.setText(self.tr("点は開口部の中央から{side}へ {x:.1f} m・奥へ {d:.1f} m（開口部の線から計算）").format(
                    side=side, x=abs(offset), d=depth))
            self.offset_text.show()
        else:
            self.offset_text.hide()
        self._update_places()

    def _point_moved(self, *_args) -> None:
        if self._reads() and (self.buildings_at is None or self._moved(self.buildings_at)):
            if self.buildings is not None:
                self.buildings = None
                self._fill_openings()
            self.buildings_label.setText(self.tr("点のまわりの建物を読み込み待ち…"))
            self._read_timer.start()
        self.box_changed()

    def _sight_settings(self) -> None:
        """The settings file's `sight`: the targets read once, the buildings around the point read when not yet."""
        s = getattr(self.context.config, "sight", None)
        if s is not self.sight:
            self.sight = s
            self.buildings, self.buildings_at, self.openings = None, None, []
            self._fill_openings()
        if not self._targets_read:
            self.load_targets()
        if self._reads():
            if (self.buildings_at is None or self._moved(self.buildings_at)) and self.read_task is None:
                self.read_buildings()
        else:
            self.buildings_label.setText(self.tr("設定ファイルに sight の建物・開口部の表なし（下の開口部と遮蔽物の値で計算）"))
        self.box_changed()

    def read_buildings(self) -> None:
        """Reads the buildings and the openings around the point (a task), then makes the window from them."""
        self._read_timer.stop()
        s = self.sight
        if not self._reads():
            return
        if self.read_task is not None:
            self._read_again = True
            return
        self._read_again = False
        at = self.lon_lat()
        client = self.context.esri()
        areas = settings_for(self.context.config)
        self.buildings_label.setText(self.tr("半径 {r:g} m の建物と開口部を読み込み中…").format(r=s.radius))

        def work(task):
            problems = []
            got = load_buildings(client, s, at, cancelled=task.isCanceled) if s.has_buildings else BuildingsRead()
            problems += got.problems
            if areas is not None and got.area_ids():
                # The named areas' names (the buildings know their ids).
                try:
                    found = areas_by_id(client, areas, got.area_ids(), cancelled=task.isCanceled)
                    got.area_names = {k: rows[0].name for k, rows in found.items() if rows and rows[0].name}
                except EsriError:
                    pass
            openings = []
            if s.openings is not None:
                try:
                    openings = load_openings(client, s, at)
                except EsriError as error:
                    problems.append(self.tr("開口部は読み込み不可: {e}").format(e=error))
            return got, openings, problems

        def done(out) -> None:
            if self.read_task is not task:
                return
            self.read_task = None
            if self._read_again or s is not self.sight or self._moved(at):
                self.read_buildings()
                return
            got, openings, problems = out
            self.buildings = got if got.buildings else None
            self.buildings_at = at
            self.openings = openings
            self._fill_openings()
            # A target's opening not near its point: not chosen later by surprise.
            self._want_opening = ""
            self.buildings_label.setText(self._buildings_text(got, openings, problems))
            self.box_changed()
            if self._run_after and not self._sky():
                self.run()

        def failed(message: str) -> None:
            if self.read_task is not task:
                return
            self.read_task = None
            self._run_after = False
            self.buildings_label.setText(self.tr("建物の読み込みに失敗: {m}（下の開口部と遮蔽物の値で計算）").format(m=message))
            self.box_changed()

        task = run_task(self.tr("見通しの建物の読み込み"), work, done, failed, hidden=True)
        self.read_task = task

    def holding_building(self) -> str:
        """The id of the building holding the point, as read ("" none, or not read)."""
        got = self.buildings
        if got is None or self.buildings_at is None or self._moved(self.buildings_at):
            return ""
        b = next((b for b in got.buildings if len(b.outline) >= 3 and _inside((0.0, 0.0), b.outline)), None)
        return b.id if b is not None else ""

    def _update_building_button(self) -> None:
        button = getattr(self, "building_button", None)
        if button is None:
            return
        sight = getattr(self, "sight", None)
        button.setVisible(self.open_building is not None and sight is not None and sight.footprints is not None)
        button.setEnabled(bool(self.holding_building()))

    def show_building(self) -> None:
        """「建物ドックで開く」."""
        bid = self.holding_building()
        if bid and self.open_building is not None:
            self.open_building(bid)

    def _buildings_text(self, got: BuildingsRead, openings: list, problems: list) -> str:
        radius = self.sight.radius if self.sight is not None else 0
        if got.buildings:
            text = self.tr("{t}（半径 {r:g} m）").format(t=got.text, r=radius)
            holding = next((b for b in got.buildings if len(b.outline) >= 3 and _inside((0.0, 0.0), b.outline)), None)
            if holding is not None:
                text += self.tr("。点のある建物: {b}").format(b=got.building_text(holding))
            areas = got.areas()
            if areas:
                text += self.tr("。地名: {a}").format(a="、".join(f"{name} {n} 棟" for name, n in areas))
            if got.holes:
                text += self.tr("。3D の穴 {n} 個").format(n=len(got.holes))
        elif self.sight is not None and self.sight.has_buildings:
            text = self.tr("半径 {r:g} m に建物なし（下の開口部と遮蔽物の値で計算）").format(r=radius)
        else:
            text = self.tr("建物の表なし（下の開口部と遮蔽物の値で計算）")
        if self.sight is not None and self.sight.openings is not None:
            text += self.tr("。保存した開口部 {n} 個").format(n=len(openings))
        if problems:
            text += "。" + "、".join(problems)
        return text

    def _make_window(self) -> None:
        """The window from the buildings (a task); made again when the inputs changed meanwhile."""
        self._window_timer.stop()
        if not self._sky() or self.window_task is not None:
            return
        box = self.box()
        key = self._key(box)
        if key == self.window_key:
            if self._run_after:
                self.run()
            return
        buildings = list(self.buildings.buildings)
        made = self.buildings.text
        rect = self._sky_rect(box)
        height = box.height

        def work(_task):
            return window_of(buildings, height, rect, made)

        def done(window) -> None:
            if self.window_task is not task:
                return
            self.window_task = None
            if not self._sky():
                return
            if key != self._key(self.box()):
                self._make_window()
                return
            self.window, self.window_key = window, key
            self._show_window()
            if self._run_after:
                self.run()

        def failed(message: str) -> None:
            if self.window_task is not task:
                return
            self.window_task = None
            self._run_after = False
            self._say_window(self.tr("建物から窓は作成不可: {m}").format(m=message))

        task = run_task(self.tr("見通しの窓の計算"), work, done, failed, hidden=True)
        self.window_task = task

    # --- Openings ------------------------------------------------------------------------------

    def _fill_openings(self) -> None:
        """The openings to choose from; the one chosen stays chosen when it is still there."""
        kind, current = self.opening_kind, self.opening
        want = self._want_opening
        choices: list = [(MANUAL, None)]
        labels = [self.tr("手入力（下の値）")]
        if self.buildings is not None:
            choices.append((OUTDOOR, None))
            labels.append(self.tr("開口部なし（建物のあいだの屋外の点）"))
        for o in self.openings:
            choices.append((SAVED, o))
            labels.append(o.label())
        # A door both in the 3D and saved (the building import puts it in both): once, as the saved one.
        holes = self.buildings.holes if self.buildings is not None else []
        if self.buildings_at is not None:
            holes = unsaved_holes(holes, self.openings, self.buildings_at)
        for h in holes:
            choices.append((HOLE, h))
            r = h.rect
            labels.append(self.tr("3D の穴: {b} {w}（幅 {x:.1f} m・高さ {lo:g}〜{hi:g} m）").format(
                b=h.building, w=h.label, x=r.width, lo=round(r.bottom, 1), hi=round(r.top, 1)))
        pick = 0
        if want and any(c[0] == SAVED and c[1].id == want for c in choices):
            pick = next(i for i, c in enumerate(choices) if c[0] == SAVED and c[1].id == want)
            self._want_opening = ""
        elif kind == SAVED and current is not None and any(c[0] == SAVED and c[1].id == current.id for c in choices):
            pick = next(i for i, c in enumerate(choices) if c[0] == SAVED and c[1].id == current.id)
            # As saved, with what was changed here since.
            self.opening = current
        elif kind in (HOLE, DRAWN, SAVED) and current is not None:
            choices.append((DRAWN, current))
            labels.append((self.tr("開口部（未保存）: {l}") if current.oid is None else self.tr("開口部（保存済み・離れた開口部）: {l}")).format(
                l=current.label()))
            pick = len(choices) - 1
            kind = DRAWN
        elif kind == OUTDOOR and self.buildings is not None:
            pick = 1
        self._choices = choices
        self.opening_combo.blockSignals(True)
        self.opening_combo.clear()
        for label in labels:
            self.opening_combo.addItem(label)
        self.opening_combo.setCurrentIndex(pick)
        self.opening_combo.blockSignals(False)
        chosen_kind, chosen = choices[pick]
        if pick == 0 or chosen_kind == OUTDOOR:
            self.opening, self.opening_kind = None, chosen_kind
        elif chosen_kind == SAVED and want:
            self._take_opening(chosen, SAVED)
        else:
            self.opening_kind = kind if chosen_kind == DRAWN else chosen_kind
        self._update_places()

    def _opening_chosen(self, index: int) -> None:
        if not 0 <= index < len(self._choices):
            return
        kind, chosen = self._choices[index]
        if kind in (MANUAL, OUTDOOR):
            self.opening, self.opening_kind = None, kind
        elif kind == HOLE:
            r = chosen.rect
            what = "扉" if r.bottom <= 0.3 else "窓"
            self._take_opening(Opening(id=new_sight_id(), facing=r.facing, top=round(r.top, 2), bottom=round(max(0.0, r.bottom), 2),
                                       line=line_of_rect(r, self.buildings_at), name=f"{chosen.building} {chosen.label}の{what}",
                                       kind=what, building=chosen.building), HOLE)
        else:
            self._take_opening(chosen, kind)
        self.box_changed()

    def _take_opening(self, opening: Opening, kind: str) -> None:
        """Makes an opening the one looked through: its values in the form."""
        self.opening, self.opening_kind = opening, kind
        widgets = (self.facing, self.low, self.high, self.wide, self.kind, self.state, self.state_source)
        for w in widgets:
            w.blockSignals(True)
        try:
            self.facing.setValue(int(round(opening.facing)) % 360)
            self.low.setValue(opening.bottom)
            self.high.setValue(opening.top)
            self.wide.setValue(opening.width)
            self.kind.setCurrentText(opening.kind if opening.kind in OPENING_KINDS else "その他")
            self.state.setCurrentText(opening.state if opening.state in OPEN_STATES else UNKNOWN)
            self.state_source.setText(opening.state_source)
        finally:
            for w in widgets:
                w.blockSignals(False)
        # The value typed is the opening's from now on.
        self.opening = replace(opening, facing=float(self.facing.value()))

    def _opening_edited(self, *_args, state: bool = False) -> None:
        """Its kind, whether it is open and how that was seen, into the opening (saved with 「開口部を保存」)."""
        if self.opening is None:
            return
        changes = {"kind": self.kind.currentText(), "state_source": self.state_source.text().strip()}
        if state:
            changes.update(state=self.state.currentText(), state_date=int(_now_ms()))
        self.opening = replace(self.opening, **changes)
        self._update_places()

    def _update_places(self) -> None:
        o = self.opening
        s = self.sight
        tables = s is not None and s.openings is not None
        for w in (self.kind, self.state, self.state_source):
            w.setEnabled(o is not None)
        self.opening_save.setVisible(tables and self.allows("sight.edit"))
        self.opening_delete.setVisible(tables and self.allows("sight.edit"))
        self.opening_save.setEnabled(tables and o is not None and bool(o.line) and self.write_task is None)
        self.opening_delete.setEnabled(tables and o is not None and o.oid is not None and self.write_task is None)
        self.draw_button.setEnabled(True)
        self.use_buildings.setEnabled(self.buildings is not None)
        self.reread.setEnabled(self._reads())
        if o is not None and o.state == CLOSED:
            when = pass_time(o.state_date) if o.state_date else self.tr("日付なし")
            source = f"・{o.state_source}" if o.state_source else ""
            self.closed_label.setText(self.tr("この開口部は「閉」（{w}{s}）。閉じていれば中は見えない").format(w=when, s=source))
            self.closed_label.show()
        else:
            self.closed_label.hide()
        tables_targets = s is not None and s.targets is not None
        writes = not tables_targets or self.allows("sight.edit")
        self.target_save.setVisible(writes)
        self.target_delete.setVisible(writes)
        self.target_delete.setEnabled(self.target is not None and self.write_task is None)
        self.target_save.setEnabled(self.write_task is None)

    def roles_changed(self) -> None:
        if hasattr(self, "opening_save"):
            self._update_places()

    def _draw_toggled(self, on: bool) -> None:
        self._clicks = []
        if on:
            if self.pick.isChecked():
                self.pick.setChecked(False)
            map_tools.take(self.canvas, self.draw_tool)
            self.status.setText(self.tr("地図で壁に沿って開口部の両端をクリックし、最後に開口部の外側をクリック"))
        else:
            map_tools.give_back(self.canvas, self.draw_tool)
        self._draw_map()

    def _draw_clicked(self, point: QgsPointXY, _button=None) -> None:
        p = self._place(point)
        if p is not None:
            self.add_click(p.x(), p.y())

    def add_click(self, lon: float, lat: float) -> Optional[Opening]:
        """A click of 開口部を描く (WGS84): two along the wall, the third outside; the opening drawn after the third."""
        self._clicks.append((lon, lat))
        if len(self._clicks) == 1:
            self.status.setText(self.tr("開口部のもう一方の端をクリック"))
        elif len(self._clicks) == 2:
            self.status.setText(self.tr("開口部の外側（建物の外）をクリック"))
        if len(self._clicks) < 3:
            self._draw_map()
            return None
        clicks, self._clicks = self._clicks, []
        origin = self.buildings_at if self.buildings is not None and self.buildings_at is not None else self.lon_lat()
        outlines = [(b.id, list(b.outline)) for b in self.buildings.buildings] if self.buildings is not None else []
        a = _snap(*_local(origin, *clicks[0]), outlines)
        b = _snap(*_local(origin, *clicks[1]), outlines)
        c = _local(origin, *clicks[2])
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.1:
            self.status.setText(self.tr("開口部の両端の間隔が過小。もう一度「開口部を描く」"))
            self.draw_button.setChecked(False)
            return None
        facing = facing_of(a[:2], b[:2], c)
        building = a[2] if a[2] and a[2] == b[2] else ""
        opening = Opening(id=new_sight_id(), facing=facing, top=self.high.value(), bottom=self.low.value(),
                          line=(_lon_lat(origin, a[0], a[1]), _lon_lat(origin, b[0], b[1])), kind=self.kind.currentText(),
                          building=building, state=self.state.currentText(), state_source=self.state_source.text().strip())
        self.opening, self.opening_kind = opening, DRAWN
        self.draw_button.setChecked(False)
        self._fill_openings()
        self._take_opening(opening, DRAWN)
        self.box_changed()
        on = self.tr("（建物 {b} の壁の上）").format(b=building) if building else ""
        self.status.setText(self.tr("開口部を描いた: 幅 {w:.1f} m・{c}向き{on}。高さを確かめて「開口部を保存」で表に保存").format(
            w=opening.width, c=compass(facing), on=on))
        return opening

    def _write(self, description: str, work, done) -> None:
        """A save or a delete in a task (one at a time)."""
        if self.write_task is not None:
            return

        def finish(out) -> None:
            self.write_task = None
            done(out)
            self._update_places()

        def failed(message: str) -> None:
            self.write_task = None
            self._update_places()
            self.status.setText(self.tr("{what}に失敗: {m}").format(what=description, m=message))

        self.status.setText(self.tr("{what}中…").format(what=description))
        self.write_task = run_task(description, work, finish, failed)
        self._update_places()

    def save_opening(self) -> None:
        """Saves the opening chosen (adding it when it is not in the table yet)."""
        s = self.sight
        o = self.opening
        if s is None or s.openings is None or o is None or not o.line or self.denied("sight.edit"):
            return
        if o.top <= o.bottom:
            self.status.setText(self.tr("開口部の上端が下端より上になし"))
            return
        if not o.name:
            o = replace(o, name=self.tr("{n}の{k}").format(n=self.label(), k=o.kind or "開口部"))
        client = self.context.esri()
        # As it was read: only what was changed here is written.
        read = next((x for x in self.openings if x.id == o.id and x.oid is not None), None)

        def done(saved: Opening) -> None:
            self.openings = [x for x in self.openings if x.id != saved.id] + [saved]
            self.opening, self.opening_kind = saved, SAVED
            self._fill_openings()
            self.status.setText(self.tr("開口部「{n}」を保存").format(n=saved.name))

        self._write(self.tr("開口部の保存"), lambda _t: save_opening(client, s, o, None, read), done)

    def delete_opening(self) -> None:
        """Deletes the opening chosen from the table (asked first; the targets seen through it are named)."""
        s = self.sight
        o = self.opening
        if s is None or s.openings is None or o is None or o.oid is None or self.denied("sight.edit"):
            return
        client = self.context.esri()

        def asked(names: list) -> None:
            text = self.tr("開口部「{n}」を開口部の表から削除します。").format(n=o.name or o.kind)
            if names:
                text += self.tr("この開口部から見る対象 {k} 件（{t}）は開口部なしになる。").format(k=len(names), t="、".join(names[:5]))
            if not ask_no(self, self.tr("開口部を削除"), text, yes=self.tr("削除")):
                self.status.setText("")
                return
            self._write(self.tr("開口部の削除"), lambda _t: delete_opening(client, s, o), deleted)

        def deleted(_out) -> None:
            self.openings = [x for x in self.openings if x.id != o.id]
            self.opening, self.opening_kind = None, MANUAL
            self._fill_openings()
            self.box_changed()
            self.status.setText(self.tr("開口部「{n}」を削除").format(n=o.name or o.kind))

        self._write(self.tr("開口部から見る対象の確認"), lambda _t: targets_through(client, s, o.id), asked)

    # --- Targets -------------------------------------------------------------------------------

    def _local_targets(self) -> list:
        try:
            rows = json.loads(qsettings.pref(LOCAL_TARGETS, "[]") or "[]")
        except ValueError:
            rows = []
        return [t for t in (target_from_dict(r) for r in rows if isinstance(rows, list)) if t is not None]

    def _keep_local(self) -> None:
        qsettings.set_pref(LOCAL_TARGETS, json.dumps([t.to_dict() for t in self.targets if t.local], ensure_ascii=False))

    def load_targets(self) -> None:
        """The targets saved: from `sight.targets` (a task), else this PC's."""
        self._targets_read = True
        s = self.sight
        if s is None or s.targets is None:
            self.targets = self._local_targets()
            self._fill_targets()
            return
        client = self.context.esri()

        def work(_task):
            return load_targets(client, s)

        def done(targets) -> None:
            if s is not self.sight:
                return
            self.targets = targets
            self._fill_targets()

        def failed(message: str) -> None:
            self.status.setText(self.tr("見通しの対象の読み込みに失敗: {m}").format(m=message))

        run_task(self.tr("見通しの対象の読み込み"), work, done, failed, hidden=True)

    def _fill_targets(self) -> None:
        chosen = self.target.id if self.target is not None else None
        self.target_combo.blockSignals(True)
        self.target_combo.clear()
        self.target_combo.addItem(self.tr("（新しい対象）"))
        for t in self.targets:
            self.target_combo.addItem(t.name)
        index = next((i + 1 for i, t in enumerate(self.targets) if t.id == chosen), 0)
        self.target_combo.setCurrentIndex(index)
        self.target_combo.blockSignals(False)
        self.target = self.targets[index - 1] if index else None
        self._update_places()

    def _target_chosen(self, index: int) -> None:
        self.choose_target(self.targets[index - 1] if 0 < index <= len(self.targets) else None)

    def choose_target(self, target: Optional[SightTarget]) -> None:
        """Puts a target's name, point, height, opening and obstacle in the form (None: a new one, the form as it is)."""
        self.target = target
        if target is None:
            self._update_places()
            return
        self.name.setText(target.name)
        self.point_height.blockSignals(True)
        self.point_height.setValue(target.height)
        self.point_height.blockSignals(False)
        if target.block_distance is not None and target.block_height is not None:
            self.blocked.blockSignals(True)
            self.blocked.setChecked(True)
            self.blocked.blockSignals(False)
            self.block_distance.setValue(target.block_distance)
            self.block_height.setValue(target.block_height)
        self._want_opening = target.opening
        moved = self._moved((target.lon, target.lat))
        self.set_point(target.lon, target.lat)
        if target.opening and not (moved and self._reads()):
            # The point stays: its opening chosen from those read already.
            self._fill_openings()
            self._want_opening = ""
            self.box_changed()
        self.memory.save()
        self._update_places()

    def save_target(self) -> None:
        """Saves the form as the target chosen (a new one when none is): its table, else this PC."""
        s = self.sight
        old = self.target
        lon, lat = self.lon_lat()
        opening = self.opening.id if self.opening is not None and self.opening.oid is not None else ""
        blocked = self.blocked.isChecked() and self.blocked.isEnabled()
        area = self.buildings.area_at(0.0, 0.0) if self.buildings is not None and self._sky() else ""
        target = SightTarget(id=old.id if old is not None else new_sight_id(), name=self.label(), lon=lon, lat=lat,
                             height=self.point_height.value(), opening=opening,
                             block_distance=self.block_distance.value() if blocked else None,
                             block_height=self.block_height.value() if blocked else None,
                             named_area=area or (old.named_area if old is not None else ""), note=old.note if old is not None else "",
                             oid=old.oid if old is not None else None)
        if s is None or s.targets is None:
            target = replace(target, local=True)
            self.targets = [t for t in self.targets if t.id != target.id] + [target]
            self.targets.sort(key=lambda t: (t.name, t.id))
            self.target = target
            self._keep_local()
            self._fill_targets()
            self.status.setText(self.tr("対象「{n}」をこの PC に保存").format(n=target.name))
            return
        if self.denied("sight.edit"):
            return
        client = self.context.esri()

        def done(saved: SightTarget) -> None:
            self.targets = sorted([t for t in self.targets if t.id != saved.id] + [saved], key=lambda t: (t.name, t.id))
            self.target = saved
            self._fill_targets()
            self.status.setText(self.tr("対象「{n}」を保存").format(n=saved.name))

        self._write(self.tr("対象の保存"), lambda _t: save_target(client, s, target, None, old), done)

    def delete_target(self) -> None:
        t = self.target
        if t is None:
            return
        if not ask_no(self, self.tr("対象を削除"), self.tr("対象「{n}」を削除します。").format(n=t.name), yes=self.tr("削除")):
            return
        s = self.sight

        def removed(_out=None) -> None:
            self.targets = [x for x in self.targets if x.id != t.id]
            self.target = None
            if t.local:
                self._keep_local()
            self._fill_targets()
            self.status.setText(self.tr("対象「{n}」を削除").format(n=t.name))

        if t.local or s is None or s.targets is None:
            removed()
            return
        if self.denied("sight.edit"):
            return
        client = self.context.esri()
        self._write(self.tr("対象の削除"), lambda _t: delete_target(client, s, t), removed)

    # --- The satellites ------------------------------------------------------------------------

    def _visibility(self, visible: bool) -> None:
        if visible:
            self.load()
            self._sight_settings()
            self._draw_map()
        else:
            self.cancel()
            for button in (self.pick, self.draw_button):
                if button.isChecked():
                    button.setChecked(False)
            self.overlay.clear()
            self.canvas.refresh()
        self._hold_level()

    def _config_changed(self) -> None:
        self._targets_read = False
        if self.isVisible():
            self.load()
            self._sight_settings()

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
        if self._read_timer.isActive():
            self._read_timer.stop()
            self.read_buildings()
        if self.read_task is not None or (self._sky() and (self.window_task is not None or self.window_key != self._key(self.box()))):
            # The buildings or the window still coming: searched once they are.
            self._run_after = True
            if self.read_task is None and self.window_task is None:
                self._make_window()
            self.status.setText(self.tr("建物から窓を計算中。終わると撮像機会を探す"))
            return
        self._run_after = False
        box = self.window if self.window is not None else self.box()
        key = self.window_key
        if window_text(box) == "なし":
            self.status.setText(self.tr("窓がないため計算しない（開口部の高さ・点の高さ・遮蔽物を確認）"))
            return
        target_id = self.target.id if self.target is not None and not self.target.local else ""
        closed = self.opening is not None and self.opening.state == CLOSED
        lon_lat = self.lon_lat()
        self.start_now.refresh()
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
            self.result = {"box": box, "key": key, "lon_lat": lon_lat, "label": label, "sats": planned, "passes": passes,
                           "start": start, "end": end, "problems": problems, "target_id": target_id, "closed": closed}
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

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the passes listed drawn again in it (ui/docks.py)."""
        super().zone_changed()
        if self.result is not None:
            self._list()

    def _list(self) -> None:
        """The passes in the window in the list and on the chart; how many there were in the status."""
        self.model.removeRows(0, self.model.rowCount())
        self.shown = []
        result = self.result
        if result is None:
            self._pending = []
            self.chart.set_dots([])
            self._update_buttons()
            self._hold_level()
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
            row = [pass_time(op.time), sat, way, angle, f"{op.azimuth:.0f}°", squint_text(op, p.sat), depth_text(p.depth), p.sun or "—",
                   overlap_text(p.overlap)]
            items = [QStandardItem(v) for v in row]
            if p.overlap:
                items[OVERLAP_COLUMN].setToolTip(self.tr("点と同じ距離に、衛星に向いた建物の面（屋根・壁）がある。SAR では同じ画素に重なって写る"))
            if p.edge:
                items[3].setToolTip(self.tr("窓の縁から 1° 以内。軌道の誤差で外れることがある"))
            items[SQUINT_COLUMN].setToolTip(plain_tip(squint_title(op, p.sat)))
            self.model.appendRow(items)
        swings = squinting(result["sats"])
        self.table.setColumnHidden(SQUINT_COLUMN, not swings)
        self.table.setColumnHidden(OVERLAP_COLUMN, not any(p.overlap is not None for p in shown))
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
            text += self.tr("。真横でしか撮らない衛星では、開口部の向きによっては窓に入らない（前後に振れる衛星なら入ることがある）")
        overlapping = sum(1 for p in shown if p.overlap)
        if overlapping:
            text += self.tr("。SAR の {m} 回は点と同じ距離に建物の面が重なる（「重なり」の列）").format(m=overlapping)
        if result["problems"]:
            text += self.tr("。{p}").format(p="、".join(result["problems"]))
        if result.get("closed"):
            text = self.tr("開口部は「閉」（閉じていれば中は見えない）。") + text
        self.status.setText(text)
        self._chosen_changed()
        self._update_buttons()
        self._hold_level()

    def _hold_level(self) -> None:
        """The screen's 機密区分 up to that of the satellites whose passes are on the chart."""
        passes = self.result["passes"] if self.result is not None and self.isVisible() else ()
        classification.hold("見通し", (p.sat.level for p in passes))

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
        asks = asks_of(result["box"], result["label"], picks, result.get("target_id", ""))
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
        self._read_timer.stop()
        self._window_timer.stop()
        try:
            self.canvas.destinationCrsChanged.disconnect(self._draw_map)
        except (TypeError, RuntimeError):
            pass
        self.overlay.clear()
        map_tools.forget(self.canvas, self.map_tool)
        map_tools.forget(self.canvas, self.draw_tool)

