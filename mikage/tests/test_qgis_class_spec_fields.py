"""諸元の項目を分類・個体ごとに in 分類体系の編集 (ui/taxonomy_dock.py, ui/spec_fields_dialog.py): a class's 諸元 tab shows the
fields of the whole, of the classes above and its own; 「項目の追加・整理…」 adds or takes off fields for it and below,
「この個体の項目…」 for one individual, 「全体の諸元の項目…」 for every class; the record form's この対象物の詳細 follows."""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtWidgets import QCheckBox, QLabel  # noqa: E402

from mikage.core.obs.taxonomy import Member, SpecField, Taxon, find  # noqa: E402
from mikage.tests.test_qgis_observations import plugin as obs_plugin  # noqa: E402,F401

SHIP, CARRIER, SUB = ["船舶"], ["船舶", "空母"], ["船舶", "潜水艦"]
TAXA = [
    Taxon(SHIP, specs={"排水量": "10000"}),
    Taxon(CARRIER, members=["かが"], specs={"全長": "248"}, member_info={"かが": Member("かが", {"番号": "184"})}),
    Taxon(SUB),
    Taxon(["航空機"]),
]


def rows(form) -> list[str]:
    out = []
    for i in range(form.rowCount()):
        item = form.itemAt(i, form.ItemRole.LabelRole)
        if item is not None and isinstance(item.widget(), QLabel):
            out.append(item.widget().text())
    return out


def test_fields_are_set_for_a_class_and_below_taken_off_and_set_for_an_individual(obs_plugin):
    p, iface, dock, layers, _ = obs_plugin
    editor = p.docks["SatObsTaxonomy"]
    book = dock.book
    assert book.set_taxonomy(TAXA)
    assert book.set_spec_fields([SpecField("英名"), SpecField("全長", "number", "m"), SpecField("排水量", "number", "t"),
                                 SpecField("番号", use="member")])
    dock.edit_taxonomy(SHIP)
    assert rows(editor.specs_form) == ["英名", "全長（m）", "排水量（t）"]
    assert editor.specs_form.itemAt(0, editor.specs_form.ItemRole.LabelRole).widget().toolTip() == "全体の項目（すべての分類・個体）"

    # 船舶: 搭載機数 added for it and below (a 大分類's own field).
    d = editor.fields_dialog("class")
    assert [x.field.name for x in d.inherited] == ["英名", "全長", "排水量", "番号"] and d.lacking is None
    d.add_field("搭載機数", "number", "機")
    editor.save_fields("class", d.fields())
    assert find(book.taxonomy(), SHIP).fields == [SpecField("搭載機数", "number", "機")]
    assert rows(editor.specs_form) == ["英名", "全長（m）", "排水量（t）", "搭載機数（機）"]
    assert editor.class_fields_button.text() == "項目の追加・整理…（この分類 1）"
    label = editor.specs_form.itemAt(3, editor.specs_form.ItemRole.LabelRole).widget()
    assert label.toolTip() == "分類「船舶」以下の項目"
    editor.select(["航空機"])
    assert "搭載機数（機）" not in rows(editor.specs_form)

    # 潜水艦: 排水量 and 搭載機数 taken off (使う unticked), 水中排水量 its own; the value above stays above.
    editor.select(SUB)
    d = editor.fields_dialog("class")
    boxes = {d.above_table.item(i, 0).text(): d.above_table.cellWidget(i, 3) for i in range(d.above_table.rowCount())}
    assert isinstance(boxes["排水量（t）"], QCheckBox) and boxes["排水量（t）"].isChecked()
    boxes["排水量（t）"].setChecked(False)
    boxes["搭載機数（機）"].setChecked(False)
    d.add_field("水中排水量", "number", "t")
    editor.save_fields("class", d.fields())
    assert find(book.taxonomy(), SUB).fields == [SpecField("水中排水量", "number", "t"), SpecField("排水量", off=True),
                                                 SpecField("搭載機数", off=True)]
    assert rows(editor.specs_form) == ["英名", "全長（m）", "水中排水量（t）"]
    assert find(book.taxonomy(), SHIP).specs == {"排水量": "10000"}
    # Set again below (the same name): 「ここで定義し直し」, not taken off.
    d = editor.fields_dialog("class")
    d.add_field("全長", "number", "ft")
    [i] = [i for i in range(d.above_table.rowCount()) if d.above_table.item(i, 0).text() == "全長（m）"]
    assert d.above_table.cellWidget(i, 3).text() == "ここで定義し直し" and not d.above_table.cellWidget(i, 3).isEnabled()
    assert [f.name for f in d.fields() if not f.off] == ["水中排水量", "全長"]

    # かが: 改修年 its own, 搭載機数 taken off for it alone.
    editor.select(CARRIER, "かが")
    assert editor.member == "かが" and rows(editor.member_specs_form) == ["英名", "全長（m）", "排水量（t）", "番号", "搭載機数（機）"]
    d = editor.fields_dialog("member")
    assert d.member and d.own_table.columnCount() == 4
    boxes = {d.above_table.item(i, 0).text(): d.above_table.cellWidget(i, 3) for i in range(d.above_table.rowCount())}
    boxes["搭載機数（機）"].setChecked(False)
    d.add_field("改修年")
    editor.save_fields("member", d.fields())
    assert find(book.taxonomy(), CARRIER).member("かが").fields == [SpecField("改修年"), SpecField("搭載機数", off=True)]
    assert rows(editor.member_specs_form) == ["英名", "全長（m）", "排水量（t）", "番号", "改修年"]
    assert find(book.taxonomy(), CARRIER).member("かが").specs == {"番号": "184"}

    # 「全体の諸元の項目…」 (その他 ▾): the fields of every class.
    d = editor.fields_dialog("all")
    assert d.above_table is None and [f.name for f in d.draft] == ["英名", "全長", "排水量", "番号"]
    d.drop_field(2)
    editor.save_fields("all", d.fields())
    assert [f.name for f in book.spec_fields] == ["英名", "全長", "番号"]
    # A value of a field no longer used shows as text (kept), with a tip.
    editor.select(SHIP)
    assert rows(editor.specs_form)[-1] == "排水量" and editor._spec_inputs["排水量"].text() == "10000"

    # The record form's この対象物の詳細: the fields the class uses, in their order; a value of a field set nowhere last.
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.kind_input.setText("船舶 > 空母")
    dock._kind_changed()
    assert dock.specs_label.text() == "全長 248 m・排水量 10000"
    # Of a class that takes a field off: not shown.
    assert book.set_spec_fields([SpecField("英名"), SpecField("全長", "number", "m"), SpecField("排水量", "number", "t")])
    dock.kind_input.setText("船舶 > 潜水艦")
    dock._kind_changed()
    assert dock.specs_label.text() == ""
    dock.kind_input.setText("船舶")
    dock._kind_changed()
    assert dock.specs_label.text() == "排水量 10000 t"
