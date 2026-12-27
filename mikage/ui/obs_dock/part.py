"""
A part of the observation dock (docs/architecture.md 大きなドックの部分): an object of its own with the
states and the widgets it works on, made by ObservationDock (ui/observation_dock.py) and deleted with it.

What is its own is `self.x`; the dock's is `self.dock.x`; another part's is asked through the dock
(`self.dock.form_part.x`), by names without an underscore. What other docks, scripts and mikage-pen may
call is on the dock itself: doors.py and outside.py.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from qgis.PyQt.QtCore import QObject

if TYPE_CHECKING:
    from ..observation_dock import ObservationDock


class Part(QObject):
    """
    One part of the dock. A QObject: once Qt deleted it, the signals its methods were connected to (a timer,
    the project's layers, the dock's widgets) no longer reach them. Under the dock's page and made before the
    widgets on it, so that it goes before them: a list on its way out must not ask a dock that is gone.
    """

    def __init__(self, dock: "ObservationDock"):
        super().__init__(dock.body.parentWidget())
        self.dock = dock
