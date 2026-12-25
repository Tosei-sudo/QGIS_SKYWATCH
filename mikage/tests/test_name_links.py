"""
Rows that point at a team (or a 年間撮像上限, a 結合ルール, a ジオフェンス) by its ID (core/name_links.py, tsudo 2026-12-25「ミカゲで管理するデータは全て識別符号があるべき」):
read with the name the team has now, written with the ID of the name given, by names where there is no ID; a new name carried
to whatever points at the team; the logs keep the name they were written with.
"""
from __future__ import annotations

import pytest

from mikage.core import config_links, name_links
from mikage.core.area_lists import load_lists, new_list, save_list
from mikage.core.config import parse_config
from mikage.core.dashboard_sharing import EDIT, Member, members_of, rename_team
from mikage.core.esri import EsriClient, EsriError
from mikage.core.plan.names import load_satellite_names
from mikage.core.plan.outages import Outage, load_outages, save_outage
from mikage.core.request.groups import RequestGroup, group_counts, load_groups, save_group
from mikage.core.request.repository import RequestRepository
from mikage.core.users import load_user, save_user
from mikage.tests.fake_esri import FakeEsri, FakeLayer

S = "https://example.com/arcgis/rest/services/M/FeatureServer/"
CONFIG = {
    "requestStores": [{"label": "撮像依頼", "url": S + "4", "history": S + "5", "groups": S + "21", "shots": S + "22", "quotas": S + "30",
                       "quotaShares": S + "50", "quotaShareLog": S + "51", "approvals": S + "40"}],
    "namedAreas": {"url": S + "11", "lists": S + "38", "listItems": S + "39"},
    "users": S + "41", "dashboards": S + "48", "imageJoinRules": S + "46",
    "alertReports": {"rules": S + "7", "geofences": S + "8", "table": S + "9", "formats": [{"name": "既定", "fields": ["kind"]}]},
}
TEXT = "esriFieldTypeString"


@pytest.fixture
def config():
    c, problems = parse_config(CONFIG)
    assert not problems
    config_links.use(c)
    return c


@pytest.fixture
def server(config):
    """Every table that points at a team, two teams (第2班 under 第1班), nothing else in them."""
    fake = FakeEsri()
    store = config.request_stores[0]
    for url, fields in ((store.url, store.fields), (store.history, store.history_fields), (store.shots, store.shot_fields),
                        (store.approvals, store.approval_fields), (store.quota_shares, store.quota_share_fields),
                        (store.quota_log, store.quota_log_fields), (config.named_areas.areas.url, config.named_areas.areas.fields),
                        (config.named_areas.lists.lists.url, config.named_areas.lists.lists.fields),
                        (config.named_areas.lists.items.url, config.named_areas.lists.items.fields),
                        (config.users.url, config.users.fields), (config.dashboards.url, config.dashboards.fields),
                        (store.quotas, store.quota_fields), (config.image_join_rules.url, config.image_join_rules.fields),
                        (config.alert_reports.rules.url, config.alert_reports.rules.fields),
                        (config.alert_reports.geofences.url, config.alert_reports.geofences.fields)):
        fake.add_layer(url, FakeLayer({n: TEXT for n in fields.values()}, "esriGeometryNone"))
    teams = fake.add_layer(store.groups, FakeLayer({n: TEXT for n in store.group_fields.values()}, "esriGeometryNone"))
    teams.add({"TEAM_ID": "TEAM-000001", "GROUP_NAME": "第1班"})
    teams.add({"TEAM_ID": "TEAM-000002", "GROUP_NAME": "第2班", "PARENT_GROUP": "第1班", "PARENT_TEAM_ID": "TEAM-000001"})
    return fake


def rows(fake, layer: str):
    return [r["attributes"] for r in fake.layers[S + layer].rows]


def queries(fake, layer: str):
    return [form for url, form in fake.asked if url == S + layer + "/query"]


def test_what_points_at_a_team(config):
    links = name_links.links_to(S + "21")
    assert sorted((x.url[len(S):], x.names[0], x.id) for x in links if not x.inside) == [
        ("11", "OWNER_GROUP", "OWNER_TEAM_ID"), ("21", "PARENT_GROUP", "PARENT_TEAM_ID"), ("22", "REQUEST_GROUP", "TEAM_ID"),
        ("38", "TEAM_NAME", "TEAM_ID"), ("4", "REQUEST_GROUP", "TEAM_ID"), ("40", "REQUEST_GROUP", "TEAM_ID"), ("41", "PRIMARY_TEAM", "PRIMARY_TEAM_ID"),
        ("5", "REQUEST_GROUP", "TEAM_ID"), ("50", "REQUEST_GROUP", "TEAM_ID"), ("51", "FROM_GROUP", "FROM_TEAM_ID"), ("51", "TO_GROUP", "TO_TEAM_ID")]
    assert [x.url[len(S):] for x in links if x.inside] == ["48"]
    # The logs keep the name they were written with.
    assert {x.url[len(S):] for x in links if x.written} == {"5", "22", "40", "51"}
    # Without a teams table nothing points at one.
    plain, _problems = parse_config({"requestStores": [{"label": "a", "url": S + "4"}], "users": S + "41"})
    assert config_links.links_of(plain) == []


def test_read_with_the_name_its_id_has(server):
    history = server.layers[S + "5"]
    for team, team_id in (("昔の名前", "TEAM-000001"), ("第2班", None), ("昔の名前", None), ("なくなった班", "TEAM-000009"), (None, None)):
        history.add({"REQ_ID": "R", "REQUEST_GROUP": team, "TEAM_ID": team_id})
    client = EsriClient(server)

    def teams(fields: str):
        return [f["attributes"].get("REQUEST_GROUP") for f in client.query_all(S + "5", out_fields=fields, geometry=False)]

    # The ID says which team; without one (or with one of no team any more) the name written says it.
    assert teams("*") == teams("REQ_ID,REQUEST_GROUP") == ["第1班", "第2班", "昔の名前", "なくなった班", None]
    assert queries(server, "5")[-1]["outFields"].endswith("REQ_ID,REQUEST_GROUP,TEAM_ID")
    # The table of teams is read once for both, its IDs and names only.
    assert [q["outFields"] for q in queries(server, "21")] == ["OBJECTID,TEAM_ID,GROUP_NAME"]
    # What has no team's name in it is asked as it is.
    client.query_all(S + "5", out_fields="REQ_ID", geometry=False)
    assert "TEAM_ID" not in queries(server, "5")[-1]["outFields"]
    client.ask(S + "5/query", {"where": "1=1", "outFields": "REQUEST_GROUP", "returnDistinctValues": "true"})
    assert queries(server, "5")[-1]["outFields"] == "REQUEST_GROUP"
    # The rows keep the name they were written with.
    assert rows(server, "5")[0]["REQUEST_GROUP"] == "昔の名前"


def test_written_with_the_id_of_the_name(server):
    client = EsriClient(server)
    client.apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": t, "NOTE": "x"}} for t in ("第1班", " 第2班", "知らない班", None)])
    assert [r.get("TEAM_ID") for r in rows(server, "50")] == ["TEAM-000001", "TEAM-000002", None, None]
    # A change of the team changes both; one that does not write the team leaves both.
    client.apply_edits(S + "50", updates=[{"attributes": {"OBJECTID": 1, "REQUEST_GROUP": "第2班"}}, {"attributes": {"OBJECTID": 2, "NOTE": "y"}}])
    assert [(r["REQUEST_GROUP"], r["TEAM_ID"]) for r in rows(server, "50")[:2]] == [("第2班", "TEAM-000002"), ("第2班", "TEAM-000002")]
    # Two teams in one row.
    client.apply_edits(S + "51", adds=[{"attributes": {"FROM_GROUP": None, "TO_GROUP": "第1班"}}])
    assert (rows(server, "51")[0]["FROM_TEAM_ID"], rows(server, "51")[0]["TO_TEAM_ID"]) == (None, "TEAM-000001")
    # A row read and written back with another name: the ID of the row read does not keep the old team.
    row = client.query_all(S + "50", geometry=False)[0]["attributes"]
    client.apply_edits(S + "50", updates=[{"attributes": {**row, "REQUEST_GROUP": "第1班"}}])
    assert rows(server, "50")[0]["TEAM_ID"] == "TEAM-000001"
    # A row copied whole with a name nobody has: its ID says the team, and the name is put right.
    client.apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": "昔の名前", "TEAM_ID": "TEAM-000002"}}])
    assert (rows(server, "50")[-1]["REQUEST_GROUP"], rows(server, "50")[-1]["TEAM_ID"]) == ("第2班", "TEAM-000002")


def test_a_team_just_added_elsewhere_is_found(server, monkeypatch):
    client = EsriClient(server)
    client.query_all(S + "50", geometry=False)
    client.apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": "第1班"}}])
    server.layers[S + "21"].add({"TEAM_ID": "TEAM-000003", "GROUP_NAME": "第3班"})
    monkeypatch.setattr(name_links, "NEWEST", 0.0)
    client.apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": "第3班"}}])
    assert [r["TEAM_ID"] for r in rows(server, "50")] == ["TEAM-000001", "TEAM-000003"]


def test_a_form_opened_before_the_team_was_renamed_saves_under_it(server, monkeypatch):
    client = EsriClient(server)
    client.apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": "第1班"}}])
    rows(server, "21")[0]["GROUP_NAME"] = "海上班"  # on another PC
    monkeypatch.setattr(name_links, "NEWEST", 0.0)
    monkeypatch.setattr(name_links, "KEEP", 0.0)
    client.apply_edits(S + "50", updates=[{"attributes": {"OBJECTID": 1, "REQUEST_GROUP": "第1班", "NOTE": "x"}}])
    assert (rows(server, "50")[0]["REQUEST_GROUP"], rows(server, "50")[0]["TEAM_ID"]) == ("海上班", "TEAM-000001")
    # Another team that takes the name is that name's from then on.
    server.layers[S + "21"].add({"TEAM_ID": "TEAM-000003", "GROUP_NAME": "第1班"})
    client.apply_edits(S + "50", updates=[{"attributes": {"OBJECTID": 1, "REQUEST_GROUP": "第1班"}}])
    assert rows(server, "50")[0]["TEAM_ID"] == "TEAM-000003"


@pytest.mark.parametrize("lacking", ["both", "teams", "rows"])
def test_by_names_without_the_columns(server, lacking):
    """Before create_tables.py adds the columns (and while only one of the two tables has them): as before."""
    if lacking != "rows":
        del server.layers[S + "21"].types["TEAM_ID"]
    if lacking != "teams":
        del server.layers[S + "50"].types["TEAM_ID"]
    client = EsriClient(server)
    client.apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": "第1班"}}])
    assert [f["attributes"]["REQUEST_GROUP"] for f in client.query_all(S + "50", geometry=False)] == ["第1班"]
    assert rows(server, "50")[0].get("TEAM_ID") is None
    assert name_links.rename(client, S + "21", ("第1班",), ("海上班",)) == ({"配下のチーム": 1, "年間撮像上限の配分": 1}, [])
    assert rows(server, "50")[0]["REQUEST_GROUP"] == "海上班"


def test_by_names_while_the_teams_cannot_be_read(server):
    server.layers[S + "50"].add({"REQUEST_GROUP": "昔の名前", "TEAM_ID": "TEAM-000001"})
    teams = server.layers.pop(S + "21")
    client = EsriClient(server)
    assert [f["attributes"]["REQUEST_GROUP"] for f in client.query_all(S + "50", geometry=False)] == ["昔の名前"]
    client.apply_edits(S + "50", updates=[{"attributes": {"OBJECTID": 1, "REQUEST_GROUP": "第2班"}}])
    # Not the ID of the team before: the name written says it.
    assert (rows(server, "50")[0]["REQUEST_GROUP"], rows(server, "50")[0]["TEAM_ID"]) == ("第2班", None)
    # Not asked again at once.
    asked = [url for url, _form in server.asked if url.startswith(S + "21")]
    server.layers[S + "21"] = teams
    client.query_all(S + "50", geometry=False)
    assert [url for url, _form in server.asked if url.startswith(S + "21")] == asked


def test_a_new_name_reaches_whatever_points_at_the_team(server, config):
    client = EsriClient(server)
    repo = RequestRepository(client, config.request_stores[0], None)
    by_id, by_name, other = {"TEAM_ID": "TEAM-000001"}, {}, {"TEAM_ID": "TEAM-000002"}
    for layer, column in (("4", "REQUEST_GROUP"), ("5", "REQUEST_GROUP"), ("50", "REQUEST_GROUP"), ("38", "TEAM_NAME")):
        for extra, name in ((by_id, "第1班"), (by_name, " 第1班"), (other, "第2班"), ({"TEAM_ID": "TEAM-000009"}, "第1班")):
            server.layers[S + layer].add({column: name, "UPDATED_USER": "sato", **extra})
    server.layers[S + "41"].add({"USER_NAME": "sato", "PRIMARY_TEAM": "第1班"})
    server.layers[S + "11"].add({"NAME": "港", "OWNER_GROUP": "第1班", "OWNER_TEAM_ID": "TEAM-000001"})
    first = next(g for g in load_groups(client, S + "21", config.request_stores[0].group_fields, None) if g.name == "第1班")
    save_group(client, S + "21", config.request_stores[0].group_fields, RequestGroup("海上班", object_ids=first.object_ids))
    done, problems = repo.rename_group("第1班", "海上班")
    assert done == {"配下のチーム": 1, "依頼": 3, "年間撮像上限の配分": 3, "共有の関心地域": 1, "管理番号リスト": 3, "利用者": 1} and problems == []
    for layer, column in (("4", "REQUEST_GROUP"), ("50", "REQUEST_GROUP"), ("38", "TEAM_NAME")):
        assert [(r[column], r["TEAM_ID"]) for r in rows(server, layer)] == [
            ("海上班", "TEAM-000001"), ("海上班", "TEAM-000001"), ("第2班", "TEAM-000002"), ("海上班", "TEAM-000001")]
        # Nobody edited them.
        assert {r["UPDATED_USER"] for r in rows(server, layer)} == {"sato"}
    assert (rows(server, "41")[0]["PRIMARY_TEAM"], rows(server, "41")[0]["PRIMARY_TEAM_ID"]) == ("海上班", "TEAM-000001")
    assert rows(server, "11")[0]["OWNER_GROUP"] == rows(server, "21")[1]["PARENT_GROUP"] == "海上班"
    # The history keeps the name it was written with, and is the same team's all the same.
    assert rows(server, "5")[0]["REQUEST_GROUP"] == "第1班"
    assert client.query_all(S + "5", geometry=False)[0]["attributes"]["REQUEST_GROUP"] == "海上班"
    assert repo.rename_group("海上班", "海上班") == ({}, [])


def test_a_table_that_refuses_is_told_and_the_others_go_on(server, config):
    server.layers[S + "4"].add({"REQUEST_GROUP": "第1班"})
    server.layers[S + "41"].add({"USER_NAME": "sato", "PRIMARY_TEAM": "第1班"})
    del server.layers[S + "4"]
    done, problems = name_links.rename(EsriClient(server), S + "21", ("第1班",), ("海上班",))
    assert done["利用者"] == 1 and len(problems) == 1 and problems[0].startswith("依頼: ")


def test_the_rest_goes_on_by_names(server, config):
    """What reads and writes teams elsewhere knows nothing of IDs: the lists of a team, the 主たるチーム, the counts of requests."""
    client, sources = EsriClient(server), config.named_areas.lists
    save_list(client, sources, new_list("港", "sato", "チーム", "第1班"), None)
    save_user(client, config.users, "tanaka", {"team": "第1班"})
    server.layers[S + "4"].add({"REQ_ID": "R-1", "REQUEST_GROUP": "昔の名前", "TEAM_ID": "TEAM-000001"})
    # Renamed in ArcGIS Pro: nothing else was written.
    rows(server, "21")[0]["GROUP_NAME"] = "海上班"
    name_links.forget(S + "21")
    assert [x.team for x in load_lists(client, sources, "tanaka", ["海上班"])] == ["海上班"]
    assert load_lists(client, sources, "tanaka", ["第2班"]) == []
    assert load_user(client, config.users, "tanaka").team == "海上班"
    assert group_counts(client, config.request_stores[0], None) == {"海上班": 1}


def test_the_teams_a_dashboard_is_shared_with(server, config):
    client, column = EsriClient(server), "SHARED_WITH"
    layer = server.layers[S + "48"]
    layer.add({column: '[{"team":"第1班","teamId":"TEAM-000001","role":"edit"},{"user":"yamada","role":"view"}]'})
    layer.add({column: '[{"team":"第1班","role":"view"}]'})
    layer.add({column: '[{"team":"第2班","teamId":"TEAM-000002","role":"view"}]'})
    teams = name_links.rows_of(client, name_links.links_at(S + "48")[0].to)
    rows(server, "21")[0]["GROUP_NAME"] = "海上班"
    name_links.forget(S + "21")
    teams = name_links.rows_of(client, name_links.links_at(S + "48")[0].to)
    assert members_of(rows(server, "48")[0][column], teams) == (Member("team", "海上班", EDIT), Member("user", "yamada"))
    assert members_of(rows(server, "48")[0][column])[0].name == "第1班"
    assert rename_team(client, config.dashboards, "第1班", "海上班") == 2
    assert [r[column] for r in rows(server, "48")] == [
        '[{"team":"海上班","teamId":"TEAM-000001","role":"edit"},{"user":"yamada","role":"view"}]',
        '[{"team":"海上班","teamId":"TEAM-000001","role":"view"}]', '[{"team":"第2班","teamId":"TEAM-000002","role":"view"}]']
    assert rename_team(client, config.dashboards, "第1班", "海上班") == 0


def test_a_save_qgis_makes_itself(server):
    """The attribute table of an Esri layer in QGIS (qgis_io/edit_stamp_layers.py): nothing is asked while it saves."""
    assert name_links.known_ids(S + "4", {"REQUEST_GROUP": "第1班"}) == {"TEAM_ID": None}
    EsriClient(server).apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": "第1班"}}])
    asked = len(server.asked)
    assert name_links.known_ids(S + "4", {"REQUEST_GROUP": "第1班"}) == {"TEAM_ID": "TEAM-000001", "REQUEST_GROUP": "第1班"}
    assert name_links.known_ids(S + "4", {"NOTE": "x"}) == {} and len(server.asked) == asked


def test_the_token_goes_to_the_same_server_only(server):
    server.layers[S + "50"].add({"REQUEST_GROUP": "昔の名前", "TEAM_ID": "TEAM-000001"})
    EsriClient(server).query_all(S + "50", token="secret", geometry=False)
    assert queries(server, "21")[0]["token"] == "secret"
    to = name_links.Directory("https://other.example.com/FeatureServer/1", "TEAM_ID", ("GROUP_NAME",))
    assert name_links._token_for(to, S + "50", "secret") is None


def test_an_answer_without_rows_is_left(server):
    client = EsriClient(server)
    with pytest.raises(EsriError):
        client.ask(S + "50/query", {"where": "", "outFields": "*"})
    assert client.ask(S + "50/query", {"where": "1=1", "returnCountOnly": "true"}) == {"count": 0}


def test_the_quota_a_share_is_of(server):
    """A quota is named by its sensor and mode: its sensor renamed in the editor, the shares and their log are its own still."""
    from datetime import date

    from mikage.core.request.shares import SET, ShareLog, add_log, load_log, load_shares, save_shares

    client, store = EsriClient(server), parse_config(CONFIG)[0].request_stores[0]
    quotas = server.layers[S + "30"]
    quotas.add({"QUOTA_ID": "QUOTA-000001", "SENSOR": "SAR-Y", "SENSOR_MODE": "スポットライト"})
    quotas.add({"QUOTA_ID": "QUOTA-000002", "SENSOR": "SAR-Y", "SENSOR_MODE": None})
    year = date(2026, 4, 1)
    save_shares(client, store, None, "SAR-Y", "スポットライト", year, {"第1班": 100})
    save_shares(client, store, None, "SAR-Y", "", year, {"第1班": 30})
    add_log(client, store, None, [ShareLog(action=SET, sensor="SAR-Y", mode="スポットライト", year=year)])
    assert [r["QUOTA_ID"] for r in rows(server, "50")] == ["QUOTA-000001", "QUOTA-000002"]
    client.apply_edits(S + "30", updates=[{"attributes": {"OBJECTID": i, "SENSOR": "SAR-Y2"}} for i in (1, 2)])
    assert {(s.sensor, s.mode, s.share) for s in load_shares(client, store, None)} == {("SAR-Y2", "スポットライト", 100), ("SAR-Y2", "", 30)}
    assert [x.sensor for x in load_log(client, store, None)] == ["SAR-Y2"] and rows(server, "51")[0]["SENSOR"] == "SAR-Y"
    # Changed after that: the same row, not a second one.
    save_shares(client, store, None, "SAR-Y2", "スポットライト", year, {"第1班": 120})
    assert [r["SHARE_SCENES"] for r in rows(server, "50")] == [120, 30]


def test_the_rules_a_team_uses(server):
    """A team's 結合ルール are a list: an ID for each name in its order; a rule renamed keeps its teams."""
    from mikage.core.image_join_rules import rename_rule

    client, store = EsriClient(server), parse_config(CONFIG)[0].request_stores[0]
    rules = server.layers[S + "46"]
    for n in (1, 2):
        rules.add({"JOIN_RULE_ID": f"JR-00000{n}", "RULE_NAME": f"規則{n}"})

    def first():
        return next(g for g in load_groups(client, store.groups, store.group_fields, None) if g.name == "第1班")

    save_group(client, store.groups, store.group_fields, RequestGroup("第1班", object_ids=(1,), join_rules=("規則2", "なくした規則", "規則1")), None)
    assert (rows(server, "21")[0]["JOIN_RULES"], rows(server, "21")[0]["JOIN_RULE_IDS"]) == ("規則2, なくした規則, 規則1", "JR-000002, , JR-000001")
    assert rows(server, "21")[0]["TEAM_ID"] == "TEAM-000001"
    # Renamed in ArcGIS Pro: read with the new name; then in 「結合ルール…」, written to the team too.
    client.apply_edits(S + "46", updates=[{"attributes": {"OBJECTID": 2, "RULE_NAME": "隣り合うシーン"}}])
    assert first().join_rules == ("隣り合うシーン", "なくした規則", "規則1")
    client.apply_edits(S + "46", updates=[{"attributes": {"OBJECTID": 1, "RULE_NAME": "同じ衛星"}}])
    source = parse_config(CONFIG)[0].image_join_rules
    assert rename_rule(client, source, "規則1", "同じ衛星") == ({"チームの結合ルール": 1}, [])
    assert rows(server, "21")[0]["JOIN_RULES"] == "隣り合うシーン, なくした規則, 同じ衛星"
    # A name added in ArcGIS Pro without its ID: the names say it.
    server.layers[S + "21"].rows[0]["attributes"]["JOIN_RULES"] = "同じ衛星, 隣り合うシーン, もう 1 つ, ほか"
    assert first().join_rules == ("同じ衛星", "隣り合うシーン", "もう 1 つ", "ほか")
    # None used: no ID either.
    save_group(client, store.groups, store.group_fields, RequestGroup("第1班", object_ids=(1,)), None)
    assert rows(server, "21")[0]["JOIN_RULE_IDS"] is None


def test_a_rule_renamed_where_there_are_no_ids_yet(server):
    client = EsriClient(server)
    del server.layers[S + "21"].types["JOIN_RULE_IDS"]
    server.layers[S + "21"].rows[1]["attributes"]["JOIN_RULES"] = "規則1、 規則2"
    assert name_links.rename(client, S + "46", ("規則1",), ("同じ衛星",)) == ({"チームの結合ルール": 1}, [])
    assert rows(server, "21")[1]["JOIN_RULES"] == "同じ衛星, 規則2"


def test_the_geofence_of_an_alert_rule(server, config):
    """The rules are typed in ArcGIS Pro: a geofence's name typed there goes before the ID left as it was; a name of none is an old one."""
    from mikage.core.obs.alerts import load_rules

    fences, table = server.layers[S + "8"], server.layers[S + "7"]
    for n, name in enumerate(("横須賀", "呉"), start=1):
        fences.add({"GEOFENCE_ID": f"GF-00000{n}", "NAME": name})
    for name in ("横須賀（旧）", "呉", "*", None, "どこか"):
        table.add({"KIND": "船舶", "GEOFENCE_NAME": name, "GEOFENCE_ID": None if name == "どこか" else "GF-000001"})
    assert [r.area for r in load_rules(EsriClient(server), config.alert_reports.rules)] == ["横須賀", "呉", "*", "", "どこか"]


def test_the_attribute_table_of_a_layer_in_qgis(server, monkeypatch):
    """A team typed in the attribute table gets its ID as the layer is saved; an attribute of another kind changes nothing."""
    core = pytest.importorskip("qgis.core")
    from mikage.qgis_io import edit_stamp_layers

    EsriClient(server).apply_edits(S + "50", adds=[{"attributes": {"REQUEST_GROUP": "第1班"}}])  # (the teams are read)
    layer = core.QgsVectorLayer("Point?crs=EPSG:4326&field=REQUEST_GROUP:string&field=TEAM_ID:string&field=NOTE:string", "依頼", "memory")
    monkeypatch.setattr(edit_stamp_layers, "layer_url", lambda _layer: S + "4")
    layer.startEditing()
    for team, team_id in (("第2班", None), ("昔の名前", "TEAM-000001"), ("第1班", "TEAM-000001")):
        f = core.QgsFeature(layer.fields())
        f.setAttributes([team, team_id, None])
        layer.addFeature(f)
    edit_stamp_layers.EditStampLayers()._before_commit(layer)
    assert layer.commitChanges()

    def saved():
        return [tuple(v if isinstance(v, str) else None for v in f.attributes()) for f in sorted(layer.getFeatures(), key=lambda f: f.id())]

    assert saved() == [("第2班", "TEAM-000002", None), ("第1班", "TEAM-000001", None), ("第1班", "TEAM-000001", None)]
    first, _second, third = sorted(f.id() for f in layer.getFeatures())
    layer.startEditing()
    layer.changeAttributeValue(first, 0, "第1班")
    layer.changeAttributeValue(third, 2, "メモ")
    edit_stamp_layers.EditStampLayers()._before_commit(layer)
    assert layer.commitChanges()
    assert saved() == [("第1班", "TEAM-000001", None), ("第1班", "TEAM-000001", None), ("第1班", "TEAM-000001", "メモ")]


SATELLITES = {"satelliteCatalogs": [
    {"url": S + "60", "fields": {"name": "SAT_NAME", "tle": "TLE"}},
    {"url": S + "61", "fields": {"name": "SAT_NAME", "id": "NORAD_ID", "tle": "TLE", "satId": "SAT_ID"}}],
    "satelliteAliases": {"url": S + "62", "fields": {"satellite": "SAT_NAME", "alias": "ALIAS"}}, "satelliteOutages": S + "63"}


@pytest.fixture
def satellites():
    """Three satellites (K3A with a row for each of its two ways of imaging, by names of their own), no other name and no outage yet."""
    config, problems = parse_config(SATELLITES)
    assert problems == []
    config_links.use(config)
    fake = FakeEsri()
    for layer, columns in (("61", ("SAT_ID", "SAT_NAME", "NORAD_ID", "TLE")), ("62", ("SAT_NAME", "SAT_ID", "ALIAS")),
                           ("63", [n for n in config.satellite_outages.fields.values() if n != "START_TIME"])):
        fake.add_layer(S + layer, FakeLayer({n: TEXT for n in columns}, "esriGeometryNone"))
    fake.layers[S + "63"].types["START_TIME"] = "esriFieldTypeDate"
    for sat_id, name in (("SAT-000001", "ICEYE-X27"), ("SAT-000002", "K3A"), ("SAT-000002", "K3A-IR"), ("SAT-000003", "OPT-X1")):
        fake.layers[S + "61"].add({"SAT_ID": sat_id, "SAT_NAME": name})
    return fake, config


def test_the_satellite_of_another_name_and_of_an_outage(satellites):
    """衛星の別名・障害情報: the satellite of the SAT_ID, whatever it is called now; a series and a system by what the row says."""
    fake, config = satellites
    client, source = EsriClient(fake), config.satellite_outages
    save_outage(client, source, Outage(id="O1", satellite="ICEYE-X27", start=1000.0, stop=True))
    save_outage(client, source, Outage(id="O2", satellite="OPT-X", start=1000.0, stop=True))
    save_outage(client, source, Outage(id="O3", satellite="", system="SYS-A", start=1000.0, stop=True))
    assert [(r["SAT_NAME"], r["SAT_ID"]) for r in rows(fake, "63")] == [("ICEYE-X27", "SAT-000001"), ("OPT-X", None), (None, None)]
    for name, sat_id, alias in (("ICEYE-X27", "SAT-000001", "IX27"), ("K3A-IR", "SAT-000002", "K3 IR"), ("OPT-X1", None, "OX1")):
        fake.layers[S + "62"].add({"SAT_NAME": name, "SAT_ID": sat_id, "ALIAS": alias})
    # The satellite gets a new name in the catalog: its other names and its outage are still its.
    rows(fake, "61")[0]["SAT_NAME"] = "ICEYE-X27R"
    name_links.forget(S + "61")
    names, problems = load_satellite_names(client, config.satellite_aliases)
    assert problems == [] and names.same("IX27", "ICEYE-X27R") and not names.same("IX27", "ICEYE-X27")
    assert [o.target for o in load_outages(client, source)] == ["ICEYE-X27R", "OPT-X", "システム SYS-A"]
    # Two rows of one satellite under names of their own: the one written stays, and OPT-X1 has no ID yet.
    assert names.same("K3 IR", "K3A-IR") and not names.same("K3 IR", "K3A") and names.same("OX1", "OPT-X1")
    client.apply_edits(S + "62", updates=[{"attributes": {"OBJECTID": 2, "SAT_NAME": "K3A-IR"}}, {"attributes": {"OBJECTID": 3, "SAT_NAME": "opt-x1"}}])
    assert [(r["SAT_NAME"], r["SAT_ID"]) for r in rows(fake, "62")[1:]] == [("K3A-IR", "SAT-000002"), ("OPT-X1", "SAT-000003")]
    # A name none of its rows has any more: the first row's.
    rows(fake, "62")[1]["SAT_NAME"] = "KOMPSAT"
    assert [f["attributes"]["SAT_NAME"] for f in client.query_all(S + "62", geometry=False)] == ["ICEYE-X27R", "K3A", "OPT-X1"]


def test_which_catalog_the_satellites_are_of():
    def of(**change):
        return {(x.url[len(S):], x.to.url[len(S):], x.to.id) for x in config_links.links_of(parse_config({**SATELLITES, **change})[0])}

    # The first that says its ID, else the first (its SAT_ID, once there is one).
    assert of() == {("62", "61", "SAT_ID"), ("63", "61", "SAT_ID")}
    assert of(satelliteCatalogs=SATELLITES["satelliteCatalogs"][:1]) == {("62", "60", "SAT_ID"), ("63", "60", "SAT_ID")}
    assert of(satelliteCatalogs=[]) == of(satelliteCatalogs=[{"url": S + "60", "fields": {"tle": "TLE"}}]) == set()
