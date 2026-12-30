"""
最後の実行 (稼働状況, tsudo 2026-12-30): each scheduled tool (定期照合・チケットの定期処理・観測記録の取り込み・稼働の確認) leaves a
small file of its last run, so that the one that watches them (core/uptime) sees a tool that has stopped, or fails again
and again: nobody else reads a log on another PC, and the audit log has no line for a run that found nothing to do.

- In the tool's own folder: `last_run.json`, always.
- In the shared folder of the settings file (`uptime.folder`): `runs/<tool>-<pc>.json`, when there is one. It is known
  once a run has read its settings (`share`, called by core/job_settings.use_settings); a run that could not read them
  uses the folder of the run before.

Written when a run starts (`running`) and when it ends. What cannot be written is said in the log and stops nothing.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import re
import time
from typing import Any, Callable, Optional

from . import audit

#: The folder of the shared folder the runs' files are in, and the file in a tool's own folder.
FOLDER = "runs"
OWN = "last_run.json"
FORMAT = 1
#: The starts kept (how often the tool is registered to run is read from them).
STARTS = 24
#: The most of a log line that is kept.
MOST_TEXT = 300

_shared: Optional[str] = None


def share(folder: Optional[str]) -> None:
    """The shared folder of the settings just read ("": the settings name none; None: not read yet)."""
    global _shared
    _shared = folder


def pc_name() -> str:
    return platform.node() or "?"


def write_whole(path: str, write: Callable[[str], Any]) -> None:
    """A file put in place whole (a reader never sees half of one): `write` makes it at the path it is given."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    part = f"{path}.{os.getpid()}.part"
    try:
        write(part)
        for left in range(4, -1, -1):
            try:
                os.replace(part, path)
                break
            except PermissionError:  # (Windows: someone is reading it just now)
                if not left:
                    raise
                time.sleep(0.2)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass


def write_json(path: str, value: Any) -> None:
    def write(part: str) -> None:
        with open(part, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, separators=(",", ":"))

    write_whole(path, write)


def read_json(path: str) -> Optional[dict]:
    """A file written by `write_json`; None when there is none or it cannot be read as one."""
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def file_name(tool: str, pc: str, folder: str = "") -> str:
    """`<tool>-<pc>.json`; a tool registered twice on a PC has a folder of its own for each (`folder`: --folder)."""
    name = re.sub(r"[^0-9A-Za-z_.-]+", "_", f"{tool}-{pc}")
    mark = hashlib.sha256(os.path.normcase(folder).encode("utf-8")).hexdigest()[:6] if folder else ""
    return f"{name}-{mark}.json" if mark else f"{name}.json"


class _Heard(logging.Handler):
    """The last line of a run's log, and the last that says what failed."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.last = self.failed = ""

    def emit(self, record: logging.LogRecord) -> None:
        text = audit.mask(" ".join(record.getMessage().split()))[:MOST_TEXT]
        self.last = text
        if text.startswith("失敗"):
            self.failed = text


class RunRecord:
    """The file of one run: `start` once it is alone, `finish` with its exit code."""

    def __init__(self, tool: str, folder: str, own_folder: bool, log: logging.Logger, limit: float = 0, log_file: str = "",
                 clock: Callable[[], float] = time.time):
        self.tool, self.folder, self.log, self.clock = tool, folder, log, clock
        self.heard = _Heard()
        log.addHandler(self.heard)
        before = read_json(os.path.join(folder, OWN)) or {}
        self.name = file_name(tool, pc_name(), folder if own_folder else "")
        self.shared = str(before.get("shared") or "")
        self.failures = int(before.get("failures") or 0)
        starts = [t for t in before.get("starts") or [] if isinstance(t, (int, float))]
        self.value: dict[str, Any] = {
            "format": FORMAT, "tool": tool, "pc": pc_name(), "limitMinutes": limit, "log": log_file,
            "startedAt": self._now(), "endedAt": before.get("endedAt"), "code": before.get("code"), "failures": self.failures,
            "last": before.get("last") or "", "failed": before.get("failed") or "", "starts": starts[-(STARTS - 1):],
        }
        self.value["starts"].append(self.value["startedAt"])
        share(None)

    def _now(self) -> int:
        return int(self.clock() * 1000)

    def start(self) -> None:
        self._write({**self.value, "running": True}, quiet=True)

    def finish(self, code: int) -> None:
        self.log.removeHandler(self.heard)
        # (A settings file that does not read names none either: the folder of the run before, to be seen failing there.)
        if _shared or (_shared is not None and code != 2):
            self.shared = _shared
        self._write({**self.value, "running": False, "endedAt": self._now(), "code": code, "failures": self.failures + 1 if code else 0,
                     "last": self.heard.last, "failed": self.heard.failed if code else ""}, quiet=False)

    def _write(self, value: dict[str, Any], quiet: bool) -> None:
        paths = [(os.path.join(self.folder, OWN), {**value, "shared": self.shared})]
        if self.shared:
            paths.append((os.path.join(self.shared, FOLDER, self.name), value))
        for path, content in paths:
            try:
                if path != paths[0][0] and not os.path.isdir(self.shared):
                    raise OSError("共有フォルダなし")  # (never made here: a path written wrong, a server away)
                write_json(path, content)
            except OSError as error:
                if not quiet:
                    self.log.info(f"注意: 最後の実行の記録は書き込み不可（{path}: {error.strerror or error}）")


__all__ = ["FOLDER", "OWN", "RunRecord", "file_name", "pc_name", "read_json", "share", "write_json", "write_whole"]
