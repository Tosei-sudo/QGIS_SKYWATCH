"""
A date typed or pasted whole into a date box is the date written, and the wheel over a dock or a form changes no choice that
was not clicked (2026-12-28, ありえない操作の検証: 「2027-01-10」 typed after Ctrl+A was saved as 2026-01-10).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QDate, QDateTime, Qt, QTime  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QComboBox, QDateEdit, QDateTimeEdit, QDialog, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

from mikage.core.request.model import ImagingRequest  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface  # noqa: E402
from mikage.tests.test_qgis_tab_wheel import wheel  # noqa: E402
from mikage.ui.date_keys import guard_dates  # noqa: E402
from mikage.ui.docks import PluginDock  # noqa: E402
from mikage.ui.fit import VerticalScroll, fit_text  # noqa: E402
from mikage.ui.request_form import RequestForm  # noqa: E402

NOW = QDateTime(QDate(2026, 12, 29), QTime(20, 18))


@pytest.fixture
def box():
    made = []

    def make(fmt="yyyy-MM-dd", kind=None):
        window = QWidget()
        layout = QVBoxLayout(window)
        before = QLineEdit()
        b = (kind or (QDateTimeEdit if "HH" in fmt else QDateEdit))()
        b.setCalendarPopup(True)
        b.setDisplayFormat(fmt)
        b.setDateTime(NOW)
        layout.addWidget(before)
        layout.addWidget(b)
        window.show()
        window.keys = guard_dates(window)
        made.append(window)
        APP.processEvents()
        return b

    yield make
    for w in made:
        w.close()
        w.deleteLater()


def enter(b, how: str) -> None:
    """The ways into a box: all of it selected (Ctrl+A), its first section (Tab, double click), a click at its start."""
    b.setSelectedSection(b.sectionAt(0))
    if how == "all":
        QTest.keyClick(b, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    elif how == "click":
        b.lineEdit().deselect()
        b.lineEdit().setCursorPosition(0)


def said(b) -> str:
    return b.dateTime().toString("yyyy-MM-dd HH:mm")


@pytest.mark.parametrize("how", ["all", "section", "click"])
@pytest.mark.parametrize("text, day", [("2027-01-10", "2027-01-10"), ("20270110", "2027-01-10"), ("2027/1/5", "2027-01-05"),
                                       ("2028.2.29", "2028-02-29"), ("2026-12-01", "2026-12-01")])
def test_a_day_typed_whole_is_the_day_written(box, how, text, day):
    b = box()
    enter(b, how)
    QTest.keyClicks(b, text)
    QTest.keyClick(b, Qt.Key.Key_Tab)
    assert said(b) == f"{day} 20:18"


@pytest.mark.parametrize("how", ["all", "section", "click"])
@pytest.mark.parametrize("fmt", ["yyyy-MM-dd HH:mm", "yyyy-MM-dd HH:mm 'UTC'"])
def test_a_time_typed_whole_is_the_time_written(box, how, fmt):
    b = box(fmt)
    enter(b, how)
    QTest.keyClicks(b, "2027/1/5 8:05")
    QTest.keyClick(b, Qt.Key.Key_Tab)
    assert said(b) == "2027-01-05 08:05"


def test_one_section_typed_over_leaves_the_others(box):
    b = box("yyyy-MM-dd HH:mm")
    b.setSelectedSection(QDateTimeEdit.Section.DaySection)
    b.lineEdit().deselect()
    QTest.keyClicks(b, "05")
    QTest.keyClick(b, Qt.Key.Key_Tab)
    assert said(b) == "2026-12-05 20:18"
    # A digit taken away and another typed in its place, as Qt does.
    b.setSelectedSection(QDateTimeEdit.Section.MinuteSection)
    QTest.keyClick(b, Qt.Key.Key_End)
    QTest.keyClick(b, Qt.Key.Key_Backspace)
    QTest.keyClicks(b, "5")
    QTest.keyClick(b, Qt.Key.Key_Tab)
    assert said(b) == "2026-12-05 20:15"
    # A digit too many at the end of a day is not a day of its own.
    b = box()
    enter(b, "all")
    QTest.keyClicks(b, "2027-01-105")
    assert said(b) == "2027-01-10 20:18"


@pytest.mark.parametrize("fmt, text, want", [
    ("yyyy-MM-dd", "2027/01/10", "2027-01-10 20:18"), ("yyyy-MM-dd", " 2027-1-5\n", "2027-01-05 20:18"),
    ("yyyy-MM-dd", "２０２７年１月１０日", "2027-01-10 20:18"), ("yyyy-MM-dd", "2027-01-10 08:30", "2027-01-10 20:18"),
    ("yyyy-MM-dd HH:mm", "2027/01/10 8:30", "2027-01-10 08:30"), ("yyyy-MM-dd HH:mm", "2027/01/10", "2027-01-10 20:18"),
    # Not a date, or in a zone of its own: left as it was.
    ("yyyy-MM-dd", "横須賀", "2026-12-29 20:18"),
    ("yyyy-MM-dd HH:mm", "2027-01-10T08:30:00Z", "2026-12-29 20:18"), ("yyyy-MM-dd HH:mm", "2027-01-10T08:30+09:00", "2026-12-29 20:18"),
])
def test_a_date_pasted_is_read_however_it_is_written(box, fmt, text, want):
    b = box(fmt)
    for how in ("all", "section"):
        b.setDateTime(NOW)
        enter(b, how)
        QApplication.clipboard().setText(text)
        QTest.keyClick(b, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        assert said(b) == want


def test_a_day_outside_the_boxs_range_is_not_taken(box):
    b = box()
    b.setMinimumDate(QDate(2026, 1, 1))
    QApplication.clipboard().setText("2020-01-01")
    enter(b, "all")
    QTest.keyClick(b, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert said(b) == "2026-12-29 20:18"


def test_the_request_forms_period_is_the_one_typed():
    saved = []
    form = RequestForm(FakeIface(), ImagingRequest(id=""), saved.append)
    form.show()
    APP.processEvents()
    form.start.setDate(QDate(2026, 12, 29))
    form.end.setDate(QDate(2026, 12, 29))
    for b, text in ((form.start, "2027-01-10"), (form.end, "2027-01-20")):
        enter(b, "all")
        QTest.keyClicks(b, text)
        QTest.keyClick(b, Qt.Key.Key_Tab)
    assert (form.start.date(), form.end.date()) == (QDate(2027, 1, 10), QDate(2027, 1, 20))
    form.close()
    form.deleteLater()


def _choice(layout) -> QComboBox:
    c = QComboBox()
    c.addItems(["一", "二", "三"])
    layout.addWidget(c)
    return c


def test_the_wheel_over_a_choice_not_clicked_scrolls_every_dock_and_form():
    dock = PluginDock("WheelTrial", "試し", None, lambda: None)
    in_dock = _choice(dock.body)
    window = QDialog()
    form = QWidget()
    in_form = _choice(QVBoxLayout(form))
    scroll = VerticalScroll()
    scroll.setWidget(form)
    QVBoxLayout(window).addWidget(scroll)
    for w in (dock, fit_text(window)):
        w.show()
    APP.processEvents()
    for c in (in_dock, in_form):
        c.clearFocus()
        # Before: 「二」, chosen by scrolling past it.
        assert not wheel(c)
        assert c.currentText() == "一"
    for w in (dock, window):
        w.close()
        w.deleteLater()
