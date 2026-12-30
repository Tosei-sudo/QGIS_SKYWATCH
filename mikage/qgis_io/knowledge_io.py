"""
What QGIS's side of ナレッジ (ui/knowledge_*.py, features/knowledge.py) asks: the desk of articles (core/knowledge, the same one
統合データ分析's tab 「ナレッジ」 asks through its 入力の窓口) as the signed-in person's.
"""
from __future__ import annotations

from ..core import edit_stamp

#: What the desk keeps for a moment between two questions (the people, the classification, the articles; its keys name the tables).
_kept: dict = {}


def usable(context) -> bool:
    """Whether the settings file has ナレッジ's tables and who uses MIKAGE is known."""
    return (context is not None and context.config is not None and getattr(context.config, "knowledge", None) is not None
            and bool(edit_stamp.user_name().strip()))


def desk_of(context, manager: bool = False):
    """The desk of articles (KnowledgeDesk); `manager`: the roles in use have 「knowledge.manage」. Its methods are called in tasks."""
    from ..core.knowledge.api import KnowledgeDesk
    from .row_files import RowFiles

    return KnowledgeDesk(context.esri(), context.config, edit_stamp.user_name(), manager, RowFiles(), _kept)
