"""落ちた・止まったままのときの記録 (qgis_io/crash_log.py): the file outlives QGIS; the threads' errors go to it, not to QGIS's error window."""
import os
import subprocess
import sys
import textwrap
import threading
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsApplication  # noqa: E402

from mikage.qgis_io import crash_log  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def started(monkeypatch, tmp_path):
    monkeypatch.setattr(crash_log, "ENABLED", True)
    monkeypatch.setattr(crash_log, "_written", {})
    before = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: before.append(a))
    heard = []

    def got(message, tag, _level):
        heard.append((tag, message))

    QgsApplication.messageLog().messageReceived.connect(got)
    path = crash_log.start(str(tmp_path / "logs"))
    yield path, before, heard
    crash_log.stop()
    QgsApplication.messageLog().messageReceived.disconnect(got)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def raise_in_thread(error):
    """As QGIS's drawing threads give a Python error: sys.excepthook, in that thread."""
    def run():
        try:
            raise error
        except Exception:  # noqa: BLE001
            sys.excepthook(*sys.exc_info())

    t = threading.Thread(target=run, name="描画")
    t.start()
    t.join()


def test_started_the_file_is_in_the_folder_and_the_hooks_go_back(started, tmp_path):
    path, _before, _heard = started
    assert path == str(tmp_path / "logs" / "crash.log") == crash_log.path()
    assert "MIKAGE 開始" in read(path)
    assert sys.excepthook is crash_log._hook and threading.excepthook is crash_log._thread_hook
    crash_log.stop()
    assert sys.excepthook is not crash_log._hook and threading.excepthook is not crash_log._thread_hook
    assert crash_log.path() == ""


def test_off_in_the_tests_nothing_changes(tmp_path):
    hook = sys.excepthook
    assert crash_log.start(str(tmp_path)) == "" and sys.excepthook is hook
    assert not os.path.exists(tmp_path / "crash.log")


def test_an_old_big_file_is_put_aside(monkeypatch, tmp_path):
    monkeypatch.setattr(crash_log, "ENABLED", True)
    monkeypatch.setattr(crash_log, "LIMIT", 10)
    (tmp_path / "crash.log").write_text("前回までの記録 " * 10, encoding="utf-8")
    try:
        path = crash_log.start(str(tmp_path))
    finally:
        crash_log.stop()
    assert "前回までの記録" in read(tmp_path / "crash.old.log") and "前回" not in read(path)


def test_a_drawing_thread_error_goes_to_the_file_and_the_log_and_opens_no_window(started):
    path, before, heard = started
    raise_in_thread(RuntimeError("wrapped C/C++ object of type QgsRasterBlock has been deleted"))
    raise_in_thread(RuntimeError("wrapped C/C++ object of type QgsRasterBlock has been deleted"))
    text = read(path)
    assert text.count("Python のエラー（スレッド 描画）") == 1 and "QgsRasterBlock has been deleted" in text
    assert "raise_in_thread" in text or "in run" in text
    # QGIS's hook (the one before) is not called there: it opens its window off the main thread.
    assert before == []
    wait_for(lambda: len(heard) >= 2, 3000)  # the log's signal comes to the main thread later
    ours = [m for tag, m in heard if tag == "MIKAGE"]
    assert len(ours) == 1 and ours[0].startswith("描画・裏の処理のスレッドで Python のエラー") and path in ours[0]
    assert any("QgsRasterBlock has been deleted" in m for tag, m in heard if tag != "MIKAGE")


def test_an_error_on_the_main_thread_goes_to_qgis_hook_as_always(started):
    path, before, _heard = started
    try:
        raise ValueError("画面のエラー")
    except ValueError:
        sys.excepthook(*sys.exc_info())
    assert len(before) == 1 and before[0][0] is ValueError
    assert "画面のエラー" not in read(path)


def test_a_python_thread_error_goes_to_the_file_too(started, monkeypatch, tmp_path):
    path, _before, _heard = started
    crash_log.stop()
    before = []
    monkeypatch.setattr(threading, "excepthook", lambda args: before.append(args.exc_type))
    path = crash_log.start(str(tmp_path / "logs"))

    def run():
        raise KeyError("受け取りのスレッド")

    t = threading.Thread(target=run, name="受け取り")
    t.start()
    t.join()
    assert "Python のエラー（スレッド 受け取り）" in read(path) and "受け取りのスレッド" in read(path)
    assert before == [KeyError]  # still to the console as before


def test_every_thread_place_is_written(started):
    path, _before, _heard = started
    crash_log.dump_threads("画面が 10 秒以上止まったまま（画面の処理: test）")
    text = read(path)
    assert "画面が 10 秒以上止まったまま" in text and "test_every_thread_place_is_written" in text


def test_a_main_thread_that_never_comes_back_is_written_without_python(started, monkeypatch):
    path, _before, _heard = started
    monkeypatch.setattr(crash_log, "HELD_S", 0.3)
    crash_log.keep_alive()
    time.sleep(0.8)  # nothing puts it off
    crash_log.put_away()
    text = read(path)
    assert "Timeout (0:00:00.300000)!" in text and "test_a_main_thread_that_never_comes_back" in text


def test_put_off_or_away_the_watch_writes_nothing(started, monkeypatch):
    path, _before, _heard = started
    monkeypatch.setattr(crash_log, "HELD_S", 0.4)
    for _ in range(4):
        monkeypatch.setattr(crash_log, "_armed_at", 0.0)  # each beat re-arms (once a second does it in QGIS)
        crash_log.keep_alive()
        time.sleep(0.2)
    crash_log.put_away()
    time.sleep(0.6)
    assert "Timeout" not in read(path)


def test_qgis_still_there_after_closing_is_written(started, monkeypatch):
    path, _before, _heard = started
    monkeypatch.setattr(crash_log, "HELD_S", 0.3)
    crash_log.stop(quitting=True)  # the plugin unloads as QGIS closes: QGIS then waits for its drawing threads
    assert sys.excepthook is not crash_log._hook
    time.sleep(0.8)
    text = read(path)
    assert "MIKAGE 終了" in text and text.index("MIKAGE 終了") < text.index("Timeout (0:00:00.300000)!")
    crash_log.stop()  # (the plugin alone unloaded: closed)
    assert crash_log.path() == ""


def test_a_crash_is_written_to_the_file(tmp_path):
    # Its own Python: it dies.
    script = textwrap.dedent(f"""
        import faulthandler, sys
        sys.path.insert(0, {ROOT!r})
        from qgis.core import QgsApplication
        from mikage.qgis_io import crash_log
        print(crash_log.start({str(tmp_path)!r}), flush=True)
        def drawing():
            faulthandler._sigsegv()
        drawing()
    """)
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    assert done.returncode != 0
    text = read(tmp_path / "crash.log")
    assert "MIKAGE 開始" in text and "Fatal Python error: Segmentation fault" in text and "drawing" in text
