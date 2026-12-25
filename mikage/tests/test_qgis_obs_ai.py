"""
The AI results in 観測記録 itself (ui/obs_dock/ai.py, tsudo 2026-12-24): a thing of the image before that a result is
matched to says so in 出どころ, is green and drawn where the AI found it, and 「継続」 records it there with its AI
columns; one no result is near says 「AI 該当なし」; the results left are rows and marks of their own, recorded as they
are, looked at in the form first, or judged wrong.
"""
import threading

import pytest

pytest.importorskip("qgis.core")

from mikage.core.obs.flows import living  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_ai_results import APP, open_catalog_image, plugin  # noqa: E402,F401 (the fixture)
from mikage.tests.test_qgis_observations import FIELDS, TYPES  # noqa: E402
from mikage.tests.test_qgis_observations import URL as RECORDS  # noqa: E402
from mikage.ui.obs_dock.common import AI_SURE_ROW  # noqa: E402
from mikage.ui.obs_overlay import AI_COLOR, AI_SURE_COLOR  # noqa: E402

#: 出どころ, next to the name while there are AI results.
ORIGIN = 1


def rows(dock) -> dict:
    """The list: each row's key → (what it is of, 出どころ, its buttons)."""
    t = dock.table
    at = next(c for c in range(t.columnCount()) if t.horizontalHeaderItem(c).text() == "出どころ")
    return {key: (t.item(r, 0).text(), t.item(r, at).text() if t.item(r, at) else "",
                  [b.text for b in (dock.row_buttons._rows[r] if r < len(dock.row_buttons._rows) else [])])
            for r, key in enumerate(dock._row_keys)}


def press(dock, key: str, text: str) -> None:
    r = dock._row_keys.index(key)
    next(b for b in dock.row_buttons._rows[r] if b.text == text).slot()


def key_of(dock, result_id: str) -> str:
    return next(f"r:{r.tag}" for _s, r in dock.feed.rows if r.key == result_id)


def settled(dock) -> bool:
    """The results of the image recorded on, shown."""
    return dock.book.current is not None and dock.feed.image_id == dock.book.current.id and not dock.feed.reading and \
        dock.feed.version == dock._ai_drawn and not dock._ai_timer.isActive()


@pytest.fixture
def second(plugin):  # noqa: F811
    """IMG2 with, of IMG1: the ship an AI result (d-4) is 10 m of, and two boats (one d-3 is about 100 m of, one nothing is near)."""
    p, iface, tmp_path = plugin
    dock = p.api.observation_dock
    first = open_catalog_image(tmp_path, "IMG1")
    iface.setActiveLayer(first)
    assert wait_for(lambda: dock.book.current is not None and dock.book.current.id == "IMG1" and len(dock.feed.rows) == 3 and settled(dock))
    book = dock.book
    [ship] = dock.record_found([dock.feed.rows[0][1].tag])
    book.rename(ship.object_id, "第一丸")
    near = book.add(139.6615, 35.6102, object="第二丸", kind="船舶", activity="航行")
    far = book.add(139.62, 35.70, object="第三丸", kind="船舶")
    dock.render()
    image = open_catalog_image(tmp_path, "IMG2")
    iface.setActiveLayer(image)
    assert wait_for(lambda: dock.book.current.id == "IMG2" and len(dock.feed.rows) == 2 and settled(dock))
    return p, dock, ship, near, far


def test_the_list_and_the_map_say_what_the_ai_found_of_each_thing(second):
    _p, dock, ship, near, far = second
    d3 = key_of(dock, "d-3")
    shown = rows(dock)
    things = [f"c:{o.object_id}" for o in (ship, near, far)]
    assert set(shown) == {*things, d3} and list(shown)[-1] == d3
    assert shown[f"c:{ship.object_id}"][:2] == ("第一丸", "AI 一致 0.90・9 m")
    assert shown[f"c:{near.object_id}"][1].startswith("AI 候補 0.80・1")
    assert shown[f"c:{far.object_id}"][1] == "AI 該当なし"
    assert shown[d3] == ("AI 新規", "外部AI 0.80", ["記録", "継続…", "誤検出"])
    # The sure one stands out (green), the others not.
    t, at = dock.table, dock._row_keys.index
    assert [k for r, k in enumerate(dock._row_keys) if t.item(r, 0).background().color().name() == AI_SURE_ROW] == things[:1]
    assert "確信度 0.90" in t.item(at(things[0]), ORIGIN).toolTip() and "見落とし" in t.item(at(things[2]), ORIGIN).toolTip()
    assert not dock.ai_box.isHidden() and dock.ai_label.text() == "AI 一致 1・新規 1・該当なし 1"
    # On the map: where the AI found it, with its score; the new one in violet.
    marks = {m.key: m for m in dock.scene().marks}
    m = marks[next(c.source.id for c in dock.book.carried() if c.source.object_id == ship.object_id)]
    assert (m.role, m.label, m.halo) == ("ghost", "船舶(第一丸)", AI_SURE_COLOR) and m.lon > ship.lon and m.outline
    assert marks[near.id].halo is None and (marks[near.id].lon, marks[near.id].label) == (near.lon, "船舶(第二丸)")
    new = marks[d3[2:]]
    assert (new.role, new.color, new.label) == ("ai", AI_COLOR, "船舶・AI 0.80") and len(new.outline) >= 4
    # The results' own layers leave the labels to them; they have theirs again once the dock is closed.
    assert not any(layer.labelsEnabled() for layer in dock.feed.layers)
    dock.close()
    assert dock.feed.layers and all(layer.labelsEnabled() for layer in dock.feed.layers)


def test_carrying_a_matched_thing_over_records_it_where_the_ai_found_it(second):
    _p, dock, ship, near, _far = second
    press(dock, f"c:{ship.object_id}", "継続")
    [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2"]
    assert (o.object_id, o.object_name, o.activity) == (ship.object_id, "第一丸", "停泊") and o.lon > ship.lon
    assert (o.ai.result_id, o.ai.score, o.ai.continuation) == ("d-4", 0.9, "自動継続")
    assert rows(dock)[f"o:{o.id}"][1] == "外部AI 0.90"
    # The candidate's: carried over as it was (a person did not say it is that result).
    press(dock, f"c:{near.object_id}", "継続")
    [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2" and o.object_id == near.object_id]
    assert (o.lon, o.lat, o.ai, o.activity) == (near.lon, near.lat, None, "航行")


def test_all_carried_over_at_once_go_where_the_ai_found_them(second):
    _p, dock, ship, near, far = second
    dock.carry_all()
    here = {o.object_id: o for o in living(dock.book.records) if o.image_id == "IMG2"}
    assert set(here) == {ship.object_id, near.object_id, far.object_id}
    assert here[ship.object_id].ai.result_id == "d-4" and here[near.object_id].ai is None and here[far.object_id].lon == far.lon
    assert dock.status.text() == "3 の対象物を継続として記録（うち AI の一致 1 件）"
    assert wait_for(lambda: settled(dock))
    assert dock.ai_label.text() == "AI 新規 1"
    # Taken back: matched again.
    dock.remove([here[ship.object_id]])
    assert rows(dock)[f"c:{ship.object_id}"][1].startswith("AI 一致 0.90")


def test_only_the_matched_ones_carried_over(second):
    _p, dock, ship, _near, _far = second
    dock.ai_menu.aboutToShow.emit()
    assert dock.ai_carry_action.text() == "AI の一致を継続（1 件）" and dock.ai_carry_action.isEnabled()
    dock.ai_carry_action.trigger()
    assert [o.object_id for o in living(dock.book.records) if o.image_id == "IMG2"] == [ship.object_id]
    dock.ai_menu.aboutToShow.emit()
    assert not dock.ai_carry_action.isEnabled()


def test_a_new_result_is_recorded_as_it_is_or_looked_at_in_the_form_first(second):
    _p, dock, _ship, near, _far = second
    d3 = key_of(dock, "d-3")
    # Its row: the form with what the AI says, put right by the person, its AI columns kept.
    dock._row_clicked(dock._row_keys.index(d3), 0)
    assert dock.form.isVisible() and dock.kind_input.text() == "船舶" and float(dock.length_input.text()) > 30
    assert "確信度 0.80" in dock.origin_text.text() and d3 in dock._chosen_keys()
    dock.object_input.setText("新しい船")
    dock.submit()
    [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2"]
    assert (o.object_name, o.ai.result_id, o.ai.continuation, o.activity) == ("新しい船", "d-3", "", "停泊")
    assert o.object_id != near.object_id and d3 not in rows(dock)
    # Taken back and recorded at once.
    dock.remove([o])
    assert d3 in rows(dock)
    assert dock.ai_record_button.isVisible() and dock.ai_record_button.text() == "新規を記録"
    dock.ai_record_button.click()
    [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2"]
    assert (o.object_name, o.ai.result_id) == ("船舶", "d-3")


def test_the_form_of_a_matched_thing_moved_by_the_person_is_no_longer_the_ais(second):
    _p, dock, ship, _near, _far = second
    source = next(c.source for c in dock.book.carried() if c.source.object_id == ship.object_id)
    dock.set_active(True)
    mark = next(m for m in dock.scene().marks if m.key == source.id)
    dock.map_clicked(mark.lon, mark.lat, mark)
    assert dock.pending[:2] == (mark.lon, mark.lat) and dock.pending[3].id == source.id
    dock._save_form_as(place=(139.75, 35.65))
    [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2"]
    assert (o.object_id, o.lon, o.ai) == (ship.object_id, 139.75, None)
    # The result is not that thing: a new one now.
    assert wait_for(lambda: settled(dock))
    assert key_of(dock, "d-4") in rows(dock)
    dock.remove([o])
    # Saved as it is: the AI's.
    dock.open_carried(source)
    dock.submit()
    [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2"]
    assert (o.ai.result_id, o.ai.continuation) == ("d-4", "自動継続")


def test_a_mark_of_a_new_result_opens_its_form_and_a_wrong_one_is_rejected(second):
    _p, dock, _ship, _near, _far = second
    d3 = key_of(dock, "d-3")
    dock.set_active(True)
    mark = next(m for m in dock.scene().marks if m.role == "ai")
    dock.map_clicked(mark.lon, mark.lat, mark)
    assert dock.form_found.tag == d3[2:] and dock._chosen_rows()[0] == {d3}
    dock.close_form()
    press(dock, d3, "誤検出")
    [a] = [a for a in dock.book.areas if a.deleted_at is None]
    assert a.ai.result_id == "d-3" and d3 not in rows(dock) and f"a:{a.id}" in rows(dock)
    # Its 誤検出 deleted: listed again.
    dock.remove_areas([a])
    assert d3 in rows(dock)


def test_what_a_result_is_can_be_chosen_by_hand(second):
    _p, dock, ship, near, _far = second
    d3, d4 = key_of(dock, "d-3"), key_of(dock, "d-4")
    # The match let go: a result of its own, the thing where it was.
    dock.unmatch([ship.object_id])
    shown = rows(dock)
    assert d4 in shown and shown[f"c:{ship.object_id}"][1] == "AI 該当なし"
    # The candidate said to be that thing.
    [o] = dock.continue_found(d3[2:], near.object_id)
    assert (o.object_id, o.ai.result_id, o.ai.continuation) == (near.object_id, "d-3", "選択継続")
    assert dock.continue_found(d4[2:], ship.object_id)[0].object_id == ship.object_id


def test_the_scores_set_in_the_menu_are_followed(second):
    _p, dock, ship, _near, _far = second
    dock.ai_sure_menu.aboutToShow.emit()
    next(a for a in dock.ai_sure_menu.actions() if a.text() == "0.95").trigger()
    assert wait_for(lambda: settled(dock))
    assert dock._ai_now().sure == set() and dock._ai_now().matched.keys() == {ship.object_id}
    # Both are to be looked at now, the least sure first; the row after the one chosen next.
    d3 = key_of(dock, "d-3")
    dock.next_found()
    assert dock._chosen_rows()[0] == {d3}
    dock.next_found()
    assert dock._chosen_rows()[0] == {f"c:{ship.object_id}"}
    dock.ai_least_menu.aboutToShow.emit()
    next(a for a in dock.ai_least_menu.actions() if a.text() == "0.90").trigger()
    assert wait_for(lambda: settled(dock))
    # (The list keeps to the map's view, on the ship now: the others are not counted.)
    assert d3 not in rows(dock) and dock.ai_label.text() == "AI 一致 1"


def test_only_the_new_results_in_view_are_recorded_at_once(second):
    """「一覧は地図の表示範囲の記録だけ」: the buttons say so, as 「範囲内を継続」 does."""
    _p, dock, _ship, _near, _far = second
    dock.unmatch([c.source.object_id for c in dock.book.carried()])
    assert dock.ai_label.text().startswith("AI 新規 2")
    d3 = key_of(dock, "d-3")
    dock.feed.zoom_to([next(i for i, (_s, r) in enumerate(dock.feed.rows) if r.key == "d-3")])
    dock._view_flush()
    dock.render()
    assert [k for k in rows(dock) if k.startswith("r:")] == [d3]
    assert "（範囲外の新規 1）" in dock.ai_label.text() and dock.ai_record_button.text() == "範囲内の新規を記録"
    dock.ai_record_button.click()
    assert [o.ai.result_id for o in living(dock.book.records) if o.image_id == "IMG2"] == ["d-3"]


def test_the_list_filters_hold_for_the_new_results_too(second):
    _p, dock, _ship, _near, _far = second
    d3 = key_of(dock, "d-3")
    dock.filter_root("車両")
    assert d3 not in rows(dock)
    dock.filter_root("船舶")
    assert d3 in rows(dock)
    dock.filter_root(None)
    dock.mine_only.setChecked(True)
    assert d3 not in rows(dock) and not dock.ai_record_button.isVisible()
    dock.mine_only.setChecked(False)


def test_who_does_not_record_ai_results_sees_them_only(second, monkeypatch):
    _p, dock, ship, _near, _far = second
    monkeypatch.setattr(dock, "allows", lambda feature: feature != "ai_results.import")
    dock.roles_changed()
    assert wait_for(lambda: settled(dock))
    shown = rows(dock)
    assert shown[key_of(dock, "d-3")][2] == [] and shown[f"c:{ship.object_id}"][1].startswith("AI 一致")
    assert not dock.ai_record_button.isVisible()
    press(dock, f"c:{ship.object_id}", "継続")
    [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2"]
    assert (o.lon, o.ai) == (ship.lon, None)


def test_those_who_train_the_ai_only_look(second, monkeypatch):
    """AI 学習の担当 (tsudo 2026-12-24): the records and the AI results are there to be seen, nothing records, changes or deletes."""
    from qgis.PyQt.QtWidgets import QAbstractButton

    from mikage.core import roles

    _p, dock, ship, near, _far = second
    monkeypatch.setattr(dock, "allows", lambda feature: roles.allows(feature, ["TRAINER"]))
    dock.roles_changed()
    assert wait_for(lambda: settled(dock)) and dock.looks_only
    shown = rows(dock)
    d3 = key_of(dock, "d-3")
    assert shown[f"c:{ship.object_id}"] == ("第一丸", "AI 一致 0.90・9 m", []) and shown[d3] == ("AI 新規", "外部AI 0.80", [])
    dock.show_row(f"c:{ship.object_id}")
    APP.processEvents()

    def buttons() -> set:
        return {b.text() for b in dock.findChildren(QAbstractButton) if b.isVisibleTo(dock) and b.text()}

    assert buttons() == {"◀", "▶", "画像", "AI", "ビュー"}
    assert dock.unclassed_button.isHidden() and dock.open_unclassed() is None
    dock.ai_menu.aboutToShow.emit()
    assert dock.ai_train_action.isVisible() and dock.ai_next_action.isVisible() and not dock.ai_carry_action.isVisible()

    # However it is asked (a key, a mark on the map, a list's double click, another window): said why, and nothing recorded.
    before = [(o.id, o.updated_at) for o in dock.book.records]
    dock.set_active(True)
    assert not dock.active and "観測記録" in dock.status.text()
    dock.set_area_mode(True)
    dock.set_many_mode("stamp")
    dock.open_form(139.7, 35.6)
    dock.open_carried(near)
    dock.open_found(d3[2:])
    assert not dock.area_mode and not dock.many.mode and dock.pending is None and not dock.form.isVisible()
    dock.carry_all()
    dock.record_new(ask=False)
    dock.reject_found([d3[2:]])
    dock.remove([ship])
    assert [(o.id, o.updated_at) for o in dock.book.records] == before and not dock.book.areas

    # The flow of a thing is there to be looked at (its row's only button), a record's double click opens no form.
    dock.step(-1)
    assert wait_for(lambda: dock.book.current.id == "IMG1" and settled(dock))
    [record] = [k for k, v in rows(dock).items() if v[0] == "第一丸"]
    assert rows(dock)[record][2] == ["流れ"]
    press(dock, record, "流れ")
    dock._row_double_clicked(dock._row_keys.index(record), 0)
    assert dock.pending is None and buttons() == {"◀", "▶", "画像", "AI", "ビュー", "×"}

    # The one who records again: as before.
    monkeypatch.setattr(dock, "allows", lambda feature: roles.allows(feature, ["TRAINER", "OBSERVER"]))
    dock.roles_changed()
    assert "クリック記録" in buttons() and "すべて継続" not in buttons() and not dock.looks_only


def test_recording_ends_when_the_role_goes(second, monkeypatch):
    _p, dock, _ship, near, _far = second
    dock.set_active(True)
    dock.open_carried(near)
    assert dock.active and dock.pending is not None
    monkeypatch.setattr(dock, "allows", lambda feature: feature != "observations.record")
    dock.roles_changed()
    assert not dock.active and dock.pending is None and dock.record_button.isHidden()


def test_the_next_one_to_look_at_comes_once_one_is_judged(second):
    """N: the least sure result; recorded or continued there, the next comes by itself (tsudo 2026-12-24)."""
    _p, dock, ship, _near, _far = second
    dock.feed.set_sure(0.95)
    assert wait_for(lambda: settled(dock))
    d3 = key_of(dock, "d-3")
    dock.next_found()
    assert dock._chosen_rows()[0] == {d3}
    # Continued as one of the things: on to the one matched, which 「継続」 records where the AI found it; none left then.
    dock.continue_found(d3[2:], _near.object_id)
    assert wait_for(lambda: dock._chosen_rows()[0] == {f"c:{ship.object_id}"})
    press(dock, f"c:{ship.object_id}", "継続")
    assert wait_for(lambda: dock.status.text() == "要確認の AI の結果なし")
    assert len([o for o in living(dock.book.records) if o.image_id == "IMG2"]) == 2


def test_the_dock_comes_with_the_results_and_the_map_chooses_in_the_list(second):
    _p, dock, ship, _near, _far = second
    [layer] = dock.feed.layers
    ids = {f["result_id"] if "result_id" in f.fields().names() else f.id(): f.id() for f in layer.getFeatures()}
    assert len(ids) == 2
    layer.selectAll()
    assert dock._chosen_rows()[0] == {f"c:{ship.object_id}", key_of(dock, "d-3")}
    # Chosen in the list: chosen in the layer.
    dock.show_row(key_of(dock, "d-3"))
    assert wait_for(lambda: layer.selectedFeatureCount() == 1)
    # A row of no result lets go of it; what the person chose in the layer stays for such a row.
    dock.table.clearSelection()
    assert wait_for(lambda: layer.selectedFeatureCount() == 0)
    dock.hide()
    dock.feed.arrived.emit()
    assert not dock.isHidden()


def test_nothing_of_the_ai_while_withheld(second):
    """判読の練習: the results would tell the answers."""
    p, dock, ship, _near, _far = second
    p.api.ai_results.withhold("練習中")
    assert wait_for(lambda: dock.ai_box.isHidden())
    assert rows(dock)[f"c:{ship.object_id}"][1] == "" and not any(k.startswith("r:") for k in rows(dock))
    assert dock.table.horizontalHeaderItem(1).text() == "種別"
    p.api.ai_results.withhold("")
    assert wait_for(lambda: len(dock.feed.rows) == 2 and settled(dock))
    assert rows(dock)[f"c:{ship.object_id}"][1].startswith("AI 一致")


def test_going_back_to_an_image_shows_its_results(second):
    _p, dock, _ship, _near, _far = second
    dock.step(-1)
    assert wait_for(lambda: dock.book.current.id == "IMG1" and settled(dock))
    # The car a table names, the weak ship; the ship recorded says where it came from.
    shown = rows(dock)
    assert {k[:2] for k in shown} == {"o:", "r:"} and "トラックA" in {v[0] for v in shown.values()}


@pytest.mark.parametrize("plugin", [{"top": {"observationStores": [{"label": "共有", "url": RECORDS}]}}], indirect=True)
def test_on_a_shared_store_a_match_carried_over_is_listed_at_once_and_sent_behind(plugin):  # noqa: F811
    p, iface, tmp_path = plugin
    dock, esri = p.api.observation_dock, p.context.esri().transport
    texts = ("SOURCE", "AI_LAYER", "AI_RESULT_ID", "AI_MODEL", "AI_CONTINUATION")
    layer = esri.add_layer(RECORDS, FakeLayer({**{n: TYPES.get(n, "esriFieldTypeString") for n in (*FIELDS, *texts)},
                                               "WIDTH_M": "esriFieldTypeDouble", "AI_SCORE": "esriFieldTypeDouble", "AI_DETECTED_AT": "esriFieldTypeDate"}))

    def still() -> bool:
        return settled(dock) and dock.book.loaded and not dock._running and not dock._queue and not dock.sending_ids()

    iface.setActiveLayer(open_catalog_image(tmp_path, "IMG1"))
    assert wait_for(lambda: dock.book.current is not None and dock.book.current.id == "IMG1" and len(dock.feed.rows) == 3 and still())
    dock.record_found([dock.feed.rows[0][1].tag])
    assert wait_for(lambda: len(layer.rows) == 1 and still())
    [ship] = living(dock.book.records)
    iface.setActiveLayer(open_catalog_image(tmp_path, "IMG2"))
    assert wait_for(lambda: dock.book.current.id == "IMG2" and len(dock.feed.rows) == 2 and still())

    # The server slow to save: what 「継続」 records is there at once, 送信中, and is no match left to carry over.
    go, answer = threading.Event(), esri.answer
    esri.answer = lambda url, form: (go.wait(10) if url.endswith("applyEdits") else None, answer(url, form))[1]
    try:
        press(dock, f"c:{ship.object_id}", "継続")
        [o] = [o for o in living(dock.book.records) if o.image_id == "IMG2"]
        assert dock.sending_ids() == {o.id} and len(layer.rows) == 1
        assert (o.object_id, o.ai.result_id, o.ai.continuation) == (ship.object_id, "d-4", "自動継続")
        assert f"o:{o.id}" in rows(dock) and f"c:{ship.object_id}" not in rows(dock)
    finally:
        go.set()
    assert wait_for(lambda: len(layer.rows) == 2 and still())
    sent = layer.rows[1]["attributes"]
    assert (sent["IMAGE_ID"], sent["AI_RESULT_ID"], sent["AI_SCORE"], sent["AI_CONTINUATION"]) == ("IMG2", "d-4", 0.9, "自動継続")
    assert rows(dock)[f"o:{o.id}"][1] == "外部AI 0.90" and dock.ai_label.text() == "AI 新規 1"


def test_a_class_name_the_classification_does_not_have_is_asked_once_or_chosen_in_the_form(plugin):  # noqa: F811
    """分類の必須化 (tsudo 2026-12-24): no AI result is recorded as what the classification does not have (「car」)."""
    p, iface, tmp_path = plugin
    dock = p.api.observation_dock
    iface.setActiveLayer(open_catalog_image(tmp_path, "IMG1"))
    assert wait_for(lambda: dock.book.current is not None and dock.book.current.id == "IMG1" and len(dock.feed.rows) == 3 and settled(dock))
    car = next(f"r:{r.tag}" for _s, r in dock.feed.rows if r.cls == "car")
    at = dock.table
    assert at.item(dock._row_keys.index(car), 2).text() == "car（分類体系になし）"
    # In the form: no class by itself, asked for before it is saved.
    dock.open_found(car[2:])
    assert dock.kind_input.text() == "" and dock.measure_note.text() == "「car」は分類体系にない。分類を選択"
    dock.submit(True)
    assert dock.pending is not None and "分類" in dock.measure_note.text() and not living(dock.book.records)
    dock.close_form()
    # At once: which class it is asked once; not said, left out.
    asked = []
    dock.feed.ask_classes = lambda _parent, names, _taxa: asked.append(names)
    dock.record_found([car[2:]])
    assert asked == [[("car", 1)]] and not living(dock.book.records) and "分類が未選択" in dock.feed.status
    dock.feed.ask_classes = lambda _parent, _names, _taxa: {"car": "車両"}
    dock.record_found([car[2:]])
    [o] = living(dock.book.records)
    assert o.kind == "車両" and o.ai is not None
