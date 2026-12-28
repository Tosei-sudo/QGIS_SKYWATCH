"""
What QGIS's start waits for (リファクタリング段階 4, tsudo 2026-12-28): the plugin's modules read once with few garbage
collections meanwhile, and what only an analysis, an import of 参考情報 or a sentence needs read when it is used.
"""
import subprocess
import sys

import pytest

pytest.importorskip("qgis.core")

#: Read when used, not when QGIS starts: each is long to read (many patterns, many dataclasses).
LATER = ("mikage.core.analysis_plan", "mikage.core.analysis_tree", "mikage.core.reference_import", "mikage.core.text_request", "mikage.core.ticket_draft")

CODE = """
import gc, os, sys
from qgis.testing import start_app
start_app()
import mikage
from mikage.tests.qgis_fakes import FakeIface
plugin = mikage.classFactory(FakeIface())
print("read:", *sorted(m for m in sys.modules if m.startswith("mikage.")))
print("collected after:", gc.get_threshold()[0])
plugin.initGui()
print("started:", *sorted(m for m in sys.modules if m.startswith("mikage.")))
sys.stdout.flush()
os._exit(0)
"""


def test_the_start_reads_what_it_uses_and_collects_little():
    run = subprocess.run([sys.executable, "-c", CODE], capture_output=True, text=True, timeout=120)
    said = dict(line.split(": ", 1) for line in run.stdout.splitlines() if line.startswith(("read: ", "collected after: ", "started: ")))
    assert said, run.stderr[-2000:]
    read = said["read"].split()
    assert "mikage.plugin" in read and "mikage.ui.request_dock" in said["started"].split()
    assert not [m for m in LATER if m in read + said["started"].split()]
    from mikage.qgis_io.tasks import COLLECT_AFTER

    assert int(said["collected after"]) == COLLECT_AFTER
