"""
候補の種別 in the observation dock (tsudo 2026-12-10, 「A か B か分からない」; ui/obs_dock/kind_candidates.py): the form's
「候補」 (as Ctrl held) adds classes and individuals as candidates, the kind is their common class, the row lists them;
a plain click is one kind again; the list shows them; 「このモノの詳細」 offers each to 同定.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtWidgets import QLabel, QPushButton, QToolButton  # noqa: E402

from mikage.core.obs.candidates import KindCandidate, candidate_state  # noqa: E402
from mikage.core.obs.taxonomy import Member, Taxon  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import _flow_button, plugin  # noqa: E402,F401 (the fixture)

TAXA = [
    # Ships are told apart by name (艦名): a name of an individual is one thing.
    Taxon(["船舶"], name_label="艦名"),
    Taxon(["船舶", "護衛艦", "あさぎり型"], specs={"全長": "137"}, members=["DD-151", "DD-152"]),
    Taxon(["船舶", "護衛艦", "むらさめ型"], specs={"全長": "151"}),
    Taxon(["船舶", "補給艦", "ましゅう型"], specs={"全長": "221"}),
    Taxon(["航空機", "哨戒機", "P-1"], specs={"全長": "38"}),
]


def row_texts(dock) -> list[str]:
    """What 「候補の種別:」 says (its label, the candidates' buttons, its notes)."""
    if not dock.cands_box.isVisibleTo(dock.basic_page):
        return []
    out = []
    for i in range(dock.cands_layout.count()):
        w = dock.cands_layout.itemAt(i).widget()
        if isinstance(w, (QLabel, QToolButton)):
            out.append(w.text())
    return out


def level(dock, text: str) -> QToolButton:
    """The level button (or individual's) whose name is `text` (marked 「？」 or not)."""
    found = [b for b in dock.kind_path_box.findChildren(QToolButton) if b.text().lstrip("？") == text and b.isVisible()]
    assert found, text
    return found[0]


def thing(book, name: str):
    return next(f for f in book.flows() if f.name == name)


def open_new(dock, kind: str = "船舶 > 護衛艦 > あさぎり型") -> None:
    dock.set_two_point(False)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    assert dock.form.isVisible()
    dock.kind_input.setText(kind)
    dock._kind_changed()


def test_candidates_are_picked_in_the_form_and_the_kind_is_their_common_class(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.book.set_taxonomy(TAXA)
    assert dock.book.keeps_candidates()
    open_new(dock)
    assert dock.cands_button.isVisible() and row_texts(dock) == []
    # 「候補」 pressed (as Ctrl held): むらさめ型 clicked is the second candidate, the kind their class.
    dock.cands_button.setChecked(True)
    level(dock, "むらさめ型").click()
    assert dock.kind_input.text() == "船舶 > 護衛艦"
    assert row_texts(dock) == ["候補の種別:", "あさぎり型 ×", "むらさめ型 ×", "やめる"]
    assert level(dock, "あさぎり型").text() == "？あさぎり型" and level(dock, "むらさめ型").text() == "？むらさめ型"
    # Down another branch: 補給艦 then ましゅう型 (which takes 補給艦's place); the kind goes up to 船舶.
    level(dock, "補給艦").click()
    assert dock.kind_input.text() == "船舶"
    level(dock, "ましゅう型").click()
    assert [c.name() for c in dock.form_cands] == ["あさぎり型", "むらさめ型", "ましゅう型"]
    assert dock.kind_input.text() == "船舶"
    # Another 大分類: refused, said.
    level(dock, "航空機").click()
    assert "候補は同じ大分類の中だけ" in row_texts(dock) and len(dock.form_cands) == 3
    # One taken off with ×.
    [x] = [b for b in dock.cands_box.findChildren(QToolButton) if b.text() == "ましゅう型 ×"]
    x.click()
    assert dock.kind_input.text() == "船舶 > 護衛艦" and [c.name() for c in dock.form_cands] == ["あさぎり型", "むらさめ型"]
    dock.cands_button.setChecked(False)
    dock.object_input.setText("不明艦A")
    dock.submit()
    [o] = dock.book.living()
    assert o.kind == "船舶 > 護衛艦" and o.read_kind == "船舶 > 護衛艦"
    assert [c.kind for c in o.candidates] == ["船舶 > 護衛艦 > あさぎり型", "船舶 > 護衛艦 > むらさめ型"]
    assert all(c.class_id for c in o.candidates)
    # The list says them.
    dock.render()
    kinds = [dock.table.item(r, 1).text() for r in range(dock.table.rowCount())]
    assert "船舶 > 護衛艦（候補: あさぎり型・むらさめ型）" in kinds

    # Opened again: they are there; a plain click chooses one kind, and they go.
    dock.open_form(o.lon, o.lat, editing=o)
    assert row_texts(dock)[:3] == ["候補の種別:", "あさぎり型 ×", "むらさめ型 ×"]
    level(dock, "むらさめ型").click()
    assert dock.kind_input.text() == "船舶 > 護衛艦 > むらさめ型" and dock.form_cands == () and row_texts(dock) == []
    dock.submit()
    assert wait_for(lambda: dock.book.living()[0].kind == "船舶 > 護衛艦 > むらさめ型")
    assert dock.book.living()[0].candidates == ()


def test_an_individual_is_a_candidate_and_a_thing_carried_over_keeps_them(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.book.set_taxonomy(TAXA)
    open_new(dock)
    dock.object_input.setText("DD-151")
    dock._object_typed(chosen=True)
    dock.cands_button.setChecked(True)
    level(dock, "DD-152").click()
    # The individual in 「モノ」 was the first candidate: not known to be it, so a new record's name is cleared.
    assert [(c.kind, c.member) for c in dock.form_cands] == [("船舶 > 護衛艦 > あさぎり型", "DD-151"), ("船舶 > 護衛艦 > あさぎり型", "DD-152")]
    assert dock.object_input.text() == "" and dock.kind_input.text() == "船舶 > 護衛艦 > あさぎり型"
    assert level(dock, "DD-151").text() == "？DD-151"
    dock.cands_button.setChecked(False)
    dock.submit()
    [o] = dock.book.living()
    assert candidate_state(o) == "未決着" and [c.member for c in o.candidates] == ["DD-151", "DD-152"]
    # 継続 on the next image: the form starts with them.
    dock.step(1)
    dock.open_form(o.lon, o.lat, source=o)
    assert row_texts(dock)[:3] == ["候補の種別:", "DD-151 ×", "DD-152 ×"]
    dock.submit()
    assert wait_for(lambda: len(dock.book.records) == 2)
    carried = [r for r in dock.book.records if r.id != o.id][0]
    assert [c.member for c in carried.candidates] == ["DD-151", "DD-152"]


def test_size_candidates_all_at_once(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.book.set_taxonomy(TAXA)
    open_new(dock, "船舶")
    dock.length_input.setText("144")
    dock.length_input.textEdited.emit("144")
    [every] = [b for b in dock.size_box.findChildren(QToolButton) if b.objectName() == "obsSizeAllCandidates"]
    assert every.isVisibleTo(dock.basic_page)
    every.click()
    assert {c.name() for c in dock.form_cands} == {"あさぎり型", "むらさめ型"}
    assert dock.kind_input.text() == "船舶 > 護衛艦"


def test_the_things_details_offer_each_candidate_to_identify(plugin):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert book.set_taxonomy(TAXA)
    book.add(139.7, 35.6, object="不明艦B", kind="船舶", activity="航行",
             candidates=[KindCandidate("船舶 > 護衛艦 > あさぎり型", member="DD-151"), "船舶 > 護衛艦 > むらさめ型"])
    book.add(139.71, 35.61, object="DD-151", kind="船舶 > 護衛艦 > あさぎり型", activity="航行")
    dock.render()
    APP.processEvents()
    names = [dock.table.item(r, 0).text() for r in range(dock.table.rowCount())]
    _flow_button(dock.table, names.index("不明艦B")).click()
    dock.flow_more.set_open(True)
    APP.processEvents()
    assert dock.flow_cands.isVisibleTo(dock.flow_more)
    buttons = {b.text(): b for b in dock.flow_cands.findChildren(QToolButton)}
    assert set(buttons) == {"DD-151 に同定", "むらさめ型 に同定"}
    # A class: its kind in 「種別」; nothing saved until 「名前・種別の変更」.
    buttons["むらさめ型 に同定"].click()
    assert dock.rekind_input.text() == "船舶 > 護衛艦 > むらさめ型" and thing(book, "不明艦B").kind == "船舶 > 護衛艦"
    # An individual already recorded as another thing: 統合 offered (chosen as the thing to merge into).
    buttons["DD-151 に同定"].click()
    assert dock.rename_input.text() == "DD-151" and dock.rekind_input.text() == "船舶 > 護衛艦 > あさぎり型"
    assert dock.flow_cands_note.isVisibleTo(dock.flow_more) and "統合" in dock.flow_cands_note.text()
    assert dock.merge_select.currentData() == thing(book, "DD-151").object_id
    # 同定 as むらさめ型: settled, the candidates kept.
    buttons["むらさめ型 に同定"].click()
    dock.rename_input.setText("不明艦B")
    [rename] = [b for b in dock.flow_more.findChildren(QPushButton) if b.text() == "名前・種別の変更"]
    rename.click()
    assert wait_for(lambda: thing(book, "不明艦B").kind == "船舶 > 護衛艦 > むらさめ型")
    [o] = [r for r in book.living() if r.object_name == "不明艦B"]
    assert candidate_state(o) == "決着" and len(o.candidates) == 2 and o.read_kind == "船舶 > 護衛艦"
    # Its form: the settled candidates are not offered again, a line says what they were; saved as they are.
    dock.open_form(o.lon, o.lat, editing=o)
    assert dock.form_cands == () and row_texts(dock) == ["候補の種別:", "DD-151・むらさめ型（決着）"]
    dock.note_input.setText("見直し")
    dock.submit()
    assert wait_for(lambda: [r.note for r in book.living() if r.object_name == "不明艦B"] == ["見直し"])
    [o] = [r for r in book.living() if r.object_name == "不明艦B"]
    assert len(o.candidates) == 2
