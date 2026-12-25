"""
Takes a build of mikage-analysis (the browser tool of 「統合データ分析（ブラウザ）」,
Tosei-sudo/mikage-analysis) into the plugin: its page (index.html and its
parts in assets/) to mikage/web/analysis/, in place of the one there, and the
full texts of the licenses of the libraries inside it to mikage/web/.

    (in mikage-analysis) npm run build
    python3 scripts/import_mikage_analysis.py ../mikage-analysis

The page must read nothing from outside (its scripts, styles and WebAssembly
are its own parts, of the kinds MIKAGE's server gives) and carry its version
(`<meta name="mikage-analysis-version">`); mikage/tests/test_analysis_server.py
checks both on what is taken in.
"""
from __future__ import annotations

import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "mikage", "web")
VERSION = re.compile(r'<meta name="mikage-analysis-version" content="([^"]+)"')
#: What the page's HTML loads.
LOADED = re.compile(r'<(?:script|link)\b[^>]*?\s(?:src|href)="([^"]*)"', re.IGNORECASE)


def problems_of(folder: str) -> list[str]:
    """What is wrong with a page (the folder of its index.html): empty when MIKAGE can serve it."""
    sys.path.insert(0, ROOT)
    from mikage.core.analysis_server import PART_KINDS

    with open(os.path.join(folder, "index.html"), encoding="utf-8") as f:
        text = f.read()
    assets = os.path.join(folder, "assets")
    parts = sorted(os.listdir(assets)) if os.path.isdir(assets) else []
    problems = [] if VERSION.search(text) else ["ページに版（mikage-analysis-version）がない: mikage-analysis が古い"]
    problems += [f"MIKAGE が配らない種類の部品: assets/{p}（core/analysis_server.py の PART_KINDS）" for p in parts
                 if os.path.splitext(p)[1].lower() not in PART_KINDS or not os.path.isfile(os.path.join(assets, p))]
    problems += [f"ページが読むファイルが部品にない: {url}" for url in LOADED.findall(text)
                 if not url.startswith("./assets/") or url[len("./assets/"):] not in parts]
    return problems


def main(folder: str) -> str:
    dist = os.path.join(folder, "dist")
    licenses = os.path.join(folder, "THIRD_PARTY_LICENSES")
    for path in (os.path.join(dist, "index.html"), licenses):
        if not os.path.isfile(path):
            raise SystemExit(f"{path} がない（mikage-analysis のフォルダで npm run build を済ませる）")
    problems = problems_of(dist)
    if problems:
        raise SystemExit("\n".join(problems))
    with open(os.path.join(dist, "index.html"), encoding="utf-8") as f:
        version = VERSION.search(f.read()).group(1)
    if version.endswith("+)"):
        print("注意: コミットしていない変更のあるビルド", file=sys.stderr)
    # The parts of the page before go: their names change with their contents.
    to = os.path.join(WEB, "analysis")
    shutil.rmtree(to, ignore_errors=True)
    os.makedirs(to)
    shutil.copyfile(os.path.join(dist, "index.html"), os.path.join(to, "index.html"))
    if os.path.isdir(os.path.join(dist, "assets")):
        shutil.copytree(os.path.join(dist, "assets"), os.path.join(to, "assets"))
    shutil.copyfile(licenses, os.path.join(WEB, "THIRD_PARTY_LICENSES"))
    return version


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("使い方: python3 scripts/import_mikage_analysis.py <mikage-analysis のフォルダ>")
    print(f"取り込んだ: mikage-analysis {main(sys.argv[1])} → {os.path.join(WEB, 'analysis')}")
