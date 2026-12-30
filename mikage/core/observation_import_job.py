"""
観測記録の取り込み（外部判読）(tsudo 2026-12-03: 「ミカゲの画面はいらない」「規定形式で流し込めるAPIを」): the records of
another reading system, in the file of resources/schemas/observation-import.schema.json, written to an observation store
(`observationStores`) without QGIS. Two doors to the same work:

- the command import_observations.py (plain Python with NumPy: QGIS's own; QGIS itself is not started), one file
  (--file) or a folder taken every few minutes from the Windows Task Scheduler (--inbox: each file done is moved to
  done/, one that cannot be read to error/, its result beside it as 〈name〉.result.json);

      "C:\\Program Files\\QGIS 3.34.12\\bin\\python-qgis-ltr.bat" "<plugin folder>\\import_observations.py" ^
          --config "\\\\server\\gis\\config.json" --inbox "\\\\server\\gis\\inbox"

- the function `import_observations(data, config, save=True)` for a conversion written in Python.

What a record becomes: core/obs/external_import.py; the store, its classification and one file's import:
core/obs/import_target.py. The sign-in, the lock, the log, the audit log and the options shared with 定期照合:
core/job_tools.py. Outside the feature (観測記録's door does not name it): it reads the settings (core/config.py),
which know every feature.

Exit code: 0 every record in (or there already, or left as a person changed or deleted it; nothing to do), 1 some
records were errors (the file is done: sent again, they are errors again), 2 a file could not be read, the store could
not be read or written (the file stays in the folder and is sent again at the next run), or the settings or the options
are wrong.
"""
from __future__ import annotations

import argparse
import logging
import os
import ssl
import sys
import time
from typing import Any, Optional

from . import audit
from .config import PluginConfig
from .esri import EsriClient
from .job_settings import read_settings, use_settings
from .job_tools import (
    PASSWORD_VARIABLE, RunAudit, UsageError, add_common_options, credentials, default_folder, read_windows_credential,
    run_main, signed_client, url_transport,
)
from .obs.api import external_import as ei
from .obs.api import import_file, read_data, result_path, store_config, ImportTarget, write_result

TOOL = "import_observations"
USER_AGENT = "MIKAGE-import-observations"
LOG_PREFIX = "import-"
LOCK_NAME = "import.lock"
#: Where the files of --inbox go once done, and those that cannot be read.
DONE_FOLDER = "done"
ERROR_FOLDER = "error"
#: Seconds a file of the inbox is left after it was last written (still being written): taken at the next run.
SETTLE_SECONDS = 5

log = logging.getLogger(f"mikage.{TOOL}")


# ---------------------------------------------------------------- the function

def import_observations(data: Any, config: Any = "", save: bool = True, *, store: str = "", client: Optional[EsriClient] = None,
                        user: str = "", password: str = "", credential: str = "", editor: str = "", ca_file: str = "",
                        name: str = "") -> ei.ImportResult:
    """
    Imports one file of the shape of observation-import.schema.json into an observation store and tells what each record
    became (ImportResult: `counts()`, `outcomes`, `text()`, `as_json()`, `ok`). `save` False only plans (試行).

    - `data`: the file's value (a dict), its JSON text, or a path to it.
    - `config`: the settings (a path or an http(s) URL of the settings file; "" the one in the plugin's folder; or a
      PluginConfig); `store`: the label of its `observationStores` entry (else the first).
    - The sign-in: the settings' `signIn` (統合 Windows 認証), else a token for `user` and `password` (or
      MIKAGE_PASSWORD), or for the Windows credential `credential`; `editor`: the 更新者 written (editTracking).
    - `client`: an EsriClient to use instead (the sign-in is then its own).

    Raises UsageError when the settings or the store cannot be used; the store's server not answering is told on the
    result (`problems`, `stopped`: send the same data again later).
    """
    context = ssl.create_default_context(cafile=ca_file) if ca_file else None
    if isinstance(config, PluginConfig):
        settings = config
        use_settings(settings, editor)
    else:
        settings = read_settings(argparse.Namespace(config=config or "", editor=editor), context, log, USER_AGENT)
        if settings is None:
            raise UsageError(f"設定ファイルは読み込み不可（{config}）")
    entry = store_config(settings, store)
    if client is None:
        if user and password:
            signed: Optional[tuple[str, str]] = (user, password)
        elif credential:
            signed = read_windows_credential(credential)
        else:
            signed = credentials(argparse.Namespace(user=user, credential=""))
        client = signed_client(settings, signed, context, url_transport(context), log)
    target = ImportTarget(settings, entry, client)
    # The audit log (auditLog) of the edits, unless a log is kept already (the plugin's, in QGIS's console).
    record = RunAudit(settings.audit_log, default_folder(TOOL), TOOL) if audit.current() is None and save else None
    try:
        return import_file(read_data(data, name), target, save)
    finally:
        if record is not None:
            record.finish()


# ---------------------------------------------------------------- the command

def _said(result: ei.ImportResult) -> str:
    """The log's line of a file."""
    where = f"{result.file or '（データ）'}: {result.system or '?'} → {result.store}"
    lines = [f"{where}: {result.text()}"]
    lines += [f"注意: {n}" for n in result.notes]
    kept = [o for o in result.outcomes if o.action in (ei.CHANGED, ei.DELETED)]
    if kept:
        lines.append(f"注意: MIKAGE で直された・削除された記録は上書きしない（{'、'.join(o.id for o in kept[:5])}"
                     f"{' ほか' if len(kept) > 5 else ''}）")
    return "\n".join(lines)


def _code(result: ei.ImportResult) -> int:
    if result.problems or result.stopped:
        return 2
    return 1 if result.errors else 0


def _move(path: str, folder: str) -> str:
    """A file moved to a folder beside it (done, error), a number added when the name is there; where it went."""
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(path))
    to = os.path.join(folder, stem + ext)
    n = 1
    while os.path.exists(to) or os.path.exists(result_path(to)):
        n += 1
        to = os.path.join(folder, f"{stem}-{n}{ext}")
    # A rename (the folder is beside it): a file another program still holds is refused on Windows, and left where
    # it is (shutil.move copied it first, then could not delete it: a copy more in done/ every run).
    os.rename(path, to)
    return to


def inbox_files(folder: str, now: Optional[float] = None) -> tuple[list[str], int]:
    """The files of an inbox to import (*.json but results, by name), and how many are left as still being written."""
    now = time.time() if now is None else now
    out, young = [], 0
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not name.lower().endswith(".json") or name.lower().endswith(ei.RESULT_SUFFIX) or not os.path.isfile(path):
            continue
        try:
            if now - os.path.getmtime(path) < SETTLE_SECONDS:
                young += 1
                continue
        except OSError:
            continue
        out.append(path)
    return out, young


def run(args: argparse.Namespace, folder: str) -> int:
    started = time.monotonic()
    deadline = started + args.time_limit * 60
    if bool(args.file) == bool(args.inbox):
        raise UsageError("--file か --inbox のどちらか 1 つを指定")
    if args.inbox and not os.path.isdir(args.inbox):
        raise UsageError(f"受け口のフォルダなし（{args.inbox}）")
    if args.file and not os.path.isfile(args.file):
        raise UsageError(f"ファイルなし（{args.file}）")
    context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
    config = read_settings(args, context, log, USER_AGENT)
    if config is None:
        return 2
    entry = store_config(config, args.store)
    client = signed_client(config, credentials(args), context, url_transport(context), log)
    target = ImportTarget(config, entry, client)
    save = not args.dry_run
    record = RunAudit(config.audit_log, folder, TOOL)
    code = 0
    try:
        if args.file:
            result = import_file(ei.read_file(args.file), target, save)
            log.info(_said(result))
            try:
                write_result(result_path(args.file), result)
            except OSError as error:
                log.info(f"注意: 結果のファイルは書き込み不可（{error.strerror or error}）")
            code = _code(result)
        else:
            files, young = inbox_files(args.inbox)
            if young:
                log.info(f"書き込み中のファイル {young} 件は次の回に取り込む")
            elif not files:
                log.info("受け口に取り込むファイルなし")
            for path in files:
                if time.monotonic() > deadline:
                    log.info(f"時間切れ（--time-limit {args.time_limit:g} 分）: 残り {len(files) - files.index(path)} ファイルは次の回")
                    break
                result = import_file(ei.read_file(path), target, save)
                log.info(_said(result))
                code = max(code, _code(result))
                if not save:
                    _write_beside(path, result)
                    continue
                if result.stopped:
                    # The server could not be reached: the file stays for the next run (what went in is 変更なし then).
                    log.info(f"失敗: {os.path.basename(path)} は受け口に残し、次の回にもう一度")
                    _write_beside(path, result)
                    break
                try:
                    to = _move(path, os.path.join(args.inbox, ERROR_FOLDER if result.problems else DONE_FOLDER))
                except OSError as error:
                    # In use by another program (Windows): taken again at the next run (unchanged then) and moved.
                    log.info(f"注意: {os.path.basename(path)} は移せない（{error.strerror or error}）。受け口に残し、次の回にもう一度")
                    _write_beside(path, result)
                    continue
                _write_beside(to, result)
    finally:
        record.finish()
    log.info(f"終了（{time.monotonic() - started:.1f} 秒）" if code == 0 else f"一部失敗で終了（{time.monotonic() - started:.1f} 秒）")
    return code


def _write_beside(path: str, result: ei.ImportResult) -> None:
    try:
        write_result(result_path(path), result)
    except OSError as error:
        log.info(f"注意: 結果のファイルは書き込み不可（{error.strerror or error}）")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="import_observations.py",
        description="ほかの判読システムの観測記録（規定形式の JSON: observation-import.schema.json）を MIKAGE の観測記録に取り込む"
                    "（QGIS なし）。Windows のタスクスケジューラなどから --inbox で定期的に実行する。")
    p.add_argument("--file", default="", metavar="JSON", help="取り込むファイル 1 つ。結果は横に 〈名前〉.result.json")
    p.add_argument("--inbox", default="", metavar="フォルダ",
                   help=f"受け口のフォルダ。中の *.json を名前の順に取り込み、済んだものは {DONE_FOLDER}、読み込み不可のものは {ERROR_FOLDER} へ移す"
                        "（結果はその横に 〈名前〉.result.json）。サーバーに届かなかったファイルは残して次の回")
    p.add_argument("--store", default="", metavar="ラベル", help="保存先（observationStores の label）。省略時は最初の保存先")
    p.add_argument("--dry-run", action="store_true", help="書かずに判定だけ（試行）。--inbox のファイルは移さない")
    add_common_options(p, TOOL, 15, "1 回の実行の上限（分、既定 15）。過ぎたら残りのファイルは次の回")
    p.epilog = f"--user のパスワードは環境変数 {PASSWORD_VARIABLE}。結果ファイルの形は {ei.RESULT_FORMAT}（docs/observation-import/README.md）"
    return p


def main(argv: Optional[list[str]] = None) -> int:
    args = parser().parse_args(argv)
    return run_main(args, TOOL, LOG_PREFIX, LOCK_NAME, "前の回の取り込みがまだ動いているため、今回は実行しない", run,
                    counted=bool(args.inbox) and not args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
