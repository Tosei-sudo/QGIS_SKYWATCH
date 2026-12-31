"""
「諸元の項目」 (tsudo 2026-12-02: 「大分類ごと（もっと言えばモノごとにも）別々の
諸元項目持たせられないかな」): the specification fields of the whole
classification (全体), of a class (for it and the classes and individuals
below it) or of a known individual (この個体だけ), in one small window.

- Above: what comes from above (全体's and those of the classes above), with
  where each is set. Unticking 「使う」 takes one off here and below (a field
  with `off`); one set again below (the same name) says how it is from there.
- Below: the fields set here: name, type, unit and, for a class, whether
  classes, individuals or both use it; ↑ ↓ to order them, × to take one away
  (the values written stay with the classes).
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from . import theme
from ..core.obs.api import FieldAt, SpecField, kind_of
from .fit import fit_text
from .docks import plain_tip

FIELD_TYPES = [("text", "文字"), ("number", "数値"), ("list", "複数（読点区切り）"), ("url", "URL")]
FIELD_USES = [("both", "分類・個体"), ("class", "分類のみ"), ("member", "個体のみ")]
#: Where a field is set, as shown.
WHOLE = "全体"


def where_text(x: FieldAt) -> str:
    """Where a field is set: 全体, a class's name (its path in the tip), an individual's name."""
    return WHOLE if not x.at else x.at[-1]


def where_tip(x: FieldAt) -> str:
    if not x.at:
        return "全体の項目（すべての分類・個体）"
    if x.member:
        return f"個体「{x.at[-1]}」のみの項目"
    return f"分類「{kind_of(x.at)}」以下の項目"


def field_text(f: SpecField) -> str:
    """A field's type and unit (「数値（m）」), and who uses it when not both."""
    kind = dict(FIELD_TYPES).get(f.type, f.type)
    text = f"{kind}（{f.unit}）" if f.unit else kind
    return text if f.use == "both" else f"{text}・{dict(FIELD_USES)[f.use]}"


class SpecFieldsDialog(QDialog):
    """
    The fields set at one place: the whole classification (`inherited` none,
    `member` False), a class or an individual (`member` True: who uses a field
    is not asked). `fields()` is what is set there after: the fields, and
    those from above it takes off (SpecField.off). `lacking` (the store cannot
    keep them) shows the fields without letting them be changed.
    """

    def __init__(self, title: str, own: list[SpecField], inherited: Optional[list[FieldAt]] = None, member: bool = False,
                 lacking: Optional[str] = None, note: str = "", parent=None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(title)
        self.setObjectName("specFieldsDialog")
        self.member = member
        self.lacking = lacking
        self.inherited = list(inherited or [])
        #: The names from above taken off here.
        self.off: set[str] = {f.name for f in own if f.off}
        #: The fields set here as edited (copies).
        self.draft: list[SpecField] = [replace(f) for f in own if not f.off]
        layout = QVBoxLayout(self)
        self.note = QLabel(note)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        if lacking:
            warn = QLabel(self.tr("{s}がないため、ここの項目は保存不可（管理者に連絡）").format(s=lacking))
            warn.setWordWrap(True)
            theme.tint(warn, "color: #b45309;")
            layout.addWidget(warn)
        self.above_table: Optional[QTableWidget] = None
        if inherited is not None:
            layout.addWidget(QLabel(self.tr("分類から引き継ぐ項目（「使用」を外すと、この個体では使用しない）") if member
                                    else self.tr("上から引き継ぐ項目（「使用」を外すと、この分類以下では使用しない）")))
            t = self.above_table = QTableWidget(0, 4)
            t.setObjectName("specFieldsAbove")
            t.setHorizontalHeaderLabels([self.tr("項目"), self.tr("種類"), self.tr("定義元"), self.tr("使用")])
            t.verticalHeader().hide()
            t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            t.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            t.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            t.setMinimumHeight(160)
            layout.addWidget(t, 3)
        here = self.tr("この個体のみの項目") if member else (self.tr("この分類以下の項目") if inherited is not None else self.tr("全体の項目"))
        layout.addWidget(QLabel(here))
        t = self.own_table = QTableWidget(0, 4 if member else 5)
        t.setObjectName("specFieldsOwn")
        heads = [self.tr("項目"), self.tr("種類"), self.tr("単位"), *([] if member else [self.tr("対象")]), ""]
        t.setHorizontalHeaderLabels(heads)
        if not member:
            t.horizontalHeaderItem(3).setToolTip(self.tr("分類・個体のどちらの欄に表示するか"))
        t.verticalHeader().hide()
        head = t.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        # 単位 is short (m, t, 機): a narrow column, the name gets the room.
        head.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        head.resizeSection(2, 64)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.setMinimumHeight(110)
        layout.addWidget(t, 2)
        row = QHBoxLayout()
        self.add_button = QPushButton(self.tr("項目の追加"))
        self.add_button.clicked.connect(lambda _on=False: self.add_field())
        row.addWidget(self.add_button)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(self.tr("保存"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("取消"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        layout.addWidget(buttons)
        for w in (self.add_button, self.save_button):
            w.setEnabled(not lacking)
        self.resize(600, 560)
        self.render()

    # ---- showing ---------------------------------------------------------

    def render(self) -> None:
        self._render_above()
        self._render_own()

    def _render_above(self) -> None:
        t = self.above_table
        if t is None:
            return
        mine = {f.name for f in self.draft}
        t.setRowCount(0)
        for i, x in enumerate(self.inherited):
            t.insertRow(i)
            name = QTableWidgetItem(f"{x.field.name}（{x.field.unit}）" if x.field.unit else x.field.name)
            t.setItem(i, 0, name)
            t.setItem(i, 1, QTableWidgetItem(field_text(x.field)))
            where = QTableWidgetItem(where_text(x))
            where.setToolTip(plain_tip(where_tip(x)))
            t.setItem(i, 2, where)
            use = QCheckBox()
            if x.field.name in mine:
                use.setChecked(True)
                use.setEnabled(False)
                use.setText(self.tr("ここで再定義"))
                use.setToolTip(self.tr("下の表に同じ名前の項目がある（ここ以下はその種類・単位）"))
            else:
                use.setChecked(x.field.name not in self.off)
                use.setEnabled(not self.lacking)
                use.setToolTip(self.tr("外すと、この個体の欄に表示しない（入力済みの値は残る）") if self.member
                               else self.tr("外すと、この分類以下の分類・個体の欄に表示しない（入力済みの値は残る）"))
                use.toggled.connect(lambda on, n=x.field.name: self.set_used(n, on))
            t.setCellWidget(i, 3, use)

    def _render_own(self) -> None:
        t = self.own_table
        t.setRowCount(0)
        for i, f in enumerate(self.draft):
            t.insertRow(i)
            name = QLineEdit(f.name)
            name.setEnabled(not self.lacking)
            name.editingFinished.connect(lambda f=f, name=name: self._rename(f, name.text()))
            kind = QComboBox()
            for v, label in FIELD_TYPES:
                kind.addItem(self.tr(label), v)
            kind.setCurrentIndex(max(0, kind.findData(f.type)))
            kind.setEnabled(not self.lacking)
            kind.currentIndexChanged.connect(lambda _i, f=f, kind=kind: setattr(f, "type", kind.currentData()))
            unit = QLineEdit(f.unit or "")
            unit.setEnabled(not self.lacking)
            unit.editingFinished.connect(lambda f=f, unit=unit: setattr(f, "unit", unit.text().strip() or None))
            cells: list[QWidget] = [name, kind, unit]
            if not self.member:
                use = QComboBox()
                for v, label in FIELD_USES:
                    use.addItem(self.tr(label), v)
                use.setCurrentIndex(max(0, use.findData(f.use)))
                use.setEnabled(not self.lacking)
                use.currentIndexChanged.connect(lambda _i, f=f, use=use: setattr(f, "use", use.currentData()))
                cells.append(use)
            tools = QWidget()
            tl = QHBoxLayout(tools)
            tl.setContentsMargins(0, 0, 0, 0)
            for text, tip, run in (("↑", self.tr("上へ"), lambda i=i: self.move_field(i, -1)), ("↓", self.tr("下へ"), lambda i=i: self.move_field(i, 1)),
                                   ("×", self.tr("項目の削除（入力済みの値は分類・個体に残る）"), lambda i=i: self.drop_field(i))):
                b = QToolButton()
                b.setText(text)
                b.setToolTip(tip)
                b.setEnabled(not self.lacking)
                b.clicked.connect(lambda _on=False, run=run: run())
                tl.addWidget(b)
            cells.append(tools)
            for c, w in enumerate(cells):
                t.setCellWidget(i, c, w)
        if not self.draft:
            t.insertRow(0)
            empty = QTableWidgetItem(self.tr("なし（「項目の追加」で追加）"))
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            t.setItem(0, 0, empty)
            t.setSpan(0, 0, 1, t.columnCount())

    # ---- editing ---------------------------------------------------------

    def _rename(self, f: SpecField, text: str) -> None:
        text = text.strip()
        if text and text != f.name:
            f.name = text
            self._render_above()

    def read_typed(self) -> None:
        """What is typed but not yet left (no editingFinished)."""
        for i, f in enumerate(self.draft):
            name, unit = self.own_table.cellWidget(i, 0), self.own_table.cellWidget(i, 2)
            if isinstance(name, QLineEdit) and name.text().strip():
                f.name = name.text().strip()
            if isinstance(unit, QLineEdit):
                f.unit = unit.text().strip() or None

    def set_used(self, name: str, on: bool) -> None:
        if on:
            self.off.discard(name)
        else:
            self.off.add(name)

    def add_field(self, name: str = "", kind: str = "text", unit: Optional[str] = None) -> SpecField:
        """A field added here (a free 項目n when no name is given)."""
        self.read_typed()
        if not name:
            taken = {f.name for f in self.draft} | {x.field.name for x in self.inherited}
            n = len(self.draft) + 1
            while f"項目{n}" in taken:
                n += 1
            name = f"項目{n}"
        f = SpecField(name, kind, unit)
        self.draft.append(f)
        self.render()
        return f

    def move_field(self, i: int, by: int) -> None:
        self.read_typed()
        j = i + by
        if 0 <= i < len(self.draft) and 0 <= j < len(self.draft):
            self.draft[i], self.draft[j] = self.draft[j], self.draft[i]
        self._render_own()

    def drop_field(self, i: int) -> None:
        self.read_typed()
        if 0 <= i < len(self.draft):
            del self.draft[i]
        self.render()

    def fields(self) -> list[SpecField]:
        """What is set here: the fields (each name once, the first), then those from above taken off (none defined here)."""
        self.read_typed()
        out: list[SpecField] = []
        for f in self.draft:
            if f.name and not any(x.name == f.name for x in out):
                out.append(replace(f, use="both") if self.member else f)
        names = {f.name for f in out}
        above = [x.field.name for x in self.inherited]
        out.extend(SpecField(n, off=True) for n in above if n in self.off and n not in names)
        return out
