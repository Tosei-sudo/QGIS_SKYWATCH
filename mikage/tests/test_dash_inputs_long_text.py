"""
ダッシュボードの入力の部品へ、決まりより長い文を書いた・貼り付けたとき (2026-12-28 のありえない操作の検証):
黙って切って「保存した」と出さず、何文字以内かを知らせて書かないこと（MIKAGE の画面と同じ言い方: esri.too_long・
request.too_long_texts）。決まりまでの長さは、そのまま残ること。
"""
from __future__ import annotations

import pytest

from mikage.core.dash_inputs.common import InputError, typed
from mikage.core.dash_inputs.obs_edit import change_of
from mikage.tests.test_dash_inputs import mock  # noqa: F401 (the stand-in with its settings file)
from mikage.tests.test_dash_inputs_lost_answer import press, rows_of, saves, window  # noqa: F401

# (部品, 項目の置き場所, 項目, 画面での名前, 残せる文字数)
FIELDS = [
    ("events", "event", "name", "名前", 255), ("events", "event", "note", "メモ", 4000),
    ("reference", "info", "title", "題名", 255), ("reference", "info", "source", "出典", 255),
    ("reference", "info", "sourceRef", "文書番号・URL", 1000), ("reference", "info", "summary", "要旨", 4000),
    ("outage", "outage", "reason", "理由", 1000), ("outage", "outage", "other", "その他の影響", 1000),
    ("outage", "outage", "note", "メモ", 4000),
    ("interests", "item", "name", "名前", 255), ("interests", "item", "note", "メモ", 4000),
    ("request", None, "name", "名前", 250), ("request", None, "managementNo", "管理番号", 250), ("request", None, "note", "備考", 1000),
    ("org_areas", "area", "name", "名前", 255), ("org_areas", "area", "note", "メモ", 4000),
]


@pytest.mark.parametrize("part,key,name,label,most", FIELDS, ids=[f"{f[0]}-{f[2]}" for f in FIELDS])
def test_a_long_text_is_said_and_never_cut(window, part, key, name, label, most):  # noqa: F811
    inputs, env, config, _line = window
    path, body, url, _n = saves(config)[part]
    before = len(rows_of(env, url))

    def with_(text):
        return {**body, name: text} if key is None else {**body, key: {**body[key], name: text}}

    status, value = press(inputs, path, with_("長" * (most + 1)))
    assert status == 400, value
    assert f"{label}は {most} 文字以内で入力（今は {most + 1} 文字）" in value["error"]["message"]
    assert len(rows_of(env, url)) == before  # 書かない

    whole = "長" * most
    status, value = press(inputs, path, with_(whole))
    assert status == 200, value
    rows = rows_of(env, url)
    assert len(rows) == before + 1 and any(whole in r.values() for r in rows)


def test_a_typed_text():
    assert typed("  岸壁 ", "名前", 5) == "岸壁" and typed(None, "名前", 5) == "" and typed("あ" * 5 + "  ", "名前", 5) == "あ" * 5
    with pytest.raises(InputError, match="名前は 5 文字以内で入力（今は 6 文字）"):
        typed("あ" * 6, "名前", 5)


def test_the_note_of_a_record_set_right():
    # 備考の列は 4,000 文字。ドックで書いた 3,000 文字の備考を直しても、2,000 文字に切らない
    assert change_of({"set": {"note": "長" * 3000}})["note"] == "長" * 3000
    with pytest.raises(InputError, match="備考は 4000 文字以内で入力（今は 4001 文字）"):
        change_of({"set": {"note": "長" * 4001}})
    with pytest.raises(InputError, match="個体の名前は 255 文字以内で入力（今は 300 文字）"):
        change_of({"set": {"name": "長" * 300}})
