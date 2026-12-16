"""
Windows' rule for files in use, on Linux, for tests: a file open in this
process (a GDAL dataset of QGIS or of the plugin) or in one it started
(gdaladdo) cannot be deleted or renamed, nor replaced by a rename, nor a
folder holding one removed (PermissionError, as Python raises WinError 32).
What is open is read from /proc, as it is at each call, so the plugin's own
handles are caught where Windows would refuse them (tsudo 2026-12-16:
「手元のコピーの場合…WinError32…失敗」, never seen on Linux, where an open
file can be deleted or replaced).

    def test_…(held):          # the fixture installs it for the test
        …
        assert held.refused == []
"""
from __future__ import annotations

import os
import traceback

#: Python's own functions, as they were before.
_REAL = {name: getattr(os, name) for name in ("remove", "unlink", "rmdir", "replace", "rename")}
MESSAGE = "プロセスはファイルにアクセスできません。別のプロセスが使用中です。"


def available() -> bool:
    return os.path.isdir("/proc/self/fd")


def _processes() -> list[int]:
    """This process and those it started (and theirs)."""
    me = os.getpid()
    parents: dict[int, int] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", encoding="ascii", errors="replace") as f:
                parents[int(entry)] = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
    out, grown = [me], True
    while grown:
        grown = False
        for pid, parent in parents.items():
            if parent in out and pid not in out:
                out.append(pid)
                grown = True
    return out


def open_now() -> tuple[set, set]:
    """The files open now (real paths), and the working folders of the processes started."""
    files, folders = set(), set()
    for pid in _processes():
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if target.startswith("/"):
                files.add(target.removesuffix(" (deleted)"))
        if pid != os.getpid():
            try:
                folders.add(os.readlink(f"/proc/{pid}/cwd"))
            except OSError:
                pass
    return files, folders


class Held:
    """The refusals met (operation, paths, where), while installed."""

    def __init__(self):
        self.refused: list[tuple[str, tuple, str]] = []

    def _refuse(self, op: str, *paths: str) -> PermissionError:
        self.refused.append((op, paths, "".join(traceback.format_stack(limit=6)[:-2])))
        error = PermissionError(13, MESSAGE, paths[0])
        error.winerror = 32
        return error

    @staticmethod
    def _full(path, dir_fd=None) -> str:
        path = os.fspath(path)
        if dir_fd is not None and not os.path.isabs(path):
            path = os.path.join(os.readlink(f"/proc/self/fd/{dir_fd}"), path)
        return os.path.realpath(path)

    def _deleting(self, name: str):
        real = _REAL[name]

        def delete(path, *args, dir_fd=None, **kw):
            files, _ = open_now()
            if self._full(path, dir_fd) in files:
                raise self._refuse(name, self._full(path, dir_fd))
            return real(path, *args, dir_fd=dir_fd, **kw) if dir_fd is not None else real(path, *args, **kw)
        return delete

    def _rmdir(self, path, *args, dir_fd=None, **kw):
        full = self._full(path, dir_fd)
        files, folders = open_now()
        if full in folders or any(f.startswith(full + os.sep) for f in files):
            raise self._refuse("rmdir", full)
        real = _REAL["rmdir"]
        return real(path, *args, dir_fd=dir_fd, **kw) if dir_fd is not None else real(path, *args, **kw)

    def _moving(self, name: str):
        real = _REAL[name]

        def move(src, dst, *args, **kw):
            s, d = self._full(src), self._full(dst)
            files, _ = open_now()
            if s in files or d in files or any(f.startswith(s + os.sep) for f in files):
                raise self._refuse(name, s, d)
            return real(src, dst, *args, **kw)
        return move

    def install(self, monkeypatch) -> "Held":
        monkeypatch.setattr(os, "remove", self._deleting("remove"))
        monkeypatch.setattr(os, "unlink", self._deleting("unlink"))
        monkeypatch.setattr(os, "rmdir", self._rmdir)
        monkeypatch.setattr(os, "replace", self._moving("replace"))
        monkeypatch.setattr(os, "rename", self._moving("rename"))
        return self

    def report(self) -> str:
        return "\n".join(f"{op} {paths}\n{where}" for op, paths, where in self.refused)
