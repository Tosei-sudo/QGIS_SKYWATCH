"""分類 ID（CLASS_ID）・個体 ID（MEMBER_ID）を、前からある分類・観測記録・確認範囲に入れる（ArcGIS Pro の ArcPy）。

2026-12-01 tsudo「個体テーブルはIDがあるのに分類がないのはなぜ？」「やりましょうか」（分類に ID を付けて記録と繋ぐ）。
列は create_tables.py をもう一度実行すると足される。プラグインが入れるのは、分類体系を保存したとき（分類）と、
記録を保存したとき（記録・範囲）だけなので、前からある行はこのツールか、プラグインの
「分類体系の編集」→「その他」→「記録の種別をそろえる…」で入れる（入る値はどちらも同じ）。

使い方（ArcGIS Pro の Python で。データ所有者のユーザーで接続した .sde を渡す。MIKAGE のフォルダーの tools/arcgis から実行する）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" class_ids.py ^
        --workspace C:\\gis\\connections\\mikage_owner.sde --dry-run

すること（何度実行してもよい。2 回目からは足りないものだけ）:
1. TBL_TAXONOMY の CLASS_ID が空の分類に ID を入れる（パスから決まる UUID v5。プラグインが同じ分類に付ける値と同じ）
2. TBL_OBSERVATION の記録に、種別の分類の CLASS_ID と、モノの名前が既知の個体（TBL_TAXONOMY_MEMBER）の
   名前か別名と同じときその MEMBER_ID を入れる（種別の分類とその上下の個体で 1 つに決まるときだけ）
3. TBL_OBSERVATION_AREA の確認範囲に、対象の種別の分類の CLASS_ID を入れる
4. 古い名前（今はどの分類でもないパス）のままで CLASS_ID のある記録・範囲の種別を、その分類の今のパスにする
5. 分類体系にない種別（自由に書いた種別など）を件数つきで出す（そのまま。分類を足すか、記録の種別を直す）

修正日時（UPDATED_AT）・更新者は変えない（変えると、開いている人の画面で「ほかの人が更新した」記録になる）。
モノの名前（OBJECT_NAME）は書き換えない。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter

TAXONOMY = "TBL_TAXONOMY"
MEMBERS = "TBL_TAXONOMY_MEMBER"
OBSERVATIONS = "TBL_OBSERVATION"
AREAS = "TBL_OBSERVATION_AREA"

#: 読む属性（既定の名前。設定ファイルの fields で名前を変えたテーブルには使えない）。
TAXONOMY_FIELDS = ("PATH", "CLASS_ID", "MEMBERS", "SPECS", "SORT_ORDER")
MEMBER_FIELDS = ("MEMBER_ID", "CLASS_PATH", "MEMBER_NAME", "ALIASES", "SPECS", "SORT_ORDER")
RECORD_FIELDS = ("OBS_ID", "KIND", "CLASS_ID", "OBJECT_NAME", "MEMBER_ID")
AREA_FIELDS = ("AREA_ID", "KIND", "CLASS_ID")


def plugin():
    """プラグインの分類の扱い（mikage/core/obs。プラグインの分類 ID・個体 ID と同じ値になる）。tools/arcgis の 2 つ上から読む。"""
    root = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    if not os.path.exists(os.path.join(root, "mikage", "core", "obs", "class_ids.py")):
        raise SystemExit("mikage/core/obs/class_ids.py が見つからない（MIKAGE のフォルダーの tools/arcgis から実行する）")
    if root not in sys.path:
        sys.path.insert(0, root)
    from mikage.core.obs import class_ids, taxonomy

    return taxonomy, class_ids


def _text(v) -> str:
    return "" if v is None else str(v)


def _number(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    try:
        return float(_text(v).strip()) if _text(v).strip() else None
    except ValueError:
        return None


def _json(text):
    try:
        return json.loads(text) if isinstance(text, str) and text.strip() else None
    except ValueError:
        return None


def classes_of(taxonomy_rows, member_rows=()):
    """
    表の行（{属性名: 値}。分類の表は OID@ に OBJECTID）から、プラグインが読むのと同じ分類（ID 付き）と、
    諸元の項目（#諸元項目 の行。なければ None）と、個体の表にある個体 ID。
    """
    tx, _ = plugin()
    fields = None
    rows = []
    for a in taxonomy_rows:
        if _text(a.get("PATH")).strip() == tx.FIELDS_ROW:
            fields = tx.spec_fields_of(_json(a.get("SPECS")), []) if _json(a.get("SPECS")) is not None else None
            continue
        path = tx.path_of(_text(a.get("PATH")))
        if not path:
            continue
        order = _number(a.get("SORT_ORDER"))
        members = [s.strip() for s in re.split(r"[,、\n]", _text(a.get("MEMBERS"))) if s.strip()] or None
        rows.append((tx.Taxon(path=path, members=members, id=_text(a.get("CLASS_ID")).strip() or None),
                     order if order is not None else len(rows)))
    rows.sort(key=lambda r: r[1])
    taxa = tx.with_ids(tx.normalize(t for t, _ in rows))
    by_kind = {tx.kind_of(t.path): t for t in taxa}
    kept = set()
    seen = set()
    found = []
    for a in member_rows:
        member_id = _text(a.get("MEMBER_ID")).strip()
        path = tx.path_of(_text(a.get("CLASS_PATH")))
        name = tx.segment_name(_text(a.get("MEMBER_NAME")))
        if not member_id or not path or not name or member_id in kept:
            continue
        kept.add(member_id)
        key = (tx.kind_of(path), name)
        if key in seen:
            continue
        seen.add(key)
        specs = dict(tx.specs_of(_json(a.get("SPECS"))) or {})
        aliases = tx.split_list(_text(a.get("ALIASES")))
        if aliases:
            specs[tx.ALIAS_FIELD] = "、".join(aliases)
        order = _number(a.get("SORT_ORDER"))
        found.append((key, tx.Member(name, specs or None, id=member_id), order if order is not None else 1e12))
    for (kind, name), member, _ in sorted(found, key=lambda r: r[2]):
        t = by_kind.get(kind)
        if t is None:
            continue
        if name not in (t.members or []):
            t.members = [*(t.members or []), name]
        t.member_info = {**(t.member_info or {}), name: member}
    return taxa, fields, kept


def class_id_updates(taxonomy_rows, taxa) -> dict:
    """分類の表で CLASS_ID を入れる（直す）行: {OBJECTID: ID}（空の行と、ほかの分類と同じ ID を写した行）。"""
    tx, _ = plugin()
    want = {tx.kind_of(t.path): t.id for t in taxa}
    out = {}
    for a in taxonomy_rows:
        if _text(a.get("PATH")).strip() == tx.FIELDS_ROW:
            continue
        kind = tx.kind_of(tx.path_of(_text(a.get("PATH"))))
        if kind in want and _text(a.get("CLASS_ID")).strip() != want[kind] and a.get("OID@") is not None:
            out[int(a["OID@"])] = want[kind]
    return out


def plan(taxonomy_rows, member_rows, record_rows, area_rows):
    """何を入れるか: (分類の表の {OBJECTID: CLASS_ID}, ClassSync（記録・範囲の変更と件数）)。表は変えない。"""
    _, ci = plugin()
    taxa, fields, kept = classes_of(taxonomy_rows, member_rows)
    marks = [ci.ClassMark(_text(a.get("OBS_ID")), _text(a.get("KIND")), _text(a.get("CLASS_ID")).strip(),
                          _text(a.get("OBJECT_NAME")), _text(a.get("MEMBER_ID")).strip()) for a in record_rows]
    area_marks = [ci.ClassMark(_text(a.get("AREA_ID")), _text(a.get("KIND")), _text(a.get("CLASS_ID")).strip()) for a in area_rows]
    # Only the individuals with a row (as the plugin with a shared classification; none without the table).
    sync = ci.plan_sync([m for m in marks if m.id], [m for m in area_marks if m.id], taxa, fields, kept)
    return class_id_updates(taxonomy_rows, taxa), sync


# ---- ArcPy ----
def _path(workspace: str, table: str) -> str:
    return workspace.rstrip("\\/") + "\\" + table


def _fields(arcpy, path: str) -> set:
    return {f.name.upper() for f in arcpy.ListFields(path)}


def _rows(arcpy, path: str, names, oid: bool = False) -> list:
    have = _fields(arcpy, path)
    read = [n for n in names if n in have]
    cursor_fields = (["OID@"] if oid else []) + read
    with arcpy.da.SearchCursor(path, cursor_fields) as cursor:
        return [dict(zip(cursor_fields, row)) for row in cursor]


def _write(arcpy, path: str, key: str, changes: dict, names) -> int:
    """changes {キーの値: {kind, class_id, member_id}} を UpdateCursor で入れる（ほかの属性は変えない）。"""
    if not changes:
        return 0
    cols = {"kind": "KIND", "class_id": "CLASS_ID", "member_id": "MEMBER_ID"}
    write = [cols[k] for k in ("kind", "class_id", "member_id") if cols[k] in names]
    done = 0
    with arcpy.da.UpdateCursor(path, [key, *write]) as cursor:
        for row in cursor:
            change = changes.get(_text(row[0]))
            if not change:
                continue
            new = list(row)
            for i, col in enumerate(write, 1):
                role = next(k for k, v in cols.items() if v == col)
                if role in change:
                    new[i] = change[role] or None
            if new != list(row):
                cursor.updateRow(new)
                done += 1
    return done


def _write_ids(arcpy, path: str, updates: dict) -> int:
    if not updates:
        return 0
    done = 0
    with arcpy.da.UpdateCursor(path, ["OID@", "CLASS_ID"]) as cursor:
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
    parser = argparse.ArgumentParser(description="分類 ID・個体 ID を前からある分類・観測記録・確認範囲に入れる（何度実行してもよい）")
    parser.add_argument("--workspace", required=True, help="データ所有者で接続した .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--taxonomy", default=TAXONOMY, help=f"分類体系の表（既定 {TAXONOMY}）")
    parser.add_argument("--members", default=MEMBERS, help=f"既知の個体の表（既定 {MEMBERS}。なければ個体 ID は入れない）")
    parser.add_argument("--observations", default=OBSERVATIONS, help=f"観測記録（既定 {OBSERVATIONS}）")
    parser.add_argument("--areas", default=AREAS, help=f"確認範囲（既定 {AREAS}）")
    parser.add_argument("--dry-run", action="store_true", help="何件入るかだけ出す（変えない）")
    args = parser.parse_args(argv)

    import arcpy  # ArcGIS Pro の Python にだけある

    ws = args.workspace
    tax, mem, obs, area = (_path(ws, t) for t in (args.taxonomy, args.members, args.observations, args.areas))
    if not arcpy.Exists(tax):
        raise SystemExit(f"分類体系の表がない: {tax}")
    if "CLASS_ID" not in _fields(arcpy, tax):
        raise SystemExit(f"{args.taxonomy} に CLASS_ID がない（create_tables.py をもう一度実行して列を足してから）")
    taxonomy_rows = _rows(arcpy, tax, TAXONOMY_FIELDS, oid=True)
    member_rows = _rows(arcpy, mem, MEMBER_FIELDS) if arcpy.Exists(mem) else []
    tables = []
    record_rows, area_rows = [], []
    for path, name, names in ((obs, args.observations, RECORD_FIELDS), (area, args.areas, AREA_FIELDS)):
        if not arcpy.Exists(path):
            print(f"  {name}: ない（飛ばす）")
            continue
        have = _fields(arcpy, path)
        if "CLASS_ID" not in have:
            print(f"  ! {name} に CLASS_ID がない（create_tables.py をもう一度実行して列を足してから。飛ばす）")
            continue
        rows = _rows(arcpy, path, names)
        tables.append((path, name, names[0], have))
        if path == obs:
            record_rows = rows
            if "MEMBER_ID" not in have:
                print(f"  ! {name} に MEMBER_ID がない（個体 ID は入れない）")
        else:
            area_rows = rows
    updates, sync = plan(taxonomy_rows, member_rows, record_rows, area_rows)
    print(f"  {args.taxonomy}: 分類 ID を入れる分類 {len(updates)} 件")
    print(f"  {args.observations}: {len(sync.records)} 件、{args.areas}: {len(sync.areas)} 件が変わる"
          f"（{sync.summary()}）")
    for kind, n in Counter(sync.unknown).most_common(20):
        print(f"    分類体系にない種別: {kind}（{n} 件。そのまま）")
    if args.dry_run:
        print("（--dry-run: 何も変えていない）")
        return 0
    editor = _editing(arcpy, ws, [tax] + [t[0] for t in tables])
    try:
        n = _write_ids(arcpy, tax, updates)
        print(f"  {args.taxonomy}: {n} 件に分類 ID を入れた")
        for path, name, key, have in tables:
            changes = sync.records if path == obs else sync.areas
            print(f"  {name}: {_write(arcpy, path, key, changes, have)} 件を直した")
    except BaseException:
        if editor is not None:
            editor.abortOperation()
            editor.stopEditing(False)
        raise
    if editor is not None:
        editor.stopOperation()
        editor.stopEditing(True)
    print("  開いている人には、画像を替えるか「最新を取得」で入る（修正日時は変えていない）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
