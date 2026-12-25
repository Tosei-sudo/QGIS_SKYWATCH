"""
「結合して開く」・「結合して記録」 (結合画像, core/image_joins.py): the scenes about to be joined into one image, looked at
once before (tsudo 2026-12-09: 分割されたシーンをがっちゃんこ). They are listed in their order (画像 ID・撮像日時・センサー・
前のシーンとの差), the first marked as the joined image's id; unticking one leaves it out. Why they cannot be joined
(another sensor, more than 10 分 apart, in another joined image) is said under them, and the button waits until they can.
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core import time_display
from ..core.image_joins import ImageJoin, check_join, new_join, scene_order
from ..core.util import ms_of
from ..qgis_io.closing import delete_later
from . import theme
from .docks import plain_label
from .fit import fit_text

COLUMNS = ("画像 ID", "撮像日時", "センサー", "前との差")


def _clock(ms: Optional[int]) -> str:

    return time_display.seconds(ms) if ms is not None else ""


def _gap(ms: Optional[int], before: Optional[int]) -> str:
    if ms is None or before is None:
        return ""
    seconds = round((ms - before) / 1000)
    return f"{seconds // 60} 分 {seconds % 60:02d} 秒" if seconds >= 60 else f"{seconds} 秒"


class ImageJoinDialog(QDialog):
    """The scenes to join, ticked; `chosen()` the ticked ones once accepted."""

    def __init__(self, records: Sequence[Any], joined: Callable[[str], Optional[ImageJoin]], where: str,
                 files: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        fit_text(self)
        self.records = scene_order(list(records))
        self.joined = joined
        verb = self.tr("結合して開く") if files else self.tr("結合して記録")
        self.setWindowTitle(verb)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        self.lead = plain_label(QLabel())
        font = self.lead.font()
        font.setBold(True)
        self.lead.setFont(font)
        self.lead.setWordWrap(True)
        layout.addWidget(self.lead)
        about = QLabel(self.tr(
            "チェックしたシーンを 1 枚の画像（結合画像）として開き、観測記録をその 1 枚に付ける。画像 ID は先頭のシーンの ID。"
            "結合は {where}に残り、どのシーンを開いても結合画像として開く（画像カタログの右クリック「結合を解く」で元に戻す）").format(where=where))
        about.setWordWrap(True)
        layout.addWidget(about)
        self.table = QTableWidget(len(self.records), len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, len(COLUMNS)):
            header.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        before = None
        for row, r in enumerate(self.records):
            t = ms_of(r.acquired)
            # The catalog's ids and sensors are others' text: never read as HTML (items are plain).
            item = QTableWidgetItem(r.id or "")
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.table.setItem(row, 0, item)
            for c, text in enumerate((_clock(t), r.sensor or "", _gap(t, before)), start=1):
                self.table.setItem(row, c, QTableWidgetItem(text))
            before = t if t is not None else before
        self.table.itemChanged.connect(lambda _item: self._check())
        layout.addWidget(self.table, 1)
        self.problems = plain_label(QLabel())
        self.problems.setWordWrap(True)
        theme.tint(self.problems, "color: #b91c1c")
        layout.addWidget(self.problems)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(verb)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("キャンセル"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._check()

    def chosen(self) -> list[Any]:
        """The ticked scenes, in their order."""
        return [r for row, r in enumerate(self.records)
                if self.table.item(row, 0).checkState() == Qt.CheckState.Checked]

    def _check(self) -> None:
        chosen = self.chosen()
        problems = check_join(chosen, self.joined)
        head = new_join(chosen).id if chosen and all((r.id or "").strip() for r in chosen) else ""
        self.table.blockSignals(True)
        for row, r in enumerate(self.records):
            item = self.table.item(row, 0)
            item.setText((r.id or "") + (self.tr("（先頭・結合画像の ID）") if head and (r.id or "").strip() == head else ""))
        self.table.blockSignals(False)
        self.lead.setText(self.tr("{n} シーンを結合画像 {id} にする").format(n=len(chosen), id=head) if head and not problems
                          else self.tr("結合不可"))
        self.problems.setText("\n".join(problems))
        self.problems.setVisible(bool(problems))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(not problems)


def ask_join(records: Sequence[Any], joined: Callable[[str], Optional[ImageJoin]], where: str, files: bool = True,
             parent: Optional[QWidget] = None) -> Optional[list[Any]]:
    """The scenes to join, as ticked in the window; None when cancelled."""
    dialog = ImageJoinDialog(records, joined, where, files, parent)
    chosen = dialog.chosen() if dialog.exec() == QDialog.DialogCode.Accepted else None
    delete_later(dialog)
    return chosen
