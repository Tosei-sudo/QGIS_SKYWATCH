"""MIKAGE のテーブルの定義を JSON に書き出す（外部ツール mikage-analysis が取り込む）。

mikage-analysis（統合データ分析。別のリポジトリ）は、表の名前・属性名・役割・型と、紐付けの表の種類の値・
サインインの方法をこの JSON で知る。テーブルの定義（mikage_schema.py）やプラグインの種類を変えたら、
mikage-analysis で `npm run sync-schema -- <QGIS_SKYWATCH のフォルダ>` を実行して取り込む（これを呼ぶ）。

使い方（QGIS がなくても動く。標準の Python だけ）:

    python3 tools/arcgis/export_schema.py            # 標準出力へ
    python3 tools/arcgis/export_schema.py out.json   # ファイルへ
"""
from __future__ import annotations

import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
#: この JSON の形の版（形を変えたら上げる。mikage-analysis はこれを見て古い取り込みを断る）。
FORMAT = 1
#: ダッシュボード用のビュー（VW_*）の SQL。
VIEWS_SQL = os.path.join(HERE, "dashboard_views_oracle.sql")


def _field(f) -> dict:
    out = {"name": f.name, "alias": f.alias, "type": f.type, "role": f.role}
    if f.length is not None:
        out["length"] = f.length
    return out


def views() -> dict:
    """ビュー → その SQL が読む表とビュー（影響範囲の確認が、ビューのもとの表を知るため）。"""
    with open(VIEWS_SQL, encoding="utf-8") as f:
        text = re.sub(r"--[^\n]*", "", f.read())
    out = {}
    for m in re.finditer(r"CREATE\s+OR\s+REPLACE\s+VIEW\s+(VW_[A-Z0-9_]+)\s+AS\b(.*?);", text, re.S | re.I):
        out[m[1]] = sorted(set(re.findall(r"\b(?:FROM|JOIN)\s+((?:TBL|VW)_[A-Z0-9_]+)", m[2], re.I)))
    return out


def schema() -> dict:
    """テーブルの定義と、プラグインの値の一覧。"""
    for path in (HERE, ROOT):
        if path not in sys.path:
            sys.path.insert(0, path)
    import mikage_schema
    from mikage.core import events, organizations, reference_info, sign_in

    tables = {}
    for t in mikage_schema.TABLES:
        tables[t.name] = {
            "title": t.title,
            "geometry": t.geometry,
            "setting": t.setting,
            "writable": t.writable,
            # 書き込みの表は、サーバーが作成者・更新者の 4 属性（editTracking）も持つ
            "editTracking": bool(t.writable and t.stamped),
            "fields": [_field(f) for f in t.fields],
        }
    return {
        "format": FORMAT,
        "tables": tables,
        "views": views(),
        "editTrackingFields": [_field(f) for f in mikage_schema.EDIT_FIELDS],
        # 紐付けの表の「種類」の列の値（プラグインが書く値）
        "itemTypes": {
            "TBL_ORG_LINK": list(organizations.ITEM_TYPES),
            "TBL_EVENT_LINK": list(events.TYPES),
            "TBL_REFERENCE_LINK": list(reference_info.ITEM_TYPES),
        },
        "signInMethods": [[k, v] for k, v in sign_in.METHODS.items()],
    }


def main(argv: list) -> int:
    text = json.dumps(schema(), ensure_ascii=False, indent=1) + "\n"
    if argv:
        with open(argv[0], "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
