"""
主たるチーム in QGIS (tsudo 2026-12-09, qgis_io/user_teams_io.py): chosen in 「担当と個人設定」 among one's teams, kept in
the profile and in the settings file's `userTeams` under the user name (read on each start, sent again when the
table did not take it), the start of a 管理番号リスト's チーム.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402

from mikage.core.area_lists import PERSONAL, TEAM, new_list  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.qgis_io import settings, user_teams_io  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.qgis_io.user_teams_io import team_keeper_of  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui.area_list_dialog import ListForm  # noqa: E402

REST = "https://example.com/arcgis/rest/services"
TEAMS_URL, REQUESTS, GROUPS = f"{REST}/MIKAGE/FeatureServer/54", f"{REST}/Requests/FeatureServer/0", f"{REST}/Requests/FeatureServer/2"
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
    """`userTeams` and the teams table in a fake Esri; tsudo is in 第2課 and 総務."""
    monkeypatch.setenv("USERNAME", "tsudo")
    fake = FakeEsri()
    table = fake.add_layer(TEAMS_URL, FakeLayer({"USER_NAME": S, "TEAM_NAME": S}, ""))
    fake.add_layer(REQUESTS, FakeLayer({"REQ_ID": S, "REQ_NAME": S}, "esriGeometryPolygon"))
    groups = fake.add_layer(GROUPS, FakeLayer({"GROUP_NAME": S, "MEMBERS": S, "SORT_ORDER": I, "ACTIVE": F}, None))
    groups.add({"GROUP_NAME": "第1課", "MEMBERS": "sato", "SORT_ORDER": 1, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "第2課", "MEMBERS": "tsudo, sato", "SORT_ORDER": 2, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "総務", "MEMBERS": "TSUDO", "SORT_ORDER": 3, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "旧体制", "MEMBERS": "tsudo", "SORT_ORDER": 9, "ACTIVE": 0})
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"userTeams": TEAMS_URL, "requestStores": [{"label": "撮像依頼", "url": REQUESTS, "groups": GROUPS}]},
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
    table.add({"USER_NAME": "TSUDO", "TEAM_NAME": "総務"})
    table.add({"USER_NAME": "sato", "TEAM_NAME": "第1課"})
    p = start()
    try:
        assert p.api.problems == [], p.api.problems
        keeper = team_keeper_of(p.context)
        assert keeper.load()
        assert wait_for(lambda: keeper.primary == "総務")
        page = p.open_first_setup()
        # One's teams in use (not 第1課, not the stopped 旧体制), the table's choice shown.
        assert wait_for(lambda: page.team.isEnabled())
        assert choices(page) == ["（決めない）", "第2課", "総務"] and page.chosen_team() == "総務"
        assert "どの PC でも同じ" in page.team_note.text()
        page.team.setCurrentIndex(page.team.findData("第2課"))
        page.relayout.setChecked(False)
        page.accept()
        assert keeper.primary == "第2課"
        assert wait_for(lambda: not keeper.busy and not user_teams_io.pending())
        rows = sorted((r["attributes"]["USER_NAME"], r["attributes"]["TEAM_NAME"]) for r in table.rows)
        assert rows == [("TSUDO", "第2課"), ("sato", "第1課")]
        # 「決めない」: one's row deleted.
        page = p.open_first_setup()
        assert wait_for(lambda: page.team.isEnabled())
        page.team.setCurrentIndex(0)
        page.relayout.setChecked(False)
        page.accept()
        assert wait_for(lambda: not keeper.busy and not user_teams_io.pending())
        assert [r["attributes"]["USER_NAME"] for r in table.rows] == ["sato"] and keeper.primary == ""
    finally:
        p.unload()


def test_a_choice_the_table_did_not_take_is_sent_on_the_next_start(world):
    fake, table = world
    gone = fake.layers.pop(TEAMS_URL)
    p = start()
    said = []
    keeper = team_keeper_of(p.context)
    keeper.said.connect(said.append)
    try:
        keeper.choose("総務")
        assert wait_for(lambda: said)
        assert "主たるチームの保存に失敗" in said[0] and user_teams_io.pending() and keeper.primary == "総務"
        assert "未送信" in keeper.where_kept()
    finally:
        p.unload()
    fake.layers[TEAMS_URL] = gone
    p = start()
    try:
        keeper = team_keeper_of(p.context)
        assert keeper.load()
        assert wait_for(lambda: not user_teams_io.pending() and not keeper.busy)
        assert [(r["attributes"]["USER_NAME"], r["attributes"]["TEAM_NAME"]) for r in table.rows] == [("tsudo", "総務")]
    finally:
        p.unload()


def test_without_the_tables(tmp_path, monkeypatch):
    p = start()
    try:
        keeper = team_keeper_of(p.context)
        assert not keeper.load()
        assert keeper.where_kept().startswith("この PC だけに保存")
        page = p.open_first_setup()
        # No teams table: nothing to choose.
        assert not page.team.isEnabled() and "チームの表が未設定" in page.team_note.text()
        page.reject()
    finally:
        p.unload()


def test_a_list_shared_with_a_team_starts_with_the_primary_team():
    user_teams_io.store("第2班")
    form = ListForm(new_list("", "tsudo", PERSONAL), ["第1班", "第2班"], True, True, lambda _l: [], "新しい管理番号リスト")
    form.share.setCurrentIndex(form.share.findData(TEAM))
    assert form.value().team == "第2班"
    # A list already shared with a team keeps it.
    form = ListForm(new_list("", "tsudo", TEAM, team="第1班"), ["第1班", "第2班"], True, True, lambda _l: [], "編集")
    assert form.value().team == "第1班"
    form.close()
