"""担当と使用できる機能: the roles, what each lets a person see, and the portal's groups their people join (roleGroups)."""
import pytest

from mikage.core import audit, portal_groups, roles
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, UnreachableError
from mikage.core.health import NOTE, OK, PROBLEM, check_all
from mikage.tests.fake_portal import GROUPS, PORTAL, SETTINGS, SIGN_IN, FakePortal


@pytest.fixture(autouse=True)
def clean():
    portal_groups.forget()
    yield
    portal_groups.forget()


def setup(groups=GROUPS):
    portal = FakePortal()
    config, problems = parse_config({"signIn": SIGN_IN, "roleGroups": {"groups": groups}})
    assert problems == []
    return portal, EsriClient(portal), config.role_groups


def test_the_roles_and_their_codes():
    assert [r.code for r in roles.ROLES] == ["PLANNER", "REQUESTER", "OBSERVER", "INTERPRETER", "TRAINER", "INSTRUCTOR", "ADMIN"]
    assert roles.clean_codes(["admin", " observer ", "NOPE", 3, "OBSERVER"]) == ["OBSERVER", "ADMIN"]
    assert roles.codes_of(["管理者", "画像判読", "夜間当番"]) == ["INTERPRETER", "ADMIN"]
    assert roles.names_of(["ADMIN", "PLANNER"]) == ["撮像計画の担当", "管理者"]
    # Each role has a line saying what it is for; every permission some role gives.
    assert all(r.hint for r in roles.ROLES)
    assert set().union(*(r.permissions for r in roles.ROLES)) == set(roles.PERMISSION_LABELS)


def test_what_each_role_sees():
    # Not listed: for everyone.
    assert roles.allows("画像カタログ", []) and roles.allows("画像カタログ", ["REQUESTER"])
    # No role: everything but the administrators'.
    assert roles.allows("撮像計画ファイル出力", []) and roles.allows("観測記録", [])
    assert not roles.allows("接続と表の点検…", []) and not roles.allows("observations.clear", [])
    # The person who asks for images does not plan, record or check the tables.
    asker = ["REQUESTER"]
    assert roles.allows("requests.edit", asker)
    assert not any(roles.allows(f, asker) for f in ("撮像計画ファイル出力", "schedule.answer", "観測記録", "接続と表の点検…"))
    # The observer does not write the plan files (tsudo: 「観測結果の担当が計画のシステム入力とかやらない」).
    observer = ["OBSERVER"]
    assert roles.allows("観測記録", observer) and roles.allows("分類体系の編集", observer)
    assert not roles.allows("撮像計画ファイル出力", observer) and not roles.allows("requests.edit", observer)
    # 観測記録: the trainers look at the records and the AI results; recording and judging the results only the observers'.
    trainer = ["TRAINER"]
    assert roles.allows("観測記録", trainer) and roles.allows("ai_results.train", trainer)
    assert not roles.allows("observations.record", trainer) and not roles.allows("ai_results.import", trainer)
    assert roles.allows("observations.record", observer) and not roles.allows("ai_results.train", observer)
    # As many as the person likes: what any of them has.
    both = ["PLANNER", "ADMIN"]
    assert roles.allows("撮像計画ファイル出力", both) and roles.allows("監査ログ…", both) and not roles.allows("観測記録", both)
    # Unknown codes count as none.
    assert roles.allows("観測記録", ["NIGHT"]) and not roles.allows("監査ログ…", ["NIGHT"])
    # 判読練習の指導者: makes the exercises from the records (the observation dock too) and reads everyone's results.
    instructor = ["INSTRUCTOR"]
    assert roles.allows("判読の練習の問題を作成…", instructor) and roles.allows("判読の練習の成績…", instructor)
    assert roles.allows("観測記録", instructor) and not roles.allows("撮像計画ファイル出力", instructor)
    assert not roles.allows("判読の練習の問題を作成…", observer) and not roles.allows("判読の練習の成績…", ["INTERPRETER"])
    # Every Processing tool that is a feature is listed.
    assert set(roles.ALGORITHM_FEATURES.values()) <= set(roles.FEATURES)


def test_a_feature_not_offered_says_which_roles_have_it():
    assert roles.refusal("撮像計画ファイル出力") == "担当「撮像計画の担当」の機能（メニュー「担当と個人設定…」で担当を選ぶと使用可能）"
    assert "「撮像計画の担当」「撮像を依頼する人」" in roles.refusal("requests.edit")
    assert roles.refusal("画像カタログ") == ""


def test_settings_of_the_groups():
    c, problems = parse_config(SETTINGS)
    assert problems == [] and c.role_groups.groups == GROUPS and roles.portal_for(c.role_groups, c.sign_in) == PORTAL
    # The portal named (from its page's address), codes in any case; a role left out stays on the PC.
    c, problems = parse_config({"signIn": SIGN_IN, "roleGroups": {"portal": PORTAL + "/home/", "groups": {"planner": " 0a1b "}}})
    assert problems == [] and c.role_groups == roles.RoleGroups({"PLANNER": "0a1b"}, PORTAL)
    # What cannot be used is told, and the rest used.
    c, problems = parse_config({"signIn": SIGN_IN, "roleGroups": {"groups": {
        "PLANNER": "g1", "NIGHT": "g2", "ADMIN": "https://x/home/group.html?id=g3", "OBSERVER": "g1"}}})
    assert c.role_groups.groups == {"PLANNER": "g1"} and len(problems) == 3
    assert "「NIGHT」は担当にない" in problems[0] and "グループの ID で指定" in problems[1] and "ほかの担当と同じ" in problems[2]
    for bad in ("https://x/arcgis/rest/services/M/FeatureServer/26", {"groups": {}}, {"groups": GROUPS, "portal": "gis"}):
        c, problems = parse_config({"signIn": SIGN_IN, "roleGroups": bad})
        assert c.role_groups is None and len(problems) == 1 and "roleGroups" in problems[0]
    c, problems = parse_config({})
    assert c.role_groups is None and problems == [] and roles.portal_for(None, []) is None


def test_the_portal_is_one_the_settings_sign_in_to():
    c, problems = parse_config({"roleGroups": {"groups": GROUPS}})
    assert roles.portal_for(c.role_groups, c.sign_in) is None and len(problems) == 1 and "signIn" in problems[0]
    c, problems = parse_config({"signIn": SIGN_IN, "roleGroups": {"groups": GROUPS, "portal": "https://other.example.co.jp/portal"}})
    assert roles.portal_for(c.role_groups, c.sign_in) is None and "https://other.example.co.jp/portal" in problems[0]


def test_each_person_joins_and_leaves_the_groups_of_their_roles():
    portal, client, groups = setup()
    assert roles.load_roles(client, groups, PORTAL, []) == []
    assert roles.save_roles(client, groups, PORTAL, ["ADMIN", "PLANNER"]) == roles.Saved(["PLANNER", "ADMIN"], [])
    assert portal.roles() == ["PLANNER", "ADMIN"]
    # (Known at once to the teams linked to a portal group too.)
    assert portal_groups.is_member("g-planner") and portal_groups.is_member("g-kacho")
    # Chosen again: what is no longer chosen is left, the new one joined; groups that are no role's untouched.
    portal.edits.clear()
    assert roles.save_roles(client, groups, PORTAL, ["PLANNER", "OBSERVER"]).codes == ["PLANNER", "OBSERVER"]
    assert sorted(portal.edits) == ["join g-observer", "leave g-admin"] and portal.user in portal.members["g-kacho"]
    # Nothing asked when the same; none: every role's group left.
    portal.edits.clear()
    assert roles.save_roles(client, groups, PORTAL, ["OBSERVER", "PLANNER"]).refused == [] and portal.edits == []
    assert roles.save_roles(client, groups, PORTAL, []).codes == [] and portal.roles() == []
    # A manager puts the person in a group on the portal's page.
    portal.put("TRAINER")
    assert roles.load_roles(client, groups, PORTAL, ["PLANNER"]) == ["TRAINER"]


def test_the_first_time_joins_and_leaves_nothing():
    portal, client, groups = setup()
    portal.put("OBSERVER")
    assert roles.save_roles(client, groups, PORTAL, ["PLANNER"], leave=False).codes == ["PLANNER", "OBSERVER"]
    assert portal.edits == ["join g-planner"]


def test_a_role_without_a_group_and_the_owner_s_go_by_the_pc():
    portal, client, groups = setup({"PLANNER": GROUPS["PLANNER"], "ADMIN": GROUPS["ADMIN"]})
    portal.members["g-admin"] = {portal.user: "owner"}
    # The owner of a group is always in it: ADMIN only when ticked, and never asked to leave.
    assert roles.load_roles(client, groups, PORTAL, ["TRAINER", "PLANNER"]) == ["TRAINER"]
    assert roles.load_roles(client, groups, PORTAL, ["ADMIN"]) == ["ADMIN"]
    assert roles.save_roles(client, groups, PORTAL, ["PLANNER", "TRAINER"]) == roles.Saved(["PLANNER", "TRAINER"], [])
    assert portal.edits == ["join g-planner"]


def test_a_group_that_refuses_is_told_and_the_others_go_on(monkeypatch):
    portal, client, groups = setup()
    kept = []
    monkeypatch.setattr(audit, "record", lambda kind, action, target="", **k: kept.append((kind, action, k.get("result", "ok"))))
    portal.invited, portal.asking = {"g-admin"}, {"g-trainer"}
    saved = roles.save_roles(client, groups, PORTAL, ["PLANNER", "TRAINER", "ADMIN"])
    assert saved.codes == ["PLANNER"]
    assert saved.refused == ["「管理者」のグループに参加不可: 使う権限なし［E202］", "「AI 学習の担当」はグループの管理者の承認待ち"]
    # (Joining is an edit in the 監査ログ, refused or not.)
    assert kept == [("edit", "group-join", "ok"), ("edit", "group-join", "ok"), ("edit", "group-join", "error")]
    # The portal not answering: an error, to be sent again.
    portal.down = True
    with pytest.raises(UnreachableError):
        roles.save_roles(client, groups, PORTAL, ["PLANNER"])


def test_the_check_of_the_services_asks_the_groups_too():
    portal, client, _groups = setup()
    config, _ = parse_config(SETTINGS)
    (result,) = check_all(client, config)
    assert (result.level, result.target.path, result.target.url) == (OK, "roleGroups", PORTAL)
    portal.invited, portal.asking = {"g-admin"}, {"g-trainer"}
    del portal.members["g-planner"]
    (result,) = check_all(client, config)
    texts = [(f.level, f.text) for f in result.findings]
    assert texts[0][0] == PROBLEM and texts[0][1].startswith("撮像計画の担当: グループ g-planner は読み込み不可")
    assert texts[1:] == [(NOTE, "AI 学習の担当: 参加に承認が要るグループ（承認されるまで担当にならない）"),
                         (NOTE, "管理者: 招待された人だけのグループ（担当を自分で選べない）")]
    portal.down = True
    assert len(check_all(client, config)[0].findings) == 1
    config, _ = parse_config({"roleGroups": SETTINGS["roleGroups"]})
    assert "signIn にない" in check_all(client, config)[0].findings[0].text


def test_practice_catalogs_in_production_are_for_instructors_who_chose_it_only():
    """imageCatalogs[].mode "training" in production: 判読練習の指導者's (their exercises' images), not someone without any role."""
    assert roles.allows(roles.PRACTICE_CATALOGS, ["INSTRUCTOR"])
    assert roles.allows(roles.PRACTICE_CATALOGS, ["OBSERVER", "INSTRUCTOR"])
    assert not roles.allows(roles.PRACTICE_CATALOGS, ["OBSERVER"])
    assert not roles.allows(roles.PRACTICE_CATALOGS, [])
    # (Without any role, the others still all but the administrators')
    assert roles.allows("判読の練習の問題を作成…", []) and not roles.allows("監査ログ…", [])
