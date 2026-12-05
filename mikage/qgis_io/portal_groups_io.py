"""
The signed-in person's portal groups (core/portal_groups.py) kept in the
plugin's settings (`portalGroups`, JSON per portal: user, groups, when read),
so that the 依頼グループ linked to a portal group know their person at once
after a restart, and while the portal cannot be reached. Read once when the
plugin starts (`keep`); written whenever the groups are read anew.
"""
from __future__ import annotations

import json

from ..core import portal_groups
from ..core.portal_groups import PortalGroup
from .qsettings import pref, set_pref

KEY = "portalGroups"


def _load() -> dict:
    try:
        value = json.loads(pref(KEY, "") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _save(portal: str, user: str, groups: tuple, at: float) -> None:
    kept = _load()
    kept[portal] = {"user": user, "at": at, "groups": [{"id": g.id, "title": g.title, "memberType": g.member_type} for g in groups]}
    set_pref(KEY, json.dumps(kept, ensure_ascii=False))


def restore() -> int:
    """Puts the groups kept in the settings into core/portal_groups (as read then): how many portals."""
    n = 0
    for portal, v in _load().items():
        if not isinstance(v, dict) or not isinstance(v.get("groups"), list):
            continue
        groups = [PortalGroup(str(g.get("id") or ""), str(g.get("title") or ""), str(g.get("memberType") or ""))
                  for g in v["groups"] if isinstance(g, dict) and g.get("id")]
        at = v.get("at") if isinstance(v.get("at"), (int, float)) else 0.0
        portal_groups.set_known(portal, str(v.get("user") or ""), groups, float(at), tell=False)
        n += 1
    return n


def keep() -> None:
    """Restores the groups kept and keeps those read from now on."""
    restore()
    portal_groups.listen(_save)
