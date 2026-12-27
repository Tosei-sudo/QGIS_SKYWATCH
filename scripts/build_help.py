"""
Makes docs/admin/error-codes.md (エラーコード一覧, with what the administrator looks at) from mikage/core/errors.py: a code
changed there, then this run again. The help page mikage/help/index.html (mikage/core/help_page.py) is made with it;
that one is not kept in Git, and MIKAGE and build_zip.py make it themselves when its parts (mikage/help/src/) changed.

    python3 scripts/build_help.py          # writes error-codes.md (and the help page)
    python3 scripts/build_help.py --check  # exit 1 when error-codes.md is not what errors.py makes
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from mikage.core import errors, help_page  # noqa: E402

ADMIN_DOC = os.path.join(ROOT, "docs", "admin", "error-codes.md")


def admin_doc() -> str:
    """docs/admin/error-codes.md: every code with what the administrator looks at."""

    def cell(text: str) -> str:
        return text.replace("|", "\\|").replace("\n", " ")

    out = ["# エラーコード一覧（管理者向け）\n\n",
           "> このファイルは `python3 scripts/build_help.py` が `mikage/core/errors.py` から作ります。直接は直さないでください。\n\n",
           "画面の失敗の表示は「〇〇に失敗: 理由［E101］」の形です。利用者向けの原因と対処はヘルプ（メニュー「使い方（ヘルプ）…」の"
           "「エラーコード一覧」。検索欄にコードを入れると、その行に飛びます）にあります。ここには、管理者が確かめるところを足しています。\n\n",
           "- サーバーの URL・サーバー自身のメッセージ・Python のエラーは画面に出さず、ログメッセージの「MIKAGE」タブと監査ログに残します。\n",
           "- 監査ログでは、エラーの行の `detail.code` にコードが入ります（列は増やしていません。ファイルの形式とハッシュの鎖をそのままにするため）。"
           "原因ごとの件数は `detail.code` で数えられます。\n",
           "- コードは別の原因に使い回しません。使わなくなったコードは `RETIRED` に残します。\n\n"]
    for _anchor, title, codes in help_page.by_kind():
        out.append(f"## {title}\n\n| コード | 画面の表示 | 原因 | 対処（利用者） | 管理者が確かめること |\n|---|---|---|---|---|\n")
        for c in codes:
            out.append(f"| {c.code} | {cell(c.text)} | {cell(c.cause)} | {cell(c.remedy)} | {cell(c.admin)} |\n")
        out.append("\n")
    if errors.RETIRED:
        out.append("## 使われなくなったコード\n\n" + "".join(f"- {k}: {v}\n" for k, v in sorted(errors.RETIRED.items())) + "\n")
    return "".join(out).rstrip("\n") + "\n"


def main(argv: list[str]) -> int:
    doc = admin_doc()
    if "--check" in argv:
        if help_page.read(ADMIN_DOC) != doc:
            print("docs/admin/error-codes.md is not built from mikage/core/errors.py: run python3 scripts/build_help.py")
            return 1
        return 0
    help_page.made()
    with open(ADMIN_DOC, "w", encoding="utf-8", newline="") as f:
        f.write(doc)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
