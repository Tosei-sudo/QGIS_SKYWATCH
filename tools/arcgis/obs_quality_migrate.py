"""前からある観測記録を、確認の流れ（観測記録の品質保証）に合わせて整える（ArcGIS Pro の ArcPy）。

2026-12-05 tsudo「過去データを整形するスクリプトも作っておいて 過去データはいったんすべて確認済みの状態にしたい 同定も埋めるように」。
列（READ_KIND・REVIEW_STATE）と確認の表（TBL_OBS_REVIEW）は create_tables.py をもう一度実行すると足される。
プラグインは状態の空の記録を確認済み、判読の種別の空の記録を種別と同じとみなすので、入れなくても動くが、
ダッシュボード・SQL・ほかのシステムから見て値がそろうように入れる。

使い方（ArcGIS Pro の Python で。データ所有者のユーザーで接続した .sde を渡す。MIKAGE のフォルダーの tools/arcgis から実行する）:

    "C:\\Program Files\\ArcGIS\\Pro\\bin\\Python\\scripts\\propy.bat" obs_quality_migrate.py ^
        --workspace C:\\gis\\connections\\mikage_owner.sde --dry-run

すること（何度実行してもよい。2 回目からは足りないものだけ）:
1. TBL_OBSERVATION の確認の状態（REVIEW_STATE）が空の記録を「確認済み」にする（消した記録も）
2. 判読の種別（READ_KIND）が空の記録に、種別（KIND）を入れる（前の記録は、判読と同定が同じ値だったため）
3. 同定の分類 ID・個体 ID（CLASS_ID・MEMBER_ID）を class_ids.py と同じやり方で入れる（分類体系の表に CLASS_ID が
   あるとき。--no-class-ids で飛ばす）
4. 作業中・確認待ち・差し戻しの記録は件数を出してそのまま。--all-states で、それも確認済みにし、
   確認の表（TBL_OBS_REVIEW）の確認待ち・確認中・差し戻しの確認を確認済みにする（メモに「移行で確認済み」）

修正日時（UPDATED_AT）・更新者は変えない（変えると、通報の「通報後に訂正あり」や、開いている人の画面で
「ほかの人が更新した」記録になる）。種別（KIND）も変えない。
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone

OBSERVATIONS = "TBL_OBSERVATION"
REVIEWS = "TBL_OBS_REVIEW"

#: 記録の状態（mikage/core/obs/reviews.py と同じ値）。
WORKING, WAITING, REVIEWING, DONE, RETURNED = "作業中", "確認待ち", "確認中", "確認済み", "差し戻し"
#: まだ確認していない記録の状態（--all-states で確認済みにする）。
UNSURE_STATES = (WORKING, WAITING, RETURNED)
#: まだ閉じていない確認（--all-states で確認済みにする）。
OPEN_REVIEW_STATES = (WAITING, REVIEWING, RETURNED)
#: --all-states で閉じた確認のメモ。
MIGRATED_NOTE = "移行で確認済み"
#: TBL_OBS_REVIEW.NOTE の長さ（mikage_schema.py）。
NOTE_LENGTH = 2000

RECORD_FIELDS = ("OBS_ID", "KIND", "READ_KIND", "REVIEW_STATE")
REVIEW_FIELDS = ("REVIEW_ID", "STATE", "DONE_AT", "NOTE")


def _text(v) -> str:
    return "" if v is None else str(v).strip()


class Plan:
    """何を入れるか（表は変えない）: changes {OBS_ID: {列: 値}} と件数。"""

    def __init__(self):
        self.changes: dict = {}
        self.states = 0          # 確認済みにする記録
        self.read_kinds = 0      # 判読の種別を入れる記録
        self.no_kind = 0         # 種別も判読の種別も空（そのまま）
        self.left = Counter()    # そのままにする未確認の状態

    def _set(self, record_id: str, column: str, value: str):
        self.changes.setdefault(record_id, {})[column] = value

    def summary(self) -> str:
        parts = [f"確認済みにする {self.states} 件", f"判読の種別を入れる {self.read_kinds} 件"]
        if self.no_kind:
            parts.append(f"種別のない記録 {self.no_kind} 件（そのまま）")
        parts += [f"{state} {n} 件（そのまま。--all-states で確認済み）" for state, n in sorted(self.left.items())]
        return "、".join(parts)


def plan(record_rows, all_states: bool = False) -> Plan:
    """記録の行（{属性名: 値}）から、確認済みにする記録と判読の種別を入れる記録。"""
    p = Plan()
    for a in record_rows:
        record_id = _text(a.get("OBS_ID"))
        if not record_id:
            continue
        state = _text(a.get("REVIEW_STATE"))
        if not state or (all_states and state in UNSURE_STATES):
            p._set(record_id, "REVIEW_STATE", DONE)
            p.states += 1
        elif state in UNSURE_STATES:
            p.left[state] += 1
        kind = _text(a.get("KIND"))
        if not _text(a.get("READ_KIND")):
            if kind:
                p._set(record_id, "READ_KIND", kind)
                p.read_kinds += 1
            else:
                p.no_kind += 1
    return p


def review_plan(review_rows, now: datetime) -> dict:
    """--all-states: 閉じていない確認を確認済みにする {REVIEW_ID: {列: 値}}（メモに「移行で確認済み」を足す）。"""
    out = {}
    for a in review_rows:
        review_id = _text(a.get("REVIEW_ID"))
        if not review_id or _text(a.get("STATE")) not in OPEN_REVIEW_STATES:
            continue
        note, mark = _text(a.get("NOTE")), f"（{MIGRATED_NOTE}）"
        out[review_id] = {"STATE": DONE, "DONE_AT": now,
                          "NOTE": note[:NOTE_LENGTH - len(mark)] + mark if note else MIGRATED_NOTE}
    return out


# ---- ArcPy ----
def _path(workspace: str, table: str) -> str:
    return workspace.rstrip("\\/") + "\\" + table


def _fields(arcpy, path: str) -> set:
    return {f.name.upper() for f in arcpy.ListFields(path)}


def _rows(arcpy, path: str, names) -> list:
    with arcpy.da.SearchCursor(path, list(names)) as cursor:
        return [dict(zip(names, row)) for row in cursor]


def _write(arcpy, path: str, key: str, changes: dict) -> int:
    """changes {キーの値: {列: 値}} を UpdateCursor で入れる（ほかの属性は変えない）。"""
    if not changes:
        return 0
    columns = sorted({c for change in changes.values() for c in change})
    done = 0
    with arcpy.da.UpdateCursor(path, [key, *columns]) as cursor:
        for row in cursor:
            change = changes.get(_text(row[0]))
            if not change:
                continue
            new = [row[0], *(change.get(c, row[i]) for i, c in enumerate(columns, 1))]
            if new != list(row):
                cursor.updateRow(new)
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


def _class_ids(args) -> None:
    """同定の分類 ID・個体 ID（class_ids.py。同じフォルダー）。分類体系の表か列がなければ飛ばす。"""
    print("同定（分類 ID・個体 ID）:")
    import class_ids

    argv = ["--workspace", args.workspace, "--observations", args.observations]
    if args.dry_run:
        argv.append("--dry-run")
    try:
        class_ids.main(argv)
    except SystemExit as e:
        print(f"  飛ばした（{e}。あとで class_ids.py だけ実行してもよい）")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="前からある観測記録を確認済みにし、判読の種別と同定を入れる（何度実行してもよい）")
    parser.add_argument("--workspace", required=True, help="データ所有者で接続した .sde（試すならファイル ジオデータベース .gdb も可）")
    parser.add_argument("--observations", default=OBSERVATIONS, help=f"観測記録（既定 {OBSERVATIONS}）")
    parser.add_argument("--reviews", default=REVIEWS, help=f"観測記録の確認（既定 {REVIEWS}。--all-states で使う）")
    parser.add_argument("--all-states", action="store_true",
                        help="作業中・確認待ち・差し戻しの記録も確認済みにし、閉じていない確認も確認済みにする")
    parser.add_argument("--no-class-ids", action="store_true", help="同定の分類 ID・個体 ID は入れない（class_ids.py を実行しない）")
    parser.add_argument("--dry-run", action="store_true", help="何件変わるかだけ出す（変えない）")
    args = parser.parse_args(argv)

    import arcpy  # ArcGIS Pro の Python にだけある

    obs = _path(args.workspace, args.observations)
    if not arcpy.Exists(obs):
        raise SystemExit(f"観測記録の表がない: {obs}")
    missing = [n for n in ("READ_KIND", "REVIEW_STATE") if n not in _fields(arcpy, obs)]
    if missing:
        raise SystemExit(f"{args.observations} に {'・'.join(missing)} がない（create_tables.py をもう一度実行して列を足してから）")
    p = plan(_rows(arcpy, obs, RECORD_FIELDS), args.all_states)
    print(f"{args.observations}: {len(p.changes)} 件が変わる（{p.summary()}）")
    reviews = _path(args.workspace, args.reviews)
    review_changes = {}
    if args.all_states:
        if arcpy.Exists(reviews):
            review_changes = review_plan(_rows(arcpy, reviews, REVIEW_FIELDS), datetime.now(timezone.utc).replace(tzinfo=None))
            print(f"{args.reviews}: 閉じていない確認 {len(review_changes)} 件を確認済みにする")
        else:
            print(f"{args.reviews}: ない（飛ばす）")
    if args.dry_run:
        print("（--dry-run: 何も変えていない）")
    else:
        paths = [obs] + ([reviews] if review_changes else [])
        editor = _editing(arcpy, args.workspace, paths)
        try:
            print(f"  {args.observations}: {_write(arcpy, obs, 'OBS_ID', p.changes)} 件を直した")
            if review_changes:
                print(f"  {args.reviews}: {_write(arcpy, reviews, 'REVIEW_ID', review_changes)} 件を確認済みにした")
        except BaseException:
            if editor is not None:
                editor.abortOperation()
                editor.stopEditing(False)
            raise
        if editor is not None:
            editor.stopOperation()
            editor.stopEditing(True)
    if not args.no_class_ids:
        _class_ids(args)
    if not args.dry_run:
        print("開いている人には、画像を替えるか「最新を取得」で入る（修正日時は変えていない）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
