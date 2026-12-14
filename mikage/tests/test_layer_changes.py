"""
Layers added and removed together (qgis_io/layer_changes.py, 2026-12-15 tsudo 「最近カクカクするのが増えた」):
a listener asking `later` inside `together()` works once at the end of the outermost block.
"""
import sys

from mikage.qgis_io import layer_changes


def test_outside_a_block_the_work_is_done_at_once():
    assert not layer_changes.held()
    assert layer_changes.later("k", lambda: None) is False


def test_inside_a_block_the_work_waits_for_its_end_and_is_done_once_per_key():
    done = []
    with layer_changes.together():
        assert layer_changes.held()
        for i in range(3):
            assert layer_changes.later("dock", lambda i=i: done.append(("dock", i)))
        assert layer_changes.later("other", lambda: done.append(("other", 0)))
        assert done == []
    # The last work given for a key, in the order the keys came.
    assert done == [("dock", 2), ("other", 0)]
    assert not layer_changes.held()


def test_nested_blocks_wait_for_the_outermost():
    done = []
    with layer_changes.together():
        with layer_changes.together():
            layer_changes.later("dock", lambda: done.append(1))
        assert done == []
    assert done == [1]


def test_a_failing_work_is_told_and_the_rest_still_done(monkeypatch):
    told, done = [], []
    monkeypatch.setattr(sys, "excepthook", lambda *a: told.append(a[0]))
    with layer_changes.together():
        layer_changes.later("bad", lambda: 1 / 0)
        layer_changes.later("good", lambda: done.append(1))
    assert told == [ZeroDivisionError]
    assert done == [1]


def test_work_given_while_the_block_ends_is_done_at_once():
    done = []

    def first():
        # (A listener's work changing layers again, after the block: not held any more.)
        assert layer_changes.later("again", lambda: done.append("held")) is False
        done.append("first")

    with layer_changes.together():
        layer_changes.later("k", first)
    assert done == ["first"]


def test_an_error_inside_the_block_still_ends_it():
    done = []
    try:
        with layer_changes.together():
            layer_changes.later("k", lambda: done.append(1))
            raise ValueError("opening failed")
    except ValueError:
        pass
    assert done == [1]
    assert not layer_changes.held()
