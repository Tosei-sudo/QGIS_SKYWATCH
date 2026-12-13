"""
観測記録の二重確認をチームごとのオプトインに (tsudo 2026-12-07 「オプトインで、単位を依頼グループごとにして、所属する
依頼グループが2重確認を設定している場合は確認フェーズで、無い場合は確認済みまで一気に」): who is double-checked
(core/request/groups.double_checked_by: one's teams and every team above), the reading of the teams table
(core/request/groups.double_check_of: everyone when there is no table, no DOUBLE_CHECK or it cannot be read), and the
完了 (review_flow.submit_work: 確認済み at once, a 地域 not waiting for those not reviewed, waiting records left alone
queued later).
"""
from types import SimpleNamespace

import pytest

from mikage.core import portal_groups
from mikage.core.esri import EsriClient
from mikage.core.obs.book import FormValues
from mikage.core.obs.reviews import DONE, WAITING, WORKING
from mikage.core.request.groups import DoubleCheck, double_check_of
from mikage.core.request.groups import (
    DEFAULT_GROUP_FIELDS, RequestGroup, double_checked_by, double_checks, group_attributes, groups_of,
)
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_obs_reviews import World, mine_of

TEAMS = "https://x/Requests/FeatureServer/2"

TREE = [RequestGroup("企画部", double_check=True), RequestGroup("第1課", users=("田中",), parent="企画部"),
        RequestGroup("第2課", users=("鈴木",)), RequestGroup("総務", users=("佐藤", "鈴木"), double_check=True)]


def test_a_teams_double_check_reaches_the_teams_under_it():
    assert [double_checks(TREE, n) for n in ("企画部", "第1課", "第2課", "総務", "ない")] == ["企画部", "企画部", "", "総務", ""]
    # Their own team, or one above it; a person in two teams, either; nobody's team: none.
    assert [double_checked_by(TREE, u) for u in ("田中", "鈴木", "佐藤", "山田", "")] == ["企画部", "総務", "総務", "", ""]
    assert double_checked_by([g for g in TREE if g.name != "総務"], "鈴木") == ""
    # Nobody double-checks: nobody is.
    assert not any(double_checked_by([RequestGroup("第1班", users=("田中",))], u) for u in ("田中", "鈴木"))


def test_a_team_of_the_portal_knows_only_the_signed_in_person(monkeypatch):
    teams = [RequestGroup("港湾班", portal_group="pg-1", double_check=True), RequestGroup("第2課", users=("鈴木",))]
    monkeypatch.setattr(portal_groups, "is_member", lambda gid: False)
    me = lambda u: u == "鈴木"  # noqa: E731
    # The signed-in person not in its portal group: not theirs.
    assert double_checked_by(teams, "鈴木", me, portal_known=True) == ""
    monkeypatch.setattr(portal_groups, "is_member", lambda gid: gid == "pg-1")
    assert double_checked_by(teams, "鈴木", me, portal_known=True) == "港湾班"
    # Someone else's records, or the portal not read yet: counted (the safe side, reviewed).
    monkeypatch.setattr(portal_groups, "is_member", lambda gid: False)
    assert double_checked_by(teams, "山田", me, portal_known=True) == "港湾班"
    assert double_checked_by(teams, "鈴木", me, portal_known=False) == "港湾班"


def test_the_column_is_read_and_written():
    f = dict(DEFAULT_GROUP_FIELDS)
    rows = [{"GROUP_NAME": "A", "DOUBLE_CHECK": 1}, {"GROUP_NAME": "B", "DOUBLE_CHECK": 0}, {"GROUP_NAME": "C"},
            {"GROUP_NAME": "D", "DOUBLE_CHECK": "1"}, {"GROUP_NAME": "E", "DOUBLE_CHECK": "はい"}, {"GROUP_NAME": "b", "DOUBLE_CHECK": 1}]
    got = {g.name: g.double_check for g in groups_of(rows, f)}
    # A name given twice: on when either row is.
    assert got == {"A": True, "B": True, "C": False, "D": True, "E": True}
    types = {"GROUP_NAME": "esriFieldTypeString", "DOUBLE_CHECK": "esriFieldTypeSmallInteger"}
    assert group_attributes(RequestGroup("A", double_check=True), f, types, {})["DOUBLE_CHECK"] == 1
    assert group_attributes(RequestGroup("A"), f, types, {})["DOUBLE_CHECK"] == 0
    assert group_attributes(RequestGroup("A", double_check=True), f, {**types, "DOUBLE_CHECK": "esriFieldTypeString"}, {})["DOUBLE_CHECK"] == "1"
    # A table without the column: nothing written there.
    assert "DOUBLE_CHECK" not in group_attributes(RequestGroup("A", double_check=True), f, {"GROUP_NAME": "esriFieldTypeString"}, {})


def _teams_table(fake, with_column=True, rows=()):
    types = {"GROUP_NAME": "esriFieldTypeString", "MEMBERS": "esriFieldTypeString", "PARENT_GROUP": "esriFieldTypeString"}
    if with_column:
        types["DOUBLE_CHECK"] = "esriFieldTypeSmallInteger"
    layer = fake.add_layer(TEAMS, FakeLayer(types, ""))
    for a in rows:
        layer.add(a)
    return layer


def _store():
    return SimpleNamespace(groups=TEAMS, group_fields=dict(DEFAULT_GROUP_FIELDS))


def test_who_is_reviewed_is_read_from_the_teams_table():
    # No 撮像依頼 store with a teams table: everyone, as before.
    dc = double_check_of(None, [SimpleNamespace(groups=None)])
    assert dc.teams is None and dc.reviews("誰でも") and dc.by("誰でも") == "すべて" and "チームの表なし" in dc.note
    # A table without DOUBLE_CHECK (create_tables.py not run again yet): everyone.
    fake = FakeEsri()
    _teams_table(fake, with_column=False, rows=[{"GROUP_NAME": "第1班", "MEMBERS": "田中"}])
    dc = double_check_of(EsriClient(fake), [_store()])
    assert dc.teams is None and dc.reviews("田中") and "DOUBLE_CHECK なし" in dc.note
    # With it: the teams decide.
    fake = FakeEsri()
    _teams_table(fake, rows=[{"GROUP_NAME": "第1班", "MEMBERS": "田中", "DOUBLE_CHECK": 1}, {"GROUP_NAME": "第2班", "MEMBERS": "鈴木"}])
    dc = double_check_of(EsriClient(fake), [_store()], lambda u: u == "田中")
    assert (dc.by("田中"), dc.by("鈴木"), dc.reviews("鈴木"), dc.note) == ("第1班", "", False, "")
    # Not read (the server away): everyone, the safe side.
    dc = double_check_of(EsriClient(FakeEsri()), [_store()])
    assert dc.teams is None and dc.reviews("鈴木") and "読み込み不可" in dc.note


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, {"skipKinds": ["車両"]})
    yield w
    w.db.close()


def rule(*teams):
    return DoubleCheck(teams=tuple(teams))


ON = RequestGroup("第1班", users=("田中",), double_check=True)
OFF = RequestGroup("第2班", users=("鈴木",))


def test_records_of_a_team_without_double_check_are_sure_at_completion(world):
    book = world.book("鈴木")
    a = book.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶"))
    done = book.submit_work("d1", "d1.tif", mine_of("鈴木"), double_check=rule(ON, OFF))
    assert done == [] and done.sure == 1 and world.state(a.id) == DONE and not world.rows()
    # The same with no rule (everyone reviewed: no table): 確認待ち as before.
    b = book.submit(139.75, 35.65, FormValues(object="むらさめ", kind="船舶"))
    [r] = book.submit_work("d1", "d1.tif", mine_of("鈴木"))
    assert world.state(b.id) == WAITING and r.record_ids == (b.id,)


def test_an_area_does_not_wait_for_those_not_reviewed(world):
    tanaka, suzuki = world.book("田中"), world.book("鈴木")
    mine = tanaka.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶"))
    theirs = suzuki.submit(139.701, 35.601, FormValues(object="いずも", kind="船舶"))
    tanaka.reload()
    # 鈴木 still works there, but their records will be sure: the 地域 goes at once, with 田中's only.
    [r] = tanaka.submit_work("d1", "d1.tif", mine_of("田中"), double_check=rule(ON, OFF))
    assert r.record_ids == (mine.id,) and r.subjects == ("田中",) and world.state(theirs.id) == WORKING
    suzuki.reload()
    done = suzuki.submit_work("d1", "d1.tif", mine_of("鈴木"), double_check=rule(ON, OFF))
    assert done == [] and done.sure == 1 and world.state(theirs.id) == DONE and len(world.rows()) == 1


def test_records_left_waiting_for_someone_not_reviewed_after_all_are_queued_then(world):
    tanaka, suzuki = world.book("田中"), world.book("鈴木")
    mine = tanaka.submit(139.70, 35.60, FormValues(object="あおば", kind="船舶"))
    theirs = suzuki.submit(139.701, 35.601, FormValues(object="いずも", kind="船舶"))
    tanaka.reload()
    # Both double-checked then: 田中's wait for 鈴木.
    both = RequestGroup("第2班", users=("鈴木",), double_check=True)
    assert tanaka.submit_work("d1", "d1.tif", mine_of("田中"), double_check=rule(ON, both)) == []
    assert world.state(mine.id) == WAITING and not world.rows()
    # 第2班 turned off meanwhile: 鈴木's are sure, and 田中's waiting ones go in the queue now (not left waiting for ever).
    suzuki.reload()
    done = suzuki.submit_work("d1", "d1.tif", mine_of("鈴木"), double_check=rule(ON, OFF))
    assert [r.record_ids for r in done] == [(mine.id,)] and done.sure == 1 and world.state(theirs.id) == DONE
    # Done again: nothing put twice.
    assert suzuki.submit_work("d1", "d1.tif", mine_of("鈴木"), double_check=rule(ON, OFF)) == [] and len(world.rows()) == 1
