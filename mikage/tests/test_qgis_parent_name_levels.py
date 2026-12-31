"""
「上の分類名も表示」 in QGIS (tsudo 2026-12-26: 「派生型に、"改良型"って登録していると「改良型（個体名）」になる」): the boxes of 「分類体系の
編集」, and what the map, the notice, the form and the 通報 call a thing by then.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core.obs.taxonomy import find  # noqa: E402
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401 (the fixture)

SHIPS = [{"name": "船舶", "levels": ["大分類", "級", "派生型"], "nameLabel": "艦名", "children": [
    {"name": "あさひ級", "children": [{"name": "改良型", "members": ["しらぬい"]}, {"name": "基本型"}]},
    {"name": "いずも型", "members": ["かが"]},
]}, {"name": "建物"}]
KIND = "船舶 > あさひ級 > 改良型"


def _editor(p, dock, path=("船舶",)):
    assert dock.book.set_taxonomy(SHIPS)
    dock.edit_taxonomy(list(path))
    return p.docks["SatObsTaxonomy"]


def _box(editor, name):
    return next(b for b in editor.parent_names.boxes if b.text() == name)


def _labels(dock):
    return sorted(m.label for m in dock.scene().marks)


def test_checked_once_every_thing_of_the_level_is_called_with_the_class_above(plugin):
    p, iface, dock, layers, _ = plugin
    editor = _editor(p, dock)
    p.api.add_observation(139.70, 35.60, object="しらぬい", kind=KIND)
    p.api.add_observation(139.71, 35.61, object="", kind=KIND)
    p.api.add_observation(139.72, 35.62, object="かが", kind="船舶 > いずも型")
    assert _labels(dock) == ["いずも型(かが)", "改良型", "改良型(しらぬい)"]
    # A box a level below the 大分類; the example as it would be, before 「変更」.
    assert [(b.text(), b.isChecked(), b.isEnabled()) for b in editor.parent_names.boxes] == [("級", False, True), ("派生型", False, True)]
    assert editor.parent_names.note.text() == "例: 改良型(しらぬい)"
    _box(editor, "派生型").click()
    assert editor.parent_names.note.text() == "例: あさひ級 改良型(しらぬい)" and "改良型" in _labels(dock)
    editor.apply()
    assert find(dock.book.kept_taxonomy(), ["船舶"]).parent_name_levels == ["派生型"] and _box(editor, "派生型").isChecked()
    # The records made before are called so at once; what is kept is as it was.
    assert _labels(dock) == ["あさひ級 改良型", "あさひ級 改良型(しらぬい)", "いずも型(かが)"]
    assert sorted((o.object_name, o.kind) for o in dock.book.living()) == [("かが", "船舶 > いずも型"), ("しらぬい", KIND), ("改良型", KIND)]
    # The 通報's lines.
    alerts = dock.open_alerts(0)
    assert alerts._moment(1).names.thing(dock.book.living()[0]) == "あさひ級 改良型(しらぬい)"
    # Taken off again.
    _box(editor, "派生型").click()
    editor.apply()
    assert _labels(dock) == ["いずも型(かが)", "改良型", "改良型(しらぬい)"]


def test_the_boxes_follow_the_levels_typed(plugin):
    p, iface, dock, layers, _ = plugin
    editor = _editor(p, dock)
    _box(editor, "派生型").click()
    # The name in its place changed: still checked; a level added; the boxes gone with the levels.
    editor.levels_input.setText("大分類、級、サブタイプ")
    assert editor.parent_names.chosen() == ["サブタイプ"] and editor.parent_names.note.text() == "例: あさひ級 改良型(しらぬい)"
    editor.levels_input.setText("大分類、種別、級、サブタイプ")
    assert [b.text() for b in editor.parent_names.boxes] == ["種別", "級", "サブタイプ"] and editor.parent_names.chosen() == ["サブタイプ"]
    editor.levels_input.setText("")
    assert editor.parent_names.boxes == [] and editor.parent_names.note.text() == "階層名を入力すると、階層ごとに選択可能"
    # A class below that names no levels of its own: nothing to choose there; it does once it names some.
    editor.select(["船舶", "あさひ級"])
    assert not editor.parent_names.isVisibleTo(editor.form) and not editor.parent_names_label.isVisibleTo(editor.form)
    editor.levels_input.setText("大分類、級、派生型")
    assert editor.parent_names.isVisibleTo(editor.form)


def test_a_table_without_the_column_says_so_and_offers_no_box(plugin, monkeypatch):
    p, iface, dock, layers, _ = plugin
    editor = _editor(p, dock)
    monkeypatch.setattr(dock.book.taxonomy_store, "lacks", lambda role: {"parentNameLevels": "PARENT_NAME_LEVELS"}.get(role), raising=False)
    editor.render()
    assert not any(b.isEnabled() for b in editor.parent_names.boxes)
    assert editor.parent_names.note.text() == "分類の表に属性 PARENT_NAME_LEVELS がないため使用不可（管理者に連絡）"


def test_the_forms_words_call_it_so_too(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.book.set_taxonomy([{**SHIPS[0], "parentNameLevels": ["派生型"]}])
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("しらぬい ")
    dock.toggle_kind_candidate(KIND)
    dock.toggle_kind_candidate("船舶 > いずも型")
    texts = [dock.cands_layout.itemAt(i).widget().text() for i in range(dock.cands_layout.count())]
    assert "あさひ級 改良型 ×" in texts and "いずも型 ×" in texts
