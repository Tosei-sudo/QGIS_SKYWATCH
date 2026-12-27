"""
Many inputs for the five importers, made from seeds, and what each importer answers to them: what the file is read as,
the judgement of each row (new / update / same / error and why), and what saving it writes. A case is worked out the
same way every time: `case(seed)` gives the whole answer, `common.mark` its 12 letters, `summary` its few words.

- test_import_answers.py compares them with the ones written down in snapshots/imports/
- scripts/compare_imports.py runs them through two versions of the plugin and shows every answer that differs

The settings file (settings.py) is compared the same way, but its answers are not written down: test_config*.py say what
each key is read as.
"""
from __future__ import annotations

import importlib
from types import ModuleType

from . import common

#: The importers by the names of their modules here: what they take in, and the module of core that judges it.
IMPORTERS = {
    "taxonomy": ("分類体系", "obs/taxonomy_import.py"), "record": ("観測記録", "obs/record_import.py"),
    "external": ("外部判読", "obs/external_import.py"), "reference": ("参考情報", "reference_import.py"),
    "area": ("共有の関心地域", "area_import.py"),
}
#: All that two versions are compared by.
COMPARED = {**IMPORTERS, "settings": ("設定ファイル", "config.py")}


def cases(name: str) -> ModuleType:
    """The module of an importer's cases: its `case(seed)` and `summary(answer)`."""
    return importlib.import_module(f"{__name__}.{name}")


def line_of(name: str, seed: int) -> str:
    """A case as one line: its seed, its mark and what it comes to (「12 3be12852d66a error 2 new 3」)."""
    of = cases(name)
    answer = of.case(seed)
    return f"{seed} {common.mark(answer)} {of.summary(answer)}"
