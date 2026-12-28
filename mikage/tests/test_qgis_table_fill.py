"""
Writing the rows of a table on screen measures its columns once, not once a cell
(2026-12-28, ありえない操作の検証: 入手時間の試算 calculated twice froze QGIS for 30 to 57 seconds).
"""
import re
from pathlib import Path

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtWidgets import QHeaderView, QStyledItemDelegate, QTableWidget, QTableWidgetItem  # noqa: E402

from mikage.ui.table_fill import filling  # noqa: E402

UI = Path(__file__).resolve().parents[1] / "ui"
ROWS, COLUMNS = 30, 8


class Counting(QStyledItemDelegate):
    asked = 0

    def sizeHint(self, option, index):
        self.asked += 1
        return super().sizeHint(option, index)


def write(table, text: str) -> None:
    table.setRowCount(ROWS)
    for r in range(ROWS):
        for c in range(COLUMNS):
            table.setItem(r, c, QTableWidgetItem(text * (c + 1)))


def test_rows_written_on_screen_measure_the_columns_once():
    table = QTableWidget(0, COLUMNS)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
    modes = [header.sectionResizeMode(c) for c in range(COLUMNS)]
    counting = Counting(table)
    table.setItemDelegate(counting)
    table.resize(900, 500)
    table.show()
    with filling(table):
        write(table, "あ")
    APP.processEvents()
    table.selectRow(12)
    narrow = header.sectionSize(4)
    counting.asked = 0
    with filling(table):
        write(table, "あい")
    APP.processEvents()
    # Before: over 50,000 (each of the 240 cells written measures the seven columns' rows).
    assert counting.asked <= 20 * ROWS * COLUMNS
    # The columns fit what is in them now, and are fitted and stretched as set; the chosen row stays.
    assert header.sectionSize(4) > narrow
    assert [header.sectionResizeMode(c) for c in range(COLUMNS)] == modes
    assert [i.row() for i in table.selectionModel().selectedRows()] == [12]
    table.close()
    table.deleteLater()


def test_the_columns_are_fitted_again_after_an_error():
    table = QTableWidget(0, 2)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    with pytest.raises(ValueError):
        with filling(table):
            raise ValueError
    assert table.horizontalHeader().sectionResizeMode(0) == QHeaderView.ResizeMode.ResizeToContents
