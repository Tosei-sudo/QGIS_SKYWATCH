"""
日次の計算の Web ツール (ArcGIS Enterprise 11.3; tsudo 2026-12-20 「日次の出力 これ試してみようか」):
the day of a material (core/request/day_material.py) worked out as 「撮像計画ファイル出力」 works it
out, the hand's changes applied in their order, and, when asked, the files and the rows MIKAGE
writes. Stateless: it reads nothing, writes nothing and signs in nowhere; MIKAGE (and the page,
through MIKAGE) writes what it returns.

    compute(material, changes, write) → {"kind": "mikage-daily-result", "view": …, "write": …}

* `view` is what the part 撮像計画ファイル出力 shows (plan_files.view_of), with `stamp` the plan's
  (day_files.plan_stamp: the page's 書き出し is written only when MIKAGE's own run has the same).
* `write` ({"run": ms, "failed": {file name: why}}) asks for the files of the systems written and
  the history, shots, raises and missed rows MIKAGE saves with them; `failed` the files MIKAGE could
  not write (their requests then 見送り, as the dock does).

The tool itself: MikageDaily.pyt and mikage_daily.py (this package packed into it), written by
`toolbox_files` (`python3 -m mikage.core.request.day_tool toolbox <folder>`); publishing it:
docs/arcgis-setup.md 「日次の計算の Web ツールを公開する」.
"""
from __future__ import annotations

import base64
import dataclasses
import hashlib
import io
import json
import os
import sys
import zipfile
from typing import Any, Callable, Optional, Sequence

from ..esri import EsriError
from .day_material import MaterialError, gather_material, material_text, stamp, unpack

#: What a result is, and its version (MIKAGE reads only its own; 2: 最適化, 2027-01-01).
RESULT_KIND = "mikage-daily-result"
RESULT_VERSION = 2


class DailyError(MaterialError):
    """What the tool says when it cannot work the day out (said as is)."""

    #: The hand's change refused (its index in `changes`); None when it is not a change's.
    change: Optional[int] = None


def _plain(value: Any) -> Any:
    from .day_material import _plain as plain

    return plain(value)


# ---- the files and the rows --------------------------------------------------------------------------------


def written_json(w: Any) -> dict:
    """A file of a system (export.Written) as the result holds it (its system by name)."""
    return {"system": w.system.system, "fileName": w.file_name, "text": w.text, "count": w.count, "errors": list(w.errors),
            "warnings": list(w.warnings), "part": w.part, "parts": w.parts, "ids": _plain(list(w.ids)), "links": bool(w.links)}


def written_of(d: dict, systems: Sequence) -> Any:
    """A file of the result (written_json), its system that of the settings."""
    from .export import Written

    by = {s.system: s for s in systems}
    system = by.get(str(d.get("system")))
    if system is None:
        raise DailyError(f"結果のファイルのシステム「{d.get('system')}」が設定ファイルにない")
    ids = tuple(tuple(i) if isinstance(i, list) else i for i in d.get("ids") or [])
    return Written(system, str(d["fileName"]), str(d.get("text") or ""), int(d.get("count") or 0), list(d.get("errors") or []),
                   list(d.get("warnings") or []), int(d.get("part") or 1), int(d.get("parts") or 1), ids, bool(d.get("links")))


def rows_json(rows: Any) -> dict:
    return {"runId": rows.run_id, "history": [_plain(r) for r in rows.rows], "shots": [_plain(s) for s in rows.shots],
            "boosts": [[oid, _plain(v)] for oid, v in rows.boosts], "done": [[oid, _plain(v)] for oid, v in rows.done_rows],
            "gone": [list(p) for p in rows.gone]}


def rows_of_json(d: dict) -> Any:
    """The rows of a result (rows_json) as day_files.rows_of makes them."""
    from .day_files import Rows
    from .store import HistoryRow, ShotRow

    def made(cls, values: dict):
        names = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in values.items() if k in names})

    return Rows([made(HistoryRow, r) for r in d.get("history") or []], [made(ShotRow, s) for s in d.get("shots") or []],
                [(int(oid), dict(v)) for oid, v in d.get("boosts") or []], [(int(oid), dict(v)) for oid, v in d.get("done") or []],
                str(d.get("runId") or ""), [tuple(p) for p in d.get("gone") or []])


def _files_and_rows(plan: Any, got: Any, write: dict) -> dict:
    from .day_files import Writing, frozen, rows_of
    from .export import render
    from .repository import ScheduleRepository
    from .workflow import gone_since

    run = write.get("run")
    if not isinstance(run, (int, float)) or isinstance(run, bool):
        raise DailyError("書き出しの時刻（run, ミリ秒）なし")
    failed = {str(k): str(v) for k, v in (write.get("failed") or {}).items()} if isinstance(write.get("failed"), dict) else {}
    plan = frozen(plan)
    target = plan.target
    systems = [s for s in plan.systems if s.system == target] if target else plan.systems
    files = render(plan.candidates, systems, plan.day, float(run), got.load_schema)
    # As day_files.prepare and write_files: a system whose files do not all fit writes none; a file not written
    # (`failed`, said by MIKAGE) is not in the history's files.
    broken = [w for w in files if w.errors]
    unfit = {w.system.system for w in broken}
    good = [w for w in files if w.system.system not in unfit]
    failures: dict = {}
    for w in broken:
        failures.setdefault(w.system.system, "、".join(w.errors[:2]))
    done = []
    for w in good:
        if w.file_name in failed:
            failures.setdefault(w.system.system, failed[w.file_name])
        else:
            done.append(w)
    rows = rows_of(plan, float(run), Writing([], done, failures, []), ScheduleRepository(got.replay, got.store, None))
    # The requests 採用 to write (those already handed out left out): none, nothing to write (as the part says).
    taken = sum(1 for c in plan.candidates if c.to_write and (target is None or c.system.system == target))
    return {"run": run, "target": target, "taken": taken, "others": sorted([list(p) for p in plan.others_handed()]),
            "gone": gone_since(plan, float(run)), "files": [written_json(w) for w in files], "failures": failures, "rows": rows_json(rows)}


# ---- the calculation ---------------------------------------------------------------------------------------


def compute(material: dict, changes: Sequence = (), write: Optional[dict] = None, *, material_stamp: str = "",
            use: bool = True, now: Optional[float] = None, stopped: Optional[Callable[[], bool]] = None) -> dict:
    """
    A material's day: fitted, the hand's `changes` (plan_files.change's
    bodies) applied in order, its view; with `write`, the files and rows.
    `use` False in MIKAGE (its own settings already in force). `stopped`: to stop 最適化 (the plan as far as it got).
    """
    from ..job_tools import plugin_version
    from .day_files import day_text, fit_day
    from .day_view import ChangeError, apply_change, view_of

    got = gather_material(material, use=use)
    plan = fit_day(got.gathered, got.day, got.systems, got.store.look_ahead_days, material.get("target") or None)
    for i, body in enumerate(changes or []):
        try:
            apply_change(plan, body, stopped)
        except ChangeError as error:
            refused = DailyError(f"手の変更（{i + 1} 番目）: {error}")
            refused.change = i
            raise refused from None
    text = day_text(plan, got.gathered.notes, not plan.systems)
    at = float(material["now"]) if now is None else float(now)
    out: dict[str, Any] = {
        "kind": RESULT_KIND, "version": RESULT_VERSION, "mikage": plugin_version(), "material": material_stamp,
        "view": view_of(plan, got.store.label, text, [], at), "misses": list(got.replay.misses),
    }
    if write is not None:
        out["write"] = _files_and_rows(plan, got, write)
    return out


def _json_arg(text: Optional[str], what: str, default: Any) -> Any:
    text = (text or "").strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError as error:
        raise DailyError(f"{what}が JSON 以外（{error}）") from None


def serve(material_path: str, changes_text: str = "", write_text: str = "", use: bool = True) -> str:
    """
    The web tool's run: the material file uploaded, the hand's changes and 書き出し as JSON text → the result
    as JSON text (`use`: as compute's).
    """
    try:
        with open(material_path, "rb") as f:
            material, material_stamp = unpack(f.read())
    except OSError as error:
        raise DailyError(f"材料の読み込みに失敗: {error}") from None
    except MaterialError as error:
        raise DailyError(str(error)) from None
    changes = _json_arg(changes_text, "手の変更", [])
    if not isinstance(changes, list):
        raise DailyError("手の変更は配列（[{\"op\": \"take\", \"keys\": [...]}, …]）")
    write = _json_arg(write_text, "書き出し", None)
    if write is not None and not isinstance(write, dict):
        raise DailyError("書き出しはオブジェクト（{\"run\": ミリ秒}）")
    try:
        result = compute(material, changes, write, material_stamp=material_stamp, use=use)
    except DailyError:
        raise
    except EsriError as error:
        # A read the material lacks (or one that failed when it was read) that the day cannot go without.
        raise DailyError(f"{error}（{error.detail}）" if error.detail else str(error)) from None
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


# ---- the web tool's files ----------------------------------------------------------------------------------

_PYT = '''# -*- coding: utf-8 -*-
# MIKAGE「日次の計算」の Web ツール（ArcGIS Enterprise 11.3 / ArcGIS Pro 3.3）。MIKAGE が書いた（直さない）。
#
# 撮像計画ファイル出力の「計算」をサーバーで行う。MIKAGE（と統合データ分析のページ）がその日の材料
# （台帳・出力履歴・撮像の範囲・年間上限・衛星・障害情報・雲量予報…を読んだもの。.zip）を送り
# （アップロード → submitJob）、ツールは材料だけで計算して結果（JSON）を返す。サーバーは何も読まず、
# 何も書かず、どこにもサインインしない。ファイルと出力履歴は結果を受け取った MIKAGE が書く。
# 公開のしかたは MIKAGE の docs/arcgis-setup.md「日次の計算の Web ツールを公開する」。
#
# - 計算は横の mikage_daily.py（MIKAGE の core をそのまま中に入れたもの）。公開すると、import した
#   横の mikage_daily.py も一緒にサーバーへ行く。
# - このファイルの文字列には、ファイルやフォルダーの名前・パスを書かない（公開のとき Pro がデータの
#   参照として調べて書き換えるため）。
# - MIKAGE を新しくしたら、このフォルダーを書き出し直して公開し直す（版が違うと MIKAGE が手元で計算する）。
import os
import sys

import arcpy

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import mikage_daily  # noqa: E402


class Toolbox(object):
    def __init__(self):
        self.label = "MIKAGE 日次の計算"
        self.alias = "mikagedaily"
        self.tools = [DailyPlan]


class DailyPlan(object):
    def __init__(self):
        self.label = "DailyPlan"
        self.description = ("MIKAGE の撮像計画ファイル出力の計算（その日の候補を枠に詰める）。入力は MIKAGE が作る材料"
                            "（.zip）と手の変更・書き出し（JSON）、出力は計算の結果（JSON）。")
        self.canRunInBackground = True

    def getParameterInfo(self):
        material = arcpy.Parameter(displayName="材料（.zip）", name="material", datatype="DEFile",
                                   parameterType="Required", direction="Input")
        material.filter.list = ["zip", "json"]
        changes = arcpy.Parameter(displayName="手の変更（JSON）", name="changes", datatype="GPString",
                                  parameterType="Optional", direction="Input")
        write = arcpy.Parameter(displayName="書き出し（JSON）", name="write", datatype="GPString",
                                parameterType="Optional", direction="Input")
        result = arcpy.Parameter(displayName="結果（JSON）", name="result", datatype="GPString",
                                 parameterType="Derived", direction="Output")
        return [material, changes, write, result]

    def isLicensed(self):
        return True

    def execute(self, parameters, messages):
        arcpy.AddMessage(f"計算の版 {mikage_daily.VERSION}")
        try:
            text = mikage_daily.serve(parameters[0].valueAsText, parameters[1].valueAsText or "", parameters[2].valueAsText or "")
        except mikage_daily.Refused as error:
            arcpy.AddError(f"エラー: {error}")
            raise arcpy.ExecuteError(str(error))
        arcpy.AddMessage(f"結果 {len(text):,} 文字")
        parameters[3].value = text
'''

_MODULE = '''# -*- coding: utf-8 -*-
# MIKAGE「日次の計算」: MIKAGE の core を中に入れたもの（MIKAGE が書いた。直さない）。
# 最初の実行で一時フォルダーに広げ、そこから MIKAGE の計算（mikage.core.request.day_tool）を動かす。
import base64
import importlib
import io
import os
import shutil
import sys
import tempfile
import zipfile

VERSION = %(version)r
DIGEST = %(digest)r


class Refused(Exception):
    """計算できない（材料・手の変更の問題）。"""


def _root():
    root = os.path.join(tempfile.gettempdir(), "mikage_daily_" + DIGEST[:16])
    if not os.path.isdir(root):
        work = root + "-" + str(os.getpid())
        with zipfile.ZipFile(io.BytesIO(base64.b85decode("".join(PACKED.split())))) as z:
            z.extractall(work)
        try:
            os.replace(work, root)
        except OSError:
            shutil.rmtree(work, ignore_errors=True)
    if root not in sys.path:
        sys.path.insert(0, root)
    return root


def serve(material, changes="", write=""):
    _root()
    tool = importlib.import_module("mikage.core.request.day_tool")
    try:
        return tool.serve(material, changes, write)
    except tool.DailyError as error:
        raise Refused(str(error)) from None


PACKED = """
%(packed)s
"""
'''


def _package_root() -> str:
    """The folder holding the `mikage` package."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def packed_core() -> bytes:
    """The .zip of what the tool runs: mikage/__init__.py, metadata.txt, core and ext (Python files only)."""
    root = _package_root()
    out = io.BytesIO()
    names = ["mikage/__init__.py", "mikage/metadata.txt"]
    for top in ("mikage/core", "mikage/ext"):
        for folder, dirs, files in os.walk(os.path.join(root, top)):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for name in sorted(files):
                if name.endswith(".py") or name.endswith(".json") or name == "LICENSE":
                    names.append(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/"))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            path = os.path.join(root, *name.split("/"))
            if os.path.isfile(path):
                # A fixed time: the same MIKAGE packs the same bytes (DIGEST).
                info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                with open(path, "rb") as f:
                    z.writestr(info, f.read())
    return out.getvalue()


def toolbox_files() -> dict[str, str]:
    """The web tool's folder: MikageDaily.pyt and mikage_daily.py (name → text)."""
    from ..job_tools import plugin_version

    data = packed_core()
    text = base64.b85encode(data).decode("ascii")
    lines = "\n".join(text[i:i + 100] for i in range(0, len(text), 100))
    module = _MODULE % {"version": plugin_version(), "digest": hashlib.sha256(data).hexdigest(), "packed": lines}
    return {"MikageDaily.pyt": _PYT, "mikage_daily.py": module}


def write_toolbox(folder: str, sample: Optional[bytes] = None) -> list[str]:
    """Writes the web tool's folder (and `sample`, a material to run it once in ArcGIS Pro, as sample_material.zip)."""
    os.makedirs(folder, exist_ok=True)
    paths = []
    for name, text in toolbox_files().items():
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        paths.append(path)
    if sample is not None:
        path = os.path.join(folder, "sample_material.zip")
        with open(path, "wb") as f:
            f.write(sample)
        paths.append(path)
    return paths


def sample_material() -> bytes:
    """A material of the 練習モード's sample data (core/training): to run the tool once in ArcGIS Pro before publishing it."""
    from .day_material import pack
    from .day_sample import sample_read

    return pack(sample_read().material)


def main(argv: Optional[list[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="python3 -m mikage.core.request.day_tool", description="MIKAGE 日次の計算の Web ツール")
    sub = parser.add_subparsers(dest="command", required=True)
    t = sub.add_parser("toolbox", help="Web ツールのフォルダー（MikageDaily.pyt・mikage_daily.py・sample_material.zip）を書き出す")
    t.add_argument("folder")
    t.add_argument("--no-sample", action="store_true", help="テスト用の材料は書き込まない")
    c = sub.add_parser("compute", help="材料を手元で計算する（Web ツールと同じ）")
    c.add_argument("material")
    c.add_argument("--changes", default="", help="手の変更（JSON の配列）")
    c.add_argument("--write", default="", help="書き出し（JSON: {\"run\": ミリ秒}）")
    s = sub.add_parser("sample", help="練習モードのサンプルデータの材料（.zip）を書き出す")
    s.add_argument("out")
    a = parser.parse_args(argv)
    try:
        if a.command == "toolbox":
            for p in write_toolbox(a.folder, None if a.no_sample else sample_material()):
                print(p)
        elif a.command == "compute":
            sys.stdout.write(serve(a.material, a.changes, a.write) + "\n")
        else:
            with open(a.out, "wb") as f:
                f.write(sample_material())
            print(a.out)
    except MaterialError as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 2
    return 0


__all__ = ["DailyError", "RESULT_KIND", "RESULT_VERSION", "compute", "material_text", "packed_core", "rows_json", "rows_of_json",
           "sample_material", "serve", "stamp", "toolbox_files", "write_toolbox", "written_json", "written_of"]


if __name__ == "__main__":
    raise SystemExit(main())
