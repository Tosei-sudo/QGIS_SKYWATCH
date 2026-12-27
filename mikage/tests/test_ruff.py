"""
The Python code read by ruff for what is wrong whatever the style (ruff.toml): a name there is none of, an import or a
variable nobody uses, a definition written twice. By itself: `python3 -m ruff check` (`--fix` takes the unused imports out).
"""
import importlib.util
import os
import subprocess
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.mark.skipif(importlib.util.find_spec("ruff") is None, reason="ruff がない（pip install -r requirements-test.txt）")
def test_ruff_finds_nothing():
    if not os.path.exists(os.path.join(REPO, "ruff.toml")):
        pytest.skip("プラグインだけの写し（リポジトリではない）")
    done = subprocess.run([sys.executable, "-m", "ruff", "check", "--no-cache", "--output-format", "concise", "."], cwd=REPO, capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, f"ruff が見つけたもの（python3 -m ruff check）:\n{done.stdout}{done.stderr}"
