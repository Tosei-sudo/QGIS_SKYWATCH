"""
QGIS のコンパイル済みモジュール (qgis_io/compiled.py): read as the plugin is loaded, never for the first time while threads work.
"""
import ast
import functools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("qgis.core")

MIKAGE = Path(__file__).resolve().parents[1]

#: What a Python with only the plugin loaded has read.
LOADED = """
import json, sys
from qgis.testing import start_app
start_app()
import mikage.plugin
print("LOADED " + json.dumps(sorted(sys.modules)))
"""


@functools.lru_cache(maxsize=None)
def _imported_in_functions() -> dict:
    """{module of QGIS or PyQt: where} imported inside a function of the plugin."""
    out = {}
    for path in sorted(MIKAGE.rglob("*.py")):
        inside = path.relative_to(MIKAGE)
        if inside.parts[0] in ("tests", "ext"):
            continue
        for outer in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(outer, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            for node in ast.walk(outer):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    # `from qgis import _3d` and `from qgis.PyQt import QtSvg` name the module after the import.
                    names = [f"{node.module}.{a.name}" for a in node.names] if node.module in ("qgis", "qgis.PyQt") else [node.module]
                for name in names:
                    if name.split(".")[0] in ("qgis", "PyQt5", "PyQt6"):
                        out[name] = f"{inside}:{node.lineno}"
    return out


def test_no_compiled_module_is_first_read_in_a_function():
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": os.pathsep.join([str(MIKAGE.parent), os.environ.get("PYTHONPATH", "")])}
    ran = subprocess.run([sys.executable, "-c", LOADED], capture_output=True, text=True, timeout=120, env=env)
    said = next((line for line in ran.stdout.splitlines() if line.startswith("LOADED ")), None)
    assert said, ran.stdout + ran.stderr
    loaded = set(json.loads(said[len("LOADED "):]))
    assert "qgis._3d" in loaded or "qgis._analysis" in loaded
    # `qgis.PyQt.X` is a Python file over PyQt's own X; `qgis.utils` is Python, read by QGIS at its start.
    compiled = {name: ({name} if not name.startswith("qgis.PyQt.") else {name.replace("qgis.PyQt", qt) for qt in ("PyQt5", "PyQt6")})
                for name in _imported_in_functions() if name != "qgis.utils"}
    late = {name: _imported_in_functions()[name] for name, ones in compiled.items() if not ones & loaded}
    assert late == {}, "qgis_io/compiled.py で、プラグインを読み込むときに読む"
