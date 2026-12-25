"""
「データ分析」 on tables whose rows point at another by its ID (core/name_links.py): the SQL sees the name the ID has now,
and what goes to the server (core/analysis_plan.py) leaves out none of its rows, though the server keeps the name of then.
"""
import random

import pytest

from mikage.core import analysis_plan, name_links
from mikage.core.analysis import Table
from mikage.core.name_links import Directory, Link
from mikage.tests.fake_esri import FakeLayer
from mikage.tests.test_analysis_plan import OracleEsri, S, _no_cache, asked, run  # noqa: F401 (_no_cache: a fixture)

URL = "https://example.com/arcgis/rest/services/N/FeatureServer/"
TEAMS, HISTORY, QUOTAS, SHARES, RULES = (URL + str(i) for i in range(5))
TEAM = Directory(TEAMS, "TEAM_ID", ("GROUP_NAME",))
LINKS = [Link(HISTORY, "TEAM_ID", ("REQUEST_GROUP",), TEAM, written=True), Link(SHARES, "TEAM_ID", ("REQUEST_GROUP",), TEAM),
         Link(SHARES, "QUOTA_ID", ("SENSOR", "MODE"), Directory(QUOTAS, "QUOTA_ID", ("SENSOR", "MODE"))),
         Link(TEAMS, "JOIN_RULE_IDS", ("JOIN_RULES",), Directory(RULES, "JOIN_RULE_ID", ("NAME",)), many=True)]
TABLES = [Table(n, n, "esri", "", url) for n, url in (("TEAMS", TEAMS), ("HISTORY", HISTORY), ("QUOTAS", QUOTAS), ("SHARES", SHARES))]


@pytest.fixture(autouse=True)
def links():
    name_links.use(LINKS)


def server(page=1000):
    fake = OracleEsri()

    def layer(url, *fields):
        return fake.add_layer(url, FakeLayer({n: S for n in fields}, "esriGeometryNone", max_record_count=page))

    teams = layer(TEAMS, "TEAM_ID", "GROUP_NAME", "JOIN_RULES", "JOIN_RULE_IDS")
    teams.add({"TEAM_ID": "TEAM-000001", "GROUP_NAME": "第1班", "JOIN_RULES": "昔の規則", "JOIN_RULE_IDS": "JR-000001"})
    teams.add({"TEAM_ID": "TEAM-000002", "GROUP_NAME": "Alpha"})
    layer(RULES, "JOIN_RULE_ID", "NAME").add({"JOIN_RULE_ID": "JR-000001", "NAME": "規則"})
    quotas = layer(QUOTAS, "QUOTA_ID", "SENSOR", "MODE")
    quotas.add({"QUOTA_ID": "QUOTA-000001", "SENSOR": "光学", "MODE": None})
    quotas.add({"QUOTA_ID": "QUOTA-000002", "SENSOR": "SAR", "MODE": "Spot"})
    layer(HISTORY, "REQ_ID", "REQUEST_GROUP", "TEAM_ID")
    layer(SHARES, "REQUEST_GROUP", "TEAM_ID", "SENSOR", "MODE", "QUOTA_ID")
    return fake


def history(fake, *rows):
    for i, (team, team_id) in enumerate(rows):
        fake.layers[HISTORY].add({"REQ_ID": f"R{i}", "REQUEST_GROUP": team, "TEAM_ID": team_id})


def test_a_condition_on_a_name_asks_for_its_id_too():
    fake = server()
    # Written before the team had its name now; typed in ArcGIS Pro in small letters; without an ID; another team's.
    history(fake, ("旧第1班", "TEAM-000001"), ("旧第1班", "team-000001"), ("第1班", None), ("第1班", "TEAM-000002"), (None, "TEAM-000001"))
    rows, reads = run(fake, TABLES, "SELECT REQ_ID, REQUEST_GROUP FROM HISTORY WHERE REQUEST_GROUP = '第1班'")
    assert rows == [("R0", "第1班"), ("R1", "第1班"), ("R2", "第1班"), ("R4", "第1班")]
    assert asked(fake, HISTORY) == ["((REQUEST_GROUP = '第1班' OR UPPER(TEAM_ID) IN ('TEAM-000001')))"]
    assert reads["HISTORY"][1].startswith("サーバーで絞り込み: 条件")
    # A name no team has: those written with it only.
    fake.asked.clear()
    assert run(fake, TABLES, "SELECT REQ_ID FROM HISTORY WHERE REQUEST_GROUP IN ('旧第1班')")[0] == []
    assert asked(fake, HISTORY) == ["(REQUEST_GROUP IN ('旧第1班'))"]


def test_the_keys_of_a_join_ask_for_the_ids_too():
    fake = server(page=2)
    history(fake, *[("旧第1班", "TEAM-000001"), ("Alpha", "TEAM-000002"), ("Alpha", None)] * 4)
    sql = "SELECT COUNT(*) FROM TEAMS t JOIN HISTORY h ON h.REQUEST_GROUP = t.GROUP_NAME WHERE t.TEAM_ID = 'TEAM-000001'"
    assert run(fake, TABLES, sql)[0] == [(4,)]
    assert asked(fake, HISTORY)[0] == "(REQUEST_GROUP IN ('第1班') OR UPPER(TEAM_ID) IN ('TEAM-000001'))"


def test_what_cannot_be_looked_up_is_not_sent(monkeypatch):
    fake = server()
    # A list of names: read with the names of now, compared here.
    rows, _reads = run(fake, TABLES, "SELECT TEAM_ID FROM TEAMS WHERE JOIN_RULES = '規則'")
    assert rows == [("TEAM-000001",)] and "1=1" in asked(fake, TEAMS)
    # The table of teams has no answer: the names of the rows may still come with a later one.
    history(fake, ("第1班", "TEAM-000001"))
    answer = fake.answer
    monkeypatch.setattr(fake, "answer", lambda url, form: {"error": {"code": 500, "message": "x"}} if url.startswith(TEAMS) else answer(url, form))
    name_links.use([])
    name_links.use(LINKS)
    fake.asked.clear()
    assert run(fake, TABLES, "SELECT REQ_ID FROM HISTORY WHERE REQUEST_GROUP = '第1班'")[0] == [("R0",)]
    assert asked(fake, HISTORY) == ["1=1"]


def test_a_teams_table_without_ids_yet_is_judged_by_names():
    fake = server()
    del fake.layers[TEAMS].types["TEAM_ID"]
    history(fake, ("第1班", None))
    assert run(fake, TABLES, "SELECT REQ_ID FROM HISTORY WHERE REQUEST_GROUP = '第1班'")[0] == [("R0",)]
    assert asked(fake, HISTORY) == ["(REQUEST_GROUP = '第1班')"]


def _random_case(rng):
    fake = server(page=3)
    if rng.random() < 0.5:  # one ID of two rows
        fake.layers[TEAMS].add({"TEAM_ID": "TEAM-000001", "GROUP_NAME": "第1班 夜"})
    teams, quotas = ["TEAM-000001", "TEAM-000002", "TEAM-000009", None], ["QUOTA-000001", "QUOTA-000002", None]
    names = [None, "第1班", "Alpha", "ALPHA", "旧第1班", "第1班 夜"]
    history(fake, *[(rng.choice(names), rng.choice(teams)) for _ in range(rng.randint(0, 14))])
    for _ in range(rng.randint(0, 14)):
        fake.layers[SHARES].add({"REQUEST_GROUP": rng.choice(names), "TEAM_ID": rng.choice(teams), "SENSOR": rng.choice([None, "光学", "SAR", "旧"]),
                                 "MODE": rng.choice([None, "Spot", "spot"]), "QUOTA_ID": rng.choice(quotas)})

    def condition(x):
        columns = {"h": ["REQUEST_GROUP"], "s": ["REQUEST_GROUP", "SENSOR", "MODE"], "t": ["GROUP_NAME", "JOIN_RULES"]}
        c = f"{x}.{rng.choice(columns[x])}"
        value = rng.choice(["第1班", "Alpha", "旧第1班", "第1班 夜", "光学", "Spot", "SAR", "規則", ""])
        return rng.choice([
            f"{c} = '{value}'", f"'{value}' = {c}", f"{c} <> '{value}'", f"{c} IN ('{value}', 'Alpha')", f"{c} NOT IN ('{value}')", f"{c} IS NULL",
            f"{c} IS NOT NULL", f"NOT {c} IS NULL", f"{c} LIKE 'a%'", f"{c} LIKE '%班'", f"{c} LIKE 'S_\\ot' ESCAPE '\\'", f"{c} NOT LIKE 's%'",
            f"{c} > 'B'", f"({c} = '{value}' OR {c} IS NULL)", f"NOT ({c} = '{value}' AND {c} IS NOT NULL)", f"{c} = :name", f"{c} LIKE :like",
            f"{c} = {x}.TEAM_ID", f"{x}.TEAM_ID = 'TEAM-000001'", f"{c} IN (SELECT GROUP_NAME FROM TEAMS WHERE TEAM_ID LIKE '%1')",
            f"{c} NOT IN (SELECT REQUEST_GROUP FROM SHARES)", f"{c} = (SELECT MAX(GROUP_NAME) FROM TEAMS)"])

    aliases = {"h": "HISTORY", "s": "SHARES", "t": "TEAMS"}
    first, *more = rng.sample(list(aliases), rng.randint(1, 3))
    froms = f"{aliases[first]} {first}"
    name = {"h": "REQUEST_GROUP", "s": "REQUEST_GROUP", "t": "GROUP_NAME"}
    for x in more:
        froms += f" {rng.choice(['JOIN', 'LEFT JOIN'])} {aliases[x]} {x} ON {x}.{name[x]} = {first}.{name[first]}"
    where = [condition(rng.choice([first, *more])) for _ in range(rng.randint(0, 3))]
    sql = f"SELECT {rng.choice(['*', 'COUNT(*)', first + '.*'])} FROM {froms}" + (" WHERE " + " AND ".join(where) if where else "")
    values = {"name": rng.choice(["第1班", "Alpha", ""]), "like": rng.choice(["a%", "%1%", "", "_1班"])}
    return fake, sql, {k: v for k, v in values.items() if f":{k}" in sql}


def test_the_plan_never_changes_the_result(monkeypatch):
    """Random rows of names and IDs, joins and conditions: the result with the plan is the result of reading everything."""
    monkeypatch.setattr(analysis_plan, "CHUNK", 2)
    rng = random.Random(20261225)
    narrowed = 0
    for n in range(400):
        name_links.use([])
        name_links.use(LINKS)
        fake, sql, values = _random_case(rng)
        planned = run(fake, TABLES, sql, values)
        narrowed += any("UPPER(" in w and "_ID) IN" in w for url in (HISTORY, SHARES) for w in asked(fake, url))
        assert planned[0] == run(fake, TABLES, sql, values, plan=False)[0], (n, sql, values, planned[1])
    assert narrowed > 50
