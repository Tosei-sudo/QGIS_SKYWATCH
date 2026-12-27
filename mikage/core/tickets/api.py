"""チケット管理 as the rest of MIKAGE uses it (docs/features/tickets.md 「核」): the page's addresses and QGIS's dock."""
from __future__ import annotations

from .rules import TICKET, over_level, raised
from .service import FILE_MAX, Files, TicketDesk, TicketError
from .tables import TicketSettings, tickets_settings_of

__all__ = ["FILE_MAX", "Files", "TICKET", "TicketDesk", "TicketError", "TicketSettings", "over_level", "raised", "tickets_settings_of"]
