"""
scripts/help_shots: each scenario is one module whose flows run one after another, so a name given a second time at
its top is what the earlier flows read too (2026-12-15: a second `MINE`, an area's corners, took the place of the
request's name of flow_request, and make_shots.py stopped at 「撮像依頼」 with a TypeError).
"""
import ast
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SHOTS = os.path.join(ROOT, "scripts", "help_shots")


def _names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for e in target.elts for n in _names(e)]
    return []


def given_twice(source: str) -> list[str]:
    """The names a module gives a value (or a function, a class) more than once at its top, with the lines."""
    seen: dict[str, int] = {}
    twice = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            names = [n for t in node.targets for n in _names(t)]
        elif isinstance(node, ast.AnnAssign):
            names = _names(node.target)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        else:
            continue
        for name in names:
            if name in seen:
                twice.append(f"{name}（{seen[name]} 行目と {node.lineno} 行目）")
            seen.setdefault(name, node.lineno)
    return twice


def test_a_name_given_twice_is_found():
    assert given_twice('MINE = "岸壁"\n\ndef flow():\n    return MINE\n\nMINE = [(1, 2)]\n') == ["MINE（1 行目と 6 行目）"]
    assert given_twice("A, B = 1, 2\n\ndef a():\n    A = 3\n    return A\n") == []


@pytest.mark.parametrize("script", ["scenario.py", "layout_scenario.py", "shots_lib.py", "make_shots.py", "check_layout.py"])
def test_no_name_is_given_twice_at_the_top_of_a_script(script):
    with open(os.path.join(SHOTS, script), encoding="utf-8") as f:
        assert given_twice(f.read()) == []
