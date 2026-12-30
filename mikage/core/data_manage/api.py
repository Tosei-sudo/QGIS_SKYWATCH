"""データ管理's door (docs/architecture.md R2): what the rest of the plugin imports of it."""
from __future__ import annotations

from .desk import DataManageDesk, DataManageError, LABEL, stop

__all__ = ["DataManageDesk", "DataManageError", "LABEL", "stop"]
