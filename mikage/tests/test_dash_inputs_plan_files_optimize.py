"""
「最適化」 from the dashboard's part 撮像計画ファイル出力 (core/dash_inputs/plan_files.py, core/request/day_view.py): the
change among the hand's others, stopping it, and the plan found remembered when the web tool works the day out.
"""
import threading
import time
from datetime import timedelta

import pytest

from mikage.core.dash_inputs import plan_files
from mikage.core.dash_inputs.common import InputError
from mikage.core.request import day_tool, optimize
from mikage.core.request.day_files import day_text
from mikage.core.request.day_remote import DailyService, Remote, RemoteStopped
from mikage.core.request.day_view import ChangeError, apply_change, remembered, view_of
from mikage.core.request.model import jst_day
from mikage.tests.plan_world import world as made_up
from mikage.tests.test_dash_inputs_plan_files import call, world  # noqa: F401 (world: the fixture)
from mikage.tests.test_day_material import NOW, local_day, material_of, sample, settings_restored, through_zip  # noqa: F401 (fixtures)


@pytest.fixture
def panel(world):  # noqa: F811
    """The panel 「p」 with a made-up day worked out on this PC: (the window, its session, the view)."""
    inputs, _env, _fake, _out = world
    w = made_up(1, n=40, sats=4)
    plan = w.plan()
    store = inputs.env.config().request_stores[0]
    s = plan_files.Session(plan, store, [], day_text(plan, [], False), time.monotonic())
    inputs.kept.setdefault("plan_files", plan_files.OrderedDict())["p"] = s
    return inputs, s, view_of(plan, store.label, s.text, [], NOW)


def change(inputs, **body):
    return call(inputs, "/change", {"session": "p", **body})


def test_the_step_goes_on_with_the_plan(panel):
    inputs, _s, first = panel
    assert first["improve"] == {"stage": "最適化", "text": "", "names": "", "kept": None}
    better = change(inputs, op="optimize")
    assert better["improve"]["stage"] == "最適化済み" and better["improve"]["text"].startswith("最適化: 採用 ")
    assert better["improve"]["kept"]["shots"] and better["stamp"] != first["stamp"]
    assert better["text"] != first["text"] and better["counts"]["taken"] > first["counts"]["taken"]

    # The hand's change after it keeps the plan; the place dropped at is not used, and no order is asked for.
    held = next(c for c in better["cards"] if "重なる依頼" in c["reason"])
    after = change(inputs, op="take", keys=[held["key"]], before=better["cards"][0]["key"])
    assert after["improve"]["stage"] == "最適化し直す" and after["improve"]["text"].endswith("。その後に手動の変更あり")
    assert next(c for c in after["cards"] if c["key"] == held["key"])["result"] == "採用"
    with pytest.raises(InputError, match="最適化した案では並び順を使わない"):
        change(inputs, op="move", keys=[held["key"]])

    # Back to the plan of 「計算」, with the hand's change; then as it was.
    assert change(inputs, op="unoptimize")["improve"]["stage"] == "最適化"
    assert change(inputs, op="reset")["stamp"] == first["stamp"]


def test_the_plan_found_is_put_back_without_looking_again(panel, monkeypatch):
    inputs, s, _first = panel
    better = change(inputs, op="optimize")
    body = remembered({"op": "optimize"}, better)
    assert body == {"op": "optimize", "plan": better["improve"]["kept"]} and remembered(body, {}) is body
    assert remembered({"op": "reset"}, better) == {"op": "reset"}
    monkeypatch.setattr(optimize, "STEPS", 0)
    monkeypatch.setattr(type(s.plan), "improved", lambda *a: pytest.fail("looked again"))
    change(inputs, op="unoptimize")
    assert change(inputs, **body)["stamp"] == better["stamp"]
    with pytest.raises(InputError, match="最適化した案の読み込みに失敗"):
        change(inputs, op="optimize", plan={"shots": "?"})


def test_stopped_by_hand_it_is_the_plan_so_far(panel, monkeypatch):
    inputs, s, first = panel
    assert call(inputs, "/stop", {"session": "p"}) == {"stopped": False}
    begun, real = threading.Event(), type(s.plan).improved

    def slowly(plan, progress=None, stopped=None):
        begun.set()
        assert _waited(stopped)
        return real(plan, progress, stopped)

    monkeypatch.setattr(type(s.plan), "improved", slowly)
    got = []
    running = threading.Thread(target=lambda: got.append(change(inputs, op="optimize")))
    running.start()
    assert begun.wait(10) and call(inputs, "/stop", {"session": "p"}) == {"stopped": True}
    running.join(20)
    [view] = got
    assert view["improve"]["text"].endswith("。途中で停止") and view["improve"]["stage"] == "最適化し直す"
    assert view["counts"] == first["counts"] and call(inputs, "/stop", {"session": "p"}) == {"stopped": False}


def _waited(stopped, seconds=10.0):
    until = time.monotonic() + seconds
    while not stopped() and time.monotonic() < until:
        time.sleep(0.01)
    return stopped()


def test_a_day_without_passes_has_nothing_to_improve(world):  # noqa: F811
    inputs, _env, _fake, _out = world
    view = call(inputs, "/run", {"session": "p", "day": jst_day(time.time() * 1000).isoformat()})
    assert view["improve"]["stage"] == ""
    with pytest.raises(InputError, match="最適化できる依頼なし"):
        change(inputs, op="optimize")


def test_the_web_tool_finds_the_plan_mikage_finds(sample):  # noqa: F811
    day = jst_day(NOW) + timedelta(days=1)
    plan, view, g = local_day(sample, day)
    material, stamp = through_zip(material_of(sample, day))
    apply_change(plan, {"op": "optimize"})
    mine = view_of(plan, view["store"], day_text(plan, g.notes, not plan.systems), [], NOW)
    assert mine["improve"]["stage"] == "最適化済み"
    assert day_tool.compute(material, [{"op": "optimize"}])["view"] == mine

    # The panel on the web tool: the plan found goes along with the next changes, so the tool does not look for it again.
    sent = []

    class Tool:
        def run(self, item, changes, write=None, stopped=None):
            sent.append(changes)
            return day_tool.compute(material, changes, write, material_stamp=stamp)

        def forget(self, item):
            pass

    first = day_tool.compute(material, [], material_stamp=stamp)
    s = plan_files.Session(None, sample_store(sample), [], "", time.monotonic(),
                           daily=plan_files.Daily(Tool(), material, b"", stamp, item="i", result=first))
    plan_files._changed(s, {"op": "optimize"}, lambda: False, NOW)
    key = mine["cards"][0]["key"]
    there = plan_files._changed(s, {"op": "hold", "keys": [key]}, lambda: False, NOW)
    assert sent == [[{"op": "optimize"}], [{"op": "optimize", "plan": mine["improve"]["kept"]}, {"op": "hold", "keys": [key]}]]
    apply_change(plan, {"op": "hold", "keys": [key]})
    assert there["stamp"] == view_of(plan, "", "", [], NOW)["stamp"] and there["computed"]["on"] == "server"


def sample_store(s):
    return s.config.request_stores[0]


def test_the_job_is_cancelled_when_stopped():
    asked = []

    def ask(url, params):
        asked.append(url.rsplit("/", 1)[-1])
        return {"jobId": "j1", "jobStatus": "esriJobExecuting"}

    remote = Remote(DailyService("https://example.com/GPServer", "server", 30), ask, lambda *a: {}, sleep=lambda s: None)
    with pytest.raises(RemoteStopped):
        remote.run("i1", [{"op": "optimize"}], stopped=lambda: len(asked) > 2)
    assert asked == ["submitJob", "j1", "j1", "cancel"]


def test_the_order_is_refused_once_improved():
    plan = made_up(2, n=12, sats=2).plan()
    apply_change(plan, {"op": "optimize"}, lambda: True)
    with pytest.raises(ChangeError, match="最適化前の案に戻す"):
        apply_change(plan, {"op": "move", "keys": [plan.candidates[0].key]})
