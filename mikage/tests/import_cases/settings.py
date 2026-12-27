"""
Settings files for core/config.py: the examples of the documents and of the tests, their keys put together anew and a
few values spoiled (left out, another kind, a key misspelt, an entry twice), and what is read from each: every setting
that is not at its default, the problems told and the services 「接続と表の点検」 would ask, both in their order.
"""
from __future__ import annotations

import copy
import functools
import glob
import json
import os
import re
from typing import Any, Iterator

from mikage.core import config, health
from mikage.tests.import_cases.common import Draw, plain

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DATA = os.path.join(ROOT, "mikage", "tests", "data")
#: What stands where another value was.
ODD = (None, True, False, 0, 1, -1, 2.5, 90, 1e9, "", " ", "x y", "TBL", "すべて", "*", "https://gis.example/arcgis/rest/services/X/MapServer",
       "https://gis.example/arcgis/rest/services/X/FeatureServer/3", "#ff0000", "2026-12-28", "{name}", [], [1], ["a", "a"], [[]], [None], {},
       {"a": 1}, {"url": "https://gis.example/arcgis/rest/services/X/FeatureServer/9"}, {"token": "t"}, "production", "training", "sar")
#: Values of the keys no example has.
ALSO = {"analysisCacheMinutes": [0, 5, 1440, 1441, "5"], "analysisDirect": [False, True, 1], "localObservations": [False, True, "no"],
        "preload": [False, True, [], ["taxonomy"], ["catalog", "x"], {"taxonomy": False}, "taxonomy"]}
#: Texts that are no settings, or only just.
TEXTS = ("", "[]", "null", "{", "{\"a\": 1,}", "/* 閉じない", "{\"dem\": \"x\" // 1\n}", "{\"browser\": \"chrome\", /* a */ \"dem\": [,]}", "\"a\"", "{} {}")


def documented() -> Iterator[tuple[str, dict]]:
    """The settings the documents show (a whole file, or `"key": …` of one), with where."""
    for path in [os.path.join(ROOT, "README.md"), *sorted(glob.glob(os.path.join(ROOT, "docs", "**", "*.md"), recursive=True))]:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for m in re.finditer(r"```jsonc?\n(.*?)```", text, re.S):
            for block in (m.group(1), "{" + m.group(1) + "\n}"):
                try:
                    value = config.load_jsonc(block)
                except ValueError:
                    continue
                if isinstance(value, dict) and set(value) & set(config.KEYS):
                    yield f"{os.path.relpath(path, ROOT)}:{text[:m.start()].count(chr(10)) + 1}", value
                break


@functools.lru_cache(maxsize=None)
def examples() -> tuple[list[dict], dict[str, list[Any]]]:
    """The settings files to start from, and the values each key has in them."""
    with open(os.path.join(DATA, "config_builder_settings.json"), encoding="utf-8") as f:
        given = json.load(f)
    files = [*given["fine"], *given["wrong"], *(value for _at, value in documented())]
    for name in ("viewer-config.jsonc", "request_config.jsonc"):
        with open(os.path.join(DATA, name), encoding="utf-8") as f:
            files.append(config.load_jsonc(f.read()))
    values: dict[str, list[Any]] = {}
    for file in files:
        for key, value in file.items():
            values.setdefault(key, []).append(value)
    for key, more in ALSO.items():
        values.setdefault(key, []).extend(more)
    return files, values


def _places(value: Any, inside: tuple = ()) -> Iterator[tuple[Any, Any]]:
    """Every value of a settings file, by the dict or list it is in and its key there."""
    for key, v in list(value.items()) if isinstance(value, dict) else list(enumerate(value)):
        yield value, key
        if isinstance(v, (dict, list)):
            yield from _places(v)


def _spoil(draw: Draw, file: dict) -> None:
    """One value of the file made another, taken away, misspelt or doubled."""
    places = list(_places(file))
    if not places:
        return
    holder, key = draw.one(places)
    how = draw.number(0, 9)
    if how < 5:
        holder[key] = copy.deepcopy(draw.one(ODD))
    elif how == 5:
        other, there = draw.one(places)
        holder[key] = copy.deepcopy(other[there])
    elif how < 8 or isinstance(holder, list):
        if isinstance(holder, list) and how > 7:
            holder.append(copy.deepcopy(holder[key]))
        else:
            del holder[key]
    else:
        holder[f"{key}x"] = holder.pop(key)


def settings_file(draw: Draw) -> Any:
    files, values = examples()
    if draw.chance(0.3):
        file = copy.deepcopy(draw.one(files))
    else:
        keys = draw.mixed(draw.some(sorted(values), draw.one((0.03, 0.1, 0.3, 0.8))))
        file = {key: copy.deepcopy(draw.one(values[key])) for key in keys}
    for _ in range(draw.one((0, 0, 1, 1, 2, 4, 8))):
        _spoil(draw, file)
    return file


def _said(value: Any) -> Any:
    """A setting as `plain`: also those that are no dataclass (by what they hold)."""
    if isinstance(value, re.Pattern):
        return {"pattern": value.pattern, "flags": value.flags}
    try:
        return plain(value)
    except TypeError:
        if isinstance(value, (list, tuple)):
            return [_said(v) for v in value]
        if isinstance(value, dict):
            return {str(k): _said(v) for k, v in value.items()}
        held = {k: v for c in type(value).__mro__ for k in getattr(c, "__slots__", ()) if (v := getattr(value, k, None)) is not None}
        return {"is": type(value).__name__, **{k: _said(v) for k, v in sorted({**held, **getattr(value, "__dict__", {})}.items())}}


def case(seed: int) -> dict[str, Any]:
    """Seed 0: every setting of an empty file. The first ones after it: texts that are no settings."""
    if seed <= len(TEXTS):
        text = TEXTS[seed - 1] if seed else "{}"
    else:
        text = json.dumps(settings_file(Draw("settings", seed)), ensure_ascii=False)
    try:
        read, problems = config.parse_config_text(text)
    except Exception as error:  # noqa: BLE001 - what it says is the answer
        return {"raised": f"{type(error).__name__}: {error}"}
    known = config.PluginConfig()
    names = sorted(vars(read))
    return {"settings": {name: _said(getattr(read, name)) for name in names if not seed or getattr(read, name) != getattr(known, name)},
            "problems": problems,
            "services": [[t.path, t.url, t.label, t.written, t.fields] for t in health.targets(read)]}


def summary(answer: dict[str, Any]) -> str:
    if "raised" in answer:
        return "raised"
    return f"settings {len(answer['settings'])} problems {len(answer['problems'])}"
