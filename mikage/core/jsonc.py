"""JSONC: JSON with comments (`//`, `/* */`) and trailing commas, as the settings file and the plan files are written."""
from __future__ import annotations

import json
from typing import Any


class JsoncError(ValueError):
    """The text is not JSON (with comments)."""


def strip_jsonc(text: str) -> str:
    """JSON of a JSONC text: comments and trailing commas removed (strings untouched)."""
    out: list[str] = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
            i += 1
            continue
        if c == '"':
            in_string = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end < 0 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise JsoncError("閉じていないコメント")
            # Keep line numbers for error messages.
            out.append("\n" * text.count("\n", i, end))
            i = end + 2
        else:
            out.append(c)
            i += 1
    # Trailing commas: a comma followed (after blanks) by } or ], outside strings.
    s = "".join(out)
    result: list[str] = []
    in_string = False
    i = 0
    while i < len(s):
        c = s[i]
        if in_string:
            result.append(c)
            if c == "\\" and i + 1 < len(s):
                result.append(s[i + 1])
                i += 2
                continue
            if c == '"':
                in_string = False
        elif c == '"':
            in_string = True
            result.append(c)
        elif c == ",":
            j = i + 1
            while j < len(s) and s[j] in " \t\r\n":
                j += 1
            if j < len(s) and s[j] in "}]":
                i += 1
                continue
            result.append(c)
        else:
            result.append(c)
        i += 1
    return "".join(result)


def load_jsonc(text: str) -> Any:
    """The value of a JSON (or JSONC) text; raises JsoncError with the place when it cannot be read."""
    if text.startswith("﻿"):
        text = text[1:]
    try:
        return json.loads(strip_jsonc(text))
    except json.JSONDecodeError as error:
        raise JsoncError(f"JSON として読み込み不可（{error.lineno} 行 {error.colno} 列: {error.msg}）") from error
