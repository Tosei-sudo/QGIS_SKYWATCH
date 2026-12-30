"""チケット管理 as the rest of MIKAGE uses it (docs/features/tickets.md 「核」): the page's addresses, QGIS's dock, and what
稼働の確認 writes by itself (machine.py)."""
from __future__ import annotations

from .machine import put_ticket, say_in_ticket
from .people import People, load_people
from .rules import TICKET, over_level, raised
from .service import FILE_MAX, Files, TicketDesk, TicketError
from .tables import TicketSettings, tickets_settings_of

__all__ = ["FILE_MAX", "Files", "People", "TICKET", "TicketDesk", "TicketError", "TicketSettings", "load_people", "over_level", "put_ticket",
           "raised", "say_in_ticket", "tickets_settings_of"]
