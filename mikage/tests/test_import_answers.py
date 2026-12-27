"""
What the five importers (分類体系・観測記録・外部判読・参考情報・共有の関心地域) answer to many inputs made from seeds
(import_cases/), as written down in snapshots/imports/ on 2026-12-28, before their judgement was taken apart
(段階 1 of the refactoring): not one answer changes when the code is only put in order.

When one differs, `python3 scripts/compare_imports.py` shows the two answers side by side. `MIKAGE_UPDATE_SNAPSHOT=1`
writes them again: only for a change to an importer, or to the cases, that was asked for.
"""
import os

import pytest

from mikage.tests.import_cases import IMPORTERS, line_of

HERE = os.path.join(os.path.dirname(__file__), "snapshots", "imports")
#: How many cases of each importer are written down, and in how many tests they are looked at.
COUNT, PARTS = 400, 4


def _path(name: str) -> str:
    return os.path.join(HERE, name + ".txt")


@pytest.mark.parametrize("part", range(PARTS))
@pytest.mark.parametrize("name", IMPORTERS)
def test_not_one_answer_changes(name, part):
    if os.environ.get("MIKAGE_UPDATE_SNAPSHOT") == "1":
        pytest.skip("書き直すのは test_the_answers_written_down")
    with open(_path(name), encoding="utf-8") as f:
        written = f.read().splitlines()
    assert len(written) == COUNT
    wrong = []
    for seed in range(part, COUNT, PARTS):
        now = line_of(name, seed)
        if now != written[seed]:
            wrong.append(f"  前 {written[seed]}\n  今 {now}")
    title, module = IMPORTERS[name]
    assert not wrong, (f"{title}の取り込み（core/{module}）の答えが {len(wrong)} 件変わった。中身は scripts/compare_imports.py で見る\n"
                       + "\n".join(wrong[:5]))


@pytest.mark.parametrize("name", IMPORTERS)
def test_the_answers_written_down(name):
    """The files hold every kind of answer (and are written here, when asked)."""
    if os.environ.get("MIKAGE_UPDATE_SNAPSHOT") == "1":
        os.makedirs(HERE, exist_ok=True)
        with open(_path(name), "w", encoding="utf-8", newline="\n") as f:
            f.writelines(line_of(name, seed) + "\n" for seed in range(COUNT))
    with open(_path(name), encoding="utf-8") as f:
        rows = [line.split() for line in f]
    words = {w for row in rows for w in row[2::2]}
    assert {"taxonomy": {"new", "changed", "same", "removed", "kept", "error"}, "record": {"new", "update", "same", "existing", "duplicate", "error"},
            "external": {"new", "updated", "unchanged", "changedByPerson", "deleted", "error"}, "reference": {"new", "update", "same", "duplicate", "error"},
            "area": {"new", "update", "same", "error"}}[name] <= words
    assert len({row[1] for row in rows}) > 0.95 * COUNT  # hardly two cases of one answer
