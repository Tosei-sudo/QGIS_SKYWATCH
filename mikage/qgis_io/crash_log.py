"""
落ちた・止まったままのときの記録 (2026-12-21, tsudo: 「止まったログが出ないんだよね〜」「応答なしになってそのまま落ちる感じ」).

QGIS's log (and MIKAGE's tab in it) is kept in QGIS's memory only: when QGIS dies it is gone; and 「画面が … 秒止まった」
(stall_watch.py) is written when the main thread comes round again, never while it does not. So, to a file:

* A crash (an access violation, an abort): every Python thread's place, written by Python's faulthandler as QGIS goes.
* A stop of the main thread that lasts (STUCK_S), while it lasts: every Python thread's place (stall_watch.py), and a
  line in the log.
* The main thread not back for HELD_S: every Python thread's place again, written by Python's own watch thread (C, it
  needs no GIL: also when the main thread is stuck holding it and no Python runs). The file shows it as
  「Timeout (0:00:30)!」. The stall watch's beat puts it off (keep_alive), so it is armed only while the watch runs.
* Python's errors in a thread other than the main one (QGIS's drawing threads, the tasks, the requests), the first
  time each: the file and the log (「Python error」, as QGIS writes them), and nothing more. QGIS's own hook opens its
  error window there: a window made off the main thread, which hangs or crashes QGIS (Qt's windows live on the main
  thread only). On the main thread QGIS's hook does as always. Python's own threads (threading.excepthook: written to
  a console nobody sees in QGIS) are written the same way, and still to that console.

* QGIS closing (2026-12-22: 「終了させようとすると、応答なしになって」): the plugin unloads before QGIS waits for its
  drawing threads to end, so the file stays open and the watch armed once more (stop(quitting=True)): QGIS not gone
  after HELD_S, every Python thread's place. A line 「MIKAGE 終了」 says that it got as far as unloading.

The file: <profile>/<plugin>/logs/crash.log (qsettings.profile_folder); at start, one over LIMIT bytes becomes
crash.old.log. On Windows, an access violation that a library catches itself is written too (「Windows fatal exception」
with QGIS going on): the one that ended QGIS is the last before the next 「MIKAGE 開始」.
"""
from __future__ import annotations

import faulthandler
import os
import sys
import threading
import time
import traceback
from typing import Optional

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtCore import QCoreApplication

from . import qsettings

NAME = "crash.log"
OLD_NAME = "crash.old.log"
#: The most the file is (bytes) when MIKAGE starts; more becomes OLD_NAME.
LIMIT = 4 * 1024 * 1024
#: The same error in threads is written again after this long (s) at the earliest (a broken drawing errs every part).
AGAIN_S = 600.0
LOG_TAG = "MIKAGE"
#: The main thread not back for this long (s): every thread's place, by Python's own watch thread (keep_alive).
HELD_S = 30.0
#: Off in the plugin's tests (tests/conftest.py; tests/test_qgis_crash_log.py turns it on).
ENABLED = True

_lock = threading.Lock()
_file = None
_path = ""
_faults_ours = False
_hook_before = None
_thread_hook_before = None
#: When keep_alive last put the watch off (time.monotonic(); 0 = not armed).
_armed_at = 0.0
#: (type, message) → when last written (thread errors).
_written: dict = {}


def path() -> str:
    """Where the file is ("" while not started)."""
    return _path


def start(folder: Optional[str] = None) -> str:
    """
    Opens the file (in `folder`, the profile's by default), writes crashes to it and takes the threads' errors;
    the file's path ("" when it cannot be opened: nothing else changes).
    """
    global _file, _path, _faults_ours, _hook_before, _thread_hook_before
    if _file is not None or not ENABLED:
        return _path
    try:
        folder = folder or qsettings.profile_folder("logs")
        os.makedirs(folder, exist_ok=True)
        name = os.path.join(folder, NAME)
        if os.path.isfile(name) and os.path.getsize(name) > LIMIT:
            os.replace(name, os.path.join(folder, OLD_NAME))
        _file = open(name, "a", encoding="utf-8", errors="replace")
        _path = name
    except OSError:
        _file, _path = None, ""
        return ""
    _write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} MIKAGE 開始（Python {sys.version.split()[0]}、PID {os.getpid()}）\n")
    if not faulthandler.is_enabled():
        try:
            faulthandler.enable(file=_file, all_threads=True)
            _faults_ours = True
        except (OSError, ValueError, RuntimeError):
            _faults_ours = False
    _hook_before = sys.excepthook
    sys.excepthook = _hook
    _thread_hook_before = threading.excepthook
    threading.excepthook = _thread_hook
    return _path


def keep_alive() -> None:
    """
    (The main thread, as often as it likes: once a second does the work.) Puts off the watch of a main thread that
    never comes back (HELD_S); arms it the first time.
    """
    global _armed_at
    if _file is None:
        return
    now = time.monotonic()
    if _armed_at and now - _armed_at < 1.0:
        return
    _armed_at = now
    try:
        faulthandler.dump_traceback_later(HELD_S, repeat=False, file=_file, exit=False)
    except (OSError, ValueError, RuntimeError):
        _armed_at = 0.0


def put_away() -> None:
    """The watch of a main thread that never comes back off (the stall watch stops: nothing would put it off)."""
    global _armed_at
    if _armed_at:
        _armed_at = 0.0
        faulthandler.cancel_dump_traceback_later()


def stop(quitting: bool = False) -> None:
    """
    The plugin unloads: QGIS's hook back, crashes and stops no longer written, the file closed. `quitting`: QGIS is
    closing, and the file stays open for a crash, or QGIS still there after HELD_S, on its way out.
    """
    global _file, _path, _faults_ours, _hook_before, _thread_hook_before
    put_away()
    if sys.excepthook is _hook and _hook_before is not None:
        sys.excepthook = _hook_before
    _hook_before = None
    if threading.excepthook is _thread_hook and _thread_hook_before is not None:
        threading.excepthook = _thread_hook_before
    _thread_hook_before = None
    if quitting and _file is not None:
        _write(f"----- {time.strftime('%Y-%m-%d %H:%M:%S')} MIKAGE 終了（{HELD_S:.0f} 秒以内に QGIS が終了しない場合は、下に各スレッドの場所を記録）\n")
        keep_alive()
        return
    if _faults_ours:
        try:
            faulthandler.disable()
        except RuntimeError:
            pass
        _faults_ours = False
    with _lock:
        f, _file, _path = _file, None, ""
        if f is not None:
            try:
                f.close()
            except OSError:
                pass


def _write(text: str) -> None:
    with _lock:
        if _file is None:
            return
        try:
            _file.write(text)
            _file.flush()
        except (OSError, ValueError):
            pass


def dump_threads(title: str) -> None:
    """`title`, then every Python thread's place, into the file (from any thread; the main thread may be stuck)."""
    with _lock:
        if _file is None:
            return
        try:
            _file.write(f"\n----- {time.strftime('%Y-%m-%d %H:%M:%S')} {title}\n")
            _file.flush()
            faulthandler.dump_traceback(file=_file, all_threads=True)
            _file.flush()
        except (OSError, ValueError, RuntimeError):
            pass


def _on_main_thread() -> bool:
    app = QCoreApplication.instance()
    return app is None or threading.current_thread() is threading.main_thread()


def _hook(kind, value, tb) -> None:
    if _on_main_thread():
        hook = _hook_before or sys.__excepthook__
        hook(kind, value, tb)
        return
    _tell(kind, value, tb, threading.current_thread().name)


def _thread_hook(args) -> None:
    if args.exc_type is not SystemExit:
        _tell(args.exc_type, args.exc_value, args.exc_traceback, args.thread.name if args.thread is not None else "?")
    hook = _thread_hook_before or threading.__excepthook__
    hook(args)


def _tell(kind, value, tb, where: str) -> None:
    """A thread's error, the first time in AGAIN_S: the file and the log. Never raises, never opens a window."""
    try:
        key = (getattr(kind, "__name__", str(kind)), str(value))
        now = time.monotonic()
        with _lock:
            last = _written.get(key)
            if last is not None and now - last < AGAIN_S:
                return
            if len(_written) > 500:
                _written.clear()
            _written[key] = now
        text = "".join(traceback.format_exception(kind, value, tb))
        _write(f"\n----- {time.strftime('%Y-%m-%d %H:%M:%S')} Python のエラー（スレッド {where}）\n{text}")
        QgsMessageLog.logMessage(text, QCoreApplication.translate("Python", "Python error"), Qgis.MessageLevel.Warning)
        QgsMessageLog.logMessage(f"描画・バックグラウンド処理のスレッドで Python のエラー（QGIS のエラー画面は表示しない）: {key[0]}: {key[1]}"
                                 + (f"。記録: {_path}" if _path else ""), LOG_TAG, Qgis.MessageLevel.Warning, notifyUser=False)
    except Exception:  # noqa: BLE001 (the hook itself never raises)
        pass
