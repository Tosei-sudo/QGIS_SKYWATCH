"""The practice's データの変更の記録 (core/obs/data_changes.py): its two tables, empty (分類の統合 is tried on the sample's own classes)."""
from __future__ import annotations

from .table_columns import COLUMNS

#: The settings' key of each table (core/obs/data_changes.TABLES), by its layer's number.
LAYERS = (("url", "TBL_DATA_CHANGE", "データの変更の記録"), ("items", "TBL_DATA_CHANGE_ITEM", "データの変更の中身"))


def data_change_layers() -> list[dict]:
    """The layers of the service 「DataChanges」, by the order of LAYERS."""
    return [{"id": n, "name": name, "fields": COLUMNS[table], "features": []} for n, (_key, table, name) in enumerate(LAYERS)]


__all__ = ["LAYERS", "data_change_layers"]
