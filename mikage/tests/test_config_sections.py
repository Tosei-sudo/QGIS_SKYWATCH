"""
The settings file's keys (core/config.py SECTIONS, docs/architecture.md「設定」): each once, each
filling one PluginConfig attribute, every attribute filled by one (but DERIVED, made from
another's), and every class of keys a feature declares (core/setting.py) put into PluginConfig.
"""
import ast
import dataclasses
import pathlib

from mikage.core import config, setting


def test_each_key_fills_one_attribute():
    keys = [s.key for s in config.SECTIONS]
    attrs = [s.attr for s in config.SECTIONS]
    assert len(set(keys)) == len(keys) and len(set(attrs)) == len(attrs)
    fields = {f.name for f in dataclasses.fields(config.PluginConfig)}
    assert set(attrs) | set(config.DERIVED) == fields and not set(attrs) & set(config.DERIVED)
    assert config.KEYS == tuple(keys)


def test_a_section_read_badly_says_why():
    for s in config.SECTIONS:
        if not s.whole:
            assert config.parse_config({s.key: object()})[1], s.key


def test_every_class_of_keys_is_put_together():
    core = pathlib.Path(config.__file__).parent
    declared = {
        node.name for path in core.rglob("*.py") for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.ClassDef) and any(isinstance(x, ast.Call) and getattr(x.func, "id", "") == "setting" for x in ast.walk(node))}
    named = [c.__name__ for c in config.PluginConfig.__bases__]
    assert declared == set(named) and len(set(named)) == len(named)


def test_attributes_come_in_the_order_the_classes_are_named():
    class Later:
        b: int = setting.setting("b", lambda v, problems: v, 1)
        a: list = setting.setting("a", lambda v, problems: v, make=list)

    class Sooner:
        c: int = setting.setting("c", lambda v, problems, i: v or None, make=list, listed=True)

    @setting.put_together
    class Both(Sooner, Later):
        pass

    assert [f.name for f in dataclasses.fields(Both)] == ["c", "b", "a"]
    assert [s.key for s in setting.sections_of(Both)] == ["c", "b", "a"]
    config, problems = Both(), []
    for s in setting.sections_of(Both):
        s.read_into(config, {"b": 5, "c": [0, 7]}, problems)
    assert config == Both(c=[7], b=5) and config != Both() and Both().a is not Both().a and problems == []


def test_a_key_without_a_place_is_read_last():
    assert set(config.ORDER) <= set(config.KEYS)
    assert config.KEYS[:len(config.ORDER)] == config.ORDER
