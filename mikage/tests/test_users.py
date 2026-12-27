"""
利用者の表 (tsudo 2026-12-09, core/users.py: TBL_USERS, one row per person: 主たるチーム, 記録者名) and the 二重確認 judged by the
recorder's 主たるチーム and the teams above it (「2重確認のチェックも原則主たるチーム次第で判定しよう」; none chosen, a team
gone or no longer theirs: any of their teams, as before), and the team a new 撮像依頼 starts in.
"""
from types import SimpleNamespace

from mikage.core import users
from mikage.core.esri import EsriError
from mikage.core.esri import EsriClient
from mikage.core.request.groups import (
    DEFAULT_GROUP_FIELDS, DoubleCheck, RequestGroup, double_check_of, double_checked_by, first_group, primary_team,
)
from mikage.core.sources import EsriSource
from mikage.tests.fake_esri import FakeEsri, FakeLayer

URL = "https://x/MIKAGE/FeatureServer/54"
TEAMS = "https://x/Requests/FeatureServer/2"
SOURCE = EsriSource(URL, dict(users.DEFAULT_USER_FIELDS))

# 企画部 (二重確認) ▸ 第1課; 総務 (二重確認); 鈴木 is in 第2課 and 総務; 田中 in 第1課 and 第3課 (二重確認).
TREE = [RequestGroup("企画部", double_check=True), RequestGroup("第1課", users=("田中",), parent="企画部"),
        RequestGroup("第2課", users=("鈴木",)), RequestGroup("総務", users=("佐藤", "鈴木"), double_check=True),
        RequestGroup("第3課", users=("田中",), double_check=True)]


FIELDS = {"USER_NAME": "esriFieldTypeString", "PRIMARY_TEAM": "esriFieldTypeString", "RECORDER_NAME": "esriFieldTypeString"}


def _table(fake, rows=(), fields=FIELDS):
    layer = fake.add_layer(URL, FakeLayer(dict(fields), ""))
    for a in rows:
        layer.add(a)
    return layer


def test_the_settings_entry():
    problems = []
    assert users.users_settings_of(URL, problems) == SOURCE and not problems
    assert users.users_settings_of("https://x/MapServer/3", problems) is None and "users" in problems[0]


def test_one_row_per_person_is_read_and_written():
    fake = FakeEsri()
    layer = _table(fake, [{"USER_NAME": "suzuki", "PRIMARY_TEAM": "第2課", "RECORDER_NAME": "鈴木 一郎"},
                          {"USER_NAME": "SUZUKI", "PRIMARY_TEAM": "総務"}, {"USER_NAME": "tanaka", "PRIMARY_TEAM": "第1課"}])
    client = EsriClient(fake)
    # The oldest row; user names in any case.
    row = users.load_user(client, SOURCE, "Suzuki")
    assert (row.user, row.team, row.recorder, row.kept) == ("suzuki", "第2課", "鈴木 一郎", frozenset({"team", "recorder"}))
    assert users.load_primary_teams(client, SOURCE) == {"SUZUKI": "第2課", "TANAKA": "第1課"}
    # One item chosen again: the oldest row's item changed (the other kept), the other row deleted.
    users.save_user(client, SOURCE, "suzuki", {"team": "総務"})
    assert sorted((r["attributes"]["USER_NAME"], r["attributes"]["PRIMARY_TEAM"], r["attributes"].get("RECORDER_NAME"))
                  for r in layer.rows) == [("suzuki", "総務", "鈴木 一郎"), ("tanaka", "第1課", None)]
    # Someone without a row: added with only what was chosen.
    users.save_user(client, SOURCE, "sato", {"recorder": " 佐藤 "})
    assert users.load_user(client, SOURCE, "SATO") == users.UserRow("sato", "", "佐藤", frozenset({"team", "recorder"}))
    # 「決めない」: the item emptied, the row kept.
    users.save_user(client, SOURCE, "suzuki", {"team": ""})
    row = users.load_user(client, SOURCE, "suzuki")
    assert (row.team, row.recorder, len(layer.rows)) == ("", "鈴木 一郎", 3)
    # The same again: nothing sent.
    before = [dict(r["attributes"]) for r in layer.rows]
    users.save_user(client, SOURCE, "sato", {"recorder": "佐藤"})
    assert [dict(r["attributes"]) for r in layer.rows] == before
    # No row at all: an empty one.
    assert users.load_user(client, SOURCE, "ito") == users.UserRow("ito", kept=frozenset({"team", "recorder"}))


def test_a_table_without_an_items_column():
    fake = FakeEsri()
    _table(fake, [{"USER_NAME": "suzuki", "PRIMARY_TEAM": "第2課"}],
           fields={"USER_NAME": "esriFieldTypeString", "PRIMARY_TEAM": "esriFieldTypeString"})
    client = EsriClient(fake)
    # Read: the items it has (the keeper leaves the others as this PC has them).
    assert users.load_user(client, SOURCE, "suzuki").kept == frozenset({"team"})
    assert users.load_primary_teams(client, SOURCE) == {"SUZUKI": "第2課"}
    # Written: the missing column named.
    try:
        users.save_user(client, SOURCE, "suzuki", {"recorder": "鈴木"})
    except EsriError as error:
        assert error.code == "E704" and "RECORDER_NAME" in str(error)
    else:
        raise AssertionError("no error")


def test_the_mail_addresses():
    fake = FakeEsri()
    _table(fake, [{"USER_NAME": "Suzuki", "EMAIL": " suzuki@example.local "}, {"USER_NAME": "SUZUKI", "EMAIL": "other@example.local"},
                  {"USER_NAME": "tanaka"}], {**FIELDS, "EMAIL": "esriFieldTypeString"})
    assert users.load_addresses(EsriClient(fake), SOURCE) == {"SUZUKI": "suzuki@example.local"}
    # A table of before: nobody's.
    old = FakeEsri()
    _table(old, [{"USER_NAME": "suzuki"}])
    assert users.load_addresses(EsriClient(old), SOURCE) == {}


def test_the_primary_team_decides_the_double_check():
    # 鈴木: 第2課 (off) and 総務 (on). Without a 主たるチーム either team: reviewed; with 第2課: not; with 総務: reviewed.
    assert double_checked_by(TREE, "鈴木") == "総務"
    assert double_checked_by(TREE, "鈴木", primary="第2課") == ""
    assert double_checked_by(TREE, "鈴木", primary=" 総務 ") == "総務"
    # The teams above the 主たるチーム count: 田中's 第1課 is under 企画部.
    assert double_checked_by(TREE, "田中", primary="第1課") == "企画部"
    # A team gone from the table, or not theirs: their teams decide as before.
    assert primary_team(TREE, "鈴木", "解散した班") == "" and double_checked_by(TREE, "鈴木", primary="解散した班") == "総務"
    assert primary_team(TREE, "鈴木", "第1課") == "" and double_checked_by(TREE, "鈴木", primary="第1課") == "総務"
    # A team above one's own is one's team too.
    assert primary_team(TREE, "田中", "企画部") == "企画部"


def test_reading_everyones_primary_team_at_completion():
    fake = FakeEsri()
    teams = fake.add_layer(TEAMS, FakeLayer({"GROUP_NAME": "esriFieldTypeString", "MEMBERS": "esriFieldTypeString",
                                             "DOUBLE_CHECK": "esriFieldTypeSmallInteger"}, ""))
    teams.add({"GROUP_NAME": "第2課", "MEMBERS": "suzuki,yamada"})
    teams.add({"GROUP_NAME": "総務", "MEMBERS": "suzuki,yamada", "DOUBLE_CHECK": 1})
    _table(fake, [{"USER_NAME": "SUZUKI", "PRIMARY_TEAM": "第2課"}])
    store = SimpleNamespace(groups=TEAMS, group_fields=dict(DEFAULT_GROUP_FIELDS))
    client = EsriClient(fake)
    dc = double_check_of(client, [store], users=SOURCE)
    assert (dc.by("suzuki"), dc.by("yamada"), dc.primary_of("suzuki"), dc.note) == ("", "総務", "第2課", "")
    # One's own records, under the name one records with: one's user name and the team chosen on this PC.
    dc = double_check_of(client, [store], lambda n: n in ("鈴木 一郎", "suzuki"), users=SOURCE, me="suzuki", own="総務")
    assert (dc.by("鈴木 一郎"), dc.by("suzuki"), dc.by("yamada")) == ("総務", "総務", "総務")
    # Without `users`: as before.
    assert double_check_of(client, [store]).by("suzuki") == "総務"
    # The table not read: any of their teams (reviewed), and why.
    dc = double_check_of(client, [store], users=EsriSource("https://x/Gone/FeatureServer/9", dict(SOURCE.fields)))
    assert dc.by("suzuki") == "総務" and "利用者の表は読み込み不可" in dc.note
    # No teams table: everyone, whatever the 主たるチーム.
    assert DoubleCheck(primaries={"SUZUKI": "第2課"}).by("suzuki") == "すべて"


def test_a_new_request_starts_in_the_primary_team():
    groups = [RequestGroup("第2課", users=("鈴木",)), RequestGroup("総務", users=("鈴木",)), RequestGroup("停止班", active=False)]
    assert first_group(groups, "鈴木", last="第2課") == "第2課"
    assert first_group(groups, "鈴木", last="第2課", primary="総務") == "総務"
    # Not in use, or not in the table: as before.
    assert first_group(groups, "鈴木", last="第2課", primary="停止班") == "第2課"
    assert first_group(groups, "鈴木", primary="ない班") == "第2課"
