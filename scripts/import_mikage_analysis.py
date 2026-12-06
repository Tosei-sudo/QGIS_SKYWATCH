"""
Takes a build of mikage-analysis (the browser tool of 「統合データ分析（ブラウザ）」,
Tosei-sudo/mikage-analysis) into the plugin: its one HTML and the full texts
of the licenses of the libraries inside it, to mikage/web/.

    (in mikage-analysis) npm run build
    python3 scripts/import_mikage_analysis.py ../mikage-analysis

The page must be one file with nothing from outside (its scripts and
WebAssembly inside) and carry its version (`<meta name="mikage-analysis-version">`);
mikage/tests/test_analysis_server.py checks both on what is taken in.
"""
from __future__ import annotations

import os
import re
import shutil
import sys

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mikage", "web")
VERSION = re.compile(r'<meta name="mikage-analysis-version" content="([^"]+)"')


def main(folder: str) -> str:
    page = os.path.join(folder, "dist", "index.html")
    licenses = os.path.join(folder, "THIRD_PARTY_LICENSES")
    for path in (page, licenses):
        if not os.path.isfile(path):
            raise SystemExit(f"{path} がない（mikage-analysis のフォルダで npm run build を済ませる）")
    with open(page, encoding="utf-8") as f:
        text = f.read()
    m = VERSION.search(text)
    if not m:
        raise SystemExit("ページに版（mikage-analysis-version）がない: mikage-analysis が古い")
    if re.search(r"<script[^>]+\bsrc=|<link[^>]+\bhref=", text, re.IGNORECASE):
        raise SystemExit("ページがほかのファイルを読む（1 つの HTML になっていない）")
    if m.group(1).endswith("+)"):
        print("注意: コミットしていない変更のあるビルド", file=sys.stderr)
    os.makedirs(WEB, exist_ok=True)
    shutil.copyfile(page, os.path.join(WEB, "mikage-analysis.html"))
    shutil.copyfile(licenses, os.path.join(WEB, "THIRD_PARTY_LICENSES"))
    return m.group(1)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("使い方: python3 scripts/import_mikage_analysis.py <mikage-analysis のフォルダ>")
    print(f"取り込んだ: mikage-analysis {main(sys.argv[1])} → {WEB}")
