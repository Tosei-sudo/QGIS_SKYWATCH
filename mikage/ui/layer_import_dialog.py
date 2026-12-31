"""
「レイヤーから取り込み」: which layer, which attribute names the requests,
which give their 管理番号 and 識別番号 (tsudo, 2026-11-09), and whether only
the selected features. Only the shapes, names and numbers come from the
layer; the rest (period, priority, satellites …) is filled in once in the
request form for all of them (tsudo, 2026-11-07).

「台帳と同じ属性も読む」 instead reads every item from the layer's attributes
(a layer written out by 「レイヤーとして追加」, taken back in).
"""
from __future__ import annotations

from typing import Optional

from qgis.core import QgsMapLayerProxyModel, QgsVectorLayer
from qgis.gui import QgsFieldComboBox, QgsMapLayerComboBox
from qgis.PyQt.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QLabel, QRadioButton, QVBoxLayout,
)

from ..core.request.api import field_roles
from .fit import fit_text

#: Vector layers with geometries (polygons, points, lines).
try:
    _GEOMETRY_LAYERS = QgsMapLayerProxyModel.Filter.HasGeometry
except AttributeError:  # older bindings: the enum unscoped
    _GEOMETRY_LAYERS = QgsMapLayerProxyModel.HasGeometry

_NAME_HINTS = ("name", "名称", "名前", "req_name", "地名", "title")


class LayerImportDialog(QDialog):
    """Chooses the layer and its name attribute for 「レイヤーから取り込み」."""

    def __init__(self, layer: Optional[QgsVectorLayer], point_km: float, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(self.tr("レイヤーから取り込み"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.layer = QgsMapLayerComboBox()
        self.layer.setFilters(_GEOMETRY_LAYERS)
        form.addRow(self.tr("レイヤー"), self.layer)
        self.name_field = QgsFieldComboBox()
        self.name_field.setAllowEmptyFieldName(True)
        self.name_field.setToolTip(self.tr("依頼の名前にする属性（空なら「レイヤー名 連番」）"))
        form.addRow(self.tr("名前の属性"), self.name_field)
        # Guessed only from a field named as the ledger or 「レイヤーとして追加」 names it (MANAGEMENT_NO, 管理番号 …).
        self.management_field = QgsFieldComboBox()
        self.management_field.setAllowEmptyFieldName(True)
        self.management_field.setToolTip(self.tr("依頼の管理番号にする属性（空なら入力画面で入力した値。属性が空の地物も同じ）"))
        form.addRow(self.tr("管理番号の属性"), self.management_field)
        self.identification_field = QgsFieldComboBox()
        self.identification_field.setAllowEmptyFieldName(True)
        self.identification_field.setToolTip(self.tr("依頼の識別番号にする属性（空なら入力画面で入力した値。属性が空の地物も同じ）"))
        form.addRow(self.tr("識別番号の属性"), self.identification_field)
        self.selected_only = QCheckBox(self.tr("選択した地物のみ"))
        form.addRow("", self.selected_only)
        self.point_km = QDoubleSpinBox()
        self.point_km.setRange(0.1, 500)
        self.point_km.setValue(point_km)
        self.point_km.setSuffix(" km")
        self.point_km.setToolTip(self.tr("点の地物の範囲（正方形）の一辺"))
        form.addRow(self.tr("点の範囲の一辺"), self.point_km)
        layout.addLayout(form)
        self.simple = QRadioButton(self.tr("範囲・名前・番号のみ取り込み、他の項目は入力画面でまとめて指定"))
        self.simple.setChecked(True)
        self.full = QRadioButton(self.tr("台帳と同じ属性も読み込む（「レイヤーとして追加」したものを戻す場合。依頼 ID が同じものは上書き）"))
        layout.addWidget(self.simple)
        layout.addWidget(self.full)
        self.count = QLabel()
        layout.addWidget(self.count)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("次へ"))
        box.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("閉じる"))
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        self.ok = box.button(QDialogButtonBox.StandardButton.Ok)
        layout.addWidget(box)
        self.layer.layerChanged.connect(self._layer_changed)
        self.selected_only.toggled.connect(lambda _on: self._update())
        self.full.toggled.connect(lambda _on: self._update())
        if layer is not None:
            self.layer.setLayer(layer)
        self._layer_changed(self.layer.currentLayer())

    def chosen_layer(self) -> Optional[QgsVectorLayer]:
        layer = self.layer.currentLayer()
        return layer if isinstance(layer, QgsVectorLayer) else None

    def fields(self) -> dict:
        """The attributes chosen, by item: name, management_no, identification_no ("" for none)."""
        return {"name": self.name_field.currentField(), "management_no": self.management_field.currentField(),
                "identification_no": self.identification_field.currentField()}

    def _layer_changed(self, layer) -> None:
        for combo in (self.name_field, self.management_field, self.identification_field):
            combo.setLayer(layer)
        if isinstance(layer, QgsVectorLayer):
            names = [f.name() for f in layer.fields()]
            guess = next((n for hint in _NAME_HINTS for n in names if n.lower() == hint), "") or next(
                (n for n in names if "名" in n or "name" in n.lower()), "")
            self.name_field.setField(guess)
            roles = field_roles(names)
            self.management_field.setField(roles.get("managementNo", ""))
            self.identification_field.setField(roles.get("identificationNo", ""))
            self.selected_only.setChecked(layer.selectedFeatureCount() > 0)
        self._update()

    def _update(self) -> None:
        layer = self.chosen_layer()
        for combo in (self.name_field, self.management_field, self.identification_field):
            combo.setEnabled(not self.full.isChecked())
        if layer is None:
            self.count.setText(self.tr("取り込むレイヤー（ポリゴン・点・線）を選択"))
            self.ok.setEnabled(False)
            return
        self.selected_only.setEnabled(layer.selectedFeatureCount() > 0)
        n = layer.selectedFeatureCount() if self.selected_only.isChecked() and layer.selectedFeatureCount() else layer.featureCount()
        # A provider that cannot count says -1: the features are read all the same.
        self.count.setText(self.tr("地物 {n} 件").format(n=n) if n >= 0 else self.tr("地物の件数不明（読み込んで確認）"))
        self.ok.setEnabled(n != 0)
