"""
How much is in one place, read from the source (no import): the ledger of what is too much already, so nothing more
is added to it (リファクタリング計画, 2026-12-28). test_complexity.py checks the plugin against
complexity_baseline.json: a function, class or file over a limit that is not in the ledger fails the test, one that
grew too; what became smaller is written down again, so the ledger only gets shorter.

- branches: the ways through a function (1 + if, elif, for, while, except, case, and, or, … ? :, an `if` of a
  comprehension), a function inside another counted by itself: over BRANCHES.
- lines: a function's lines, from its `def` to its end: over LINES.
- states: what an object keeps (`self.x = …` in any method of the class; a part of the
  observation dock with what the dock still puts on it, `self.form_part.x = …`): over STATES.

    MIKAGE_UPDATE_COMPLEXITY=1 pytest mikage/tests/test_complexity.py      # writes the ledger again

Only to take things out of it or make them smaller, or for a function moved or renamed as it is.
"""
from __future__ import annotations

import ast
import json
import os

from mikage.tests import architecture, obs_dock_names

BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "complexity_baseline.json")
BRANCHES, LINES, STATES = 30, 200, 80
#: A dock made of parts that are objects (ui/obs_dock/part.py), and their folder.
DOCK, PARTS = "ui.observation_dock", "ui.obs_dock"

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_WAYS = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)


def _inside(node):
    """The nodes of a function or class, those of the functions (not lambdas) and classes in it left out."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (*_FUNCTIONS, ast.ClassDef)):
            continue
        yield child
        yield from _inside(child)


def branches(function) -> int:
    """The ways through a function."""
    n = 1
    for node in _inside(function):
        if isinstance(node, _WAYS):
            n += 1
        elif isinstance(node, ast.BoolOp):
            n += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            n += 1 + len(node.ifs)
        elif isinstance(node, ast.match_case):
            n += not (isinstance(node.pattern, ast.MatchAs) and node.pattern.pattern is None)
    return n


def _functions(tree, above=""):
    """(its name with the classes and functions it is in, function) of every function of a module."""
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            name = above + node.name
            if isinstance(node, _FUNCTIONS):
                yield name, node
            yield from _functions(node, name + ".")
        else:
            yield from _functions(node, above)


def states(cls) -> set:
    """The attributes the methods of a class write (`self.x = …`)."""
    out = set()
    for node in ast.walk(cls):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name) and node.value.id == "self":
            out.add(node.attr)
    return out


def measure() -> dict:
    """What is over a limit now: {"branches": {"module:function": n}, "lines": {…}, "states": {"module:class": n}}."""
    found: dict = {"branches": {}, "lines": {}, "states": {}}
    kept: dict = {}
    modules = architecture.modules()
    parts, dock = obs_dock_names.made(), modules[DOCK].tree
    for name, module in modules.items():
        for where, function in _functions(module.tree):
            key = f"{name}:{where}"
            ways, length = branches(function), function.end_lineno - function.lineno + 1
            if ways > BRANCHES:
                found["branches"][key] = max(ways, found["branches"].get(key, 0))
            if length > LINES:
                found["lines"][key] = max(length, found["lines"].get(key, 0))
        for node in ast.walk(module.tree):
            if isinstance(node, ast.ClassDef):
                kept.setdefault(f"{name}:{node.name}", set()).update(states(node))
                if name.startswith(PARTS + ".") and node.name in parts:
                    kept[f"{name}:{node.name}"].update(obs_dock_names.stored_on(dock, f"self.{parts[node.name]}"))
    found["states"] = {key: len(names) for key, names in kept.items() if len(names) > STATES}
    return found


def load_baseline() -> dict:
    with open(BASELINE, encoding="utf-8") as f:
        return json.load(f)


def write_baseline(found: dict) -> None:
    with open(BASELINE, "w", encoding="utf-8") as f:
        json.dump(found, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
