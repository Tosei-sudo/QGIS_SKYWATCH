"""
The cases of one importer, a line each: `python -m mikage.tests.import_cases <importer> <first seed> <count>` writes
「<seed> <mark> <what it comes to>」; with `--full` the whole answers, as JSON (scripts/compare_imports.py reads both).
"""
from __future__ import annotations

import json
import os
import sys
import time

from mikage.tests.import_cases import cases, line_of


def main(name: str, first: str, count: str, *how: str) -> None:
    for seed in range(int(first), int(first) + int(count)):
        print(json.dumps(cases(name).case(seed), ensure_ascii=False) if how else line_of(name, seed))


if __name__ == "__main__":
    os.environ["TZ"] = "Asia/Tokyo"
    if hasattr(time, "tzset"):
        time.tzset()
    sys.stdout.reconfigure(encoding="utf-8")
    main(*sys.argv[1:])
