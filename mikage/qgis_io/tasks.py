"""
Heavy work and requests in QgsTask, so the UI never waits: a function runs
off the main thread with a progress callback and a cancel check, and its
result (or error) comes back on the main thread.

The tasks' Python shares Python's GIL with QGIS's main thread, which calls
into Python for the plugin's map items, lists and events: while the plugin
is loaded, a thread hands the GIL on after 1 ms instead of Python's 5 ms
(share_gil_faster), and a result whose showing holds the main thread long
is told in the log (SLOW_MS), so what still stutters can be found; and
Python's garbage collection, which stops every thread, runs less often
(collect_less_often).
"""
from __future__ import annotations

import gc
import sys
import threading
import time
import traceback
import weakref
from typing import Any, Callable, Optional

from qgis.core import Qgis, QgsApplication, QgsFeedback, QgsMessageLog, QgsTask
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEventLoop, QThread, QThreadPool, QTimer

from ..core import audit, errors, together
from ..core.esri import EsriError

LOG_TAG = "MIKAGE"


class Cancelled(Exception):
    """The person cancelled the task."""


def _coded(shown: str, detail: str = "") -> Optional[dict]:
    """The audit log's detail of a failure: its code (エラーコード, core/errors.py) and what the screen left out."""
    out = {k: v for k, v in (("code", errors.code_of(shown)), ("detail", detail)) if v}
    return out or None


def log_line(text: str) -> None:
    """A line for whoever looks into a failure (any thread): QGIS's log, the tab 「MIKAGE」, without a notice."""
    QgsMessageLog.logMessage(text, LOG_TAG, Qgis.MessageLevel.Info, notifyUser=False)


def error_text(error: BaseException) -> str:
    """
    What a screen shows for an error it caught itself (not in a task): its
    text with its エラーコード (core/errors.py). What only the log needs (a
    server's or Python's own words, a path) is written to QGIS's log.
    """
    shown, detail = errors.describe(error)
    if detail:
        log_line(f"{shown}（{detail}）")
    return shown


#: The task whose work runs in this thread (its requests stop when it is cancelled).
_current = threading.local()
# Reads sent at once from a task (core/together.py): each in its thread with the task, so they stop with it.
together.carry(lambda: getattr(_current, "task", None), lambda task: setattr(_current, "task", task))


def current_feedback() -> Optional[QgsFeedback]:
    """The feedback of the task running in this thread, for requests to stop on cancel; None outside a task."""
    task = getattr(_current, "task", None)
    return task.feedback if task is not None else None


class FunctionTask(QgsTask):
    """Runs `work(task)` off the main thread; `done(result)` or `failed(message)` on the main thread."""

    def __init__(
        self,
        description: str,
        work: Callable[["FunctionTask"], Any],
        done: Optional[Callable[[Any], None]] = None,
        failed: Optional[Callable[[str], None]] = None,
        flags: QgsTask.Flag = QgsTask.Flag.CanCancel,
    ):
        super().__init__(description, flags)
        self._work = work
        self._done = done
        self._failed = failed
        self.result: Any = None
        self.error: Optional[str] = None
        #: Cancelled with the task: a request waiting on the network stops at once.
        self.feedback = QgsFeedback()
        #: The plugin is going (unloaded): the answer is dropped, its docks are gone (#88).
        self.discarded = False
        #: Waited for already (cancel_all).
        self.waited = False
        #: The progress last shown, and when (PROGRESS_EVERY).
        self._shown = -1.0
        self._shown_at = 0.0
        #: Which of QGIS's tasks runs the work: this one, or the one that stands in for it (_StandIn); None: not begun.
        self._by: Optional[QgsTask] = None
        self._begin_lock = threading.Lock()
        #: Answered (`finished`): what comes later is not told again.
        self._over = False
        #: Cancelled while another task runs its work.
        self._stop = False

    # Called by the work.
    def progress(self, percent: float) -> None:
        """
        How far the work is (0–100). Shown when it moved by a whole point or
        PROGRESS_EVERY has passed: each change is a message to the main
        thread (the status bar's bar), and work that tells its progress for
        every row or line (GDAL does) sent thousands a second.
        """
        percent = max(0.0, min(100.0, percent))
        now = time.monotonic()
        if abs(percent - self._shown) < 1.0 and percent not in (0.0, 100.0) and now - self._shown_at < PROGRESS_EVERY:
            return
        if percent == self._shown:
            return
        self._shown, self._shown_at = percent, now
        try:
            self.setProgress(percent)
        except RuntimeError:  # (as in isCanceled)
            pass

    def check(self) -> None:
        """Raises Cancelled when the person cancelled."""
        if self.isCanceled():
            raise Cancelled()

    def isCanceled(self) -> bool:
        try:
            return self._stop or super().isCanceled()
        except RuntimeError:  # (QGIS is through with this one: its work runs in another's place)
            return self.feedback.isCanceled()

    def cancel(self) -> None:
        self.feedback.cancel()
        if isinstance(self._by, _StandIn) and not self._over:
            # (Its work is under way there: the answer comes once it has stopped.)
            self._stop = True
            return
        self._end()

    def _end(self) -> None:
        try:
            super().cancel()
        except RuntimeError:
            pass  # already ended and deleted by the task manager

    def run(self) -> bool:
        return self.begin(self)

    def begin(self, by: QgsTask) -> bool:
        """The work, run by the first of QGIS's tasks that comes to it (this one or a _StandIn), and by no other."""
        with self._begin_lock:
            if self._by is not None or self._over:
                return True
            self._by = by
        return self._run()

    def begun(self) -> bool:
        return self._by is not None or self._over

    def wait_ended(self, ms: int) -> None:
        """Waits for the work under way to stop (on the main thread; its answer is not told by then)."""
        (self._by or self).waitForFinished(ms)

    def _run(self) -> bool:
        _current.task = self
        try:
            self.result = self._work(self)
            return True
        except Cancelled:
            self.error = "取消"
            return False
        except EsriError as error:
            # A service that cannot be reached or refuses: shown where it was asked (its text and code, core/errors.py),
            # logged as a line with the detail the screen leaves out (the address, the server's own words), not a warning.
            self.error = str(error) or type(error).__name__
            QgsMessageLog.logMessage(f"{self.description()}: {errors.detailed(error)}", LOG_TAG, Qgis.MessageLevel.Info)
            audit.error("task", self.description(), self.error, detail=_coded(self.error, error.detail))
            return False
        except Exception as error:  # noqa: BLE001 (any failure is shown, not raised)
            # The screen: the plugin's own words, or the code of a file error or of an unexpected one (E901) without
            # Python's English; the log: all of it with its traceback (a warning of the plugin's: in the audit log too).
            self.error, detail = errors.describe(error)
            self.error = self.error or type(error).__name__
            QgsMessageLog.logMessage(f"{self.description()}: {self.error}{'（' + detail + '）' if detail else ''}\n{traceback.format_exc()}",
                                     LOG_TAG, Qgis.MessageLevel.Warning)
            return False
        finally:
            _current.task = None

    def finished(self, ok: bool) -> None:
        self.ended(self, ok)

    def ended(self, by: QgsTask, ok: bool) -> None:
        """One of QGIS's tasks for the work is over: told when it is the one that ran it (or none did: cancelled)."""
        if self._over or self._by is not by and (self._by is not None or by is not self):
            return
        self._over = True
        self._answer(ok)
        if by is not self:
            self._end()  # (QGIS still has this one in its list)
            for other in [s for s in _stand_ins if s.task is self]:  # (one that was lost as well)
                _stand_ins.discard(other)
                other.cancel()

    def _answer(self, ok: bool) -> None:
        global _answering
        started = time.perf_counter()
        _answering += 1
        try:
            self._finished(ok)
        finally:
            _answering -= 1
            took = (time.perf_counter() - started) * 1000
            if took >= SLOW_MS:
                QgsMessageLog.logMessage(f"{self.description()}: 結果の表示に {took:.0f} ms（その間 QGIS の画面が止まる）",
                                         LOG_TAG, Qgis.MessageLevel.Info, notifyUser=False)

    def _finished(self, ok: bool) -> None:
        if self.discarded:
            if not ok:
                QgsMessageLog.logMessage(f"{self.description()}: プラグインの停止で取り消し（{self.error or '取消'}）",
                                         LOG_TAG, Qgis.MessageLevel.Info)
            return
        try:
            if ok:
                if self._done:
                    self._done(self.result)
            elif self._failed:
                self._failed(self.error or ("取消" if self.isCanceled() else "失敗"))
        except RuntimeError as error:
            if "has been deleted" not in str(error):
                QgsMessageLog.logMessage(f"{self.description()}: 結果の表示で失敗\n{traceback.format_exc()}", LOG_TAG, Qgis.MessageLevel.Critical)
            else:
                # The window that asked was closed meanwhile: nothing to show the answer in (#88).
                QgsMessageLog.logMessage(f"{self.description()}: 結果の表示先が閉じられていたため表示せず", LOG_TAG, Qgis.MessageLevel.Info)
        except Exception:  # noqa: BLE001 (a failing callback is logged, never taken down with QGIS)
            QgsMessageLog.logMessage(f"{self.description()}: 結果の表示で失敗\n{traceback.format_exc()}", LOG_TAG, Qgis.MessageLevel.Critical)


class _StandIn(QgsTask):
    """Runs the work of a task QGIS has lost (_look_after)."""

    def __init__(self, task: FunctionTask):
        flags = QgsTask.Flag.CancelWithoutPrompt
        for name in ("Hidden", "Silent"):  # (the task itself is still in the status bar's list. Hidden: QGIS 3.26+)
            flags = flags | getattr(QgsTask.Flag, name, flags)
        super().__init__(task.description(), flags)
        self.task = task

    def run(self) -> bool:
        return self.task.begin(self)

    def finished(self, ok: bool) -> None:
        _stand_ins.discard(self)
        self.task.ended(self, ok)


#: Kept until they are over (_running has the tasks they stand in for).
_stand_ins: set[_StandIn] = set()


#: A task's result shown on the main thread for at least this long (ms) is told in the log (the screen stops meanwhile).
SLOW_MS = 200
#: A task's progress moving by less than a point is shown at most this often (s).
PROGRESS_EVERY = 0.25

#: How long a thread may keep Python's GIL while another waits for it (s), while the plugin is loaded. Python's own 0.005
#: let one task's Python work hold each of the main thread's calls into Python up to 5 ms (with four, about 25 ms).
SWITCH_INTERVAL = 0.001
#: Python's own interval before the plugin changed it (None: not changed).
_switch_before: float | None = None


def share_gil_faster() -> None:
    """While the plugin is loaded: the GIL is handed on after SWITCH_INTERVAL (never longer than it was)."""
    global _switch_before
    now = sys.getswitchinterval()
    if _switch_before is None and now > SWITCH_INTERVAL:
        _switch_before = now
        sys.setswitchinterval(SWITCH_INTERVAL)


def restore_gil_sharing() -> None:
    """The plugin is unloaded: Python's interval as it was (unless someone else changed it since)."""
    global _switch_before
    if _switch_before is not None:
        if abs(sys.getswitchinterval() - SWITCH_INTERVAL) < 1e-9:
            sys.setswitchinterval(_switch_before)
        _switch_before = None


#: While the plugin is loaded, Python's garbage collection runs after this many new objects (Python's own: 700).
#: A collection stops every thread, the main one too; reading a large answer makes hundreds of thousands of objects,
#: and with 700 Python walked through all it holds again and again meanwhile (each walk tens to hundreds of ms of a
#: still screen). Measured (two reads of 20,000 features at once): the screen's longest stops a third as long with
#: the answers read in pieces (core/json_pieces.py) and this, neither alone helping much (2026-11-18).
COLLECT_AFTER = 10_000
#: Python's thresholds before the plugin changed them (None: not changed).
_collect_before: Optional[tuple[int, ...]] = None


def collect_less_often() -> None:
    """While the plugin is loaded: garbage collected after COLLECT_AFTER new objects (never more often than it was)."""
    global _collect_before
    now = gc.get_threshold()
    if _collect_before is None and 0 < now[0] < COLLECT_AFTER:
        _collect_before = now
        gc.set_threshold(COLLECT_AFTER, *now[1:])


def restore_collection() -> None:
    """The plugin is unloaded: Python's thresholds as they were (unless someone else changed them since)."""
    global _collect_before
    if _collect_before is not None:
        if gc.get_threshold()[0] == COLLECT_AFTER:
            gc.set_threshold(*_collect_before)
        _collect_before = None


#: Running tasks are kept here so Python does not collect them early.
_running: set[FunctionTask] = set()
#: How deep the main thread is in tasks' `finished` (their answers being shown); tasks started meanwhile wait in
#: _after_answer for it to return (`_hand_over`).
_answering = 0
_after_answer: list[FunctionTask] = []
#: Tasks made while QGIS is still starting, started once it has (hold_tasks / release_tasks).
_held: list[FunctionTask] = []
_holding = False


def hold_tasks() -> None:
    """
    QGIS is starting (the plugin loads before the other plugins): tasks wait
    until release_tasks. A task's Python running while another plugin's
    modules are still being imported crashed QGIS (signal 11 in sip, seen
    with the catalog's 「センサーの取得」 at start, 2026-11-14).
    """
    global _holding
    _holding = True


def release_tasks() -> None:
    """
    QGIS has started: the tasks held start now; those cancelled meanwhile
    not, told so as QGIS tells it (their `failed`: whoever waits for them is
    not left waiting for good).
    """
    global _holding
    _holding = False
    held, _held[:] = list(_held), []
    for task in held:
        if task.discarded:
            _running.discard(task)
        elif task.isCanceled() or task.status() not in (QgsTask.TaskStatus.Queued, QgsTask.TaskStatus.OnHold):
            _running.discard(task)
            task.error = task.error or "取消"
            task.finished(False)
        else:
            _add(task)


def holding() -> bool:
    """Whether the tasks started now wait for the plugin to have started (hold_tasks)."""
    return _holding


def run_task(description: str, work: Callable[[FunctionTask], Any], done: Optional[Callable[[Any], None]] = None,
             failed: Optional[Callable[[str], None]] = None, hidden: bool = False, made_again: bool = False) -> FunctionTask:
    """
    Starts a task in QGIS's task manager (its progress shows in the status
    bar, where it can be cancelled). `hidden`: a small task run again and
    again (a poll) is kept out of the status bar and its notices.
    `made_again`: stopped half-way nothing is lost, what it makes is made
    another time (a pyramid, a COG, a copy on this PC): QGIS closing stops it
    without asking. For any other task QGIS asks whether to cancel it, and
    does not close even then (QgisApp::fileExit): with a pyramid for each of
    several images the person was asked again for every one of them.
    """
    flags = QgsTask.Flag.CanCancel
    if made_again:
        flags = flags | QgsTask.Flag.CancelWithoutPrompt
    if hidden:
        for name in ("Hidden", "Silent"):  # Hidden: QGIS 3.26+
            flag = getattr(QgsTask.Flag, name, None)
            if flag is not None:
                flags = flags | flag
    task = FunctionTask(description, work, done, failed, flags)
    _running.add(task)
    task.taskCompleted.connect(lambda: _running.discard(task))
    task.taskTerminated.connect(lambda: _running.discard(task))
    if _holding:
        _held.append(task)
    elif _answering:
        # Started while another task's answer is shown (a question asked again after its SQL failed, the next
        # step of a chain): handed to QGIS once that `finished` has returned. QGIS 3.34's task manager, cleaning
        # up the task that finished, takes back from its threads the runnable it kept for it, already deleted by
        # then; the new task's runnable, made meanwhile, could be at the same address and was taken back
        # instead, before it ran: the new task stayed queued for good (データに質問 hung once in a few runs
        # under load, seen with the tasks' addresses).
        _after_answer.append(task)
        if len(_after_answer) == 1:
            QTimer.singleShot(0, _hand_over)
    else:
        _add(task)
    return task


#: A task that waits this long (ms) though QGIS has a thread free for it is lost (a free one takes it at once).
LOST_MS = 1000
#: The tasks to be looked after, each with when (time.monotonic), the next first; the one timer for all of them.
_to_look: list[tuple[float, weakref.ref]] = []
_look_timer: Optional[QTimer] = None


def _add(task: FunctionTask) -> None:
    QgsApplication.taskManager().addTask(task)
    _look_later(task)


def _look_later(task: FunctionTask) -> None:
    global _look_timer
    _to_look.append((time.monotonic() + LOST_MS / 1000, weakref.ref(task)))
    if _look_timer is None:
        _look_timer = QTimer()
        _look_timer.setSingleShot(True)
        _look_timer.timeout.connect(_look)
    if not _look_timer.isActive():
        _look_timer.start(LOST_MS)


def _look() -> None:
    """The tasks whose time has come looked after, and the timer set for the next (no timer while none waits)."""
    now = time.monotonic()
    due = [task for at, task in _to_look if at <= now]
    _to_look[:] = [(at, task) for at, task in _to_look if at > now]
    for task in due:
        _look_after(task())
    if _to_look and _look_timer is not None:
        _look_timer.start(max(1, int((_to_look[0][0] - now) * 1000) + 1))


def _look_no_more() -> None:
    """Nothing is looked after any more (the plugin is unloaded: its timers go with it)."""
    global _look_timer
    _to_look.clear()
    if _look_timer is not None:
        _look_timer.stop()
        _look_timer = None


def _look_after(task: Optional[FunctionTask]) -> None:
    """
    A task QGIS has lost is run by another in its place. QGIS 3.34's task manager, told that a task began or ended, takes
    back from its threads the runnable it kept for that one, though it was deleted as its work ended: when a new task's
    runnable has come to lie at the same address and no thread has taken it up yet, that one is taken back and deleted,
    and its task stays queued for good. Under load one task in several thousand (2026-12-26; `_hand_over` keeps it from
    the most likely case only): the records' sending waited behind such a one, and none was sent until QGIS was started
    again.
    """
    if task is None or task not in _running or task.begun() or sip.isdeleted(task) or task.status() != QgsTask.TaskStatus.Queued:
        return
    at_work = sum(1 for t in QgsApplication.taskManager().tasks() if t.status() == QgsTask.TaskStatus.Running)
    if at_work < QThread.idealThreadCount():
        QgsMessageLog.logMessage(f"{task.description()}: QGIS の中で始まらないままになっていたため、改めて開始",
                                 LOG_TAG, Qgis.MessageLevel.Info, notifyUser=False)
        stand_in = _StandIn(task)
        _stand_ins.add(stand_in)
        QgsApplication.taskManager().addTask(stand_in)
    _look_later(task)  # (it may be lost too)


def _hand_over() -> None:
    """The tasks started while an answer was shown, to QGIS now (one cancelled meanwhile: told so, as QGIS tells it)."""
    waiting, _after_answer[:] = list(_after_answer), []
    for task in waiting:
        if task.discarded:
            _running.discard(task)
        elif _holding:
            _held.append(task)
        elif task.isCanceled() or task.status() not in (QgsTask.TaskStatus.Queued, QgsTask.TaskStatus.OnHold):
            _running.discard(task)
            task.error = task.error or "取消"
            task.finished(False)
        else:
            _add(task)


class WaitFailed(RuntimeError):
    """The task `wait` waited for failed or was cancelled: its message, as the task tells it."""


def wait(description: str, work: Callable[[FunctionTask], Any]) -> Any:
    """
    `work(task)` in a task, waited for on the main thread: code there that
    needs a request's answer before it goes on (a script in the Python
    console; a Processing algorithm run with processing.run, which QGIS runs
    on the main thread, where requests are refused, network.py). QGIS keeps
    answering meanwhile (a local event loop) and the task shows in the status
    bar, where it can be cancelled. Its result, or WaitFailed with the task's
    message. On the main thread only (off it, call the work there).
    """
    if _holding:  # (QGIS is starting: the task would wait for it, and QGIS for the task)
        raise WaitFailed("QGIS とプラグインの起動中は使用不可（起動が終わってから実行）")
    loop = QEventLoop()
    got: dict = {}

    def done(result) -> None:
        got["result"] = result
        loop.quit()

    def failed(message: str) -> None:
        got["error"] = message
        loop.quit()

    run_task(description, work, done, failed)
    while not got:
        loop.exec()
    if "error" in got:
        raise WaitFailed(got["error"])
    return got["result"]


def abandon(task: Optional[FunctionTask]) -> None:
    """
    Cancels `task` and drops its answer: neither `done` nor `failed` is called. For a queue that stops all and
    forgets its task at once: work that does not stop when cancelled (a check, a copy) still ends with an answer,
    which came after the queue had moved on (another task running) and was taken as that one's.
    """
    if task is None:
        return
    task.discarded = True
    task.cancel()


def cancel_all(wait_ms: int = 5000) -> int:
    """
    Cancels the plugin's running tasks and drops their answers, waiting up to
    `wait_ms` in all for them to stop (the plugin is unloaded: its docks and
    the local store go next, #88). The number cancelled.
    """
    _look_no_more()
    held = set(_held) | set(_after_answer)
    _held.clear()
    _after_answer.clear()
    for task in held:
        task.discarded = True
        _running.discard(task)
    tasks = list(_running)
    for task in tasks:
        task.discarded = True
        task.cancel()
    deadline = time.monotonic() + wait_ms / 1000
    for task in tasks:
        left = int((deadline - time.monotonic()) * 1000)
        if left <= 0:
            break
        if not task.waited:
            # (Once: QGIS's wait begins with the task's start, told only once, and a second wait never ended.)
            task.waited = True
            task.wait_ended(left)
    return len(tasks)


def end_threads(wait_ms: int = 2000) -> bool:
    """
    QGIS is closing: the threads of its tasks and of its drawings end now, while what they clean up is still there. Whether
    all did within `wait_ms` (one still at work: QGIS waits for it as it always does).

    A thread that asked QGIS's authentication manager for something (its first request to an https address does) tells it
    when it ends. A thread idle for 30 s ends and is started again for a later task, and from then on the manager no longer
    knows of it: closing, QGIS deletes the manager and then ends the threads, and that one tells the deleted manager. QGIS
    then waited for good for a lock that is no more, or crashed (2026-12-26, after 151 images; with QGIS alone too, 3.34.4).
    """
    deadline = time.monotonic() + wait_ms / 1000
    manager = QgsApplication.taskManager()
    ended = True
    for pool in (manager.threadPool() if hasattr(manager, "threadPool") else None, QThreadPool.globalInstance()):
        if pool is not None:
            ended = pool.waitForDone(max(0, int((deadline - time.monotonic()) * 1000))) and ended
    return ended
