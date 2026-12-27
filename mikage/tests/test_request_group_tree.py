"""
依頼グループの階層とポータルのグループ (2026-12-05, 撮像依頼の承認制: tsudo 「依頼グループも階層にするべきかな」,
「依頼グループなんだけど、メンバーさ、ポータル側のチーム？グループ？と連接できないかな」): the tree (membership up,
filters down, loops refused, moving among siblings, a rename carried to the children), the rows written, and the
groups linked to a portal group (the signed-in person's portal groups, kept and read again).
"""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import pytest

from mikage.core import edit_stamp, portal_groups, sign_in
from mikage.core.esri import EsriClient, EsriError
from mikage.core.portal_groups import PortalGroup
from mikage.core.request.groups import (
    DEFAULT_GROUP_FIELDS, MINE, NO_GROUP, RequestGroup, ancestors, below, check_group, children_of, depths, direct, first_group,
    group_attributes, listed, load_groups, matches, mine, move_in_tree, save_group, shown_mine, tree, widen,
)
from mikage.tests.fake_esri import FakeEsri, FakeLayer

F = DEFAULT_GROUP_FIELDS
GROUPS = "https://gis.example.co.jp/server/rest/services/Req/FeatureServer/21"
PORTAL = "https://gis.example.co.jp/portal"
TYPES = {"GROUP_NAME": "esriFieldTypeString", "MEMBERS": "esriFieldTypeString", "SORT_ORDER": "esriFieldTypeInteger",
         "ACTIVE": "esriFieldTypeSmallInteger", "NOTE": "esriFieldTypeString", "PARENT_GROUP": "esriFieldTypeString",
         "PORTAL_GROUP": "esriFieldTypeString"}


def org(*rows):
    """Groups of (name, parent, members), numbered in that order."""
    return [RequestGroup(n, tuple(m.split()) if m else (), float(k + 1), object_ids=(k + 1,), parent=p)
            for k, (n, p, m) in enumerate(rows)]


#: 運用部 ▸ 第1課 ▸ 第1係, 運用部 ▸ 第2課, and 企画部 on its own.
TREE = org(("運用部", "", "bucho"), ("第1課", "運用部", "tsudo yamada"), ("第2課", "運用部", "sato"), ("企画部", "", "kikaku"),
           ("第1係", "第1課", "kakari"))


@pytest.fixture(autouse=True)
def clean():
    portal_groups.forget()
    sign_in.set_rules([])
    yield
    portal_groups.forget()
    sign_in.set_rules([])


def test_the_tree_and_the_way_up_and_down():
    assert [(g.name, d) for g, d in tree(TREE)] == [("運用部", 0), ("第1課", 1), ("第1係", 2), ("第2課", 1), ("企画部", 0)]
    assert depths(TREE)["第1係"] == 2
    assert ancestors(TREE, "第1係") == ["第1課", "運用部"]
    assert below(TREE, "運用部") == ["第1課", "第2課", "第1係"]
    assert children_of(TREE, "運用部") == ["第1課", "第2課"]
    # The lists show the tree; names only seen on requests come after.
    assert listed(TREE, ["旧体制"]) == ["運用部", "第1課", "第1係", "第2課", "企画部", "旧体制"]
    # A parent not in the table, or a loop, leaves the groups at the top (none is lost).
    loop = org(("A", "B", ""), ("B", "A", ""), ("C", "なし", ""))
    assert sorted(g.name for g, _d in tree(loop)) == ["A", "B", "C"]
    assert ancestors(loop, "A") == ["B"]


def test_membership_goes_up_and_the_filters_go_down():
    # The people of 第1課 are people of 運用部 (自分のグループ, the teams of 管理番号リスト).
    assert direct(TREE, "tsudo") == ["第1課"]
    assert mine(TREE, "tsudo") == ["運用部", "第1課"]
    # 自分のグループ shows one's groups, those above (their own requests) and those below one's own.
    assert shown_mine(TREE, "tsudo") == ["運用部", "第1課", "第1係"]
    assert shown_mine(TREE, "bucho") == ["運用部", "第1課", "第2課", "第1係"]
    # A group chosen shows the groups under it too.
    assert widen(TREE, "運用部") == ("運用部", "第1課", "第2課", "第1係")
    assert widen(TREE, "第2課") == "第2課"
    assert widen(TREE, [MINE, "第1課", NO_GROUP]) == (MINE, "第1課", "第1係", NO_GROUP)
    assert widen(TREE, None) is None
    assert matches("第1係", widen(TREE, ["運用部"]))
    assert not matches("企画部", widen(TREE, ["運用部"]))
    assert matches("運用部", MINE, shown_mine(TREE, "tsudo")) and not matches("第2課", MINE, shown_mine(TREE, "tsudo"))
    # A new request starts in one's own group, not the one above.
    assert first_group(TREE, "tsudo") == "第1課"


def test_loops_and_missing_parents_are_refused():
    def problems(g):
        return check_group(g, TREE)

    assert problems(RequestGroup("第3課", parent="運用部")) == []
    assert problems(RequestGroup("第3課", parent="なし")) == ["親チーム「なし」が一覧になし"]
    assert problems(RequestGroup("運用部", object_ids=(1,), parent="運用部")) == ["自分自身は親チームに設定不可"]
    # Under one of its own groups: a loop (also when renamed in the same save).
    assert problems(RequestGroup("運用部", object_ids=(1,), parent="第1係")) == ["配下のチーム「第1係」は親チームに設定不可（輪になる）"]
    assert problems(RequestGroup("運用本部", object_ids=(1,), parent="第2課"))[0].startswith("配下のチーム「第2課」")
    assert problems(RequestGroup("第1係", object_ids=(5,), parent="企画部")) == []
    assert problems(RequestGroup("x", portal_group="p" * 65)) == ["ポータルのグループの ID は 64 文字まで"]


def test_moving_among_siblings():
    # 第2課 up: before 第1課 (with 第1係 still under 第1課); all numbered along the new tree.
    changes = {g.name: g.order for g in move_in_tree(TREE, "第2課", -1)}
    assert changes == {"第2課": 2.0, "第1課": 3.0, "第1係": 4.0, "企画部": 5.0}
    assert move_in_tree(TREE, "第1課", -1) == []          # the first under 運用部
    assert move_in_tree(TREE, "第1係", 1) == []           # alone under 第1課
    assert {g.name for g in move_in_tree(TREE, "運用部", 1)} == {"運用部", "第1課", "第1係", "第2課", "企画部"}


def test_rows_written():
    g = RequestGroup("第3課", ("a",), 6.0, parent=" 運用部 ", portal_group=" 0123abcd ")
    assert group_attributes(g, F, TYPES, {}) == {"GROUP_NAME": "第3課", "MEMBERS": "a", "SORT_ORDER": 6, "ACTIVE": 1,
                                                 "NOTE": None, "PARENT_GROUP": "運用部", "PORTAL_GROUP": "0123abcd"}
    fake = FakeEsri()
    layer = fake.add_layer(GROUPS, FakeLayer(dict(TYPES), "esriGeometryNone"))
    for name, parent in (("運用部", None), ("第1課", "運用部"), ("第2課", "運用部 "), ("企画部", None)):
        layer.add({"GROUP_NAME": name, "PARENT_GROUP": parent})
    client = EsriClient(fake)
    assert {g.name: g.parent for g in load_groups(client, GROUPS, F, None)} == {"運用部": "", "第1課": "運用部", "第2課": "運用部",
                                                                                 "企画部": ""}
    # A table made before 2026-12-05 (no PARENT_GROUP): told, not saved without it.
    old = FakeEsri()
    old.add_layer(GROUPS, FakeLayer({k: v for k, v in TYPES.items() if k not in ("PARENT_GROUP", "PORTAL_GROUP")}, "esriGeometryNone"))
    with pytest.raises(ValueError, match="PARENT_GROUP"):
        save_group(EsriClient(old), GROUPS, F, RequestGroup("第3課", parent="運用部"))


# --- ポータルのグループ ------------------------------------------------------------------------

class Portal:
    """A portal's REST pages: the signed-in person's groups, the organization's groups (paged) and a group's members."""

    def __init__(self, groups_in_self=True, user_list=True, readable=True):
        self.groups_in_self, self.user_list, self.readable = groups_in_self, user_list, readable
        self.asked: list[str] = []
        self.own = [{"id": "g-kacho", "title": "第1課", "userMembership": {"username": "tsudo@CORP", "memberType": "member"}},
                    {"id": "g-matome", "title": "第1課 まとめ役", "userMembership": {"memberType": "admin"}}]
        self.org = [{"id": f"g-{k:03d}", "title": f"グループ{k:03d}"} for k in range(150)]

    def __call__(self, url: str, form: dict) -> bytes:
        path = urlsplit(url).path.split("/sharing/rest", 1)[1]
        self.asked.append(path)
        if path == "/community/self":
            me = {"username": "tsudo@CORP", "orgId": "ORG1"}
            if self.groups_in_self:
                me["groups"] = self.own
            return json.dumps(me).encode()
        if path == "/community/users/tsudo%40CORP" or path == "/community/users/tsudo@CORP":
            return json.dumps({"username": "tsudo@CORP", "groups": self.own}).encode()
        if path == "/community/groups":
            assert form["q"] == "orgid:ORG1"
            start, num = int(form["start"]), int(form["num"])
            page = self.org[start - 1:start - 1 + num]
            nxt = start + num if start - 1 + num < len(self.org) else -1
            return json.dumps({"results": page, "nextStart": nxt}).encode()
        if path.endswith("/userList"):
            if not self.user_list:
                return json.dumps({"error": {"code": 400, "message": "Unable to find resource"}}).encode()
            if not self.readable:
                return json.dumps({"error": {"code": 403, "message": "You do not have permissions"}}).encode()
            return json.dumps({"users": [{"username": "yamada@CORP", "fullName": "山田", "memberType": "member"},
                                         {"username": "tsudo@CORP", "fullName": "", "memberType": "admin"}],
                               "nextStart": -1}).encode()
        if path.endswith("/users"):
            if not self.readable:
                return json.dumps({"error": {"code": 403, "message": "You do not have permissions"}}).encode()
            return json.dumps({"owner": "boss@CORP", "admins": ["tsudo@CORP"], "users": ["yamada@CORP", "tsudo@CORP"]}).encode()
        raise AssertionError(path)


def test_the_persons_groups_the_organizations_and_the_members():
    portal = Portal()
    client = EsriClient(portal)
    user, own, org_id = portal_groups.own_groups(client, PORTAL)
    assert (user, org_id) == ("tsudo@CORP", "ORG1")
    assert [(g.id, g.title, g.member_type) for g in own] == [("g-kacho", "第1課", "member"), ("g-matome", "第1課 まとめ役", "admin")]
    # An older portal without groups on community/self: asked on the user's page.
    older = Portal(groups_in_self=False)
    assert [g.id for g in portal_groups.own_groups(EsriClient(older), PORTAL)[1]] == ["g-kacho", "g-matome"]
    assert older.asked[1].startswith("/community/users/")
    # The organization's groups, every page.
    found = portal_groups.search_groups(client, PORTAL, "ORG1")
    assert len(found) == 150 and found[0].title == "グループ000"
    # Members: userList, else the older …/users; refused when one may not read them.
    assert [m.shown for m in portal_groups.group_members(client, PORTAL, "g-kacho")] == ["tsudo@CORP", "yamada@CORP（山田）"]
    assert [(m.username, m.member_type) for m in portal_groups.group_members(EsriClient(Portal(user_list=False)), PORTAL, "g")] == [
        ("boss@CORP", "owner"), ("tsudo@CORP", "admin"), ("yamada@CORP", "member")]
    with pytest.raises(EsriError):
        portal_groups.group_members(EsriClient(Portal(readable=False)), PORTAL, "g-x")


def test_the_people_of_linked_groups_written_out(monkeypatch):
    """For a tool that asks of anyone (通知のメール): not `has`, which tells of the signed-in person only."""
    from mikage.core.request.groups import with_members

    monkeypatch.setattr(portal_groups, "portal_of", lambda url: PORTAL)
    monkeypatch.setattr(portal_groups, "is_member", lambda group: True)
    groups = [RequestGroup("第1課", portal_group="g-kacho", coordinators=("bucho",)), RequestGroup("第2課", users=("sato",), coordinator_group="g-matome")]
    out, unread = with_members(EsriClient(Portal()), "https://x/FeatureServer/2", groups)
    assert [(g.users, g.coordinators) for g in out] == [(("tsudo", "yamada"), ("bucho",)), (("sato",), ("tsudo", "yamada"))] and unread == []
    assert out[0].has("yamada") and not out[0].has("someone") and not out[1].coordinates("sato")
    out, unread = with_members(EsriClient(Portal(readable=False)), "https://x/FeatureServer/2", groups)
    assert [(g.users, g.coordinators) for g in out] == [((), ("bucho",)), (("sato",), ())] and unread == ["第1課", "第2課"]
    assert not out[0].has("yamada")
    assert [portal_groups.windows_name(n) for n in ("yamada@CORP", "CORP\\yamada", "yamada")] == ["yamada"] * 3


def test_known_groups_are_kept_read_again_when_old_and_kept_on_failure():
    portal = Portal()
    client = EsriClient(portal)
    told = []
    portal_groups.listen(lambda *a: told.append(a))
    assert portal_groups.refresh(client, PORTAL, now=lambda: 1000.0) == ""
    assert portal_groups.is_member("g-kacho") and not portal_groups.is_member("g-other") and not portal_groups.is_member("")
    assert portal_groups.user_of(PORTAL) == "tsudo@CORP" and told[-1][0] == PORTAL
    # Fresh: not asked again; old: asked again.
    n = len(portal.asked)
    portal_groups.refresh(client, PORTAL, now=lambda: 1000.0 + portal_groups.MAX_AGE_S - 1)
    assert len(portal.asked) == n
    portal.own = portal.own[1:]
    portal_groups.refresh(client, PORTAL, now=lambda: 1000.0 + portal_groups.MAX_AGE_S + 1)
    assert not portal_groups.is_member("g-kacho")

    # A portal that cannot be reached keeps the groups read before.
    def down(url, form):
        raise EsriError("つながらない")

    assert portal_groups.refresh(EsriClient(down), PORTAL, max_age_s=0).startswith("ポータルのグループは取得不可")
    assert portal_groups.is_member("g-matome")
    assert portal_groups.titles([PortalGroup("g-new", "新しい")]) == {"g-matome": "第1課 まとめ役", "g-new": "新しい"}


def test_a_linked_group_has_the_portal_groups_people(monkeypatch):
    monkeypatch.setattr(edit_stamp, "user_name", lambda: "tsudo")
    groups = [RequestGroup("運用部", ("bucho",), 1.0, object_ids=(1,)),
              RequestGroup("第1課", ("someone",), 2.0, object_ids=(2,), parent="運用部", portal_group="g-kacho"),
              RequestGroup("第2課", ("tsudo",), 3.0, object_ids=(3,), parent="運用部", portal_group="g-dainika")]
    # Not known yet: in no linked group (MEMBERS is not used for them).
    assert mine(groups, "tsudo") == []
    portal_groups.set_known(PORTAL, "tsudo@CORP", [PortalGroup("g-kacho", "第1課")], 1.0)
    assert direct(groups, "tsudo") == ["第1課"] and mine(groups, "tsudo") == ["運用部", "第1課"]


def test_reading_the_groups_reads_the_persons_portal_groups_when_one_is_linked():
    problems: list = []
    sign_in.set_rules(sign_in.sign_in_rules_of([{"method": "iwa", "portal": PORTAL}], problems))
    assert not problems and portal_groups.portal_of(GROUPS) == PORTAL
    fake = FakeEsri()
    layer = fake.add_layer(GROUPS, FakeLayer(dict(TYPES), "esriGeometryNone"))
    layer.add({"GROUP_NAME": "第1課", "MEMBERS": "", "PORTAL_GROUP": "g-kacho"})
    portal = Portal()

    def send(url, form):
        return portal(url, form) if "/sharing/rest/" in url else fake(url, form)

    groups = load_groups(EsriClient(send), GROUPS, F, None)
    assert groups[0].linked and groups[0].has("tsudo") and "/community/self" in portal.asked
    # Without a linked group the portal is not asked.
    layer.rows[0]["attributes"]["PORTAL_GROUP"] = None
    portal.asked.clear()
    portal_groups.forget()
    load_groups(EsriClient(send), GROUPS, F, None)
    assert portal.asked == []
    # No signIn entry for the server: nothing to link to.
    sign_in.set_rules([])
    assert portal_groups.portal_of(GROUPS) is None
