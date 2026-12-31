"""
練習モード (features/training.py) in QGIS: started, the plugin is on the
practice server inside QGIS (its own settings file, its own local files, the
sample's catalog searched over real HTTP), the screens marked, what reaches
outside not usable, the audit log paused and the mail shown; ended, all of
it as before (担当 chosen while practising too), also after QGIS stopped
while practising.
"""
import json
import os

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsSettings  # noqa: E402
from qgis.PyQt.QtWidgets import QDialog  # noqa: E402

from mikage.qgis_io import qsettings  # noqa: E402
from mikage.core import audit  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.offline import host_of  # noqa: E402
from mikage.qgis_io import roles_io, settings, training_io  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.network import qgis_transport  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui import training_mode  # noqa: E402

PRODUCTION = "https://production.invalid/arcgis/rest/services"
#: conftest's files of each test, followed by the practice's while practising (as settings.py does).
FILES = {"offline_path": "offline", "place_cache_path": "place_cache", "opened_images_path": "opened_images"}


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """The practice's sample, made once (its images take a few seconds): copied into each test's folder."""
    folder = tmp_path_factory.mktemp("training_made")
    f = training_io.TrainingFiles(str(folder))
    training_io.prepare(f)
    return f


def _copy(made, target: str) -> None:
    import shutil

    shutil.copytree(made.root, target)


def _production_config(tmp_path, extra: dict = None) -> str:
    path = tmp_path / "config.production.json"
    value = {"imageCatalogs": [{"label": "本番カタログ", "url": f"{PRODUCTION}/Catalog/FeatureServer/0"}],
             "users": f"{PRODUCTION}/Users/FeatureServer/0"}
    value.update(extra or {})
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return str(path)


@pytest.fixture
def plugin(tmp_path, monkeypatch, made, request):
    root = tmp_path / "training"
    _copy(made, str(root))
    monkeypatch.setattr(training_io, "folder", lambda: str(root))
    for name, attr in FILES.items():
        mine = getattr(settings, name)
        monkeypatch.setattr(settings, name, lambda mine=mine, attr=attr: (getattr(training_io.active().files, attr)
                                                                          if training_io.active() is not None else mine()))
    # The real network (the practice server answers over HTTP on 127.0.0.1).
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(qgis_transport(settings.auth_for)))
    # (The courses are not offered after it here: tests/test_qgis_tutorial.py runs them.)
    monkeypatch.setattr(training_mode.StartDialog, "exec", lambda self: self.tutorial.setChecked(False) or QDialog.DialogCode.Accepted)
    # (An earlier test's project changes would be asked about: 「保存しますか」 waits for an answer.)
    QgsProject.instance().removeAllMapLayers()
    QgsProject.instance().setDirty(False)
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "production.gpkg"))
    settings.set_config_source(_production_config(tmp_path, getattr(request, "param", None)))
    from mikage import classFactory

    iface = FakeIface()
    p = classFactory(iface)
    p.initGui()
    yield p, iface
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def _feature(p):
    from mikage.features.training import Training

    return p.feature(Training)


def _menu(iface) -> dict:
    tree = iface.menu_tree()
    return dict(e for e in tree if isinstance(e, tuple))


def _said(iface) -> list[str]:
    """The messages on the message bar."""
    return [item.text() for item in iface.messageBar().items()]


def test_practice_starts_on_its_own_server_and_files_and_ends_as_before(plugin, tmp_path):
    p, iface = plugin
    training = _feature(p)
    # The menu's first group.
    assert iface.menu_tree()[0] == ("練習モード", ["練習モードを開始", "チュートリアル…", "判読の練習…", "練習データを初期化…", "練習モードを終了", "-",
                                               "判読の練習の問題を作成…", "判読の練習の成績…"])
    # The instructors' entries: only with the organisation's tables (training.exercises).
    assert not training._actions["判読の練習の問題を作成…"].isVisible() and not training._actions["判読の練習の成績…"].isVisible()
    assert settings.local_gpkg_path() == str(tmp_path / "production.gpkg")
    p.role_keeper.choose(["OBSERVER"])
    roles_before = QgsSettings().value(qsettings.key(roles_io.KEY))
    assert p.start_training()
    session = training_io.active()
    assert session is not None and session.server is not None and session.server.running
    # The practice's settings file: every service on the server inside QGIS, nothing of the production.
    assert p.context.source == session.files.config
    text = open(session.files.config, encoding="utf-8").read()
    assert "production.invalid" not in text and "msearch.gsi.go.jp" not in text and session.base in text
    assert [c.label for c in p.context.config.image_catalogs] == ["練習用画像カタログ"]
    assert p.context.config.role_groups is None and p.context.config.users is None
    # Its own local files.
    assert settings.local_gpkg_path() == session.files.gpkg
    assert p.context.offline.path == session.files.offline
    # A new project with the practice's background map; the screens marked.
    layers = list(QgsProject.instance().mapLayers().values())
    assert [l.name() for l in layers] == ["練習用の背景地図"] and isinstance(layers[0], QgsRasterLayer) and layers[0].isValid()
    assert iface.canvas.findChild(training_mode.TrainingBand) is not None
    assert iface.window.statusBar().findChild(type(training.mark), training_mode.STATUS_NAME) is training.mark
    assert iface.window.windowTitle().startswith(training_mode.WINDOW_MARK)
    catalog = p.api.image_catalog
    assert catalog.windowTitle() == "画像カタログ" + training_mode.DOCK_MARK
    # Its server taken as down if it does not answer (as any other), but not once it is stopped (below).
    offline = p.context.offline
    offline.mark_down(session.base + "/arcgis/rest/services/X/FeatureServer/0", "接続が拒否されました")
    assert offline.offline
    offline.mark_up(host_of(session.base))
    # What reaches outside the practice cannot be used meanwhile.
    menu = _menu(iface)
    blocked = [a for a in p.actions if a.text().endswith("（練習モードでは使用不可）")]
    assert {a.text().split("（練習")[0] for a in blocked} >= {"設定…", "サーバー処理…", "ArcGIS Web マップを開く…"}
    assert all(not a.isEnabled() for a in blocked)
    assert not training._actions["練習モードを開始"].isEnabled() and training._actions["練習モードを終了"].isEnabled()
    assert "練習モードを終了" in menu["練習モード"]
    assert any("練習モードを開始" in s for s in _said(iface))
    # Nothing is audited while practising (its start is, in the production's log).
    assert audit.current().paused
    # The sample over HTTP: the catalog's six images.
    catalog.show()
    catalog.area_box.setCurrentIndex(catalog.area_box.findData("none"))
    # Every day (the dock starts with 昨日〜今日; the sample's images are of the past week).
    catalog.acquired_from.clear()
    catalog.acquired_to.clear()
    catalog.search()
    assert wait_for(lambda: catalog.search_button.isEnabled() and catalog.model.rowCount() == 6, 20000)
    # 担当 switched while practising.
    p.role_keeper.choose(["PLANNER"])
    assert p.role_keeper.codes == ["PLANNER"]

    assert p.end_training()
    assert training_io.active() is None and not session.server.running
    # What a dock still asks the practice's server (a client made after the end) does not put the production offline.
    offline.mark_down(session.base + "/arcgis/rest/services/X/FeatureServer/0", "接続が拒否されました")
    assert not offline.offline
    # 「練習モードを開始。…」 is not left under it (it came back on the bar once this one was gone; 2026-12-28).
    assert any("練習モードを終了" in s for s in _said(iface)) and not any("練習モードを開始" in s for s in _said(iface))
    assert p.context.source == settings.production_config_source()[0] != session.files.config
    assert settings.local_gpkg_path() == str(tmp_path / "production.gpkg")
    assert QgsSettings().value(qsettings.key(roles_io.KEY)) == roles_before and p.role_keeper.codes == ["OBSERVER"]
    assert iface.canvas.findChild(training_mode.TrainingBand) is None or not iface.canvas.findChild(training_mode.TrainingBand).isVisible()
    assert catalog.windowTitle() == "画像カタログ"
    # The practice's images listed no more (their server is gone).
    assert catalog.model.rowCount() == 0
    assert not iface.window.windowTitle().startswith(training_mode.WINDOW_MARK)
    assert not [a for a in p.actions if a.text().endswith("（練習モードでは使用不可）")]
    assert not audit.current().paused
    assert qsettings.value(training_io.ACTIVE_KEY, "") == ""
    assert training._actions["練習モードを開始"].isEnabled() and not training._actions["練習モードを終了"].isEnabled()


def test_unsaved_changes_are_asked_about_first(plugin, monkeypatch):
    from qgis.PyQt.QtWidgets import QMessageBox

    from mikage.features import training as feature

    p, iface = plugin
    asked = []
    QgsProject.instance().setDirty(True)
    monkeypatch.setattr(feature.QMessageBox, "question", lambda *a: asked.append(a[2]) or QMessageBox.StandardButton.Cancel)
    assert not p.start_training() and training_io.active() is None
    assert asked and "未保存の変更" in asked[0]
    monkeypatch.setattr(feature.QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Discard)
    assert p.start_training()
    try:
        assert training_io.active() is not None and not QgsProject.instance().isDirty()
    finally:
        p.end_training()


def test_practice_data_that_cannot_be_made_again_ends_the_practice(plugin, monkeypatch, tmp_path):
    from qgis.PyQt.QtWidgets import QMessageBox

    from mikage.features import training as feature

    p, iface = plugin
    training = _feature(p)
    assert p.start_training()
    session = training_io.active()

    def broken(files, reset=False, cancelled=None):
        raise OSError("使用中のファイル")

    monkeypatch.setattr(training_io, "prepare", broken)
    monkeypatch.setattr(feature.QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Ok)
    assert training.reset_training()
    # Not left practising on a server stopped and files let go: back on the production, said so.
    assert wait_for(lambda: training_io.active() is None and not training._busy)
    assert not session.server.running and p.context.source == settings.production_config_source()[0]
    assert settings.local_gpkg_path() == str(tmp_path / "production.gpkg")
    assert any("練習データの作り直しに失敗したため練習モードを終了" in w.text() for w in iface.bar.items())
    assert training._actions["練習モードを開始"].isEnabled() and not training._actions["練習モードを終了"].isEnabled()


def test_a_practice_that_could_not_start_leaves_nothing_for_the_next_start(plugin, monkeypatch):
    p, iface = plugin
    training = _feature(p)

    def taken(*args, **kwargs):
        raise OSError("ポートを使用できない")

    monkeypatch.setattr(training_io, "start_server", taken)
    # 「判読の練習…」 starts 練習モード first: it does not, and its list is not offered by the next start.
    training.open_exercises()
    assert training_io.active() is None
    assert not training._exercises_after_start and training._trial is None


def test_qgis_stopped_while_practising_puts_back_what_was_kept_aside(tmp_path, monkeypatch, made):
    monkeypatch.setattr(training_io, "folder", lambda: str(tmp_path / "training"))
    QgsSettings().remove("mikage")
    qsettings.set_value(roles_io.KEY, json.dumps(["PLANNER"]))
    qsettings.set_value(training_io.ACTIVE_KEY, "1")
    # (the keys kept aside by their names under the plugin's root)
    qsettings.set_value(training_io.SAVED_KEY, json.dumps({roles_io.KEY: json.dumps(["OBSERVER"]), roles_io.PORTAL_KEY: None}))
    qsettings.set_value(roles_io.PORTAL_KEY, roles_io.WAITING)
    settings.set_config_source(_production_config(tmp_path))
    from mikage import classFactory

    iface = FakeIface()
    p = classFactory(iface)
    p.initGui()
    try:
        assert p.role_keeper.codes == ["OBSERVER"]
        assert qsettings.value(roles_io.PORTAL_KEY, None) is None
        assert qsettings.value(training_io.ACTIVE_KEY, "") == ""
        assert training_io.active() is None
    finally:
        p.unload()
        QgsSettings().remove("mikage")


@pytest.mark.parametrize("plugin", [{"training": False}], indirect=True)
def test_training_false_hides_it(plugin):
    p, iface = plugin
    training = _feature(p)
    assert not any(a.isVisible() for a in training._actions.values())
    assert "練習モード" not in _menu(iface) or not p.allows("練習モードを開始")
    assert not p.start_training()


def test_the_mail_is_shown_not_sent_while_practising(plugin, monkeypatch):
    from dataclasses import replace

    from mikage.core.obs.alerts import LogRow, MailSettings
    from mikage.ui import alert_feed

    p, iface = plugin
    opened, shown = [], []
    monkeypatch.setattr(alert_feed.QDesktopServices, "openUrl", lambda url: opened.append(url) or True)
    monkeypatch.setattr(training_mode.PracticeMail, "exec", lambda self: shown.append(self.body.toPlainText()) or 0)
    assert p.start_training()
    try:
        feed = p.docks["SatObsNotices"].alerts
        config = p.context.config
        config.alert_reports = replace(config.alert_reports, mail=MailSettings(to=["a@x.jp"], subject="【通報】{count}件"))
        feed.rows = {1: LogRow("a", text="船A|停泊", oid=1)}
        feed.mail()
        assert not opened and shown == ["船A|停泊"]
        assert "練習モード" in feed.status.text()
    finally:
        p.end_training()


MASTERS = {
    "signIn": [{"method": "none", "domains": ["production.invalid"]}],
    "satelliteCatalogs": [{"label": "本番衛星", "url": f"{PRODUCTION}/Satellites/FeatureServer/0",
                           "fields": {"name": "SAT_NAME", "tle1": "TLE_LINE1", "tle2": "TLE_LINE2"}}],
    "observationStores": [{"label": "本番観測記録", "url": f"{PRODUCTION}/Obs/FeatureServer/0",
                           "taxonomyTable": f"{PRODUCTION}/Obs/FeatureServer/1"}],
    "glossary": f"{PRODUCTION}/Glossary/FeatureServer/0",
}


@pytest.mark.parametrize("plugin", [MASTERS], indirect=True)
def test_the_masters_only_read_are_the_productions(plugin):
    p, iface = plugin
    assert p.start_training()
    try:
        session = training_io.active()
        assert session.from_production == ("satellites", "taxonomy", "glossary")
        config = p.context.config
        # The production's satellites, classes and glossary, signed in to as in production (its signIn) ...
        assert [c.label for c in config.satellite_catalogs] == ["本番衛星"] and [r.domains for r in config.sign_in] == [("production.invalid",)]
        store = config.observation_stores[0]
        assert store.taxonomy_table.url == f"{PRODUCTION}/Obs/FeatureServer/1"
        assert config.glossary.url == f"{PRODUCTION}/Glossary/FeatureServer/0"
        # ... what is written on the practice server ...
        assert store.url.startswith(session.base) and config.request_stores[0].url.startswith(session.base)
        assert [c.label for c in config.image_catalogs] == ["練習用画像カタログ"]
        # ... as the file written says.
        text = open(session.files.config, encoding="utf-8").read()
        assert f"{PRODUCTION}/Satellites" in text and '"signIn"' in text
        # The production's classes are not edited while practising.
        blocked = [a for a in p.actions if a.text().endswith("（練習モードでは本番の分類体系は読み込みのみ）")]
        assert [a.text().split("（")[0] for a in blocked] == ["分類体系の編集", "分類体系の取り込み…"] and not any(a.isEnabled() for a in blocked)
    finally:
        p.end_training()
    assert not [a for a in p.actions if a.text().endswith("（練習モードでは本番の分類体系は読み込みのみ）")]


@pytest.mark.parametrize("plugin", [dict(MASTERS, training={"fromProduction": False})], indirect=True)
def test_from_production_false_practises_on_the_sample_alone(plugin):
    p, iface = plugin
    assert p.start_training()
    try:
        assert training_io.active().from_production == () and p.context.config.sign_in == []
        config = p.context.config
        assert [c.label for c in config.satellite_catalogs] == ["練習用衛星"]
        assert config.observation_stores[0].taxonomy_table.url.startswith(training_io.active().base)
    finally:
        p.end_training()


CATALOG_FIELDS = {"id": "IMG_ID", "acquired": "ACQ", "source": "PATH"}
CATALOGS = {
    "imageCatalogs": [
        {"label": "本番カタログ", "url": f"{PRODUCTION}/Catalog/FeatureServer/0", "fields": CATALOG_FIELDS},
        {"label": "練習用の画像", "url": f"{PRODUCTION}/TrainingImages/FeatureServer/0", "fields": CATALOG_FIELDS,
         "mode": "training"},
        {"label": "共通の画像", "url": f"{PRODUCTION}/Both/FeatureServer/0", "fields": CATALOG_FIELDS, "mode": "both"},
    ],
    "training": {"fromProduction": False},
    "signIn": [{"method": "none", "domains": ["production.invalid"]}],
}


@pytest.mark.parametrize("plugin", [CATALOGS], indirect=True)
def test_the_production_catalogs_chosen_for_practising_come_after_the_samples(plugin, monkeypatch):
    """imageCatalogs[].mode (tsudo 2026-11-23): 練習モードだけ・両方 shown while practising (read only), whatever fromProduction says."""
    p, iface = plugin
    assert [c.label for c in p.context.config.image_catalogs] == ["本番カタログ", "共通の画像"]
    assert p.start_training()
    try:
        session = training_io.active()
        config = p.context.config
        assert [c.label for c in config.image_catalogs] == ["練習用画像カタログ", "練習用の画像", "共通の画像"]
        assert config.image_catalogs[0].url.startswith(session.base) and [r.domains for r in config.sign_in] == [("production.invalid",)]
        assert config.practice_catalogs == []
        # Never written to the practice's settings file (nor the production's signIn).
        text = open(session.files.config, encoding="utf-8").read()
        assert "TrainingImages" not in text and "production.invalid" not in text
        dock = p.docks["SatObsImageCatalog"]
        # (「すべてのカタログ」 last while practising: the sample first, as the tutorial has it.)
        assert [dock.catalog_box.itemText(i) for i in range(dock.catalog_box.count())] == [
            "練習用画像カタログ", "練習用の画像", "共通の画像", "すべてのカタログ"]
        assert dock.catalog_box.currentIndex() == 0
        assert any("画像カタログ 2 件は本番から読み込み（読み込みのみ）" in s for s in _said(iface)), _said(iface)
    finally:
        p.end_training()
    assert [c.label for c in p.context.config.image_catalogs] == ["本番カタログ", "共通の画像"]


PRACTICE = "https://practice.invalid/arcgis/rest/services"
ASSEMBLED = {
    "imageCatalogs": [{"label": "本番カタログ", "url": f"{PRODUCTION}/Catalog/FeatureServer/0", "fields": CATALOG_FIELDS},
                      {"label": "共通の画像", "url": f"{PRODUCTION}/Both/FeatureServer/0", "fields": CATALOG_FIELDS, "mode": "both"}],
    "satelliteCatalogs": [{"label": "本番衛星", "url": f"{PRODUCTION}/Masters/FeatureServer/0",
                           "fields": {"name": "SAT_NAME", "tle1": "TLE_LINE1", "tle2": "TLE_LINE2"}}],
    "observationStores": [{"label": "観測記録", "url": f"{PRODUCTION}/MIKAGE/FeatureServer/0",
                           "taxonomyTable": f"{PRODUCTION}/Masters/FeatureServer/1"}],
    "requestStores": [{"label": "撮像依頼", "url": f"{PRODUCTION}/MIKAGE/FeatureServer/1"}],
    "signIn": [{"method": "none", "domains": ["production.invalid", "practice.invalid"]}],
    "training": {"services": {f"{PRODUCTION}/MIKAGE/FeatureServer": f"{PRACTICE}/MIKAGE_TRAINING/FeatureServer"},
                 "exercises": {"exercises": f"{PRODUCTION}/MIKAGE/FeatureServer/29", "answers": f"{PRODUCTION}/MIKAGE/FeatureServer/30",
                               "results": f"{PRODUCTION}/MIKAGE/FeatureServer/31"}},
}


@pytest.mark.parametrize("plugin", [ASSEMBLED], indirect=True)
def test_the_practice_settings_are_assembled_from_the_productions_and_its_tables_not_written(plugin, monkeypatch):
    """training.services (tsudo 2026-12-16): the production's settings on the practice services, assembled at each start."""
    import threading

    from mikage.core.esri import EsriError
    from mikage.qgis_io import network

    p, iface = plugin
    training = _feature(p)
    assert training.settings.assembled and not training.settings.builtin
    texts = []
    exec_before = training_mode.StartDialog.exec
    monkeypatch.setattr(training_mode.StartDialog, "exec", lambda self: texts.append(self.findChildren(training_mode.QLabel)[1].text())
                        or exec_before(self))
    assert p.start_training()
    try:
        session = training_io.active()
        assert session.server is None and session.assembled is not None and p.context.source == session.files.config
        config = p.context.config
        # Written on the practice services; read on the production's (not named).
        store = config.observation_stores[0]
        assert store.url == f"{PRACTICE}/MIKAGE_TRAINING/FeatureServer/0"
        assert config.request_stores[0].url == f"{PRACTICE}/MIKAGE_TRAINING/FeatureServer/1"
        assert store.taxonomy_table.url == f"{PRODUCTION}/Masters/FeatureServer/1"
        assert [c.label for c in config.satellite_catalogs] == ["本番衛星"]
        # The production's only: not there; the catalogs by their mode.
        assert config.role_groups is None and [c.label for c in config.image_catalogs] == ["共通の画像"]
        with open(session.files.config, encoding="utf-8") as f:
            text = f.read()
        assert text.startswith("// 練習モードの設定ファイル") and "練習用のサービスに置き換えた URL: 2 件" in text
        assert any("練習用に置き換えた URL 2 件、本番のまま読み込むサービス 1 件" in s for s in _said(iface)), _said(iface)
        assert any("置き換えていない本番の表は読み込みのみ" in t for t in texts), texts
        # The production's tables are not written while practising: but 判読の練習's results'.
        with pytest.raises(EsriError) as refused:
            network._guarded(f"{PRODUCTION}/Masters/FeatureServer/1/applyEdits")
        assert refused.value.code == "E706"
        network._guarded(f"{PRACTICE}/MIKAGE_TRAINING/FeatureServer/0/applyEdits")
        network._guarded(f"{PRODUCTION}/MIKAGE/FeatureServer/31/applyEdits")
        network._guarded(f"{PRODUCTION}/Masters/FeatureServer/1/query")
        # ... on the plugin's own way to the server.
        caught = []
        url = f"{PRODUCTION}/MIKAGE/FeatureServer/3/applyEdits"
        worker = threading.Thread(target=lambda: _send_catching(network.qgis_transport(), url, caught))
        worker.start()
        worker.join(30)
        assert [getattr(e, "code", None) for e in caught] == ["E706"]
        assert not training._actions["練習データを初期化…"].isEnabled()
    finally:
        p.end_training()
    assert network._edit_guard is None
    assert p.context.config.observation_stores[0].url == f"{PRODUCTION}/MIKAGE/FeatureServer/0"


def _send_catching(send, url, caught) -> None:
    try:
        send(url, {"f": "json"})
    except Exception as error:  # noqa: BLE001 (what the test looks at)
        caught.append(error)
