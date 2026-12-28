"""Filling a table whose columns fit their contents, while it is on screen.

With the header's ResizeToContents, each cell written to a table on screen makes Qt measure its columns
again: 100 rows of 8 columns took 5 s and 300 rows 43 s with QGIS stopped (入手時間の試算, 2026-12-28).
`with filling(table):` keeps the columns' widths as they are while the rows are written and fits them once
at the end. Unlike a `setRowCount(0)` first, the chosen row and the scroll stay.
"""
from __future__ import annotations

from contextlib import contextmanager

from qgis.PyQt.QtWidgets import QHeaderView, QTableWidget

FITTED = QHeaderView.ResizeMode.ResizeToContents


@contextmanager
def filling(table: QTableWidget):
    header = table.horizontalHeader()
    fitted = [c for c in range(header.count()) if header.sectionResizeMode(c) == FITTED]
    for c in fitted:
        header.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
    try:
        yield table
    finally:
        for c in fitted:
            header.setSectionResizeMode(c, FITTED)
