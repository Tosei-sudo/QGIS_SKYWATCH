"""
Two versions of MIKAGE compared by what they do: both are started in QGIS (no screen) on the same sample data, used by
the same steps (drive.py), and everything that comes of each step is compared: the screens, the questions, the
messages, the requests sent, the rows kept, the files saved. A refactoring changes none of it.

    /usr/bin/python3 scripts/compare_versions/compare.py                          # main (origin/main) and the files as they are now
    /usr/bin/python3 scripts/compare_versions/compare.py --old 6153a35 --new HEAD
    /usr/bin/python3 scripts/compare_versions/compare.py --only SatObsObservations --only records
    /usr/bin/python3 scripts/compare_versions/compare.py --same                   # the old version with itself: is the comparison steady?

Linux only (README.md): each run has its own network, folders and process numbers (unshare), so runs side by side do not meet, and both
versions see the same paths, ports, process numbers and time. The results: <--out>/report.txt, each lane's texts and pictures.
"""
from __future__ import annotations

import argparse
import difflib
import fcntl
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import NamedTuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TOOLS = os.path.relpath(HERE, REPO)
sys.path.insert(0, HERE)

from lanes import LANES  # noqa: E402

#: Where every run finds its files, whichever version it is (each run has its own folders there).
STAGE = "/tmp/compare_versions"
#: The time every run begins at: 2026-12-21 10:00 in 日本時間 (clock.c), in seconds since 1970.
BEGINS = 1797814800
PORT = "8765"
#: The time a run may take (seconds).
MOST = 600


# --- one run (inside its own network and folders) ------------------------------------------------------------


def _lo_up() -> None:
    """The run's own 127.0.0.1 (a new network has it down)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        name = struct.pack("16sh", b"lo", 0x1 | 0x40)  # IFF_UP | IFF_RUNNING
        fcntl.ioctl(s, 0x8914, name)  # SIOCSIFFLAGS


def inside(lane: str, tree: str, server_tree: str, tools_tree: str, own: str, out: str) -> int:
    """A run: the tools, the version and the work folder put where every run has them, the server, then drive.py."""
    _lo_up()
    for source, target in ((own, "work"), (tree, "version"), (server_tree, "server"), (tools_tree, "tools")):
        subprocess.run(["mount", "--bind", source, os.path.join(STAGE, target)], check=True)
    work, tools = os.path.join(STAGE, "work"), os.path.join(STAGE, "tools", TOOLS)
    for name in ("data", "home", "profile", "tmp"):
        os.makedirs(os.path.join(work, name), exist_ok=True)
    clock = os.path.join(work, "clock")
    with open(clock, "wb") as f:
        f.write(struct.pack("=qq", BEGINS * 10 ** 9, 0))
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy") and not k.startswith(("MIKAGE", "PYTEST", "XDG"))}
    env.update(TZ="Asia/Tokyo", CLOCK_FILE=clock, LD_PRELOAD=os.path.join(STAGE, "clock.so"), QT_QPA_PLATFORM="offscreen",
               HOME=os.path.join(work, "home"), TMPDIR=os.path.join(work, "tmp"), USER="tester", USERNAME="tester", LOGNAME="tester",
               QGIS_CUSTOM_CONFIG_PATH=os.path.join(work, "profile"), PYTHONHASHSEED="0", QT_HASH_SEED="0", PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    requests = os.path.join(work, "requests.jsonl")
    with open(out + ".server.log", "w", encoding="utf-8") as log:
        server = subprocess.Popen([sys.executable, os.path.join(tools, "serve.py"), PORT, os.path.join(work, "data"), requests],
                                  env={**env, "PYTHONPATH": os.path.join(STAGE, "server")}, cwd=work, stdout=log, stderr=log)
    try:
        for _ in range(300):
            if os.path.exists(requests) and os.path.getsize(requests):
                break
            if server.poll() is not None:
                print(f"{lane}: 模擬サーバーが始まらない（{out}.server.log）")
                return 1
            time.sleep(0.1)
        with open(out + ".log", "w", encoding="utf-8") as log:
            try:
                return subprocess.run([sys.executable, *os.environ.get("COMPARE_PYTHON_ARGS", "").split(), os.path.join(tools, "drive.py"), lane, work, PORT, out],
                                      env={**env, "PYTHONPATH": os.path.join(STAGE, "version")}, cwd=work, stdout=log, stderr=log, timeout=MOST).returncode
            except subprocess.TimeoutExpired:
                log.write(f"\n{MOST} 秒で終わらない\n")
                return 1
    finally:
        server.send_signal(signal.SIGTERM)


def run(lane: str, tree: str, server_tree: str, tools_tree: str, out: str) -> int:
    """`inside` in a network and folders of its own."""
    own = tempfile.mkdtemp(prefix="run-", dir=os.path.dirname(os.path.dirname(out)))
    try:
        return subprocess.run(["unshare", "--map-root-user", "--mount", "--net", "--pid", "--fork", "--mount-proc", "--kill-child", sys.executable,
                               os.path.join(tools_tree, TOOLS, "compare.py"), "--inside", lane, tree, server_tree, tools_tree, own, out]).returncode
    finally:
        shutil.rmtree(own, ignore_errors=True)


def tools(folder: str) -> str:
    """These tools as they are now, put in `folder` (they can be edited while a comparison goes on)."""
    shutil.copytree(HERE, os.path.join(folder, TOOLS), ignore=shutil.ignore_patterns("__pycache__"))
    fakes = os.path.join("mikage", "tests", "qgis_fakes.py")
    os.makedirs(os.path.join(folder, os.path.dirname(fakes)))
    shutil.copyfile(os.path.join(REPO, fakes), os.path.join(folder, fakes))
    return folder


# --- the versions --------------------------------------------------------------------------------------------


def version(name: str, folder: str) -> str:
    """The files of a version (a commit, branch or tag; "" for the files as they are now) put in `folder`; what it is, in words."""
    os.makedirs(folder)
    if name:
        commit = subprocess.run(["git", "-C", REPO, "rev-parse", "--short", name + "^{commit}"], check=True, capture_output=True, text=True).stdout.strip()
        with tempfile.TemporaryFile() as f:
            subprocess.run(["git", "-C", REPO, "archive", commit, "mikage"], check=True, stdout=f)
            f.seek(0)
            with tarfile.open(fileobj=f) as tar:
                tar.extractall(folder, filter="data")
        return f"{name}（{commit}）"
    names = subprocess.run(["git", "-C", REPO, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "mikage"], check=True, capture_output=True).stdout
    for path in names.decode("utf-8").split("\0"):
        if path and os.path.exists(os.path.join(REPO, path)):
            os.makedirs(os.path.dirname(os.path.join(folder, path)), exist_ok=True)
            shutil.copyfile(os.path.join(REPO, path), os.path.join(folder, path))
    return "いまのファイル"


# --- the comparison ------------------------------------------------------------------------------------------


class Step(NamedTuple):
    #: Without its number.
    name: str
    #: What was written down, but for the pictures.
    lines: list
    #: What each window and the map look like after it: {its title: the name of its picture}.
    pictures: dict


PICTURE = re.compile(r"\[絵 (.*)\] (\w+)$")


def steps_of(path: str) -> list:
    """A lane's text as its steps."""
    out: list = []
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f.read().splitlines():
            if line.startswith("==== "):
                out.append(Step(re.sub(r"^==== \d+ ", "==== ", line), [], dict(out[-1].pictures) if out else {}))
            elif out and (drawn := PICTURE.match(line)):
                out[-1].pictures[drawn[1]] = drawn[2]
            elif out:
                out[-1].lines.append(line)
                if line.endswith("] 閉じた"):
                    out[-1].pictures.pop(line[1:-len("] 閉じた")], None)
    return out


def looks_the_same(a: str, b: str) -> bool:
    """
    Whether nobody sees a difference between two pictures: the same size, no more than 1 in 200 of the pixels another
    shade by a hair, and no more than 3 by more than that. (The edges of a letter on the map come out a few shades of
    255 another way now and then, a single pixel of it even black for white.)
    """
    from qgis.PyQt.QtGui import QImage

    images = [QImage(path).convertToFormat(QImage.Format.Format_ARGB32) for path in (a, b)]
    if images[0].isNull() or images[0].size() != images[1].size():
        return False
    pixels = []
    for image in images:
        bits = image.constBits()
        bits.setsize(image.sizeInBytes())
        pixels.append(np.frombuffer(bytes(bits), np.uint8).reshape(-1, 4).astype(np.int16))
    off = np.abs(pixels[0] - pixels[1]).max(axis=1)
    return bool(np.count_nonzero(off > 40) <= 3 and np.count_nonzero(off) * 200 <= off.size)


def differences(old: list, new: list, same_picture) -> list:
    """The steps that differ, as text: those of one version alone, then the lines and pictures that differ in the steps of both."""
    out, told = [], set()
    matcher = difflib.SequenceMatcher(a=[s.name for s in old], b=[s.name for s in new], autojunk=False)
    for kind, a, b, c, d in matcher.get_opcodes():
        if kind != "equal":
            out += [f"- 前だけの手順 {s.name}" for s in old[a:b]] + [f"+ 後だけの手順 {s.name}" for s in new[c:d]]
            continue
        for (name, before, drawn), (_, after, drawn_after) in zip(old[a:b], new[c:d]):
            lines = [line for line in difflib.unified_diff(before, after, lineterm="", n=0) if not line.startswith(("---", "+++", "@@"))] if before != after else []
            for title in sorted(drawn.keys() & drawn_after.keys()):
                pair = (title, drawn[title], drawn_after[title])
                if pair[1] != pair[2] and pair not in told and not same_picture(*pair[1:]):
                    lines.append(f"絵がちがう: {title}  old/pictures/{pair[1]}.png  new/pictures/{pair[2]}.png")
                told.add(pair)
            if lines:
                out.append(name + "\n" + "\n".join("    " + line[:400] for line in lines[:40]) + (f"\n    …ほか {len(lines) - 40} 行" if len(lines) > 40 else ""))
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="MIKAGE の 2 つの版に同じ操作を流して、画面・要求・保存内容を比べる")
    parser.add_argument("--old", default="origin/main", help="前の版（コミット・ブランチ。既定 origin/main）")
    parser.add_argument("--new", default="", help="後の版（既定: いまのファイル）")
    parser.add_argument("--same", action="store_true", help="前の版どうしを比べる（この道具がゆれないことの確認）")
    parser.add_argument("--only", action="append", default=[], metavar="名前", help="この名前を含む流れだけ。複数可")
    parser.add_argument("--list", action="store_true", help="流れの一覧")
    parser.add_argument("--steps", type=int, default=300, help="1 つの流れの手順の上限（既定 300）")
    parser.add_argument("--jobs", type=int, default=(os.cpu_count() or 1) * 3, help="同時に動かす数（既定 CPU の数の 3 倍。ほとんどは待つ時間）")
    parser.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "compare_versions_out"), help="結果のフォルダ")
    parser.add_argument("--report", action="store_true", help="動かさずに、--out に残っている結果をもう一度比べる")
    a = parser.parse_args(argv)
    lanes = [lane for lane in LANES if not a.only or any(o in lane for o in a.only)]
    if a.list or not lanes:
        print("\n".join(LANES))
        return 0 if a.list else 2

    if subprocess.run([sys.executable, "-c", "import qgis.core"], capture_output=True).returncode:
        print(f"この Python（{sys.executable}）では QGIS を読めない。QGIS の Python で動かす（Ubuntu では /usr/bin/python3）")
        return 2
    said = os.path.join(a.out, "versions.txt")
    if a.report:
        with open(said, encoding="utf-8") as f:
            return report(lanes, a.out, f.read().strip(), lambda lane: None)
    shutil.rmtree(a.out, ignore_errors=True)
    for folder in (*(os.path.join(STAGE, n) for n in ("work", "version", "server", "tools")), os.path.join(a.out, "old"), os.path.join(a.out, "new")):
        os.makedirs(folder, exist_ok=True)
    subprocess.run(["gcc", "-shared", "-fPIC", "-O2", "-o", os.path.join(STAGE, "clock.so"), os.path.join(HERE, "clock.c"), "-ldl"], check=True)
    os.environ["COMPARE_STEPS"] = str(a.steps)
    trees, kit = {k: os.path.join(a.out, "version-" + k) for k in ("old", "new")}, tools(os.path.join(a.out, "tools"))
    names = f"前 {version(a.old, trees['old'])}\n後 {version(a.old if a.same else a.new, trees['new'])}"
    with open(said, "w", encoding="utf-8") as f:
        f.write(names)
    with ThreadPoolExecutor(a.jobs) as pool:
        runs = {lane: [pool.submit(run, lane, trees[side], trees["old"], kit, text_of(a.out, side, lane)) for side in ("old", "new")] for lane in lanes}
        return report(lanes, a.out, names, lambda lane: [r.result() for r in runs[lane]])


def text_of(out: str, side: str, lane: str) -> str:
    return os.path.join(out, side, lane.replace(":", "-") + ".txt")


def report(lanes: list, folder: str, names: str, wait) -> int:
    """Each lane's two texts compared once they are there (`wait`), told and written in report.txt; 1 when one differs."""
    @lru_cache(None)
    def same_picture(before: str, after: str) -> bool:
        return looks_the_same(*(os.path.join(folder, side, "pictures", name + ".png") for side, name in (("old", before), ("new", after))))

    print(f"{names}\n流れ {len(lanes)}", flush=True)
    written, total, bad = [names], 0, 0
    for lane in lanes:
        wait(lane)
        steps = [steps_of(text_of(folder, side, lane)) for side in ("old", "new")]
        found = differences(*steps, same_picture)
        stopped = [side for side, s in zip(("old", "new"), steps) if not s or not s[-1].name.startswith("==== おわり")]
        total += len(steps[1])
        bad += bool(found or stopped)
        line = (f"{'違いあり' if found else '途中で止まった' if stopped else '同じ'}  {lane}  {len(steps[0])} / {len(steps[1])} 手順"
                + (f"  違う手順 {len(found)}" if found else "")
                + (f"  途中で止まった: {'・'.join(text_of(folder, side, lane) + '.log' for side in stopped)}" if stopped else ""))
        print(line, flush=True)
        written += ["", "#" * 100, line, *found]
    line = f"流れ {len(lanes)}・手順 {total}: " + ("違いなし" if not bad else f"違いのある流れ {bad}")
    print(line)
    with open(os.path.join(folder, "report.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(written + ["", line]) + "\n")
    print(f"くわしく: {os.path.join(folder, 'report.txt')}（絵は old/pictures・new/pictures）")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(inside(*sys.argv[2:]) if sys.argv[1:2] == ["--inside"] else main())
