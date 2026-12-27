"""変わらない番号（NA-000123・SAT-000001 …）を表の行に振る仕組み（ArcGIS Pro の ArcPy）。`named_area_ids.py`・`assign_ids.py` が使う。

2026-11-24 tsudo「自動採番が欲しい」「全てに付番すること」（地名）、2026-12-25「ミカゲで管理するデータは全て識別符号が
あるべき」。振り方は 1 つ: 空の行に、今ある番号のいちばん大きいものの次から `OBJECTID` の順に振り、その後は Oracle の
シーケンスと属性ルールが、行を足したとき（番号が空のとき）に振る。振った番号は変えない・使い回さない。

ほかの表の番号もこれで振る: `Numbered` に表・属性・番号の頭を書いて `run` に渡す。
"""
from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple


class Numbered(NamedTuple):
    """番号を振る表 1 つ。"""
    table: str
    field: str
    #: 番号の頭（`SAT-`）。
    prefix: str
    #: 番号の呼び名（「衛星 ID」）と、その行の呼び名（「衛星」）。画面の案内と、重なりを止めたときの言葉。
    title: str
    row: str
    digits: int = 6
    #: 1 つのものを何行かに分けられる表（モードごとに行を分けた衛星）で、同じものと見る属性（先に書いた、空でないもの）。
    #: 同じものの行には同じ番号を振る。空なら 1 行に 1 つで、重なりを制約ルールで止める。
    same: tuple = ()
    #: False: 重なりを止める制約ルールを作らない。人が番号を手で入れることのない記録の表で、行が多く（履歴・検出結果）、
    #: 足すたびに全部の行と比べると遅い。シーケンスの番号どうしは重ならない。
    unique: bool = True

    @property
    def sequence(self) -> str:
        return f"SEQ_{self.field}"

    @property
    def calc_rule(self) -> str:
        return f"MIKAGE_{self.field}"

    @property
    def unique_name(self) -> str:
        return f"MIKAGE_{self.field}_UNIQUE"

    def text(self, number: int) -> str:
        return f"{self.prefix}{number:0{self.digits}d}"


def number_of(text, prefix: str):
    """`NA-000123` の 123（ほかの形は None）。"""
    t = (text or "").strip()
    if not t.upper().startswith(prefix.upper()):
        return None
    rest = t[len(prefix):]
    return int(rest) if rest.isdigit() else None


def _same_key(values) -> str:
    """同じものと見る値（先に書いた、空でないもの）。どれも空なら ""。"""
    for i, v in enumerate(values):
        text = str(v if v is not None else "").strip().lower()
        if text:
            return f"{i}:{text}"
    return ""


def plan_numbers(rows, spec: Numbered):
    """行 (OBJECTID, 番号, 同じものと見る値…) の並びから、空の行に振る番号 {OBJECTID: 番号} と、その後のいちばん大きい番号。"""
    rows = sorted(rows, key=lambda r: r[0])
    largest = max((n for n in (number_of(r[1], spec.prefix) for r in rows) if n is not None), default=0)
    known: dict = {}
    for r in rows:
        key = _same_key(r[2:])
        if key and (r[1] or "").strip():
            known.setdefault(key, r[1].strip())
    out = {}
    for r in rows:
        if (r[1] or "").strip():
            continue
        key = _same_key(r[2:])
        if key and key in known:
            out[r[0]] = known[key]
            continue
        largest += 1
        out[r[0]] = spec.text(largest)
        if key:
            known[key] = out[r[0]]
    return out, largest


def number_problems(rows, spec: Numbered) -> list:
    """番号の誤り: 違うものの行が同じ番号、同じものの行が違う番号。"""
    by_number: dict = {}
    by_thing: dict = {}
    count: Counter = Counter()
    for i, r in enumerate(rows):
        number = (r[1] or "").strip().upper()
        if not number:
            continue
        key = _same_key(r[2:]) or f"行 {i}"
        count[number] += 1
        by_number.setdefault(number, set()).add(key)
        by_thing.setdefault(key, set()).add(number)
    twice = sorted(n for n, keys in by_number.items() if len(keys) > 1) if spec.same else \
        sorted(n for n, times in count.items() if times > 1)
    out = []
    if twice:
        out.append(f"{spec.title}が重なっている（直してからもう一度）: " + "、".join(twice[:10]))
    split = sorted("・".join(sorted(ns)) for ns in by_thing.values() if len(ns) > 1)
    if split:
        out.append(f"同じ{spec.row}の行の{spec.title}が違う（どちらかにそろえる）: " + "、".join(split[:10]))
    return out


def calculation_rule(spec: Numbered, owner: str) -> str:
    """計算ルールの式（Arcade）。空のときだけ番号を振り、手で入れた番号はそのまま。"""
    sequence = f"{owner}.{spec.sequence}" if owner else spec.sequence
    return (f"if (!IsEmpty($feature.{spec.field}) && Trim($feature.{spec.field}) != '') {{\n"
            f"    return $feature.{spec.field};\n"
            f"}}\n"
            f"return '{spec.prefix}' + Text(NextSequenceValue('{sequence}'), '{'0' * spec.digits}');\n")


def unique_rule(spec: Numbered, owner: str) -> str:
    """制約ルールの式（Arcade）。ほかの行と同じ番号（大文字・小文字は区別しない）なら false。"""
    table = f"{owner}.{spec.table}" if owner else spec.table
    return (f"var id = $feature.{spec.field};\n"
            f"if (IsEmpty(id) || Trim(id) == '') {{\n"
            f"    return true;\n"
            f"}}\n"
            f"var oid = $feature.OBJECTID;\n"
            f"var others = Filter(FeatureSetByName($datastore, '{table}', ['OBJECTID'], false),\n"
            f"                    'UPPER({spec.field}) = UPPER(@id) AND OBJECTID <> @oid');\n"
            f"if (Count(others) > 0) {{\n"
            f"    return {{ 'errorMessage': '{spec.title} ' + id + ' はほかの{spec.row}が使用中' }};\n"
            f"}}\n"
            f"return true;\n")


def is_file_gdb(workspace: str) -> bool:
    return workspace.lower().rstrip("\\/").endswith(".gdb")


def owner_of(arcpy, workspace: str) -> str:
    """接続しているユーザー（エンタープライズ ジオデータベースのデータ所有者。ファイル ジオデータベースは ""）。"""
    if is_file_gdb(workspace):
        return ""
    props = arcpy.Describe(workspace).connectionProperties
    return str(getattr(props, "user", "") or "").upper()


def fill_blanks(arcpy, path: str, spec: Numbered, dry_run: bool) -> tuple:
    """空の番号に番号を振る。振った行の数、その後のいちばん大きい番号、番号の誤り。"""
    with arcpy.da.SearchCursor(path, ["OBJECTID", spec.field, *spec.same]) as cursor:
        rows = [(int(r[0]), *r[1:]) for r in cursor]
    plan, largest = plan_numbers(rows, spec)
    if plan and not dry_run:
        with arcpy.da.UpdateCursor(path, ["OBJECTID", spec.field]) as cursor:
            for row in cursor:
                if int(row[0]) in plan:
                    cursor.updateRow([row[0], plan[int(row[0])]])
    return len(plan), largest, number_problems(rows, spec)


def ensure_sequence(arcpy, workspace: str, spec: Numbered, start: int, dry_run: bool) -> bool:
    """シーケンスがなければ作る。作ったとき True。"""
    try:
        existing = {s.name.upper().split(".")[-1] for s in arcpy.da.ListDatabaseSequences(workspace)}
    except (AttributeError, RuntimeError):
        existing = set()
    if spec.sequence in existing:
        return False
    if not dry_run:
        arcpy.management.CreateDatabaseSequence(workspace, spec.sequence, start, 1)
    return True


def _grantees(sql, name: str, *privileges) -> set:
    """データ所有者の表・シーケンス `name` に、その権限のどれかを付けてあるユーザー・ロール。"""
    found = sql.execute("SELECT DISTINCT GRANTEE FROM USER_TAB_PRIVS WHERE OWNER = USER "
                        f"AND TABLE_NAME = '{name}' AND PRIVILEGE IN ({', '.join(repr(p) for p in privileges)})")
    if found is False:
        raise RuntimeError("USER_TAB_PRIVS を読めない")
    # ArcSDESQLExecute: 何行かは行の並び、1 つの値はその値、行がなければ True。
    if isinstance(found, (list, tuple)):
        return {str(row[0]) for row in found}
    return {found} if isinstance(found, str) else set()


def _quoted(name: str) -> str:
    """GRANT の相手の名前（英大文字だけの名前はそのまま、ほかは "…"）。"""
    return name if re.fullmatch(r"[A-Z][A-Z0-9_$#]*", name) else f'"{name}"'


def let_writers_number(arcpy, workspace: str, spec: Numbered, dry_run: bool) -> list:
    """表に書き込めるユーザー・ロールに、シーケンスを使う権限（SELECT）を付ける。付けた相手の名前。

    計算ルールは、書き込むユーザー（サービスの公開に使うユーザー）の接続で次の番号を取る。Oracle では、ほかのユーザーの
    シーケンスの番号を取るのに SELECT の権限が要り、なければ番号の空の行の保存が断られる。書き込める相手は、表の権限
    （`create_tables.py --grant-edit`）から読む。
    """
    by_hand = f"GRANT SELECT ON {spec.sequence} TO 〈公開に使うユーザー〉"
    try:
        sql = arcpy.ArcSDESQLExecute(workspace)
        writers = _grantees(sql, spec.table.upper(), "INSERT", "UPDATE")
        missing_ones = sorted(writers - _grantees(sql, spec.sequence, "SELECT"))
        for name in missing_ones:
            by_hand = f"GRANT SELECT ON {spec.sequence} TO {_quoted(name)}"
            if not dry_run and sql.execute(by_hand) is False:
                raise RuntimeError("GRANT が失敗")
    except Exception as e:  # noqa: BLE001 - 番号とルールはできている。権限は手で付けられる
        print(f"  ! シーケンス {spec.sequence} を使う権限を付けられない: {str(e).strip()}")
        print(f"    公開に使うユーザーがデータ所有者と違うなら、データ所有者で実行する: {by_hand}")
        return []
    return missing_ones


def ensure_rules(arcpy, path: str, spec: Numbered, owner: str, dry_run: bool) -> list:
    """グローバル ID と属性ルール（ないものだけ）。足したものの名前。"""
    done = []
    d = arcpy.Describe(path)
    if not getattr(d, "hasGlobalID", False):
        done.append("グローバル ID")
        if not dry_run:
            arcpy.management.AddGlobalIDs(path)
    have = {r.name for r in getattr(arcpy.Describe(path), "attributeRules", []) or []}
    if spec.calc_rule not in have:
        done.append(spec.calc_rule)
        if not dry_run:
            arcpy.management.AddAttributeRule(
                path, spec.calc_rule, "CALCULATION", calculation_rule(spec, owner), "EDITABLE", "INSERT;UPDATE",
                description=f"空の{spec.title}に {spec.text(123)} の形の番号を振る（MIKAGE）", field=spec.field,
                exclude_from_client_evaluation="EXCLUDE")
    if spec.unique and not spec.same and spec.unique_name not in have:
        done.append(spec.unique_name)
        if not dry_run:
            arcpy.management.AddAttributeRule(
                path, spec.unique_name, "CONSTRAINT", unique_rule(spec, owner), triggering_events="INSERT;UPDATE",
                error_number=1001, error_message=f"{spec.title}がほかの{spec.row}と重なっている",
                description=f"{spec.title}の重なりを止める（MIKAGE）")
    return done


def missing(arcpy, workspace: str, spec: Numbered) -> str:
    """番号を振れない理由（表か列がない）。振れれば空。"""
    path = workspace.rstrip("\\/") + "\\" + spec.table
    if not arcpy.Exists(path):
        return f"表がない: {path}（create_tables.py で作る）"
    if spec.field.upper() not in {f.name.upper() for f in arcpy.ListFields(path)}:
        return f"{spec.table} に {spec.field} の列がない（create_tables.py をもう一度実行すると足される）"
    return ""


def run(arcpy, workspace: str, spec: Numbered, fill_only: bool = False, dry_run: bool = False) -> None:
    """1 つの表: 空の行に振り、シーケンスと属性ルールを作る（何度実行してもよい。2 回目からは足りないものだけ）。"""
    path = workspace.rstrip("\\/") + "\\" + spec.table
    problem = missing(arcpy, workspace, spec)
    if problem:
        raise SystemExit(problem)
    print(f"{spec.table}（{spec.title}）")
    filled, largest, problems = fill_blanks(arcpy, path, spec, dry_run)
    print(f"  空の{spec.title}に付番: {filled} 件（いちばん大きい番号 {spec.text(largest)}）")
    for p in problems:
        print(f"  ! {p}")
    if fill_only:
        return
    if is_file_gdb(workspace):
        print("  ! ファイル ジオデータベースにはシーケンスの属性ルールを作れない（番号を振るだけ）")
        return
    if ensure_sequence(arcpy, workspace, spec, largest + 1, dry_run):
        print(f"  シーケンス {spec.sequence} を作成（{largest + 1} から）")
    for name in let_writers_number(arcpy, workspace, spec, dry_run):
        print(f"  シーケンス {spec.sequence} を使う権限: {name}")
    for name in ensure_rules(arcpy, path, spec, owner_of(arcpy, workspace), dry_run):
        print(f"  追加: {name}")
