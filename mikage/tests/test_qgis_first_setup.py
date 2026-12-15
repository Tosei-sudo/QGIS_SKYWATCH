"""「最初の設定」: shown only on the first start in a profile, the roles' docks, docks in windows of their own, own settings."""
import pytest

qgis_core = pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from mikage.qgis_io import qsettings  # noqa: E402
from mikage.qgis_io import roles_io, settings  # noqa: E402
from mikage.qgis_io.prefs import observations as obs_prefs  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui import first_setup  # noqa: E402


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    QgsSettings().remove("mikage")
    monkeypatch.setattr(first_setup, "ENABLED", True)
    yield
    QgsSettings().remove("mikage")


def start(fresh=True):
    from mikage import classFactory

    iface = FakeIface()
    iface.window.resize(1400, 900)
    if fresh:  # as on a profile the plugin never ran in
        QgsSettings().remove("mikage")
    plugin = classFactory(iface)
    plugin.initGui()
    return plugin


def open_names(plugin):
    return sorted(n for n, d in plugin.docks.items() if d.isVisible())


def test_the_page_comes_on_the_first_start_only():
    plugin = start()
    wait_for(lambda: plugin.setup_dialog is not None and plugin.setup_dialog.isVisible(), ms=5000)
    page = plugin.setup_dialog
    assert page.windowTitle() == "最初の設定" and page.first
    # The roles to tick, as many as the person likes; none ticked at first.
    assert list(page.role_checks) == ["撮像計画の担当", "撮像を依頼する人", "観測記録の担当", "画像判読", "AI 学習の担当", "判読練習の指導者", "管理者"]
    assert page.chosen_roles() == []
    assert "観測記録" in page.role_checks["観測記録の担当"].toolTip()  # the docks it opens
    assert page.where.text().startswith("この PC だけに保存")  # no table of roles in the settings file
    # Nothing drawn over anything else: no text cut to fewer lines than it needs, nothing squeezed sideways.
    from qgis.PyQt.QtWidgets import QLabel

    APP.processEvents()
    assert page.width() >= page.minimumSizeHint().width()
    short = [lab.text() for lab in page.findChildren(QLabel)
             if lab.isVisible() and lab.wordWrap() and lab.height() < lab.heightForWidth(lab.width())]
    assert short == []
    page.reject()  # 「あとで」 also counts: not again
    plugin.unload()
    assert QgsSettings().value(qsettings.key(first_setup.DONE_KEY)) == "1"
    plugin = start(fresh=False)
    APP.processEvents()
    assert not first_setup.is_first_start() and plugin.setup_dialog is None
    plugin.unload()


def test_an_update_of_a_profile_used_before_shows_nothing():
    # Before this page: the plugin's settings are there, the mark is not.
    QgsSettings().setValue("mikage/recorder", "山田")
    assert not first_setup.is_first_start()
    assert QgsSettings().value(qsettings.key(first_setup.DONE_KEY)) == "1"


def test_a_role_with_docks_in_windows_of_their_own_and_own_settings():
    plugin = start()
    wait_for(lambda: plugin.setup_dialog is not None, ms=5000)
    page = plugin.setup_dialog
    page.role_checks["観測記録の担当"].setChecked(True)
    page.floating.setChecked(True)
    page.recorder.setText("  佐藤 ")
    page.points.setCurrentIndex(1)
    page.notation.setCurrentIndex(page.notation.findData("mgrs"))
    page.accept()
    APP.processEvents()
    assert open_names(plugin) == ["SatObsAiResults", "SatObsEnhance", "SatObsImageCatalog", "SatObsObservations", "SatObsTaxonomy"]
    # Every dock in its own window, the closed ones too (so they open as windows later), within the screen.
    assert all(d.isFloating() for d in plugin.docks.values())
    shown = [plugin.docks[n].geometry().topLeft() for n in open_names(plugin)]
    assert len(set((p.x(), p.y()) for p in shown)) == len(shown)  # cascaded, not on top of each other
    assert first_setup.docks_floating() and first_setup.roles() == ["観測記録の担当"]
    assert plugin.dock_layouts.store.last == "観測記録の担当"
    obs = plugin.docks["SatObsObservations"]
    assert settings.recorder_setting() == "佐藤" and obs.observer_input.text() == "佐藤"
    assert obs_prefs.point_count_setting() == 2 and obs.points == 2 and obs.points_select.currentData() == 2
    assert not obs.active  # choosing the clicks does not start recording
    assert plugin.coordinates.notation == "mgrs"

    # With windows chosen, another layout and 「ドックを初期位置に戻す」 open their docks as windows too.
    assert plugin.dock_layouts.use("画像判読")
    assert all(plugin.docks[n].isFloating() for n in open_names(plugin))
    plugin.place_docks()
    assert all(d.isFloating() for d in plugin.docks.values())

    # From the menu again: back to joined to the main window.
    page = plugin.open_first_setup()
    assert page.windowTitle() == "担当と個人設定" and page.floating.isChecked() and page.chosen_roles() == ["観測記録の担当"]
    assert page.recorder.text() == "佐藤"
    page.role_checks["観測記録の担当"].setChecked(False)
    page.role_checks["撮像計画の担当"].setChecked(True)
    page.joined.setChecked(True)
    page.accept()
    APP.processEvents()
    assert not first_setup.docks_floating()
    assert not any(d.isFloating() for d in plugin.docks.values())
    assert "SatObsImagingPlan" in open_names(plugin) and "SatObsObservations" not in open_names(plugin)
    plugin.unload()


def test_no_role_keeps_the_docks():
    plugin = start()
    wait_for(lambda: plugin.setup_dialog is not None, ms=5000)
    before = open_names(plugin)
    page = plugin.setup_dialog
    page.accept()
    APP.processEvents()
    assert open_names(plugin) == before and not any(d.isFloating() for d in plugin.docks.values())
    assert first_setup.roles() == [] and roles_io.chosen_before()
    plugin.unload()


def test_two_roles_open_their_docks_together():
    plugin = start()
    wait_for(lambda: plugin.setup_dialog is not None, ms=5000)
    page = plugin.setup_dialog
    page.role_checks["撮像を依頼する人"].setChecked(True)
    page.role_checks["画像判読"].setChecked(True)
    page.accept()
    APP.processEvents()
    # 撮像を依頼する人: 撮像依頼・撮像予定・地点ごとの撮像予定; 画像判読: カタログ・観測記録・画像補正・影から高さ・スペクトル.
    opened = open_names(plugin)
    assert {"SatObsRequests", "SatObsSchedule", "SatObsPlaceSchedule", "SatObsImageCatalog", "SatObsObservations"} <= set(opened)
    assert first_setup.roles() == ["撮像を依頼する人", "画像判読"]
    assert plugin.dock_layouts.store.last == ""  # no one layout of these
    # Each side of the window: the first role's group in front, the other's docks as tabs with it.
    window = plugin.iface.window
    right = [n for n in opened if window.dockWidgetArea(plugin.docks[n]) == Qt.DockWidgetArea.RightDockWidgetArea]
    assert "SatObsRequests" in right and len(right) >= 2
    plugin.unload()


def test_the_docks_stay_where_they_are_when_asked():
    plugin = start()
    wait_for(lambda: plugin.setup_dialog is not None, ms=5000)
    before = open_names(plugin)
    page = plugin.setup_dialog
    page.role_checks["撮像計画の担当"].setChecked(True)
    page.relayout.setChecked(False)
    page.accept()
    APP.processEvents()
    # Only the docks of features the roles do not have went away (観測記録 is the observers').
    assert open_names(plugin) == [n for n in before if plugin.allows(plugin._dock_features.get(n, ""))]
    plugin.unload()


def test_the_look_is_chosen_here(monkeypatch):
    """「画面の見た目」 (tsudo 2026-12-08 「標準/スマートにしようか」): 標準 unless chosen; the open docks redrawn at once."""
    from mikage.ui import theme

    kept = {}
    monkeypatch.setattr(theme, "qsettings", type("Kept", (), {
        "pref": staticmethod(lambda name, default="": kept.get(name, default)),
        "set_pref": staticmethod(lambda name, value: kept.__setitem__(name, value)),
        "profile_folder": staticmethod(qsettings.profile_folder),
    }))
    plugin = start()
    wait_for(lambda: plugin.setup_dialog is not None, ms=5000)
    page = plugin.setup_dialog
    assert [page.look.itemText(i) for i in range(page.look.count())] == ["標準", "スマート"]
    assert page.look.currentData() == theme.STANDARD
    page.look.setCurrentIndex(page.look.findData(theme.SMART))
    page.accept()
    APP.processEvents()
    assert kept == {"look": "smart"} and theme.look() == theme.SMART
    assert "QDockWidget::title" in plugin.docks["SatObsObservations"].styleSheet()
    page = plugin.open_first_setup()
    assert page.look.currentData() == theme.SMART
    page.look.setCurrentIndex(page.look.findData(theme.STANDARD))
    page.accept()
    assert theme.look() == theme.STANDARD and plugin.docks["SatObsObservations"].styleSheet() == ""
    plugin.unload()


def test_the_time_zone_is_chosen_here():
    """
    「時刻の表示」 (tsudo 2026-12-15 「日本時間とUTCで個人で切り替えられるように」): 日本時間 unless chosen, kept per person;
    the open docks drawn again at once (their lists and time boxes).
    """
    from mikage.core import time_display

    plugin = start()
    wait_for(lambda: plugin.setup_dialog is not None, ms=5000)
    page = plugin.setup_dialog
    assert [page.time_zone.itemText(i) for i in range(page.time_zone.count())] == ["日本時間", "UTC"]
    assert page.time_zone.currentData() == "jst"
    obs = plugin.docks["SatObsObservations"]
    drawn = []
    render = obs.render
    obs.render = lambda: (drawn.append(1), render())
    page.time_zone.setCurrentIndex(page.time_zone.findData("utc"))
    page.accept()
    APP.processEvents()
    assert settings.time_zone_choice() == "utc" and time_display.is_utc()
    assert drawn == [1]
    assert obs.list_time.displayFormat().endswith("'UTC'")
    page = plugin.open_first_setup()
    assert page.time_zone.currentData() == "utc"
    page.time_zone.setCurrentIndex(page.time_zone.findData("jst"))
    page.accept()
    assert settings.time_zone_choice() == "jst" and not time_display.is_utc()
    assert not obs.list_time.displayFormat().endswith("'UTC'")
    plugin.unload()
