"""The ledger of what is too much in one place (tests/complexity.py): nothing is added to it, and nothing in it grows."""
import ast
import os

import pytest

from mikage.tests import complexity


@pytest.fixture(scope="module")
def measured():
    found = complexity.measure()
    if os.environ.get("MIKAGE_UPDATE_COMPLEXITY") == "1":
        complexity.write_baseline(found)
    return found


@pytest.mark.parametrize("what, words, limit", [
    ("branches", "関数の分岐の数", complexity.BRANCHES), ("lines", "関数の行数", complexity.LINES), ("states", "1 つのクラスが持つ状態の数", complexity.STATES)])
def test_no_place_holds_more_than_it_did(measured, what, words, limit):
    found, allowed = measured[what], complexity.load_baseline()[what]
    grown = {k: f"{allowed.get(k, f'{limit} 以下')} → {n}" for k, n in found.items() if n > allowed.get(k, limit)}
    assert not grown, f"{words}が増えた（分けて {limit} 以下にする。complexity.py を参照）: {grown}"
    smaller = {k: f"{n} → {found.get(k, f'{limit} 以下')}" for k, n in allowed.items() if found.get(k, 0) < n}
    assert not smaller, f"{words}が減った分を台帳に反映（MIKAGE_UPDATE_COMPLEXITY=1 pytest mikage/tests/test_complexity.py）: {smaller}"


def test_what_is_counted():
    tree = ast.parse('''
class A:
    def f(self, x):
        self.a = self.b.c = 1
        self.d += 1
        for y in x:
            if y and x or y > 2:
                pass
            elif y:
                pass
        def inside():
            return 1 if x else 2
        return [z for z in x if z]
''')
    (_, f), (name, inside) = complexity._functions(tree)
    assert name == "A.f.inside" and complexity.branches(inside) == 2
    # 1, the loop, the two ifs, and + or, the comprehension and its if.
    assert complexity.branches(f) == 8
    assert complexity.states(tree.body[0]) == {"a", "d"}
