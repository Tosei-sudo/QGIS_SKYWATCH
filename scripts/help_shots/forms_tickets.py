"""
The help's pictures of チケット's and ナレッジ's docks and windows in QGIS (tkt-dock-*, kn-form, kn-example, kn-review, kn-results,
kn-rules, kn-dock-notices), as forms.py (how to run it, SHOTS_OUT: there):

    xvfb-run -a -s "-screen 0 1920x1200x24 -dpi 96" env QT_QPA_PLATFORM=xcb LANG=C.UTF-8 \\
        /usr/bin/python3.12 -m pytest scripts/help_shots/forms_tickets.py -k dock_new

The tables are the practice's on the Esri stand-in, written by other people's desks at times before now.
"""
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "web" / "seeds")]

from common import DAY, HOUR, JST, MINUTE, NOW, ago, people_service  # noqa: E402 (web/seeds: the people, the days before now)
import forms  # noqa: E402
from forms import (  # noqa: E402,F401 (fixtures of the tests, on here too)
    APP, QTest, fixture_of, names_of_the_observation_dock, no_class_question, no_thing_question, own_offline_file, picture, save, text_assist_on,
)

from osgeo import gdal, osr  # noqa: E402
from qgis.core import QgsProject, QgsRasterLayer  # noqa: E402
from qgis.PyQt.QtCore import QBuffer, QByteArray, QIODevice, QPointF, Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter, QPolygonF  # noqa: E402

import numpy as np  # noqa: E402

from mikage.core.analysis_server import PlainRowFiles, _ask_directly  # noqa: E402
from mikage.core.config import parse_config  # noqa: E402
from mikage.core.dash_inputs.plain import PlainInputEnv  # noqa: E402
from mikage.core.feedback import ErrorReport  # noqa: E402
from mikage.core.knowledge.api import KnowledgeDesk, citation  # noqa: E402
from mikage.core.obs.reviews import REVIEWING, Review  # noqa: E402
from mikage.core.obs.taxonomy import default_class_id  # noqa: E402
from mikage.core.tickets.api import TicketDesk  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.knowledge import Knowledge  # noqa: E402
from mikage.features.tickets import Tickets  # noqa: E402
from mikage.qgis_io import knowledge_io, settings, tickets_io  # noqa: E402
from mikage.tests import test_qgis_knowledge as knowledge_tests  # noqa: E402
from mikage.tests import test_qgis_ticket_dock_server as ticket_tests  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_knowledge import CARGO, CONTAINER, SUPPORT, choose, open_new  # noqa: E402
from mikage.ui.exercise_screens import MyResults  # noqa: E402
from mikage.ui.knowledge_rules import RulesButton  # noqa: E402
from mikage.ui.obs_review_dialog import ReviewDialog  # noqa: E402
from mikage.ui.ticket_dock.dock import NAME  # noqa: E402

APP.setFont(QFont("Noto Sans CJK JP", 9))  # (one font for the words and the numbers)

out = forms.out
world = fixture_of(knowledge_tests, "world")
knowledge = fixture_of(knowledge_tests, "start")
config = fixture_of(ticket_tests, "config")
tickets = fixture_of(ticket_tests, "start")

SAMPLE = sample.services


@pytest.fixture(autouse=True)
def people(monkeypatch):
    """利用者 on the stand-in too: the names of those who write."""
    def services(*args, **more):
        given = SAMPLE(*args, **more)
        given["services"] += people_service()["services"]
        return given

    monkeypatch.setattr(sample, "services", services)
    monkeypatch.setenv("USERNAME", "suzuki")  # (who wrote the practice's own)


def with_people(config: dict, url: str) -> dict:
    config["users"] = url.split("/services/")[0] + "/services/People/FeatureServer/0"
    return config


def others(config: dict, kind, work) -> dict:
    """`work(desk)` away from the screen; desk(user, when, manager): a person's desk at a time (each thing done a second later)."""
    parsed, env = parse_config(config)[0], PlainInputEnv(lambda: {"config": config}, _ask_directly, None, row_files=PlainRowFiles())

    def desk(user: str, when: int, manager: bool = False):
        clock = [when]

        def now() -> int:
            clock[0] += 1000
            return clock[0]

        return kind(env.client(), parsed, user, manager, PlainRowFiles(), {}, now)

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(work, desk)
        assert wait_for(future.done)
        return future.result()


def on_desk(parts, scale: float = 2.0, gap: int = 24) -> QImage:
    """Pictures beside each other, as windows on a desk."""
    gap = round(gap * scale)
    img = QImage(sum(p.width() for p in parts) + gap * (len(parts) + 1), max(p.height() for p in parts) + gap * 2, QImage.Format.Format_RGB32)
    img.fill(QColor("#cbd5e1"))
    p, x = QPainter(img), gap
    for i in parts:
        p.drawImage(x, gap, i)
        x += i.width() + gap
    p.end()
    return img


# ---- 不具合・要望の連絡

ERROR = ErrorReport("E305", "観測記録", "記録の保存に失敗: サーバーが保存を拒否")
DAWN = ago(1, "11:55")


def reported(desk) -> dict:
    """Three reports of 田中 with their answers, and another's of the error."""
    home = desk("suzuki", DAWN, True).home()
    project = home["feedbackProject"]
    of = {(o["type"], o["name"]): o["id"] for o in home["options"] if o["project"] == project}

    def report(user, when, title, kind, body="", impact="MINOR", **more):
        return desk(user, when).save({"project": project, "set": {"title": title, "kind": of[("KIND", kind)], "body": body, "impact": impact, **more}})["ticket"]["id"]

    def move(ticket, when, state, **more):
        desk("suzuki", when, True).save({"id": ticket, "set": {"state": of[("STATE", state)], **more}})

    asked = {"on": "STATE", "state": of[("STATE", "確認待ち")], "if": [{"field": "reporter", "op": "is", "value": "sato"}], "then": [{"do": "notify", "users": ["tanaka"], "teams": []}]}
    desk("suzuki", DAWN - 3 * DAY, True).setting_save({"project": project, "type": "RULE", "set": {"name": "確認の依頼", "body": asked}})
    desk("suzuki", DAWN - 3 * DAY, True).project_save({"id": project, "set": {"managers": ["suzuki", "tanaka"]}})
    same = report("sato", DAWN - DAY, "観測記録の保存をサーバーが拒否", "不具合", impact="STOP", errorCode=ERROR.code, errorKey=ERROR.key)
    move(same, DAWN - DAY + HOUR, "対応中", assignee="suzuki")
    legend = report("sato", DAWN - 20 * HOUR, "凡例の文字が途中で切れる", "不具合")
    move(legend, DAWN - 3 * HOUR, "確認待ち")
    report("tanaka", DAWN, "撮像依頼の一覧にチームの列がほしい", "要望")
    night = report("tanaka", DAWN + MINUTE, "地図に昼と夜の境目を重ねたい", "要望")
    move(night, DAWN + 2 * MINUTE, "完了")
    order = report("tanaka", DAWN + 5 * MINUTE, "一覧の並べ替えが、更新を押すたびに元に戻る", "不具合",
                   "観測記録の一覧を撮像日時で並べ替えたあと「更新」を押すと、並びが元に戻る。毎回並べ替え直している。", "HARD")
    shot = datetime.fromtimestamp(DAWN / 1000, JST)
    desk("tanaka", DAWN + 5 * MINUTE).attach({"ticket": order, "name": f"画面_{shot:%Y%m%d_%H%M%S}.png", "bytes": knowledge_tests.PNG})
    move(order, DAWN + 20 * MINUTE, "対応中", assignee="suzuki", fixedVersion="0.5.0")
    desk("suzuki", DAWN + 50 * MINUTE, True).comment({"ticket": order, "body": "修正しました。0.5.0 で確認してください。"})
    desk("tanaka", DAWN + 55 * MINUTE).comment({"ticket": order, "body": "ありがとうございます。確認します。"})
    move(order, DAWN + 60 * MINUTE, "確認待ち")
    return {"order": order, "same": same}


@pytest.fixture
def report_dock(config, tickets, monkeypatch):
    """(the plugin of 田中 with three reports, its dock, the tickets' ids)."""
    monkeypatch.setattr(tickets_io, "operations", lambda: ["10:35:58 観測記録 画像を開く", "10:36:09 観測記録 保存の失敗 E305"])
    with_people(config, config["tickets"]["url"])["notices"] = config["tickets"]["url"].replace("/Tickets/", "/Notices/")
    ids = others(config, TicketDesk, reported)
    p = tickets(config)
    dock = p.docks[NAME]
    dock.setFloating(True)
    dock.resize(480, 590)
    dock.show()
    assert wait_for(lambda: len(dock.rows) == 3 and not dock._reading), dock.status.text()
    return p, dock, ids


def test_tkt_dock_new(report_dock, out):
    _p, dock, _ids = report_dock
    form = dock.form
    form.title.setText("撮像予定の表に、衛星ごとの色分けがほしい")
    next(b for b in form.kinds.buttons.values() if b.text() == "要望").click()
    form.body.setPlainText("予定が多い日に、どの衛星か見分けにくい。\n衛星ごとに行の色が分かれると、確認が早くなる。")
    form.impact.set_value("MINOR")
    QTest.qWait(300)
    save(picture(dock), out, "tkt-dock-new", 480)


def test_tkt_dock_error(report_dock, out):
    p, dock, _ids = report_dock
    p.feature(Tickets).report_error(ERROR)
    assert wait_for(lambda: not dock.form.alike.isHidden())
    dock.form.body.setPlainText("2 点で入力して「保存」を押すと、毎回同じ画像で失敗する。")
    dock.form.impact.set_value("STOP")
    dock.resize(480, 730)
    QTest.qWait(300)
    save(picture(dock), out, "tkt-dock-error", 480)


def test_tkt_dock_reply(report_dock, out):
    _p, dock, ids = report_dock
    dock.open_ticket(ids["order"])
    assert wait_for(lambda: dock.view.whole is not None)
    dock.resize(480, 540)
    QTest.qWait(300)
    save(picture(dock), out, "tkt-dock-reply", 480)


def test_tkt_dock_notices(report_dock, out):
    p, dock, _ids = report_dock
    dock.hide()
    notices = p.docks["SatObsNotices"]
    notices.setFloating(True)
    notices.resize(760, 400)
    feed = notices.tickets
    feed.watched = lambda: False
    notices.show_tickets()
    assert wait_for(lambda: feed.rows)
    QTest.qWait(300)
    save(picture(notices), out, "tkt-dock-notices")


# ---- ナレッジ

IMAGE = f"SAT1_{datetime.fromtimestamp(ago(2) / 1000, JST):%Y%m%d}"


def ship(side: int) -> QImage:
    """A container ship on the sea, from above."""
    rng = np.random.default_rng(0)
    sea = np.clip(np.array([38, 72, 96]) + rng.integers(-6, 7, (side, side, 1)), 0, 255).astype(np.uint8)
    img = QImage(sea.repeat(1, 2).tobytes(), side, side, side * 3, QImage.Format.Format_RGB888).convertToFormat(QImage.Format.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(side / 2, side / 2)
    p.rotate(-28)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(150, 160, 166))
    p.drawPolygon(QPolygonF([QPointF(-180, -26), QPointF(120, -26), QPointF(185, 0), QPointF(120, 26), QPointF(-180, 26)]))
    boxes = [QColor(180, 70, 60), QColor(60, 110, 170), QColor(200, 170, 70), QColor(90, 150, 90)]
    for i in range(9):
        for j in range(3):
            p.setBrush(boxes[(i * 3 + j) % 4])
            p.drawRect(-110 + i * 24, -20 + j * 14, 21, 12)
    p.setBrush(QColor(225, 228, 230))
    p.drawRect(-165, -20, 38, 40)
    p.end()
    return img


def png(img: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buffer, "PNG")
    return bytes(data)


def ship_layer(folder: Path) -> QgsRasterLayer:
    """An image of the ship at 139.70 35.60, taken two days before."""
    side, half = 800, 0.0026
    img = ship(side).convertToFormat(QImage.Format.Format_RGB888)
    bits = img.bits()
    bits.setsize(img.sizeInBytes())
    pixels = np.frombuffer(bits, np.uint8).reshape(side, img.bytesPerLine())[:, :side * 3].reshape(side, side, 3)
    path = str(folder / f"{IMAGE}.tif")
    ds = gdal.GetDriverByName("GTiff").Create(path, side, side, 3, gdal.GDT_Byte)
    ds.SetGeoTransform((139.7 - half, 2 * half / side, 0, 35.6 + half * 0.81, 0, -2 * half * 0.81 / side))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    for band in range(3):
        ds.GetRasterBand(band + 1).WriteArray(pixels[:, :, band])
    ds.SetMetadataItem("ACQUISITION_START_TIME", f"{datetime.fromtimestamp(ago(2) / 1000, JST):%Y-%m-%d}T01:32:00Z")
    ds = None
    return QgsRasterLayer(path, IMAGE)


COMPARED = """## 見る所

| 見る所 | コンテナ船 | 〇〇級 |
| --- | --- | --- |
| 甲板 | 荷が格子に並ぶ | 船尾に平らな作業甲板 |
| 煙突 | 中央 | 右舷に寄る |
| 全長 | 200 m 前後 | 100 m 前後 |

:::note
長さで決まらないときは、煙突の位置で決める。
:::"""


@pytest.fixture
def screens(world, knowledge):
    """(the plugin of 田中, the 観測記録 dock, ナレッジ's screens with an article comparing two classes)."""
    with_people(world.config, world.config["knowledge"]["url"])
    links = [{"kind": "CLASS", "id": default_class_id(c.split(" > "))} for c in (CONTAINER, SUPPORT)]
    others(world.config, KnowledgeDesk, lambda desk: desk("suzuki", ago(1, "15:20")).save({
        "id": "KN-COMPARE2", "kind": "IDENTIFY", "title": "コンテナ船と〇〇級の見分け方", "summary": "長さで絞り、煙突の位置で決める。", "body": COMPARED, "links": links,
        "reviewMonths": 0, "base": 0}))
    p, dock = knowledge()
    port = p.ports.knowledge()
    port.can_browse = lambda: True
    dock.setFloating(True)
    dock.resize(470, 900)
    return p, dock, port


def test_kn_form(screens, out):
    _p, dock, port = screens
    open_new(dock, CONTAINER)
    assert wait_for(lambda: port.shelf.read)
    dock.kind_candidates_part.clear_kind_candidates()
    choose(dock, CONTAINER)
    dock.kind_candidates_part.toggle_kind_candidate(SUPPORT)
    dock.knowledge_part.knowledge_button.click()
    window = port.window
    assert wait_for(lambda: window.view.article and window.view.article["id"] == "KN-COMPARE2")
    window.resize(560, 600)
    QTest.qWait(400)
    save(on_desk([picture(window), picture(dock.form_part.form)]), out, "kn-form")


def test_kn_rules(screens, out):
    p, _dock, port = screens
    editor = p.docks["SatObsTaxonomy"]
    editor.setFloating(True)
    editor.resize(470, 560)
    editor.show()
    editor.selected = CONTAINER
    editor.render()
    QTest.qWait(200)
    rules = editor.findChild(RulesButton)
    assert wait_for(rules.isEnabled)
    rules.click()
    window = port.window
    assert wait_for(lambda: window.view.article and window.view.article["id"] == "KN-SAMPLE04")
    window.resize(470, 560)
    editor.resize(470, 560)
    QTest.qWait(400)
    save(on_desk([picture(window), picture(editor)]), out, "kn-rules")


@pytest.fixture
def recorded(screens, tmp_path):
    """(…, record(name, kind, activity, …) on the ship's image, that image)."""
    p, dock, port = screens
    QgsProject.instance().removeAllMapLayers()
    layer = ship_layer(tmp_path)
    QgsProject.instance().addMapLayers([layer])
    p.iface.canvas.setLayers([layer])
    p.iface.canvas.setExtent(layer.extent())
    assert wait_for(lambda: any(IMAGE in i.name for i in dock.book.images))
    image = next(i for i in dock.book.images if IMAGE in i.name)

    def record(name: str, kind: str, activity: str, **more):
        got = []
        dock.do("記録", lambda b: b.add(139.7, 35.6, image=image.id, object=name, kind=kind, activity=activity, **more), after=got.append)
        assert wait_for(lambda: got) and got[0], dock.status.text()
        return got[0]

    return p, dock, port, record


def test_kn_example(recorded, out):
    _p, dock, _port, record = recorded
    dialog = dock.knowledge_part.add_example(record("あおば", CONTAINER, "停泊", length=165.0))
    assert wait_for(lambda: dialog.picture is not None and dialog.article.count() > 0)
    dialog.caption.setText("荷が格子に並ぶ。クレーンなし")
    QTest.qWait(400)
    save(picture(dialog), out, "kn-example", 369)
    dialog.reject()


def test_kn_review(recorded, out, monkeypatch):
    _p, dock, port, record = recorded
    records = [replace(record(name, kind, activity), recorded_by="鈴木") for name, kind, activity in (("かすが", CARGO, "荷役"), ("〇〇", SUPPORT, "停泊"))]
    settings.set_recorder("田中")
    monkeypatch.setattr(ReviewDialog, "reload", lambda self: None)  # (the review shown is made here)
    window = dock.records_part.open_reviews()
    review = Review(id="RV-1", state=REVIEWING, reviewer=dock.my_names()[0], image_name=IMAGE, area_name="東京港", subjects=("鈴木",), submitted_at=ago(1, "11:40"),
                    check_notes="点検: 注意なし")
    window.reviews = [review]
    window._render()
    window.table.blockSignals(True)
    window.table.selectRow(0)
    window.table.blockSignals(False)
    window.chosen = review
    window._show_records(records)
    window._render_buttons()
    window.status.setText("1 件")
    window.records.selectRow(0)
    window.cite(citation("コンテナ船と貨物船の見分け方", "KN-SAMPLE01"))
    cited = window.records.item(0, 4)
    cited.setText("ハッチの間にクレーンなし。" + cited.text())
    window.note_input.setText("種別を再確認")
    assert wait_for(lambda: port.shelf.read)
    window._render_cited()
    window.resize(900, 494)
    QTest.qWait(400)
    save(picture(window), out, "kn-review")
    window.close()


def test_kn_results(screens, out):
    _p, _dock, port = screens
    assert port is not None
    taken = [(CONTAINER, CARGO)] * 3 + [(CARGO, SUPPORT)] * 2 + [("船舶 > 支援船", CARGO)]
    tries = [{"title": "港の船を見つける", "course": "見本", "mode": "練習", "exercise": "a", "finished": f"{datetime.fromtimestamp(ago(2) / 1000, JST):%Y-%m-%d}T01:00:00Z",
              "seconds": 312, "found": 6, "missed": 1, "extra": 0, "score": 72, "detail": [{"no": n, "kind": k, "given": g} for n, (k, g) in enumerate(taken, 1)]}]
    window = MyResults(tries, None, port)
    window.resize(820, 324)
    window.show()
    assert wait_for(lambda: port.shelf.read)
    QTest.qWait(400)
    save(picture(window), out, "kn-results")
    window.close()


def test_kn_dock_notices(world, knowledge, out, monkeypatch):
    with_people(world.config, world.config["knowledge"]["url"])

    def written(desk) -> None:
        def rule(i, title, note, kind="CLASS_RULE", **more):
            return {"id": i, "kind": kind, "title": title, "body": "本文", "links": [], "base": 0, "note": note, "reviewMonths": 0, **more}

        desk("tanaka", ago(200)).save(rule("KN-EXAMPLE1", "SAR で船の向きを決める", "", "METHOD", reviewMonths=6))
        desk("tanaka", ago(3)).save(rule("KN-EXAMPLE2", "確度の付け方", "推定と可能性の境目を追加", "WORK_RULE"))
        chief = desk("sato", ago(2), True)
        chief.decide({"id": chief.list()["waiting"][0]["id"], "action": "return", "note": "「可能性」の例を 1 つ追加"})
        desk("suzuki", NOW - 4 * HOUR).save(rule("KN-EXAMPLE3", "級を足すときの決まり", "写真 2 枚と諸元を条件に変更"))

    others(world.config, KnowledgeDesk, written)
    knowledge_io._kept.clear()
    p, dock = knowledge(features=(Images, knowledge_tests.Observations, Knowledge))
    dock.hide()
    p.role_keeper.choose(["ADMIN"])
    notices = p.docks["SatObsNotices"]
    notices.setFloating(True)
    notices.resize(760, 350)
    feed = notices.knowledge
    feed.watched = lambda: False
    notices.show()
    notices.tabs.setCurrentIndex(notices.knowledge_tab)
    feed.poll(force=True)
    assert wait_for(lambda: len(feed.rows) >= 3), feed.status.text()
    QTest.qWait(500)
    feed.new = frozenset(r["id"] for r in feed.rows if r["kind"] != "REVIEW")
    feed.render_rows()
    feed.count(len(feed.new))
    QTest.qWait(300)
    save(picture(notices), out, "kn-dock-notices")
