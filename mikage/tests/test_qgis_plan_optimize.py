"""「最適化」 in 「撮像計画ファイル出力」: one button from step to step (計算 → 最適化 → 止める → 最適化済み → 最適化し直す), and back."""
import pytest

pytest.importorskip("qgis.core")

from qgis.PyQt.QtCore import QDate, Qt  # noqa: E402

from mikage.core.request.optimize import outcome_of  # noqa: E402
from mikage.tests.plan_world import DAY, broken, world  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_requests import plugin  # noqa: E402,F401 (a fixture)
from mikage.ui.plan_file_dock import RESULT_COLUMN  # noqa: E402


@pytest.fixture(scope="module")
def made():
    return world(1)


@pytest.fixture
def dock(plugin, made, monkeypatch):  # noqa: F811
    monkeypatch.setattr("mikage.core.request.optimize.improved.__defaults__", (300, None, None))
    p, _iface, _fake, _tmp = plugin
    daily = p.api.plan_files
    daily.show()
    daily.day.setDate(QDate(DAY.year, DAY.month, DAY.day))
    assert step(daily) == ("計算", True, False, False)
    daily.plan = made.plan()
    daily.render()
    return daily


def step(daily):
    """What the button says, whether it can be pressed, and whether 「計算し直す」 and 「最適化前の案に戻す」 are beside it."""
    return (daily.run_button.text(), daily.run_button.isEnabled(), not daily.again_button.isHidden(), not daily.back_button.isHidden())


def test_the_button_goes_from_step_to_step(dock, made):
    was = outcome_of(dock.plan.candidates)
    assert step(dock) == ("最適化", True, True, False) and dock.improved_line.isHidden()
    dock.run_button.click()
    # While it runs the plan shown is the one of 「計算」, and the button stops it.
    assert step(dock) == ("止める", True, False, False) and "最適化中" in dock.status.text()
    assert outcome_of(dock.plan.candidates) == was and not dock.write_button.isEnabled()
    assert wait_for(lambda: dock.task is None), dock.status.text()
    assert step(dock) == ("最適化済み", False, True, True)
    assert broken(made, dock.plan) == [] and outcome_of(dock.plan.candidates) != was
    line = dock.improved_line.text()
    assert line.startswith("最適化: 採用 ") and "入った" in line and not dock.improved_line.isHidden()
    assert "入った: 依頼" in dock.improved_line.toolTip()
    assert "採用 %d 件" % dock.plan.kept.after in dock.status.text() and dock.write_button.isEnabled()
    # The order is no more what decides: 上へ・下へ are for the plan of 「計算」.
    assert not dock.up_button.isEnabled() and "最適化前の案に戻す" in dock.up_button.toolTip() and dock.reset_button.isEnabled()
    dock.table.selectRow(1)
    order = [c.key for c in dock.plan.candidates]
    dock.move(-1)
    assert [c.key for c in dock.plan.candidates] == order


def test_a_change_by_hand_after_it_and_back(dock, made):
    was = outcome_of(dock.plan.candidates)
    dock.run_button.click()
    assert wait_for(lambda: dock.task is None), dock.status.text()
    improved = outcome_of(dock.plan.candidates)
    row = next(i for i, c in enumerate(dock.shown) if c.result == "採用" and c.main is None)
    key = dock.shown[row].key
    dock.model.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
    assert wait_for(lambda: dock.run_button.text() == "最適化し直す")
    assert step(dock) == ("最適化し直す", True, True, True)
    assert next(c for c in dock.plan.candidates if c.key == key).result == "見送り" and broken(made, dock.plan) == []
    # Undone by hand: the plan is the improved one again.
    dock.reset_button.click()
    assert step(dock)[0] == "最適化済み" and outcome_of(dock.plan.candidates) == improved
    dock.back_button.click()
    assert step(dock) == ("最適化", True, True, False) and outcome_of(dock.plan.candidates) == was
    assert dock.improved_line.isHidden() and dock.up_button.isEnabled() and dock.up_button.toolTip() == ""


def test_another_day_is_to_be_worked_out_first(dock):
    dock.day.setDate(QDate(DAY.year, DAY.month, DAY.day + 1))
    assert step(dock) == ("計算", True, False, False)
    dock.day.setDate(QDate(DAY.year, DAY.month, DAY.day))
    assert step(dock) == ("最適化", True, True, False)


def test_stopped_it_shows_the_plan_so_far(dock, made, monkeypatch):
    monkeypatch.setattr("mikage.core.request.optimize.improved.__defaults__", (10 ** 6, None, None))
    dock.run_button.click()
    dock.run_button.click()
    assert not dock.run_button.isEnabled()
    assert wait_for(lambda: dock.task is None), dock.status.text()
    assert dock.plan.kept is not None and dock.improved_line.text().endswith("途中で停止") and broken(made, dock.plan) == []
    assert step(dock) == ("最適化し直す", True, True, True)


def test_another_ledger_chosen_meanwhile_drops_it(dock, monkeypatch):
    monkeypatch.setattr("mikage.core.request.optimize.improved.__defaults__", (10 ** 6, None, None))
    dock.run_button.click()
    dock._store_chosen(0)
    assert wait_for(lambda: dock.task is None), dock.status.text()
    assert dock.plan is None and step(dock) == ("計算", True, False, False)


def test_one_left_out_says_what_is_in_its_way(dock):
    dock.run_button.click()
    assert wait_for(lambda: dock.task is None), dock.status.text()
    texts = [dock.model.item(i, RESULT_COLUMN).text() for i in range(dock.model.rowCount())]
    assert any("衛星の空きなし（撮像間隔・1 日の回数）・重なる依頼: 依頼" in t for t in texts), texts
