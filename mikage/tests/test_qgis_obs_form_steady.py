"""
The record form of the observation dock stays put (tsudo 2026-12-02: 「分類の選択肢の数によって、同じモノでも選択ボタンの
位置が変わるのが非常にストレス」 and 「継続候補と長さからの候補が出たとき、ちょっと見切れている気がする」): its kind
buttons do not move as levels are chosen (ui/kind_levels.py captions' width, form.py _hold_form), it is in view once
filled (docks.py scroll_to); and 「記録したらクリック記録を止める」 (管理 ▸ 設定, opt-in).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QMainWindow, QToolButton, QWidget  # noqa: E402

from mikage.core.obs.taxonomy import Taxon  # noqa: E402
from mikage.qgis_io.prefs import observations as obs_prefs  # noqa: E402
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401
from mikage.tests.test_qgis_size_candidates import TAXA, measure  # noqa: E402
from mikage.ui.kind_levels import level_captions  # noqa: E402

#: 船舶 with 12 kinds of 10 classes each (its rows take two lines and more), and 航空機.
MANY = [{"name": "船舶", "levels": ["大分類", "艦種"], "children": [
    {"name": f"種別{i}", "children": [{"name": f"級{i}-{j}"} for j in range(10)]} for i in range(12)]},
    {"name": "航空機", "children": [{"name": "哨戒機"}]}]


def settle() -> None:
    for _ in range(6):
        QApplication.processEvents()


@pytest.fixture
def docked(plugin):
    """The dock in a window (as in QGIS: its body scrolls), `height` tall, 560 wide."""
    p, iface, dock, layers, tmp_path = plugin
    win = QMainWindow()
    win.setCentralWidget(QWidget())
    win.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)

    def show(height: int, width: int = 560):
        win.resize(1400, height)
        win.show()
        win.resizeDocks([dock], [width], Qt.Orientation.Horizontal)
        settle()
        return dock

    yield show
    win.removeDockWidget(dock)
    dock.setParent(None)
    win.deleteLater()


def at(dock, text: str) -> tuple[int, int]:
    """Where a level button is on the dock's screen."""
    settle()
    [b] = [b for b in dock.kind_levels.buttons() if b.text() == text]
    view = dock.widget().viewport()
    p = b.mapTo(view, b.rect().topLeft())
    return p.x(), p.y()


def in_view(dock, widget) -> bool:
    scroll = dock.widget()
    top = widget.mapTo(scroll.widget(), widget.rect().topLeft()).y() - scroll.verticalScrollBar().value()
    return top >= 0 and top + widget.height() <= scroll.viewport().height()


@pytest.mark.parametrize("height", [1400, 800])
def test_the_kind_buttons_stay_where_they_are_while_levels_are_chosen(docked, height):
    # A tall dock (the list fills the room, the form was at its bottom and rose with each row) and a short one (it scrolls).
    dock = docked(height)
    assert dock.book.set_taxonomy(MANY)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    first = at(dock, "船舶")
    dock.kind_levels.press("船舶")
    assert at(dock, "船舶") == first
    kind = at(dock, "種別0")
    dock.kind_levels.press("種別0")
    assert at(dock, "船舶") == first and at(dock, "種別0") == kind
    dock.kind_levels.press("級0-3")
    assert at(dock, "船舶") == first and at(dock, "種別0") == kind
    # Back up the levels, too.
    dock.kind_levels.press("種別0")
    assert at(dock, "船舶") == first and at(dock, "種別0") == kind
    dock.kind_levels.press("船舶")
    assert at(dock, "船舶") == first
    # The next record's form leaves room for the tallest one so far (in a tall dock: it fits once grown), and every one
    # after it opens there.
    dock.close_form()
    settle()
    assert dock.table.maximumHeight() > 10000
    dock.map_clicked(139.71, 35.61, None)
    second = at(dock, "船舶")
    for t in ("船舶", "種別0", "級0-3"):
        dock.kind_levels.press(t)
        assert at(dock, "船舶") == second
    if height == 1400:
        assert in_view(dock, dock.form)
    dock.close_form()
    dock.map_clicked(139.72, 35.62, None)
    assert at(dock, "船舶") == second
    dock.kind_levels.press("航空機")
    assert at(dock, "航空機")[1] == second[1]


def test_the_captions_column_is_as_wide_as_any_caption_of_the_classification():
    # 「第 3 階層」 (a level without a name) and 「艦名」 (what individuals are called) are counted before they are shown.
    taxa = [Taxon(["船舶"], levels=["大分類", "艦種"], name_label="艦名"), Taxon(["船舶", "護衛艦"]), Taxon(["船舶", "護衛艦", "あ級"]),
            Taxon(["航空機"])]
    assert level_captions(taxa) == {"大分類", "艦種", "第 3 階層", "艦名"}
    assert level_captions([]) == set()


def test_the_form_is_in_view_once_its_candidates_are_in(docked):
    # A short dock: the form with 同一候補 and 長さから is taller than the room under the list; it is scrolled to whole.
    dock = docked(700, 380)
    assert dock.book.set_taxonomy(TAXA)
    measure(dock)
    dock.object_input.setText("タンカーA")
    dock.kind_input.setText("船舶 > タンカー > A型")
    dock.submit()
    dock.step(1)
    measure(dock)
    settle()
    assert dock.candidates_box.isVisible() and dock.size_box.isVisible()
    assert in_view(dock, dock.form)
    # The form stays where it is as a candidate is chosen (it fills the kind, its levels come under it).
    top = dock.object_input.mapTo(dock, dock.object_input.rect().topLeft())
    next(b for b in dock.size_box.findChildren(QToolButton) if b.text().startswith("A型")).click()
    settle()
    assert dock.kind_input.text() == "船舶 > タンカー > A型"
    assert dock.object_input.mapTo(dock, dock.object_input.rect().topLeft()) == top


def test_recording_stops_after_a_record_only_when_chosen(plugin):
    p, iface, dock, layers, tmp_path = plugin
    # Off as it starts: recording goes on after a record.
    assert not dock.stop_after_check.isChecked() and not obs_prefs.stop_after_record()
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.kind_input.setText("船舶")
    dock.submit()
    assert dock.active and dock.canvas.mapTool() is dock.tool and len(dock.book.living()) == 1
    # On (「管理 ▸ 設定」, kept per PC): the record saved, recording stops and the map's tool is back.
    dock.stop_after_check.setChecked(True)
    assert obs_prefs.stop_after_record()
    dock.map_clicked(139.71, 35.61, None)
    dock.kind_input.setText("船舶")
    dock.submit()
    assert not dock.active and dock.canvas.mapTool() is not dock.tool and not dock.record_button.isChecked()
    assert len(dock.book.living()) == 2 and not dock.form.isVisible()
    # 消失 of a thing carried over too.
    dock.set_active(True)
    [a, _b] = dock.book.living()
    dock.step(1)
    dock.open_form(a.lon, a.lat, source=a)
    dock.submit(False)
    assert not dock.active
    # Not in 連続 (made for many in a row): a record changed meanwhile, recording goes on.
    dock.step(-1)
    dock.set_many_mode("stamp")
    assert dock.many.mode == "stamp" and dock.active
    dock.open_form(a.lon, a.lat, editing=a)
    dock.submit()
    assert dock.active
    dock.set_many_mode("")
    dock.stop_after_check.setChecked(False)
    assert not obs_prefs.stop_after_record()


def test_the_map_has_the_keys_after_a_record_not_the_next_box_of_the_window(plugin):
    # (「補正」 on the toolbar came next: Space, to pan, turned it and DRA off.)
    p, iface, dock, layers, tmp_path = plugin
    window = dock.canvas.window()
    window.show()
    dock.show()
    window.activateWindow()
    QApplication.setActiveWindow(window)
    settle()
    assert dock.window() is window
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    settle()
    assert QApplication.focusWidget() is dock.object_input
    dock.kind_input.setText("船舶")
    QTest.keyClick(dock.object_input, Qt.Key.Key_Return)
    settle()
    assert not dock.form.isVisible() and len(dock.book.living()) == 1
    assert QApplication.focusWidget() is dock.canvas
    # Keys elsewhere than in the form stay there.
    dock.map_clicked(139.71, 35.61, None)
    dock.record_button.setFocus()
    dock.close_form()
    assert QApplication.focusWidget() is dock.record_button
