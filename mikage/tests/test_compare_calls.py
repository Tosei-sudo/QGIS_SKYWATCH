"""scripts/compare_calls.py: inputs kept and given again, answers told the same way, and inputs changed from a seed."""
import importlib.util
import os
import pickle
import random
import sys
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("compare_calls", os.path.join(HERE, "..", "..", "scripts", "compare_calls.py"))
tool = importlib.util.module_from_spec(spec)
sys.modules["compare_calls"] = tool
spec.loader.exec_module(tool)


@dataclass
class _Row:
    name: str
    parts: list = field(default_factory=list)


class _Plain:
    def __init__(self, x) -> None:
        self.b, self.a = x, 1


def test_a_function_made_inside_another_is_kept_with_what_it_holds():
    n = 3

    def times(x, more=1):
        return x * n + more

    again = pickle.loads(tool.kept_as((times, {"f": lambda x: x + n})))
    assert again[0](2) == 7 and again[1]["f"](1) == 4


def test_answers_are_told_by_what_they_hold():
    assert tool.told(_Row("a", [1, (2.5, None)])) == tool.told(_Row("a", [1, (2.5, None)])) != tool.told(_Row("a", [1, [2.5, None]]))
    assert tool.told(_Plain("x")) == "_Plain{'a': 1, 'b': 'x'}"
    assert tool.told({3, 1, 2}) == tool.told({2, 3, 1})
    # Where an object is in memory, as a key: the same in every run.
    first, other = _Plain(1), _Plain(1)
    assert tool.told({id(first): 1}) == tool.told({id(other): 1})
    ring: list = [1]
    ring.append(ring)
    assert tool.told(ring)
    # One list in itself many times over: told in a moment, and still by all it holds.
    many, others = [1], [2]
    for _ in range(35):
        many, others = [many] * 9, [others] * 9
    assert len(tool.told(many)) < 2 * tool.LONG and tool.told(many) != tool.told(others)


def test_an_input_is_changed_from_its_seed_and_left_as_it_was():
    case = (([_Row("港", [1, 2]), _Row("沖", [])], "2026-12-28"), {"day": 3})
    before = tool.told(case)
    made = [tool.changed(random.Random(k), case, ["語"]) for k in range(60)]
    assert tool.told(case) == before
    assert len({tool.told(c) for c in made}) > 30
    assert [tool.told(c) for c in made] == [tool.told(tool.changed(random.Random(k), case, ["語"])) for k in range(60)]
    assert any(isinstance(c[0][0], list) and c[0][0] and isinstance(c[0][0][0], _Row) and c[0][0][0] is not case[0][0][0] for c in made)
