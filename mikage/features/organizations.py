"""
組織 (組織台帳, tsudo 2026-11-30: 「組織を管理したい。モノがどこ所属とか、ネーム
ドエリアがどの組織と関係あるか、建物もそう」): the ledger (qgis_io/
organizations_io.OrgLedger, one for the plugin) and its 「組織」 dock
(ui/organizations_dock.py). The ledger is its port: the other docks' 「組織」
fields (ui/org_widgets.OrgField) read and link through it, and open an
organisation in the dock with its `show_org`.
"""
from __future__ import annotations

from ..qgis_io.organizations_io import OrgLedger
from ..ui.organizations_dock import OrganizationsDock
from .base import DockSpec, Feature


class Organizations(Feature):
    def __init__(self, host):
        super().__init__(host)
        #: 組織台帳 (qgis_io/organizations_io.OrgLedger), made as the plugin starts.
        host.org_ledger = None
        host.ports.organizations = lambda: host.org_ledger

    def start(self) -> None:
        self.host.org_ledger = OrgLedger(self.context, self.window())

    def dock_specs(self) -> dict:
        iface, context, settings, window, ports, host = self.iface, self.context, self.host.open_settings, self.window(), self.ports, self.host
        return {"SatObsOrganizations": DockSpec("組織", "organizations",
                                                lambda: OrganizationsDock(iface, context, settings, host.org_ledger, ports, window))}

    def connect(self) -> None:
        # An item's 「組織を開く」 shows the organisation here.
        self.host.org_ledger.show_org = self.docks["SatObsOrganizations"].show_org
