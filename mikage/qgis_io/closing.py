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

from typing import Dict, List

from qgis.PyQt.QtCore import QTimer

#: The objects on their way out, until Qt has deleted them; then, until it is back in its event loop.
_going: Dict[int, object] = {}
_gone: List[object] = []


def delete_later(obj) -> None:
    """The object deleted once Qt is back in its event loop, its Python part kept until then."""
    key = id(obj)
    if key not in _going:
        obj.destroyed.connect(lambda *_: _deleted(key))  # (not the object: it would hold itself)
        _going[key] = obj
    obj.deleteLater()


def _deleted(key: int) -> None:
    """
    Qt is deleting it now: let go of a little later. What it held goes with it, and a window or map of the plugin's own
    holding it as its part would be deleted in the middle of this (a crash too).
    """
    _gone.append(_going.pop(key, None))
    if len(_gone) == 1:
        QTimer.singleShot(0, _gone.clear)
