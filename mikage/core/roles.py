"""
担当と使える機能 (tsudo, 2026-11-15: 「バックエンドで認証認可制御するのは大前提なんだけど、
プラグイン側でもある程度コントロールしたい」「権限管理は Esri の表とユーザー名。インストール時の
設定ダイアログで自分の権限を任意に選べるように（ツール運用のコスト低減のため）、今の役割選択を
チェックボックスにしたうえで、好きなだけ権限をとれるように」).

Each person ticks the roles (担当) they work in, as many as they like; a
feature of the plugin no role of theirs uses is not shown (menu, toolbar,
the buttons in the docks). It is not a lock: the server's own permissions
stay what really allows or refuses a change. It keeps out of sight what the
person's work does not need (an observer does not write the plan files,
someone who asks for images does not check the tables' connections).

* No role ticked: everything but the administrators' features.
* The choice is kept on the ArcGIS portal (tsudo 2026-12-24: 「アーク側の
  ロールにしつつ、参加は自分で」): each role has a group there
  (`roleGroups`), which its people join and leave themselves by ticking the
  role. The person is who the portal says is signed in, so it follows them
  to any PC, and a manager of the groups may add or remove people on the
  portal's own page. Without the groups, on this PC only.

A feature is named by its menu entry's text, or by a key of the buttons of a
dock (FEATURES); one not listed is for everyone.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Optional, Sequence

from . import portal_groups, sign_in
from .esri import EsriClient, EsriError, UnreachableError
from .portal_groups import PortalGroup
from .setting import setting

#: What a role may do (a feature needs one of them).
REQUEST, PLAN, OBSERVE, TRAIN, ADMIN = "request", "plan", "observe", "train", "admin"
#: 判読の練習's exercises made and the people's results read (練習モードの段階 3 の 3).
INSTRUCT = "instruct"


@dataclass(frozen=True)
class Role:
    #: The role in the settings file's `roleGroups` and in the profile.
    code: str
    #: What the person sees (also the name of its example of 「ドックのレイアウト」).
    name: str
    permissions: frozenset
    #: A line under the check box: what the role is for.
    hint: str


#: The roles, in the order they are offered.
ROLES: tuple[Role, ...] = (
    Role("PLANNER", "撮像計画の担当", frozenset({REQUEST, PLAN}), "撮像計画・撮像依頼・計画ファイルの出力と採否の入力・年間撮像上限・衛星・システムの障害情報"),
    Role("REQUESTER", "撮像を依頼する人", frozenset({REQUEST}), "撮像依頼の登録と、撮像予定（採否）の確認"),
    Role("OBSERVER", "観測記録の担当", frozenset({OBSERVE}),
         "観測記録の記録・他の人の記録の確認・通報・分担・画像の評価・引き継ぎ・分類体系の編集・AI の結果の確認と記録"),
    Role("INTERPRETER", "画像判読", frozenset({OBSERVE}), "画像補正・影から高さ・スペクトルで判読して観測記録へ"),
    Role("TRAINER", "AI 学習の担当", frozenset({TRAIN}), "教師データセットの作成・アノテーション変換・AI 学習・精度評価と、観測記録と AI の結果の表示（記録は不可）"),
    #: (the records of the images are the answers taken: the observation dock too)
    Role("INSTRUCTOR", "判読練習の指導者", frozenset({INSTRUCT, OBSERVE}),
         "判読の練習の問題の作成（組織の画像と正解）と、全員の成績・取り違えやすい種別の確認"),
    Role("ADMIN", "管理者", frozenset({ADMIN}), "接続と表の点検・監査ログ・設定ファイルの切り替え・ローカル記録の消去・他の人の参考情報の削除など"),
)
BY_CODE = {r.code: r for r in ROLES}
BY_NAME = {r.name: r for r in ROLES}

#: What each permission is called (in the messages: 「…の機能」).
PERMISSION_LABELS = {REQUEST: "撮像依頼", PLAN: "撮像計画", OBSERVE: "観測記録", TRAIN: "AI 学習", INSTRUCT: "判読練習の指導", ADMIN: "管理"}

#: Features some roles only use: menu entry text or a dock's key → the permissions, any of which allows it.
FEATURES: dict[str, frozenset] = {
    # 撮像計画・撮像依頼
    "撮像計画ファイル出力": frozenset({PLAN}),
    "年間撮像上限…": frozenset({PLAN}),
    #: 衛星の障害情報: the list for those who ask for pictures too (why theirs wait); 新規・編集・復旧・削除 for those who plan.
    "衛星・システムの障害情報…": frozenset({REQUEST, PLAN}),
    "outages.edit": frozenset({PLAN}),
    #: 撮像予定: 採用・不採用・不明に戻す・結果ファイルの取り込み・要求外を追加・削除.
    "schedule.answer": frozenset({PLAN}),
    #: 撮像依頼: 新規・編集・削除・一括編集・レイヤーから取り込み, and 「臨時依頼を作成」 of the plans.
    "requests.edit": frozenset({REQUEST, PLAN}),
    #: 依頼グループ: 新規・編集・上へ・下へ・削除 (the list for everyone; tsudo 2026-11-23: as adding requests).
    "request_groups.edit": frozenset({REQUEST, PLAN}),
    #: 依頼グループのまとめ役 (撮像依頼の承認制, 2026-12-05: who approve a group's requests): set by those who plan.
    "request_groups.coordinators": frozenset({PLAN}),
    #: チームの「観測記録を二重確認する」 (2026-12-07, opt-in): set by those who plan, as まとめ役.
    "request_groups.double_check": frozenset({PLAN}),
    #: チームの「結合ルール」 (2026-12-09: which 結合ルール its people's images are joined by): set by those who plan.
    "request_groups.join_rules": frozenset({PLAN}),
    #: 依頼の承認 (the まとめ役's list of requests waiting; whether one is まとめ役 is the group's, not a role).
    "依頼の承認…": frozenset({REQUEST, PLAN}),
    #: 見通し: 開口部と対象の保存・削除・開閉 (tsudo 2026-11-29: 計画担当と判読担当の両方).
    "sight.edit": frozenset({PLAN, OBSERVE}),
    #: SAR シミュレーション (designed 2026-12-07: for planning and for reading the images).
    "SAR シミュレーション": frozenset({PLAN, OBSERVE}),
    #: 建物台帳: 建物の新規・編集・外形・出典の値に戻す・削除 (tsudo 2026-11-29: as 見通し's openings, 計画担当と判読担当).
    "building.edit": frozenset({PLAN, OBSERVE}),
    # 観測記録
    #: (those who train look at the records and the AI results there, tsudo 2026-12-24)
    "観測記録": frozenset({OBSERVE, TRAIN}),
    #: 観測記録: recording, changing, deleting (without it the dock is only looked at, ui/obs_dock/look_only.py).
    "observations.record": frozenset({OBSERVE}),
    "自分の記録…": frozenset({OBSERVE}),
    #: 可動部の状態 (the records' movable parts over a period; opened from 観測記録's book).
    "可動部の状態…": frozenset({OBSERVE}),
    "通報文の作成…": frozenset({OBSERVE}),
    "通報記録の確認…": frozenset({OBSERVE}),
    "観測記録の書き出し…": frozenset({OBSERVE}),
    "観測記録の一括取り込み…": frozenset({OBSERVE}),
    "分担…": frozenset({OBSERVE}),
    "引き継ぎメモ…": frozenset({OBSERVE}),
    #: 記録の確認 (tsudo 2026-12-05: 「確認担当ってロールはいらない 観測結果の人がやる」): the queue, 確認する・確認済み・差し戻し, for those who record.
    "記録の確認…": frozenset({OBSERVE}),
    "reviews.decide": frozenset({OBSERVE}),
    "検出結果を DB へ転記…": frozenset({OBSERVE}),
    #: 外形の入力: the records of one or two points measured on their images (統合データ分析's screen; `observations.record` there).
    "外形の入力（ブラウザ）": frozenset({OBSERVE}),
    #: The classes of the records: changed by those who record (also from 観測記録's 「詳細」), not the administrators' only.
    "分類体系の編集": frozenset({OBSERVE}),
    #: The classification from a table (as its editor's 「取り込み ▾」).
    "分類体系の取り込み…": frozenset({OBSERVE}),
    #: 観測記録's AI results: 記録・継続・誤検出.
    "ai_results.import": frozenset({OBSERVE}),
    #: 画像カタログ: 「ファイルなしで記録」.
    "catalog.record": frozenset({OBSERVE}),
    #: 画像カタログ: 「結合して開く」・「結合を解除」 (結合画像: for everyone's records).
    "catalog.join": frozenset({OBSERVE}),
    # AI 学習
    "教師データセットの作成…": frozenset({TRAIN}),
    "アノテーション変換（点→矩形）…": frozenset({TRAIN}),
    "アノテーション変換（教師データセット）…": frozenset({TRAIN}),
    "観測記録をピクセル座標で書き出す…": frozenset({TRAIN}),
    "AI 学習（物体検出）…": frozenset({TRAIN}),
    "AI 検出の精度評価…": frozenset({TRAIN}),
    #: 観測記録: 「AI ▾」の「確認結果で追加学習…」.
    "ai_results.train": frozenset({TRAIN}),
    # 判読練習の指導
    "判読の練習の問題を作成…": frozenset({INSTRUCT}),
    "判読の練習の成績…": frozenset({INSTRUCT}),
    #: 画像カタログ: the catalogs shown while practising only (imageCatalogs[].mode "training"), in production too
    #: (the exercises' images).
    "catalog.practice": frozenset({INSTRUCT}),
    # 管理
    #: 観測記録: 「この PC の記録を消去…」 (cannot be undone).
    "observations.clear": frozenset({ADMIN}),
    #: 結合ルール (2026-12-09): the rules the teams pick from, written by the administrators.
    "結合ルール…": frozenset({ADMIN}),
    #: 統合データ分析's 共通の指標 added, changed, 廃止 (tsudo 2026-12-23, card; reading and using them is for everyone).
    "dashboards.metrics": frozenset({ADMIN}),
    #: ナレッジ's 分類のルール・運用のルール approved, and any article しまう (2026-12-30; an article's own 管理人 may as well, core/knowledge).
    "knowledge.manage": frozenset({ADMIN}),
    #: 統合データ分析's tab 「データ管理」: 分類の統合 and the like, over everyone's records (tsudo 2026-12-30: 「管理者ロールの人にしようかメニュー出るのは」).
    "data.manage": frozenset({ADMIN}),
    "接続と表の点検…": frozenset({ADMIN}),
    "監査ログ…": frozenset({ADMIN}),
    "機能の使われ方…": frozenset({ADMIN}),
    "Python API リファレンス…": frozenset({ADMIN}),
    "サーバー処理…": frozenset({ADMIN}),
    #: ArcGIS Web マップとして保存: 「ポータルに保存…」 (the JSON file is for everyone).
    "webmap.portal": frozenset({ADMIN}),
    #: 統合データ分析のダッシュボード: 「作成者を変更…」 of somebody else's (its 作成者 may have left).
    "dashboards.owner": frozenset({ADMIN}),
    #: 設定…: the settings file's field (once one is set: choosing the first one is for everyone).
    "settings.config": frozenset({ADMIN}),
    #: アペンド: the plugin's own tables (観測記録・撮像依頼…) as the target (written past their screens' checks).
    "append.own_tables": frozenset({ADMIN}),
}

#: 画像カタログ's practice-only catalogs in production (FEATURES).
PRACTICE_CATALOGS = "catalog.practice"
#: Features only for the roles that have them: not for someone without any role (who sees all but the administrators').
CHOSEN_ONLY = frozenset({PRACTICE_CATALOGS})

#: Features for the portal's 「開発者グループ」 only (`configItem.group`, core/config_item.py), whatever the roles ticked: 統合データ分析's
#: 「ログ分析」, everyone's 監査ログ and ArcGIS Server's logs side by side (tsudo 2026-12-27: 「ログ分析は、開発者グループだけで出すようにしようか」).
#: And チケット管理's projects of others, as their 管理者 would (`tickets.all`: when a project's 管理者 are gone; core/tickets).
DEVELOPERS_ONLY = frozenset({"logs.read", "tickets.all"})
#: What stands for a member of that group among the codes of a server without QGIS (`--roles`): no role anyone ticks.
DEVELOPER = "DEVELOPER"

#: The Processing tools that are features too: algorithm name → feature.
ALGORITHM_FEATURES = {
    "train_detector": "AI 学習（物体検出）…",
    "make_dataset": "教師データセットの作成…",
    "points_to_boxes": "アノテーション変換（点→矩形）…",
    "dataset_points_to_boxes": "アノテーション変換（教師データセット）…",
    "records_to_pixel_boxes": "観測記録をピクセル座標で書き出す…",
    "detection_accuracy": "AI 検出の精度評価…",
}

#: The portal's group ids are 32 hexadecimal digits; anything that can stand in a URL's path is taken.
_GROUP_ID = re.compile(r"^[0-9A-Za-z_-]{1,64}$")


def clean_codes(codes: Iterable[Any]) -> list[str]:
    """The known role codes among `codes` (any case), each once, in ROLES order."""
    wanted = {str(c).strip().upper() for c in codes if isinstance(c, str)}
    return [r.code for r in ROLES if r.code in wanted]


def names_of(codes: Iterable[str]) -> list[str]:
    return [BY_CODE[c].name for c in clean_codes(codes)]


def codes_of(names: Iterable[str]) -> list[str]:
    """The codes of roles named (unknown names left out), in ROLES order."""
    return clean_codes(BY_NAME[n].code for n in names if n in BY_NAME)


def permissions_of(codes: Iterable[str]) -> frozenset:
    out: set = set()
    for c in clean_codes(codes):
        out |= BY_CODE[c].permissions
    return frozenset(out)


def allows(feature: str, codes: Iterable[str]) -> bool:
    """
    Whether the person with roles `codes` sees `feature`: a feature not listed
    always; without any role, everything but the administrators' features
    and CHOSEN_ONLY. DEVELOPERS_ONLY are no role's (MikagePlugin.allows).
    """
    if feature in DEVELOPERS_ONLY:
        return DEVELOPER in set(codes)
    needed = FEATURES.get(feature)
    if needed is None:
        return True
    codes = clean_codes(codes)
    if not codes:
        return bool(needed - {ADMIN}) and feature not in CHOSEN_ONLY
    return bool(needed & permissions_of(codes))


def needed_roles(feature: str) -> list[str]:
    """The names of the roles that give `feature` (for 「担当『…』の機能です」)."""
    needed = FEATURES.get(feature) or frozenset()
    return [r.name for r in ROLES if r.permissions & needed]


def refusal(feature: str) -> str:
    """Why a feature is not offered: the roles to tick for it, or the portal's group to be in."""
    if feature in DEVELOPERS_ONLY:
        return "ポータルの「開発者グループ」のメンバーの機能"
    names = needed_roles(feature)
    return (f"担当「{'」「'.join(names)}」の機能（メニュー「担当と個人設定…」で担当を選択すると使用可能）" if names else "")


# ---- the settings file and the portal's groups ----------------------------------------------

@dataclass(frozen=True)
class RoleGroups:
    """`roleGroups`: the portal's group of each role."""
    #: Role code → the id of its group. A role left out is kept on each PC only.
    groups: Mapping[str, str] = field(default_factory=dict)
    #: The portal they are on ("": the first one of `signIn`).
    portal: str = ""


def role_groups_of(value: Any, problems: list[str]) -> Optional[RoleGroups]:
    """`roleGroups`: `{ "groups": { "PLANNER": "<group id>", … }, "portal": "https://…/portal" }`."""
    if not isinstance(value, dict) or not isinstance(value.get("groups"), dict):
        problems.append('roleGroups は { "groups": { "担当": "グループの ID" } } の形で指定')
        return None
    portal = ""
    if value.get("portal") not in (None, ""):
        portal = (sign_in.portal_root(value["portal"]) if isinstance(value["portal"], str) else None) or ""
        if not portal:
            problems.append("roleGroups.portal はポータルの URL（https://…/portal）で指定")
            return None
    groups: dict[str, str] = {}
    for key, group in value["groups"].items():
        code = str(key).strip().upper()
        group_id = group.strip() if isinstance(group, str) else ""
        if code not in BY_CODE:
            problems.append(f"roleGroups.groups の「{key}」は担当にない（{'・'.join(BY_CODE)}）")
        elif not _GROUP_ID.match(group_id):
            problems.append(f"roleGroups.groups.{key} はポータルのグループの ID で指定")
        elif group_id in groups.values():
            problems.append(f"roleGroups.groups.{key} のグループが他の担当と重複（担当ごとに別のグループを指定）")
        else:
            groups[code] = group_id
    if not groups:
        problems.append("roleGroups に使用可能なグループなし")
        return None
    return RoleGroups(groups, portal)


class RoleKeys:
    #: `roleGroups`: the portal group of each role (担当), which the menus and buttons shown follow (core/roles.py).
    role_groups: Optional[RoleGroups] = setting("roleGroups", role_groups_of)


def portal_for(linked: Optional[RoleGroups], rules: Sequence[sign_in.SignInRule]) -> Optional[str]:
    """The portal the groups are on, one that `signIn` (`rules`) signs in to; None when there is none."""
    if linked is None:
        return None
    portals = [r for r in rules if r.method in ("iwa", "saml") and r.portal]
    if not linked.portal:
        return portals[0].portal.rstrip("/") if portals else None
    return linked.portal if sign_in.match(portals, linked.portal) is not None else None


def role_group_problems(linked: Optional[RoleGroups], rules: Sequence[sign_in.SignInRule]) -> list[str]:
    """`roleGroups` without a portal to sign in to: the roles would silently stay on each PC."""
    if linked is None or portal_for(linked, rules) is not None:
        return []
    what = f"roleGroups.portal（{linked.portal}）" if linked.portal else "roleGroups"
    return [f"{what} のポータルが signIn にない（iwa か saml のポータルを指定。担当は各自の PC のみに保存）"]


@dataclass(frozen=True)
class Saved:
    """What came of sending a person's roles to their groups."""
    #: The roles in use now: those whose groups the person is in, and those kept on the PC only.
    codes: list[str]
    #: What the portal did not do, a line each ([] when all went through).
    refused: list[str]


def _in_use(linked: RoleGroups, own: Iterable[PortalGroup], local: Iterable[str]) -> list[str]:
    """
    The person's roles by the groups they are in (`own`). `local`, the PC's
    choice, decides for a role without a group, and for one whose group the
    person owns: the owner is always in it and cannot leave.
    """
    place = {g.id: g.member_type for g in own}
    local = set(clean_codes(local))
    out = []
    for role in ROLES:
        group_id = linked.groups.get(role.code)
        by_pc = group_id is None or place.get(group_id) == "owner"
        if role.code in local if by_pc else group_id in place:
            out.append(role.code)
    return out


def _own_groups(client: EsriClient, portal: str) -> list[PortalGroup]:
    user, own, _org = portal_groups.own_groups(client, portal)
    portal_groups.set_known(portal, user, own, time.time())
    return own


def load_roles(client: EsriClient, linked: RoleGroups, portal: str, local: Iterable[str]) -> list[str]:
    """The signed-in person's roles as the portal has them (`local`: the PC's choice, see `_in_use`)."""
    return _in_use(linked, _own_groups(client, portal), local)


def save_roles(client: EsriClient, linked: RoleGroups, portal: str, codes: Sequence[str], leave: bool = True) -> Saved:
    """
    Puts the signed-in person into the groups of `codes`, and out of the
    other roles' (not with `leave` False: what the portal already has is
    kept). A group that refuses is told in the answer, the others go on;
    the portal not answering is an error (EsriError: to be sent again).
    """
    codes = clean_codes(codes)
    own = _own_groups(client, portal)
    place = {g.id: g.member_type for g in own}
    refused: list[str] = []
    joined: list[str] = []
    changed = False
    for code, group_id in linked.groups.items():
        inside, wanted = group_id in place, code in codes
        if inside == wanted or place.get(group_id) == "owner" or (inside and not leave):
            continue
        name = BY_CODE[code].name
        try:
            if wanted:
                portal_groups.join(client, portal, group_id)
                joined.append(code)
            else:
                portal_groups.leave(client, portal, group_id)
            changed = True
        except UnreachableError:
            raise
        except EsriError as error:
            refused.append(f"「{name}」のグループ{'に参加' if wanted else 'から脱退'}不可: {error}")
    if changed:
        own = _own_groups(client, portal)
        inside_now = {g.id for g in own}
        refused += [f"「{BY_CODE[c].name}」はグループの管理者の承認待ち" for c in joined if linked.groups[c] not in inside_now]
    return Saved(_in_use(linked, own, codes), refused)
