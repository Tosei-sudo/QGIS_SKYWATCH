"""
通知 ▸ ナレッジ (ui/knowledge_feed.py, features/knowledge.py) with the real desk of articles (core/knowledge) and MIKAGE's own
network against the Esri stand-in: 承認待ち told with the dock closed, gone once done; 差し戻し and 承認 told to the one who wrote it.
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsSettings  # noqa: E402
from qgis.PyQt.QtWidgets import QPushButton  # noqa: E402

from mikage.core.analysis_server import PlainRowFiles, _ask_directly  # noqa: E402
from mikage.core.config import load_jsonc, parse_config  # noqa: E402
from mikage.core.dash_inputs.plain import PlainInputEnv  # noqa: E402
from mikage.core.knowledge.api import KnowledgeDesk  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training import server as mock_esri  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.knowledge import Knowledge  # noqa: E402
from mikage.qgis_io import knowledge_io, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui import dash_inputs_web, knowledge_feed  # noqa: E402

#: The plugin's own client (tests/conftest.py puts one without a network in its place).
OWN_ESRI = PluginContext.esri
RULE = {"id": "KN-RULERULE", "kind": "CLASS_RULE", "title": "級を足すときの <決まり>", "body": "写真 2 枚", "links": [], "base": 0, "note": "基準の案"}


@pytest.fixture
def config(tmp_path):
    """The practice's settings file, its tables on the stand-in."""
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path), quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    with open(path, encoding="utf-8") as f:
        whole = load_jsonc(f.read())
    yield {"knowledge": whole["knowledge"]}
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def start(tmp_path, monkeypatch):
    """start(settings) → the plugin of 「tanaka」, a 管理者, with them."""
    QgsSettings().remove("mikage")
    knowledge_io._kept.clear()
    monkeypatch.setenv("USERNAME", "tanaka")
    monkeypatch.setattr(PluginContext, "esri", OWN_ESRI)
    started = []

    def run(config, roles=("ADMIN",)):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        settings.set_config_source(str(path))
        p = small_plugin(FakeIface(), Images, Knowledge)
        p.initGui()
        p.role_keeper.choose(list(roles))
        started.append(p)
        return p

    yield run
    for p in started:
        if p.context is not None:
            p.unload()
    settings.set_config_source("")
    QgsSettings().remove("mikage")


def as_other(config, user, work, manager=False):
    """`work(desk)` as another person at another PC."""
    env = PlainInputEnv(lambda: {"config": config}, _ask_directly, None, row_files=PlainRowFiles())
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(lambda: work(KnowledgeDesk(env.client(), parse_config(config)[0], user, manager, PlainRowFiles(), {})))
        assert wait_for(future.done)
        return future.result()


def looked(feed, items: int) -> None:
    assert wait_for(lambda: not feed._polling), feed.status.text()
    assert feed.table.rowCount() == items, feed.status.text()


def message(p):
    return next((i for i in p.iface.messageBar().items() if i.title() == "ナレッジ"), None)


def test_what_waits_for_approval_is_told_until_it_is_done(start, config):
    p = start(config)
    notices, opened = p.docks["SatObsNotices"], []
    p.ports.analysis_web = lambda: type("Page", (), {"open_page": lambda _self, view="": opened.append(view) or True})()
    feed = notices.knowledge
    assert notices.tabs.isTabVisible(notices.knowledge_tab) and notices.tabs.tabText(notices.knowledge_tab) == "ナレッジ"
    as_other(config, "suzuki", lambda desk: desk.save(RULE))
    timer = p.feature(Knowledge)._timer
    timer.start(1)
    assert wait_for(lambda: feed.rows) and timer.interval() == 900_000
    looked(feed, 1)
    assert [feed.table.item(0, c).text() for c in range(1, 5)] == ["承認待ち", "級を足すときの ＜決まり＞", "suzuki", "基準の案"]
    assert feed.table.item(0, 1).font().bold()
    assert p.notices_action.text() == "通知（1）" and notices.tabs.tabText(notices.knowledge_tab) == "ナレッジ（1）"
    # Told once in the message bar; 「開く」 the article in the browser.
    assert message(p).text() == "級を足すときの ＜決まり＞: 承認待ち suzuki 基準の案"
    message(p).findChildren(QPushButton)[-1].click()
    assert opened == ["knowledge/KN-RULERULE"]
    p.iface.messageBar().clearWidgets()
    feed.look()
    looked(feed, 1)
    assert message(p) is None and feed.unread == 1
    # The tab looked at: none counted, the row stays.
    notices.show_knowledge()
    assert not notices.isHidden() and notices.tabs.currentIndex() == notices.knowledge_tab
    assert feed.unread == 0 and p.notices_action.text() == "通知" and notices.tabs.tabText(notices.knowledge_tab) == "ナレッジ"
    looked(feed, 1)
    feed.table.cellDoubleClicked.emit(0, 0)
    assert opened == ["knowledge/KN-RULERULE"] * 2
    # 「開く」 with no row chosen: the top one.
    feed.table.setCurrentCell(-1, -1)
    feed.go_button.click()
    assert opened == ["knowledge/KN-RULERULE"] * 3
    # Approved in the page (dash_inputs_web's REREAD): gone.
    as_other(config, "tanaka", lambda desk: desk.decide({"id": desk.list()["waiting"][0]["id"], "action": "approve"}), manager=True)
    dash_inputs_web.REREAD["knowledge"](p.ports, "knowledge", [])
    assert wait_for(lambda: not feed.rows)
    assert not feed.go_button.isEnabled()


def test_the_one_who_wrote_it_is_told_what_became_of_it(start, config, monkeypatch):
    p = start(config, roles=("OBSERVER",))
    feed = p.docks["SatObsNotices"].knowledge
    monkeypatch.setattr(feed, "watched", lambda: False)
    for given in (RULE, {**RULE, "id": "KN-ANOTHER1", "kind": "WORK_RULE", "title": "引き継ぎ"}):
        as_other(config, "tanaka", lambda desk, given=given: desk.save(given))
    # (Neither 管理者 nor the article's 管理人: what waits is not one's to approve.)
    feed.look()
    looked(feed, 0)

    def decided(desk):
        ids = {r["article"]: r["id"] for r in desk.list()["waiting"]}
        desk.decide({"id": ids["KN-ANOTHER1"], "action": "return", "note": "例が要る"})
        desk.decide({"id": ids["KN-RULERULE"], "action": "approve"})

    as_other(config, "sato", decided, manager=True)
    feed.look()
    assert wait_for(lambda: feed.rows)
    looked(feed, 2)
    assert {tuple(feed.table.item(r, c).text() for c in (1, 2, 3, 4)) for r in range(2)} == {
        ("差し戻し", "引き継ぎ", "sato", "例が要る"), ("承認されて公開", "級を足すときの ＜決まり＞", "sato", "")}
    assert message(p).text() == "知らせ 2 件" and feed.unread == 2
    # Looked at, they are not new at the next start either.
    feed.seen()
    feed.reset()
    assert feed.rows == [] and feed.table.rowCount() == 0
    feed.look()
    assert wait_for(lambda: feed.rows)
    assert feed.unread == 0 and not feed.table.item(0, 1).font().bold()


def test_nothing_is_asked_without_the_tables_nor_while_practising(start, config, monkeypatch):
    p = start({})
    notices = p.docks["SatObsNotices"]
    assert not notices.tabs.isTabVisible(notices.knowledge_tab)
    p.unload()
    q = start(config)
    feed = q.docks["SatObsNotices"].knowledge
    monkeypatch.setattr(knowledge_feed.training_io, "active", lambda: object())
    feed.look()
    assert not feed._polling and not feed.usable()
