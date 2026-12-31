"""
「共有の関心地域の取り込み」 (core/area_import.py; tsudo 2026-12-07): a vector file (Shapefile, GeoJSON,
KML, GeoPackage …; a file of several layers: one chosen) or a layer of the project, each item's
column (guessed from the names) and the values for new areas, a dry run (試行) that shows what each
area becomes (新規・更新・変更なし・取り込み不可, with notes; a tick each), then the import into the
named area layer, undone with 「今回の取り込みを取り消し」 until the window is closed.
"""
from __future__ import annotations

import os
from typing import Optional

from qgis.core import QgsVectorLayer
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core import area_import as ai
from ..core.named_areas import AREA_USES, USE_INTEREST, category_tree
from ..qgis_io import area_import_io as aio
from .docks import ask_no, plain_label
from .fit import fit_text

try:
    from qgis.core import QgsMapLayerProxyModel
    _SHAPES = QgsMapLayerProxyModel.Filter.HasGeometry
except AttributeError:  # older bindings: the enum unscoped
    _SHAPES = QgsMapLayerProxyModel.HasGeometry

#: Lines of the dry run shown (all are imported).
SHOWN = 2000
COLOURS = {ai.NEW: "#15803d", ai.UPDATE: "#b45309", ai.SAME: "#64748b", ai.ERROR: "#b91c1c"}
NOTE_COLOUR = "#b45309"
NOT_USED = "（使用しない）"
#: The items on the left (a column only) and on the right (a column, or a value for every new area).
LEFT = ("name", "kana", "alias", "id", "nameEn", "parent", "priority", "color", "active", "note")
RIGHT = ("use", "kind", "category", "country", "ownerGroup")
TIPS = {
    "name": "新しい地域には必須",
    "id": "管理番号が既存の地域と同じ行は、その地域を更新（列に値のある項目のみ）。管理番号のない行は新しい地域（保存時に自動で付番）",
    "parent": "上位の地域の管理番号か名前（このファイル内の地域の名前も可）",
    "use": "地名・関心地域・両方",
    "kind": "設定の種類の一覧にある名前",
    "category": "カテゴリーの ID か名前",
    "country": "国コードか国名",
    "active": "1/0・有効/停止",
    "color": "#rrggbb",
}


class AreaImportDialog(QDialog):
    """The window: `panel` is the 「共有」 tab (its book, its teams, its port to 撮像依頼)."""

    def __init__(self, panel, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.panel = panel
        self.book = panel.book
        self.setWindowTitle(self.tr("共有の関心地域の取り込み"))
        self.resize(980, 900)
        self.file_path = ""
        self.file_layers: list[tuple[str, QgsVectorLayer]] = []
        self.columns: list[str] = []
        self.rows: list[ai.SourceRow] = []
        self.total = 0
        self.source_name = ""
        self.combos: dict[str, QComboBox] = {}
        self.defaults: dict[str, QComboBox] = {}
        self.plan: Optional[ai.ImportPlan] = None
        #: The ticks changed by hand (line key → ticked).
        self.ticks: dict[str, bool] = {}
        #: What the last import did (「今回の取り込みを取り消し」 undoes it), None after it was undone.
        self.result: Optional[ai.ImportResult] = None
        self._running = False

        main = QVBoxLayout(self)
        self.target = plain_label(QLabel())
        self.target.setWordWrap(True)
        main.addWidget(self.target)

        source = QGroupBox(self.tr("取り込み元"))
        sl = QVBoxLayout(source)
        file_row = QHBoxLayout()
        self.from_file = QRadioButton(self.tr("ファイル（Shapefile・GeoJSON・KML・GeoPackage など）"))
        self.from_file.setChecked(True)
        self.file_label = plain_label(QLabel(self.tr("（未選択）")))
        self.file_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        choose = QPushButton(self.tr("参照"))
        choose.setAutoDefault(False)
        choose.clicked.connect(lambda: self.choose_file())
        file_row.addWidget(self.from_file)
        file_row.addWidget(self.file_label, 1)
        file_row.addWidget(choose)
        sl.addLayout(file_row)
        sub_row = QHBoxLayout()
        sub_row.addSpacing(24)
        self.sublayer_title = QLabel(self.tr("レイヤー"))
        self.sublayer = QComboBox()
        self.sublayer.currentIndexChanged.connect(lambda _i: self._source_changed())
        sub_row.addWidget(self.sublayer_title)
        sub_row.addWidget(self.sublayer, 1)
        sl.addLayout(sub_row)
        layer_row = QHBoxLayout()
        self.from_layer = QRadioButton(self.tr("プロジェクトのレイヤー"))
        self.layer_select = QgsMapLayerComboBox()
        self.layer_select.setFilters(_SHAPES)
        self.layer_select.setAllowEmptyLayer(True)
        self.layer_select.setLayer(None)
        self.layer_select.layerChanged.connect(lambda _l: self._layer_chosen())
        self.selected_only = QCheckBox(self.tr("選択した地物のみ"))
        self.selected_only.toggled.connect(lambda _on: self.from_layer.isChecked() and self._source_changed())
        layer_row.addWidget(self.from_layer)
        layer_row.addWidget(self.layer_select, 1)
        layer_row.addWidget(self.selected_only)
        sl.addLayout(layer_row)
        self.source_note = plain_label(QLabel())
        self.source_note.setWordWrap(True)
        sl.addWidget(self.source_note)
        self.from_layer.toggled.connect(lambda _on: self._source_changed())
        main.addWidget(source)

        columns = QGroupBox(self.tr("列の対応（列名から推定。異なる場合は選択し直す）"))
        cl = QHBoxLayout(columns)
        self.left, self.right = QGridLayout(), QGridLayout()
        self.left.setColumnStretch(1, 1)
        self.left.setColumnStretch(3, 1)
        self.right.setColumnStretch(1, 1)
        self.right.setColumnStretch(2, 1)
        self.right.addWidget(plain_label(QLabel(self.tr("列"))), 0, 1)
        new_head = plain_label(QLabel(self.tr("新しい地域に設定する値")))
        new_head.setToolTip(self.tr("列なし（使用しない）か空の行に設定する、新しい地域の値。更新する地域には適用しない"))
        self.right.addWidget(new_head, 0, 2)
        self.labels: dict[str, QLabel] = {}
        half = (len(LEFT) + 1) // 2  # (two columns: the window keeps room for the dry run's table)
        self.left.addWidget(plain_label(QLabel()), 0, 0)
        for i, role in enumerate(LEFT):
            self._item_row(self.left, 1 + i % half, role, i // half)
        for i, role in enumerate(RIGHT, 1):
            self._item_row(self.right, i, role)
            self.defaults[role] = d = QComboBox()
            d.currentIndexChanged.connect(lambda _i: self._invalidate())
            self.right.addWidget(d, i, 2)
        self.right.setRowStretch(len(RIGHT) + 1, 1)
        self.left.setRowStretch(half + 1, 1)
        cl.addLayout(self.left, 3)
        cl.addSpacing(16)
        cl.addLayout(self.right, 2)
        main.addWidget(columns)

        how = QGroupBox(self.tr("取り込み方法"))
        hl = QVBoxLayout(how)
        self.join_parts = QCheckBox(self.tr("同じ管理番号（なければ同じ名前）の地物は、1 つの地域の部分にまとめる"))
        self.join_parts.setChecked(True)
        self.join_parts.toggled.connect(lambda _on: self._invalidate())
        hl.addWidget(self.join_parts)
        point_row = QHBoxLayout()
        self.points = QCheckBox(self.tr("点は半径"))
        self.points.toggled.connect(lambda _on: self._invalidate())
        self.radius = QDoubleSpinBox()
        self.radius.setRange(10, 100000)
        self.radius.setDecimals(0)
        self.radius.setSingleStep(100)
        self.radius.setValue(ai.POINT_RADIUS)
        self.radius.setSuffix(" m")
        self.radius.valueChanged.connect(lambda _v: self.points.isChecked() and self._invalidate())
        point_row.addWidget(self.points)
        point_row.addWidget(self.radius)
        point_row.addWidget(plain_label(QLabel(self.tr("の円として取り込む（オフの場合、点は取り込まない。線は常に取り込まない）"))), 1)
        hl.addLayout(point_row)
        self.keep_shapes = QCheckBox(self.tr("既存の地域の形は変えない（属性のみ更新）"))
        self.keep_shapes.toggled.connect(lambda _on: self._invalidate())
        hl.addWidget(self.keep_shapes)
        main.addWidget(how)

        run_row = QHBoxLayout()
        self.try_button = QPushButton(self.tr("試行（保存しない）"))
        self.try_button.setToolTip(self.tr("地物ごとに、新しい地域・更新・変更なし・取り込み不可のいずれかを表示。この時点では保存しない"))
        self.try_button.setAutoDefault(False)
        self.try_button.clicked.connect(lambda: self.try_run())
        self.import_button = QPushButton(self.tr("取り込み"))
        self.import_button.setToolTip(self.tr("試行の結果のチェックした地域を保存"))
        self.import_button.setAutoDefault(False)
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(lambda: self.run_import())
        self.summary = plain_label(QLabel())
        self.summary.setWordWrap(True)
        run_row.addWidget(self.try_button)
        run_row.addWidget(self.import_button)
        run_row.addWidget(self.summary, 1)
        main.addLayout(run_row)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([self.tr("取り込み"), self.tr("結果"), self.tr("名前"), self.tr("管理番号"), self.tr("地物"),
                                              self.tr("内容")])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        for c in range(5):
            header.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.table.itemChanged.connect(self._ticked)
        main.addWidget(self.table, 1)

        bottom = QHBoxLayout()
        self.undo_button = QPushButton(self.tr("今回の取り込みを取り消し"))
        self.undo_button.setToolTip(self.tr("今回追加した地域を削除し、更新した地域を取り込み前の値と形に戻す（この画面を閉じるまで）"))
        self.undo_button.setAutoDefault(False)
        self.undo_button.setEnabled(False)
        self.undo_button.clicked.connect(lambda: self.undo())
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        close = QPushButton(self.tr("閉じる"))
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        bottom.addWidget(self.undo_button)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(close)
        main.addLayout(bottom)
        self.reset()

    def _item_row(self, grid: QGridLayout, row: int, role: str, column: int = 0) -> None:
        label = plain_label(QLabel(self.tr(ai.LABELS[role])))
        combo = QComboBox()
        combo.setMinimumContentsLength(10)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        if role in TIPS:
            label.setToolTip(self.tr(TIPS[role]))
            combo.setToolTip(self.tr(TIPS[role]))
        combo.currentIndexChanged.connect(lambda _i: self._invalidate())
        grid.addWidget(label, row, column * 2)
        grid.addWidget(combo, row, column * 2 + 1)
        self.labels[role], self.combos[role] = label, combo

    # ---- what is known -----------------------------------------------------------------------------------

    def roles(self) -> set[str]:
        """The items the named area layer has (種類 only with the settings' list)."""
        s, lst = self.book.settings, self.book.list
        if s is None or lst is None:
            return set()
        out = {r for r, _l in ai.ITEMS if r in s.areas.fields and s.areas.fields[r] in lst.fields}
        if not s.kinds:
            out.discard("kind")
        return out

    def known(self) -> ai.Known:
        s, lst = self.book.settings, self.book.list
        roles = self.roles()
        lengths = {r: lst.lengths[s.areas.fields[r]] for r in roles if lst is not None and s.areas.fields[r] in lst.lengths}
        teams = list(self.panel.group_names) if self.panel.group_names else None
        return ai.Known(areas=list(self.book.areas or []), categories=self.book.categories, countries=self.book.countries,
                        kinds=s.kind_names() if s is not None else [], teams=teams, roles=roles, lengths=lengths)

    def reset(self) -> None:
        """The items shown and the lists of the values for new areas, as the layer and the settings are now."""
        s = self.book.settings
        n = len(self.book.areas or [])
        self.target.setText(self.tr("取り込み先: 地名・共有の関心地域（地名の表。現在 {n} 件）").format(n=n) if s is not None
                            else self.tr("共有の関心地域は使用不可（管理者に連絡: namedAreas）［E703］"))
        roles = self.roles()
        for role, combo in self.combos.items():
            on = role in roles
            self.labels[role].setVisible(on)
            combo.setVisible(on)
            if role in self.defaults:
                self.defaults[role].setVisible(on)
        self._fill_defaults()
        self._source_changed()

    def _fill_defaults(self) -> None:
        s = self.book.settings
        lists = {
            "use": [(u, u) for u in AREA_USES],
            "kind": [(self.tr("（なし）"), "")] + [(k, k) for k in (s.kind_names() if s else [])],
            "category": [(self.tr("（なし）"), "")] + [("　" * d + c.name, c.id) for d, c in category_tree(self.book.categories) if c.active],
            "country": ([(self.tr("形から判定"), ai.FROM_SHAPE)] if s is not None and s.countries is not None else [])
            + [(self.tr("（なし）"), "")] + [(f"{code}（{name}）" if name and name != code else code, code) for code, name in self.book.countries],
            "ownerGroup": [(self.tr("（なし）"), "")] + [(t, t) for t in self.panel.group_names],
        }
        for role, items in lists.items():
            d = self.defaults[role]
            current = d.currentData()
            d.blockSignals(True)
            d.clear()
            for text, data in items:
                d.addItem(text, data)
            i = d.findData(current if current is not None else (USE_INTEREST if role == "use" else ""))
            d.setCurrentIndex(max(i, 0))
            d.blockSignals(False)

    # ---- the source --------------------------------------------------------------------------------------

    def choose_file(self, path: Optional[str] = None) -> bool:
        if path is None:
            path, _f = QFileDialog.getOpenFileName(self, self.tr("取り込むファイル"), os.path.dirname(self.file_path), self.tr(aio.FILE_FILTER))
            if not path:
                return False
        self.file_path = path
        self.file_label.setText(os.path.basename(path))
        self.file_label.setToolTip(path)
        self.file_layers = aio.file_layers(path)
        self.sublayer.blockSignals(True)
        self.sublayer.clear()
        for name, layer in self.file_layers:
            self.sublayer.addItem(self.tr("{name}（{n} 件）").format(name=name, n=layer.featureCount()))
        self.sublayer.blockSignals(False)
        self.from_file.setChecked(True)
        self._source_changed()
        return bool(self.file_layers)

    def _layer_chosen(self) -> None:
        if self.layer_select.currentLayer() is not None:
            self.from_layer.setChecked(True)
        self._source_changed()

    def source_layer(self) -> Optional[QgsVectorLayer]:
        if self.from_layer.isChecked():
            layer = self.layer_select.currentLayer()
            return layer if isinstance(layer, QgsVectorLayer) else None
        i = self.sublayer.currentIndex()
        return self.file_layers[i][1] if 0 <= i < len(self.file_layers) else None

    def _source_changed(self) -> None:
        many = len(self.file_layers) > 1 and self.from_file.isChecked()
        self.sublayer_title.setVisible(many)
        self.sublayer.setVisible(many)
        layer = self.source_layer()
        self.rows, self.columns, self.total = [], [], 0
        if layer is None:
            self.source_note.setText(self.tr("ファイルは読み込み不可（ベクターのファイルか確認）") if self.from_file.isChecked() and self.file_path
                                     else "")
            self.source_name = ""
        else:
            selected = self.from_layer.isChecked() and self.selected_only.isChecked()
            self.columns, self.rows, self.total = aio.layer_rows(layer, selected)
            polygons = sum(1 for r in self.rows if r.rings)
            points = sum(1 for r in self.rows if r.points)
            lines = sum(1 for r in self.rows if r.line)
            parts = [self.tr("面 {n}").format(n=polygons)] + ([self.tr("点 {n}").format(n=points)] if points else []) + (
                [self.tr("線 {n}").format(n=lines)] if lines else [])
            text = self.tr("地物 {n} 件（{p}）。座標系 {crs}").format(n=len(self.rows), p="・".join(parts), crs=layer.crs().authid() or "?")
            if self.total > len(self.rows):
                text += self.tr("。{max} 件を超えるため、先頭の {max} 件のみ").format(max=ai.MAX_FEATURES)
            self.source_note.setText(text)
            self.source_name = (os.path.basename(self.file_path) + (f" ▸ {layer.name()}" if many else "")) if self.from_file.isChecked() \
                else layer.name()
        self._fill_columns()
        self._invalidate()

    def _fill_columns(self) -> None:
        s = self.book.settings
        guess = ai.guess_uses(self.columns, s.areas.fields if s is not None else None, self.roles() or None)
        for role, combo in self.combos.items():
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(self.tr(NOT_USED), "")
            for c in self.columns:
                combo.addItem(c, c)
            combo.setCurrentIndex(max(combo.findData(guess.get(role, "")), 0))
            combo.blockSignals(False)

    def use(self, role: str, column: str) -> None:
        """An item's column chosen ("" : not used), as a person would (tests, scripts)."""
        combo = self.combos[role]
        combo.setCurrentIndex(max(combo.findData(column), 0))

    def request(self) -> ai.ImportRequest:
        roles = self.roles()
        uses = {r: c.currentData() for r, c in self.combos.items() if r in roles and c.currentData()}
        defaults = {r: d.currentData() or "" for r, d in self.defaults.items() if r in roles}
        return ai.ImportRequest(uses=uses, defaults=defaults, join_parts=self.join_parts.isChecked(),
                                point_radius=self.radius.value() if self.points.isChecked() else 0.0,
                                keep_shapes=self.keep_shapes.isChecked())

    # ---- the dry run -------------------------------------------------------------------------------------

    def _invalidate(self) -> None:
        self.plan = None
        self.ticks = {}
        self.table.setRowCount(0)
        self.summary.setText(self.tr("「試行」で取り込み後の結果を表示") if self.rows else "")
        self._update_buttons()

    def _update_buttons(self) -> None:
        ready = self.book.settings is not None and self.book.list is not None and not self._running
        self.try_button.setEnabled(ready and bool(self.rows))
        chosen = self.plan.chosen(self.ticks) if self.plan is not None else []
        self.import_button.setEnabled(ready and bool(chosen))
        self.import_button.setText(self.tr("取り込み（{n} 件）").format(n=len(chosen)) if self.plan is not None else self.tr("取り込み"))
        self.undo_button.setEnabled(self.result is not None and not self._running)

    def try_run(self) -> None:
        """試行: the areas the features would make (nothing saved); the shapes of the areas to update read first."""
        if self.book.list is None or not self.rows:
            return
        request = self.request()
        ids = {ai.norm(r.values.get(request.uses.get("id", ""))) for r in self.rows} if request.uses.get("id") else set()
        need = [a for a in self.book.areas or [] if a.rings is None and a.id and ai.norm(a.id) in ids]
        if need:
            self.summary.setText(self.tr("更新する地域の形を取得中…"))
            self.book.shapes(need, lambda _a: self._plan(request), lambda m: self.summary.setText(self.tr("形は取得不可: {m}").format(m=m)))
            return
        self._plan(request)

    def _plan(self, request: ai.ImportRequest) -> None:
        self.plan = ai.plan_import(self.rows, request, self.known(), aio.join)
        self.ticks = {}
        self.render()
        self.summary.setText(self.plan.summary())
        self._update_buttons()

    def render(self) -> None:
        plan = self.plan
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        if plan is not None:
            lines = sorted(plan.lines, key=lambda line: (not line.can_import, line.action != ai.NEW, not line.notes))[:SHOWN]
            self.table.setRowCount(len(lines))
            for i, line in enumerate(lines):
                tick = QTableWidgetItem()
                if line.can_import:
                    tick.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    on = self.ticks.get(line.key, line.ticked)
                    tick.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                else:
                    tick.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                tick.setData(Qt.ItemDataRole.UserRole, line.key)
                self.table.setItem(i, 0, tick)
                result = QTableWidgetItem(self.tr(line.action))
                result.setForeground(QBrush(QColor(COLOURS[line.action])))
                self.table.setItem(i, 1, result)
                area = line.area
                self.table.setItem(i, 2, QTableWidgetItem(area.name if area else ""))
                self.table.setItem(i, 3, QTableWidgetItem((area.id if area else "") or (self.tr("（自動）") if line.action == ai.NEW else "")))
                rows = line.rows
                self.table.setItem(i, 4, QTableWidgetItem(str(rows[0]) if len(rows) == 1 else f"{rows[0]} ほか {len(rows) - 1}"))
                text = QTableWidgetItem(line.text())
                text.setToolTip(line.text())
                if line.notes and line.can_import:
                    text.setForeground(QBrush(QColor(NOTE_COLOUR)))
                elif line.problems:
                    text.setForeground(QBrush(QColor(COLOURS[ai.ERROR])))
                self.table.setItem(i, 5, text)
        self.table.blockSignals(False)

    def _ticked(self, item: QTableWidgetItem) -> None:
        if item.column() != 0 or self.plan is None:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if key:
            self.ticks[key] = item.checkState() == Qt.CheckState.Checked
            self._update_buttons()

    def tick(self, key: str, on: bool) -> None:
        """A line ticked or not, as a person would (tests, scripts)."""
        for i in range(self.table.rowCount()):
            item = self.table.item(i, 0)
            if item.data(Qt.ItemDataRole.UserRole) == key:
                item.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
                return

    # ---- the import --------------------------------------------------------------------------------------

    def run_import(self, ask: bool = True) -> bool:
        if self.plan is None or self._running:
            return False
        chosen = self.plan.chosen(self.ticks)
        if not chosen:
            return False
        new = sum(1 for line in chosen if line.action == ai.NEW)
        updated = [line for line in chosen if line.action == ai.UPDATE]
        moved = sum(1 for line in updated if line.shape)
        text = self.tr("「{s}」から 新規 {n} 件・更新 {u} 件を取り込む。").format(s=self.source_name, n=new, u=len(updated))
        if moved:
            text += self.tr("形の変わる地域 {m} 件に紐付く撮像依頼の範囲は、地域の形に合わせて変更する。").format(m=moved)
        text += self.tr("この画面を閉じるまでは「今回の取り込みを取り消し」で取り消し可能")
        if ask and not ask_no(self, self.tr("共有の関心地域の取り込み"), text, yes=self.tr("取り込み")):
            return False
        self._running = True
        self.status.setText(self.tr("取り込み中…"))
        self._update_buttons()
        self.book.import_areas(chosen, self.source_name, self._imported, self._failed)
        return True

    def _imported(self, result: ai.ImportResult) -> None:
        self._running = False
        self.result = result if (result.added or result.updated) else None
        self.status.setText(result.text())
        self.plan = None
        self._invalidate()
        self.summary.setText(self.tr("取り込み完了。続ける場合は再度「試行」"))
        self.panel.imported(result)

    def _failed(self, message: str) -> None:
        self._running = False
        self.status.setText(self.tr("取り込みに失敗: {m}").format(m=message))
        self._update_buttons()

    def undo(self, ask: bool = True) -> bool:
        result = self.result
        if result is None or self._running:
            return False
        if ask and not ask_no(self, self.tr("今回の取り込みを取り消し"), self.tr(
                "今回追加した地域 {n} 件を削除し、更新した地域 {u} 件を取り込み前に戻す").format(n=len(result.added), u=len(result.updated)),
                yes=self.tr("取り消し")):
            return False
        self._running = True
        self.status.setText(self.tr("取り消し中…"))
        self._update_buttons()

        def done(problems: list) -> None:
            self._running = False
            self.result = None
            self.status.setText(self.tr("今回の取り込みを取り消し") + ("。" + " / ".join(problems[:3]) if problems else ""))
            self._invalidate()
            self.panel.import_undone(result)

        self.book.undo_import(result, done, self._failed)
        return True

    def closeEvent(self, event) -> None:  # noqa: N802 (Qt)
        self.result = None  # (the undo is for while the window is open)
        self.undo_button.setEnabled(False)
        super().closeEvent(event)


__all__ = ["AreaImportDialog"]
