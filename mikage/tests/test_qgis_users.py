"""
利用者の表 in QGIS (tsudo 2026-12-09, qgis_io/users_io.py): the 主たるチーム (chosen in 「担当と個人設定」 among one's teams)
and the 記録者名, each kept in the profile and in the person's row of the settings file's `users` (read once on each
start, sent again when the table did not take it); the start of a 管理番号リスト's チーム.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402

from mikage.core.area_lists import PERSONAL, TEAM, new_list  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.qgis_io import settings, users_io  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.users_io import load_person, recorder_keeper_of, team_keeper_of  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui.area_list_dialog import ListForm  # noqa: E402

REST = "https://example.com/arcgis/rest/services"
USERS_URL, REQUESTS, GROUPS = f"{REST}/MIKAGE/FeatureServer/54", f"{REST}/Requests/FeatureServer/0", f"{REST}/Requests/FeatureServer/2"
S, I, F = "esriFieldTypeString", "esriFieldTypeInteger", "esriFieldTypeSmallInteger"


@pytest.fixture(autouse=True)
def clean():
    QgsSettings().remove("mikage")
    settings.set_config_source("")
    yield
    QgsSettings().remove("mikage")
    settings.set_config_source("")


@pytest.fixture
def world(tmp_path, monkeypatch):
    """`users` and the teams table in a fake Esri; tsudo is in 第2課 and 総務."""
    monkeypatch.setenv("USERNAME", "tsudo")
    fake = FakeEsri()
    table = fake.add_layer(USERS_URL, FakeLayer({"USER_NAME": S, "PRIMARY_TEAM": S, "RECORDER_NAME": S}, ""))
    fake.add_layer(REQUESTS, FakeLayer({"REQ_ID": S, "REQ_NAME": S}, "esriGeometryPolygon"))
    groups = fake.add_layer(GROUPS, FakeLayer({"GROUP_NAME": S, "MEMBERS": S, "SORT_ORDER": I, "ACTIVE": F}, None))
    groups.add({"GROUP_NAME": "第1課", "MEMBERS": "sato", "SORT_ORDER": 1, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "第2課", "MEMBERS": "tsudo, sato", "SORT_ORDER": 2, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "総務", "MEMBERS": "TSUDO", "SORT_ORDER": 3, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "旧体制", "MEMBERS": "tsudo", "SORT_ORDER": 9, "ACTIVE": 0})
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"users": USERS_URL, "requestStores": [{"label": "撮像依頼", "url": REQUESTS, "groups": GROUPS}]},
                               ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    QgsProject.instance().removeAllMapLayers()
    return fake, table


def start():
    from mikage import classFactory

    p = classFactory(FakeIface())
    p.initGui()
    return p


def choices(page):
    return [page.team.itemText(i) for i in range(page.team.count())]


def test_the_primary_team_is_chosen_among_ones_teams_and_kept_in_the_table(world):
    fake, table = world
    table.add({"USER_NAME": "TSUDO", "PRIMARY_TEAM": "総務", "RECORDER_NAME": "津藤"})
    table.add({"USER_NAME": "sato", "PRIMARY_TEAM": "第1課"})
    p = start()
    try:
        assert p.api.problems == [], p.api.problems
        keeper = team_keeper_of(p.context)
        assert keeper.load()
        assert wait_for(lambda: keeper.primary == "総務")
        page = p.open_first_setup()
        # One's teams in use (not 第1課, not the stopped 旧体制), the table's choice shown.
        assert wait_for(lambda: page.team.isEnabled())
        assert choices(page) == ["（指定しない）", "第2課", "総務"] and page.chosen_team() == "総務"
        assert "どの PC でも同じ" in page.team_note.text()
        page.team.setCurrentIndex(page.team.findData("第2課"))
        page.relayout.setChecked(False)
        page.accept()
        assert keeper.primary == "第2課"
        assert wait_for(lambda: not keeper.busy and not users_io.pending())
        rows = sorted((r["attributes"]["USER_NAME"], r["attributes"]["PRIMARY_TEAM"], r["attributes"].get("RECORDER_NAME"))
                      for r in table.rows)
        assert rows == [("TSUDO", "第2課", "津藤"), ("sato", "第1課", None)]
        # 「決めない」: the team emptied, the row (and its 記録者名) kept.
        page = p.open_first_setup()
        assert wait_for(lambda: page.team.isEnabled())
        page.team.setCurrentIndex(0)
        page.relayout.setChecked(False)
        page.accept()
        assert wait_for(lambda: not keeper.busy and not users_io.pending())
        rows = sorted((r["attributes"]["USER_NAME"], r["attributes"]["PRIMARY_TEAM"], r["attributes"].get("RECORDER_NAME"))
                      for r in table.rows)
        assert rows == [("TSUDO", None, "津藤"), ("sato", "第1課", None)] and keeper.primary == ""
    finally:
        p.unload()


def test_a_choice_the_table_did_not_take_is_sent_on_the_next_start(world):
    fake, table = world
    gone = fake.layers.pop(USERS_URL)
    p = start()
    said = []
    keeper = team_keeper_of(p.context)
    keeper.said.connect(said.append)
    try:
        keeper.choose("総務")
        assert wait_for(lambda: said)
        assert "主たるチームの保存に失敗" in said[0] and users_io.pending() and keeper.primary == "総務"
        assert "未送信" in keeper.where_kept()
    finally:
        p.unload()
    fake.layers[USERS_URL] = gone
    p = start()
    try:
        keeper = team_keeper_of(p.context)
        assert keeper.load()
        assert wait_for(lambda: not users_io.pending() and not keeper.busy)
        assert [(r["attributes"]["USER_NAME"], r["attributes"]["PRIMARY_TEAM"]) for r in table.rows] == [("tsudo", "総務")]
    finally:
        p.unload()


def test_the_recorder_name_follows_the_person_to_any_pc(world):
    fake, table = world
    table.add({"USER_NAME": "tsudo", "PRIMARY_TEAM": "総務", "RECORDER_NAME": "津藤 太郎"})
    p = start()
    try:
        # The row read once at the start: both items in use.
        assert load_person(p.context)
        recorder, team = recorder_keeper_of(p.context), team_keeper_of(p.context)
        assert wait_for(lambda: settings.recorder_setting() == "津藤 太郎" and team.primary == "総務")
        assert settings.recorder_shown() == "津藤 太郎"
        # Typed in 「担当と個人設定」: the profile at once, then the row (its team kept).
        page = p.open_first_setup()
        assert page.recorder.text() == "津藤 太郎"
        assert "どの PC でも同じ記録者名" in page.recorder.toolTip()
        page.recorder.setText("津藤")
        page.relayout.setChecked(False)
        page.accept()
        assert settings.recorder_setting() == "津藤"
        assert wait_for(lambda: not recorder.busy and not recorder.pending())
        assert [(r["attributes"]["PRIMARY_TEAM"], r["attributes"]["RECORDER_NAME"]) for r in table.rows] == [("総務", "津藤")]
        # The user name itself: kept as none typed (the row's value emptied).
        recorder.choose("tsudo")
        assert wait_for(lambda: not recorder.busy and not recorder.pending())
        assert settings.recorder_setting() == "" and table.rows[0]["attributes"]["RECORDER_NAME"] is None
    finally:
        p.unload()


def test_a_recorder_name_typed_while_the_table_is_away_is_sent_later(world):
    fake, table = world
    table.add({"USER_NAME": "tsudo", "RECORDER_NAME": "前の名前"})
    gone = fake.layers.pop(USERS_URL)
    p = start()
    said = []
    recorder = recorder_keeper_of(p.context)
    recorder.said.connect(said.append)
    try:
        recorder.choose("新しい名前")
        assert wait_for(lambda: said)
        assert "記録者名の保存に失敗" in said[0] and recorder.pending() and settings.recorder_setting() == "新しい名前"
    finally:
        p.unload()
    fake.layers[USERS_URL] = gone
    p = start()
    try:
        # The start: what waits is sent (not overwritten by the table's).
        assert load_person(p.context)
        recorder = recorder_keeper_of(p.context)
        assert wait_for(lambda: not recorder.pending() and not recorder.busy)
        assert table.rows[0]["attributes"]["RECORDER_NAME"] == "新しい名前" and settings.recorder_setting() == "新しい名前"
    finally:
        p.unload()


def test_without_the_tables(tmp_path, monkeypatch):
    p = start()
    try:
        keeper = team_keeper_of(p.context)
        assert not keeper.load() and not load_person(p.context)
        assert keeper.where_kept().startswith("この PC だけに保存")
        recorder_keeper_of(p.context).choose("鈴木")
        assert settings.recorder_setting() == "鈴木" and recorder_keeper_of(p.context).where_kept() == "この PC だけに保存"
        page = p.open_first_setup()
        # No teams table: nothing to choose.
        assert not page.team.isEnabled() and "チームの表が未設定" in page.team_note.text()
        page.reject()
    finally:
        p.unload()


def test_a_list_shared_with_a_team_starts_with_the_primary_team():
    users_io.store("第2班")
    form = ListForm(new_list("", "tsudo", PERSONAL), ["第1班", "第2班"], True, True, lambda _l: [], "新しい管理番号リスト")
    form.share.setCurrentIndex(form.share.findData(TEAM))
    assert form.value().team == "第2班"
    # A list already shared with a team keeps it.
    form = ListForm(new_list("", "tsudo", TEAM, team="第1班"), ["第1班", "第2班"], True, True, lambda _l: [], "編集")
    assert form.value().team == "第1班"
    form.close()
