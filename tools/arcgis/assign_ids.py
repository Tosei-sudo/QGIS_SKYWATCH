"""識別符号（SAT-000001・TEAM-000001 …）を、前からある行にまとめて振り、足した行にも振る仕組みを作る（ArcGIS Pro の ArcPy）。

2026-12-25 tsudo「SATNameで紐付ける？IDが良くない?」「TLEがないやつもあるんだよ〜」「ミカゲで管理するデータは全て
識別符号があるべき」。振る表と番号の形は下の `TABLES`（docs/admin/esri-tables.md「識別符号」）。ほかの表の行を名前で
指していた所（撮像依頼のチームなど。下の `LINKS`）には、名前の横の ID の列に、その行の番号を入れる。
列は create_tables.py をもう一度実行すると足される。

使い方（ArcGIS Pro の Python で。データ所有者のユーザーで接続した .sde を渡す。先に --dry-run で確かめる）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" assign_ids.py ^
        --workspace C:\\gis\\connections\\mikage_owner.sde --dry-run

すること（何度実行してもよい。2 回目からは足りないものだけ。仕組みは `numbering.py`・`linking.py`）:
1. ID が空の行に、`SAT-000001` の形の番号を `OBJECTID` の順に振る（今ある番号は変えない）。
   モードごとに行を分けた衛星（`NORAD_ID` が同じ行。空なら `SAT_NAME` が同じ行）には同じ SAT_ID を振る
2. Oracle のシーケンス（`SEQ_SAT_ID` など）を、いちばん大きい番号の次から始まるように作る
   表に書き込めるユーザー・ロール（`create_tables.py --grant-edit` で付けた相手）に、シーケンスを使う権限も付ける
3. 表にグローバル ID を足し（属性ルールに要る）、属性ルールを足す
   - 計算ルール `MIKAGE_SAT_ID` など: 挿入・更新で ID が空なら次の番号を振る
   - 制約ルール `MIKAGE_MODE_ID_UNIQUE` など: ほかの行と同じ ID は保存させない（衛星は行を分けられるので、重なりは
     ここで一覧に出すだけ。記録の表には作らない）
4. 名前で指していた行の、空の ID を埋める（`LINKS`）。一致しない名前は一覧に出す。改名前の名前が残っているときは
   `--old-name チーム 旧第1班=第1班` で今の名前を教える
5. 終わったらサービスを上書き公開する（`publish_service.py publish`。属性ルールは参照で公開したサービスで動く）

作成者・更新者の 4 属性は変えない。ルールがなくても、衛星・センサー編集ツール（tools/satellite_editor.html）は紐付けるときに
空の ID に番号を振る。ルールがあると ArcGIS Pro・Portal で足した行にも振られ、2 人が同時に足しても重ならない。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import linking  # noqa: E402
from linking import Named, Pointing  # noqa: E402
from numbering import Numbered, missing, run  # noqa: E402

SATELLITE = Numbered("TBL_SATELLITE", "SAT_ID", "SAT-", title="衛星 ID", row="衛星", same=("NORAD_ID", "SAT_NAME"))
TEAM = Numbered("TBL_REQUEST_GROUP", "TEAM_ID", "TEAM-", title="チーム ID", row="チーム")
QUOTA = Numbered("TBL_IMAGING_QUOTA", "QUOTA_ID", "QUOTA-", title="上限 ID", row="年間撮像上限")
JOIN_RULE = Numbered("TBL_IMAGE_JOIN_RULE", "JOIN_RULE_ID", "JR-", title="結合ルール ID", row="結合ルール")
GEOFENCE = Numbered("TBL_ALERT_GEOFENCE", "GEOFENCE_ID", "GF-", title="ジオフェンス ID", row="ジオフェンス")

#: 番号を振る表。ほかの表を足すときはここに 1 行足す。
TABLES = (
    SATELLITE,
    Numbered("TBL_SENSOR_MODE", "MODE_ID", "MODE-", title="モード ID", row="センサーモード"),
    Numbered("TBL_GROUND_STATION", "STATION_ID", "GS-", title="地上局 ID", row="地上局"),
    Numbered("TBL_PROCESS_STEP", "STEP_ID", "STEP-", title="工程 ID", row="処理の工程"),
    # 人が指す台帳
    TEAM, QUOTA, JOIN_RULE, GEOFENCE,
    Numbered("TBL_ALERT_RULE", "ALERT_RULE_ID", "ALERT-", title="条件 ID", row="通報の条件"),
    Numbered("TBL_GLOSSARY", "TERM_ID", "TERM-", title="語 ID", row="備考の単語集"),
    # 記録（あとで指すことがありうるもの）
    Numbered("TBL_DETECTION", "DETECTION_ID", "DET-", title="検出 ID", row="検出結果", unique=False),
    Numbered("TBL_ALERT_LOG", "REPORT_ID", "RPT-", title="通報記録 ID", row="通報記録", unique=False),
    Numbered("TBL_REQUEST_HISTORY", "HISTORY_ID", "HIST-", title="履歴 ID", row="出力履歴", unique=False),
    Numbered("TBL_HANDOVER_MEMO", "MEMO_ID", "MEMO-", title="メモ ID", row="引き継ぎメモ", unique=False),
    Numbered("TBL_ASSIGNMENT", "ASSIGNMENT_ID", "ASSIGN-", title="分担 ID", row="分担", unique=False),
    Numbered("TBL_IMAGE_CORRECTION", "CORRECTION_ID", "CORR-", title="補正 ID", row="幾何補正", unique=False),
    Numbered("TBL_TRAINING_ANSWER", "ANSWER_ID", "ANS-", title="正解 ID", row="練習の正解", unique=False),
    Numbered("TBL_TRAINING_RESULT", "TRAINING_RESULT_ID", "TRES-", title="結果 ID", row="練習の結果", unique=False),
    Numbered("TBL_BUILDING_3D", "BUILDING_3D_ID", "B3D-", title="3D ID", row="建物の 3D", unique=False),
    # 人に見せる番号（表どうしは TICKET_ID で結ぶ）
    Numbered("TBL_TICKET", "TICKET_NO", "TKT-", title="チケットの番号", row="チケット", unique=False),
)

TEAMS = Named(TEAM, ("GROUP_NAME",))
QUOTAS = Named(QUOTA, ("SENSOR", "SENSOR_MODE"))
JOIN_RULES = Named(JOIN_RULE, ("RULE_NAME",))
GEOFENCES = Named(GEOFENCE, ("NAME",))
SATELLITES = Named(SATELLITE, ("SAT_NAME",), plain=True, besides="シリーズ名・NORAD 番号・別名で書いた行")

#: 名前で指していた所（MIKAGE の core/config_links.py と同じ）。
LINKS = (
    Pointing("TBL_REQUEST_GROUP", "PARENT_TEAM_ID", ("PARENT_GROUP",), TEAMS),
    Pointing("TBL_IMAGING_REQUEST", "TEAM_ID", ("REQUEST_GROUP",), TEAMS),
    Pointing("TBL_REQUEST_HISTORY", "TEAM_ID", ("REQUEST_GROUP",), TEAMS, log=True),
    Pointing("TBL_REQUEST_SHOT", "TEAM_ID", ("REQUEST_GROUP",), TEAMS, log=True),
    Pointing("TBL_REQUEST_APPROVAL", "TEAM_ID", ("REQUEST_GROUP",), TEAMS, log=True),
    Pointing("TBL_QUOTA_SHARE", "TEAM_ID", ("REQUEST_GROUP",), TEAMS),
    Pointing("TBL_QUOTA_SHARE_LOG", "FROM_TEAM_ID", ("FROM_GROUP",), TEAMS, log=True),
    Pointing("TBL_QUOTA_SHARE_LOG", "TO_TEAM_ID", ("TO_GROUP",), TEAMS, log=True),
    Pointing("TBL_NAMED_AREA", "OWNER_TEAM_ID", ("OWNER_GROUP",), TEAMS),
    Pointing("TBL_NAMED_AREA_LIST", "TEAM_ID", ("TEAM_NAME",), TEAMS),
    Pointing("TBL_USERS", "PRIMARY_TEAM_ID", ("PRIMARY_TEAM",), TEAMS),
    Pointing("TBL_REQUEST_GROUP", "JOIN_RULE_IDS", ("JOIN_RULES",), JOIN_RULES, many=True),
    Pointing("TBL_QUOTA_SHARE", "QUOTA_ID", ("SENSOR", "SENSOR_MODE"), QUOTAS),
    Pointing("TBL_QUOTA_SHARE_LOG", "QUOTA_ID", ("SENSOR", "SENSOR_MODE"), QUOTAS, log=True),
    Pointing("TBL_ALERT_RULE", "GEOFENCE_ID", ("GEOFENCE_NAME",), GEOFENCES, typed=True),
    Pointing("TBL_SATELLITE_ALIAS", "SAT_ID", ("SAT_NAME",), SATELLITES),
    Pointing("TBL_SATELLITE_OUTAGE", "SAT_ID", ("SAT_NAME",), SATELLITES),
)


def old_names_of(pairs, parser) -> dict:
    """`--old-name チーム 旧第1班=第1班` の並びから、指される表 → {前の名前: 今の名前}。"""
    tables = {link.to.numbered.row: link.to for link in LINKS if len(link.names) == 1}
    out: dict = {}
    for row, text in pairs or ():
        old, sign, new = text.partition("=")
        if row not in tables or not sign or not old.strip() or not new.strip():
            parser.error(f"--old-name は「{'・'.join(tables)}」のどれかと「前の名前=今の名前」で指定（{row} {text}）")
        to = tables[row]
        out.setdefault(to.numbered.table, {})[linking.key_of([old], to.plain)] = linking.key_of([new], to.plain)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="識別符号を振り、名前で指していた所に ID を入れる（シーケンスと属性ルールも。何度実行してもよい）")
    parser.add_argument("--workspace", required=True, help="データ所有者で接続した .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--table", choices=sorted({t.table for t in TABLES} | {k.table for k in LINKS}), action="append",
                        help="この表だけ（何度でも書ける。既定は全部）")
    parser.add_argument("--old-name", nargs=2, metavar=("種類", "前の名前=今の名前"), action="append",
                        help="改名前の名前のまま残っている行のために、今の名前を教える（例: チーム 旧第1班=第1班。何度でも書ける）")
    parser.add_argument("--fill-only", action="store_true", help="空の行に番号と ID を入れるだけ（シーケンス・属性ルールを作らない）")
    parser.add_argument("--dry-run", action="store_true", help="何をするかだけ出す（変えない）")
    args = parser.parse_args(argv)
    old_names = old_names_of(args.old_name, parser)

    import arcpy  # ArcGIS Pro の Python にだけある

    links = [k for k in LINKS if not args.table or k.table in args.table]
    # A table pointed at gets its numbers first: they are what goes beside the names.
    pointed = {k.to.numbered for k in links}
    left = []
    for spec in TABLES:
        if args.table and spec.table not in args.table and spec not in pointed:
            continue
        problem = missing(arcpy, args.workspace, spec)
        if problem:  # One table less (a column that could not be added) does not keep the others waiting.
            print(f"! {problem}")
            left.append(spec.table)
            continue
        run(arcpy, args.workspace, spec, args.fill_only, args.dry_run)
    if links:
        print("名前の横の ID")
        linking.run(arcpy, args.workspace, links, old_names, args.dry_run)
    if args.dry_run:
        print("（--dry-run: 何も変えていない）")
    elif not args.fill_only:
        print("サービスを上書き公開する（publish_service.py publish）と、MIKAGE と編集ツールの保存でもルールが番号を振る")
    if left:
        print(f"振れなかった表: {'・'.join(left)}（create_tables.py のあと、もう一度実行する）")
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
