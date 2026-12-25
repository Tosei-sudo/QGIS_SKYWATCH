"""名前でほかの表の行を指している行に、その行の ID を入れる仕組み（ArcGIS Pro の ArcPy）。`assign_ids.py` が使う。

2026-12-25 tsudo「名前ではなく ID で」「ミカゲで管理するデータは全て識別符号があるべき」。撮像依頼の `REQUEST_GROUP`（チームの
名前）の横の `TEAM_ID` に、チームの表 `TBL_REQUEST_GROUP` の同じ名前の行の `TEAM_ID` を入れる。その後は MIKAGE が書く
たびに入れる（mikage/core/name_links.py）。

- 空の ID だけを埋める。名前の列・更新日時・更新者は変えない
- 名前は大文字・小文字と前後の空白を区別しない（MIKAGE と同じ）
- 一致する行のない名前と、同じ名前の行が 2 つ以上ある名前は、推測で埋めずに一覧に出す
- 名前の並び（チームの `JOIN_RULES`「規則 1, 規則 2」）は、全部の名前が見つかった行に、同じ順の ID の並びを入れる
- ID の指す行の名前と書いてある名前が違う行（ArcGIS Pro で片方だけ直した行）も一覧に出す。ArcGIS Pro だけで直す表
  （通報の条件）では、名前のほうに ID を合わせる
"""
from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple

from numbering import Numbered, missing, plan_numbers


class Named(NamedTuple):
    """指される表: 番号（numbering.Numbered）と、名前の属性。"""
    numbered: Numbered
    names: tuple


class Pointing(NamedTuple):
    """指す側: 表・ID の属性・その横の名前の属性（指される表の名前と同じ順）。"""
    table: str
    field: str
    names: tuple
    to: Named
    #: 書いた時点の名前を残す記録（ID の指す行の今の名前と違っていてよい）。
    log: bool = False
    #: 名前と ID が「, 」で区切った並び。
    many: bool = False
    #: ArcGIS Pro だけで直す表: 今ある名前が書いてあれば、ID をそれに合わせる。
    typed: bool = False


#: 名前の代わりの「どれでも」（通報の条件のジオフェンス）。
ANY = "*"


def key_of(values) -> tuple:
    return tuple(str(v if v is not None else "").strip().casefold() for v in values)


def names_in(value) -> list:
    """「規則 1, 規則 2」の名前（MIKAGE の name_links.names_in と同じ区切り）。"""
    out: dict = {}
    for name in re.split(r"[,、，\n]+", str(value or "")):
        if name.strip():
            out.setdefault(name.strip().casefold(), name.strip())
    return list(out.values())


def ids_by_name(rows, spec: Named) -> tuple:
    """指される表の行 (OBJECTID, 番号, 名前…) から、名前 → 番号（まだ振っていない行は、これから振る番号）と、2 つ以上ある名前。"""
    planned, _largest = plan_numbers([(r[0], r[1]) for r in rows], spec.numbered)
    found: dict = {}
    for r in sorted(rows, key=lambda r: r[0]):
        key = key_of(r[2:])
        if any(key):
            found.setdefault(key, []).append((r[1] or "").strip() or planned[r[0]])
    twice = {k for k, ids in found.items() if len(set(ids)) > 1}
    return {k: ids[0] for k, ids in found.items() if k not in twice}, twice


def plan_links(rows, ids: dict, twice: set, old_names: dict, link: Pointing) -> tuple:
    """
    指す側の行 (OBJECTID, ID, 名前…) から、入れる {OBJECTID: ID}、一致する行のない名前、決められない名前、
    ID の指す行と違う名前（それぞれ件数）。
    """
    out: dict = {}
    unknown, unclear, different = Counter(), Counter(), Counter()
    names_of = {i.upper(): k for k, i in ids.items()}
    for r in rows:
        said = "・".join(str(v).strip() for v in r[2:] if v)
        given = [(n,) for n in names_in(r[2])] if link.many else [tuple(r[2:])]
        keys = [k for k in (key_of(n) for n in given) if any(k) and k != (ANY,)]
        has = (r[1] or "").strip()
        if not keys:
            continue
        if has:
            now = [names_of.get(i.strip().upper()) for i in has.split(",")]
            if now == keys or link.log or None in now:
                continue
            if link.typed and keys[0] in ids:
                out[r[0]] = ids[keys[0]]
            else:
                different[f"{said}（{has}）"] += 1
            continue
        keys = [old_names.get(k, k) for k in keys]
        if all(k in ids for k in keys):
            out[r[0]] = ", ".join(ids[k] for k in keys)
            continue
        for name, k in zip(given, keys):
            if k not in ids:
                (unclear if k in twice else unknown)["・".join(str(v).strip() for v in name if v)] += 1
    return out, unknown, unclear, different


def _listed(names: Counter) -> str:
    shown = "、".join(f"「{n}」{k} 件" for n, k in names.most_common(20))
    return shown + (f" ほか {len(names) - 20} 個" if len(names) > 20 else "")


def run(arcpy, workspace: str, links, old_names: dict, dry_run: bool = False) -> None:
    """名前の横の空の ID を埋める（何度実行してもよい）。`old_names`: 指される表 → {改名前の名前: 今の名前}（どちらも key_of の形）。"""
    base = workspace.rstrip("\\/") + "\\"
    read: dict = {}
    for link in links:
        spec = link.to.numbered
        if missing(arcpy, workspace, spec):
            print(f"{link.table}: {spec.table} に番号がないので、{link.field} に入れるものがない")
            continue
        if link.to not in read:
            with arcpy.da.SearchCursor(base + spec.table, ["OBJECTID", spec.field, *link.to.names]) as cursor:
                read[link.to] = ids_by_name([(int(r[0]), *r[1:]) for r in cursor], link.to)
        path = base + link.table
        if not arcpy.Exists(path) or link.field.upper() not in {f.name.upper() for f in arcpy.ListFields(path)}:
            print(f"{link.table}: 表か {link.field} の列がない（create_tables.py をもう一度実行すると足される）")
            continue
        # A log (many rows) is read where the ID is empty only: a name of its own time is no mistake there.
        where = f"{link.field} IS NULL" if link.log else None
        with arcpy.da.SearchCursor(path, ["OBJECTID", link.field, *link.names], where) as cursor:
            rows = [(int(r[0]), *r[1:]) for r in cursor]
        plan, unknown, unclear, different = plan_links(rows, *read[link.to], old_names.get(spec.table, {}), link)
        if plan and not dry_run:
            with arcpy.da.UpdateCursor(path, ["OBJECTID", link.field], where) as cursor:
                for row in cursor:
                    if int(row[0]) in plan:
                        cursor.updateRow([row[0], plan[int(row[0])]])
        print(f"{link.table} の {'・'.join(link.names)} → {link.field}: {len(plan)} 件")
        if unknown:
            hint = f"（改名前の名前なら --old-name {spec.row} 前の名前=今の名前）" if len(link.names) == 1 else ""
            print(f"  ! {spec.row}の表にない名前: {_listed(unknown)}{hint}")
        if unclear:
            print(f"  ! 同じ名前の{spec.row}が 2 つ以上: {_listed(unclear)}（{spec.table} をまとめてからもう一度）")
        if different:
            print(f"  ! 名前と ID が違う行（ID で判定）: {_listed(different)}（名前のほうが正しければ {link.field} を空にしてもう一度）")
