"""
The big docks' parts (docs/architecture.md 大きなドックの部分): each dock is made of every part of its
folder (ui/obs_dock, ui/plan_dock, ui/catalog_parts), and each method is in one place only (a second
one would silently win or lose by the order of the parts).

The observation dock's parts are objects of their own (ui/obs_dock/part.py) and ask each other by name: here every
name asked of a part, or of the dock, is one it has (nothing else would say so before that line runs).
"""
import ast
import inspect
import os

import pytest

from mikage.tests import obs_dock_names

UI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")

#: (the dock's module, its class, the folder of its parts)
DOCKS = [
    ("imaging_plan_dock.py", "ImagingPlanDock", "plan_dock"),
    ("catalog_dock.py", "CatalogDock", "catalog_parts"),
]


def _classes(module, dock, folder):
    paths = [os.path.join(UI, module)]
    folder = os.path.join(UI, folder)
    paths += [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.endswith(".py")]
    for path in paths:
        for node in ast.parse(open(path, encoding="utf-8").read()).body:
            if isinstance(node, ast.ClassDef) and (node.name == dock or node.name.endswith("Part")):
                yield os.path.relpath(path, UI), node


def _members(node):
    for n in node.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield n.name
        elif isinstance(n, ast.Assign):
            yield from (t.id for t in n.targets if isinstance(t, ast.Name))
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            yield n.target.id


@pytest.mark.parametrize("module, dock, folder", DOCKS)
def test_the_dock_is_made_of_every_part(module, dock, folder):
    classes = dict((node.name, node) for _path, node in _classes(module, dock, folder))
    bases = [ast.unparse(b) for b in classes[dock].bases]
    parts = sorted(n for n in classes if n.endswith("Part"))
    assert sorted(b for b in bases if b.endswith("Part")) == parts and bases[-1] == "PluginDock"


@pytest.mark.parametrize("module, dock, folder", DOCKS)
def test_each_method_is_in_one_place(module, dock, folder):
    seen = {}
    for path, node in _classes(module, dock, folder):
        for name in _members(node):
            assert name not in seen, f"{name}: {seen[name]} と {path} の両方にある"
            seen[name] = path


# ---- the observation dock: parts that are objects

OBS = os.path.join(UI, "obs_dock")


def _parts_of_the_dock():
    """(the module's path, the class) of the dock and of every class it is made of."""
    yield from ((path, node) for path, node in _classes("observation_dock.py", "ObservationDock", "obs_dock") if node.name != "Part")


def test_the_observation_dock_makes_every_part():
    classes = {node.name: node for _path, node in _parts_of_the_dock()}
    bases = [ast.unparse(b) for b in classes["ObservationDock"].bases]
    assert bases == ["OutsidePart", "DoorsPart", "PluginDock"]
    objects = {name for name, node in classes.items() if [ast.unparse(b) for b in node.bases] == ["Part"]}
    assert objects == {name for name in classes if name.endswith("Part")} - {"OutsidePart", "DoorsPart"}
    init = next(n for n in classes["ObservationDock"].body if isinstance(n, ast.FunctionDef) and n.name == "__init__")
    made = [a.value.func.id for a in ast.walk(init) if isinstance(a, ast.Assign) and isinstance(a.value, ast.Call)
            and isinstance(a.value.func, ast.Name) and a.value.func.id in objects]
    assert sorted(made) == sorted(objects)


def test_each_name_is_one_parts():
    """A name is in one part only (`dock.form_part.kind_input`: nobody has to ask which `kind_input`), but for the dock's doors."""
    seen = {}
    for path, node in _parts_of_the_dock():
        if node.name == "DoorsPart":
            continue
        names = {n for n in _members(node) if not n.startswith("__")}
        if node.name not in ("ObservationDock", "OutsidePart"):
            names |= set(obs_dock_names.stored_on(node, "self"))
        for name in names - {"dock"}:
            assert name not in seen, f"{name}: {seen[name]} と {path} の両方にある"
            seen[name] = path


def _asked(node, own: str):
    """
    (who is asked, the name, the line) of every `self.dock.x`, `self.dock.form_part.x`… of a class; who: 'self', 'dock' or a
    part's name. The local names of a method (`dock = self.dock`, `form_part = dock.form_part`) are followed.
    """
    for method in node.body:
        if not isinstance(method, ast.FunctionDef):
            continue
        local = {}
        for a in ast.walk(method):
            if isinstance(a, ast.Assign) and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name):
                local.setdefault(a.targets[0].id, []).append(a.value)

        def who(e, deep=0):
            if isinstance(e, ast.Name):
                if e.id == "self":
                    return own
                if len(local.get(e.id, ())) == 1 and deep < 4:
                    return who(local[e.id][0], deep + 1)
            if isinstance(e, ast.Attribute):
                above = who(e.value, deep)
                if e.attr == "dock" and above not in (None, "dock"):
                    return "dock"
                if above == "dock" and e.attr.endswith("_part"):
                    return e.attr
            return None

        for a in ast.walk(method):
            if isinstance(a, ast.Attribute):
                asked = who(a.value)
                if asked is not None:
                    yield asked, a.attr, a.lineno


def test_every_name_asked_is_one_its_part_has():
    pytest.importorskip("qgis.PyQt.QtCore")
    from qgis.PyQt.QtCore import QObject

    from mikage.ui.observation_dock import ObservationDock

    owners = obs_dock_names.owners()
    has = {part: {n for n, p in owners.items() if p == part} | set(dir(QObject)) | {"dock"} for part in set(owners.values())}
    has["dock"] = {n for n, _ in inspect.getmembers(ObservationDock)} | set(obs_dock_names.stored_on_dock()) | {"body", "context", "open_settings", "scroll", "tab_guard", "date_keys"}
    made = obs_dock_names.made()
    wrong, checked = [], 0
    for path, node in _parts_of_the_dock():
        for asked, name, line in _asked(node, made.get(node.name, "dock")):
            checked += 1
            if name not in has[asked]:
                wrong.append(f"{path}:{line} {asked}.{name}")
            elif name.startswith("_") and not name.startswith("__") and asked != made.get(node.name, "dock"):
                wrong.append(f"{path}:{line} {asked}.{name}（ほかの部分の _ の名前）")
    assert not wrong, wrong
    assert checked > 5000


def test_the_doors_are_their_parts_functions():
    """A door (ui/obs_dock/doors.py) takes what the part's function takes."""
    pytest.importorskip("qgis.PyQt.QtCore")
    classes = {node.name: node for _path, node in _parts_of_the_dock()}
    functions = {n.name: n for name, node in classes.items() if name not in ("DoorsPart", "ObservationDock", "OutsidePart")
                 for n in node.body if isinstance(n, ast.FunctionDef)}
    doors = [n for n in classes["DoorsPart"].body if isinstance(n, ast.FunctionDef)]
    assert len(doors) > 20
    for door in doors:
        there = functions[door.name].args
        assert [a.arg for a in door.args.args] == [a.arg for a in there.args], door.name
        assert [ast.unparse(d) for d in door.args.defaults] == [ast.unparse(d) for d in there.defaults], door.name
        assert door.args.kwonlyargs == there.kwonlyargs == [], door.name
