"""「一覧の中に理由を出す」 (tsudo 2026-12-28): why a list is empty, in the list itself (ui/empty_note.py)."""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QPoint, Qt  # noqa: E402
from qgis.PyQt.QtWidgets import QScrollArea, QTableWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget  # noqa: E402

from mikage.ui.empty_note import MARGIN, EmptyNote, quoted, why_empty  # noqa: E402


@pytest.fixture
def holder():
    w = QWidget()
    QVBoxLayout(w).setContentsMargins(0, 0, 0, 0)
    yield w
    w.close()
    w.deleteLater()


def settle():
    for _ in range(5):
        APP.processEvents()


def test_the_reason_goes_by_itself_once_there_is_a_row(holder):
    tree = QTreeWidget()
    holder.layout().addWidget(tree)
    note = EmptyNote(tree)
    holder.show()
    settle()
    assert note.shown_text() == ""
    note.say("組織を取得中…")
    assert note.shown_text() == "組織を取得中…"
    tree.addTopLevelItem(QTreeWidgetItem(["海軍"]))
    assert note.shown_text() == ""
    tree.clear()
    assert note.shown_text() == "組織を取得中…"
    note.say("")
    assert note.shown_text() == ""
    # Said over a list with rows: not shown while it is emptied to be filled again.
    tree.addTopLevelItem(QTreeWidgetItem(["海軍"]))
    note.say("組織の登録なし")
    tree.clear()
    assert note.shown_text() == ""


def test_a_long_reason_is_read_whole_in_a_narrow_short_list(holder):
    """The words wrap to the list's width, the list grows for them (a dock scrolls), and is as before once it has rows."""
    table = QTableWidget(0, 6)
    table.setMinimumHeight(40)
    holder.layout().addWidget(table)
    note = EmptyNote(table)
    holder.show()
    holder.resize(180, 60)
    note.say("地図を拡大すると建物を表示（幅 5 km まで。現在は 113 km）。名前か ID で検索する場合は「地図の範囲」を外す")
    settle()
    port = table.viewport().geometry()
    assert table.width() <= 220 and port.contains(note.geometry())
    assert note.height() >= note.heightForWidth(note.width()) > 2 * note.fontMetrics().lineSpacing()
    # Scrolled sideways (its columns wider than it), the words stay in sight.
    table.horizontalScrollBar().setValue(table.horizontalScrollBar().maximum())
    settle()
    assert table.horizontalScrollBar().value() > 0 and note.x() == port.x() + MARGIN
    # A click goes to the list under the words.
    assert table.childAt(note.geometry().center()) is table.viewport()
    # Wider: fewer lines, the list lower again; with a row, its own least height.
    high = table.minimumHeight()
    holder.resize(700, 300)
    settle()
    assert 40 <= table.minimumHeight() < high
    table.setRowCount(1)
    settle()
    assert table.minimumHeight() == 40 and note.isHidden()


def test_the_words_keep_to_what_is_in_sight_of_a_list_wider_than_its_dock(holder):
    """「建物」 at 300 px: its list is wider than the dock, which scrolls sideways; the reason was cut at the dock's edge."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    inner = QWidget()
    QVBoxLayout(inner)
    inner.setMinimumWidth(600)
    table = QTableWidget(0, 6)
    note = EmptyNote(table)
    inner.layout().addWidget(table)
    area.setWidget(inner)
    holder.layout().addWidget(area)
    holder.resize(300, 300)
    holder.show()
    note.say("地図を拡大すると建物を表示（幅 5 km まで。現在は 113 km）。名前か ID で検索する場合は「地図の範囲」を外す")
    settle()

    def in_sight():
        left = note.mapTo(area.viewport(), QPoint(0, 0)).x()
        return 0 <= left and left + note.width() <= area.viewport().width() and note.width() > 150

    assert table.width() > 500 and in_sight()
    area.horizontalScrollBar().setValue(120)
    assert in_sight()
    holder.resize(420, 300)
    settle()
    assert in_sight() and note.width() > 300


def test_a_servers_message_is_never_html_and_does_not_fill_the_dock(holder):
    table = QTableWidget(0, 1)
    holder.layout().addWidget(table)
    note = EmptyNote(table)
    holder.show()
    note.say("<img src='//host/x'>" + "長い答え" * 400)
    settle()
    assert note.textFormat() == Qt.TextFormat.PlainText
    assert table.minimumHeight() < 20 * note.fontMetrics().lineSpacing()
    assert note.pos() != QPoint(0, 0)


def test_the_words_the_first_reason_that_holds():
    assert why_empty("建物", missing="建物台帳は使用不可", read=False, loading=True) == "建物台帳は使用不可"
    assert why_empty("組織", read=False, loading=True, failure="前の失敗") == "組織を取得中…"
    assert why_empty("組織", read=False) == "組織は未取得（「最新を取得」で表示）"
    assert why_empty("組織", read=False, failure="応答なし［E102］") == "組織の取得に失敗: 応答なし［E102］（「最新を取得」で再取得）"
    offline = why_empty("組織", read=False, failure="オフライン中で控えなし［E107］")
    assert offline == "組織の取得に失敗: オフライン中で控えなし［E107］（接続の回復後に「最新を取得」）"
    # Rows there are, none of them wanted: what narrows them, also when the last reading failed (the rows are the ones before).
    assert why_empty("組織", total=5, failure="x", narrowed=(quoted(" 2sg  a "), "", "国 JP")) == "該当する組織なし（全 5 件）。絞り込み中: 「2sg a」・国 JP"
    assert why_empty("組織", total=5) == "該当する組織なし（全 5 件）"
    assert why_empty("組織") == "組織の登録なし" and why_empty("組織", none="まだない") == "まだない" and quoted("  ") == ""
