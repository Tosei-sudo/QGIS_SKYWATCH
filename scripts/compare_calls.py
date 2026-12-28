"""
Calls the same functions of two versions of MIKAGE with the same inputs, and shows every answer that differs. For a
function that was only put in order (cut into steps, moved out of a long one): what it answers must be the same.

    python3 scripts/compare_calls.py core.text_request:request_draft core.plan.sight_data:load_buildings
    python3 scripts/compare_calls.py --old 6153a35 --cases 5000 core.request.adoption:match_answers

The inputs are what the tests give the function in the old version, written down as they run (the test files that name
the function's module; `--tests` for others), and changes of them: a value left out, emptied, of another type, or one
seen elsewhere, up to three at once, from seeds. An answer is what the function returns or raises, and what it left
changed in its arguments. For each function: how many of the inputs, how many answers were different from each other,
and how much of the old function's lines the inputs went through (a line never reached was not compared).

The old version is asked twice first: a function that answers otherwise the second time (it reads the clock, a file)
is said to be unsteady, not compared. The exit code is 1 when an answer differs or a function was not compared.

Not for what needs QGIS or a screen (scripts/compare_versions), nor for the importers (scripts/compare_imports.py).
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import datetime
import glob
import hashlib
import importlib
import inspect
import io
import marshal
import os
import pickle
import random
import re
import resource
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import zlib
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: Inputs of the tests kept for one function, its calls looked at for them, and the seconds one call may take.
KEPT, LOOKED_AT, SECONDS = 400, 5000, 5
#: An answer's part longer than this many characters is told by its beginning and its digest.
LONG = 20_000
#: The memory one version may take (a changed input can ask for a list of a billion): beyond it, a call is a MemoryError.
MEMORY = 4 << 30
#: The numbers that are where an object is in memory (`id()` as a key), and the moment the functions are called at.
AT, NOW = (0x500000000000, 0x800000000000), 1_800_000_000.0
HERE = os.path.abspath(__file__)


# ---- one version (this file run again inside it)

def found(where: str):
    """(what holds it, its name, the function) of `module:function` or `module:Class.method`."""
    module, _, name = where.partition(":")
    holder = importlib.import_module("mikage." + module)
    *above, last = name.split(".")
    for part in above:
        holder = getattr(holder, part)
    return holder, last, inspect.getattr_static(holder, last)


class Keeps(pickle.Pickler):
    """Pickles functions made inside others too (a test's stand-in for a server), with what they hold."""

    def reducer_override(self, value):
        if isinstance(value, types.FunctionType) and ("<locals>" in value.__qualname__ or value.__name__ == "<lambda>"):
            held = tuple(c.cell_contents for c in value.__closure__ or ())
            return function_again, (marshal.dumps(value.__code__), value.__module__, value.__name__, value.__defaults__, value.__kwdefaults__, held)
        if type(value).__name__ == "Satrec":
            return orbit_again, _export_tle(value)
        return NotImplemented


def _export_tle(satrec) -> tuple:
    from sgp4.exporter import export_tle
    return export_tle(satrec)


def orbit_again(line1: str, line2: str):
    from sgp4.api import Satrec
    return Satrec.twoline2rv(line1, line2)


def function_again(code: bytes, module: str, name: str, defaults, keyword_defaults, held: tuple):
    made = types.FunctionType(marshal.loads(code), vars(importlib.import_module(module)), name, defaults, tuple(types.CellType(x) for x in held))
    made.__kwdefaults__ = keyword_defaults
    return made


def kept_as(value) -> bytes:
    out = io.BytesIO()
    Keeps(out, protocol=5).dump(value)
    return out.getvalue()


def record(out: str, wheres: list) -> None:
    """As a pytest plugin's work: the functions write down what they are called with (each input once)."""
    seen: dict = {w: {} for w in wheres}
    lost: dict = {w: {} for w in wheres}
    calls = dict.fromkeys(wheres, 0)

    def writes(where, function):
        def called(*args, **kwargs):
            calls[where] += 1
            if len(seen[where]) < KEPT and calls[where] <= LOOKED_AT:
                try:
                    kept = kept_as((args, kwargs))
                    seen[where].setdefault(hashlib.sha1(kept).digest(), kept)
                except Exception as error:  # noqa: BLE001 (a lock, a lambda, a connection: said, not compared)
                    why = f"{type(error).__name__}: {error}"[:120]
                    lost[where][why] = lost[where].get(why, 0) + 1
            return function(*args, **kwargs)
        called.__wrapped__, called.__name__, called.__qualname__, called.__module__ = function, function.__name__, function.__qualname__, function.__module__
        return called

    for where in wheres:
        holder, name, raw = found(where)
        plain = raw.__func__ if isinstance(raw, (staticmethod, classmethod)) else raw
        new = writes(where, plain)
        setattr(holder, name, type(raw)(new) if isinstance(raw, (staticmethod, classmethod)) else new)
        for m in [m for n, m in list(sys.modules.items()) if n.startswith("mikage") and m is not None]:
            for key, value in list(vars(m).items()):
                if value is plain:
                    setattr(m, key, new)

    def write() -> None:
        name = os.path.join(out, f"calls-{os.getpid()}.pickle")
        with open(name, "wb") as f:
            pickle.dump(({w: list(c.values()) for w, c in seen.items()}, lost), f)
    return write


def pytest_sessionstart(session) -> None:  # (this file as the plugin `compare_calls`)
    if os.environ.get("COMPARE_CALLS"):
        session.config.compare_calls = record(os.environ["COMPARE_OUT"], os.environ["COMPARE_CALLS"].split())


def pytest_sessionfinish(session) -> None:
    write = getattr(session.config, "compare_calls", None)
    if write is not None:
        write()


def told(value) -> str:
    """A value as text that is the same for the same value in either version (an object by its class's name and what it has)."""
    return _told(value, 0, (), {})


def _told(value, deep: int, over: tuple, kept: dict) -> str:
    if type(value) is int and AT[0] < value < AT[1]:
        return "id"
    if value is None or isinstance(value, (bool, int, float, str, bytes, complex)):
        return repr(value)
    if deep > 40 or id(value) in over:
        return "…"
    if id(value) not in kept:
        text = _inside(value, deep, (*over, id(value)), kept)
        # (Short, and once for each object: a list that is in itself many times over is told in a moment.)
        kept[id(value)] = value, text if len(text) <= LONG else f"{text[:LONG // 10]}…{len(text)}:{hashlib.sha1(text.encode('utf-8', 'surrogatepass')).hexdigest()}"
    return kept[id(value)][1]


def _inside(value, deep: int, over: tuple, kept: dict) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_told(k, deep + 1, over, kept)}: {_told(v, deep + 1, over, kept)}" for k, v in value.items()) + "}"
    if isinstance(value, (set, frozenset)):
        return type(value).__name__ + "{" + ", ".join(sorted(_told(v, deep + 1, over, kept) for v in value)) + "}"
    if isinstance(value, (list, tuple)):
        return type(value).__name__ + "(" + ", ".join(_told(v, deep + 1, over, kept) for v in value) + ")"
    if isinstance(value, (datetime.date, datetime.time, datetime.timedelta, datetime.tzinfo)):
        return repr(value)
    if isinstance(value, BaseException):
        return f"{type(value).__name__}: {re.sub(r'0x[0-9a-f]+', '0x', str(value))} {_told(vars(value), deep + 1, over, kept)}"
    if inspect.isroutine(value) or isinstance(value, type) or inspect.ismodule(value):
        return getattr(value, "__name__", type(value).__name__)
    if inspect.isgenerator(value):
        return "generator" + _told(list(value), deep + 1, over, kept)
    if type(value).__module__ == "numpy":
        import numpy as np
        a = np.asarray(value)
        return f"{a.dtype}{a.shape}{hashlib.sha1(a.tobytes()).hexdigest() if a.size > 50 else a.tolist()}"
    has = dict(getattr(value, "__dict__", {}))
    for c in type(value).__mro__:
        for s in [c.__dict__.get("__slots__", ())] if isinstance(c.__dict__.get("__slots__", ()), str) else c.__dict__.get("__slots__", ()):
            if hasattr(value, s) and s != "__weakref__":
                has[s] = getattr(value, s)
    if not has and type(value).__repr__ is not object.__repr__:
        return re.sub(r"0x[0-9a-f]+", "0x", repr(value))
    return type(value).__name__ + _told({k: has[k] for k in sorted(has)}, deep + 1, over, kept)


def spots(value, way: tuple = (), deep: int = 0):
    """Every place in a value that can be changed: (the way to it, what is there)."""
    if deep > 8:
        return
    inside: list = []
    if isinstance(value, dict):
        inside = [(("item", k), v) for k, v in value.items()]
    elif isinstance(value, (list, tuple)):
        inside = [(("item", i), v) for i, v in enumerate(value)][:200]
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        inside = [(("field", f.name), getattr(value, f.name, None)) for f in dataclasses.fields(value)]
    for step, v in inside:
        yield (*way, step), v
        yield from spots(v, (*way, step), deep + 1)


GONE = object()


def put(value, way: tuple, new):
    """`value` with another thing at a place (a copy of what is on the way), GONE: with nothing there."""
    (how, key), *rest = way
    if how == "field":
        made = copy.copy(value)
        old = getattr(value, key)
        object.__setattr__(made, key, put(old, tuple(rest), new) if rest else (None if new is GONE else new))
        return made
    made = dict(value) if isinstance(value, dict) else list(value)
    if rest:
        made[key] = put(value[key], tuple(rest), new)
    elif new is GONE:
        del made[key]
    else:
        made[key] = new
    if isinstance(value, dict) and type(value) is not dict:
        return type(value)(made)
    return tuple(made) if type(value) is tuple else made if not isinstance(value, tuple) else type(value)(*made)


def changed(rng: random.Random, case, words: list):
    """An input with one to three of its values changed."""
    for _ in range(rng.choice((1, 1, 2, 3))):
        places = list(spots(case[0], (("item", 0),))) + list(spots(case[1], (("item", 1),)))
        places = [p for p in places if len(p[0]) > 1]
        if not places:
            break
        way, now = rng.choice(places)
        kind = rng.randrange(8)
        if isinstance(now, bool):
            new = not now
        elif kind == 0 and way[-1][0] == "item" and len(way) > 2:
            new = GONE
        elif kind == 1:
            new = None
        elif isinstance(now, (int, float)) and kind < 5:
            new = rng.choice((0, -now, now + 1, now - 1, now * 2, now / 2, now * 10, 1e9, float(now)))
        elif isinstance(now, str) and kind < 5:
            new = rng.choice(("", now + "x", now[:-1], now.upper(), " " + now + " ", now[::-1]) if rng.random() < 0.4 else (rng.choice(words) if words else "",))
        elif isinstance(now, list) and kind < 6 and now:
            new = rng.choice((now[::-1], now[:-1], now + now[:1], [], now[1:]))
        elif isinstance(now, dict) and kind < 5 and now:
            new = dict(list(now.items())[::-1]) if kind == 2 else {}
        else:
            others = [v for _w, v in places if type(v) is type(now)]
            new = rng.choice(others) if others and rng.random() < 0.7 else rng.choice(("", 0, "x", [], {}, None, 1.5, True))
        case = put(case, way, new)
    return case


def cases_of(folder: str, count: str, *wheres: str) -> None:
    """The inputs (in the old version): what the tests gave, then changes of them until there are `count`."""
    seen: dict = {w: {} for w in wheres}
    lost: dict = {w: {} for w in wheres}
    for path in sorted(glob.glob(os.path.join(folder, "calls-*.pickle"))):
        with open(path, "rb") as f:
            calls, not_kept = pickle.load(f)
        for w in wheres:
            seen[w].update((hashlib.sha1(c).hexdigest(), c) for c in calls[w])
            for why, n in not_kept[w].items():
                lost[w][why] = lost[w].get(why, 0) + n
    for w in wheres:
        given = [pickle.loads(seen[w][k]) for k in sorted(seen[w])]
        words = sorted({v for case in given[:200] for _way, v in [*spots(case[0]), *spots(case[1])] if isinstance(v, str)})[:3000]
        rng, out = random.Random(w), [kept_as(c) for c in given]
        tries = 0
        while given and len(out) < int(count) and tries < int(count) * 3:
            tries += 1
            try:
                out.append(kept_as(changed(rng, rng.choice(given), words)))
            except Exception:  # noqa: BLE001 (a change its class does not take)
                continue
        with open(os.path.join(folder, name_of(w) + ".cases"), "wb") as f:
            pickle.dump((out, len(given), lost[w]), f)


def name_of(where: str) -> str:
    return re.sub(r"\W", "_", where)


class TooLong(BaseException):
    pass


def answers(folder: str, where: str, out: str) -> None:
    """What this version's function answers to each input, and the lines of it (by their text) that ran."""
    holder, name, raw = found(where)
    function = getattr(holder, name)
    if not isinstance(raw, (staticmethod, classmethod)) and inspect.isclass(holder):
        function = raw
    plain = raw.__func__ if isinstance(raw, (staticmethod, classmethod)) else raw
    codes, todo = set(), [plain.__code__]
    while todo:
        code = todo.pop()
        codes.add(code)
        todo += [c for c in code.co_consts if inspect.iscode(c)]
    lines = {(c, n) for c in codes for _a, _b, n in c.co_lines() if n is not None and n != c.co_firstlineno}
    ran: set = set()
    watch = sys.monitoring
    watch.use_tool_id(3, "compare_calls")
    watch.register_callback(3, watch.events.LINE, lambda code, line: (ran.add((code, line)), watch.DISABLE)[1])
    for code in codes:
        watch.set_local_events(3, code, watch.events.LINE)

    def late(_n, _f):
        raise TooLong
    signal.signal(signal.SIGALRM, late)
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    time.time, time.time_ns = lambda: NOW, lambda: int(NOW * 1e9)
    with open(os.path.join(folder, name_of(where) + ".cases"), "rb") as f:
        cases, _given, _lost = pickle.load(f)
    told_all = []
    for i, case in enumerate(cases):
        args, kwargs = pickle.loads(case)
        random.seed(i)
        signal.alarm(SECONDS)
        try:
            try:
                said = "→ " + told(function(*args, **kwargs))
            except (TooLong, MemoryError):
                raise
            except Exception as error:  # noqa: BLE001 (raising is an answer too)
                said = "! " + told(error)
            said += "\n引数 " + told((args, kwargs))
        except (TooLong, MemoryError):
            # (It never ends, as a list it adds to while going through it: how far it came is not told.)
            said = "終わらない"
        finally:
            signal.alarm(0)
        # (Packed: a table of all the systems is some MB of text, asked thousands of times.)
        told_all.append(zlib.compress(said.encode("utf-8", "surrogatepass"), 1))
        del args, kwargs
    with open(out, "wb") as f:
        pickle.dump((told_all, len({n for _c, n in ran & lines}), len({n for _c, n in lines}), sorted({n for _c, n in lines - ran})), f)


# ---- both

def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", ROOT, *args], check=True, stdout=subprocess.PIPE).stdout


def version(ref: str, folder: str) -> str:
    """A version's files in a folder of their own ('' the files here)."""
    if not ref:
        return ROOT
    with tarfile.open(fileobj=io.BytesIO(git("archive", ref))) as t:
        t.extractall(folder, filter="data")
    return folder


def inside(tree: str, *args: str, env=None) -> subprocess.CompletedProcess:
    code = f"import sys; sys.path[:0] = {[tree, os.path.dirname(HERE)]!r}; import compare_calls; compare_calls.{args[0]}(*{list(args[1:])!r})"
    return subprocess.run([sys.executable, "-P", "-c", code], cwd=tree, env={**os.environ, "PYTHONHASHSEED": "0", "QT_QPA_PLATFORM": "offscreen", **(env or {})},
                          capture_output=True, text=True)


def read(answer: bytes) -> str:
    return zlib.decompress(answer).decode("utf-8", "surrogatepass")


def test_files(tree: str, wheres: list) -> list:
    """The tests that name the functions' modules."""
    names = {w.split(":")[0].split(".")[-1] for w in wheres} | {w.split(":")[1].split(".")[-1] for w in wheres}
    says = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b")
    files = sorted(glob.glob(os.path.join(tree, "mikage/tests/test_*.py")))
    return [os.path.relpath(f, tree) for f in files if not os.path.basename(f).startswith("test_qgis_") and says.search(open(f, encoding="utf-8").read())]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("functions", nargs="+", metavar="module:function")
    parser.add_argument("--old", default="origin/main")
    parser.add_argument("--new", default="", help="（なければ、いまのファイル）")
    parser.add_argument("--cases", type=int, default=2000)
    parser.add_argument("--show", type=int, default=2, help="differing answers shown of each")
    parser.add_argument("--tests", nargs="*", help="the test files whose inputs are taken")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    o = parser.parse_args()
    bad = 0
    with tempfile.TemporaryDirectory(prefix="compare_calls") as folder:
        old, new = version(o.old, os.path.join(folder, "old")), version(o.new, os.path.join(folder, "new"))
        tests = o.tests or test_files(old, o.functions)
        ran = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:nose", "-p", "no:cacheprovider", "-p", "compare_calls", "-q", "--no-header",
                        "-n", str(min(o.jobs, max(1, len(tests)))), *tests], cwd=old, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       env={**os.environ, "PYTHONPATH": os.path.dirname(HERE), "QT_QPA_PLATFORM": "offscreen", "COMPARE_CALLS": " ".join(o.functions), "COMPARE_OUT": folder})
        print(f"テスト {len(tests)} ファイル: {ran.stdout.decode(errors='replace').strip().splitlines()[-1]}")
        made = inside(old, "cases_of", folder, str(o.cases), *o.functions)
        if made.returncode:
            print(made.stderr)
            return 2

        def ask(job):
            where, side, tree = job
            return inside(tree, "answers", folder, where, os.path.join(folder, f"{name_of(where)}.{side}"))
        jobs = [(w, side, tree) for w in o.functions for side, tree in (("old", old), ("again", old), ("new", new))]
        with ThreadPoolExecutor(o.jobs) as pool:
            asked = dict(zip([(w, s) for w, s, _t in jobs], pool.map(ask, jobs)))
        for w in o.functions:
            failed = next((asked[(w, s)] for s in ("old", "again", "new") if asked[(w, s)].returncode), None)
            if failed is not None:
                print(f"✗ {w}: 動かせない\n{failed.stderr[-1500:]}")
                bad += 1
                continue
            with open(os.path.join(folder, name_of(w) + ".cases"), "rb") as f:
                cases, given, lost = pickle.load(f)
            said = {}
            for side in ("old", "again", "new"):
                with open(os.path.join(folder, f"{name_of(w)}.{side}"), "rb") as f:
                    said[side] = pickle.load(f)
            before, after = said["old"][0], said["new"][0]
            unsteady = sum(a != b for a, b in zip(before, said["again"][0]))
            differ = [i for i, (a, b, c) in enumerate(zip(before, said["again"][0], after)) if a == b and a != c]
            line = (f"入力 {len(cases)}（テストから {given}）、答え {len(set(before))} 通り（うち例外 {len({a for a in before if read(a).startswith('!')})}）、"
                    f"前の関数の行の {said['old'][1]}/{said['old'][2]}")
            missed = said["old"][3]
            if missed:
                line += f"（通らない行 {', '.join(map(str, missed[:12]))}{'…' if len(missed) > 12 else ''}）"
            if unsteady:
                line += f"、くり返すと変わる答え {unsteady}"
            if lost:
                line += f"、書き取れない入力 {sum(lost.values())}（{next(iter(lost))}）"
            if not cases or unsteady == len(cases):
                print(f"✗ {w}: 比べられない。{line}")
                bad += 1
                continue
            print(f"{'✗' if differ else '✓'} {w}: {f'違い {len(differ)}' if differ else '違いなし'}。{line}")
            bad += bool(differ)
            for i in differ[:o.show]:
                print(f"   --- 入力 {i}: {read(before[i]).partition(chr(10) + '引数 ')[2][:1500]}\n   前 {read(before[i])[:1200]}\n   後 {read(after[i])[:1200]}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
