"""
ダッシュボードの表示「MIKAGE と連動」(core/dash_views/follow.py, B1, tsudo 2026-12-20): what QGIS shows (the image
recorded on, the records chosen, the map's view) passed on as it is understood, a key that changes only when one of
them does, and `now` waiting for a change when the page already has the key.
"""
from __future__ import annotations

import pytest

from mikage.core.analysis_server import _ask_directly
from mikage.core.dash_views import Views, follow
from mikage.core.dash_views.plain import NO_QGIS, PlainViewEnv
from mikage.tests.test_analysis_server import CONFIG

SEEN = {"image": {"id": "IMG-1", "name": "画像 1", "time": 1765000000000, "satellite": "OPT-1"},
        "records": [{"id": "R1", "image": "IMG-1"}, {"id": "R2", "image": "IMG-1"}, {"id": "R1", "image": "IMG-1"}],
        "extent": [139.70, 35.60, 139.80, 35.70]}


def views_of(looks):
    return Views(PlainViewEnv(lambda: {"config": CONFIG}, _ask_directly, looks=looks), parts={"follow": follow})


def test_what_qgis_shows_is_passed_on_as_understood():
    seen = follow.seen_of(SEEN)
    assert seen == {"image": {"id": "IMG-1", "name": "画像 1", "time": 1765000000000, "satellite": "OPT-1"},
                    "records": [{"id": "R1", "image": "IMG-1"}, {"id": "R2", "image": "IMG-1"}], "extent": [139.7, 35.6, 139.8, 35.7]}
    # Nothing open, nothing chosen, no view (a new project); a view past the poles cut; a box upside down left out
    assert follow.seen_of({}) == {"image": None, "records": [], "extent": None}
    assert follow.seen_of({"image": {"id": ""}, "extent": [-200, -95, 10, 95]}) == {"image": None, "records": [], "extent": [-180, -90, 10, 90]}
    assert follow.seen_of({"extent": [10, 5, 0, 6]})["extent"] is None
    assert follow.seen_of({"image": {"id": "A"}})["image"]["name"] == "A"
    assert len(follow.seen_of({"records": [{"id": str(i)} for i in range(follow.MOST + 20)]})["records"]) == follow.MOST


def test_the_key_changes_only_with_what_is_shown():
    base = follow.seen_of(SEEN)
    key = follow.key_of(base)
    # The last digits of a transform: the same view
    assert follow.key_of({**base, "extent": [139.7000001, 35.6, 139.8, 35.7000002]}) == key
    assert follow.key_of({**base, "extent": [139.71, 35.6, 139.81, 35.7]}) != key
    assert follow.key_of({**base, "records": base["records"][:1]}) != key
    assert follow.key_of({**base, "image": None}) != key


def test_now_answers_at_once_or_waits_for_a_change(monkeypatch):
    monkeypatch.setattr(follow, "STEP_S", 0.01)
    calls = []

    def look(value):
        calls.append(1)
        return SEEN if len(calls) < 4 else {**SEEN, "records": []}

    views = views_of({"follow": look})
    status, first = views.handle("GET", "/follow/now", {}, None)
    assert status == 200 and first["image"]["id"] == "IMG-1" and len(first["records"]) == 2 and len(calls) == 1
    # The page has that key: MIKAGE looks again until the records chosen change
    status, then = views.handle("GET", "/follow/now", {"key": [first["key"]], "wait": ["5"]}, None)
    assert status == 200 and then["records"] == [] and then["key"] != first["key"] and len(calls) == 4
    # Nothing changes: the same key once the wait is over
    calls.clear()
    views = views_of({"follow": SEEN})
    status, same = views.handle("GET", "/follow/now", {"key": [first["key"]], "wait": ["0.05"]}, None)
    assert status == 200 and same["key"] == first["key"]


def test_without_qgis_it_says_so():
    status, value = views_of({}).handle("GET", "/follow/now", {}, None)
    assert status == 400 and value["error"]["message"] == NO_QGIS
    assert views_of({}).handle("GET", "/state", {}, None)[1]["parts"]["follow"] == {"label": "MIKAGE と連動", "ok": True, "why": "", "most": 500, "wait": 25, "capped": True}
