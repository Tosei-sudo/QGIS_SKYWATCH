"""
担当と使用できる機能 in QGIS (tsudo, 2026-11-15): the roles each person ticks
(as many as they like) decide the menu entries, toolbar buttons, docks, the
docks' buttons, keys and Processing tools shown; kept as the groups the person
joins on the ArcGIS portal (the settings file's `roleGroups`, 2026-12-24).
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsApplication, QgsProject, QgsSettings  # noqa: E402

from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.core import portal_groups  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.qgis_io import roles_io, settings  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.fake_portal import PORTAL, SETTINGS, FakePortal  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui.settings_dialog import SettingsDialog  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402

USERS = "https://example.com/arcgis/rest/services/MIKAGE/FeatureServer/54"
S = "esriFieldTypeString"
ADMIN_ENTRIES = ("接続と表の点検…", "監査ログ…", "機能の使われ方…", "Python API リファレンス…", "サーバー処理…")


@pytest.fixture(autouse=True)
def clean():
    QgsSettings().remove("mikage")
    settings.set_config_source("")
    portal_groups.forget()
    yield
    QgsSettings().remove("mikage")
    settings.set_config_source("")
    portal_groups.forget()


def start(iface=None):
    from mikage import classFactory

    p = classFactory(iface or FakeIface())
    p.initGui()
    return p


@pytest.fixture
def plugin():
    p = start()
    yield p
    p.unload()


@pytest.fixture
def portal(tmp_path, monkeypatch):
    """A settings file with `roleGroups` and `users`: the groups on a fake portal, the table (`portal.people`) in a fake Esri."""
    monkeypatch.setenv("USERNAME", "tsudo")
    fake = FakeEsri()
    portal = FakePortal(other=fake)
    portal.people = fake.add_layer(USERS, FakeLayer({n: S for n in ("USER_NAME", "PRIMARY_TEAM", "RECORDER_NAME")}, ""))
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**SETTINGS, "users": USERS}), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(portal))
    QgsProject.instance().removeAllMapLayers()
    return portal


def visible(p, text):
    return p._entries_in_menu_order()[text].isVisible()


def choose(p, *codes):
    p.role_keeper.choose(list(codes))
    APP.processEvents()


def algorithms(p):
    return {a.name() for a in QgsApplication.processingRegistry().providerById(p.provider.id()).algorithms()}


def test_without_a_role_everything_but_the_administrators(plugin):
    p = plugin
    assert p.role_keeper.codes == []
    assert [t for t in ADMIN_ENTRIES if visible(p, t)] == []
    assert visible(p, "撮像計画ファイル出力") and visible(p, "観測記録") and visible(p, "画像カタログ")
    assert visible(p, "担当と個人設定…") and visible(p, "設定…") and visible(p, "使い方（ヘルプ）…")
    # The administrators' Processing tools are not there either (サーバー処理 has none here); the others are.
    assert {"train_detector", "make_dataset"} <= algorithms(p)
    choose(p, "ADMIN")
    assert all(visible(p, t) for t in ADMIN_ENTRIES)
    # 管理者 alone: none of the others' features (tick them too).
    assert not visible(p, "観測記録") and not visible(p, "撮像計画ファイル出力")


def test_the_person_who_asks_sees_no_plan_files_nor_records(plugin):
    p = plugin
    observations, requests, schedule = p.docks["SatObsObservations"], p.docks["SatObsRequests"], p.docks["SatObsSchedule"]
    observations.show()
    requests.show()
    schedule.show()
    choose(p, "REQUESTER")
    # Menu entries and a submenu with nothing left in it.
    assert visible(p, "撮像依頼") and visible(p, "撮像予定") and not visible(p, "撮像計画ファイル出力") and not visible(p, "年間撮像上限…")
    assert not visible(p, "観測記録") and not visible(p, "通報文の作成…")
    menus = {m.title(): m for m in p._submenus}
    # 移動体 (画像) and ダッシュボード (解析・処理) moved out of 観測記録 (2026-11-28): no 観測記録 menu for this role.
    assert menus["撮像依頼"].menuAction().isVisible() and not menus["観測記録"].menuAction().isVisible()
    assert menus["画像"].menuAction().isVisible() and menus["解析・処理"].menuAction().isVisible()
    # 基礎情報 (2026-12-01) stays: 地名・建物・組織 are everyone's, the classes the recorders' only.
    assert menus["基礎情報"].menuAction().isVisible() and visible(p, "地名・共有の関心地域") and visible(p, "建物")
    assert not visible(p, "分類体系の編集") and not visible(p, "分類体系の取り込み…")
    # The records' dock put away, and kept away (QGIS's own Panels menu, a layout).
    assert not observations.isVisible()
    observations.show()
    APP.processEvents()
    assert wait_for(lambda: not observations.isVisible())
    assert "SatObsObservations" not in p.allowed_docks() and "SatObsRequests" in p.allowed_docks()
    # The keys of the records do nothing.
    assert not p.shortcuts.actions["ShowObservations"].isEnabled() and p.shortcuts.actions["ShowCatalog"].isEnabled()
    # In the docks: asking, yes; answering (採否), no.
    assert requests.new_button.isVisibleTo(requests) and requests.edit_button.isVisibleTo(requests)
    assert not schedule.adopt_button.isVisibleTo(schedule) and not schedule.import_button.isVisibleTo(schedule)
    assert schedule.denied("schedule.answer") and "撮像計画の担当" in schedule.status.text()
    # The planner too: the answers and the files come back.
    choose(p, "REQUESTER", "PLANNER")
    assert visible(p, "撮像計画ファイル出力") and schedule.adopt_button.isVisibleTo(schedule)
    assert not schedule.denied("schedule.answer")


def test_the_observer_does_not_ask_and_the_trainer_does_not_record(plugin):
    p = plugin
    requests, obs = p.docks["SatObsRequests"], p.docks["SatObsObservations"]
    choose(p, "OBSERVER")
    assert not requests.new_button.isVisibleTo(requests) and not wanted(requests.delete_button)
    assert wanted(obs.record_button) and wanted(obs.output_box) and not obs.looks_only
    assert not visible(p, "AI 学習（物体検出）…") and "train_detector" not in algorithms(p)
    choose(p, "TRAINER")
    assert visible(p, "AI 学習（物体検出）…") and "train_detector" in algorithms(p)
    # The records and the AI results are looked at in 観測記録, nothing recorded there (tsudo 2026-12-24).
    assert visible(p, "観測記録") and not visible(p, "観測記録の一括取り込み…") and not visible(p, "分類体系の編集")
    assert obs.looks_only and not wanted(obs.record_button) and not wanted(obs.output_box)
    assert not p.shortcuts.actions["ToggleRecording"].isEnabled() and p.shortcuts.actions["ShowObservations"].isEnabled()


def test_the_settings_file_is_changed_by_the_administrators_only(plugin, tmp_path, monkeypatch):
    p = plugin
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    # Choosing the first one: anyone.
    dialog = SettingsDialog(p.context, p.iface.mainWindow(), may_change_source=False)
    assert not dialog.source.isReadOnly()
    dialog.deleteLater()
    settings.set_config_source(str(path))
    dialog = SettingsDialog(p.context, p.iface.mainWindow(), may_change_source=False)
    assert dialog.source.isReadOnly() and "管理者" in dialog.source.toolTip()
    dialog.deleteLater()
    dialog = SettingsDialog(p.context, p.iface.mainWindow(), may_change_source=True)
    # Tabs 基本・控えと消去・接続 (tsudo 2026-12-01, 同時に出る UI を減らす): the settings file on 基本 for 管理者.
    tabs = dialog.tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["基本", "控えと消去", "接続"] and tabs.currentIndex() == 0
    assert tabs.widget(0).isAncestorOf(dialog.source) and tabs.widget(2).isAncestorOf(dialog.services)
    assert tabs.widget(1).isAncestorOf(dialog.clear_cache)
    dialog.deleteLater()
    # Another role than 管理者 (tsudo 2026-11-28): the settings file, the connections and the problems on 「管理者向け」.
    dialog = SettingsDialog(p.context, p.iface.mainWindow(), may_change_source=False, admin_rows=False)
    tabs = dialog.tabs
    page = tabs.widget(dialog.admin_tab)
    assert tabs.tabText(dialog.admin_tab) == "管理者向け" and tabs.currentIndex() == 0
    assert page.isAncestorOf(dialog.source) and page.isAncestorOf(dialog.services) and not page.isAncestorOf(dialog.recorder)
    dialog.deleteLater()
    # Problems in the settings file (the message bar's 設定…): shown, their tab in front and counting them.
    monkeypatch.setattr(p.context, "problems", ["satellites: 読めない"])
    dialog = SettingsDialog(p.context, p.iface.mainWindow(), may_change_source=False, admin_rows=False)
    assert dialog.tabs.currentIndex() == dialog.admin_tab and dialog.problems.count() == 1
    assert dialog.tabs.tabText(dialog.admin_tab) == "管理者向け（問題 1）"
    dialog.deleteLater()


def test_a_menu_entry_run_another_way_says_whose_it_is(plugin, monkeypatch):
    p = plugin
    told = []
    monkeypatch.setattr(p.iface.messageBar(), "pushInfo", lambda title, text: told.append((title, text)))
    choose(p, "OBSERVER")
    assert not p.run_menu_entry("撮像計画ファイル出力")
    assert told == [("撮像計画ファイル出力", "担当「撮像計画の担当」の機能（メニュー「担当と個人設定…」で担当を選択すると使用可能）")]


def settled(p):
    return wait_for(lambda: not p.role_keeper.busy and not p.role_keeper.waiting)


def test_the_roles_are_the_groups_the_person_joins(portal):
    portal.put("OBSERVER")
    p = start()
    try:
        assert p.api.problems == [], p.api.problems
        # Read from the portal (a read ahead after QGIS has started; here at once).
        assert p.role_keeper.load()
        assert wait_for(lambda: p.role_keeper.names == ["観測記録の担当"])
        assert not visible(p, "撮像計画ファイル出力") and roles_io.stored_codes() == ["OBSERVER"]
        # Ticked on the page: in use at once, then its group joined.
        page = p.open_first_setup()
        assert page.chosen_roles() == ["観測記録の担当"]
        assert page.where.text() == "「tsudo@CORP」さんとして、担当ごとのポータルのグループに参加（どの PC でも同じ担当）"
        page.role_checks["撮像計画の担当"].setChecked(True)
        page.relayout.setChecked(False)
        page.accept()
        assert visible(p, "撮像計画ファイル出力")
        assert settled(p) and portal.edits == ["join g-planner"] and portal.roles() == ["PLANNER", "OBSERVER"]
        # The person's row in 利用者 (offered as a member of a team), once.
        assert [r["attributes"]["USER_NAME"] for r in portal.people.rows] == ["tsudo"]
        # Unticked: the group left.
        choose(p, "OBSERVER")
        assert settled(p) and portal.roles() == ["OBSERVER"] and len(portal.people.rows) == 1
        # A manager changes the person's groups on the portal: the next read uses them.
        portal.put("OBSERVER", "ADMIN")
        assert p.role_keeper.load()
        assert wait_for(lambda: p.role_keeper.codes == ["OBSERVER", "ADMIN"])
        assert visible(p, "監査ログ…") and not visible(p, "撮像計画ファイル出力")
    finally:
        p.unload()


def test_the_roles_chosen_before_the_groups_are_joined_on_the_first_start(portal):
    roles_io.store_codes(["PLANNER", "ADMIN"])
    portal.put("OBSERVER")  # put there by a manager beforehand: kept
    p = start()
    try:
        assert p.role_keeper.waiting and p.role_keeper.load() and settled(p)
        assert portal.edits == ["join g-planner", "join g-admin"]
        assert p.role_keeper.codes == ["PLANNER", "OBSERVER", "ADMIN"] and roles_io.sent_to() == PORTAL
        # From then on the portal's are used, also when none is left.
        portal.put()
        assert p.role_keeper.load() and wait_for(lambda: p.role_keeper.codes == [])
        assert portal.edits == ["join g-planner", "join g-admin"]
    finally:
        p.unload()


def test_a_choice_the_portal_did_not_take_is_sent_on_the_next_start(portal):
    portal.put("OBSERVER")
    portal.down = True
    p = start()
    said = []
    p.role_keeper.said.connect(said.append)
    try:
        choose(p, "PLANNER")
        assert wait_for(lambda: said)
        assert "担当のグループへの参加に失敗" in said[0] and p.role_keeper.waiting
        # Still in use here.
        assert p.role_keeper.codes == ["PLANNER"] and visible(p, "撮像計画ファイル出力")
        assert "未送信" in p.open_first_setup().where.text()
        p.setup_dialog.reject()
    finally:
        p.unload()
    # Next start, the portal back: what is waiting is sent (the group no longer chosen left) instead of reading.
    portal.down = False
    p = start()
    try:
        assert p.role_keeper.codes == ["PLANNER"]
        assert p.role_keeper.load() and settled(p)
        assert portal.roles() == ["PLANNER"]
    finally:
        p.unload()


def test_chosen_again_before_the_first_was_sent_the_last_choice_stays(portal):
    p = start()
    try:
        p.role_keeper.choose(["PLANNER", "ADMIN"])
        p.role_keeper.choose(["OBSERVER"])
        assert settled(p) and not p.role_keeper.busy
        assert portal.roles() == p.role_keeper.codes == ["OBSERVER"] == roles_io.stored_codes()
    finally:
        p.unload()


def test_a_group_that_refuses_takes_the_role_back_and_says_why(portal):
    portal.invited = {"g-admin"}
    p = start()
    said = []
    p.role_keeper.said.connect(said.append)
    try:
        choose(p, "PLANNER", "ADMIN")
        assert settled(p) and p.role_keeper.codes == ["PLANNER"] and not visible(p, "監査ログ…")
        assert said == ["「管理者」のグループに参加不可: 使用権限なし［E202］"]
    finally:
        p.unload()


def test_practising_joins_no_group(portal, monkeypatch):
    p = start()
    try:
        monkeypatch.setattr(roles_io.training_io, "active", lambda: object())
        choose(p, "TRAINER")
        assert p.role_keeper.codes == ["TRAINER"] and not p.role_keeper.load() and portal.edits == []
    finally:
        monkeypatch.undo()
        p.unload()


def test_without_the_groups_the_choice_stays_on_this_pc(plugin):
    p = plugin
    assert not p.role_keeper.load()  # nothing to read
    choose(p, "INTERPRETER")
    assert roles_io.stored_codes() == ["INTERPRETER"] and not p.role_keeper.waiting
    assert p.role_keeper.where_kept().startswith("この PC のみに保存")
