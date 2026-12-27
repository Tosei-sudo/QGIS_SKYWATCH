"""
The settings file's keys, declared by the feature that reads them (設定の項目, docs/architecture.md「設定」):

    class TicketKeys:
        #: `tickets`: チケット管理's tables …; None: neither the tab nor the dock.
        tickets: Optional[TicketSettings] = setting("tickets", tickets_settings_of)

The class stands beside the feature's reader (a feature package's in its `keys.py`); core/config.py puts the classes
together into PluginConfig, where the attribute is `config.tickets`.
"""
from __future__ import annotations

from dataclasses import MISSING, dataclass, field, fields
from typing import Any, Callable


@dataclass(frozen=True)
class Section:
    """
    A key of the settings file: the PluginConfig attribute it fills and how its value is read (`read(value, problems)`;
    a `listed` key's items one by one, `read(item, problems, index)`, those it cannot read left out; `whole`: from the
    whole file, there or not; `after`: also given the settings read before it).
    """
    key: str
    attr: str
    read: Callable
    listed: bool = False
    whole: bool = False
    after: bool = False

    def read_into(self, config: Any, file: dict, problems: list[str]) -> None:
        """What the file says of the key, in `config` (its default stays when the key is not there)."""
        if self.whole:
            value = self.read(file, problems)
        elif self.key not in file:
            return
        elif self.listed:
            value = listed(self.key, file[self.key], self.read, problems)
        elif self.after:
            value = self.read(file[self.key], problems, config)
        else:
            value = self.read(file[self.key], problems)
        setattr(config, self.attr, value)


def setting(key: str, read: Callable, default: Any = None, *, make: Any = MISSING, listed: bool = False, whole: bool = False,
            after: bool = False) -> Any:
    """An attribute filled by a key of the settings file: `default` (or a new `make()`) while the file does not say. The rest: Section."""
    how = {"section": {"key": key, "read": read, "listed": listed, "whole": whole, "after": after}}
    return field(default=default, metadata=how) if make is MISSING else field(default_factory=make, metadata=how)


def put_together(cls: type) -> type:
    """
    `cls` as the dataclass of the keys of all the classes it is made from: their attributes, in the order the classes
    are named (a dataclass of dataclasses would take the last one's first).
    """
    declared = {name: (kind, vars(feature)[name]) for feature in cls.__bases__ for name, kind in feature.__annotations__.items()}
    cls.__annotations__ = {name: kind for name, (kind, _filled) in declared.items()}
    for name, (_kind, filled) in declared.items():
        setattr(cls, name, filled)
    return dataclass(cls)


def sections_of(config: type) -> list[Section]:
    """The keys of the settings file, in the order of the attributes they fill."""
    return [Section(attr=f.name, **f.metadata["section"]) for f in fields(config) if "section" in f.metadata]


def flag(key: str, default: bool) -> Callable[[Any, list[str]], bool]:
    """How a true / false key is read (its default when it is neither)."""
    def read(value: Any, problems: list[str]) -> bool:
        if isinstance(value, bool):
            return value
        problems.append(f"{key} は true か false で指定")
        return default
    return read


def listed(key: str, value: Any, read: Callable, problems: list[str]) -> list:
    """The items of a list key, each read on its own (those that cannot be left out, and why)."""
    if not isinstance(value, list):
        problems.append(f"{key} は配列で指定")
        return []
    return [c for c in (read(v, problems, i) for i, v in enumerate(value)) if c is not None]
