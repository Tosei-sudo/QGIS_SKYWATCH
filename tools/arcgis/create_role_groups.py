"""MIKAGE の担当ごとのグループをポータル（ArcGIS Enterprise）に作り、設定ファイルの `roleGroups` を書き出す。

ArcGIS Pro の Python で実行する（ArcGIS API for Python を使う）。

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" create_role_groups.py ^
        --portal https://gis.example/portal --user mikage_admin

- グループは担当ごとに 1 つ（「MIKAGE 撮像計画の担当」など 7 つ）。組織の人が見つけて自分で参加でき（招待・承認なし）、
  コンテンツを入れられるのは所有者と管理者だけ
- 利用者は MIKAGE の「担当と個人設定…」で担当をチェックするとそのグループに参加し、外すと抜ける。ポータルのグループの画面で
  メンバーを足しても外してもよい（次の起動から反映）
- **管理用のアカウントで実行する**: グループの所有者は抜けられないので、所有者の担当だけは各自の PC の選択に従う
- 何度実行してもよい: 同じ名前のグループがあればそのまま使い、参加の設定が違えば知らせる（変えない）
- 最後に出る `roleGroups` を設定ファイルに書き写す。グループの名前はあとで変えてよい（ID でつなぐ）
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mikage_schema as schema  # noqa: E402
from publish_service import _gis  # noqa: E402

TAG = "MIKAGE"


def title_of(name: str, prefix: str = "MIKAGE") -> str:
    return f"{prefix} {name}".strip()


def find_group(gis, title: str):
    """その名前のグループ（なければ None）。検索は似た名前も返すので、名前が同じものだけ。"""
    same = [g for g in gis.groups.search(f'title:"{title}"', max_groups=100) if g.title == title]
    if len(same) > 1:
        raise SystemExit(f"「{title}」のグループが {len(same)} つある（1 つにするか、--prefix で別の名前に）: " + "、".join(g.id for g in same))
    return same[0] if same else None


def joining_problem(group) -> str:
    """自分で参加できないグループなら、その理由（できれば空）。"""
    if getattr(group, "isInvitationOnly", False):
        return "招待された人だけのグループ"
    if not getattr(group, "autoJoin", False):
        return "参加に承認が要るグループ"
    return ""


def create_groups(gis, prefix: str = "MIKAGE", dry_run: bool = False) -> dict:
    """担当の値 → グループの ID。なければ作る（`dry_run` は探すだけ）。"""
    ids = {}
    for code, name in schema.ROLE_NAMES.items():
        title = title_of(name, prefix)
        group = find_group(gis, title)
        if group is None and dry_run:
            print(f"  ＋ {title}（作る）")
            continue
        if group is None:
            group = gis.groups.create(
                title=title, tags=TAG, snippet=f"MIKAGE の担当「{name}」",
                description=f"MIKAGE の担当「{name}」の人のグループ。MIKAGE の「担当と個人設定…」でチェックすると参加し、外すと抜ける。",
                access="org", is_invitation_only=False, auto_join=True, is_view_only=True)
            if group is None:
                raise SystemExit(f"「{title}」を作れない（グループを作る権限のあるアカウントか確認）")
            print(f"  ＋ {title}: {group.id}")
        else:
            print(f"  ＝ {title}: {group.id}（あるものを使う）")
        problem = joining_problem(group)
        if problem:
            print(f"    ! {problem}（ポータルのグループの設定で「組織のメンバーが自分で参加」に）")
        ids[code] = group.id
    return ids


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MIKAGE の担当ごとのグループをポータルに作り、設定ファイルの roleGroups を出す")
    parser.add_argument("--portal", required=True, help="ポータルの URL（https://gis.example/portal）")
    parser.add_argument("--user", default="", help="グループの所有者にする管理用のアカウント（省略すると ArcGIS Pro のサインインを使う）")
    parser.add_argument("--password", default="", help="パスワード（非推奨: コマンドの履歴・プロセスの一覧に残る。"
                                                       "省略すると環境変数 MIKAGE_PORTAL_PASSWORD か入力）")
    parser.add_argument("--no-verify", action="store_true", help="証明書を確かめない（社内の自己署名証明書のとき）")
    parser.add_argument("--prefix", default="MIKAGE", help="グループの名前の頭（既定 MIKAGE）")
    parser.add_argument("--dry-run", action="store_true", help="作らずに、あるグループと作るグループを出す")
    args = parser.parse_args(argv)
    ids = create_groups(_gis(args), args.prefix, args.dry_run)
    if args.dry_run:
        return 0
    print("設定ファイルに書く roleGroups:")
    print(json.dumps({"roleGroups": {"portal": args.portal.rstrip("/"), "groups": ids}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
