"""
共有の関心地域の「一括編集」 (core/area_bulk.py): what to set on the areas chosen in the 「共有」 tab.
As the requests' and records' 一括編集 (ui/bulk_edit_dialog.py): each item has a tick, only the ticked
ones change and the rest stay as each area has them.
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from qgis.gui import QgsColorButton
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QCompleter, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QSpinBox, QVBoxLayout,
    QWidget,
)

from ..core.area_bulk import ITEMS, BulkChange
from ..core.named_areas import AREA_USES, PRIORITY_DEFAULT, PRIORITY_MAX, PRIORITY_MIN, OrgArea, category_tree
from .docks import name_cancel, plain_label
from .fit import fit_text

#: 国 from each area's shape (the first choice when there is a countries' layer).
FROM_SHAPE = "@shape"
NONE_TEXT = "（なし）"


class AreaBulkDialog(QDialog):
    """Asks what to set on `count` areas: `roles` the items the layer has, the lists to choose from."""

    def __init__(self, count: int, roles: Sequence[str], kinds: Sequence[str] = (), categories: Sequence = (),
                 countries: Sequence[tuple[str, str]] = (), from_shape: bool = False, areas: Sequence[OrgArea] = (),
                 teams: Optional[Sequence[str]] = None, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(self.tr("共有の関心地域の一括編集"))
        lay = QVBoxLayout(self)
        head = plain_label(QLabel(self.tr("選択した {n} 件の地域に一括で設定").format(n=count)))
        head.setWordWrap(True)
        lay.addWidget(head)
        note = plain_label(QLabel(self.tr("チェックした項目のみ変更（他の項目は現状のまま）")))
        note.setWordWrap(True)
        lay.addWidget(note)
        form = QFormLayout()
        self.ticks: dict[str, QCheckBox] = {}
        self.inputs: dict[str, QWidget] = {}
        labels = dict(ITEMS)
        for role, _label in ITEMS:
            if role not in roles or (role == "kind" and not kinds):
                continue
            widget = self._input(role, kinds, categories, countries, from_shape, areas, teams)
            tick = QCheckBox(self.tr(labels[role]))
            widget.setEnabled(False)
            tick.toggled.connect(widget.setEnabled)
            for combo in widget.findChildren(QComboBox) + ([widget] if isinstance(widget, QComboBox) else []):
                combo.activated.connect(lambda _i, tick=tick: tick.setChecked(True))
            form.addRow(tick, widget)
            self.ticks[role], self.inputs[role] = tick, widget
        lay.addLayout(form)
        lay.addStretch(1)
        self.message = plain_label(QLabel())
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        name_cancel(self.buttons)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("変更"))
        self.buttons.accepted.connect(self._ok)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.resize(max(self.sizeHint().width(), 460), self.sizeHint().height())

    def _input(self, role: str, kinds, categories, countries, from_shape, areas, teams) -> QWidget:
        if role == "use":
            w = QComboBox()
            for use in AREA_USES:
                w.addItem(self.tr(use), use)
            return w
        if role == "kind":
            w = QComboBox()
            w.addItem(self.tr(NONE_TEXT), "")
            for k in kinds:
                w.addItem(k, k)
            return w
        if role == "category":
            w = QComboBox()
            w.addItem(self.tr(NONE_TEXT), "")
            for depth, c in category_tree(list(categories)):
                w.addItem("　" * depth + c.name + ("" if c.active else self.tr("（停止）")), c.id)
            return w
        if role == "country":
            w = QComboBox()
            if from_shape:
                w.addItem(self.tr("形から判定"), FROM_SHAPE)
            w.addItem(self.tr(NONE_TEXT), "")
            for code, name in countries:
                w.addItem(f"{code}（{name}）" if name and name != code else code, code)
            w.setToolTip(self.tr("「形から判定」は地域ごとに、形の中の点がある国（国のレイヤーから）"))
            return w
        if role == "parent":
            w = QComboBox()
            w.setEditable(True)
            w.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            w.addItem(self.tr(NONE_TEXT), "")
            for a in sorted((a for a in areas if a.id), key=lambda a: ((a.kana or a.name).casefold(), a.id)):
                w.addItem(f"{a.name}（{a.id}）", a.id)
            w.completer().setFilterMode(Qt.MatchFlag.MatchContains)
            w.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            w.setToolTip(self.tr("名前か管理番号を入力し、候補から選択。上位が自分自身か配下の地域になる場合は変更しない"))
            return w
        if role == "ownerGroup":
            w = QComboBox()
            w.setEditable(teams is None)
            w.addItem(self.tr(NONE_TEXT), "")
            for t in teams or []:
                w.addItem(t, t)
            return w
        if role == "priority":
            w = QSpinBox()
            w.setRange(PRIORITY_MIN - 1, PRIORITY_MAX)
            w.setSpecialValueText(self.tr("既定（{n}）").format(n=PRIORITY_DEFAULT))
            w.setValue(PRIORITY_MIN - 1)
            w.setToolTip(self.tr("1（最も高い）〜1000。既定は依頼の既定と同じ 500"))
            return w
        if role == "color":
            w = QgsColorButton()
            w.setAllowOpacity(False)
            w.setShowNull(True, self.tr("カテゴリーの色"))
            w.setToNull()
            w.colorChanged.connect(lambda _c: self.ticks["color"].setChecked(True))
            return w
        if role == "active":
            w = QComboBox()
            w.addItem(self.tr("使用中"), True)
            w.addItem(self.tr("停止"), False)
            w.setToolTip(self.tr("停止すると、関心地域・地名のどちらにも使用しない（行は残る）"))
            return w
        if role == "note":
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            holder.text = QLineEdit()
            holder.mode = QComboBox()
            holder.mode.addItem(self.tr("末尾に追加"), True)
            holder.mode.addItem(self.tr("置き換え"), False)
            holder.text.textEdited.connect(lambda _t: self.ticks["note"].setChecked(True))
            row.addWidget(holder.text, 1)
            row.addWidget(holder.mode)
            return holder
        w = QLineEdit()
        w.setPlaceholderText(self.tr("カンマ区切りで複数入力可（現在の別名は維持）"))
        w.textEdited.connect(lambda _t: self.ticks["alias"].setChecked(True))
        return w

    def tick(self, role: str, value: Any = None) -> None:
        """Ticks an item and sets its value, as a person would (tests, scripts): a choice's data, text for the others."""
        self.ticks[role].setChecked(True)
        if value is None:
            return
        w = self.inputs[role]
        if isinstance(w, QComboBox):
            i = w.findData(value)
            i = i if i >= 0 else w.findText(str(value))
            if i < 0 and w.isEditable():
                w.setEditText(str(value))
            else:
                w.setCurrentIndex(i)
        elif isinstance(w, QSpinBox):
            w.setValue(int(value))
        elif isinstance(w, QgsColorButton):
            w.setColor(QColor(value))
        elif isinstance(w, QLineEdit):
            w.setText(str(value))
        else:  # メモ: (text, append)
            text, append = value if isinstance(value, tuple) else (value, True)
            w.text.setText(str(text))
            w.mode.setCurrentIndex(0 if append else 1)

    def _combo_value(self, w: QComboBox) -> Any:
        if w.isEditable():
            text = w.currentText().strip()
            i = w.findText(text)
            if i >= 0:
                return w.itemData(i)
            return "" if text in ("", self.tr(NONE_TEXT)) else text
        return w.currentData()

    def change(self) -> BulkChange:
        """What the ticked items set."""
        out = BulkChange()
        for role, tick in self.ticks.items():
            if not tick.isChecked():
                continue
            w = self.inputs[role]
            if role == "note":
                out.note, out.note_append = w.text.text(), bool(w.mode.currentData())
            elif role == "alias":
                out.aliases = tuple(a.strip() for a in w.text().replace("、", ",").split(",") if a.strip())
            elif role == "priority":
                out.values["priority"] = None if w.value() < PRIORITY_MIN else w.value()
            elif role == "color":
                c = w.color()
                out.values["color"] = c.name() if c.isValid() and not w.isNull() else ""
            elif role == "country" and self._combo_value(w) == FROM_SHAPE:
                out.country_from_shape = True
            else:
                out.values[role] = self._combo_value(w)
        return out

    def value_text(self, role: str, value: Any) -> str:
        """A value as the window shows it (the confirmation's words)."""
        w = self.inputs.get(role)
        if role == "priority":
            return self.tr("既定（{n}）").format(n=PRIORITY_DEFAULT) if value is None else str(value)
        if role == "color":
            return value or self.tr("カテゴリーの色")
        if role == "active":
            return self.tr("使用中") if value else self.tr("停止")
        if isinstance(w, QComboBox):
            i = w.findData(value)
            if i >= 0:
                return w.itemText(i).strip("　")
        return value or self.tr(NONE_TEXT)

    def _ok(self) -> None:
        if not any(t.isChecked() for t in self.ticks.values()):
            self.message.setText(self.tr("変更する項目にチェック"))
            return
        change = self.change()
        if "alias" in self.ticks and self.ticks["alias"].isChecked() and not change.aliases:
            self.message.setText(self.tr("追加する別名を入力"))
            return
        if "parent" in change.values and change.values["parent"] and self.inputs["parent"].findData(change.values["parent"]) < 0:
            self.message.setText(self.tr("上位の地域は候補から選択"))
            return
        self.accept()


__all__ = ["AreaBulkDialog", "FROM_SHAPE"]
