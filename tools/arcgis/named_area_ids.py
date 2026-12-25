"""地名（TBL_NAMED_AREA）の管理番号 NAMED_AREA_ID を自動で付ける仕組みを作る（ArcGIS Pro の ArcPy）。

2026-11-24 tsudo「自動採番が欲しい」「全てに付番すること」。プラグインの共有の関心地域（docs/features/images.md）と
同じ形 `NA-000123` の番号を、行を足したとき（管理番号が空のとき）にジオデータベースが付ける。

使い方（ArcGIS Pro の Python で。データ所有者のユーザーで接続した .sde を渡す）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" named_area_ids.py ^
        --workspace C:\\gis\\connections\\mikage_owner.sde

すること（何度実行してもよい。2 回目からは足りないものだけ。仕組みは `numbering.py`）:
1. 管理番号が空の行に番号を付ける（`OBJECTID` の順に、今ある `NA-` の番号のいちばん大きいものの次から）
2. Oracle のシーケンス `SEQ_NAMED_AREA_ID` を、いちばん大きい番号の次から始まるように作る
3. TBL_NAMED_AREA にグローバル ID を足し（属性ルールに要る）、属性ルールを 2 つ足す
   - 計算ルール `MIKAGE_NAMED_AREA_ID`: 挿入・更新で管理番号が空なら `NA-` + シーケンスの次の値（6 桁）
   - 制約ルール `MIKAGE_NAMED_AREA_ID_UNIQUE`: ほかの行と同じ管理番号（大文字・小文字は区別しない）は保存させない
4. 終わったらサービスを上書き公開する（`publish_service.py publish`。属性ルールは参照で公開したサービスで動く）

ルールがなくてもプラグインは番号を付ける（いちばん大きい番号の次を付け、保存の後にもう一度重なりを確かめる）。
ルールがあると ArcGIS Pro・Portal で足した行にも付き、2 台が同時に足しても重ならない。
"""
from __future__ import annotations

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numbering  # noqa: E402

NAMED_AREA = numbering.Numbered("TBL_NAMED_AREA", "NAMED_AREA_ID", "NA-", title="管理番号", row="地名")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="地名の管理番号を自動で付ける（シーケンスと属性ルール。何度実行してもよい）")
    parser.add_argument("--workspace", required=True, help="データ所有者で接続した .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--table", default=NAMED_AREA.table, help=f"地名のフィーチャクラス（既定 {NAMED_AREA.table}）")
    parser.add_argument("--prefix", default=NAMED_AREA.prefix, help=f"番号の頭（既定 {NAMED_AREA.prefix}。設定ファイルの namedAreas.idPrefix と同じに）")
    parser.add_argument("--digits", type=int, default=NAMED_AREA.digits, help=f"桁数（既定 {NAMED_AREA.digits}。namedAreas.idDigits と同じに）")
    parser.add_argument("--fill-only", action="store_true", help="空の行に番号を付けるだけ（シーケンス・属性ルールを作らない）")
    parser.add_argument("--dry-run", action="store_true", help="何をするかだけ出す（変えない）")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_\-]{0,16}", args.prefix) or not 1 <= args.digits <= 12:
        parser.error("--prefix は英数字と - _ の 16 文字まで、--digits は 1〜12")

    import arcpy  # ArcGIS Pro の Python にだけある

    numbering.run(arcpy, args.workspace, NAMED_AREA._replace(table=args.table, prefix=args.prefix, digits=args.digits),
                  args.fill_only, args.dry_run)
    if args.dry_run:
        print("（--dry-run: 何も変えていない）")
    elif not args.fill_only:
        print("サービスを上書き公開する（publish_service.py publish）と、プラグインの保存でもルールが番号を付ける")
    return 0


if __name__ == "__main__":
    sys.exit(main())
