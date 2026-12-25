"""
画面の部品の後始末: a window, menu, timer or tool of the plugin's deleted once Qt has the time (`deleteLater`).

PyQt lets go of an object's Python part at `deleteLater()`: Qt deletes the object itself only later, back in the event
loop. Python's garbage collection coming between them emptied the functions connected to the object's signals
(`lambda: self.…`), and the next signal called an empty one: QGIS crashed (segmentation fault; a window just closed whose
list got the keyboard focus again, found 2026-12-26). So the Python part is kept until Qt has deleted the object.

Use `delete_later(widget)`, not `widget.deleteLater()`. (`Qt.WidgetAttribute.WA_DeleteOnClose` and
`signal.connect(widget.deleteLater)` are fine: Qt calls it itself there, and Python keeps its part.)
"""
from __future__ import annotations

from typing import Dict

#: The objects on their way out, until Qt has deleted them.
_going: Dict[int, object] = {}


def delete_later(obj) -> None:
    """The object deleted once Qt is back in its event loop, its Python part kept until then."""
    key = id(obj)
    if key not in _going:
        obj.destroyed.connect(lambda *_: _going.pop(key, None))  # (not the object: it would hold itself)
        _going[key] = obj
    obj.deleteLater()
