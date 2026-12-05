"""
The wheel over a dock's tabs scrolls the dock and never turns the tab
(tsudo 2026-12-05: 「観測記録の、基本と詳細のタブのところでホイール回すと
よくわかんない画面に飛ばされる」). Qt turns to the next tab with the wheel,
and Qt 5 also onto a hidden one: the record form's 「可動部」 page (hidden
while the class has no parts) came up with no tab lit (ui/wheel_guard.py).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QPoint, QPointF, Qt  # noqa: E402
from qgis.PyQt.QtGui import QWheelEvent  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QTabBar, QTabWidget, QWidget  # noqa: E402

from mikage.tests.qgis_fakes import FakeIface  # noqa: E402
from mikage.tests.test_qgis_observations import plugin as obs_plugin  # noqa: E402,F401
from mikage.ui.wheel_guard import guard_tabs  # noqa: E402


def wheel(widget, steps: int = -1) -> bool:
    """
    A wheel turn sent to `widget` (down: negative); whether it took it. One
    not taken goes on to the parents, the dock's scroll area, which scrolls
    (Qt hands on only real turns, not one sent from here: checked under Xvfb).
    """
    event = QWheelEvent(QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))), QPoint(0, 0), QPoint(0, 120 * steps),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)
    return event.isAccepted()


def test_the_wheel_over_the_record_forms_tabs_scrolls_the_dock_and_keeps_the_tab(obs_plugin):
    p, iface, dock, layers, _ = obs_plugin
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    APP.processEvents()
    tabs = dock.form_tabs
    parts = tabs.indexOf(dock.parts_page)
    assert tabs.currentWidget() is dock.basic_page and not tabs.isTabVisible(parts)
    for _ in range(3):
        assert not wheel(tabs.tabBar())
    # Before: 「詳細」, then the hidden 「可動部」 (an empty page, no tab lit).
    assert tabs.currentWidget() is dock.basic_page
    assert not wheel(tabs.tabBar(), 3)
    assert tabs.currentWidget() is dock.basic_page
    # A click still turns it.
    tabs.tabBar().setCurrentIndex(1)
    assert tabs.currentWidget() is dock.detail_page
    wheel(tabs.tabBar())
    assert tabs.currentWidget() is dock.detail_page
    # The dock's own tabs 「記録」「管理」 too.
    dock.tabs.setCurrentIndex(dock.record_tab)
    wheel(dock.tabs.tabBar())
    wheel(dock.tabs.tabBar())
    assert dock.tabs.currentIndex() == dock.record_tab


def test_tabs_made_after_the_dock_was_shown_are_kept_the_next_time(obs_plugin):
    p, iface, dock, layers, _ = obs_plugin
    late = QTabWidget(dock.manage_page)
    for name in ("一", "二", "三"):
        late.addTab(QWidget(), name)
    guard = dock.tab_guard
    dock.hide()
    dock.show()
    assert dock.tab_guard is guard
    wheel(late.tabBar())
    assert late.currentIndex() == 0


def test_guard_tabs_leaves_the_tabs_to_clicks_and_keys():
    holder = QWidget()
    tabs = QTabWidget(holder)
    for name in ("基本", "詳細", "可動部"):
        tabs.addTab(QWidget(), name)
    tabs.setTabVisible(2, False)
    holder.show()
    APP.processEvents()
    wheel(tabs.tabBar())
    wheel(tabs.tabBar())
    assert tabs.currentIndex() == 2  # Qt 5's own: the hidden tab
    tabs.setCurrentIndex(0)
    guard_tabs(holder)
    guard_tabs(holder)  # twice: once
    for _ in range(3):
        wheel(tabs.tabBar())
    assert tabs.currentIndex() == 0
    tabs.tabBar().setCurrentIndex(1)
    assert tabs.currentIndex() == 1


@pytest.fixture
def full_plugin():
    from mikage import classFactory

    QgsSettings().remove("mikage")
    iface = FakeIface()
    plugin = classFactory(iface)
    plugin.initGui()
    APP.processEvents()
    yield plugin
    plugin.unload()
    QgsSettings().remove("mikage")


def test_no_docks_tabs_turn_with_the_wheel(full_plugin):
    """Every dock with tabs (観測記録, 画像補正, 建物, 組織, イベント, 分類体系…): the wheel leaves the tab as it was."""
    turned = []
    seen = 0
    for name, dock in full_plugin.docks.items():
        dock.show()
        APP.processEvents()
        for bar in dock.findChildren(QTabBar):
            if bar.count() < 2:
                continue
            seen += 1
            before = bar.currentIndex()
            for _ in range(bar.count()):
                wheel(bar)
            wheel(bar, 1)
            if bar.currentIndex() != before:
                turned.append((name, [bar.tabText(i) for i in range(bar.count())]))
    assert seen >= 5
    assert not turned
