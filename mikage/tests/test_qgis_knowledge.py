"""
ナレッジ in QGIS (docs/features/knowledge.md 「QGIS の画面」): 「見分け方 n」 of the record form and the window beside it, 「実例に追加」,
the articles opened from 練習, 差し戻し and 分類体系の編集, with the real desk of articles and MIKAGE's own network against the Esri
stand-in.
"""
import base64
import json
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsRectangle, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QRect, QSize, QUrl  # noqa: E402
from qgis.PyQt.QtWidgets import QPushButton, QToolButton, QWidget  # noqa: E402

from mikage.core.config import load_jsonc, parse_config  # noqa: E402
from mikage.core.analysis_server import PlainRowFiles, _ask_directly  # noqa: E402
from mikage.core.dash_inputs.plain import PlainInputEnv  # noqa: E402
from mikage.core.knowledge.api import KnowledgeDesk  # noqa: E402
from mikage.core.obs.reviews import Review, REVIEWING  # noqa: E402
from mikage.core.obs.taxonomy import default_class_id  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training import server as mock_esri  # noqa: E402
from mikage.features.knowledge import Knowledge  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import knowledge_io, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402
from mikage.ui.exercise_screens import MyResults  # noqa: E402
from mikage.ui.knowledge_rules import RulesButton  # noqa: E402
from mikage.ui import knowledge_window  # noqa: E402
from mikage.ui.knowledge_window import KnowledgeWindow, place_across  # noqa: E402

#: The plugin's own client (tests/conftest.py puts one without a network in its place).
OWN_ESRI = PluginContext.esri
CONTAINER, CARGO, SUPPORT = "船舶 > 貨物船 > コンテナ船", "船舶 > 貨物船", "船舶 > 支援船 > 〇〇級"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


class World:
    """The practice's tables on the stand-in, and another person's desk at another PC."""

    def __init__(self, folder):
        store = mock_esri.Store(str(folder / "mock.sqlite"))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(folder), quiet=True))
        base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        mock_esri.load_services(store, sample.services(str(folder), base))
        path = str(folder / "config.mock.jsonc")
        sample.write_config(path, base, str(folder))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        with open(path, encoding="utf-8") as f:
            whole = load_jsonc(f.read())
        self.config = {k: whole[k] for k in ("knowledge", "observationStores", "namedAreas", "satelliteCatalogs", "satelliteAliases")}

    def desk(self, user="suzuki", manager=False):
        env = PlainInputEnv(lambda: {"config": self.config}, _ask_directly, None, row_files=PlainRowFiles())
        return KnowledgeDesk(env.client(), parse_config(self.config)[0], user, manager, PlainRowFiles(), {})

    def write(self, i, title, *classes, body="## 見る所\n\n本文", kind="IDENTIFY", manager=False, base=0):
        links = [{"kind": "CLASS", "id": default_class_id(c.split(" > "))} for c in classes]
        return self.desk(manager=manager).save({"id": i, "kind": kind, "title": title, "summary": "要点", "body": body, "links": links, "reviewMonths": 0, "base": base})


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.httpd.shutdown()
    w.httpd.server_close()


@pytest.fixture
def start(tmp_path, monkeypatch, world):
    """start() → (the plugin of 「tanaka」 with an image open, the 観測記録 dock)."""
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    knowledge_io._kept.clear()
    monkeypatch.setenv("USERNAME", "tanaka")
    monkeypatch.setattr(PluginContext, "esri", OWN_ESRI)
    started = []

    def run(config=None, features=(Observations, Knowledge)):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(world.config if config is None else config), encoding="utf-8")
        settings.set_config_source(str(path))
        iface = FakeIface()
        p = small_plugin(iface, *features)
        p.initGui()
        started.append(p)
        layer = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
        QgsProject.instance().addMapLayers([layer])
        iface.canvas.setDestinationCrs(layer.crs())
        iface.canvas.setLayers([layer])
        iface.canvas.setExtent(layer.extent())
        dock = p.api.observation_dock
        dock.show()
        assert wait_for(lambda: dock.book is not None and dock.book.taxonomy() and dock.book.images)
        return p, dock

    yield run
    for p in started:
        if p.context is not None:
            p.unload()
    QgsProject.instance().removeAllMapLayers()
    settings.set_config_source("")
    QgsSettings().remove("mikage")


def open_new(dock, kind=""):
    dock.set_two_point(False)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    assert dock.form.isVisible()
    choose(dock, kind)


def record(dock, name, kind, **said):
    """A record in the middle of the image open, sent to the store."""
    west, south, east, north = dock.book.images[0].box
    got = []
    dock.do("記録", lambda b: b.add((west + east) / 2, (south + north) / 2, object=name, kind=kind, **said), after=got.append)
    assert wait_for(lambda: got) and got[0] is not None, dock.status.text()
    return got[0]


def choose(dock, kind):
    dock.kind_input.setText(kind)
    dock.form_part.kind_changed()


def listed(window) -> list[tuple[str, str]]:
    return [(window.list.topLevelItem(n).text(0), window.list.topLevelItem(n).text(1)) for n in range(window.list.topLevelItemCount())]


def said(dock) -> tuple[str, bool, str]:
    part = dock.knowledge_part
    return part.knowledge_button.text(), part.knowledge_button.isEnabled(), part.knowledge_note.text()


def decide_buttons(window) -> list[tuple[str, bool]]:
    return [(b.text(), b.isEnabled()) for b in window.choices.findChildren(QPushButton) if b.isVisibleTo(window)]


def test_the_form_says_how_many_articles_there_are_and_the_window_follows_it(start):
    p, dock = start()
    screens = p.ports.knowledge()
    open_new(dock)
    # Always there, so that the levels under it do not move; nothing to press without a class.
    assert dock.knowledge_part.knowledge_row.isVisible() and said(dock) == ("見分け方", False, "")
    assert wait_for(lambda: screens.shelf.read)
    choose(dock, CONTAINER)
    text, on, note = said(dock)
    assert (text, on, note) == ("見分け方 3", True, "")
    assert "コンテナ船と貨物船の見分け方（コンテナ船）" in dock.knowledge_part.knowledge_button.toolTip()
    dock.knowledge_part.knowledge_button.click()
    window = screens.window
    assert window.isVisible() and window.windowTitle() == "見分け方: コンテナ船"
    assert listed(window) == [("コンテナ船と貨物船の見分け方", "コンテナ船"), ("SAR で船の向きを決める手順", "判読の要領・上の分類: 船舶"),
                              ("分類を足すときの決まり", "分類のルール・上の分類: 船舶")]
    assert wait_for(lambda: window.view.article is not None)
    text = window.view.toPlainText()
    assert text.startswith("コンテナ船と貨物船の見分け方") and "甲板のクレーンの数と、荷の並び方で分ける。" in text and "荷が格子に並ぶ" in text
    assert window.kind_label.text() == "見分け方" and window.facts.text().startswith("更新 2026-")
    # What it compares can be chosen in the form; the one chosen already not.
    assert decide_buttons(window) == [("コンテナ船に決める", False), ("貨物船に決める", True)]
    next(b for b in window.choices.findChildren(QPushButton) if "貨物船" in b.text() and b.isEnabled()).click()
    assert dock.kind_input.text() == CARGO and window.windowTitle() == "見分け方: 貨物船"
    # The article being read stays, its buttons where they were.
    assert window.showing == "KN-SAMPLE01" and decide_buttons(window) == [("コンテナ船に決める", True), ("貨物船に決める", False)]
    choose(dock, SUPPORT)
    assert [t for t, _why in listed(window)][0] == "〇〇級の見分け方" and window.showing == "KN-SAMPLE02"
    # The form closed: what is read stays, nothing to choose.
    dock.close_form()
    assert window.isVisible() and decide_buttons(window) == [] and window.showing == "KN-SAMPLE02"


def test_the_window_goes_beside_the_dock_and_off_the_thing_recorded():
    screen, dock = (0, 1920), (1360, 1920)
    assert place_across(600, screen, dock) == (748, 600)
    # A dock at the left has it on its right.
    assert place_across(600, screen, (0, 560)) == (572, 600)
    # The thing: elsewhere, under it (the window at the map's other side), in the middle of a narrow map (narrower, at the dock).
    assert place_across(600, screen, dock, (200, 380)) == (748, 600)
    assert place_across(600, screen, dock, (900, 1080)) == (0, 600)
    assert place_across(600, (0, 1600), (1040, 1600), (420, 600)) == (612, 416)
    # No room for it anywhere: over the thing, rather than over the dock.
    assert place_across(600, (0, 1366), (800, 1366), (300, 480)) == (188, 600)


def test_the_window_opened_leaves_the_thing_recorded_to_see(start, monkeypatch):
    p, dock = start()
    screens = p.ports.knowledge()
    dock.canvas.resize(400, 300)
    dock.canvas.show()
    open_new(dock, CONTAINER)
    assert wait_for(lambda: said(dock)[1])
    # Where the thing is on the screen; nowhere with the map elsewhere.
    lon, lat = dock.form_part.pending[:2]
    dock.canvas.setExtent(QgsRectangle(lon - 0.01, lat - 0.01, lon + 0.01, lat + 0.01))
    around = dock.knowledge_part._thing_on_screen()
    at = dock.canvas.mapToGlobal(dock.canvas.rect().center())
    assert (around.center() - at).manhattanLength() <= 4 and around.size() == QSize(180, 180)
    dock.canvas.setExtent(QgsRectangle(lon + 1, lat, lon + 1.02, lat + 0.02))
    assert dock.knowledge_part._thing_on_screen() is None
    monkeypatch.setattr(knowledge_window, "QApplication", SimpleNamespace(screens=lambda: [SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 1920, 1080))]))
    side = QWidget()
    side.setGeometry(1360, 100, 560, 900)
    side.show()

    def opened(clear):
        screens.open_class("見分け方", (CONTAINER,), beside=side, clear=clear)
        w = screens.window
        return w.x(), w.width()

    # The first time beside the dock; then where the user put it, off the thing when that is under it, wide again with the room.
    assert opened(QRect(200, 400, 180, 180)) == (748, 600)
    screens.window.move(100, 100)
    assert opened(QRect(1000, 400, 180, 180)) == (100, 600)
    assert opened(QRect(550, 400, 180, 180)) == (748, 600)
    assert opened(QRect(740, 400, 180, 180)) == (0, 600)
    screens.window.move(500, 100)
    assert opened(QRect(580, 400, 180, 180)) == (771, 577)
    assert opened(QRect(900, 400, 180, 180)) == (0, 600)
    side.close()


def test_two_candidates_put_the_article_that_compares_them_on_top(start, world):
    world.write("KN-NEARCLAS", "貨物船の見分け方", CARGO)
    p, dock = start()
    screens = p.ports.knowledge()
    open_new(dock, CONTAINER)
    assert wait_for(lambda: screens.shelf.read)
    dock.kind_candidates_part.toggle_kind_candidate(CARGO + " > 客船")
    dock.kind_candidates_part.clear_kind_candidates()
    choose(dock, CONTAINER)
    dock.kind_candidates_part.toggle_kind_candidate(SUPPORT)
    # Two that no article compares.
    assert dock.kind_input.text() == "船舶" and said(dock)[2] == ""
    dock.kind_candidates_part.clear_kind_candidates()
    world.write("KN-COMPARE2", "コンテナ船と〇〇級の見分け方", CONTAINER, SUPPORT)
    screens.shelf.reload()
    assert wait_for(lambda: "KN-COMPARE2" in screens.shelf.articles)
    choose(dock, CONTAINER)
    height = dock.knowledge_part.knowledge_row.height()
    dock.kind_candidates_part.toggle_kind_candidate(SUPPORT)
    text, on, note = said(dock)
    assert note == "この 2 つを比べる記事あり" and on and dock.knowledge_part.knowledge_row.height() == height
    dock.knowledge_part.knowledge_button.click()
    window = screens.window
    assert listed(window)[0] == ("コンテナ船と〇〇級の見分け方", "候補の 2 つを比較") and window.showing == "KN-COMPARE2"
    assert [t for t, _on in decide_buttons(window)] == ["コンテナ船に決める", "〇〇級に決める"]
    next(b for b in window.choices.findChildren(QPushButton) if "〇〇級" in b.text()).click()
    assert dock.kind_input.text() == SUPPORT and dock.form_cands == ()
    assert window.showing == "KN-COMPARE2" and decide_buttons(window) == [("コンテナ船に決める", True), ("〇〇級に決める", False)]


def test_a_link_opens_another_article_and_back(start):
    p, dock = start()
    screens = p.ports.knowledge()
    opened = []
    screens.browse = opened.append
    screens.open_article("KN-SAMPLE02")
    window = screens.window
    assert wait_for(lambda: window.view.article is not None) and not window.list.isVisible() and not window.back_button.isEnabled()
    window.view.anchorClicked.emit(QUrl("knowledge:KN-SAMPLE01"))
    assert wait_for(lambda: window.view.article is not None and window.view.article["id"] == "KN-SAMPLE01") and window.back_button.isEnabled()
    window.back_button.click()
    assert window.view.article["id"] == "KN-SAMPLE02" and not window.back_button.isEnabled()
    # One that is not there: said, and asked again.
    window.view.anchorClicked.emit(QUrl("knowledge:KN-NOTHERE0"))
    assert wait_for(lambda: "記事なし（KN-NOTHERE0）" in window.view.toPlainText() and "もう一度読む" in window.view.toPlainText())


def test_pictures_are_read_one_after_another_and_shown_larger(start, world):
    desk = world.desk()
    world.write("KN-PICTURES", "写真つき", CONTAINER)
    figures = [desk.figure_add({"article": "KN-PICTURES", "name": "a.png", "bytes": PNG, "obs": "OBS-1", "satellite": "SAT-1", "sensorType": "光学",
                                "place": "東京港", "kind": CONTAINER})["figure"]["id"] for _ in range(2)]
    body = "## 実例\n\n" + "\n".join(f"![写真{n}]({'figure:' + i})" for n, i in enumerate(figures))
    world.write("KN-PICTURES", "写真つき", CONTAINER, body=body, base=1)
    p, dock = start()
    screens = p.ports.knowledge()
    screens.open_article("KN-PICTURES")
    window = screens.window
    assert wait_for(lambda: len(window.view.pictures) == 2) and all(window.view.pictures[i] is not None for i in figures)
    larger = window.open_figure(figures[0])
    assert larger.windowTitle() == "写真0" and "SAT-1・光学・東京港" in larger.words.text() and larger.record_button.isVisible()
    larger.close()


def test_without_the_tables_nothing_is_shown(start, world):
    p, dock = start({k: v for k, v in world.config.items() if k != "knowledge"})
    open_new(dock, CONTAINER)
    assert not dock.knowledge_part.knowledge_row.isVisible() and not p.ports.knowledge().usable
    assert not [b for b in dock.findChildren(QToolButton) if b.isVisible() and "見分け方" in b.text()]


def test_an_exam_has_no_articles_to_read(start):
    p, dock = start()
    screens = p.ports.knowledge()
    open_new(dock, CONTAINER)
    assert wait_for(lambda: said(dock)[0] == "見分け方 3")
    dock.knowledge_part.knowledge_button.click()
    dock.knowledge_part.withhold_knowledge(True)
    assert not screens.window.isVisible() and said(dock) == ("見分け方", False, "")
    assert dock.knowledge_part.knowledge_button.toolTip() == "試験の間は使用不可"
    dock.knowledge_part.withhold_knowledge(False)
    assert said(dock)[0] == "見分け方 3"


def test_a_records_picture_goes_into_an_article(start, world):
    p, dock = start()
    screens = p.ports.knowledge()
    o = record(dock, "あおば", CONTAINER, activity="停泊", length=200.0)
    assert dock.knowledge_part.can_add_example(o) and not dock.knowledge_part.can_add_example(None)
    dialog = dock.knowledge_part.add_example(o)
    # The index is read with the window open. The nearest article first; one of the 分類のルール takes no 実例.
    assert dialog.article.count() == 0 and "読み込み中" in dialog.status.text() and wait_for(lambda: dialog.article.count() > 0) and not dialog.status.isVisible()
    assert [dialog.article.itemText(n) for n in range(dialog.article.count())] == ["コンテナ船と貨物船の見分け方", "SAR で船の向きを決める手順"]
    assert wait_for(lambda: dialog.picture is not None) and dialog.span == 440 and dialog.caption.text() == "コンテナ船"
    dialog.zoom(0.5)
    assert dialog.span == 220
    dialog.caption.setText("荷が格子に並ぶ")
    assert wait_for(lambda: dialog.picture is not None and dialog.add_button.isEnabled())
    dialog.add_button.click()
    assert wait_for(lambda: screens.example is None) and "「コンテナ船と貨物船の見分け方」に実例を追加" in dock.status.text()
    after = world.desk().read({"id": "KN-SAMPLE01"})
    [figure] = [f for f in after["figures"] if f["obs"] == o.id]
    assert f"![荷が格子に並ぶ](figure:{figure['id']})" in after["article"]["body"] and after["article"]["revision"] == 2
    # The shelf has the new version, so the window reads it.
    assert wait_for(lambda: screens.shelf.article("KN-SAMPLE01")["revision"] == 2)


def test_without_an_article_to_put_it_in_or_its_image_the_window_says_so(start):
    p, dock = start()
    o = record(dock, "車", "車両")
    dialog = dock.knowledge_part.add_example(o)
    assert wait_for(lambda: p.ports.knowledge().shelf.read) and dialog.article.count() == 0 and not dialog.add_button.isEnabled() and "この分類の記事なし" in dialog.status.text()
    o.image_id = "NOT-OPEN"
    dialog = dock.knowledge_part.add_example(o)
    assert dialog.open_button.isVisible() and "表示していない" in dialog.shown.text() and not dialog.add_button.isEnabled()
    dialog.reject()


def test_a_word_of_a_review_cites_articles(start, world):
    world.write("KN-NOWHERE1", "別の分類の見分け方", "車両")
    p, dock = start()
    screens = p.ports.knowledge()
    records = [record(dock, name, CONTAINER) for name in ("あおば", "かすが")]
    dialog = dock.records_part.open_reviews()
    assert wait_for(lambda: screens.shelf.read)
    assert dialog.cite_button.isVisible() and not dialog.cite_button.isEnabled()
    dialog.chosen = Review(id="RV-1", state=REVIEWING, reviewer=dock.my_names()[0], findings={records[1].id: "向き（KN-SAMPLE03）"})
    dialog._show_records(records)
    dialog._render_buttons()
    # What was cited before is a link, for whom it was sent back to as well.
    assert dialog.cite_button.isEnabled() and dialog.cited_line.articles == ["KN-SAMPLE03"] and "SAR で船の向きを決める手順</a>" in dialog.cited_line.text()
    dialog.records.selectRow(0)
    dialog.cite_button.click()
    titles = dialog.cite_button.picker.shown()
    assert titles[0] == "コンテナ船と貨物船の見分け方" and titles.index("別の分類の見分け方") > titles.index("SAR で船の向きを決める手順")
    dialog.cite_button.picker.choose("コンテナ船と貨物船の見分け方")
    assert dialog.findings()[records[0].id] == "コンテナ船と貨物船の見分け方（KN-SAMPLE01）" and dialog.cited_line.articles == ["KN-SAMPLE01", "KN-SAMPLE03"]
    # No record chosen: into the reason.
    dialog.records.clearSelection()
    dialog.note_input.setText("確認のこと")
    dialog.cite_button.click()
    dialog.cite_button.picker.choose("〇〇級の見分け方")
    assert dialog.note_input.text() == "確認のこと 〇〇級の見分け方（KN-SAMPLE02）"
    dialog.cited_line.linkActivated.emit("knowledge:KN-SAMPLE02")
    assert screens.window.isVisible() and screens.window.showing == "KN-SAMPLE02"
    dialog.close()


def test_the_rules_beside_the_classification_edited(start):
    p, dock = start()
    screens = p.ports.knowledge()
    taxonomy = p.docks["SatObsTaxonomy"]
    taxonomy.show()
    button = taxonomy.findChild(RulesButton)
    assert wait_for(lambda: button.text() == "分類のルール 1") and button.isVisible() and "分類を足すときの決まり" in button.toolTip()
    taxonomy.selected = "車両"
    taxonomy.render()
    assert button.text() == "分類のルール" and not button.isEnabled()
    taxonomy.selected = CONTAINER
    taxonomy.render()
    button.click()
    assert screens.window.windowTitle() == "分類のルール: コンテナ船" and listed(screens.window) == [("分類を足すときの決まり", "上の分類: 船舶")]


def test_the_classes_taken_for_another_have_their_article(start):
    p, dock = start()
    screens = p.ports.knowledge()
    taken = [(CONTAINER, CARGO), (CONTAINER, CARGO), (SUPPORT, CARGO), ("航空機", "建物")]
    tries = [{"exercise": "a", "finished": "2026-12-30T01:00:00Z", "detail": [{"no": n, "kind": k, "given": g} for n, (k, g) in enumerate(taken, 1)]}]
    dialog = MyResults(tries, None, screens)
    assert wait_for(lambda: screens.shelf.read)
    lines = dialog.pairs.text().split("<br>")
    assert "コンテナ船と貨物船の見分け方</a>" in lines[0] and "2 回" in lines[0]
    # No article compares these: the one of the right class; none of either: no link.
    assert "〇〇級の見分け方</a>" in next(t for t in lines if t.startswith("船舶 &gt; 支援船")) and "<a" not in next(t for t in lines if t.startswith("航空機"))
    dialog.pairs.linkActivated.emit("0:KN-SAMPLE01")
    assert listed(screens.window)[0] == ("コンテナ船と貨物船の見分け方", "正解と答えを比較") and screens.window.showing == "KN-SAMPLE01"
    screens.close_window()
    # Over a dialog that holds QGIS: a window of its own, which can be used.
    dialog.setModal(True)
    dialog.show()
    dialog.pairs.linkActivated.emit("0:KN-SAMPLE01")
    assert not screens.window.isVisible() and dialog.findChild(KnowledgeWindow).isVisible()
    dialog.close()
