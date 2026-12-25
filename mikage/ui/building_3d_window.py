"""
「立体の編集」 (tsudo 2026-11-30: 「じゃおすすめで」 → 数値で形を作る＋つまんで直す;
the card 「別ウィンドウ＋読むタブ」): a window of its own, opened from the 「建物」
dock for the building chosen there, so that there is room to turn the shape
and take its handles (a dock is too narrow for that).

Left, the shape (ui/building_view.py) with its handles: the ridge, the eaves,
the way the ridge runs and the doors and windows (a double click on a wall
adds a door). Right, the numbers: the roof's shape, the ridge's and the
eaves' heights, the way the ridge runs (empty: along the outline's long
side), the levels, the openings (kind, width, bottom, top, open or shut),
what it was seen on, and 保存 / 元に戻す. Taking a handle changes the number,
changing a number the shape (core/building_3d.Model).

保存 writes the ledger, its change rows, the openings and the 3D
(core/building_3d.save_model); a building whose 3D was made elsewhere
(ArcGIS Pro, the OSM import) is asked about first: 「置き換えて保存」 or
「台帳の高さだけ保存」. The window stays open beside the map; choosing another
building in the dock asks about changes not saved, then shows that one.
"""
from __future__ import annotations

import math
from typing import Optional

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QPointF, QSize, Qt
from qgis.PyQt.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QTableWidget, QToolButton, QVBoxLayout, QWidget,
)

from ..qgis_io.closing import delete_later
from . import theme
from ..core import building_3d as b3
from ..core import building_shape as bs
from ..core import buildings as bl
from ..qgis_io.tasks import run_task
from .building_view import BuildingView
from .docks import CANCEL, ask_no, plain_label, plain_tip

TITLE = "立体の編集"
#: The roofs in the order of their buttons.
ROOFS = ("flat", "gabled", "hipped", "pyramidal", "skillion", "round")
#: Each roof's picture (34 × 22): its lines as points.
PICTURES = {
    "flat": [[(4, 18), (4, 9), (30, 9), (30, 18)], [(3, 9), (31, 9)]],
    "gabled": [[(4, 18), (4, 11), (17, 4), (30, 11), (30, 18)]],
    "hipped": [[(4, 18), (4, 11), (11, 5), (23, 5), (30, 11), (30, 18)], [(11, 5), (9, 11)], [(23, 5), (25, 11)], [(9, 11), (25, 11)]],
    "pyramidal": [[(4, 18), (4, 11), (17, 3), (30, 11), (30, 18)], [(17, 3), (17, 11)], [(4, 11), (30, 11)]],
    "skillion": [[(4, 18), (4, 5), (30, 11), (30, 18)]],
    "round": [[(4, 18), (4, 12)] + [(17 - 13 * math.cos(math.pi * k / 12), 12 - 9 * math.sin(math.pi * k / 12)) for k in range(13)]
              + [(30, 18)]],
}
#: The openings' columns and their widths (0: the rest).
OPENING_COLUMNS = ("種類", "幅 m", "下端 m", "上端 m", "開閉", "")
COLUMN_WIDTHS = (0, 64, 64, 64, 64, 30)
#: The right column's width (px).
PANEL_WIDTH = 450


def roof_icon(roof: str, color: QColor) -> QIcon:
    pixmap = QPixmap(68, 44)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(2, 2)
    painter.setPen(QPen(color, 1.4))
    for line in PICTURES[roof]:
        path = QPainterPath(QPointF(*line[0]))
        for p in line[1:]:
            path.lineTo(QPointF(*p))
        painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


class Building3DWindow(QWidget):
    """「立体の編集」 for one building at a time (the dock's chosen one)."""

    def __init__(self, dock, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.dock = dock
        self.setObjectName("SatObsBuilding3D")
        self.setWindowTitle(self.tr(TITLE))
        self.resize(1100, 700)
        self.model: Optional[b3.Model] = None
        self.initial: Optional[b3.Model] = None
        self.made: Optional[bs.Made] = None
        #: The building's rows in TBL_BUILDING_3D (as read).
        self.rows: list = []
        #: The save running, and the reading of a building's openings and 3D.
        self.task = None
        self.read_task = None
        self.loading: str = ""

        top = QVBoxLayout(self)
        self.banner = plain_label(QLabel())
        self.banner.setWordWrap(True)
        theme.tint(self.banner, "QLabel { background: #fff4df; color: #6b4300; padding: 6px 8px; border: 1px solid #f0d39a; }")
        self.banner.hide()
        top.addWidget(self.banner)
        body = QHBoxLayout()
        top.addLayout(body, 1)

        left = QVBoxLayout()
        self.view = BuildingView(editable=True)
        self.view.setMinimumSize(420, 360)
        self.view.edited.connect(self._view_edited)
        self.view.add_requested.connect(self.add_opening)
        left.addWidget(self.view, 1)
        looks = QHBoxLayout()
        for kind, text in (("top", "上から"), ("side", "横から"), ("oblique", "斜め")):
            b = QPushButton(self.tr(text))
            b.clicked.connect(lambda _on=False, kind=kind: self.view.look(kind))
            looks.addWidget(b)
        looks.addStretch(1)
        left.addLayout(looks)
        hint = QLabel(self.tr("ドラッグ: 回転　ホイール: 拡大・縮小　右ドラッグ・Shift＋ドラッグ: 移動　"
                              "オレンジの丸と四角: ドラッグで変形　壁をダブルクリック: 開口部を追加"))
        hint.setWordWrap(True)
        theme.tint(hint, "color: palette(mid);")
        left.addWidget(hint)
        body.addLayout(left, 1)

        panel = QWidget()
        fields = QVBoxLayout(panel)
        fields.setContentsMargins(0, 0, 6, 0)
        roofs = QGroupBox(self.tr("屋根の形"))
        row = QGridLayout(roofs)
        row.setSpacing(2)
        self.roof_group = QButtonGroup(self)
        self.roof_group.setExclusive(True)
        self.roof_buttons: dict[str, QToolButton] = {}
        ink = self.palette().windowText().color()
        for roof in ROOFS:
            b = QToolButton()
            b.setText(self.tr(bs.ROOF_NAMES[roof]))
            b.setIcon(roof_icon(roof, ink))
            b.setIconSize(QSize(34, 22))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            b.clicked.connect(lambda _on=False, roof=roof: self.set_roof(roof))
            self.roof_group.addButton(b)
            self.roof_buttons[roof] = b
            k = len(self.roof_buttons) - 1
            row.addWidget(b, k // 3, k % 3)
        fields.addWidget(roofs)

        form = QFormLayout()
        self.ridge = QDoubleSpinBox()
        self.ridge.setRange(b3.LOWEST, b3.HIGHEST)
        self.ridge.setDecimals(1)
        self.ridge.setSingleStep(0.1)
        self.ridge.setKeyboardTracking(False)
        self.ridge.valueChanged.connect(self._ridge_typed)
        form.addRow(self.tr("棟の高さ（m）"), self.ridge)
        self.shadow_button = QPushButton()
        self.shadow_button.setFlat(True)
        theme.tint(self.shadow_button, "QPushButton { text-align: left; color: palette(link); text-decoration: underline; }")
        self.shadow_button.clicked.connect(self.from_shadow)
        form.addRow("", self.shadow_button)
        self.eave = QDoubleSpinBox()
        self.eave.setRange(0.5, b3.HIGHEST)
        self.eave.setDecimals(1)
        self.eave.setSingleStep(0.1)
        self.eave.setKeyboardTracking(False)
        self.eave.valueChanged.connect(self._eave_typed)
        form.addRow(self.tr("軒の高さ（m）"), self.eave)
        way = QHBoxLayout()
        self.direction = QSpinBox()
        self.direction.setRange(-1, 359)
        self.direction.setKeyboardTracking(False)
        self.direction.setSpecialValueText(self.tr("自動"))
        self.direction.setToolTip(self.tr("棟の向き（北から時計回りの度）。片流れは低いほうの向き。自動は外形を囲む長方形の長い辺に沿う"))
        self.direction.valueChanged.connect(self._direction_typed)
        self.auto_button = QPushButton(self.tr("自動"))
        self.auto_button.clicked.connect(lambda: self.direction.setValue(-1))
        way.addWidget(self.direction, 1)
        way.addWidget(self.auto_button)
        form.addRow(self.tr("棟の向き（°）"), way)
        self.levels = QSpinBox()
        self.levels.setRange(-1, 300)
        self.levels.setSpecialValueText(self.tr("空"))
        self.levels.setKeyboardTracking(False)
        self.levels.valueChanged.connect(self._levels_typed)
        form.addRow(self.tr("階数"), self.levels)
        fields.addLayout(form)

        openings = QGroupBox(self.tr("開口部（扉・窓）"))
        ol = QVBoxLayout(openings)
        self.table = QTableWidget(0, len(OPENING_COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in OPENING_COLUMNS])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for j, width in enumerate(COLUMN_WIDTHS):
            if width:
                self.table.setColumnWidth(j, width)
        self.table.setMinimumHeight(96)
        self.table.itemSelectionChanged.connect(self._row_chosen)
        ol.addWidget(self.table)
        add_row = QHBoxLayout()
        self.add_button = QPushButton(self.tr("開口部を追加"))
        self.add_button.setToolTip(self.tr("表示中の壁の中央に扉を追加（壁のダブルクリックでもその場所に追加）"))
        self.add_button.clicked.connect(lambda: self.add_opening(self.view.facing_edge(), 0.5))
        add_row.addWidget(self.add_button)
        self.opening_hint = QLabel()
        theme.tint(self.opening_hint, "color: palette(mid);")
        add_row.addWidget(self.opening_hint, 1)
        ol.addLayout(add_row)
        fields.addWidget(openings, 1)

        fields.addWidget(QLabel(self.tr("確認の根拠（変更の記録に残る）")))
        self.source = QLineEdit()
        self.source.setPlaceholderText(self.tr("例: 画像 ID（影の長さ）・図面・現地の報告"))
        fields.addWidget(self.source)
        scroll = QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        # Under the fields, always in view: what the shape is, the notes, 保存 and what came of it.
        right = QWidget()
        right.setFixedWidth(PANEL_WIDTH)
        column = QVBoxLayout(right)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(scroll, 1)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        self.notes = plain_label(QLabel())
        self.notes.setWordWrap(True)
        theme.tint(self.notes, "color: #b45309;")
        column.addWidget(self.notes)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.revert_button = QPushButton(self.tr("元に戻す"))
        self.revert_button.clicked.connect(self.revert)
        self.save_button = QPushButton(self.tr("保存"))
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(lambda: self.save())
        buttons.addWidget(self.revert_button)
        buttons.addWidget(self.save_button)
        column.addLayout(buttons)
        self.result = plain_label(QLabel())
        self.result.setWordWrap(True)
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.result)
        body.addWidget(right)
        self._enable(False)

    # ---- opening a building --------------------------------------------------------------------

    @property
    def building(self) -> Optional[bl.LedgerBuilding]:
        return self.model.building if self.model is not None else None

    def dirty(self) -> bool:
        return self.model is not None and self.initial is not None and bool(self.model.differences(self.initial))

    def open_building(self, building: bl.LedgerBuilding, ask: bool = True) -> bool:
        """Shows a building (its openings and 3D read first when the dock has not); False when the changes not saved were kept."""
        if self.model is not None and self.model.building.id == building.id and not self.loading:
            self.show()
            self.raise_()
            self.activateWindow()
            return True
        if ask and self.dirty() and not ask_no(self, self.tr(TITLE), self.tr("「{b}」の未保存の変更を破棄して「{n}」を開く").format(
                b=self.model.building.label, n=building.label), yes=self.tr("破棄して開く")):
            return False
        self.loading = building.id
        self.setWindowTitle(self.tr("立体の編集 — {b}（{i}）").format(b=building.label, i=building.id))
        self.result.setText("")
        self.show()
        self.raise_()
        openings, rows = self.dock.openings.get(building.id), self.dock.three_d.get(building.id)
        if openings is not None and rows is not None:
            self._opened(building, openings, rows)
            return True
        self.status.setText(self.tr("開口部と 3D を読み込み中…"))
        self._enable(False)
        s, client = self.dock.settings, self.dock.context.esri()

        def work(_task):
            return (bl.load_openings_of(client, s, building.id), b3.load_3d(client, s, building.id, building.centre))

        def done(result) -> None:
            if self.loading == building.id:
                self._opened(building, *result)

        def failed(message: str) -> None:
            if self.loading == building.id:
                self._opened(building, [], [])
                self.result.setText(self.tr("開口部と 3D を読めなかった（開口部なしで開いた）: {m}").format(m=message))

        self.read_task = run_task(self.tr("立体の読み込み"), work, done, failed, hidden=True)
        return True

    def _opened(self, building: bl.LedgerBuilding, openings, rows) -> None:
        self.loading = ""
        self.read_task = None
        self.rows = list(rows)
        model = b3.model_of(building, openings, self.rows)
        if model is None:
            self.model = self.initial = None
            self.view.set_model(None, None)
            self.status.setText(self.tr("「{b}」には外形なし（建物ドックで外形を描く）").format(b=building.label))
            self._enable(False)
            return
        self.model, self.initial = model, model.copy()
        self.view.selected = model.openings[0].id if model.openings else None
        if model.openings:
            # Turned to see the first door or window from the side it opens to.
            _p, _q, _length, _e, n = model.wall(model.openings[0].edge)
            self.view.yaw = math.degrees(math.atan2(-n[0], -n[1])) - 30
        self._enable(True)
        self.refresh(fit=True, rows=True)

    def pro_rows(self) -> list:
        """The building's 3D rows made elsewhere (ArcGIS Pro, the OSM import): saving replaces them."""
        return [r for r in self.rows if not r.ours]

    def _enable(self, on: bool) -> None:
        for w in (self.ridge, self.eave, self.direction, self.auto_button, self.levels, self.table, self.add_button, self.source,
                  self.save_button, self.revert_button, *self.roof_buttons.values()):
            w.setEnabled(on)

    # ---- showing -------------------------------------------------------------------------------

    def refresh(self, fit: bool = False, rows: bool = False) -> None:
        m = self.model
        if m is None:
            return
        self.made = made = m.made()
        self.view.set_model(m, made, fit)
        for w in (self.ridge, self.eave, self.direction, self.levels):
            w.blockSignals(True)
        self.roof_buttons[m.roof].setChecked(True)
        if not self.ridge.hasFocus():
            self.ridge.setValue(m.height)
        if not self.eave.hasFocus():
            self.eave.setValue(m.eave_used)
        self.eave.setEnabled(m.roof != "flat")
        directed = m.directed and made.frame is not None
        self.direction.setEnabled(m.directed)
        self.auto_button.setEnabled(m.directed and m.direction is not None)
        auto = m.auto_direction(made)
        self.direction.setSpecialValueText(self.tr("自動（{a}°）").format(a=round(auto) % 360) if directed and auto is not None
                                           else self.tr("自動"))
        if not self.direction.hasFocus():
            self.direction.setValue(-1 if m.direction is None else int(round(m.direction)) % 360)
        self.levels.setValue(-1 if m.levels is None else m.levels)
        for w in (self.ridge, self.eave, self.direction, self.levels):
            w.blockSignals(False)
        shadow = self.dock.shadow_height()
        self.shadow_button.setVisible(shadow is not None)
        if shadow is not None:
            self.shadow_button.setText(self.tr("「影から高さ」で測った {h:.1f} m を入れる").format(h=shadow[0]))
        if rows:
            self._fill_openings()
        else:
            self._sync_openings()
        pro = self.pro_rows()
        self.banner.setVisible(bool(pro))
        if pro:
            self.banner.setText(self.tr("この建物には 3D の表に別に作った立体があります（出典: {s}）。数値で保存すると、その立体を置き換えます"
                                        "（保存の前に聞きます）。置き換えなければ、台帳の高さだけを保存できます。")
                                .format(s="・".join(dict.fromkeys(r.source or self.tr("出典なし") for r in pro))))
        source = self.tr("形状の出典: 数値") + (self.tr("（保存すると 3D の表の立体を置き換える）") if pro else "")
        changed = m.differences(self.initial) if self.initial is not None else []
        self.status.setText(self.tr("LOD {lod}　{s}").format(lod=made.lod, s=source)
                            + (self.tr("　変更: {c}").format(c="・".join(self.tr(c) for c in changed)) if changed else ""))
        notes = list(made.notes)
        if m.off_wall:
            notes.append(self.tr("壁にない開口部 {n} 件はそのまま（外形の壁から 1 m 以上離れている）").format(n=len(m.off_wall)))
        self.notes.setText("。".join(notes))
        self.notes.setVisible(bool(notes))
        self.opening_hint.setText(self.tr("行を選択すると図で強調") if m.openings else self.tr("壁のダブルクリックでも追加"))

    def _fill_openings(self) -> None:
        m = self.model
        self.table.blockSignals(True)
        self.table.setRowCount(len(m.openings))
        for i, o in enumerate(m.openings):
            kind = QComboBox()
            kind.addItems(list(b3.KINDS))
            kind.setCurrentText(o.kind)
            kind.currentTextChanged.connect(lambda t, oid=o.id: self._opening_typed(oid, "kind", t))
            self.table.setCellWidget(i, 0, kind)
            for j, (attr, lo) in enumerate((("width", 0.5), ("bottom", 0.0), ("top", 0.3)), start=1):
                spin = QDoubleSpinBox()
                spin.setDecimals(1)
                spin.setSingleStep(0.1)
                spin.setRange(lo, b3.HIGHEST)
                spin.setKeyboardTracking(False)
                spin.setValue(getattr(o, attr))
                spin.valueChanged.connect(lambda v, oid=o.id, attr=attr: self._opening_typed(oid, attr, v))
                self.table.setCellWidget(i, j, spin)
            state = QComboBox()
            state.addItems(list(b3.STATES))
            state.setCurrentText(o.state)
            state.currentTextChanged.connect(lambda t, oid=o.id: self._opening_typed(oid, "state", t))
            self.table.setCellWidget(i, 4, state)
            drop = QToolButton()
            drop.setText("×")
            drop.setToolTip(self.tr("この開口部を消す（保存で開口部の表から削除）"))
            drop.clicked.connect(lambda _on=False, oid=o.id: self.remove_opening(oid))
            self.table.setCellWidget(i, 5, drop)
        self.table.blockSignals(False)
        self._select_row()

    def _sync_openings(self) -> None:
        """The table's values as the model's (a handle dragged), without making its rows again."""
        m = self.model
        if self.table.rowCount() != len(m.openings):
            self._fill_openings()
            return
        for i, o in enumerate(m.openings):
            for j, attr in ((1, "width"), (2, "bottom"), (3, "top")):
                spin = self.table.cellWidget(i, j)
                if spin is not None and not spin.hasFocus() and abs(spin.value() - getattr(o, attr)) > 1e-6:
                    spin.blockSignals(True)
                    spin.setValue(getattr(o, attr))
                    spin.blockSignals(False)
        self._select_row()

    def _select_row(self) -> None:
        m = self.model
        ids = [o.id for o in m.openings]
        if self.view.selected in ids:
            r = ids.index(self.view.selected)
            if not self.table.selectionModel().isRowSelected(r, self.table.rootIndex()):
                self.table.blockSignals(True)
                self.table.selectRow(r)
                self.table.blockSignals(False)

    # ---- editing -------------------------------------------------------------------------------

    def set_roof(self, roof: str) -> None:
        if self.model is None:
            return
        self.model.set_roof(roof)
        self.refresh()

    def _ridge_typed(self, v: float) -> None:
        if self.model is not None:
            self.model.set_height(v)
            self.model.height_source = ""
            self.refresh()

    def _eave_typed(self, v: float) -> None:
        if self.model is not None:
            self.model.set_eave(v)
            self.refresh()

    def _direction_typed(self, v: int) -> None:
        if self.model is not None:
            self.model.direction = None if v < 0 else float(v)
            self.refresh()

    def _levels_typed(self, v: int) -> None:
        if self.model is not None:
            self.model.levels = None if v < 0 else int(v)
            self.refresh()

    def from_shadow(self) -> None:
        """「影から高さ」's last height as the ridge (HEIGHT_SOURCE 判読（影の長さ）; the image it was on as what it was seen on)."""
        shadow = self.dock.shadow_height()
        if self.model is None or shadow is None:
            return
        self.model.set_height(round(shadow[0], 1))
        self.model.height_source = b3.SHADOW_SOURCE
        if not self.source.text().strip():
            self.source.setText(self.tr("{i}（影の長さ）").format(i=shadow[1]) if shadow[1] else self.tr("影の長さ"))
        self.refresh()

    def _view_edited(self, kind: str) -> None:
        if self.model is None:
            return
        if kind == "select":
            self._select_row()
            return
        if kind == "drag" and self.view.drag and self.view.drag.get("h", {}).get("key") == "ridge":
            # The ridge taken by hand: no longer the shadow's.
            self.model.height_source = ""
        self.refresh()

    def _row_chosen(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if self.model is None or not rows:
            return
        r = rows[0].row()
        if 0 <= r < len(self.model.openings):
            self.view.selected = self.model.openings[r].id
            self.view.update()

    def _opening_typed(self, opening_id: str, attr: str, value) -> None:
        o = self.model.find(opening_id) if self.model is not None else None
        if o is None:
            return
        if attr in ("kind", "state"):
            setattr(o, attr, value)
        elif attr == "width":
            _p, _q, length, _e, _n = self.model.wall(o.edge)
            o.width = min(max(0.5, value), max(0.5, length - 0.2))
            half = o.width / 2 / length
            o.t = min(max(o.t, half), 1 - half)
        elif attr == "bottom":
            o.bottom = min(max(0.0, value), o.top - 0.3)
        elif attr == "top":
            o.top = max(value, o.bottom + 0.3)
        self.view.selected = opening_id
        self.refresh()

    def add_opening(self, edge: int, t: float) -> None:
        if self.model is None:
            return
        o = self.model.add_opening(edge, t)
        self.view.selected = o.id
        self.refresh(rows=True)

    def remove_opening(self, opening_id: str) -> None:
        if self.model is None:
            return
        self.model.remove_opening(opening_id)
        if self.view.selected == opening_id:
            self.view.selected = self.model.openings[0].id if self.model.openings else None
        self.refresh(rows=True)

    def revert(self) -> None:
        """「元に戻す」: the values as last read or saved."""
        if self.initial is None:
            return
        self.model = self.initial.copy()
        self.view.selected = self.model.openings[0].id if self.model.openings else None
        self.result.setText("")
        self.refresh(rows=True)

    # ---- saving --------------------------------------------------------------------------------

    def ask_replace(self) -> Optional[bool]:
        """A 3D made elsewhere: True to replace it, False for the ledger's heights alone, None to stop."""
        pro = self.pro_rows()
        box = QMessageBox(QMessageBox.Icon.Question, self.tr(TITLE), plain_tip(self.tr(
            "「{b}」には 3D の表に別に作った立体があります（出典: {s}）。数値で保存すると、その立体を数値から作った形に置き換えます。"
            "置き換えなければ、台帳の高さ（棟・軒・階数）と開口部のみを保存します（見通しはその立体の軒と屋根を台帳の高さに上げ下げする）。")
            .format(b=self.model.building.label, s="・".join(dict.fromkeys(r.source or self.tr("出典なし") for r in pro)))), parent=self)
        replace_button = box.addButton(self.tr("置き換えて保存"), QMessageBox.ButtonRole.AcceptRole)
        heights = box.addButton(self.tr("台帳の高さのみ保存"), QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton(CANCEL, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        self._box = box
        box.exec()
        clicked = box.clickedButton()
        return True if clicked is replace_button else False if clicked is heights else None

    def save(self, heights_only: Optional[bool] = None) -> bool:
        """「保存」 (in a task); `heights_only` given: not asked (a 3D made elsewhere replaced unless True). False when nothing started."""
        m, s = self.model, self.dock.settings
        if m is None or s is None or self.task is not None or self.dock.denied(bl.EDIT):
            return False
        problems = bl.check_building(b3.ledger_value(m))
        if problems:
            self.result.setText(self.tr("保存不可: {p}").format(p="・".join(problems)))
            return False
        pro = self.pro_rows()
        if not m.differences(self.initial) and not (pro and heights_only is False):
            self.result.setText(self.tr("変更なし（保存しない）"))
            return False
        if heights_only is None:
            heights_only = False
            if pro:
                choice = self.ask_replace()
                if choice is None:
                    return False
                heights_only = not choice
        source = self.source.text().strip()
        client = self.dock.context.esri()
        model, initial = m.copy(), self.initial.copy()
        self._enable(False)
        self.result.setText(self.tr("保存中…"))

        def done(saved: b3.ShapeSaved) -> None:
            self.task = None
            if sip.isdeleted(self):
                return
            self.dock.shape_saved(saved)
            if self.building is None or self.building.id != saved.building.id:
                return  # another building opened meanwhile
            after = saved.model
            if heights_only:
                # The ledger keeps its roof: the window too.
                after.roof = bs.shape_key(saved.building.roof_shape) or "flat"
                after.direction = saved.building.roof_direction if after.directed else None
            if saved.wrote_3d:
                self.rows = [b3.ThreeDRow(None, saved.building.id, after.made().lod, saved.building.base, b3.MIKAGE_SOURCE)]
            self.model, self.initial = after.copy(), after.copy()
            self.model.removed = []
            self._enable(True)
            self.refresh(rows=True)
            self.result.setText(saved.text())

        def failed(message: str) -> None:
            self.task = None
            if sip.isdeleted(self):
                return
            self._enable(True)
            self.result.setText(self.tr("保存に失敗: {m}").format(m=message))

        self.task = run_task(self.tr("立体の保存"), lambda _t: b3.save_model(client, s, model, initial, source, "", heights_only),
                             done, failed)
        return True

    # ---- closing -------------------------------------------------------------------------------

    def close_down(self) -> None:
        """The plugin unloaded: closed without asking (changes not saved are lost)."""
        self.initial = None
        self.close()
        delete_later(self)

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if self.dirty() and not ask_no(self, self.tr(TITLE), self.tr("「{b}」の未保存の変更を破棄して閉じる").format(
                b=self.model.building.label), yes=self.tr("破棄して閉じる")):
            event.ignore()
            return
        # Opened again: read again.
        self.model = self.initial = None
        self.loading = ""
        super().closeEvent(event)
