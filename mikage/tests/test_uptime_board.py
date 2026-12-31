"""
「稼働状況」 of ログ分析 (core/uptime/board.py; tsudo 2026-12-30): what the page shows of the watching PC's files, and
「知らせを止める」, through the page's two windows (mikage/view/logs/uptime, mikage/input/uptime/…), after whole runs of the tool.
"""
from __future__ import annotations

import json
import shutil

import pytest

from mikage.core.analysis_server import _ask_directly
from mikage.core.dash_inputs import Inputs
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.dash_views import Views
from mikage.core.dash_views.plain import PlainViewEnv
from mikage.core.uptime.board import bands
from mikage.core.uptime.states import DAY, HOUR, MINUTE
from mikage.tests.test_notice_mail import exchange  # noqa: F401 (a fixture)
from mikage.tests.test_uptime import EARLY, WEDNESDAY, World, world  # noqa: F401 (a fixture)

ONE = 5 * MINUTE


def test_the_bands_say_what_was_found_and_when_nobody_looked():
    lines = [{"at": 0, "all": {"a": "ok", "b": "none"}}, {"at": ONE, "to": {"a": "stop"}}, {"at": 2 * ONE, "to": {}}, {"at": 3 * ONE, "to": {"a": "ok", "b": ""}},
             {"at": 3 * ONE + 2 * HOUR, "all": {"a": "note", "c": "ok"}}]
    now = 4 * ONE + 2 * HOUR
    late = 3 * ONE + 2 * HOUR
    assert bands(lines, 0, now, ONE) == {
        "a": [(0, ONE, "ok"), (ONE, 3 * ONE, "stop"), (3 * ONE, 4 * ONE, "ok"), (late, now, "note")],
        "b": [(0, 3 * ONE, "none")], "c": [(late, now, "ok")]}
    # From a time on: what held then is known from the lines before it.
    assert bands(lines, 2 * ONE, 4 * ONE, ONE) == {"a": [(2 * ONE, 3 * ONE, "stop"), (3 * ONE, 4 * ONE, "ok")], "b": [(2 * ONE, 3 * ONE, "none")]}
    # The watching PC stopped an hour ago; nothing at all.
    assert bands(lines[:1], 0, HOUR, ONE)["a"] == [(0, ONE, "ok")]
    assert bands([], 0, HOUR, ONE) == {}


class Page:
    """The page's two windows on the settings file of a World, at its time."""

    def __init__(self, world: World, roles=("DEVELOPER",)):  # noqa: F811
        settings = lambda: {"config": world.config}  # noqa: E731
        self.views = Views(PlainViewEnv(settings, _ask_directly, roles=roles), now=lambda: world.at)
        self.inputs = Inputs(PlainInputEnv(settings, _ask_directly, roles=roles), now=lambda: world.at)

    def see(self, status=200):
        got, value = self.views.handle("GET", "/logs/uptime", {}, None)
        assert got == status, value
        json.dumps(value)
        return value if status == 200 else value["error"]["message"]

    def do(self, what, body=None, status=200):
        got, value = self.inputs.handle("POST", f"/uptime/{what}", {}, body or {})
        assert got == status, value
        return value if status == 200 else value["error"]["message"]


def by_name(shown: dict) -> dict:
    return {i["name"]: i for g in shown["groups"] for i in g["items"]}


def test_what_the_page_shows(world):  # noqa: F811
    world.config["editTracking"] = {"user": "tsudo"}
    page = Page(world)
    # Before the first run.
    shown = page.see()
    assert shown["at"] is None and shown["groups"] == [] and shown["mute"] is None and shown["summaryAt"] == "08:00"
    world.run()
    world.run()
    world.httpd.down.add("/arcgis")
    world.run()
    world.run()
    shown = page.see()
    assert (shown["at"], shown["old"], shown["mail"]) == (world.at, False, True)
    assert [g["label"] for g in shown["groups"]] == ["ArcGIS", "画像の取り込み", "定期処理", "軌道・予報"]
    server = by_name(shown)["ArcGIS Server"]
    assert server["level"] == "stop" and server["title"] == "ArcGIS Server の応答なし" and server["affects"] and server["hints"]
    assert [level for _from, _to, level in server["band"]] == ["ok"] and by_name(shown)["光学"]["band"]
    stop = next(i for i in shown["incidents"] if i["level"] == "stop")
    assert stop["to"] is None and stop["mail"]["stop"] == world.at and server["id"] in [t["id"] for t in stop["targets"]]
    # (The band has what was taken as the state at each run: 停止 from the second failure on.)
    world.at += 2 * MINUTE
    assert [level for _from, _to, level in by_name(page.see())["ArcGIS Server"]["band"]] == ["ok", "stop"]
    # The watching PC stands still.
    world.at += HOUR
    shown = page.see()
    assert shown["old"] is True and by_name(shown)["ArcGIS Server"]["band"][-1][1] < world.at - 50 * MINUTE
    # An 出来事 that ended is shown for 7 days.
    world.httpd.down.clear()
    world.run()
    world.run()
    assert page.see()["incidents"][-1]["to"] is not None
    world.at += 8 * DAY
    assert [i for i in page.see()["incidents"] if i["level"] == "stop"] == []


def test_the_notices_are_held_from_the_page(world):  # noqa: F811
    world.config["editTracking"] = {"user": "tsudo"}
    page = Page(world)
    world.run()
    assert page.do("mute", {"for": "2w"}, 400) == "通知を停止する期間を選択"
    began = world.at
    shown = page.do("mute", {"for": "1h", "title": " サービスの再公開 "})
    assert {k: shown["mute"][k] for k in ("from", "until", "by", "title")} == {"from": began, "until": began + HOUR, "by": "tsudo", "title": "サービスの再公開"}
    world.httpd.down.add("/arcgis")
    world.run()
    world.run()
    assert world.told() == []
    # Longer: the same 作業, to midnight.
    shown = page.do("mute", {"for": "today"})
    assert (shown["mute"]["from"], shown["mute"]["until"], shown["mute"]["title"]) == (began, EARLY + 18 * HOUR, "サービスの再公開")
    world.run()
    (work,) = [i for i in page.see()["incidents"] if i["level"] == "work"]
    assert (work["title"], work["until"], work["to"], work["by"]) == ("サービスの再公開", EARLY + 18 * HOUR, None, "tsudo")
    # On again: what is still stopped is told of, and the 作業 is over.
    assert page.do("unmute")["mute"] is None and page.do("unmute")["mute"] is None
    world.run()
    assert len(world.told()) == 1 and "#logs/uptime" in world.last[0]
    assert [i["to"] for i in page.see()["incidents"] if i["level"] == "work"] == [world.at]


def test_who_may_and_what_cannot_be_read(world):  # noqa: F811
    world.config["editTracking"] = {"user": "tsudo"}
    for roles in (["ADMIN"], ["OBSERVER"], []):
        page = Page(world, roles)
        assert "開発者グループ" in page.see(400) and "開発者グループ" in page.do("mute", {"for": "1h"}, 400) and "開発者グループ" in page.do("unmute", status=400)
    page = Page(world)
    shutil.rmtree(world.shared)
    assert page.see(400).startswith(f"結果の共有フォルダに接続不可（{world.shared}: ")
    assert "接続不可" in page.do("mute", {"for": "4h"}, 400) and not world.shared.exists()
    del world.config["uptime"]
    assert "uptime" in page.see(400) and "uptime" in page.do("mute", {"for": "1h"}, 400)


def test_the_tab_knows_whether_it_is_watched(world):  # noqa: F811
    def started():
        return Page(world).views.handle("GET", "/logs/start", {}, None)[1]["uptime"]

    assert started() is True
    del world.config["uptime"]
    assert started() is False


@pytest.mark.parametrize("now, until", [(WEDNESDAY, WEDNESDAY + 15 * HOUR), (WEDNESDAY + 15 * HOUR - 1, WEDNESDAY + 15 * HOUR), (WEDNESDAY + 15 * HOUR, WEDNESDAY + 39 * HOUR)])
def test_the_end_of_the_day(world, now, until):  # noqa: F811
    world.config["editTracking"] = {"user": "tsudo"}
    world.at = now
    assert Page(world).do("mute", {"for": "today"})["mute"]["until"] == until
