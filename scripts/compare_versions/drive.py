"""
One run: MIKAGE of one version started in QGIS (no screen), used as a person would (every button, choice, list and
window of a dock, every menu entry, the map's tools), and what comes of each step written down: the screens, the
questions asked, the messages, the requests sent, the layers, the files and the settings kept. compare.py runs it for
both versions and compares the two texts.

    python3 drive.py LANE WORK_FOLDER PORT OUT.txt     (PYTHONPATH: the version; compare.py sets the rest)

A lane is `<what>:<world>:<answer>` (compare.py's LANES):
- what: a dock's name (SatObsRequests…), `menus1`〜`menus3` (a third of the menu each), `tools`, `records` (観測記録, image by
  image as a person records) or `start` (a first start);
- world: `esri` (the Esri stand-in with the sample data), `none` (no settings file: records kept on this PC);
- answer: `accept` (every window is used, then accepted) or `reject` (every question closed).
"""
from __future__ import annotations

import faulthandler
import hashlib
import importlib.util
import json
import mmap
import os
import re
import sqlite3
import struct
import sys
import threading
import time
import traceback
import types

faulthandler.enable()
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ids  # noqa: E402
import screen  # noqa: E402

ids.steady()

from qgis.core import (Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsMapLayerType, QgsProject,  # noqa: E402
                       QgsRasterLayer, QgsRectangle, QgsSettings, QgsTask)
from qgis.gui import QgsMapMouseEvent, QgsMapToolPan  # noqa: E402
from qgis.PyQt import QtCore  # noqa: E402
from qgis.PyQt.QtCore import QCoreApplication, QEvent, QEventLoop, QItemSelectionModel, QPoint, Qt  # noqa: E402
from qgis.PyQt.QtGui import QDesktopServices  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402
from qgis.PyQt.QtWidgets import (QAbstractButton, QAbstractItemView, QAbstractSpinBox, QApplication, QCheckBox, QComboBox,  # noqa: E402
                                 QDateTimeEdit, QDialog, QDialogButtonBox, QDockWidget, QFileDialog, QInputDialog, QLineEdit, QMenu,
                                 QMessageBox, QPlainTextEdit, QPushButton, QTabWidget, QTextEdit, QToolButton)
from qgis.PyQt.QtXml import QDomDocument  # noqa: E402

REPO = os.path.dirname(os.path.dirname(HERE))
#: Menu entries that open a submenu or go beyond this PC.
NOT_RUN = {"背景地図"}
TOOLS = ("スワイプ比較", "位置ずらし", "クイック幾何補正", "クイックパンシャープン", "クリック抽出（AI）")
ROLES = ["PLANNER", "REQUESTER", "OBSERVER", "INTERPRETER", "TRAINER", "INSTRUCTOR", "ADMIN"]
#: Buttons of a window that end it (the window's own answer comes last).
CLOSING = ("閉じる", "キャンセル", "OK", "Cancel", "Close", "中止")
#: A step is over when this many looks in a row (12 ms each) find nothing going on.
CALM = 10
#: The steps of a lane (a window leads to a window…).
MOST_STEPS = int(os.environ.get("COMPARE_STEPS", "300"))
#: COMPARE_WAITS=1: what the steps wait for goes to the run's log (when the comparison is slow).
WAITS = os.environ.get("COMPARE_WAITS")
#: MIKAGE's modules that only ask how long ago something was (Run.since).
BY_STEPS = ("mikage.ui.", "mikage.features.", "mikage.core.esri", "mikage.core.feed", "mikage.core.name_links", "mikage.core.obs.alert",
            "mikage.core.tickets.service", "mikage.qgis_io.context", "mikage.qgis_io.glossary_io")
#: Threads of the plugin that go on for as long as it runs (the others are waited for).
LASTING = re.compile(r"audit|server|training|stall|fastdraw|smooth|enhance|draw|MainThread|Dummy", re.I)

APP = QgsApplication([], True)
APP.initQgis()
# (Once in this thread first: a run froze for good now and then, mikage/tests/conftest.py's no_freeze_at_the_first_request.)
APP.aboutToQuit.connect(faulthandler.is_enabled)
APP.aboutToQuit.disconnect(faulthandler.is_enabled)
RealTimer, real_monotonic = QtCore.QTimer, time.monotonic
OVER = (QgsTask.TaskStatus.Complete, QgsTask.TaskStatus.Terminated)
#: Requests that change what the server keeps.
WRITES = re.compile(r"/(applyEdits|addFeatures|updateFeatures|deleteFeatures|addAttachment|updateAttachment|deleteAttachments|append|submitJob|upload|delete|cancel)/?$", re.I)


class Timer(RealTimer):
    """
    QTimer as MIKAGE has it: the waits still to come can be asked for (`soon`), and one of LONG or more does not go off
    by itself, where the moment decides in which step it comes, but when the run says so (`pass_time`).
    """

    LONG = 5000
    A_DAY = 86_400_000
    waiting: dict = {}
    once: list = []
    held: list = []
    held_once: list = []
    which = ""

    def start(self, *a):
        if a and not isinstance(a[0], int):
            a = (int(a[0].total_seconds() * 1000),)
        ms = a[0] if a else self.interval()
        self.by = sys._getframe(1).f_code.co_name
        if ms >= Timer.LONG:
            super().start(Timer.A_DAY)
            super().setInterval(Timer.A_DAY)
            if self not in Timer.held:
                Timer.held.append(self)
            return
        super().start(*a)
        Timer.waiting[id(self)] = self

    @staticmethod
    def singleShot(ms, *a):  # noqa: N802
        if ms >= Timer.LONG:
            Timer.held_once.append(a[-1])
            return
        own = object()
        Timer.once.append(own)
        RealTimer.singleShot(ms, *a)
        RealTimer.singleShot(ms, *a[:-1], lambda: Timer.once.remove(own))  # (the next one to go off)

    @classmethod
    def soon(cls) -> bool:
        """Whether one that fires once is still to come (`_look_later`: only looks after QGIS's lost tasks)."""
        if cls.once:
            cls.which = "singleShot"
            return True
        for key, t in list(cls.waiting.items()):
            try:
                if not t.isActive():
                    del cls.waiting[key]
                elif t.isSingleShot() and t.by not in ("_look_later", "_look"):
                    cls.which = t.by
                    return True
            except RuntimeError:  # deleted
                del cls.waiting[key]
        return False

    @classmethod
    def pass_time(cls) -> None:
        """Every long wait over, once each, in the order they began."""
        once, cls.held_once[:] = list(cls.held_once), []
        for t in list(cls.held):
            try:
                if not t.isActive():
                    cls.held.remove(t)
                    continue
                if t.isSingleShot():
                    cls.held.remove(t)
                    t.stop()
                t.timeout.emit()
            except RuntimeError:  # deleted
                cls.held.remove(t)
        for call in once:
            try:
                call()
            except RuntimeError as e:
                if "deleted" not in str(e):
                    raise


QtCore.QTimer = Timer


def alive(w) -> bool:
    try:
        return w.isVisible() and w.isEnabled()
    except RuntimeError:
        return False


def label(w) -> str:
    try:
        return ((w.text() if hasattr(w, "text") else "") or w.toolTip().split("\n")[0][:40] or w.objectName() or screen.qt_class(w)).replace("\n", " ")
    except RuntimeError:
        return "（消えた）"


def digest(text) -> str:
    return hashlib.sha1(text if isinstance(text, bytes) else text.encode("utf-8")).hexdigest()[:12]


def steady_text(text: str) -> str:
    """Without the ids made (ids.py) and QGIS's own: how many were made before may change."""
    text = ids.numbered(text)
    text = re.sub(r"_[0-9a-f]{8}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{4}_[0-9a-f]{12}", "_<qgis>", text)
    return re.sub(r"\{?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}?", "<uuid>", text)


def short(value, most: int = 1500) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    text = steady_text(text)
    return text if len(text) <= most else f"{text[:most]}…（全 {len(text)} 字 {digest(text)}）"


def stop() -> None:
    """This tool itself failed (in a timer, where Qt would go on): said, and the run ends."""
    traceback.print_exc()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(3)


class Server:
    """The requests serve.py wrote down: those not answered yet, those since asked last."""

    def __init__(self, path: str):
        self.path, self.at, self.open, self.done = path, 0, set(), []

    def read(self) -> None:
        if not os.path.exists(self.path):
            return
        with open(self.path, encoding="utf-8") as f:
            f.seek(self.at)
            text = f.read()
            text = text[:text.rfind("\n") + 1]
            self.at += len(text.encode("utf-8"))
        for line in text.splitlines():
            one = json.loads(line)
            if one["at"] == "start":
                self.open.add(one["n"])
            elif one["at"] == "end":
                self.open.discard(one["n"])
                if not one["left"]:
                    self.done.append(one)

    def take(self) -> list:
        """
        As lines, sorted (requests side by side come in any order). A read asked twice is one line: how often a screen
        reads again while its images are being opened depends on the moment. Each write is a line.
        """
        self.read()
        done, self.done = self.done, []
        out, reads = [], set()
        for one in done:
            form = {k: v for k, v in one["form"].items() if k not in ("f", "token")}
            line = steady_text(f"{one['method']} {one['path'].replace('/arcgis/rest/services/', '')} {one['range']} "
                               + " ".join(f"{k}={short(v)}" for k, v in sorted(form.items())))
            if WRITES.search(one["path"]):
                out.append("書き込み " + line)
            else:
                reads.add(line)
        return sorted(out) + sorted(reads)


class Run:
    def __init__(self, lane: str, work: str, port: str, out: str):
        self.what, self.world, self.mode = lane.split(":")
        self.lane, self.work, self.port = lane, work, port
        self.saved = os.path.join(work, "saved")
        self.pictures, self.styles = (os.path.join(os.path.dirname(out), n) for n in ("pictures", "styles"))
        for folder in (self.saved, self.pictures, self.styles):
            os.makedirs(folder, exist_ok=True)
        self.out = open(out, "w", encoding="utf-8")
        self.server = Server(os.path.join(work, "requests.jsonl"))
        self.steps = 0
        self.kept: dict = {}
        with open(os.environ["CLOCK_FILE"], "r+b") as f:
            self.clock = mmap.mmap(f.fileno(), 16)
        self.beat = RealTimer()
        self.beat.timeout.connect(self.beats)
        self.beat.start(4)
        self.said: list = []
        self.watchers: list = []
        self.menu_pick = None
        self.menu_seen: list = []
        self.within = ""
        self.unsettled = 0
        self.ending = False
        self.waited: dict = {}
        self.files_saved = 0
        self.plugin = None

    # --- waiting ---------------------------------------------------------------------------------------

    def later(self, seconds: int) -> None:
        self.clock[:8] = struct.pack("=q", struct.unpack("=q", self.clock[:8])[0] + seconds * 10 ** 9)

    def pass_time(self) -> None:
        """Ten minutes later: what waits for the time to come does its work."""
        self.later(600)
        Timer.pass_time()

    def since(self) -> float:
        """
        `time.monotonic` for BY_STEPS: the seconds of the run's own clock (a list read less than a minute ago is not
        read again: a minute of steps, not of this PC's speed). The real ones for whoever waits for something.
        """
        caller = sys._getframe(1).f_globals.get("__name__", "")
        if caller.startswith(BY_STEPS) and not caller.endswith("feed_web"):
            return struct.unpack("=q", self.clock[:8])[0] / 10 ** 9
        return real_monotonic()

    def beats(self) -> None:
        """QGIS's own loop has come round once more (serve.py waits for it before it takes a request up)."""
        self.clock[8:] = struct.pack("=q", struct.unpack("=q", self.clock[8:])[0] + 1)

    def wait(self, ms: int) -> None:
        loop = QEventLoop()
        RealTimer.singleShot(ms, loop.quit)
        loop.exec()

    def busy(self) -> str:
        self.server.read()
        if self.server.open:
            return "要求"
        # (One whose work is over is still counted while its answer is shown: a question opened there.)
        if any(t.status() not in OVER for t in QgsApplication.taskManager().activeTasks()):
            return "タスク"
        if Timer.soon():
            return "タイマー" + Timer.which
        if len(self.watchers) <= 6 and self.asking() is not None:
            return "問い"
        if self.iface.canvas.isVisible() and self.iface.canvas.isDrawing():
            return "地図"
        return "、".join(t.name for t in threading.enumerate() if t.is_alive() and not LASTING.search(t.name))

    def settle(self, most: float = 25.0) -> None:
        """Until nothing the plugin started is still going on."""
        calm, begun, end = 0, time.monotonic(), time.monotonic() + most
        why: dict = {}
        while calm < CALM:
            before = time.monotonic()
            self.wait(12)
            end += max(0.0, time.monotonic() - before - 1)  # (a question answered meanwhile, with a window used: not this step's own)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            b = self.busy()
            why[str(b)] = why.get(str(b), 0) + 1
            calm = 0 if b else calm + 1
            if WAITS:
                self.waited[str(b)] = self.waited.get(str(b), 0) + 1
                if calm == CALM and time.monotonic() - begun > 1:
                    print("待ち", round(time.monotonic() - begun, 1), self.within, why, flush=True)
            if calm == CALM and QApplication.activeWindow() is None and self.iface.window.isVisible():
                # A window closed: the main one in front again, as the desktop does (now or then without this).
                self.iface.window.activateWindow()
                calm = 0
            if time.monotonic() > end:
                self.unsettled += 1
                print(f"{self.lane}: 落ち着かない: {self.within}: 要求 {len(self.server.open)}・タスク "
                      f"{[(t.description(), int(t.status())) for t in QgsApplication.taskManager().activeTasks()]}・スレッド "
                      f"{[t.name for t in threading.enumerate() if not LASTING.search(t.name)]}・タイマー {Timer.soon()}", flush=True)
                faulthandler.dump_traceback(sys.__stdout__)
                return

    # --- what is written down --------------------------------------------------------------------------

    def step(self, name: str, act=None) -> None:
        """Does `act`, waits, and writes down what changed."""
        if self.steps >= MOST_STEPS and not self.ending:
            return
        outer, self.within = self.within, name
        if act is not None:
            try:
                act()
            except RuntimeError as e:
                if "deleted" not in str(e):
                    raise
                self.said.append(f"（部品が消えた: {name}）")
        self.settle()
        self.write(name)
        self.within = outer

    def changed(self, key: str, value) -> bool:
        if self.kept.get(key) == value:
            return False
        self.kept[key] = value
        return True

    def windows(self) -> list:
        """(name, window) of the docks and windows shown."""
        out, windows = {f"ドック {d.objectName()}": d for d in self.iface.docks if d.isVisible()}, []
        for w in QApplication.topLevelWidgets():
            if w is not self.iface.window and w.isVisible() and not isinstance(w, (QMenu, QDockWidget)) and (w.windowTitle() or isinstance(w, QDialog)):
                windows.append((f"{'ファイルの窓' if isinstance(w, QFileDialog) else '窓'} {w.windowTitle()}", w.width(), w.height(), w))
        for title, _width, _height, w in sorted(windows, key=lambda x: x[:3]):
            same = sum(1 for k in out if k == title or k.startswith(title + "（"))
            out[f"{title}（{same + 1}）" if same else title] = w
        return sorted(out.items(), key=lambda x: x[0])

    def drawn(self, key: str, w) -> str:
        """The picture of a window or the map; one that changed once it stays the same (drawn again a moment later, a button fading in)."""
        now = screen.picture(w, self.pictures)
        for _ in range(8):
            if now == self.kept.get(key):
                break
            self.wait(50)
            before, now = now, screen.picture(w, self.pictures)
            if now == before:
                break
        return now

    def write(self, name: str) -> None:
        self.steps += 1
        out = [f"==== {self.steps} {name}"]
        if WAITS:
            print(f"焦点 {self.steps} {name}:", *(f"{type(w).__name__}「{w.objectName() or w.windowTitle()}」" if w is not None else "なし"
                                                for w in (QApplication.activeWindow(), QApplication.focusWidget())), flush=True)
        shown = set()
        for title, w in self.windows():
            shown.add(title)
            if isinstance(w, QFileDialog):  # (its list shows the times of the files)
                names = [os.path.basename(f) for f in w.selectedFiles()]
                lines = [f"{int(w.acceptMode())} {int(w.fileMode())} {w.directory().absolutePath()} {names} {w.nameFilters()} 「{w.selectedNameFilter()}」"]
                if self.changed(title, lines):
                    out += [f"[{title}]", *lines]
                continue
            lines = screen.lines(w)
            if self.changed(title, lines):
                out += [f"[{title}]", *("  " + line for line in lines)]
            drawn = self.drawn(f"絵 {title}", w)
            if self.changed(f"絵 {title}", drawn):
                out.append(f"[絵 {title}] {drawn}")
        for title in [k for k in self.kept if k.startswith(("ドック ", "窓 ", "ファイルの窓 ")) and k not in shown]:
            del self.kept[title]
            self.kept.pop(f"絵 {title}", None)
            out.append(f"[{title}] 閉じた")
        drawn = self.drawn("地図", self.iface.canvas)
        if self.changed("地図", drawn):
            out.append(f"[絵 地図] {drawn}")
        tool = self.iface.canvas.mapTool()
        if self.changed("道具", type(tool).__mro__[-4].__name__ if tool is not None else ""):
            out.append(f"[地図の道具] {self.kept['道具']}")
        status = self.iface.status.currentMessage()
        if self.changed("ステータスバー", status):
            out.append(f"[ステータスバー] {status}")
        clip = QApplication.clipboard().text()
        if self.changed("クリップボード", clip):
            out.append(f"[クリップボード] {short(clip, 6000)}")
        for title, lines in (("レイヤー", self.layers()), ("個人設定", self.settings()), ("保存したファイル", self.files())):
            if self.changed(title, lines):
                out += [f"[{title}]", *("  " + line for line in lines)]
        requests = self.server.take()
        if requests:
            out += ["[要求]", *("  " + line for line in requests)]
        if self.said:
            out += ["[知らせ]", *("  " + line for line in self.said)]
            self.said = []
        # (A message still up keeps QGIS from showing the same one again: taken away once written down, not after its seconds.)
        for item in self.iface.bar.items():
            if item.property("_cmp_told") and not item.findChildren(QAbstractButton):
                self.iface.bar.popWidget(item)
        self.out.write(steady_text("\n".join(out)) + "\n")
        self.out.flush()
        self.later(1)

    def layers(self) -> list:
        out = []
        for node in QgsProject.instance().layerTreeRoot().findLayers():
            layer = node.layer()
            if layer is None:
                continue
            doc = QDomDocument("qgis")
            layer.exportNamedStyle(doc)
            text = steady_text(doc.toString())
            style = digest(text)
            with open(os.path.join(self.styles, style + ".qml"), "w", encoding="utf-8") as f:
                f.write(text)
            line = f"{'●' if node.isVisible() else '○'} {layer.name()} {layer.crs().authid()} {short(layer.source(), 300)} 表示の設定 {style}"
            if layer.type() == QgsMapLayerType.VectorLayer:
                rows = sorted(short([f.attributes(), f.geometry().asWkt(6)], 4000) for f in layer.getFeatures())
                line += f" {len(rows)} 件 {digest(chr(10).join(rows))}"
            out.append(line)
        return out

    def settings(self) -> list:
        kept = QgsSettings()
        out = []
        for key in sorted(kept.allKeys()):
            if key.startswith("mikage"):
                value = kept.value(key)
                out.append(f"{key} = {digest(bytes(value)) if isinstance(value, QtCore.QByteArray) else short(str(value))}")
        return out

    def files(self) -> list:
        out = []
        for folder, _dirs, names in sorted(os.walk(self.saved)):
            for name in sorted(names):
                with open(os.path.join(folder, name), "rb") as f:
                    data = f.read()
                try:
                    text = short(data.decode("utf-8-sig"), 8000).replace("\n", "⏎")
                except UnicodeDecodeError:
                    text = f"{len(data)} バイト {digest(data)}"
                out.append(f"{os.path.relpath(os.path.join(folder, name), self.saved)}: {text}")
        return out

    def tables(self, path: str) -> list:
        """Every row kept in an SQLite file."""
        if not os.path.exists(path):
            return []
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
            db.text_factory = lambda b: b.decode("utf-8", "replace")
            names = [n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
                     if not n.startswith(("sqlite_", "rtree_", "gpkg_ogr"))]
            out = []
            for name in names:
                rows = sorted(short([digest(v) if isinstance(v, bytes) else v for v in row], 6000) for row in db.execute(f'SELECT * FROM "{name}"'))
                out += [f"{name}: {len(rows)} 行", *("  " + r for r in rows)]
        return out

    # --- what the plugin says --------------------------------------------------------------------------

    def listen(self) -> None:
        def failed(kind, value, tb, where="画面"):
            frames = [f.name for f in traceback.extract_tb(tb)][-1:]
            self.said.append(f"Python の失敗（{where}）: {kind.__name__}: {value} {frames}")
            traceback.print_exception(kind, value, tb)

        sys.excepthook = failed
        threading.excepthook = lambda a: failed(a.exc_type, a.exc_value, a.exc_traceback, "スレッド")

        def logged(message, tag, level):
            if tag.startswith("MIKAGE") or level >= Qgis.MessageLevel.Warning:
                # (How long it took differs from run to run, and what was asked within the minute, and which task QGIS lost.)
                if message.startswith("通信（"):
                    return
                lines = [re.sub(r"先読み: .*", "先読み…", re.sub(r"\d+(\.\d+)? ((ミリ)?秒|ms)", "〜秒", line)) for line in message.splitlines()
                         if not line.startswith("  ") and not re.search("秒止まった|画面が止まる|始まらないままになっていた", line)]
                if lines:
                    self.said.append(f"ログ {tag} {int(level)}: " + "⏎".join(lines))

        QgsApplication.messageLog().messageReceived.connect(logged)

        def told(_item):
            item = self.iface.bar.currentItem()
            if item is not None and not item.property("_cmp_told"):  # (told again when the one shown over it has had its seconds)
                item.setProperty("_cmp_told", True)
                self.said.append(f"上の帯 {int(item.level())}: {item.title()} {item.text()} ボタン {[label(b) for b in item.findChildren(QAbstractButton)]}")

        self.iface.bar.widgetAdded.connect(told)
        QDesktopServices.openUrl = lambda url: self.said.append(f"開く: {short(url.toString())}") or True
        import webbrowser

        webbrowser.open = lambda url, *a, **k: self.said.append(f"開く: {short(url)}") or True
        processing = types.ModuleType("processing")
        processing.execAlgorithmDialog = lambda name, *a, **k: self.said.append(f"プロセシング: {name} {short(str(a))}")
        processing.run = lambda name, *a, **k: self.said.append(f"プロセシング: {name} {short(str(a))}") or {}
        sys.modules["processing"] = processing

    # --- answering what asks ---------------------------------------------------------------------------

    def watch(self) -> None:
        """One more timer looking for questions (Qt does not fire a timer again while its own answer is going on)."""
        t = RealTimer()
        t.timeout.connect(self.answer)
        t.start(35)
        self.watchers.append(t)

    def unwatch(self) -> None:
        self.watchers.pop().stop()

    def asking(self):
        for w in QApplication.topLevelWidgets():
            try:
                if w.isVisible() and not w.property("_cmp_answering") and (isinstance(w, QMenu) or isinstance(w, QDialog) and w.isModal()):
                    return w
            except RuntimeError:
                pass
        return None

    def answer(self) -> None:
        w = self.asking()
        if w is None or len(self.watchers) > 6:
            return
        if not w.property("_cmp_up"):
            # (Answered the next time round: closed in the moment it comes up, the keyboard goes back to another place now and then.)
            w.setProperty("_cmp_up", True)
            return
        w.setProperty("_cmp_up", False)
        w.setProperty("_cmp_answering", True)
        self.watch()
        try:
            if isinstance(w, QMenu):
                self.answer_menu(w)
            else:
                self.answer_window(w)
        except RuntimeError as e:
            if "deleted" not in str(e):
                stop()
        except Exception:  # noqa: BLE001 (this tool's own failure)
            stop()
        finally:
            self.unwatch()
            try:
                w.setProperty("_cmp_answering", False)
            except RuntimeError:
                pass

    def answer_menu(self, menu) -> None:
        entries = [a for a in menu.actions() if not a.isSeparator() and a.isVisible() and a.menu() is None]
        texts = [a.text() + ("" if a.isEnabled() else "（使えない）") for a in entries]
        self.menu_seen.append(texts)
        self.said.append(f"出たメニュー: {' | '.join(texts)}")
        pick, self.menu_pick = self.menu_pick, None
        menu.close()
        if pick is not None and pick < len(entries) and entries[pick].isEnabled():
            self.said.append(f"選んだ: {entries[pick].text()}")
            entries[pick].trigger()

    def answer_window(self, w) -> None:
        title = w.windowTitle() or type(w).__name__
        times = int(w.property("_cmp_times") or 0) + 1
        w.setProperty("_cmp_times", times)
        above = self.within
        self.settle(8)
        self.write(f"{above} ▸ 問い「{title}」")
        plain = isinstance(w, (QFileDialog, QMessageBox, QInputDialog))
        if self.mode == "accept" and not plain and times == 1 and len(self.watchers) < 4:
            self.use(w, f"{above} ▸ 「{title}」", limit=25, in_window=True)
            if not w.isVisible():
                return
        if self.mode == "reject" or times > 4:
            w.reject()
        elif isinstance(w, QFileDialog):
            self.answer_file(w)
        elif isinstance(w, QInputDialog):
            if w.inputMode() == QInputDialog.InputMode.TextInput and not w.textValue():
                w.setTextValue("比べる名前")
            w.accept()
        else:
            self.accept(w)
        # (Shown until the server has answered: not asked again meanwhile.)
        self.settle(8)

    def answer_file(self, w) -> None:
        if w.acceptMode() != QFileDialog.AcceptMode.AcceptSave:
            w.reject()
            return
        self.files_saved += 1
        folder = os.path.join(self.saved, str(self.files_saved))
        os.makedirs(folder, exist_ok=True)
        name = os.path.basename((w.selectedFiles() or ["file"])[0]) or "file"
        w.setDirectory(folder)
        w.selectFile(os.path.join(folder, name))
        QDialog.accept(w)
        if w.isVisible():
            w.reject()

    def accept(self, w) -> None:
        yes = (QDialogButtonBox.ButtonRole.AcceptRole, QDialogButtonBox.ButtonRole.YesRole, QDialogButtonBox.ButtonRole.ApplyRole)
        if isinstance(w, QMessageBox):
            button = w.defaultButton() or next((b for b in w.buttons() if w.buttonRole(b) in (QMessageBox.ButtonRole.AcceptRole, QMessageBox.ButtonRole.YesRole)), None)
            button.click() if button is not None else w.accept()
            return
        for box in w.findChildren(QDialogButtonBox):
            for b in box.buttons():
                if box.buttonRole(b) in yes and alive(b):
                    b.click()
                    return
        default = next((b for b in w.findChildren(QPushButton) if b.isDefault() and alive(b)), None)
        if default is not None:
            default.click()
        if w.isVisible():
            w.reject()

    # --- using a window --------------------------------------------------------------------------------

    def use(self, root, name: str, limit: int = 80, in_window: bool = False) -> None:
        """Each control of `root` that can be used, used once; then its lists' rows, their buttons and menus."""
        self.press(root, name, limit, in_window)
        for tabs in [t for t in root.findChildren(QTabWidget) if alive(t)]:
            for i in range(tabs.count()):
                self.step(f"{name}: タブ「{tabs.tabText(i)}」", lambda: tabs.setCurrentIndex(i))
                self.press(root, f"{name}（タブ {i + 1}）", limit, in_window)
                self.fill(root, f"{name}（タブ {i + 1}）")
                self.rows(root, f"{name}（タブ {i + 1}）", in_window)
        self.fill(root, name)
        self.rows(root, name, in_window)

    def press(self, root, name: str, limit: int, in_window: bool) -> None:
        done = root.property("_cmp_pressed") or []
        buttons = [b for b in root.findChildren(QAbstractButton) if alive(b) and not isinstance(b.parent(), (QLineEdit, QAbstractSpinBox))
                   and not (b.objectName().startswith("qt_") and b.objectName() != "qt_toolbar_ext_button")]
        if in_window:
            own = {b for box in root.findChildren(QDialogButtonBox) for b in box.buttons()}
            buttons = [b for b in buttons if b not in own and not (isinstance(b, QPushButton) and b.isDefault()) and label(b) not in CLOSING]
        for b in buttons[:limit]:
            if not alive(b) or b.property("_cmp_pressed") or screen.qt_class(b) == "QgsColorButton":  # (QGIS's own: its menu crashes when used from here)
                continue
            b.setProperty("_cmp_pressed", True)
            text = f"{name}: ボタン「{label(b)}」"
            menu = b.menu() if isinstance(b, (QToolButton, QPushButton)) else None
            if menu is not None:
                menu.aboutToShow.emit()
                for action in [a for a in menu.actions() if a.isEnabled() and a.isVisible() and not a.isSeparator() and a.menu() is None]:
                    self.step(f"{text} ▸「{action.text()}」", action.trigger)
                    self.after()
                if b.popupMode() != QToolButton.ToolButtonPopupMode.MenuButtonPopup if isinstance(b, QToolButton) else True:
                    continue
            was = b.isChecked() if b.isCheckable() else None
            self.step(text, b.click)
            self.after()
            if was is not None and isinstance(b, QCheckBox) and alive(b) and b.isChecked() != was:
                self.step(f"{text} 戻す", b.click)
        del done

    def after(self) -> None:
        """After a step: a tool put on the map used there, the windows it opened used and closed."""
        tool = self.iface.canvas.mapTool()
        if tool is not self.pan and tool is not None and self.map_used < 6:
            self.map_used += 1
            self.step(f"{self.within or ''}地図をクリック（道具が入っている）", lambda: self.click_map())
            self.step("地図の道具を外す", self.put_pan)
        self.used_windows()

    def used_windows(self) -> None:
        for title, w in self.windows():
            if not title.startswith("窓 ") or w.property("_cmp_used") or w.isModal():
                continue
            w.setProperty("_cmp_used", True)
            if self.mode == "accept":
                self.use(w, title, limit=30, in_window=True)
            self.step(f"{title}: 閉じる", w.close)

    def fill(self, root, name: str) -> None:
        for combo in [c for c in root.findChildren(QComboBox) if alive(c)][:25]:
            if combo.property("_cmp_filled"):
                continue
            combo.setProperty("_cmp_filled", True)
            first, says = combo.currentIndex(), combo.objectName() or combo.toolTip().split("\n")[0][:30]
            for i in [i for i in range(min(combo.count(), 6)) if i != first]:
                if not alive(combo):
                    break
                self.step(f"{name}: 選択「{says}」→「{combo.itemText(i)}」", lambda: (combo.setCurrentIndex(i), combo.activated.emit(i)))
            if alive(combo) and combo.currentIndex() != first:
                self.step(f"{name}: 選択「{says}」を戻す", lambda: (combo.setCurrentIndex(first), combo.activated.emit(first)))
        for edit in [e for e in root.findChildren(QLineEdit) if alive(e) and not e.isReadOnly() and not isinstance(e.parent(), (QAbstractSpinBox, QComboBox))][:15]:
            if edit.property("_cmp_filled"):
                continue
            edit.setProperty("_cmp_filled", True)
            old, says = edit.text(), edit.placeholderText()[:20] or edit.toolTip().split("\n")[0][:30] or edit.objectName()

            def type_in(text, edit=edit):
                edit.setText(text)
                edit.textEdited.emit(text)
                edit.returnPressed.emit()
                edit.editingFinished.emit()

            self.step(f"{name}: 入力「{says}」に「横須賀 1」", lambda: type_in("横須賀 1"))
            if alive(edit):
                self.step(f"{name}: 入力「{says}」を戻す", lambda: type_in(old))
        for edit in [e for e in root.findChildren(QPlainTextEdit) + root.findChildren(QTextEdit) if alive(e) and not e.isReadOnly()][:5]:
            if not edit.property("_cmp_filled"):
                edit.setProperty("_cmp_filled", True)
                self.step(f"{name}: 文章「{edit.placeholderText()[:20]}」を書く", lambda: edit.setPlainText("比べる文章\n2 行目"))
        for box in [b for b in root.findChildren(QAbstractSpinBox) if alive(b) and not b.isReadOnly()][:15]:
            if box.property("_cmp_filled"):
                continue
            box.setProperty("_cmp_filled", True)
            says = box.toolTip().split("\n")[0][:30] or box.objectName()
            if isinstance(box, QDateTimeEdit):
                self.step(f"{name}: 日時「{says}」を 1 日前へ", lambda: box.setDateTime(box.dateTime().addDays(-1)))
            else:
                self.step(f"{name}: 数「{says}」を 1 つ上へ", lambda: (box.stepUp(), box.editingFinished.emit()))

    def rows(self, root, name: str, in_window: bool) -> None:
        """In each list: a row chosen, then two; the buttons usable then, each entry of the right-click menu, a double click."""
        views = [v for v in root.findChildren(QAbstractItemView) if alive(v) and not isinstance(v.parent(), QComboBox)
                 and v.model() is not None and v.model().rowCount(v.rootIndex()) > 0]
        for n, v in enumerate(views[:8]):
            if v.property("_cmp_rows"):
                continue
            v.setProperty("_cmp_rows", True)
            says = f"{name}: 一覧 {v.objectName() or n + 1}"
            for rows in ([0], [0, 1]):
                if not alive(v) or v.model() is None or v.model().rowCount(v.rootIndex()) <= rows[-1]:
                    continue
                many = v.selectionMode() in (QAbstractItemView.SelectionMode.ExtendedSelection, QAbstractItemView.SelectionMode.MultiSelection)
                if len(rows) > 1 and not many:
                    continue
                self.step(f"{says} の {len(rows)} 行を選ぶ", lambda: self.choose(v, rows))
                for b in root.findChildren(QAbstractButton):
                    if alive(b) and not isinstance(b, QCheckBox) and len(rows) == 1:
                        continue
                    if len(rows) > 1:
                        break
                self.press_enabled(root, says, rows, v, in_window)
                self.right_click(v, says, rows)
            if alive(v) and v.model() is not None and v.model().rowCount(v.rootIndex()) > 0:
                self.step(f"{says} の 1 行目をダブルクリック", lambda: v.doubleClicked.emit(v.model().index(0, 0, v.rootIndex())))
                self.after()

    def choose(self, view, rows) -> None:
        model, chosen = view.model(), view.selectionModel()
        view.clearSelection()
        for r in rows:
            index = model.index(r, 0, view.rootIndex())
            chosen.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        view.clicked.emit(model.index(rows[-1], 0, view.rootIndex()))

    def press_enabled(self, root, says: str, rows, view, in_window: bool) -> None:
        """The buttons that a chosen row makes usable (not pressed yet with one)."""
        for b in [b for b in root.findChildren(QAbstractButton) if alive(b) and b.property("_cmp_with_row") != len(rows) and not b.isCheckable()][:40]:
            if not alive(b) or isinstance(b.parent(), (QLineEdit, QAbstractSpinBox)) or b.objectName().startswith("qt_") or screen.qt_class(b) == "QgsColorButton":
                continue
            if in_window and (label(b) in CLOSING or isinstance(b.parent(), QDialogButtonBox) or isinstance(b, QPushButton) and b.isDefault()):
                continue
            if b.menu() is not None if isinstance(b, (QToolButton, QPushButton)) else False:
                continue
            b.setProperty("_cmp_with_row", len(rows))
            self.step(f"{says}・{len(rows)} 行: ボタン「{label(b)}」", b.click)
            self.after()
            if alive(view) and view.model() is not None and view.model().rowCount(view.rootIndex()) > rows[-1]:
                self.choose(view, rows)
                self.settle()

    @staticmethod
    def place_of(view, row: int) -> QPoint:
        """Where a row is drawn."""
        try:
            return view.visualRect(view.model().index(row, 0, view.rootIndex())).center()
        except RuntimeError:  # (a list made by QGIS itself keeps it to itself)
            return QPoint(8, 8)

    def right_click(self, view, says: str, rows) -> None:
        if not alive(view) or view.contextMenuPolicy() != Qt.ContextMenuPolicy.CustomContextMenu:
            return
        for pick in range(16):
            if not alive(view) or view.model() is None or view.model().rowCount(view.rootIndex()) <= rows[-1]:
                return
            self.choose(view, rows)
            self.settle()
            seen = len(self.menu_seen)
            self.menu_pick = pick
            self.step(f"{says}・{len(rows)} 行: 右クリック {pick + 1}", lambda: view.customContextMenuRequested.emit(self.place_of(view, rows[0])))
            self.menu_pick = None
            self.after()
            if len(self.menu_seen) == seen or pick + 1 >= len(self.menu_seen[seen]):
                return

    # --- the map ---------------------------------------------------------------------------------------

    def click_map(self, at=(300, 200), button=Qt.MouseButton.LeftButton) -> None:
        QTest.mouseMove(self.iface.canvas.viewport(), QPoint(*at))
        QTest.mouseClick(self.iface.canvas.viewport(), button, Qt.KeyboardModifier.NoModifier, QPoint(*at))

    def drag_map(self, at=(320, 210), to=(360, 230)) -> None:
        viewport = self.iface.canvas.viewport()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*at))
        QTest.mouseMove(viewport, QPoint(*to))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(*to))

    def put_pan(self) -> None:
        self.iface.canvas.setMapTool(self.pan)

    def image(self, name: str, when: str = "", west: float = 139.60) -> QgsRasterLayer:
        """An image of 20 km around 横須賀港, its time in its metadata, opened."""
        import numpy as np
        from osgeo import gdal, osr

        path = os.path.join(self.work, "images", name + ".tif")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        ds = gdal.GetDriverByName("GTiff").Create(path, 200, 200, 3, gdal.GDT_Byte)
        ds.SetGeoTransform((west, 0.001, 0, 35.40, 0, -0.001))
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)
        ds.SetProjection(srs.ExportToWkt())
        if when:
            ds.SetMetadataItem("ACQUISITION_START_TIME", when)
        for band in range(3):
            ds.GetRasterBand(band + 1).WriteArray((np.add.outer(np.arange(200) * (band + 1), np.arange(200)) % 251).astype(np.uint8))
        del ds
        layer = QgsRasterLayer(path, name)
        QgsProject.instance().addMapLayers([layer])
        self.iface.canvas.setLayers([x for x in reversed(list(QgsProject.instance().mapLayers().values()))])
        return layer

    def open_two(self) -> QgsRasterLayer:
        """Two images opened, the first the active layer; that one."""
        opened = []
        self.step("画像 b を開く", lambda: self.iface.setActiveLayer(self.image("b", "2026-12-21T00:30:00Z", 139.62)))
        self.step("画像 a を開く", lambda: (opened.append(self.image("a", "2026-12-20T01:00:00Z")), self.iface.setActiveLayer(opened[0])))
        return opened[0]

    # --- the lanes -------------------------------------------------------------------------------------

    def begin(self) -> None:
        spec = importlib.util.spec_from_file_location("compare_fakes", os.path.join(REPO, "mikage", "tests", "qgis_fakes.py"))
        fakes = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fakes)
        QApplication.setCursorFlashTime(0)
        self.iface = fakes.FakeIface()
        self.iface.window.resize(2200, 1000)
        # (A dock opened beside it would make the map smaller in one or two goes, its place a little different after each.)
        self.iface.canvas.setFixedSize(900, 700)
        import qgis.utils

        qgis.utils.iface = self.iface
        self.pan, self.map_used = QgsMapToolPan(self.iface.canvas), 0
        self.iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
        self.iface.canvas.setExtent(QgsRectangle(139.60, 35.20, 139.80, 35.40))
        self.put_pan()
        if self.what != "start":
            # (A profile of a person who uses MIKAGE: its keys are kept from version to version.)
            kept = QgsSettings()
            if self.world == "esri":
                kept.setValue("mikage/config_source", os.path.join(self.work, "data", "config.mock.jsonc"))
            kept.setValue("mikage/local_gpkg", os.path.join(self.work, "local.gpkg"))
            kept.setValue("mikage/firstSetupDone", True)
            kept.setValue("mikage/roles", json.dumps(ROLES))
        time.monotonic = self.since
        self.listen()
        self.watch()

        def start():
            import mikage

            self.plugin = mikage.classFactory(self.iface)
            self.plugin.initGui()

        self.step("プラグインを始める", start)
        self.step("時間がたつ", self.pass_time)

    def end(self) -> None:
        self.ending = True
        self.step("時間がたつ", self.pass_time)
        self.step("プラグインを終える", lambda: self.plugin.unload())
        self.plugin = None
        for title, path in (("サーバーの表", os.path.join(self.work, "data", "mock.sqlite")), ("この PC の記録", os.path.join(self.work, "local.gpkg"))):
            self.out.write(steady_text("\n".join([f"==== {title}", *self.tables(path)])) + "\n")
        self.out.write(f"==== おわり {self.steps} 手順\n")
        self.out.close()

    def lane_dock(self) -> None:
        image = self.open_two()
        for d in self.iface.docks:
            d.hide()
        dock = next(d for d in self.iface.docks if d.objectName() == self.what)
        self.step("ドックを開く", lambda: (dock.show(), dock.raise_()))
        self.use(dock, "ドック")
        self.step("画像を替える", lambda: (self.iface.setActiveLayer(self.image("c", "2026-12-19T01:00:00Z"))))
        self.step("画像を閉じる", lambda: QgsProject.instance().removeMapLayers([image.id()]))
        self.step("ドックを閉じる", dock.close)

    def lane_menus(self) -> None:
        self.open_two()
        for d in self.iface.docks:
            d.hide()
        self.step("ドックを閉じておく")

        def entries(action, above=""):
            if action.menu() is not None:
                for a in action.menu().actions():
                    yield from entries(a, f"{above}{action.text()} ▸ ")
            elif not action.isSeparator():
                yield above + action.text(), action

        every, third = [e for a in list(self.iface._menu_actions) for e in entries(a)], int(self.what[-1])
        for name, action in every[len(every) * (third - 1) // 3:len(every) * third // 3]:
            if any(part in NOT_RUN for part in name.split(" ▸ ")) or not action.isEnabled() or not action.isVisible() or "練習モード" in name:
                continue
            self.map_used = 0
            self.step(f"メニュー「{name}」", action.trigger)
            self.after()
            if action.isCheckable() and action.isChecked():
                self.step(f"メニュー「{name}」をもう一度", action.trigger)
        self.step("地図を右クリック", lambda: self.map_menu())

    def map_menu(self) -> None:
        menu, canvas = QMenu(), self.iface.canvas
        canvas.contextMenuAboutToShow.emit(menu, QgsMapMouseEvent(canvas, QEvent.Type.MouseButtonRelease, QPoint(300, 200), Qt.MouseButton.RightButton))
        self.said.append("地図の右クリック: " + " | ".join(a.text() for a in menu.actions()))

    def lane_tools(self) -> None:
        first = self.open_two()
        layers = [first, next(x for x in QgsProject.instance().mapLayers().values() if x.name() == "b")]
        actions = {a.text(): a for a in self.plugin.actions}
        for name in TOOLS:
            action = actions.get(name)
            if action is None or not action.isEnabled():
                self.said.append(f"道具なし: {name}")
                continue
            self.step(f"道具「{name}」を入れる", action.trigger)
            self.step(f"道具「{name}」: クリック", self.click_map)
            self.step(f"道具「{name}」: ドラッグ", self.drag_map)
            self.step(f"道具「{name}」: 右クリック", lambda: self.click_map(button=Qt.MouseButton.RightButton))
            self.step(f"道具「{name}」: 画像を替える", lambda: self.iface.setActiveLayer(layers[1]))
            self.step(f"道具「{name}」: Esc", lambda: QTest.keyClick(self.iface.canvas, Qt.Key.Key_Escape))
            if action.isChecked():
                self.step(f"道具「{name}」を外す", action.trigger)
            self.step("画像を戻す", lambda: (self.put_pan(), self.iface.setActiveLayer(layers[0])))

    # --- 観測記録 as a person records: image by image ---

    def button(self, root, text: str) -> None:
        """Presses the first usable button of `root` whose words begin with `text`."""
        found = next((b for b in root.findChildren(QAbstractButton) if alive(b) and b.text().startswith(text)), None)
        self.said.append(f"押す: {label(found) if found is not None else f'「{text}」なし'}")
        if found is not None:
            found.click()

    def at(self, lon: float, lat: float) -> tuple:
        """Where a place is on the map (pixels)."""
        p = self.iface.canvas.mapSettings().mapToPixel().transform(lon, lat)
        return round(p.x()), round(p.y())

    def write_in(self, root, example: str, text: str) -> None:
        """Types in the usable box whose example or words around it say `example`."""
        box = next((e for e in root.findChildren(QLineEdit) if alive(e) and example in e.placeholderText()), None)
        self.said.append(f"書く: 「{example}」" + ("なし" if box is None else ""))
        if box is not None:
            box.setFocus()
            box.selectAll()
            box.insert(text)

    def lane_records(self) -> None:
        self.open_two()
        dock = next(d for d in self.iface.docks if d.objectName() == "SatObsObservations")
        for d in self.iface.docks:
            d.hide()
        self.step("ドックを開く", lambda: (dock.show(), dock.raise_()))
        self.step("クリック記録を入れる", lambda: self.button(dock, "クリック記録"))

        def record(points, name, kinds, note):
            for i, place in enumerate(points):
                self.step(f"{name}: {i + 1} 点目をクリック", lambda: self.click_map(self.at(*place)))
            self.step(f"{name}: 名前を書く", lambda: self.write_in(dock, "空欄で新規", name))
            for kind in kinds:
                self.step(f"{name}: 「{kind}」を選ぶ", lambda: self.button(dock, kind))
            self.step(f"{name}: 備考を書く", lambda: self.write_in(dock, "単語集の語", note))
            self.step(f"{name}: 記録", lambda: self.button(dock, "記録（Enter）"))

        def clicks(n):
            combo = next(c for c in dock.findChildren(QComboBox) if c.count() and c.itemText(0).startswith("1 点"))
            combo.setCurrentIndex(n - 1)

        shapes = {1: [(139.65, 35.25)], 2: [(139.66, 35.27), (139.664, 35.275)], 3: [(139.68, 35.24), (139.684, 35.24), (139.682, 35.241)],
                  4: [(139.70, 35.26), (139.704, 35.262), (139.7015, 35.2625), (139.7025, 35.2595)]}
        for n, points in shapes.items():
            self.step(f"{n} 点の記録にする", lambda: clicks(n))
            record(points, f"比べる船{n}", ["船舶", "貨物船" if n % 2 else "支援船", str(n)], f"{n} 点で記録")
        self.step("航空機を記録", lambda: clicks(1))
        record([(139.72, 35.25)], "", ["航空機"], "名前なし")
        self.step("記録せずに取り消す", lambda: self.click_map(self.at(139.73, 35.28)))
        self.step("Esc", lambda: QTest.keyClick(self.iface.canvas, Qt.Key.Key_Escape))
        # The things of the images before and after (the sample's two).
        self.step("前の画像の対象物を開く", lambda: self.click_map(self.at(139.74195, 35.31198)))
        self.step("継続", lambda: self.button(dock, "継続"))
        self.step("もう 1 つを開く", lambda: self.click_map(self.at(139.752, 35.292)))
        self.step("消失", lambda: self.button(dock, "消失"))
        # One recorded: opened, changed, moved, turned.
        self.step("記録を開く", lambda: self.click_map(self.at(139.65, 35.25)))
        self.step("備考を直す", lambda: self.write_in(dock, "単語集の語", "直した"))
        self.step("更新", lambda: self.button(dock, "更新（Enter）"))
        self.step("記録を動かす", lambda: self.drag_map(self.at(139.65, 35.25), self.at(139.655, 35.255)))
        table = max((v for v in dock.findChildren(QAbstractItemView) if alive(v) and v.model() is not None), key=lambda v: v.model().rowCount())
        self.step("地図で Enter", lambda: QTest.keyClick(self.iface.canvas, Qt.Key.Key_Return))
        for key in ("R", "R", "L", "M", "M", "K", "Backspace", "K", "S", "S", "G", "Plus", "Minus", "G", "H", "H", "N", "1", "Escape", "PageDown", "PageUp"):
            self.step(f"ドックでキー {key}", lambda: (table.setFocus(), QTest.keyClick(table, getattr(Qt.Key, f"Key_{key}"))))
        for mode in ("S", "G"):
            self.step(f"見本を選んで {mode}", lambda: (self.choose(table, [0]), table.setFocus(), QTest.keyClick(table, getattr(Qt.Key, f"Key_{mode}"))))
            for i, place in enumerate([(139.61, 35.21), (139.62, 35.22)]):
                self.step(f"{mode}: 地図 {i + 1} 点目", lambda: self.click_map(self.at(*place)))
            self.step(f"{mode}: Enter", lambda: QTest.keyClick(self.iface.canvas, Qt.Key.Key_Return))
            self.step(f"{mode}: 1 つ取り消し", lambda: (table.setFocus(), QTest.keyClick(table, Qt.Key.Key_Backspace)))
            self.step(f"{mode}: Esc", lambda: (table.setFocus(), QTest.keyClick(table, Qt.Key.Key_Escape)))
        self.step("不可範囲を入れる", lambda: self.button(dock, "不可範囲"))
        for i, place in enumerate([(139.76, 35.22), (139.78, 35.22), (139.78, 35.24), (139.76, 35.22)]):
            self.step(f"不可範囲: 頂点 {i + 1}", lambda: self.click_map(self.at(*place)))
        self.step("不可範囲を外す", lambda: self.button(dock, "不可範囲"))
        for text in ("▶", "すべて継続", "自動位置補正", "◀", "▶", "すべて消失", "◀"):
            self.step(f"「{text}」", lambda: self.button(dock, text))
            self.after()
        for rows in ([0], [1, 2], [0, 1, 2, 3]):
            self.step(f"{len(rows)} 行を選ぶ", lambda: self.choose(table, rows))
            self.right_click(table, "一覧", rows)
            self.after()
        self.step("1 行を選ぶ", lambda: self.choose(table, [0]))
        self.step("Delete で消す", lambda: QTest.keyClick(table, Qt.Key.Key_Delete))
        self.step("上の帯のボタン（元に戻す）", lambda: [b.click() for b in self.iface.bar.findChildren(QAbstractButton) if alive(b) and "戻す" in b.text()])
        store = next((c for c in dock.findChildren(QComboBox) if c.isVisible() and "ローカル" in [c.itemText(i) for i in range(c.count())]), None)
        if store is not None:
            self.step("保存先をローカルに", lambda: (store.setCurrentText("ローカル"), store.activated.emit(store.currentIndex())))
            record([(139.65, 35.25)], "ローカルの船", ["船舶"], "この PC だけ")
            self.step("保存先を戻す", lambda: (store.setCurrentIndex(0), store.activated.emit(0)))
        self.step("画像 b を選ぶ", lambda: self.iface.setActiveLayer(next(x for x in QgsProject.instance().mapLayers().values() if x.name() == "b")))
        self.step("ほかの画像を開く", lambda: self.iface.setActiveLayer(self.image("c", "2026-12-19T01:00:00Z")))
        self.step("プロジェクトを新しくする", lambda: self.iface.newProject())

    def lane_start(self) -> None:
        self.used_windows()

    def go(self) -> None:
        self.begin()
        {"menus1": self.lane_menus, "menus2": self.lane_menus, "menus3": self.lane_menus, "tools": self.lane_tools,
         "records": self.lane_records, "start": self.lane_start}.get(self.what, self.lane_dock)()
        self.end()


def main() -> int:
    lane, work, port, out = sys.argv[1:5]
    run = Run(lane, work, port, out)
    started = time.monotonic()
    run.go()
    print(f"{lane}: {run.steps} 手順 {time.monotonic() - started:.0f} 秒"
          + (f"（落ち着くのを待ちきれなかった手順 {run.unsettled}）" if run.unsettled else ""), run.waited or "", flush=True)
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    # (QGIS's own end can wait for its threads: what matters is written.)
    os._exit(code)
