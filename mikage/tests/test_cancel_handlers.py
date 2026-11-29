"""
A task cancelled (「取消」, or MIKAGE closed while it runs) raises Cancelled
from its next request (qgis_io/network.py). A step of a task's work that goes
on without what it could not read (`except Exception`, said in a note) lets
it through first: otherwise the cancelled work went on to its next step, and
the log got 「想定外のエラー［E901］（Cancelled）」 (the sweep of 2026-11-29,
「撮像計画ファイル出力」 closed while it worked the day out). Read from the
source (no import), for the screens' tasks (ui, features).
"""
from __future__ import annotations

import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _names(handler: ast.ExceptHandler) -> list[str]:
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return [k.id if isinstance(k, ast.Name) else getattr(k, "attr", "") for k in kinds if k is not None]


def _cancellable(body: list[ast.stmt]) -> bool:
    """The step passes the task's own cancel (task.isCanceled, task.check) to what it calls."""
    return any(isinstance(n, ast.Attribute) and n.attr in ("isCanceled", "check") and isinstance(n.value, ast.Name)
               and n.value.id == "task" for n in ast.walk(ast.Module(body=body, type_ignores=[])))


def swallowed() -> list[str]:
    out = []
    for folder in ("ui", "features"):
        for base, _dirs, files in os.walk(os.path.join(ROOT, folder)):
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Try) or not _cancellable(node.body):
                        continue
                    for handler in node.handlers:
                        names = _names(handler) if handler.type is not None else ["BaseException"]
                        if "Cancelled" in names:
                            break
                        raises = any(isinstance(n, ast.Raise) for n in ast.walk(ast.Module(body=handler.body, type_ignores=[])))
                        if {"Exception", "BaseException"} & set(names) and not raises:
                            out.append(f"{os.path.relpath(path, ROOT)}:{handler.lineno}")
    return out


def test_a_step_that_goes_on_without_what_it_could_not_read_lets_a_cancel_through():
    assert swallowed() == []
