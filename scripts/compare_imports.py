"""
Runs the same inputs through two versions of the five importers (分類体系・観測記録・外部判読・参考情報・共有の関心地域) and of
the settings file's reading, and shows every answer that differs: what a file is read as, the judgement of each row
and why, what is saved; the settings and the problems told.

    python3 scripts/compare_imports.py                     # origin/main and the files here, 2,000 inputs of each
    python3 scripts/compare_imports.py 6153a35 --count 5000
    python3 scripts/compare_imports.py --only area,record --show 3   # some of them, 3 differing answers of each in full

The inputs are made from seeds (mikage/tests/import_cases/), the same for both: the old version is taken from git into
a folder of its own, with the cases as they are here. Seeds 0–399 are the ones test_import_answers.py keeps the
answers of. The exit code is 1 when an answer differs. A pull request that only puts the importers in order says what
this wrote (docs/architecture.md「取り込みの答えを比べる」).
"""
from __future__ import annotations

import argparse
import difflib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: What makes the inputs, taken as it is here into the old version too.
CASES = ("mikage/tests/import_cases", "mikage/tests/fake_esri.py", "mikage/tests/data", "docs", "README.md")
#: How many inputs one process works out.
CHUNK = 250


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", ROOT, *args], check=True, stdout=subprocess.PIPE).stdout


def old_version(ref: str, folder: str) -> None:
    """The plugin of a commit in `folder`, with the cases of here."""
    with tarfile.open(fileobj=io.BytesIO(git("archive", ref, "mikage"))) as tar:
        tar.extractall(folder, filter="data")
    for path in CASES:
        old, new = os.path.join(folder, path), os.path.join(ROOT, path)
        if os.path.isdir(new):
            shutil.rmtree(old, ignore_errors=True)
            shutil.copytree(new, old, ignore=shutil.ignore_patterns("__pycache__", "*.png", "*.html"))
        else:
            shutil.copy(new, old)


def answers(folder: str, name: str, first: int, count: int, *how: str) -> list[str]:
    """The lines the cases of one version write."""
    env = {**os.environ, "PYTHONPATH": folder, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    run = subprocess.run([sys.executable, "-m", "mikage.tests.import_cases", name, str(first), str(count), *how], cwd=folder, env=env,
                         check=True, stdout=subprocess.PIPE, encoding="utf-8")
    return run.stdout.splitlines()


def difference(old: str, name: str, seed: int) -> str:
    """The two answers of a seed, the lines that differ."""
    before, after = (json.dumps(json.loads(answers(folder, name, seed, 1, "--full")[0]), ensure_ascii=False, indent=1).splitlines()
                     for folder in (old, ROOT))
    return "\n".join(difflib.unified_diff(before, after, "前", "今", lineterm="", n=3))


def main() -> int:
    sys.path.insert(0, ROOT)
    from mikage.tests.import_cases import COMPARED

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ref", nargs="?", default="origin/main", help="前の版（コミット・ブランチ。既定は origin/main）")
    parser.add_argument("--count", type=int, default=2000, help="それぞれの入力の数")
    parser.add_argument("--first", type=int, default=0, help="最初の種")
    parser.add_argument("--only", default=",".join(COMPARED), help="比べるもの（" + "・".join(COMPARED) + " をコンマで区切る）")
    parser.add_argument("--show", type=int, default=1, help="違う答えの中身を出す数")
    args = parser.parse_args()
    names = args.only.split(",")
    if not set(names) <= set(COMPARED):
        parser.error("--only は " + "・".join(COMPARED))
    commit = git("rev-parse", "--short", args.ref + "^{commit}").decode().strip()
    differ = 0
    with tempfile.TemporaryDirectory() as old, ThreadPoolExecutor(os.cpu_count()) as pool:
        old_version(commit, old)
        chunks = [(k, min(CHUNK, args.first + args.count - k)) for k in range(args.first, args.first + args.count, CHUNK)]
        runs = {(name, folder): [pool.submit(answers, folder, name, *chunk) for chunk in chunks] for name in names for folder in (old, ROOT)}
        print(f"前: {commit}　今: {ROOT}")
        for name in names:
            before, after = ([line for run in runs[name, folder] for line in run.result()] for folder in (old, ROOT))
            wrong = [(a, b) for a, b in zip(before, after) if a != b]
            differ += len(wrong)
            print(f"{COMPARED[name][0]}（{COMPARED[name][1]}）: {len(before):,} 件中、違う答え {len(wrong):,} 件")
            for k, (a, b) in enumerate(wrong[:20]):
                print(f"  前 {a}\n  今 {b}")
                if k < args.show:
                    print(difference(old, name, int(a.split()[0])))
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
