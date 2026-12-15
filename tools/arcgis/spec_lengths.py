"""分類体系の諸元の全長を、全長の列（LENGTH_M）に入れる（ArcGIS Pro の ArcPy）。

2026-12-02 tsudo「諸元の長さだけは独立した列にしてもいいかも」（長さから対象物の候補を出す）。
列は create_tables.py をもう一度実行すると足される。プラグインが LENGTH_M を書くのは分類体系を保存したとき
（変えた分類・個体だけ）なので、前からある行はこのツールで SPECS（諸元の JSON）の「全長」から入れる。

使い方（ArcGIS Pro の Python で。データ所有者のユーザーで接続した .sde を渡す。MIKAGE のフォルダーの tools/arcgis から実行する）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" spec_lengths.py ^
        --workspace C:\\gis\\connections\\mikage_owner.sde --dry-run

すること（何度実行してもよい。2 回目からは足りないものだけ）:
1. TBL_TAXONOMY・TBL_TAXONOMY_MEMBER の LENGTH_M が空の行に、SPECS の「全長」の数値を入れる
   （「約 248 m」は 248。数値の読めない全長は件数だけ出す）
2. LENGTH_M と SPECS の全長が違う行を件数つきで出す（そのまま。プラグインは LENGTH_M を正として読み、
   次にその分類を保存したとき SPECS もそろう）

修正日時・更新者は変えない。SPECS は書き換えない。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

TAXONOMY = "TBL_TAXONOMY"
MEMBERS = "TBL_TAXONOMY_MEMBER"
#: 読む属性（既定の名前。設定ファイルの fields で名前を変えたテーブルには使えない）。
FIELDS = ("SPECS", "LENGTH_M")
#: 分類の表で、分類ではなく諸元の項目の定義の行（mikage/core/obs/taxonomy.py の FIELDS_ROW）。
FIELDS_ROW = "#諸元項目"


def plugin():
    """プラグインの全長の読み方（mikage/core/obs/size_match.py。プラグインが書く値と同じになる）。tools/arcgis の 2 つ上から読む。"""
    root = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    if not os.path.exists(os.path.join(root, "mikage", "core", "obs", "size_match.py")):
        raise SystemExit("mikage/core/obs/size_match.py が見つからない（MIKAGE のフォルダーの tools/arcgis から実行する）")
    if root not in sys.path:
        sys.path.insert(0, root)
    from mikage.core.obs import size_match

    return size_match


def _spec_length(text):
    """SPECS（JSON）の「全長」の文字と、その数値（読めなければ None）。全長がなければ ("", None)。"""
    sm = plugin()
    try:
        specs = json.loads(text) if isinstance(text, str) and text.strip() else None
    except ValueError:
        specs = None
    value = specs.get(sm.LENGTH_SPEC) if isinstance(specs, dict) else None
    if value is None or isinstance(value, (dict, list)) or str(value).strip() == "":
        return "", None
    return str(value).strip(), sm.spec_number(str(value))


def plan(rows):
    """
    表の行（{OID@, PATH?, SPECS, LENGTH_M}）から、何を入れるか: ({OBJECTID: 全長}, 読めない全長の件数,
    LENGTH_M と SPECS の全長が違う件数)。表は変えない。
    """
    updates, unreadable, differ = {}, 0, 0
    for a in rows:
        if str(a.get("PATH") or "").strip() == FIELDS_ROW:
            continue
        text, length = _spec_length(a.get("SPECS"))
        have = a.get("LENGTH_M")
        if have is not None:
            if length is not None and abs(float(have) - length) > 1e-9:
                differ += 1
            continue
        if text and length is None:
            unreadable += 1
        elif length is not None and a.get("OID@") is not None:
            updates[int(a["OID@"])] = length
    return updates, unreadable, differ


# ---- ArcPy ----
def _path(workspace: str, table: str) -> str:
    return workspace.rstrip("\\/") + "\\" + table


def _fields(arcpy, path: str) -> set:
    return {f.name.upper() for f in arcpy.ListFields(path)}


def _rows(arcpy, path: str) -> list:
    names = ["OID@", *FIELDS, *(["PATH"] if "PATH" in _fields(arcpy, path) else [])]
    with arcpy.da.SearchCursor(path, names) as cursor:
        return [dict(zip(names, row)) for row in cursor]


def _write(arcpy, path: str, updates: dict) -> int:
    if not updates:
        return 0
    done = 0
    with arcpy.da.UpdateCursor(path, ["OID@", "LENGTH_M"]) as cursor:
        for row in cursor:
            if int(row[0]) in updates:
                cursor.updateRow([row[0], updates[int(row[0])]])
                done += 1
    return done


def _editing(arcpy, workspace: str, paths):
    """エンタープライズ ジオデータベースでは編集セッションで書く（バージョン対応の表があればマルチユーザー）。"""
    if workspace.lower().rstrip("\\/").endswith(".gdb"):
        return None
    versioned = any(getattr(arcpy.Describe(p), "isVersioned", False) for p in paths)
    editor = arcpy.da.Editor(workspace)
    editor.startEditing(False, versioned)
    editor.startOperation()
    return editor


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="諸元の全長を LENGTH_M に入れる（何度実行してもよい）")
    parser.add_argument("--workspace", required=True, help="データ所有者で接続した .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--taxonomy", default=TAXONOMY, help=f"分類体系の表（既定 {TAXONOMY}）")
    parser.add_argument("--members", default=MEMBERS, help=f"既知の個体の表（既定 {MEMBERS}。なければ飛ばす）")
    parser.add_argument("--dry-run", action="store_true", help="何件入るかだけ出す（変えない）")
    args = parser.parse_args(argv)

    import arcpy  # ArcGIS Pro の Python にだけある

    work = []
    for name in (args.taxonomy, args.members):
        path = _path(args.workspace, name)
        if not arcpy.Exists(path):
            print(f"  {name}: ない（飛ばす）")
            continue
        have = _fields(arcpy, path)
        missing = [f for f in FIELDS if f not in have]
        if missing:
            print(f"  ! {name} に {'・'.join(missing)} がない（create_tables.py をもう一度実行して列を足してから。飛ばす）")
            continue
        updates, unreadable, differ = plan(_rows(arcpy, path))
        print(f"  {name}: 全長を入れる行 {len(updates)} 件")
        if unreadable:
            print(f"    数値の読めない全長: {unreadable} 件（そのまま。諸元の全長を数値に直すと、次に保存したとき入る）")
        if differ:
            print(f"    LENGTH_M と SPECS の全長が違う: {differ} 件（そのまま。プラグインは LENGTH_M を正として読む）")
        work.append((path, name, updates))
    if args.dry_run:
        print("（--dry-run: 何も変えていない）")
        return 0
    editor = _editing(arcpy, args.workspace, [w[0] for w in work])
    try:
        for path, name, updates in work:
            print(f"  {name}: {_write(arcpy, path, updates)} 件に全長を入れた")
    except BaseException:
        if editor is not None:
            editor.abortOperation()
            editor.stopEditing(False)
        raise
    if editor is not None:
        editor.stopOperation()
        editor.stopEditing(True)
    print("  開いている人には、分類体系の編集の「更新」か、次に開いたときに入る")
    return 0


if __name__ == "__main__":
    sys.exit(main())
