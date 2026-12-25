"""衛星・モード・地上局・処理の工程の ID（SAT_ID・MODE_ID・STATION_ID・STEP_ID）を、前からある行にまとめて振り、足した行にも振る仕組みを作る（ArcGIS Pro の ArcPy）。

2026-12-25 tsudo「SATNameで紐付ける？IDが良くない?」「TLEがないやつもあるんだよ〜」「ミカゲで管理するデータは全て
識別符号があるべき」。衛星とモードの紐付け（TBL_SATELLITE_MODE_LINK）が、この 2 つの ID で衛星とモードを指す。
地上局と工程（TBL_GROUND_STATION・TBL_PROCESS_STEP）の STATION_ID・STEP_ID も同じ。
列は create_tables.py をもう一度実行すると足される。

使い方（ArcGIS Pro の Python で。データ所有者のユーザーで接続した .sde を渡す。先に --dry-run で確かめる）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" assign_ids.py ^
        --workspace C:\\gis\\connections\\mikage_owner.sde --dry-run

すること（何度実行してもよい。2 回目からは足りないものだけ。仕組みは `numbering.py`）:
1. ID が空の行に、`SAT-000001`・`MODE-000001`・`GS-000001`・`STEP-000001` の形の番号を `OBJECTID` の順に振る（今ある番号は変えない）。
   モードごとに行を分けた衛星（`NORAD_ID` が同じ行。空なら `SAT_NAME` が同じ行）には同じ SAT_ID を振る
2. Oracle のシーケンス（`SEQ_SAT_ID`・`SEQ_MODE_ID`・`SEQ_STATION_ID`・`SEQ_STEP_ID`）を、いちばん大きい番号の次から始まるように作る
3. 表にグローバル ID を足し（属性ルールに要る）、属性ルールを足す
   - 計算ルール `MIKAGE_SAT_ID`・`MIKAGE_MODE_ID`・`MIKAGE_STATION_ID`・`MIKAGE_STEP_ID`: 挿入・更新で ID が空なら次の番号を振る
   - 制約ルール `MIKAGE_MODE_ID_UNIQUE`（地上局・工程も同じ形）: ほかの行と同じ ID は保存させない（衛星は行を分けられるので、重なりはここで一覧に出すだけ）
4. 終わったらサービスを上書き公開する（`publish_service.py publish`。属性ルールは参照で公開したサービスで動く）

ルールがなくても、衛星・センサー編集ツール（tools/satellite_editor.html）は紐付けるときに空の ID に番号を振る。
ルールがあると ArcGIS Pro・Portal で足した行にも振られ、2 人が同時に足しても重ならない。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from numbering import Numbered, run  # noqa: E402

#: 番号を振る表。ほかの表を足すときはここに 1 行足す。
TABLES = (
    Numbered("TBL_SATELLITE", "SAT_ID", "SAT-", title="衛星 ID", row="衛星", same=("NORAD_ID", "SAT_NAME")),
    Numbered("TBL_SENSOR_MODE", "MODE_ID", "MODE-", title="モード ID", row="センサーモード"),
    Numbered("TBL_GROUND_STATION", "STATION_ID", "GS-", title="地上局 ID", row="地上局"),
    Numbered("TBL_PROCESS_STEP", "STEP_ID", "STEP-", title="工程 ID", row="処理の工程"),
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="衛星・モード・地上局・処理の工程の ID を振る（シーケンスと属性ルールも。何度実行してもよい）")
    parser.add_argument("--workspace", required=True, help="データ所有者で接続した .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--table", choices=[t.table for t in TABLES], action="append", help="この表だけ（何度でも書ける。既定は全部）")
    parser.add_argument("--fill-only", action="store_true", help="空の行に番号を振るだけ（シーケンス・属性ルールを作らない）")
    parser.add_argument("--dry-run", action="store_true", help="何をするかだけ出す（変えない）")
    args = parser.parse_args(argv)

    import arcpy  # ArcGIS Pro の Python にだけある

    for spec in TABLES:
        if not args.table or spec.table in args.table:
            run(arcpy, args.workspace, spec, args.fill_only, args.dry_run)
    if args.dry_run:
        print("（--dry-run: 何も変えていない）")
    elif not args.fill_only:
        print("サービスを上書き公開する（publish_service.py publish）と、編集ツールの保存でもルールが番号を振る")
    return 0


if __name__ == "__main__":
    sys.exit(main())
