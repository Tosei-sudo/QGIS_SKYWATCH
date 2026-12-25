"""
画面の部品の後始末 (qgis_io/closing.py): the Python part of a window on its way out kept until Qt has deleted it.
"""
import gc
import re
import weakref
from pathlib import Path

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QCoreApplication, QEvent  # noqa: E402
from qgis.PyQt.QtWidgets import QDialog, QLabel, QListWidget, QMainWindow, QVBoxLayout  # noqa: E402

from mikage.qgis_io import closing  # noqa: E402

MIKAGE = Path(closing.__file__).resolve().parents[1]


class Chooser(QDialog):
    """As the plugin's windows: a list whose choice is heard by a function holding the window."""

    def __init__(self, parent, heard):
        super().__init__(parent)
        self.heard = heard
        self.list = QListWidget()
        QVBoxLayout(self).addWidget(self.list)
        self.list.addItems(["あおば", "はやて"])
        self.list.currentRowChanged.connect(lambda row: self.chosen(row))

    def chosen(self, row):
        self.heard.append(row)


def _deleted_now():
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize("with_parent", [True, False])
def test_a_window_on_its_way_out_still_hears_its_list_after_a_garbage_collection(with_parent):
    # With `deleteLater()` alone the window's Python part went here, and a choice in its list (Qt makes one when the list
    # gets the keyboard focus) called an emptied function: QGIS crashed (found 2026-12-26).
    window, heard = QMainWindow(), []
    dialog = Chooser(window if with_parent else None, heard)
    part, its_list = weakref.ref(dialog), dialog.list
    dialog.accept()
    closing.delete_later(dialog)
    closing.delete_later(dialog)  # (asked twice: the same)
    del dialog
    gc.collect()
    assert part() is not None
    its_list.setCurrentRow(1)
    assert heard == [1]
    # Deleted by Qt: nothing of it stays.
    del its_list
    for _ in range(3):  # (then PyQt's own part of the connections)
        _deleted_now()
        APP.processEvents()
    gc.collect()
    assert part() is None and not closing._going and not closing._gone


def test_a_part_holding_its_window_is_deleted_before_the_window():
    # Let go of while Qt deleted it, the label took the window it held (the last to hold it) with it: deleted twice.
    window = QMainWindow()
    label = QLabel(window)
    label.window_held = window
    held = weakref.ref(window)
    closing.delete_later(label)
    del window, label
    _deleted_now()
    gc.collect()
    assert held() is not None
    for _ in range(2):
        APP.processEvents()
    gc.collect()
    assert held() is None


def test_the_plugin_deletes_its_parts_this_way_only():
    # Its own thread's reply (ai_runtime: nothing else hears it), and a part's own deleteLater going on to Qt's.
    allowed = {"qgis_io/closing.py", "qgis_io/ai_runtime.py"}
    plain = re.compile(r"(?<!super\(\))\.deleteLater\(\)")
    found = [f"{path.relative_to(MIKAGE).as_posix()}:{n}" for path in sorted(MIKAGE.rglob("*.py"))
             if "tests" not in path.relative_to(MIKAGE).parts and path.relative_to(MIKAGE).as_posix() not in allowed
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if plain.search(line.split("#")[0])]
    assert not found, "closing.delete_later を使う: " + "、".join(found)
