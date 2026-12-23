"""
チームでの共有 of the dashboards (tsudo 2026-12-23, card 「全部作る」): TBL_DASHBOARD's SHARED_WITH, the teams and people who
save a dashboard (編集できる) or find it under 「共有された」 (見るだけ), and its 作成者 handed over (core/dashboard_sharing.py).
"""
from __future__ import annotations

import json

import pytest

from mikage.core import dashboard_revisions as past
from mikage.core import dashboards as dash
from mikage.core.dashboard_sharing import EDIT, VIEW, Member, Viewer, handed_over, members_of, members_text, rename_team
from mikage.core.esri import ConflictError, EsriError
from mikage.core.request.api import user_teams
from mikage.core.request.groups import DEFAULT_GROUP_FIELDS
from mikage.core.sources import EsriSource
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_dashboard_talk import REVISIONS, ROOT, history, ok, save, why
from mikage.tests.test_dashboards import FIELDS, LAYOUT, URL, Env, HtmlGuard

S = "esriFieldTypeString"
TEAMS = "https://x/arcgis/rest/services/Requests/FeatureServer/5"
SHARED = {**FIELDS, "SHARED_WITH": S}
SEA, SEA_1 = {"kind": "team", "name": "海上部", "role": EDIT}, {"kind": "team", "name": "海上1課", "role": EDIT}
YAMADA = {"kind": "user", "name": "yamada", "role": VIEW}


class Store:
    groups, group_fields = TEAMS, dict(DEFAULT_GROUP_FIELDS)


class ShareEnv(Env):
    """With the teams of 撮像依頼 and the person's 担当."""

    def __init__(self, fake, user, admin=False):
        super().__init__(fake, user)
        self.admin, self.asked = admin, 0

    def teams(self):
        self.asked += 1
        return user_teams(self.client(), [Store()], self.name)[1]

    def allows(self, feature):
        assert feature == dash.HAND_OVER
        return self.admin

    def revisions(self):
        return EsriSource(ROOT + "2", dict(past.DEFAULT_REVISION_FIELDS)) if ROOT + "2" in self.fake.layers else None


@pytest.fixture
def table():
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer(dict(SHARED), "esriGeometryNull"))
    teams = fake.add_layer(TEAMS, FakeLayer({n: S for n in DEFAULT_GROUP_FIELDS.values()}, "esriGeometryNull"))
    for name, parent, users in (("海上部", None, "sato"), ("海上1課", "海上部", "tanaka, ito"), ("航空班", None, "yamada")):
        teams.add({"GROUP_NAME": name, DEFAULT_GROUP_FIELDS["parent"]: parent, DEFAULT_GROUP_FIELDS["users"]: users, "ACTIVE": 1})
    return fake, layer


def of(fake, user, **more):
    return dash.Dashboards(ShareEnv(fake, user, **more))


def share(d, item, members=None, **more):
    return ok(d.handle("POST", "/share", {}, {"id": item["id"], **({} if members is None else {"members": members}), **more}))["item"]


def listed(d):
    return {x["title"]: x["role"] for x in ok(d.handle("GET", "/list", {}, None))["items"]}


def test_the_column_s_text():
    members = (Member("team", "海上部", EDIT), Member("user", "yamada", VIEW), Member("team", "<A> & B", VIEW))
    text = members_text(members)
    assert members_of(text) == members and not set("<>&") & set(text) and members_text(()) is None
    assert json.loads(text)[0] == {"team": "海上部", "role": "edit"}
    # What a hand wrote wrong is left out, nobody twice, and an unknown right is the least.
    assert members_of('[{"team": "A"}, 5, {"role": "edit"}, {"user": " "}, {"team": "a", "role": "edit"}, {"user": "A", "role": "all"}]') == (
        Member("team", "A", VIEW), Member("user", "A", VIEW))
    assert members_of("{") == members_of('{"team": "A"}') == members_of(None) == ()
    # The person's own name and their teams: the most either gives; the teams are asked for only when it depends on them.
    asked = []
    viewer = Viewer("Yamada", lambda: asked.append(1) or ["海上部"])
    assert viewer.role("YAMADA", members) == "owner" and viewer.role("suzuki", [Member("user", "YAMADA", EDIT), Member("team", "海上部", VIEW)]) == EDIT
    assert viewer.role("suzuki", [Member("user", "yamada", VIEW)]) == VIEW and not asked
    assert viewer.role("suzuki", members) == EDIT and viewer.role("suzuki", [Member("team", "陸上班", EDIT)]) == "" and asked == [1]
    assert handed_over(members, "suzuki", "YAMADA") == (Member("user", "suzuki", EDIT), members[0], members[2])


def test_shared_with_teams_and_people(table):
    fake, layer = table
    suzuki, tanaka, sato, yamada = (of(fake, n) for n in ("suzuki", "tanaka", "sato", "yamada"))
    port, own = save(suzuki, title="港の週のまとめ", shared=False), save(suzuki, title="下書き", shared=False)
    assert port["role"] == "owner" and port["members"] == [] and listed(tanaka) == {}
    # A 部 is its 課's people too; a 課 is not the 部's.
    now = share(suzuki, port, [SEA, YAMADA, {"kind": "user", "name": "SUZUKI", "role": EDIT}])
    assert now["members"] == [SEA, YAMADA] and now["revision"] == 1 and "layout" not in now
    assert listed(tanaka) == listed(sato) == {"港の週のまとめ": EDIT} and listed(yamada) == {"港の週のまとめ": VIEW}
    assert listed(suzuki) == {"港の週のまとめ": "owner", "下書き": "owner"} and listed(of(fake, "nobody")) == {}
    share(suzuki, port, [SEA_1])
    assert listed(tanaka) == {"港の週のまとめ": EDIT} and listed(sato) == listed(yamada) == {}
    # In everyone's list as well; the rest of the people stays.
    assert share(suzuki, port, shared=True)["members"] == [SEA_1] and listed(sato) == {"港の週のまとめ": ""}
    answer = ok(suzuki.handle("GET", "/list", {}, None))
    assert answer["sharing"] is True and answer["administers"] is False
    # With nobody any more: the column is empty (not `[]`: the list asks for the rows that have one).
    share(suzuki, port, [])
    assert layer.rows[0]["attributes"]["SHARED_WITH"] is None
    assert ok(suzuki.handle("GET", "/one", {"id": [own["id"]]}, None))["item"]["members"] == []


def test_layouts_name_what_is_shared_with_the_asker(table):
    """影響範囲: `/layouts` hides the title of somebody else's own dashboard, not of one shared with the asker."""
    fake, _layer = table
    suzuki, yamada = of(fake, "suzuki"), of(fake, "yamada")
    given, own = (suzuki.handle("POST", "/save", {}, {"title": t, "shared": False, "layout": LAYOUT})[1]["item"] for t in ("班の様子", "下書き"))
    share(suzuki, given, [{"kind": "user", "name": "yamada", "role": "view"}])
    got = {x["id"]: x for x in yamada.handle("GET", "/layouts", {}, None)[1]["items"]}
    assert got[given["id"]]["title"] == "班の様子" and "hidden" not in got[given["id"]]
    assert got[own["id"]]["title"] == "" and got[own["id"]]["hidden"] and got[own["id"]]["members"] == []


def test_who_may_edit_saves_it_and_the_rest_is_the_owner_s(table):
    fake, layer = table
    fake.add_layer(ROOT + "2", FakeLayer(dict(REVISIONS), "esriGeometryNull"))
    suzuki, tanaka, yamada = (of(fake, n) for n in ("suzuki", "tanaka", "yamada"))
    port = save(suzuki, title="港の週のまとめ", shared=False)
    share(suzuki, port, [SEA, YAMADA])
    # 編集できる: saved as the 作成者's still, and never shown to others by it.
    saved = save(tanaka, id=port["id"], revision=1, title="港の週報", shared=True, changes="題名を変更")
    assert (saved["owner"], saved["role"], saved["mine"], saved["revision"], saved["shared"]) == ("suzuki", EDIT, False, 2, False)
    assert saved["members"] == [SEA, YAMADA] and [x["user"] for x in history(suzuki, port)] == ["tanaka", "suzuki"]
    # Two at once: the later one is told.
    with pytest.raises(ConflictError):
        suzuki.handle("POST", "/save", {}, {"id": port["id"], "revision": 1, "title": "古い", "layout": LAYOUT})
    # A change of the people is not a save: whoever is editing saves on.
    share(suzuki, port, [SEA])
    assert save(tanaka, id=port["id"], revision=2)["revision"] == 3
    # 見るだけ, and nobody in particular.
    for d in (yamada, of(fake, "nobody")):
        assert "「編集できる」で共有された人以外は変更不可" in why(d.handle("POST", "/save", {}, {"id": port["id"], "revision": 3, "title": "x", "layout": LAYOUT}))
    for body in ({"members": []}, {"shared": True}):
        assert why(tanaka.handle("POST", "/share", {}, {"id": port["id"], **body})) == "共有の相手の変更は作成者（suzuki）のみ可能"
    assert "削除不可" in why(tanaka.handle("POST", "/delete", {}, {"id": port["id"]}))
    assert len(layer.rows) == 1


def test_what_is_refused(table):
    fake, layer = table
    suzuki = of(fake, "suzuki")
    port = save(suzuki)
    for members in ("海上部", [5], [{"kind": "team", "name": "", "role": EDIT}], [{"kind": "all", "name": "A", "role": EDIT}], [{**SEA, "role": "owner"}],
                    [{**SEA, "name": "A" * 300}]):
        assert why(suzuki.handle("POST", "/share", {}, {"id": port["id"], "members": members})) == "共有の相手の指定に誤り"
    info = layer.info
    layer.info = lambda: {**info(), "fields": [{**f, "length": 100} if f["name"] == "SHARED_WITH" else f for f in info()["fields"]]}
    many = [{"kind": "user", "name": f"user{i}", "role": VIEW} for i in range(9)]
    assert "多すぎ" in why(suzuki.handle("POST", "/share", {}, {"id": port["id"], "members": many}))
    with pytest.raises(EsriError, match="E302"):
        suzuki.handle("POST", "/share", {}, {"id": "DB-00000000", "members": []})
    assert layer.rows[0]["attributes"].get("SHARED_WITH") is None


def test_the_owner_handed_over(table):
    fake, _layer = table
    suzuki, tanaka, boss = of(fake, "suzuki"), of(fake, "tanaka"), of(fake, "boss", admin=True)
    port = save(suzuki, shared=False)
    share(suzuki, port, [SEA, YAMADA])
    assert why(tanaka.handle("POST", "/owner", {}, {"id": port["id"], "owner": "tanaka"})) == "作成者の変更は作成者（suzuki）か担当「管理者」のみ可能"
    assert "入力" in why(suzuki.handle("POST", "/owner", {}, {"id": port["id"], "owner": " "}))
    now = ok(suzuki.handle("POST", "/owner", {}, {"id": port["id"], "owner": "yamada"}))["item"]
    # The one before goes on editing; the new one is no longer among those it is shared with.
    assert (now["owner"], now["role"], now["revision"]) == ("yamada", EDIT, 1)
    assert now["members"] == [{"kind": "user", "name": "suzuki", "role": EDIT}, SEA]
    assert "作成者（yamada）のみ可能" in why(suzuki.handle("POST", "/share", {}, {"id": port["id"], "members": []}))
    # The 作成者 has left: a 管理者 names another.
    assert ok(boss.handle("GET", "/list", {}, None))["administers"] is True
    now = ok(boss.handle("POST", "/owner", {}, {"id": port["id"], "owner": "tanaka"}))["item"]
    assert (now["owner"], now["role"]) == ("tanaka", "") and ok(tanaka.handle("POST", "/delete", {}, {"id": port["id"]}))


def test_the_teams_could_not_be_read(table):
    fake, _layer = table
    suzuki, tanaka = of(fake, "suzuki"), of(fake, "tanaka")
    port = save(suzuki, shared=False)
    share(suzuki, port, [SEA])
    save(tanaka, title="自分の")
    del fake.layers[TEAMS]
    answer = ok(tanaka.handle("GET", "/list", {}, None))
    assert [x["title"] for x in answer["items"]] == ["自分の"] and "チームに共有されたダッシュボードは出せず" in answer["note"]
    assert "編集できるか確かめられず" in why(tanaka.handle("POST", "/save", {}, {"id": port["id"], "revision": 1, "title": "x", "layout": LAYOUT}))
    # Its 作成者 does not depend on them, and nothing is asked in vain.
    assert suzuki.env.asked == 0 and save(suzuki, id=port["id"], revision=1)["revision"] == 2 and "note" not in ok(suzuki.handle("GET", "/list", {}, None))


def test_a_table_without_the_column():
    """As before 2026-12-23: only its 作成者 saves it, and the page has no choice of people."""
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer(dict(FIELDS), "esriGeometryNull"))
    suzuki = of(fake, "suzuki")
    port = save(suzuki, shared=False)
    assert ok(suzuki.handle("GET", "/list", {}, None))["sharing"] is False and port["members"] == []
    assert "SHARED_WITH" in why(suzuki.handle("POST", "/share", {}, {"id": port["id"], "members": [SEA]}))
    assert share(suzuki, port, [], shared=True)["shared"] is True
    refused = of(fake, "tanaka").handle("POST", "/save", {}, {"id": port["id"], "revision": 1, "title": "x", "layout": LAYOUT})
    assert why(refused) == "作成者（suzuki）以外は変更不可。「複製」で自分のダッシュボードとして保存"
    assert ok(suzuki.handle("POST", "/owner", {}, {"id": port["id"], "owner": "tanaka"}))["item"]["owner"] == "tanaka"
    assert "SHARED_WITH" not in layer.rows[0]["attributes"] and rename_team(suzuki.env.client(), suzuki.env.table, "海上部", "海洋部") == 0


def test_a_renamed_team_is_renamed_here_too(table):
    fake, layer = table
    suzuki = of(fake, "suzuki")
    a, b = save(suzuki, title="A"), save(suzuki, title="B")
    save(suzuki, title="C")
    share(suzuki, a, [SEA, {"kind": "team", "name": "海洋部", "role": VIEW}, YAMADA])
    share(suzuki, b, [{"kind": "user", "name": "海上部", "role": VIEW}])
    client, source = suzuki.env.client(), suzuki.env.table
    assert rename_team(client, source, "海上部", "海洋部") == 1
    assert members_of(layer.rows[0]["attributes"]["SHARED_WITH"]) == (Member("team", "海洋部", EDIT), Member("user", "yamada", VIEW))
    assert rename_team(client, source, "海上部", "海洋部") == rename_team(client, None, "海洋部", "海") == rename_team(client, source, "海洋部", " ") == 0


def test_names_the_server_takes_for_html():
    fake = HtmlGuard(r"[<>&]|=\s*[\"\\]|javascript:")
    layer = fake.add_layer(URL, FakeLayer(dict(SHARED), "esriGeometryNull"))
    suzuki = of(fake, "suzuki")
    port = save(suzuki, shared=False)
    odd = [{"kind": "team", "name": "<A> & javascript:B", "role": EDIT}]
    assert share(suzuki, port, odd)["members"] == odd and members_of(layer.rows[0]["attributes"]["SHARED_WITH"])[0].name == "<A> & javascript:B"
