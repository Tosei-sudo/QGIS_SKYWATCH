"""分類の必須化 on the screens (tsudo 2026-12-24 「入力時、分類の選択は必須に」): the form asks for a class, a thing kept without one
is not carried over at once, 「分類なしの記録」 puts the older ones right, and a 大分類 with records goes only with a class for them."""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject  # noqa: E402

from mikage.tests.obs_classes import offer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_obs import obs  # noqa: E402
from mikage.tests.test_qgis_my_records import _choose, _texts  # noqa: E402
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401 (the fixture)


def kept(dock, *rows):
    """Records as an older version kept them, on the images open."""
    images = {i.name: i for i in dock.book.images}
    records = []
    for r in rows:
        on = images[r.pop("image")]
        records.append(obs(**r, image_id=on.id, image_name=on.name, image_time=on.time))
    dock.book.store.save(records)
    dock.reload()


def test_the_form_asks_for_a_class(plugin):  # noqa: F811
    p, iface, dock, layers, _ = plugin
    book = dock.book
    offer(book, "船舶 > 護衛艦")
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("いずも")
    dock.form_tabs.setCurrentIndex(1)
    dock.submit()
    # The form stays, 「基本」 in front, asking in red; nothing is kept as a draft.
    assert dock.form.isVisible() and dock.object_input.text() == "いずも" and book.records == [] and book.drafts() == []
    assert dock.measure_note.isVisible() and dock.measure_note.text() == "分類を選択（大分類のみでも可能）" and dock.kind_input.isVisibleTo(dock.form)
    # One of no class: said so; the levels do not offer it once typed on a record.
    dock.kind_input.setText("謎")
    dock._kind_changed()
    dock.submit()
    assert dock.measure_note.text() == "「謎」は分類体系にない。分類を選択" and book.records == []
    # Chosen: the red line goes; a 大分類 is enough.
    dock.choose_kind(["船舶"])
    assert not dock.measure_note.isVisible()
    dock.submit()
    [o] = book.living()
    assert (o.object_name, o.kind) == ("いずも", "船舶")
    # Typed short: written out.
    dock.map_clicked(139.72, 35.6, None)
    dock.kind_input.setText("護衛艦")
    dock.submit()
    assert sorted(o.kind for o in book.living()) == ["船舶", "船舶 > 護衛艦"]
    assert "謎" not in dock.kinds_model.stringList()


def test_a_thing_without_a_class_opens_the_form_instead_of_being_carried_over(plugin):  # noqa: F811
    p, iface, dock, layers, _ = plugin
    book = dock.book
    kept(dock, dict(id="a", object_id="A", object_name="古い船", kind="", image="d1.tif"))
    dock.step(1)
    assert [c.source.id for c in book.carried()] == ["a"]
    dock.carry("A")
    assert dock.form.isVisible() and dock.pending[3].id == "a" and dock.measure_note.text() == "分類を選択（大分類のみでも可能）"
    assert book.here() == []
    dock.choose_kind(["船舶"])
    dock.submit()
    assert [(o.object_id, o.kind) for o in book.here()] == [("A", "船舶")]


def test_a_form_without_a_class_closed_with_its_image_waits_for_one(plugin, monkeypatch):  # noqa: F811
    p, iface, dock, layers, _ = plugin
    book = dock.book
    monkeypatch.setattr(dock, "ask_unsaved", lambda *_a: "save")
    dock.set_active(True)
    on = book.current
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    QgsProject.instance().removeMapLayers(list(on.layer_ids))
    assert wait_for(lambda: "分類が未選択" in dock.status.text())
    assert book.living() == [] and [d.record.object_name for d in book.drafts()] == ["あおば"]


def test_the_records_without_a_class_are_listed_and_put_right(plugin):  # noqa: F811
    p, iface, dock, layers, _ = plugin
    offer(dock.book, "船舶 > 護衛艦")
    kept(dock, dict(id="a", object_id="A", object_name="甲", kind="護衛艦", image="d1.tif"), dict(id="b", object_id="B", object_name="乙", kind="", image="d2.tif"),
         dict(id="c", object_id="B", object_name="乙", kind="", image="d3.tif"), dict(id="d", object_id="D", object_name="丙", kind="車両", image="d1.tif"))
    dock.unclassed_button.click()
    window = dock._unclassed
    assert window.isVisible() and window.summary.text() == "分類なし・分類体系にない種別の記録 3 件（対象物 2、うち候補あり 1）"
    assert [_texts(window.table, c) for c in (0, 1, 2, 3, 5)] == [["乙", "甲"], ["（なし）", "護衛艦"], ["2", "1"], ["2", "1"], ["", "船舶 > 護衛艦（種別の書き方）"]]
    assert not window.set_button.isEnabled() and not window.take_button.isEnabled()
    # The candidate taken.
    _choose(window.table, [0, 1])
    assert window.take_button.isEnabled() and window.take_button.text() == "候補のとおりに設定（1 件）"
    window.take_button.click()
    assert dock.book.record("a").kind == "船舶 > 護衛艦"
    assert wait_for(lambda: _texts(window.table, 0) == ["乙"])
    # A class chosen by its levels, on every record of the thing.
    _choose(window.table, [0])
    window.choose_kind(["航空機"])
    assert window.set_button.isEnabled() and window.set_button.text() == "選択した 1 件に設定"
    window.set_button.click()
    assert [dock.book.record(i).kind for i in "bc"] == ["航空機", "航空機"]
    assert wait_for(lambda: window.summary.text() == "分類なしの記録なし") and window.table.rowCount() == 0


def test_a_top_class_with_records_asks_where_they_go(plugin):  # noqa: F811
    p, iface, dock, layers, _ = plugin
    book = dock.book
    a = book.add(139.7, 35.6, object="A", kind="車両", activity="駐車")
    editor = p.docks["SatObsTaxonomy"]
    p.edit_taxonomy(["車両"])
    asked = []
    editor.ask_class = lambda _parent, _title, text, taxa, _yes: asked.append((text, [t.path[0] for t in taxa])) or ""
    editor._delete_key()
    assert "移動先の分類を選択" in editor.status.text()
    editor._delete_key()
    # Not chosen: nothing deleted.
    [(text, offered)] = asked
    assert text == "「車両」の記録 1 件の移動先の分類（大分類のみでも可能）" and "車両" not in offered and "船舶" in offered
    assert editor._item_of("車両") is not None and book.record(a.id).kind == "車両"
    editor.ask_class = lambda *_a: "船舶"
    editor._delete_key()
    editor._delete_key()
    assert editor._item_of("車両") is None and book.record(a.id).kind == "船舶"
    # Without records: not asked.
    editor.ask_class = lambda *_a: pytest.fail("asked")
    editor.select(["建物"])
    editor._delete_key()
    editor._delete_key()
    assert editor._item_of("建物") is None


def test_the_window_that_asks_for_a_class(plugin):  # noqa: F811
    from mikage.core.obs.taxonomy import Taxon
    from mikage.ui.class_choice import ClassNamesDialog, ClassPickDialog

    taxa = [Taxon(["船舶"]), Taxon(["船舶", "護衛艦"]), Taxon(["車両"])]
    pick = ClassPickDialog("大分類の削除", "移し先", taxa, "移動して削除")
    assert not pick.go.isEnabled()
    pick.choose(["船舶"])
    assert pick.go.isEnabled() and pick.kind == "船舶"
    names = ClassNamesDialog([("ship", 3), ("car", 1)], taxa)
    names.combos["ship"].setCurrentIndex(names.combos["ship"].findData("船舶 > 護衛艦"))
    assert names.chosen() == {"ship": "船舶 > 護衛艦"}
