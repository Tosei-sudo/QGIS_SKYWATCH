"""
観測記録ドックの「対象物ごと削除…」 in QGIS (ui/obs_dock/thing_removal.py; tsudo 2026-12-16: 「最新の画像を開いて、
過去のを消したい…誤ってつけてたやつを、消失じゃなくて、そのまま消したい 過去の含めて」): from the form of a white
mark, from the list's white rows (その他 ▾, Delete), from the flow; asked first; 「元に戻す」 and 復元 together.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QItemSelectionModel  # noqa: E402
from qgis.PyQt.QtWidgets import QPushButton  # noqa: E402

from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401


def _recorded(dock, names=("さざなみ", "あさぎり")):
    """The things recorded on d1 and carried to d2 (both images then show them); d3 open: the white rows of d2's."""
    dock.set_active(True)
    for i, name in enumerate(names):
        dock.map_clicked(139.70 + i / 100, 35.60, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("船舶")
        dock.submit()
    dock.step(1)
    dock.carry_all()
    dock.step(1)
    return {c.source.object_name: c.source.object_id for c in dock.book.carried()}


def _choose(dock, *keys):
    dock.table.clearSelection()
    model = dock.table.model()
    for key in keys:
        r = dock._row_keys.index(key)
        dock.table.selectionModel().select(model.index(r, 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)


def _asked(monkeypatch, answer=True):
    seen = []
    monkeypatch.setattr("mikage.ui.obs_dock.thing_removal.ask_no", lambda parent, title, text, **_k: seen.append(text) or answer)
    return seen


def test_a_white_marks_form_deletes_the_thing_with_its_records_on_the_images_before(plugin, monkeypatch):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    ids = _recorded(dock)
    assert book.current.name == "d3.tif" and sorted(ids) == ["あさぎり", "さざなみ"]
    # The white row's click opens the form to carry it over: 「その他 ▾」 offers 対象物ごと削除 (not a new record's form).
    r = dock._row_keys.index(f"c:{ids['さざなみ']}")
    dock._row_actions[r][0]()
    assert dock.pending is not None and dock.pending[3] is not None
    assert dock.form_more_button.isVisibleTo(dock) and dock.remove_thing_button.isVisible()
    assert not dock.delete_button.isVisible()
    # 取消: nothing deleted, the form still open.
    seen = _asked(monkeypatch, False)
    dock.remove_form_thing()
    assert len(seen) == 1 and seen[0].startswith("「さざなみ」の記録をすべて削除: 2 件・画像 2 枚")
    assert "復元可能" in seen[0] and "ほかの人" not in seen[0]
    assert len([o for o in book.living() if o.object_id == ids["さざなみ"]]) == 2 and dock.form.isVisible()
    # 削除: every record of it (d1 and d2), the form closed, its white row gone; the other thing stays.
    seen = _asked(monkeypatch, True)
    dock.remove_form_thing()
    assert not dock.form.isVisible()
    assert [o.object_name for o in book.living()] == ["あさぎり", "あさぎり"]
    assert dock.status.text() == "「さざなみ」の記録 2 件（画像 2 枚）を削除"
    assert f"c:{ids['さざなみ']}" not in dock._row_keys and f"c:{ids['あさぎり']}" in dock._row_keys
    # 「元に戻す」 in the message bar brings them all back.
    widget = iface.messageBar().items()[-1]
    [button] = [b for b in widget.findChildren(QPushButton) if b.text() == "元に戻す"]
    button.click()
    assert sorted(o.object_name for o in book.living()) == ["あさぎり", "あさぎり", "さざなみ", "さざなみ"]
    assert f"c:{ids['さざなみ']}" in dock._row_keys


def test_white_rows_chosen_in_the_list_are_deleted_with_delete_or_the_menu(plugin, monkeypatch):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    ids = _recorded(dock, ("A", "B", "C"))
    # Nothing chosen: not offered.
    dock.table.clearSelection()
    assert not dock.remove_things_button.isVisible()
    _choose(dock, f"c:{ids['A']}", f"c:{ids['B']}")
    assert dock.remove_things_button.isVisible() and dock.chosen_more_button.isVisibleTo(dock)
    assert not dock.remove_chosen_button.isVisible()  # no record of this image chosen
    assert dock.chosen_things() == [ids["A"], ids["B"]]
    seen = _asked(monkeypatch, True)
    dock.delete_key()
    assert seen[0].startswith("対象物 2 件（A・B）の記録をすべて削除: 4 件・画像 2 枚")
    assert sorted(o.object_name for o in book.living()) == ["C", "C"]
    assert dock.status.text() == "対象物 2 件（A・B）の記録 4 件（画像 2 枚）を削除"


def test_the_flow_deletes_the_thing_after_asking_and_restore_brings_back_those_deleted_with_it(plugin, monkeypatch):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    ids = _recorded(dock)
    dock.step(-1)
    assert book.current.name == "d2.tif"
    dock.toggle_flow(ids["さざなみ"])
    assert dock.remove_all_button.text() == "対象物ごと削除…"
    seen = _asked(monkeypatch, True)
    dock._remove_chosen()
    assert len(seen) == 1 and [o.object_name for o in book.living()] == ["あさぎり", "あさぎり"]
    # 「削除済みも表示」: the row's 復元 offers the others deleted with it.
    dock.deleted_check.setChecked(True)
    gone = next(o for o in book.records if o.object_id == ids["さざなみ"] and o.image_id == book.current.id)
    asked = []
    monkeypatch.setattr(dock, "ask_restore_together", lambda record, group: asked.append(len(group)) or False)
    dock.restore_row(gone)
    assert asked == [2]
    assert [o.image_id for o in book.living() if o.object_id == ids["さざなみ"]] == [book.current.id]  # this one only
    # The other one alone now (the one brought back is not deleted): restored on its own.
    other = next(o for o in book.records if o.object_id == ids["さざなみ"] and o.deleted_at is not None)
    monkeypatch.setattr(dock, "ask_restore_together", lambda record, group: asked.append(len(group)) or True)
    dock.restore_row(other)
    assert asked == [2] and len([o for o in book.living() if o.object_id == ids["さざなみ"]]) == 2
    dock.deleted_check.setChecked(False)


def test_a_shared_store_reads_the_thing_whole_in_a_task_and_says_whose_records_go(plugin, tmp_path, monkeypatch):
    import json

    from mikage.qgis_io import settings
    from mikage.core.esri import EsriClient
    from mikage.tests.fake_esri import FakeEsri, FakeLayer
    from mikage.tests.qgis_fakes import wait_for
    from mikage.tests.test_qgis_observations import FIELDS, TYPES, URL

    p, iface, dock, layers, _ = plugin
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in FIELDS}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [{"label": "共有", "url": URL}]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    assert dock.store_set.remote and wait_for(lambda: dock.book.loaded)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("岩")
    dock.kind_input.setText("船舶")
    dock.submit()
    assert wait_for(lambda: len(layer.rows) == 1)
    dock.step(1)
    assert wait_for(lambda: dock.book.carried() and dock._running is False)
    dock.carry_all()
    assert wait_for(lambda: len(layer.rows) == 2)
    # The first record is someone else's (as the server has it).
    first = min(layer.rows, key=lambda r: r["attributes"]["IMAGE_TIME"])
    first["attributes"]["OBSERVER"] = "鈴木"
    dock.step(1)
    assert wait_for(lambda: dock.book.carried() and not dock._running)
    thing = dock.book.carried()[0].source.object_id
    _choose(dock, f"c:{thing}")
    seen = _asked(monkeypatch, True)
    dock.delete_key()
    assert wait_for(lambda: dock.status.text() == "「岩」の記録 2 件（画像 2 枚）を削除"), dock.status.text()
    assert seen[0].startswith("「岩」の記録をすべて削除: 2 件・画像 2 枚") and "ほかの人の記録を含む: 鈴木 1 件" in seen[0]
    assert all(r["attributes"]["DELETED_AT"] for r in layer.rows)
    # 「元に戻す」: sent back in a task.
    widget = iface.messageBar().items()[-1]
    [button] = [b for b in widget.findChildren(QPushButton) if b.text() == "元に戻す"]
    button.click()
    assert wait_for(lambda: not any(r["attributes"]["DELETED_AT"] for r in layer.rows))


def test_the_message_and_its_undo_go_when_the_plugin_stops(plugin, monkeypatch):
    """
    Stopped (updated, reloaded) with 「元に戻す」 still on QGIS's message bar: the message goes with the plugin (its
    button restored the records through the stopped plugin; sequence audit 2026-12-16).
    """
    p, iface, dock, layers, _ = plugin
    ids = _recorded(dock)
    _asked(monkeypatch, True)
    dock.remove_things([ids["さざなみ"]])
    bar = iface.messageBar()
    assert [b.text() for w in bar.items() for b in w.findChildren(QPushButton)] == ["元に戻す"]
    p.unload()
    monkeypatch.setattr(p, "unload", lambda: None)
    assert [b.text() for w in bar.items() for b in w.findChildren(QPushButton)] == []


def test_undone_after_the_settings_were_read_again_says_where_they_are_restored(plugin, monkeypatch):
    """The message still there once the store was read again (設定…, another 保存先): its 「元に戻す」 did nothing, and said nothing."""
    p, iface, dock, layers, _ = plugin
    ids = _recorded(dock)
    _asked(monkeypatch, True)
    dock.remove_things([ids["さざなみ"]])
    [button] = [b for w in iface.messageBar().items() for b in w.findChildren(QPushButton) if b.text() == "元に戻す"]
    dock.reset_stores()
    button.click()
    assert dock.status.text().startswith("保存先の変更か設定の再読み込みがあったため、取り消し不可。「削除済みも表示」")
