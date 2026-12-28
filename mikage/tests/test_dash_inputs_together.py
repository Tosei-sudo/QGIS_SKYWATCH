"""
ダッシュボードの入力の部品で、開いている間にほかの人が別の項目を直したとき (2026-12-28 のありえない操作の検証):
ページは直した項目だけを送り、MIKAGE はほかの項目を今の表のままにすること（前の値に戻さない）。
"""
from __future__ import annotations

import pytest

from mikage.tests.test_dash_inputs import mock  # noqa: F401 (the stand-in with its settings file)
from mikage.tests.test_dash_inputs_lost_answer import AT, press, rows_of, saves, window  # noqa: F401

LATER = AT + 3_600_000
# 部品 → (ID の列, 自分が直す項目, ほかの人が直す項目)
CHANGES = {
    "events": ("EVENT_ID", {"note": "余震あり"}, {"name": "地震（本震）", "end": LATER}),
    "reference": ("INFO_ID", {"note": "要確認"}, {"title": "入港（2 隻）", "published": LATER, "summary": "続報", "lon": 139.7, "lat": 35.3}),
    "outage": ("OUTAGE_ID", {"note": "連絡済み"}, {"expected": LATER, "reason": "通信の点検"}),
    "interests": ("INTEREST_ID", {"note": "毎週見る"}, {"name": "岸壁（北）", "color": "#22c55e"}),
}


@pytest.mark.parametrize("part", list(CHANGES))
def test_what_someone_else_changed_meanwhile_stays(window, part):  # noqa: F811
    inputs, env, config, _line = window
    path, body, url, (key, _name) = saves(config)[part]
    column, mine, theirs = CHANGES[part]
    there = {r[column] for r in rows_of(env, url)}
    assert press(inputs, path, body)[0] == 200
    row_id = next(r[column] for r in rows_of(env, url) if r[column] not in there)

    def row():
        """The row, without what every save writes (who and when)."""
        return {c: x for r in rows_of(env, url) if r[column] == row_id for c, x in r.items() if "UPDATED" not in c.upper()}

    def change(what):
        before = row()
        status, value = press(inputs, path, {key: {"id": row_id, **what}})
        assert status == 200, value
        after = row()
        return {c: x for c, x in after.items() if x != before[c]}

    assert set(theirs.values()) - {139.7, 35.3} <= set(change(theirs).values())
    assert list(change(mine).values()) == list(mine.values())
