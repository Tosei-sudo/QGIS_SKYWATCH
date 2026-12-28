"""
「新しい地名」 (参考情報の取り込みの「地名の対応」, tsudo 2026-11-30: 「一致する
地名がないときに新規で作ったり…」): a named area for a text of the file
found nowhere, kept as a draft until 「取り込み」 saves it (the dry run writes
nothing). Its name is the text (a text of the 管理番号's form is its 管理番号,
the name typed), 用途 地名 at first, 種類 and カテゴリー if wanted, and its
shape: a circle around the points of the rows that write the text (1,000 m
beyond the farthest at first), drawn on the map (the window stays open) or
the feature selected in the current layer. Several texts at once: one area
each, by circles only (a text without points is left for one at a time).
The shape is shown on the map while the window is open. A new area is an
ordinary row of the named area layer: the 「組織」 tab edits it later.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.core import QgsGeometry, QgsVectorLayer, QgsWkbTypes
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton,
    QSpinBox, QVBoxLayout, QWidget,
)

from . import theme
from ..core import reference_import as ri
from ..core.named_areas import AREA_USES, USE_PLACE, OrgArea
from ..core.shapes import circle_around
from ..qgis_io import map_tools
from ..qgis_io.geometry import from_wgs84, shape_of, shape_rings, to_wgs84
from ..qgis_io.org_areas_io import geometry_of
from .catalog_overlay import DrawTool
from .docks import name_cancel, plain_label
from .fit import fit_text

#: The circle's margin beyond the farthest point at first (tsudo 2026-11-30: 推奨どおり), and its range (metres).
RADIUS_DEFAULT, RADIUS_MIN, RADIUS_MAX = 1000, 50, 500_000
#: How the shape is made.
CIRCLE, DRAWN, SELECTED = "circle", "drawn", "selected"
#: The note a new area keeps (the 「組織」 tab shows where it came from).
NOTE = "参考情報の取り込みで作成"


class NewAreaDialog(QDialog):
    """
    New areas for `lines` (ri.AreaLine, found nowhere): `chosen(drafts)` is
    told {line key: OrgArea draft} on 「作る」 (a modeless window: the map
    stays usable to draw).
    """

    def __init__(self, book, canvas, iface, lines: Sequence["ri.AreaLine"], chosen: Callable[[dict], None],
                 drafts: Optional[dict] = None, id_prefix: str = "", parent=None):
        super().__init__(parent)
        fit_text(self)
        self.book = book
        self.canvas = canvas
        self.iface = iface
        self.lines = list(lines)
        self.chosen_callback = chosen
        self.id_prefix = id_prefix
        self.single = len(self.lines) == 1
        self.rings: Optional[list] = None
        self.drawn_rings: Optional[list] = None
        self.selected_rings: Optional[list] = None
        self.setWindowTitle(self.tr("新しい地名"))
        main = QVBoxLayout(self)
        intro = plain_label(QLabel())
        intro.setWordWrap(True)
        if self.single:
            line = self.lines[0]
            intro.setText(self.tr("ファイルの書き方「{t}」（{n} 行）を新しい地名にします。保存は「取り込み」のときです。").format(
                t=line.text, n=len(line.rows)))
        else:
            intro.setText(self.tr("{n} つの書き方を、それぞれ新しい地名にします（名前は書き方のまま、形はそれぞれの地点のまわりの円）。"
                                  "保存は「取り込み」のときです。").format(n=len(self.lines)))
        main.addWidget(intro)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.name = QLineEdit()
        self.area_id = QLineEdit()
        self.area_id.setPlaceholderText(self.tr("空なら保存のときに自動で付番"))
        if self.single:
            form.addRow(self.tr("名前"), self.name)
            form.addRow(self.tr("管理番号"), self.area_id)
        self.use = QComboBox()
        for u in AREA_USES:
            self.use.addItem(u, u)
        self.use.setToolTip(self.tr("地名: 通報・観測記録の場所の名前にも使う。関心地域: 組織の関心地域だけ。両方: どちらにも"))
        form.addRow(self.tr("用途"), self.use)
        listed = book.list if book is not None else None
        fields = listed.fields if listed is not None else set()
        roles = book.settings.areas.fields if book is not None and book.settings is not None else {}
        # 種類: picked from the settings' list (namedAreas.kinds, tsudo 2026-12-05); no list, no row.
        self.kind = QComboBox()
        self.kind.addItem(self.tr("（なし）"), "")
        kinds = book.settings.kinds if book is not None and book.settings is not None else ()
        for k in kinds:
            self.kind.addItem(k.name, k.name)
            if k.en:
                self.kind.setItemData(self.kind.count() - 1, k.en, Qt.ItemDataRole.ToolTipRole)
        if roles.get("kind") in fields and kinds:
            form.addRow(self.tr("種類"), self.kind)
        self.category = QComboBox()
        self.category.addItem(self.tr("（なし）"), "")
        for c in (book.categories if book is not None else []):
            self.category.addItem(c.name or c.id, c.id)
        if roles.get("category") in fields and self.category.count() > 1:
            form.addRow(self.tr("カテゴリー"), self.category)
        main.addLayout(form)
        # The shape.
        shape = QWidget()
        box = QVBoxLayout(shape)
        box.setContentsMargins(0, 0, 0, 0)
        self.ways = QButtonGroup(self)
        circle_row = QHBoxLayout()
        self.circle = QRadioButton(self.tr("地点中心の円: 半径"))
        self.radius = QSpinBox()
        self.radius.setRange(RADIUS_MIN, RADIUS_MAX)
        self.radius.setSingleStep(100)
        self.radius.setSuffix(" m")
        self.radius.setGroupSeparatorShown(True)
        self.radius.setValue(RADIUS_DEFAULT)
        self.radius.valueChanged.connect(lambda _v: self._shape_changed())
        circle_row.addWidget(self.circle)
        circle_row.addWidget(self.radius)
        circle_row.addStretch(1)
        box.addLayout(circle_row)
        draw_row = QHBoxLayout()
        self.drawn = QRadioButton(self.tr("地図で描いた形"))
        self.draw_button = QPushButton(self.tr("地図で描く"))
        self.draw_button.setCheckable(True)
        self.draw_button.setToolTip(self.tr("地図で頂点をクリック、ダブルクリックか右クリックで確定。ドラッグなら四角（Esc でやり直し）"))
        self.draw_button.toggled.connect(self._draw_mode)
        draw_row.addWidget(self.drawn)
        draw_row.addWidget(self.draw_button)
        draw_row.addStretch(1)
        box.addLayout(draw_row)
        pick_row = QHBoxLayout()
        self.selected = QRadioButton(self.tr("選択した地物の形"))
        self.pick_button = QPushButton(self.tr("選択した地物から"))
        self.pick_button.setToolTip(self.tr("作業中のレイヤーで選んだ面の地物（行政界など）の形にする"))
        self.pick_button.clicked.connect(lambda _on=False: self.take_selection())
        pick_row.addWidget(self.selected)
        pick_row.addWidget(self.pick_button)
        pick_row.addStretch(1)
        box.addLayout(pick_row)
        for i, b in enumerate((self.circle, self.drawn, self.selected)):
            self.ways.addButton(b, i)
            b.toggled.connect(lambda on: self._shape_changed() if on else None)
        self.shape_text = plain_label(QLabel())
        self.shape_text.setWordWrap(True)
        box.addWidget(self.shape_text)
        form.addRow(self.tr("形"), shape)
        self.problem = plain_label(QLabel())
        self.problem.setWordWrap(True)
        theme.tint(self.problem, "color: #b91c1c;")
        main.addWidget(self.problem)
        self.buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        self.ok_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText(self.tr("作成（取り込みで保存）"))
        self.buttons.accepted.connect(self.make)
        self.buttons.rejected.connect(self.reject)
        main.addWidget(self.buttons)
        self.draw_tool = DrawTool(canvas, self._drawn)
        canvas.mapToolSet.connect(self._tool_changed)
        self.band = QgsRubberBand(canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        self.band.setStrokeColor(QColor("#16a34a"))
        self.band.setFillColor(QColor(22, 163, 74, 40))
        self.band.setWidth(2)
        self.band.setZValue(955)
        self.finished.connect(self._closed)
        with_points = [x for x in self.lines if x.points]
        self.circle.setEnabled(bool(with_points))
        self.radius.setEnabled(bool(with_points))
        if not with_points:
            self.circle.setToolTip(self.tr("ファイルのこの書き方の行に lon・lat なし"))
        for w in (self.drawn, self.draw_button, self.selected, self.pick_button):
            w.setEnabled(self.single)
            if not self.single:
                w.setToolTip(self.tr("描く・選ぶのは 1 つずつ（書き方を 1 つ選んで）"))
        self._fill(dict(drafts or {}))
        self.resize(480, 0)

    # ---- the values ----------------------------------------------------------------------------

    def _fill(self, drafts: dict) -> None:
        line = self.lines[0]
        draft = drafts.get(line.key) if self.single else None
        if draft is not None:
            self.name.setText(draft.name)
            self.area_id.setText(draft.id)
            self.use.setCurrentIndex(max(0, self.use.findData(draft.use)))
            self.kind.setCurrentIndex(max(0, self.kind.findData(draft.kind)))
            self.category.setCurrentIndex(max(0, self.category.findData(draft.category)))
            self.drawn_rings = draft.rings
            self.drawn.setChecked(True)
            self._shape_changed()
            return
        if self.single and ri.id_like(line.text, self.id_prefix):
            # 「NA-000099」 found nowhere: that 管理番号, the name typed.
            self.area_id.setText(line.text.strip())
        elif self.single:
            self.name.setText(line.text.strip())
        self.use.setCurrentIndex(max(0, self.use.findData(USE_PLACE)))
        (self.circle if self.circle.isEnabled() else self.drawn).setChecked(True)
        self._shape_changed()

    def way(self) -> str:
        return {0: CIRCLE, 1: DRAWN, 2: SELECTED}.get(self.ways.checkedId(), CIRCLE)

    def rings_of(self, line: "ri.AreaLine") -> Optional[list]:
        way = self.way()
        if way == CIRCLE:
            return circle_around(line.points, self.radius.value())
        return self.drawn_rings if way == DRAWN else self.selected_rings

    def _shape_changed(self) -> None:
        way = self.way()
        if way == CIRCLE:
            points = sum(len(x.points) for x in self.lines)
            text = self.tr("ファイルの地点 {n} 件を囲み、最も遠い地点から {r:,} m の円（あとで「組織」タブで直せます）").format(
                n=points, r=self.radius.value())
            missing = [x.text for x in self.lines if not x.points]
            if missing:
                text += "\n" + self.tr("地点のない書き方は作らない（1 つずつ描くか選ぶ）: {t}").format(t="、".join(missing[:5]))
        elif way == DRAWN:
            text = self.tr("描いた形") if self.drawn_rings else self.tr("「地図で描く」を押して地図に描く")
        else:
            text = self.tr("選んだ地物の形") if self.selected_rings else self.tr("作業中のレイヤーで面の地物を選んで「選択した地物から」")
        self.shape_text.setText(text)
        self._show()

    def _show(self) -> None:
        if self.band is None:
            return
        self.band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        crs = self.canvas.mapSettings().destinationCrs()
        for line in self.lines:
            rings = self.rings_of(line)
            g = geometry_of(OrgArea(rings=rings)) if rings else None
            if g is None:
                continue
            g = QgsGeometry(g)
            g.transform(from_wgs84(crs))
            self.band.addGeometry(g, None)

    # ---- drawing and picking -------------------------------------------------------------------

    def _draw_mode(self, on: bool) -> None:
        if on:
            self.drawn.setChecked(True)
            map_tools.take(self.canvas, self.draw_tool)
            self.problem.setText("")
        else:
            map_tools.give_back(self.canvas, self.draw_tool)

    def _tool_changed(self, new_tool, _old=None) -> None:
        if new_tool is not self.draw_tool and self.draw_button.isChecked():
            self.draw_button.blockSignals(True)
            self.draw_button.setChecked(False)
            self.draw_button.blockSignals(False)

    def _drawn(self, corners: list) -> None:
        self.drawn_rings = [[list(p) for p in corners] + [list(corners[0])]]
        self.draw_button.setChecked(False)
        self.drawn.setChecked(True)
        self._shape_changed()
        self.raise_()
        self.activateWindow()

    def take_selection(self) -> bool:
        layer = self.iface.activeLayer() if self.iface is not None else None
        if not isinstance(layer, QgsVectorLayer) or not layer.selectedFeatureCount():
            self.problem.setText(self.tr("作業中のレイヤーで面の地物を 1 つ選んでから"))
            return False
        feature = next(layer.getSelectedFeatures())
        shape = shape_of(feature.geometry(), to_wgs84(layer.crs()))
        if shape is None or not shape.polygons:
            self.problem.setText(self.tr("面（ポリゴン）の地物を選択"))
            return False
        self.selected_rings = shape_rings(shape)
        self.problem.setText("")
        self.selected.setChecked(True)
        self._shape_changed()
        return True

    # ---- making --------------------------------------------------------------------------------

    def drafts(self) -> tuple[dict, list[str]]:
        """The drafts by line key, and why some cannot be made."""
        out, problems = {}, []
        use, kind, category = self.use.currentData(), self.kind.currentData() or "", self.category.currentData() or ""
        note = NOTE + (self.tr("（形は地点のまわり {r:,} m）").format(r=self.radius.value()) if self.way() == CIRCLE else "")
        for line in self.lines:
            rings = self.rings_of(line)
            if not rings:
                if self.single or self.way() != CIRCLE:
                    problems.append(self.tr("形なし（{t}）").format(t=line.text))
                continue
            name = self.name.text().strip() if self.single else line.text.strip()
            if not name:
                problems.append(self.tr("名前が必要"))
                continue
            area_id = self.area_id.text().strip() if self.single else ""
            if area_id and any(c in area_id for c in " '\"\t"):
                problems.append(self.tr("管理番号に空白や引用符は使用不可"))
                continue
            if area_id and self.book is not None and self.book.find_id(area_id) is not None:
                problems.append(self.tr("管理番号「{i}」は使用中").format(i=area_id))
                continue
            out[line.key] = OrgArea(name=name, id=area_id, use=use, kind=kind, category=category, rings=rings, note=note)
        return out, problems

    def make(self) -> None:
        drafts, problems = self.drafts()
        if problems or not drafts:
            self.problem.setText("、".join(problems) or self.tr("作成可能な地名なし"))
            return
        self.chosen_callback(drafts)
        self.accept()

    def _closed(self, _result=None) -> None:
        try:
            self.canvas.mapToolSet.disconnect(self._tool_changed)
        except (TypeError, RuntimeError):
            pass
        map_tools.give_back(self.canvas, self.draw_tool)
        map_tools.forget(self.canvas, self.draw_tool)
        for item in (self.band, getattr(self.draw_tool, "band", None), getattr(self.draw_tool, "corners", None)):
            try:
                scene = item.scene() if item is not None else None
                if scene is not None:
                    scene.removeItem(item)
            except RuntimeError:
                pass
        self.band = None
