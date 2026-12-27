"""
The names of the observation dock's parts on the dock itself, in the tests only (conftest.py).

What the dock keeps and does is its parts' (mikage/ui/obs_dock/part.py): `dock.form_part.submit_button`. The tests, some
3,100 places in 83 files, were written while all of it was the dock's own and say `dock.submit_button`, `dock._submit_key()`.
They stay as they are: the same tests, before and after the split, are what shows that nothing changed.

MIKAGE's own code gets no such help: a part's name asked of the dock there fails as it does in QGIS.
"""
from __future__ import annotations

import ast
import glob
import os
import sys

PARTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui", "obs_dock")
DOCK = os.path.join(os.path.dirname(PARTS), "observation_dock.py")

#: Names that changed for more than their underscore, which another name had without it.
CHANGED = {"_observer": "observer_shown", "_follow_ai": "follow_ai_of", "_pick_activity": "put_activity",
           "_member_typed": "typed_member", "_view_box": "map_box"}


def _tree(path: str) -> ast.Module:
    with open(path, encoding="utf-8") as f:
        return ast.parse(f.read())


def stored_on(node: ast.AST, base: str):
    """The names stored on `base` (`self`, `self.form_part`) anywhere in `node`."""
    for a in ast.walk(node):
        if isinstance(a, ast.Attribute) and isinstance(a.ctx, ast.Store) and ast.unparse(a.value) == base:
            yield a.attr


def stored_on_dock():
    """The states the dock keeps itself."""
    return stored_on(_tree(DOCK), "self")


def made() -> dict[str, str]:
    """Each part's class: the dock's name of it (`self.form_part = FormPart(self)`)."""
    return {a.value.func.id: a.targets[0].attr for a in ast.walk(_tree(DOCK))
            if isinstance(a, ast.Assign) and isinstance(a.value, ast.Call) and isinstance(a.value.func, ast.Name)
            and a.value.func.id.endswith("Part") and isinstance(a.targets[0], ast.Attribute)}


def owners() -> dict[str, str]:
    """Each name of a part: the dock's name of that part."""
    parts, dock = made(), _tree(DOCK)
    found = {name: part for part in parts.values() for name in stored_on(dock, f"self.{part}")}
    for path in glob.glob(os.path.join(PARTS, "*.py")):
        for c in _tree(path).body:
            if not isinstance(c, ast.ClassDef) or c.name not in parts:
                continue
            for n in c.body:
                if isinstance(n, ast.FunctionDef) and not n.name.startswith("__"):
                    found[n.name] = parts[c.name]
                elif isinstance(n, ast.Assign):
                    found.update((t.id, parts[c.name]) for t in n.targets if isinstance(t, ast.Name))
                elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
                    found[n.target.id] = parts[c.name]
            found.update((name, parts[c.name]) for name in stored_on(c, "self") if name != "dock")
    return found


def _asked_by_mikage() -> bool:
    module = sys._getframe(2).f_globals.get("__name__", "")
    return module.startswith("mikage.") and not module.startswith("mikage.tests")


class _Door:
    """A method of the dock that goes to its part (ui/obs_dock/doors.py): the tests get the part's, to put their own in its place."""

    def __init__(self, function, part: str):
        self.function, self.part = function, part

    def __get__(self, dock, cls=None):
        if dock is None:
            return self.function
        if _asked_by_mikage():
            return self.function.__get__(dock, cls)
        return getattr(dock.__dict__[self.part], self.function.__name__)


def install() -> None:
    """The names of the parts on ObservationDock, for the tests (once per process)."""
    from mikage.ui.docks import PluginDock
    from mikage.ui.obs_dock.doors import DoorsPart
    from mikage.ui.observation_dock import ObservationDock

    if "__setattr__" in ObservationDock.__dict__:
        return
    parts = owners()

    def place(dock, name: str):
        """(the part, the name there) of a name of a part; (the dock, …) of one the dock has without its underscore."""
        for x in (name, CHANGED.get(name), name.lstrip("_") if name.startswith("_") else None):
            if x is None:
                continue
            if x in parts:
                return dock.__dict__.get(parts[x]), x
            if x != name and (x in dock.__dict__ or hasattr(ObservationDock, x)):
                return dock, x
        return None, name

    def get(dock, name: str):
        if not name.startswith("__") and not _asked_by_mikage():
            holder, x = place(dock, name)
            if holder is not None:
                return getattr(holder, x)
        if hasattr(PluginDock, "__getattr__"):  # PyQt's own (QObject)
            return PluginDock.__getattr__(dock, name)
        raise AttributeError(f"'ObservationDock' object has no attribute '{name}'")

    def put(dock, name: str, value) -> None:
        if not _asked_by_mikage() and name not in dock.__dict__:
            holder, x = place(dock, name)
            if holder is not None:
                if hasattr(value, "__func__") and value.__func__ is getattr(type(holder), x, None):
                    # A test's own function taken away again: the part's method as before.
                    holder.__dict__.pop(x, None)
                    return
                if holder is not dock:
                    setattr(holder, x, value)
                    return
                name = x
        PluginDock.__setattr__(dock, name, value)

    def drop(dock, name: str) -> None:
        if not _asked_by_mikage() and name not in dock.__dict__:
            holder, x = place(dock, name)
            if holder is not None and holder is not dock:
                holder.__dict__.pop(x, None)
                return
            name = x
        PluginDock.__delattr__(dock, name)

    for name, function in DoorsPart.__dict__.copy().items():
        if name in parts:
            setattr(DoorsPart, name, _Door(function, parts[name]))
    ObservationDock.__getattr__, ObservationDock.__setattr__, ObservationDock.__delattr__ = get, put, drop
