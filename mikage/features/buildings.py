"""
建物 (建物台帳, tsudo 2026-11-29: 「ミカゲとして汎用的に建物を管理したい」): the
「建物」 dock (core/buildings.py, ui/buildings_dock.py), the map's 「ここの建物」
and its port, which 見通し's 「建物ドックで開く」 uses.
"""
from __future__ import annotations

from ..ui.buildings_dock import BuildingsDock
from .base import DockSpec, Feature


class Buildings(Feature):
    def __init__(self, host):
        super().__init__(host)
        # Its port: a building shown (見通し's 「建物ドックで開く」).
        host.ports.buildings = lambda: host.docks.get("SatObsBuildings")

    def dock_specs(self) -> dict:
        iface, context, settings, window, ports = self.iface, self.context, self.host.open_settings, self.window(), self.ports
        return {"SatObsBuildings": DockSpec("建物", "buildings", lambda: BuildingsDock(iface, context, settings, ports, window))}

    def connect(self) -> None:
        # 「この建物のまわりを SAR シミュレーション」: the area about the chosen building in SAR シミュレーション's dock.
        sar = self.ports.sar_sim()
        if sar is not None:
            self.docks["SatObsBuildings"].offer_sar_sim(sar.around)

    def map_menu(self) -> dict:
        return {"ここの建物": lambda x, y: self.docks["SatObsBuildings"].building_at(x, y)}
