"""
Many known individuals in the record form (tsudo 2026-12-02: 「かなり量が多い個体があるとき、その他でまとめられると
選べないんだけど」): after MEMBER_CHIPS_MAX buttons, 「ほか n ▾」 opens every individual of the row in a list narrowed
by name or other name (ui/pick_list.py), the buttons before it staying where they are; and a level with more than
KIND_CHIPS_MAX classes is a drop-down whose list narrows the same way, or all buttons when the person chose so (tsudo
2026-12-25: 「長くなってもボタンがいい人もいるみたいだから、オプションでリストかボタンもできるように」; the individuals'
「ほか n ▾」 stays: 「あくまで分類のステップだけ」).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QEvent, QPoint, Qt  # noqa: E402
from qgis.PyQt.QtGui import QKeyEvent  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QWidget  # noqa: E402

from mikage.core.obs.taxonomy import taxonomy_of  # noqa: E402
from mikage.qgis_io.prefs import observations as obs_prefs  # noqa: E402
from mikage.tests.test_qgis_obs_form_steady import at, docked, settle  # noqa: E402,F401
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401
from mikage.ui.class_choice import ClassPickDialog  # noqa: E402
from mikage.ui.kind_levels import KIND_CHIPS_MAX, KindLevels, LevelsScroll  # noqa: E402
from mikage.ui.obs_dock.form import MEMBER_CHIPS_MAX  # noqa: E402
from mikage.ui.pick_list import PickItem, PickList, SearchCombo, fold, narrowed  # noqa: E402

#: 護衛艦 > いずも型 with 40 ships (two with other names), and a 級 row of 20 classes (a drop-down).
SHIPS = [f"艦{i:02d}" for i in range(38)]
TREE = [{"name": "船舶", "levels": ["大分類", "艦種", "型"], "nameLabel": "艦名", "children": [
    {"name": "護衛艦", "children": [
        {"name": "いずも型", "members": [*SHIPS[:30], {"name": "かが", "specs": {"別名": "DDH-184"}},
                                         {"name": "いずも", "specs": {"別名": "DDH-183、イズモ"}}, *SHIPS[30:]]},
        *({"name": f"型{i:02d}"} for i in range(KIND_CHIPS_MAX + 3)),
    ]},
]}]


def key(widget, k) -> None:
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, k, Qt.KeyboardModifier.NoModifier))


def test_words_are_found_whatever_their_width_case_or_kana():
    assert fold("ＤＤＨ－１８４") == "ddh-184" and fold("イズモ") == "いずも"
    items = [PickItem("あさひ", 1), PickItem("しらぬい", 2, keys=["DD-120"]), PickItem("かが（DDH-184）", 3, keys=["かが", "DDH-184"]),
             PickItem("いずも", 4, note="いずも型")]
    assert [i.value for i in narrowed(items, "")] == [1, 2, 3, 4]
    assert [i.value for i in narrowed(items, "ｄｄ")] == [2, 3]
    # Those starting with the word first: 「い」 is in しらぬい, いずも starts with it.
    assert [i.value for i in narrowed(items, "い")] == [4, 2]
    # Every word, in any of the item's words (its note too).
    assert [i.value for i in narrowed(items, "いずも 型")] == [4]
    assert narrowed(items, "zz") == []


def test_the_list_is_typed_into_moved_in_with_the_arrows_and_picked_with_enter():
    picked = []
    anchor = QWidget()
    anchor.resize(120, 24)
    anchor.show()
    items = [PickItem(f"艦{i:02d}", i) for i in range(30)]
    pick = PickList(items, picked.append, anchor, "艦名で絞り込み", current=12)
    pick.open_under(anchor)
    settle()
    assert pick.isVisible() and pick.field.hasFocus() and pick.count.text() == "全 30 件"
    # Under what it opened from, at least 280 wide.
    assert pick.pos() == anchor.mapToGlobal(QPoint(0, anchor.height())) and pick.width() >= 280
    # The chosen one is where Enter is, while nothing is typed.
    assert pick.view.currentItem().text(0) == "艦12" and pick.view.currentItem().font(0).bold()
    pick.type("1")
    assert pick.shown() == ["艦01", "艦10", "艦11", "艦12", "艦13", "艦14", "艦15", "艦16", "艦17", "艦18", "艦19", "艦21"]
    assert pick.count.text() == "12 / 30 件" and pick.view.currentItem().text(0) == "艦01"
    key(pick.field, Qt.Key.Key_Down)
    key(pick.field, Qt.Key.Key_Down)
    assert pick.view.currentItem().text(0) == "艦11"
    key(pick.field, Qt.Key.Key_Return)
    assert picked == [11] and not pick.isVisible()
    # Nothing found: said so, Enter picks nothing; Esc closes.
    again = PickList(items, picked.append, anchor)
    again.open_under(anchor)
    again.type("zz")
    assert again.shown() == [] and again.count.text() == "該当なし（全 30 件）"
    key(again.field, Qt.Key.Key_Return)
    assert picked == [11] and again.isVisible()
    key(again.field, Qt.Key.Key_Escape)
    assert not again.isVisible() and picked == [11]
    anchor.close()


def test_a_drop_down_narrowed_as_typed_picks_as_its_own_list():
    combo = SearchCombo("型を名前で絞り込み")
    for t in ["（指定なし）", "あさぎり型", "むらさめ型", "あきづき型"]:
        combo.addItem(t, t)
    combo.show()
    activated = []
    combo.activated.connect(activated.append)
    combo.showPopup()
    pick = combo.pick_list
    assert pick.isVisible() and pick.field.placeholderText() == "型を名前で絞り込み"
    pick.type("あき")
    assert pick.shown() == ["あきづき型"]
    key(pick.field, Qt.Key.Key_Enter)
    assert activated == [3] and combo.currentText() == "あきづき型" and not pick.isVisible()
    combo.close()


def test_every_individual_is_had_from_the_more_button_and_the_buttons_do_not_move(docked):
    dock = docked(1100)
    assert dock.book.set_taxonomy(TREE)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.kind_levels.press("船舶")
    dock.kind_levels.press("護衛艦")
    # 型 has more than KIND_CHIPS_MAX classes: a drop-down, its list typed into.
    [combo] = dock.kind_levels.findChildren(SearchCombo)
    combo.showPopup()
    combo.pick_list.type("いずも")
    assert combo.pick_list.shown() == ["いずも型"]
    combo.pick_list.choose("いずも型")
    assert dock.kind_input.text() == "船舶 > 護衛艦 > いずも型"
    texts = [b.text() for b in dock.kind_levels.buttons()]
    assert texts[-MEMBER_CHIPS_MAX - 1:] == [*SHIPS[:MEMBER_CHIPS_MAX], "ほか 16 ▾"]
    more = dock.member_more
    assert more.text() == "ほか 16 ▾" and not more.isChecked() and "艦名をすべて（40 件）" in more.toolTip()
    before = {s: at(dock, s) for s in (SHIPS[0], SHIPS[MEMBER_CHIPS_MAX - 1], "ほか 16 ▾")}
    # The list: all 40, other names with them; typed by another name (width and kana aside).
    more.click()
    pick = dock.member_list
    assert pick.isVisible() and len(pick.shown()) == 40 and not more.isChecked()
    assert "かが（DDH-184）" in pick.shown() and "いずも（DDH-183、イズモ）" in pick.shown()
    assert pick.field.placeholderText() == "艦名・別名で絞り込み"
    pick.type("ｄｄｈ－１８４")
    assert pick.shown() == ["かが（DDH-184）"]
    key(pick.field, Qt.Key.Key_Return)
    # As its button would: the name in 「対象物」, the kind its class; 「ほか 16 ▾」 pressed, nothing moved.
    assert dock.object_input.text() == "かが" and dock.kind_input.text() == "船舶 > 護衛艦 > いずも型"
    more = dock.member_more
    assert more.isChecked() and more.text() == "ほか 16 ▾" and "選択中: かが" in more.toolTip()
    assert {s: at(dock, s) for s in before} == before
    # Opened again: the chosen one bold and current; a click on the button leaves it pressed.
    more.click()
    assert more.isChecked() and dock.member_list.view.currentItem().text(0) == "かが（DDH-184）"
    dock.member_list.type("いずも")
    assert dock.member_list.shown() == ["いずも（DDH-183、イズモ）"]
    dock.member_list.choose("いずも（DDH-183、イズモ）")
    assert dock.object_input.text() == "いずも" and dock.member_more.isChecked()
    # One of the buttons chosen: 「ほか 16 ▾」 no longer pressed.
    dock.kind_levels.press(SHIPS[3])
    assert dock.object_input.text() == SHIPS[3] and not dock.member_more.isChecked()
    assert {s: at(dock, s) for s in before} == before


def test_many_classes_are_all_buttons_when_the_person_chose_so_and_the_individuals_stay(docked):
    dock = docked(1100)
    assert dock.book.set_taxonomy(TREE)
    # 「管理 ▸ 設定」: 「リスト」 until chosen.
    assert dock.kind_way_label.text() == "分類の選択肢が多いとき" and dock.kind_list_radio.isChecked() and not obs_prefs.kind_buttons()
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    settle()
    dock.choose_kind(["船舶", "護衛艦", "いずも型"])
    assert len(dock.kind_levels.findChildren(SearchCombo)) == 1
    first = at(dock, "船舶")
    # Chosen while the form is open: the row is buttons at once, the chosen class pressed, the rows above where they were.
    dock.kind_buttons_radio.click()
    assert obs_prefs.kind_buttons() and not dock.kind_list_radio.isChecked()
    assert dock.kind_levels.findChildren(SearchCombo) == []
    classes = ["いずも型", *(f"型{i:02d}" for i in range(KIND_CHIPS_MAX + 3))]
    shown = {b.text(): b for b in dock.kind_levels.buttons()}
    assert [t for t in shown if t in classes] == classes and shown["いずも型"].isChecked()
    assert at(dock, "船舶") == first
    # The individuals as before: 24 buttons and 「ほか 16 ▾」.
    assert list(shown)[-MEMBER_CHIPS_MAX - 1:] == [*SHIPS[:MEMBER_CHIPS_MAX], "ほか 16 ▾"] and dock.member_more is not None
    # One click picks a class, however far down it is, the others staying where they are.
    here = at(dock, "型00")
    dock.kind_levels.press(classes[-1])
    assert dock.kind_input.text() == f"船舶 > 護衛艦 > {classes[-1]}" and at(dock, "型00") == here
    # Back to the list.
    dock.kind_list_radio.click()
    [combo] = dock.kind_levels.findChildren(SearchCombo)
    assert not obs_prefs.kind_buttons() and combo.currentText() == classes[-1]


def test_every_place_a_class_is_chosen_by_its_levels_follows_the_choice(plugin):
    taxa = taxonomy_of(TREE, [])
    levels = KindLevels()
    levels.render(taxa, "船舶 > 護衛艦")
    [combo] = levels.findChildren(SearchCombo)
    # The same rows are kept (an open drop-down stays) until the choice changes.
    levels.render(taxa, "船舶 > 護衛艦", keep=True)
    assert levels.findChildren(SearchCombo) == [combo]
    obs_prefs.set_kind_buttons(True)
    levels.render(taxa, "船舶 > 護衛艦", keep=True)
    assert levels.findChildren(SearchCombo) == [] and len(levels.buttons()) == 2 + KIND_CHIPS_MAX + 4
    levels.deleteLater()


def test_a_dialog_with_many_class_buttons_scrolls_them_and_keeps_its_own_buttons_on_the_screen(plugin):
    obs_prefs.set_kind_buttons(True)
    taxa = taxonomy_of([{"name": "船舶", "children": [{"name": f"なになに型{i:03d}"} for i in range(150)]}], [])
    dialog = ClassPickDialog("分類の選択", "分類を選択", taxa, "設定")
    dialog.show()
    settle()
    few = dialog.levels.height()
    dialog.choose(["船舶"])
    settle()
    [scroll] = dialog.findChildren(LevelsScroll)
    bar = scroll.verticalScrollBar()
    assert dialog.levels.height() > 1000 > few and bar.maximum() > 0
    assert dialog.height() < dialog.screen().availableGeometry().height()
    # The rows end above 「設定」, and one far down is picked without the rows going back to the top.
    assert scroll.geometry().bottom() < dialog.buttons.geometry().top()
    bar.setValue(bar.maximum())
    down = bar.value()
    dialog.levels.press("なになに型149")
    settle()
    assert dialog.kind == "船舶 > なになに型149" and bar.value() == down and dialog.go.isEnabled()
    dialog.close()
