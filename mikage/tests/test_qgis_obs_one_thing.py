"""対象物を 1 つに保つ, on the screens (tsudo 2026-12-24 「想定外のデータで一貫性が壊れる可能性があるインプット」, 優先度 高;
ui/obs_dock/one_thing.py): a name written another way is the thing recorded, one name in two 大分類 is two things, and what
would split a thing, or make two one, is asked first; every question can be left with nothing changed."""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject  # noqa: E402

from mikage.tests.fake_esri import FakeEsri  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import _listed, bare, plugin  # noqa: E402,F401 (the fixtures)
from mikage.tests.test_qgis_obs_sending import _shared  # noqa: E402
from mikage.tests.test_qgis_unclassed import kept  # noqa: E402
from mikage.ui import docks  # noqa: E402
from mikage.ui.obs_dock import one_thing  # noqa: E402
from mikage.ui.obs_dock.one_thing import APART, MERGE, OVER, SECOND, SPLIT, WHOLE  # noqa: E402

SHIP, PLANE = "船舶 > 護衛艦", "航空機 > 哨戒機"


class Asked:
    """What was asked (the window's title, its text, its answers), answered as said."""

    def __init__(self):
        self.answers, self.questions, self.meanwhile = [], [], None

    def __call__(self, _parent, title, text, choices, back=""):
        self.questions.append((title, text, [c[0] for c in choices], back))
        if self.meanwhile is not None:
            self.meanwhile()
        return self.answers.pop(0)


@pytest.fixture
def asked(monkeypatch):
    a = Asked()
    monkeypatch.setattr(one_thing, "ask_which", a)
    return a


@pytest.fixture
def dock(plugin):  # noqa: F811
    d = plugin[2]
    offer(d.book, SHIP, PLANE)
    d.set_active(True)
    return d


def three(dock, name="5123", kind=SHIP, object_id="A"):
    """A thing on the three images: records a, b, c."""
    kept(dock, *(dict(id=i, object_id=object_id, object_name=name, kind=kind, image=f"d{n}.tif") for n, i in enumerate("abc", 1)))


def typed(dock, name, kind="", at=139.75):
    """The form of a new record with a name typed (after a kind chosen, when given)."""
    dock.map_clicked(at, 35.6, None)
    if kind:
        dock.choose_kind(kind.split(" > "))
    dock.object_input.setText(name)
    dock._object_typed()


def hint(dock):
    return (dock.thing_hint_label.text(), dock.thing_hint_button.text()) if dock.thing_hint.isVisibleTo(dock.form) else None


def test_a_name_written_another_way_is_said_to_be_the_thing_recorded(dock, asked):
    kept(dock, dict(id="a", object_id="A", object_name="DDH-183", kind=SHIP, activity="停泊", image="d1.tif"))
    dock.step(1)
    typed(dock, "ｄｄｈ 183")
    assert hint(dock) == ("「ｄｄｈ 183」は記録済みの対象物「DDH-183」（船舶 > 護衛艦・記録 1 件）として記録", "別の対象物にする")
    assert dock.kind_input.text() == SHIP and dock.activity_input.text() == "停泊"  # its class and activity come with it
    # Another thing after all, and the same one again.
    dock.thing_hint_button.click()
    assert hint(dock) == ("「ｄｄｈ 183」は「DDH-183」とは別の対象物として記録", "同じ対象物にする") and dock.form_values().apart
    dock.thing_hint_button.click()
    assert hint(dock)[1] == "別の対象物にする" and not dock.form_values().apart
    dock.submit()
    [o] = dock.book.here()
    assert (o.object_id, o.object_name) == ("A", "DDH-183") and not asked.questions
    # Said to be another: a thing of its own, by the name typed. A name typed after is not said so.
    dock.step(1)
    typed(dock, "DDH183")
    dock.thing_hint_button.click()
    dock.object_input.setText("DDH 183")
    dock._object_typed()
    assert hint(dock)[1] == "別の対象物にする"
    dock.thing_hint_button.click()
    dock.submit()
    [o] = dock.book.here()
    assert o.object_id != "A" and o.object_name == "DDH 183" and not asked.questions
    # Its name as it is: nothing said.
    dock.step(-1)
    typed(dock, "DDH-183")
    assert hint(dock) is None


def test_one_name_in_two_top_classes_is_two_things(dock, asked):
    kept(dock, dict(id="a", object_id="A", object_name="5123", kind=SHIP, image="d1.tif"))
    dock.step(1)
    typed(dock, "5123", PLANE)
    assert dock.kind_input.text() == PLANE  # the class chosen stays
    assert hint(dock) == ("「5123」は船舶の対象物にもある（大分類が違うため、別の対象物として記録）", "船舶の「5123」にする")
    dock.submit()
    [o] = dock.book.here()
    assert o.object_id != "A" and (o.object_name, o.kind) == ("5123", PLANE)
    # The ship meant after all: its class comes with it.
    dock.step(1)
    typed(dock, "5123", "車両")
    dock.thing_hint_button.click()
    assert dock.kind_input.text() in (SHIP, PLANE) and hint(dock) is None
    dock.choose_kind(["船舶"])
    dock.submit()
    assert [x.object_id for x in dock.book.here()] == ["A"] and not asked.questions


def test_a_record_of_another_top_class_than_its_things_others_is_asked_about(dock, asked):
    three(dock)
    book = dock.book
    dock.open_record(book.record("a"))
    dock.choose_kind(PLANE.split(" > "))
    # Left: the form as it was, nothing saved.
    asked.answers = [""]
    dock.submit()
    title, text, answers, back = asked.questions[-1]
    assert (title, answers, back) == ("対象物の大分類", [WHOLE, SPLIT], "入力に戻る")
    assert text.splitlines()[0] == "「5123」のほかの記録 2 件は「船舶」" and "ほかの記録 2 件の種別も「航空機 > 哨戒機」に" in text
    assert dock.form.isVisible() and dock.kind_input.text() == PLANE and book.record("a").kind == SHIP and book.drafts() == []
    asked.answers = [SPLIT]
    dock.submit()
    assert not dock.form.isVisible() and book.record("a").kind == PLANE and book.record("a").object_id != "A"
    assert [book.record(i).kind for i in "bc"] == [SHIP, SHIP]
    # The whole thing.
    dock.step(1)
    dock.open_record(book.record("b"))
    dock.choose_kind(PLANE.split(" > "))
    asked.answers = [WHOLE]
    dock.submit()
    assert [(book.record(i).object_id, book.record(i).kind) for i in "bc"] == [("A", PLANE)] * 2


def test_a_second_record_of_a_thing_on_an_image_is_asked_about(dock, asked):
    three(dock, "いずも")
    book = dock.book
    typed(dock, "いずも")
    dock.activity_input.setText("航行")
    asked.answers = [""]
    dock.submit()
    title, text, answers, back = asked.questions[-1]
    assert (title, answers, back) == ("記録済みの対象物", [OVER, SECOND], "入力に戻る") and text.startswith("「いずも」はこの画像に記録済み")
    assert dock.form.isVisible() and len(book.here()) == 1
    # The record there changed instead: no second one.
    asked.answers = [OVER]
    dock.submit()
    [o] = book.here()
    assert (o.id, o.activity, round(o.lon, 2)) == ("a", "航行", 139.75) and not dock.form.isVisible()
    typed(dock, "いずも", at=139.65)
    asked.answers = [SECOND]
    dock.submit()
    assert [x.object_id for x in book.here()] == ["A", "A"] and len({x.id for x in book.here()}) == 2
    # A record given the name of a thing on the image: it cannot be made the other one's update.
    kept(dock, dict(id="k", object_id="K", object_name="かが", kind=SHIP, image="d1.tif"))
    dock.open_record(book.record("k"))
    dock.object_input.setText("いずも")
    asked.answers = [""]
    dock.submit()
    assert asked.questions[-1][2] == [SECOND] and book.record("k").object_id == "K"


def test_records_changed_together_are_asked_about_once(dock, asked):
    three(dock)
    book = dock.book
    asked.answers = [""]
    outcome = dock.apply_bulk(["a", "b"], {"kind": PLANE})
    assert outcome.across and not outcome.saved and {o.kind for o in book.living()} == {SHIP}
    title, text, answers, back = asked.questions[-1]
    assert (title, answers, back) == ("対象物の大分類", [WHOLE, SPLIT], "") and "「5123」のほかの記録 1 件は「船舶」" in text and "選んだ記録だけを新しい対象物" in text
    asked.answers = [SPLIT]
    assert len(dock.apply_bulk(["a", "b"], {"kind": PLANE}).saved) == 2
    assert book.record("a").object_id == book.record("b").object_id != "A" and book.record("c").kind == SHIP
    three(dock)
    asked.answers = [WHOLE]
    dock.apply_bulk(["a"], {"kind": PLANE})
    assert [(book.record(i).object_id, book.record(i).kind) for i in "abc"] == [("A", PLANE)] * 3
    # Nothing to ask within the 大分類.
    n = len(asked.questions)
    assert len(dock.apply_bulk(["a"], {"kind": "航空機"}).saved) == 1 and len(asked.questions) == n


def renamed(dock, object_id, name):
    dock.choose(object_id)
    dock.flow_more.set_open(True)
    dock.rename_input.setText(name)
    dock._rename_chosen()


def test_a_name_another_thing_has_is_merged_or_given_knowingly(dock, asked):
    kept(dock, dict(id="a", object_id="A", object_name="あおば", kind=SHIP, image="d1.tif"),
         dict(id="k", object_id="K", object_name="DDH-184", kind=SHIP, image="d2.tif"),
         dict(id="p", object_id="P", object_name="5123", kind=PLANE, image="d1.tif"))
    book = dock.book
    asked.answers = [""]
    renamed(dock, "A", "ddh184")
    title, text, answers, _back = asked.questions[-1]
    assert (title, answers) == ("名前の変更", [MERGE, APART]) and text.startswith("「DDH-184」はほかの対象物（船舶 > 護衛艦・記録 1 件）の名前")
    assert book.record("a").object_name == "あおば"
    asked.answers = [APART]
    renamed(dock, "A", "ddh184")
    assert (book.record("a").object_id, book.record("a").object_name) == ("A", "ddh184")
    asked.answers = [MERGE]
    renamed(dock, "A", "DDH-184")
    assert (book.record("a").object_id, book.record("a").object_name) == ("K", "DDH-184") and dock.chosen == "K"
    # One of another 大分類 has it: two things of a name, as they are recorded.
    n = len(asked.questions)
    renamed(dock, "K", "5123")
    assert book.record("a").object_name == "5123" and len(asked.questions) == n


def test_only_things_of_its_top_class_are_offered_to_merge_with(dock, monkeypatch):
    kept(dock, dict(id="a", object_id="A", object_name="あおば", kind=SHIP, image="d1.tif"),
         dict(id="k", object_id="K", object_name="かが", kind="船舶", image="d1.tif"),
         dict(id="p", object_id="P", object_name="P-1", kind=PLANE, image="d2.tif"),
         dict(id="x", object_id="X", object_name="古い船", kind="", image="d3.tif"))
    dock.choose("A")
    offered = [dock.merge_select.itemData(i) for i in range(1, dock.merge_select.count())]
    assert sorted(offered) == ["K", "X"]
    # Both on an image: said before they are one.
    said = []
    from mikage.ui import observation_dock

    monkeypatch.setattr(observation_dock, "ask_no", lambda _p, _t, text, yes="": said.append(text) or False)
    dock.merge_select.setCurrentIndex(dock.merge_select.findData("K"))
    dock._merge_chosen()
    assert "両方の記録がある画像が 1 枚" in said[-1] and dock.book.record("a").object_id == "A"
    dock.merge_select.setCurrentIndex(dock.merge_select.findData("X"))
    dock._merge_chosen()
    assert "両方の記録" not in said[-1]


def test_a_deleted_record_does_not_come_back_beside_the_one_made_since(dock):
    three(dock, "いずも")
    book = dock.book
    book.remove([book.record("a")])
    typed(dock, "いずも")
    dock.submit()
    assert len(book.here()) == 1
    dock.restore([book.record("a")])
    assert len(book.here()) == 1 and book.status == "この画像に今の記録がある 1 件は復元せず（1 つの対象物は 1 画像に 1 件）"


def test_a_form_closed_with_its_image_that_must_be_asked_about_is_kept(dock, asked, monkeypatch):
    three(dock, "いずも")
    book, on = dock.book, dock.book.current
    monkeypatch.setattr(dock, "ask_unsaved", lambda *_a: "save")
    typed(dock, "いずも")
    dock.note_input.setText("沖に移動")
    QgsProject.instance().removeMapLayers(list(on.layer_ids))
    assert wait_for(lambda: "確認が必要なため「保存できなかった観測記録」に保管" in dock.status.text())
    assert "記録済み" in dock.status.text() and not asked.questions
    assert [o.id for o in book.living() if o.image_id == on.id] == ["a"] and [d.record.object_name for d in book.drafts()] == ["いずも"]


def test_a_shared_store_is_asked_for_the_things_other_records_first(bare, asked):  # noqa: F811
    p, iface, dock, tmp_path = bare
    fake = FakeEsri()
    layer = _shared(p, dock, tmp_path, fake)
    offer(dock.book, SHIP, PLANE)
    here = dock.book.images[0]
    # The thing's other record is far from the image (not among those read).
    from mikage.tests.test_obs import obs

    dock.book.store.save([obs(id="near", object_id="A", object_name="5123", kind=SHIP, image_id=here.id, image_name=here.name, image_time=here.time),
                          obs(id="far", object_id="A", object_name="5123", kind=SHIP, image_id="other", image_name="other", image_time=here.time - 1, lon=10.0, lat=10.0)])
    dock.reload()

    def settled():
        return dock.book.loaded and not dock._running and not dock._queue

    assert wait_for(settled)
    dock.set_active(True)
    dock.open_record(dock.book.record("near"))
    assert dock.book.record("far") is None or not dock.book.scoped
    dock.choose_kind(PLANE.split(" > "))
    asked.answers = [WHOLE]
    dock.submit()
    assert wait_for(lambda: asked.questions and settled())
    assert "ほかの記録 1 件" in asked.questions[-1][1] and len(asked.questions) == 1
    kinds = {r["OBS_ID"]: r["KIND"] for r in (row["attributes"] if "attributes" in row else row for row in layer.rows)}
    assert kinds == {"near": PLANE, "far": PLANE} and not dock.form.isVisible()


def test_the_question_window_gives_up_by_default(monkeypatch):
    from qgis.PyQt.QtWidgets import QMessageBox

    seen = {}

    def pressing(which):
        def run(box):
            seen["texts"], seen["default"], seen["escape"] = [b.text() for b in box.buttons()], box.defaultButton().text(), box.escapeButton().text()
            next(b for b in box.buttons() if b.text() == which).click()
            return 0
        monkeypatch.setattr(QMessageBox, "exec", run)

    choices = [(WHOLE, "すべての記録を変更"), (SPLIT, "別の対象物に分ける")]
    for press, answer in (("すべての記録を変更", WHOLE), ("別の対象物に分ける", SPLIT), ("取消", "")):
        pressing(press)
        assert docks.ask_which(None, "対象物の大分類", "どちら", choices) == answer
    assert set(seen["texts"]) == {"すべての記録を変更", "別の対象物に分ける", "取消"} and seen["default"] == seen["escape"] == "取消"
    pressing("入力に戻る")
    assert docks.ask_which(None, "対象物の大分類", "どちら", choices, "入力に戻る") == ""
