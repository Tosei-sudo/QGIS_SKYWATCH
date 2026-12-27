"""MIKAGE が使う Esri のテーブル・フィーチャクラスをジオデータベースに作る（ArcGIS Pro の ArcPy）。

使い方（ArcGIS Pro の Python で。データ所有者のユーザーで接続した .sde を渡す）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" create_tables.py ^
        --workspace C:\\gis\\connections\\mikage_owner.sde --sr 6668 --grant-edit MIKAGE_EDITOR

何度実行してもよい（冪等）:
- ないテーブル・フィーチャクラスを作り、ない属性を足し、エイリアスを表のとおりにし、ない属性インデックスを張る
- 行の識別符号がグローバル ID の表（`mikage_schema.GLOBAL_ID_TABLES`）に、グローバル ID がなければ足す（既にある行に付いたかも確かめる）
- ファイルを添付できる表（`Table.attachments`）の添付を使えるようにする（中身の表 `〈表の名前〉__ATTACH` ができる）。できなくても
  ほかは続け、最後の一覧に出す（添付のほかは使える）
- 既にある属性の型・長さが表と違っても変えない（データを壊さないため。違いは最後に一覧で出す）。Double の桁数（精度・スケール）が
  足りない属性も一覧に出す（ArcGIS Pro 3.2〜3.6 の画面で作った Double は精度 7・スケール 1 になる）
- 表にない属性は消さない
- 属性・インデックスを足せない表（スキーマのロックが取れない［ERROR 000464］: サービス・ArcGIS Pro などが使用中）は
  飛ばして次の表へ進む。足せなかった表は最後に一覧で出し、終了コード 1 で終わる（使っているものを止めてもう一度実行する）。
  `--dry-run` は、足すものがある表のロックが今取れるかも確かめる

テーブル・属性の定義は `mikage_schema.py`（docs/admin/esri-tables.md 「Esri 側のテーブル定義」と同じ）。
"""
from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mikage_schema as schema  # noqa: E402

#: ArcPy の ListFields の型（Field.type）と AddField の型の対応。
FIELD_TYPES = {
    "TEXT": ("String",),
    "DATE": ("Date",),
    "DOUBLE": ("Double",),
    "LONG": ("Integer",),
    "SHORT": ("SmallInteger",),
}
#: Double の属性に要る桁数: 整数の桁（精度 − スケール）と小数の桁。足りないと、大きな値の保存をデータベースが断る
#: （Oracle は ORA-01438。画素位置 PIXEL_X・PIXEL_Y は数万になる）か、小数が丸まる（AI_SCORE 0.87 → 0.9）。
DOUBLE_DIGITS = (7, 2)
#: Describe の shapeType と表の形状。
SHAPE_TYPES = {"POLYGON": "Polygon", "POINT": "Point", "POLYLINE": "Polyline", "MULTIPATCH": "MultiPatch"}
#: 形状を変えられるテーブル（README で「ポリゴンかポイント」「なしも可」のもの）と選べる形状。
GEOMETRY_CHOICES = {
    "TBL_EVENT": ("POLYGON", "NONE"),
    "TBL_REQUEST_HISTORY": ("POLYGON", "NONE"),
    "TBL_AI_RESULT": ("POLYGON", "POINT"),
    "TBL_DETECTION": ("POLYGON", "POINT"),
    "TBL_PLACE_NAME": ("POINT", "POLYGON"),
}


#: スキーマのロックが取れないときの案内（docs/arcgis-setup.md「うまくいかないとき」）。
LOCK_HINT = ("この表を使っているもの（公開したサービス・ArcGIS Pro の地図や属性テーブル・ほかの接続）を止めてから、もう一度実行する。"
             "サービスを止めるのがいちばん確実（そのあと publish_service.py publish で上書き公開すると動き出す）")


class Report:
    """実行した内容と、表との違い（変えなかったもの）と、変えられなかった表。"""

    def __init__(self):
        self.done: list[str] = []
        self.warnings: list[str] = []
        #: 新しく作った（--dry-run では、作る）表。
        self.made: list[str] = []
        #: 変えられなかった表と、その理由（スキーマのロックが取れない・ArcPy のエラー）。
        self.failed: list[str] = []

    def did(self, text: str):
        self.done.append(text)
        print("  " + text)

    def warn(self, text: str):
        self.warnings.append(text)
        print("  ! " + text)

    def fail(self, text: str):
        self.failed.append(text)
        print("  × " + text)


def plan_tables(only=(), skip=(), geometry=None) -> list:
    """作るテーブル（`--tables`・`--skip`・`--geometry` を反映したもの）。"""
    geometry = dict(geometry or {})
    unknown = [n for n in list(only) + list(skip) + list(geometry) if n not in schema.BY_NAME]
    if unknown:
        raise SystemExit("知らないテーブル: " + ", ".join(unknown) + "（使えるもの: " + ", ".join(schema.BY_NAME) + "）")
    out = []
    for table in schema.TABLES:
        if (only and table.name not in only) or table.name in skip:
            continue
        if table.name in geometry:
            choice = geometry[table.name].upper()
            if choice not in GEOMETRY_CHOICES.get(table.name, ()):
                raise SystemExit(f"{table.name} の形状は {', '.join(GEOMETRY_CHOICES.get(table.name, ()) or ('変えられない',))}")
            table = table._replace(geometry=None if choice == "NONE" else choice)
        out.append(table)
    return out


def _field_matches(existing, wanted) -> bool:
    if existing.type not in FIELD_TYPES[wanted.type]:
        return False
    return wanted.type != "TEXT" or not wanted.length or int(existing.length or 0) >= wanted.length


def _narrow(existing, wanted) -> str:
    """Double の属性の桁数が足りないとき、どう足りないか（足りていれば空）。

    桁数はエンタープライズ ジオデータベースだけにある（ファイル ジオデータベースは精度 0 と答える）。
    """
    if wanted.type != "DOUBLE" or existing.type not in FIELD_TYPES["DOUBLE"] + ("Single",):
        return ""
    precision, scale = int(getattr(existing, "precision", 0) or 0), int(getattr(existing, "scale", 0) or 0)
    if precision <= 0:
        return ""
    whole, least = precision - scale, DOUBLE_DIGITS
    problems = []
    if whole < least[0]:
        problems.append(f"整数が {whole} 桁を超える値は保存できない")
    if scale < least[1]:
        problems.append(f"小数は {scale} 桁に丸まる")
    return f"精度 {precision}・スケール {scale}（{'、'.join(problems)}）" if problems else ""


def _pending(arcpy, path: str, table, edit_tracking: bool) -> tuple[list, list]:
    """既にある表に足す属性と、張るインデックス。"""
    existing = {f.name.upper() for f in arcpy.ListFields(path)}
    fields = [f for f in schema.all_fields(table, edit_tracking) if f.name.upper() not in existing]
    indexed = set()
    for index in arcpy.ListIndexes(path):
        names = [f.name.upper() for f in index.fields]
        if len(names) == 1:
            indexed.add(names[0])
    indexes = [name for name in table.indexes if name.upper() not in indexed]
    return fields, indexes


def _check_lock(arcpy, path: str, table, edit_tracking: bool, report: Report) -> None:
    """`--dry-run`: 属性・インデックスを足すのに要る排他のスキーマのロックが今取れないなら、そう出す。"""
    fields, indexes = _pending(arcpy, path, table, edit_tracking)
    todo = [f.name for f in fields] + [f"インデックス {name}" for name in indexes]
    if table.global_id and not getattr(arcpy.Describe(path), "hasGlobalID", False):
        todo.append("グローバル ID")
    if table.attachments and not arcpy.Exists(attachment_path(path)):
        todo.append("添付")
    if todo and not arcpy.TestSchemaLock(path):
        report.fail(f"{table.name}: スキーマのロックが取れない（今実行すると足せない: {'・'.join(todo)}）")


def _is_lock_error(error) -> bool:
    """ArcPy のエラーが、排他のスキーマのロックが取れないもの（ERROR 000464）か。"""
    text = str(error)
    return "000464" in text or "schema lock" in text.lower() or "スキーマ ロック" in text or "スキーマロック" in text


def _cannot(report: Report, table, what: str, error) -> None:
    lock = "（スキーマのロックが取れない）" if _is_lock_error(error) else ""
    report.fail(f"{table.name}: {what}{lock}: {str(error).strip()}")


def ensure_table(arcpy, workspace: str, table, spatial_reference, report: Report, edit_tracking: bool = True,
                 dry_run: bool = False) -> str:
    """1 テーブルを表のとおりにする（なければ作る・属性を足す・エイリアス・インデックス）。そのパスを返す。

    属性・インデックスを足せないとき（スキーマのロックが取れない: サービスなどが使用中。ほかの ArcPy のエラーも）は、
    その表の残りを飛ばして `report.failed` に理由を残す（ほかの表は続けて直す）。
    """
    path = os.path.join(workspace, table.name)
    print(f"{table.name}（{table.title}）")
    if not arcpy.Exists(path):
        if dry_run:
            report.made.append(table.name)
            report.did(f"作る（{table.geometry or '形状なし'}）")
            for f in schema.all_fields(table, edit_tracking):
                report.did(f"属性を足す {f.name}")
            for field in table.indexes:
                report.did(f"インデックスを張る {field}")
            if table.global_id or table.attachments:
                report.did("グローバル ID を足す")
            if table.attachments:
                report.did("添付を使えるようにする")
            return path
        try:
            if table.geometry == "MULTIPATCH":
                # 建物の 3D: Z のある面（マルチパッチ）。
                arcpy.management.CreateFeatureclass(workspace, table.name, table.geometry, has_z="ENABLED",
                                                    spatial_reference=spatial_reference)
            elif table.geometry:
                arcpy.management.CreateFeatureclass(workspace, table.name, table.geometry, spatial_reference=spatial_reference)
            else:
                arcpy.management.CreateTable(workspace, table.name)
        except Exception as e:  # noqa: BLE001 - ほかの表は続けて作る
            _cannot(report, table, "作れない", e)
            return path
        report.made.append(table.name)
        report.did(f"作った（{table.geometry or '形状なし'}）")
    else:
        desc = arcpy.Describe(path)
        shape = getattr(desc, "shapeType", None) if getattr(desc, "dataType", "") == "FeatureClass" else None
        want = SHAPE_TYPES.get(table.geometry) if table.geometry else None
        if shape != want:
            report.warn(f"{table.name} の形状が {shape or 'なし'}（表は {want or 'なし'}）。作り直さない")
        del desc
        if dry_run:
            _check_lock(arcpy, path, table, edit_tracking, report)
    if not dry_run:
        try:
            arcpy.AlterAliasName(path, table.title)
        except Exception as e:  # noqa: BLE001 - エイリアスは付かなくても使える
            report.warn(f"{table.name} のエイリアスを付けられない: {e}")

    existing = {f.name.upper(): f for f in arcpy.ListFields(path)}
    for wanted in schema.all_fields(table, edit_tracking):
        have = existing.get(wanted.name.upper())
        if have is None:
            if not dry_run:
                try:
                    arcpy.management.AddField(path, wanted.name, wanted.type, field_length=wanted.length,
                                              field_alias=wanted.alias, field_is_nullable="NULLABLE")
                except Exception as e:  # noqa: BLE001 - ほかの表は続けて直す
                    _cannot(report, table, f"属性 {wanted.name} を足せない", e)
                    return path
            report.did(f"属性を足した {wanted.name}（{wanted.type}{f'({wanted.length})' if wanted.length else ''}）")
            continue
        if not _field_matches(have, wanted):
            report.warn(f"{table.name}.{have.name} は {have.type}({have.length})（表は {wanted.type}"
                        f"{f'({wanted.length})' if wanted.length else ''}）。変えない")
        narrow = _narrow(have, wanted)
        if narrow:
            report.warn(f"{table.name}.{have.name} の桁数が足りない: {narrow}。変えない（直し方は docs/arcgis-setup.md「数値の桁数を広げる」）")
        if (have.aliasName or "") != wanted.alias and not dry_run:
            try:
                arcpy.management.AlterField(path, have.name, new_field_alias=wanted.alias)
                report.did(f"エイリアス {have.name} → {wanted.alias}")
            except Exception as e:  # noqa: BLE001
                report.warn(f"{table.name}.{have.name} のエイリアスを変えられない: {e}")

    indexed = set()
    for index in arcpy.ListIndexes(path):
        names = [f.name.upper() for f in index.fields]
        if len(names) == 1:
            indexed.add(names[0])
    for field in table.indexes:
        if field.upper() in indexed:
            continue
        if not dry_run:
            try:
                arcpy.management.AddIndex(path, [field], schema.index_name(table.name, field), "NON_UNIQUE", "ASCENDING")
            except Exception as e:  # noqa: BLE001 - ほかの表は続けて直す
                _cannot(report, table, f"インデックス {field} を張れない", e)
                return path
        report.did(f"インデックスを張った {field}")
    if table.global_id or table.attachments:  # （添付は、グローバル ID があればそれで行を指す。行を入れ直しても外れない）
        ensure_global_ids(arcpy, path, table, report, dry_run)
    if table.attachments:
        ensure_attachments(arcpy, path, table, report, dry_run)
    return path


def ensure_global_ids(arcpy, path: str, table, report: Report, dry_run: bool = False) -> None:
    """グローバル ID がなければ足し、既にある行にも付いたかを確かめる（付いていない行があれば「表と違うところ」に出す）。"""
    if getattr(arcpy.Describe(path), "hasGlobalID", False):
        return
    if dry_run:
        report.did("グローバル ID を足す")
        return
    try:
        arcpy.management.AddGlobalIDs(path)
    except Exception as e:  # noqa: BLE001 - ほかの表は続けて直す
        _cannot(report, table, "グローバル ID を足せない", e)
        return
    report.did("グローバル ID を足した")
    try:
        with arcpy.da.SearchCursor(path, [arcpy.Describe(path).globalIDFieldName]) as cursor:
            blank = sum(1 for (value,) in cursor if not value)
    except Exception as e:  # noqa: BLE001 - 足せてはいる
        report.warn(f"{table.name} の行にグローバル ID が付いたか確かめられない: {e}")
        return
    if blank:
        report.warn(f"{table.name} のグローバル ID が空の行 {blank} 件")


def attachment_path(path: str) -> str:
    """表の添付の中身を入れる表（ArcGIS が決める名前）。"""
    return path + "__ATTACH"


def ensure_attachments(arcpy, path: str, table, report: Report, dry_run: bool = False) -> None:
    """行にファイルを添付できるようにする。できなくても表のほかの部分は使えるので、「表と違うところ」に出して続ける。"""
    if arcpy.Exists(attachment_path(path)):
        return
    if dry_run:
        report.did("添付を使えるようにする")
        return
    try:
        arcpy.management.EnableAttachments(path)
    except Exception as e:  # noqa: BLE001 - 添付のほかは使える
        lock = "スキーマのロックが取れない。" if _is_lock_error(e) else ""
        report.warn(f"{table.name} の添付を使えるようにできない（{lock}添付のほかは使える。もう一度実行すると、添付だけやり直す）: {str(e).strip()}")
        return
    report.did("添付を使えるようにした")


def grant(arcpy, path: str, table, view_users=(), edit_users=(), report: Report = None, dry_run: bool = False):
    """データベースのユーザー・ロールに権限を付ける（エンタープライズ ジオデータベース）。

    編集のユーザーには、プラグインが書き込むテーブルだけ編集の権限（読みのテーブルは閲覧だけ）。添付の中身の表にも同じ権限
    （ArcGIS は、つながりのある 2 つの表の両方に権限を付けるよう求めている）。
    """
    attached = attachment_path(path) if table.attachments else ""
    for user in list(view_users) + list(edit_users):
        edit = user in edit_users and table.writable
        if not dry_run:
            arcpy.management.ChangePrivileges(path, user, "GRANT", "GRANT" if edit else "AS_IS")
            if attached and arcpy.Exists(attached):
                try:
                    arcpy.management.ChangePrivileges(attached, user, "GRANT", "GRANT" if edit else "AS_IS")
                except Exception as e:  # noqa: BLE001 - 添付のほかは使える
                    if report:
                        report.warn(f"{table.name} の添付に {user} の権限を付けられない（添付のほかは使える）: {str(e).strip()}")
        if report:
            report.did(f"権限 {user}: 閲覧{'・編集' if edit else ''}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MIKAGE の Esri テーブルを作る（何度実行してもよい）")
    parser.add_argument("--workspace", required=True, help="データ所有者で接続した .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--sr", type=int, default=4326, help="フィーチャクラスの座標系の EPSG（既定 4326。JGD2011 なら 6668）")
    parser.add_argument("--tables", nargs="*", default=[], help="作るテーブルだけ（既定はすべて）")
    parser.add_argument("--skip", nargs="*", default=[], help="作らないテーブル（ほかのシステムが作る画像カタログなど）")
    parser.add_argument("--geometry", nargs="*", default=[], metavar="TABLE=TYPE",
                        help="形状を変える（TBL_AI_RESULT=POINT、TBL_DETECTION=POINT、TBL_EVENT=NONE、TBL_PLACE_NAME=POLYGON）")
    parser.add_argument("--no-edit-tracking", action="store_true", help="作成者・更新者の 4 属性を足さない")
    parser.add_argument("--grant-view", nargs="*", default=[], help="閲覧の権限を付けるユーザー・ロール")
    parser.add_argument("--grant-edit", nargs="*", default=[], help="書き込みのテーブルに編集の権限を付けるユーザー・ロール（公開に使うユーザーなど）")
    parser.add_argument("--dry-run", action="store_true", help="何をするかだけ出す（作らない）")
    args = parser.parse_args(argv)

    geometry = {}
    for item in args.geometry:
        if "=" not in item:
            parser.error(f"--geometry は TABLE=TYPE: {item}")
        name, kind = item.split("=", 1)
        geometry[name.strip()] = kind.strip()
    tables = plan_tables(args.tables, args.skip, geometry)

    import arcpy  # ArcGIS Pro の Python にだけある

    if not arcpy.Exists(args.workspace):
        raise SystemExit(f"ワークスペースがない: {args.workspace}")
    sr = arcpy.SpatialReference(args.sr)
    report = Report()
    granting = bool(args.grant_view or args.grant_edit)
    file_gdb = args.workspace.lower().rstrip("\\/").endswith(".gdb")
    if granting and file_gdb:
        report.warn("ファイル ジオデータベースには権限を付けられない（--grant-* は .sde のとき）")
        granting = False
    for table in tables:
        failed = len(report.failed)
        path = ensure_table(arcpy, args.workspace, table, sr, report, not args.no_edit_tracking, args.dry_run)
        if granting and len(report.failed) == failed and (args.dry_run or arcpy.Exists(path)):
            try:
                grant(arcpy, path, table, args.grant_view, args.grant_edit, report, args.dry_run)
            except Exception as e:  # noqa: BLE001 - ほかの表は続けて直す
                _cannot(report, table, "権限を付けられない", e)
    print()
    print(f"{len(tables)} テーブル、{len(report.done)} 件の変更{'（予定）' if args.dry_run else ''}")
    if report.warnings:
        print("表と違うところ（変えていない）:")
        for w in report.warnings:
            print("  " + w)
    if report.made and not args.grant_edit and not file_gdb:
        print(f"新しい表 {len(report.made)} 件には、データ所有者のほかに権限がない。公開に使うユーザーがデータ所有者と違うなら、"
              "--grant-edit 〈そのユーザー〉 を付けて実行する（何度実行してもよい）")
    if report.failed:
        print(f"変えられなかった表（{len(report.failed)}）:")
        for f in report.failed:
            print("  " + f)
        if any("スキーマのロック" in f for f in report.failed):
            print("  → " + LOCK_HINT)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
