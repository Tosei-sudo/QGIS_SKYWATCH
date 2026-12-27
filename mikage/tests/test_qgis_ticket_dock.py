"""
「不具合・要望の連絡」 in QGIS (ui/ticket_dock, features/tickets.py): who has it, a report sent with what goes with it, 「報告…」 on the
errors shown, 自分の報告 and its answers, 通知 ▸ チケット and the looks at チケット管理 with the dock closed.
"""
import base64
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import Qgis, QgsMessageLog, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QMimeData, QUrl  # noqa: E402
from qgis.PyQt.QtGui import QImage  # noqa: E402
from qgis.PyQt.QtWidgets import QPushButton  # noqa: E402

from mikage.core import classification, errors  # noqa: E402
from mikage.core.feedback import ErrorReport  # noqa: E402
from mikage.core.tickets.tables import TABLES  # noqa: E402
from mikage.core.training.sample import FEEDBACK_PROJECT  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.tickets import Tickets  # noqa: E402
from mikage.qgis_io import browser_io, settings, tickets_io  # noqa: E402
from mikage.tests.fake_tickets import ID_OF, FakeDesk  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui import error_help  # noqa: E402
from mikage.ui.docks import plain_tip  # noqa: E402
from mikage.ui.ticket_dock.dock import NAME, TITLE  # noqa: E402

URL = "https://gis.example.co.jp/arcgis/rest/services/Tickets/FeatureServer"
SETTINGS = {"tickets": {**{key: f"{URL}/{i}" for i, key in enumerate(TABLES)}, "feedbackProject": FEEDBACK_PROJECT}}


@pytest.fixture
def desk(monkeypatch):
    QgsSettings().remove("mikage")
    monkeypatch.setenv("USERNAME", "tanaka")
    d = FakeDesk("tanaka")
    monkeypatch.setattr(tickets_io, "desk_of", lambda context: d)
    yield d
    settings.set_config_source("")
    QgsSettings().remove("mikage")


@pytest.fixture
def start(desk, tmp_path):
    started = []

    def run(config=SETTINGS):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        settings.set_config_source(str(path))
        p = small_plugin(FakeIface(), Images, Tickets)
        p.initGui()
        started.append(p)
        return p

    yield run
    for p in started:
        if p.context is not None:
            p.unload()


@pytest.fixture
def dock(start, desk):
    p = start()
    d = p.docks[NAME]
    d.show()
    assert wait_for(lambda: d.home and not d._reading)
    return d


def buttons(widget, text):
    APP.processEvents()  # (one put in a layout is shown in Qt's next turn)
    return [b for b in widget.findChildren(QPushButton) if b.text() == text and not b.isHidden()]


def test_everyone_has_it_once_the_settings_name_the_project(start, desk):
    p = start({"tickets": {k: v for k, v in SETTINGS["tickets"].items() if k != "feedbackProject"}})
    entry = p.entry_action(TITLE)
    assert not entry.isVisible() and not p.allows(TITLE) and not error_help.can_report()
    # チケット管理 without the project: 通知's tab is there.
    notices = p.docks["SatObsNotices"]
    assert notices.tabs.isTabVisible(notices.tickets_tab)
    p.unload()

    q = start()
    assert q.entry_action(TITLE).isVisible() and error_help.can_report()
    for roles in ([], ["AI_TRAINING"], ["REQUESTER"], ["ADMIN"]):
        q.role_keeper.choose(roles)
        assert q.allows(TITLE) and q.entry_action(TITLE).isVisible(), roles
    q.unload()
    assert not error_help.can_report()

    r = start({})
    assert not r.allows(TITLE) and not r.docks["SatObsNotices"].tabs.isTabVisible(r.docks["SatObsNotices"].tickets_tab)
    assert not desk.calls


def test_a_report_is_sent_with_what_goes_with_it(dock, desk, monkeypatch):
    form = dock.form
    assert [b.text() for b in form.kinds.buttons.values()] == ["不具合", "要望", "質問", "作業"]
    assert not form.send() and form.status.text() == "題名を入力"
    form.title.setText("一覧の並べ替えが戻る")
    form.kinds.buttons[ID_OF["要望"]].click()
    form.impact.buttons["HARD"].click()
    form.body.setPlainText("更新を押すたびに")
    # A picture pasted, and one of the screen (taken as it is ticked).
    pasted = QMimeData()
    pasted.setImageData(QImage(20, 10, QImage.Format.Format_RGB32))
    form.body.insertFromMimeData(pasted)
    form.picture_row.box.setChecked(True)
    assert form.picture is not None and form.picture_row.look.isEnabled()
    desk.fail["save"] = ValueError("サーバーが混雑中")
    form.send_button.click()
    assert form.busy and not form.send_button.isEnabled()
    assert wait_for(lambda: not form.busy)
    # Kept for another try, which is the same ticket.
    assert "送信に失敗: サーバーが混雑中" in form.status.text() and form.title.text() == "一覧の並べ替えが戻る"
    form.send_button.click()
    assert wait_for(lambda: len(dock.rows) == 1)
    first, second = desk.asked("save")
    assert first["newId"] == second["newId"] and len(desk.tickets) == 1
    assert second["project"] == FEEDBACK_PROJECT and "context" in second["set"]
    given = second["set"]
    assert given["title"] == "一覧の並べ替えが戻る" and given["body"] == "更新を押すたびに" and given["kind"] == ID_OF["要望"] and given["impact"] == "HARD"
    assert given["context"]["qgis"] == Qgis.version() and given["foundVersion"] == given["context"]["version"]
    assert "errorCode" not in given and "errorKey" not in given
    names = [f["name"] for f in desk.files.values()]
    assert names[0].startswith("画面_") and names[1] == "貼り付けた画像_1.png"
    assert base64.b64decode(desk.files[2]["data"]).startswith(b"\x89PNG")
    # The form is empty again, the report in the list.
    assert "TKT-000001 を送信" in form.status.text() and form.blank() and not form.picture_row.box.isChecked()
    assert [dock.table.item(0, c).text() for c in range(3)] == ["TKT-000001", "一覧の並べ替えが戻る", "新規"]


def test_what_is_unticked_is_not_sent_and_a_large_file_is_refused(dock, desk, tmp_path):
    form = dock.form
    form.title.setText("題名")
    form.versions_row.box.setChecked(False)
    form.files.set_most(1000)
    big, small = tmp_path / "big.log", tmp_path / "small.log"
    big.write_bytes(b"x" * 2000)
    small.write_bytes(b"x" * 10)
    dropped = QMimeData()
    dropped.setUrls([QUrl.fromLocalFile(str(big)), QUrl.fromLocalFile(str(small))])
    form.body.insertFromMimeData(dropped)
    assert "big.log は 2 KB。1 つ 1 KB まで" in form.status.text() and [f.name for f in form.files.items] == ["small.log"]
    desk.fail["attach"] = ValueError("容量不足")
    form.send()
    assert wait_for(lambda: len(dock.rows) == 1)
    given = desk.asked("save")[0]["set"]
    assert not {"version", "qgis", "os"} & set(given["context"]) and "foundVersion" not in given
    # The ticket is there; its file is sent again alone.
    assert "添付 1 件の送信に失敗: 容量不足" in form.status.text() and not dock.resend_button.isHidden()
    dock.resend_button.click()
    assert wait_for(lambda: len(desk.files) == 1)
    assert wait_for(lambda: dock.resend_button.isHidden()) and "失敗" not in form.status.text() and len(desk.asked("save")) == 1


LEVELS = {"levels": [{"name": "公開", "code": "1"}, {"name": "秘密", "mark": "【秘】", "code": "2"}, {"name": "極秘", "mark": "【極秘】", "code": "3"}],
          "categories": [{"name": "営業情報", "mark": "営業", "code": "B"}, {"name": "技術情報", "code": "T"}], "default": "秘密"}


@pytest.fixture
def leveled(start, desk):
    p = start({**SETTINGS, "classification": LEVELS})
    d = p.docks[NAME]
    yield d
    classification.hold("画像", ())


def shown(d):
    d.show()
    assert wait_for(lambda: d.home and not d._reading)
    return d.form


def test_a_report_has_a_level_and_its_picture_raises_it(leveled, desk):
    form = shown(leveled)
    assert not form.level.select.isHidden() and not form.level.checks.isHidden()
    assert [form.level.select.itemText(i) for i in range(form.level.select.count())] == ["秘密", "極秘"]
    # Left as it is: the table's, not sent.
    form.title.setText("一覧の並べ替えが戻る")
    assert "level" not in form.draft().set
    form.level.boxes["T"].click()
    assert form.draft().set["level"] == "2//T"
    # A picture of the screen while an image of 極秘 is open: raised, not to be lowered, and what was chosen stays.
    classification.hold("画像", ["極秘//営業情報"])
    form.picture_row.box.setChecked(True)
    assert form.picture.name.startswith("【極秘・営業】画面_") and form.picture.level == "3//B"
    assert [form.level.select.itemText(i) for i in range(form.level.select.count())] == ["極秘"] and not form.level.boxes["B"].isEnabled()
    assert form.draft().set["level"] == "3//B,T"
    form.picture_row.box.setChecked(False)
    assert form.draft().set["level"] == "2//T"
    form.picture_row.box.setChecked(True)
    form.send_button.click()
    assert wait_for(lambda: len(leveled.rows) == 1)
    assert desk.asked("save")[0]["set"]["level"] == "3//B,T" and desk.asked("attach")[0]["level"] == "3//B"
    # The form is the table's again; the list marks what is above it, and the screen is as high as what it shows.
    assert form.level.select.currentText() == "秘密" and form.level.value() == "2"
    assert leveled.table.item(0, 1).text() == "【極秘・営業・技術情報】一覧の並べ替えが戻る"
    classification.hold("画像", ())
    assert classification.screen().name == "極秘・営業情報・技術情報"
    leveled.open_ticket(leveled.rows[0]["id"])
    assert wait_for(lambda: leveled.view.whole is not None)
    assert not leveled.view.level.isHidden() and leveled.view.level.text() == "極秘・営業情報・技術情報"
    leveled.hide()
    assert classification.screen().name == "秘密"


def test_what_is_above_the_projects_level_does_not_go_with_a_report(leveled, desk, tmp_path):
    desk.max_level = "2"
    form = shown(leveled)
    assert [form.level.select.itemText(i) for i in range(form.level.select.count())] == ["秘密"]
    classification.hold("画像", ["極秘"])
    form.picture_row.box.setChecked(True)
    assert form.picture is None and not form.picture_row.box.isChecked()
    assert "は「極秘」のため添付不可。「MIKAGE の改善」で扱える機密区分は「秘密」まで" in form.status.text()
    secret, plain = tmp_path / "【極秘】一覧.csv", tmp_path / "【秘】一覧.csv"
    for path in (secret, plain):
        path.write_text("a")
    form.say("")
    form.files.add_paths([str(secret), str(plain)])
    assert [f.name for f in form.files.items] == ["【秘】一覧.csv"] and "【極秘】一覧.csv」は「極秘」のため添付不可" in form.status.text()


def test_an_errors_picture_taken_before_the_project_was_known_is_dropped(leveled, desk):
    desk.max_level = "2"
    classification.hold("画像", ["極秘"])
    picture = ("【極秘】画面.png", "image/png", b"x", "3")
    leveled.report_error(ErrorReport("E101", "一覧の取得に失敗", "観測記録"), picture)
    form = leveled.form
    assert form.picture is not None
    form = shown(leveled)
    assert form.picture is None and "添付不可" in form.status.text() and "level" not in form.draft().set


def test_without_classification_no_level_is_asked(dock, desk):
    assert dock.form.level.select.isHidden() and dock.form.level.checks.isHidden()
    dock.form.title.setText("題名")
    assert "level" not in dock.form.draft().set


def test_an_error_shown_is_reported_and_one_known_is_joined(start, desk):
    p = start()
    bar, dock = p.iface.messageBar(), p.docks[NAME]
    bar.pushMessage("観測記録", errors.tagged("記録の保存に失敗: サーバーが保存を受け付けない", "E305"), Qgis.MessageLevel.Critical, 0)
    item = bar.currentItem()
    assert len(buttons(item, "対処法")) == 1 and len(buttons(item, "報告…")) == 1
    buttons(item, "報告…")[0].click()
    assert wait_for(lambda: not dock.isHidden() and dock.home and dock.form.kinds.value())
    form = dock.form
    assert form.title.text() == "観測記録: 記録の保存に失敗: サーバーが保存を受け付けない" and "［E305］" in form.error_label.text()
    assert form.kinds.value() == ID_OF["不具合"] and form.picture_row.on() and form.picture is not None
    assert wait_for(lambda: desk.asked("similar")) and form.alike.isHidden()
    form.send()
    assert wait_for(lambda: len(dock.rows) == 1)
    sent = desk.asked("save")[0]["set"]
    key = sent["errorKey"]
    assert sent["errorCode"] == "E305" and len(key) == 16 and sent["context"]["error"].endswith("［E305］")

    # The same error, reported by another: 「自分も同じ」 instead of a second ticket (their name and title as plain text).
    desk.tickets.clear()
    known = desk.add("保存が <b>断られる</b>", "suzuki", "対応中", errorKey=key, errorCode="E305")
    dock.report_error(ErrorReport("E305", "観測記録", "記録の保存に失敗: サーバーが保存を受け付けない"))
    assert wait_for(lambda: not form.alike.isHidden())
    assert buttons(form.alike, "開く")
    assert all(b.height() >= b.sizeHint().height() for b in buttons(form.alike, "開く"))  # (not squeezed)
    buttons(form.alike, "自分も同じ")[0].click()
    assert wait_for(lambda: desk.sames)
    assert wait_for(lambda: "に「自分も同じ」を追加（計 2 人）" in form.status.text())
    assert [r["id"] for r in dock.rows] == [known["id"]] and form.blank() and len(desk.asked("save")) == 1


def test_a_python_error_of_the_plugin_is_reported_with_its_traceback(start, desk):
    p = start()
    bar, dock = p.iface.messageBar(), p.docks[NAME]
    trace = ('Traceback (most recent call last):\n  File "{f}", line 3, in _render\n    x()\nKeyError: 3\n\n\nPython version: 3.12')

    def shown(path):
        # As qgis.utils.showException: the log, then the message.
        QgsMessageLog.logMessage(trace.format(f=path), "Python error", Qgis.MessageLevel.Warning)
        item = bar.createMessage("Python error", "Python エラーが発生")
        item.setProperty("Error", path)
        bar.pushWidget(item, Qgis.MessageLevel.Warning)
        return bar.currentItem()

    assert not buttons(shown("/other/plugin/a.py"), "報告…")
    item = shown(error_help.__file__)
    assert len(buttons(item, "報告…")) == 1 and not buttons(item, "対処法")
    buttons(item, "報告…")[0].click()
    assert wait_for(lambda: dock.form.error is not None)
    assert dock.form.title.text() == "KeyError: 3" and dock.form.context()["detail"].startswith("Traceback")


def test_the_help_at_a_code_reports_it(start, desk):
    p = start()
    help_ = p.open_help("E101")
    assert not help_.report_button.isHidden()
    # (Its line was clicked in a dock: that line's words.)
    error_help.open_code("E101", ErrorReport("E101", "撮像依頼", "依頼の取得に失敗"))
    help_.report_button.click()
    assert wait_for(lambda: p.docks[NAME].form.error is not None)
    assert p.docks[NAME].form.title.text() == "撮像依頼: 依頼の取得に失敗"
    help_.find("雲量")
    assert help_.report_button.isHidden()
    help_.close()


def test_a_report_opened_is_read_and_answered(start, desk):
    mine = desk.add("一覧が空になる", "tanaka", "対応中", unread=True, body="<img src=x> 毎朝", assignee="suzuki",
                    changes=[{"id": "2", "action": "UPDATE", "actor": "suzuki", "at": desk.now + 1, "note": "",
                              "changes": [{"field": "state", "label": "状態", "from": "新規", "to": "対応中"}]}])
    png = tickets_io.image_bytes(QImage(4, 4, QImage.Format.Format_RGB32))
    file = desk.attach({"ticket": mine["id"], "name": "手順.png", "bytes": png})["file"]
    desk.comment_by(mine["id"], "suzuki", "手順を付けました", [file["id"]])
    p = start()
    dock, view = p.docks[NAME], p.docks[NAME].view
    dock.show()
    assert wait_for(lambda: len(dock.rows) == 1)
    assert dock.table.item(0, 1).font().bold() and "未読 1 件" in dock.status.text()
    dock.table.cellClicked.emit(0, 0)
    assert dock.front.isHidden() and wait_for(lambda: view.whole is not None)
    assert view.body.text() == "<img src=x> 毎朝" and "報告 田中" in view.facts.text() and "担当 鈴木" in view.facts.text()
    said = [w.text() for w in view.findChildren(type(view.title)) if not w.isHidden()]
    assert "手順を付けました" in said and any(t.endswith("鈴木 状態 新規 → 対応中") for t in said)
    assert desk.asked("read") and not dock.table.item(0, 1).font().bold()
    # Its file looked at.
    shown = []
    from mikage.ui.ticket_dock import dock as module

    original, module.show_file = module.show_file, lambda *a: shown.append(a[1:])
    try:
        next(b for b in view.findChildren(module.TicketView.__mro__[1]) if getattr(b, "text", lambda: "")() == "手順.png").click()
        assert wait_for(lambda: shown) and shown[0] == ("手順.png", "image/png", png, "")
    finally:
        module.show_file = original
    # An answer with a file: the file goes once although the answer failed at first.
    assert not view.send() and view.status.text() == "返信の文を入力"
    view.answer.setPlainText("直りました")
    pasted = QMimeData()
    pasted.setImageData(QImage(20, 10, QImage.Format.Format_RGB32))
    view.answer.insertFromMimeData(pasted)
    desk.fail["comment"] = ValueError("サーバーが混雑中")
    view.answer_button.click()
    assert wait_for(lambda: "返信に失敗" in view.status.text())
    view.answer_button.click()
    assert wait_for(lambda: any(c["body"] == "直りました" for c in view.whole["comments"]))
    first, second = desk.asked("comment")
    assert first["newId"] == second["newId"] and first["newId"].startswith("TC-") and second["files"] == [2] and len(desk.files) == 2
    assert view.answer.toPlainText() == "" and not view.files.items
    view.back_button.click()
    assert view.isHidden() and not dock.front.isHidden()


def test_the_browser_is_opened_at_the_ticket(start, desk, monkeypatch):
    p = start()
    asked = []

    class Page:
        def open_page(self, view=""):
            asked.append(view)
            return True

    p.ports.analysis_web = lambda: Page()
    row = desk.add("一覧", "tanaka")
    dock = p.docks[NAME]
    dock.show()
    dock.open_ticket(row["id"])
    assert wait_for(lambda: dock.view.whole is not None)
    dock.view.browser_button.click()
    assert asked == ["tickets/TKT-000001"]
    assert browser_io is not None


def test_the_notices_are_told_with_the_dock_closed_and_read_everywhere(start, desk):
    p = start()
    notices, bar = p.docks["SatObsNotices"], p.iface.messageBar()
    feed = notices.tickets
    row = desk.add("保存が <b>断られる</b>", "tanaka")
    desk.told(row, text="桁数を広げる手順を付けました")
    timer = p.feature(Tickets)
    timer._timer.start(1)
    assert wait_for(lambda: feed.rows)
    assert desk.asked("tick") == [{}] and timer._timer.interval() == 900_000
    assert p.notices_action.text() == "通知（1）" and notices.tabs.tabText(notices.tickets_tab) == "チケット（1）"
    message = next(i for i in bar.items() if i.title() == "チケット")
    assert message.text() == plain_tip("TKT-000001 保存が <b>断られる</b>: 返信 鈴木 桁数を広げる手順を付けました")
    # Told once; `tick` every second look.
    bar.clearWidgets()
    for _ in range(2):
        timer._look()
        assert wait_for(lambda: not feed._polling)
    assert len(desk.asked("tick")) == 2 and len(desk.asked("notices")) == 3 and not [i for i in bar.items() if i.title() == "チケット"]
    # A double click opens it in the dock, which reads it.
    feed.table.cellDoubleClicked.emit(0, 0)
    dock = p.docks[NAME]
    assert not dock.isHidden() and wait_for(lambda: dock.view.whole is not None)
    assert p.notices_action.text() == "通知" and feed.unread == 0
    # Several of two tickets: one message, 「開く」 the list; 「すべて既読」 told to the desk.
    desk.told(row, "STATE", text="対応中")
    desk.told(desk.add("別の件", "tanaka"), "DUE")
    feed.look()
    assert wait_for(lambda: feed.unread == 3 or feed.unread == 2)
    message = next(i for i in bar.items() if i.title() == "チケット")
    assert message.text() == "知らせ 2 件"
    buttons(message, "開く")[0].click()
    assert not notices.isHidden() and notices.tabs.currentIndex() == notices.tickets_tab
    feed.read_button.click()
    assert wait_for(lambda: desk.asked("notices_read")) and feed.unread == 0 and p.notices_action.text() == "通知"


def test_nothing_is_offered_nor_asked_while_practising(start, desk, monkeypatch):
    p = start()
    assert p.allows(TITLE)
    monkeypatch.setattr(tickets_io.training_io, "active", lambda: object())
    p.feature(Tickets)._settings_read()
    assert not p.allows(TITLE) and not error_help.can_report()
    p.feature(Tickets)._timer = None
    p.docks["SatObsNotices"].tickets.look(tick=True)
    assert not desk.calls
