"""
The tables each of MIKAGE's database views (VW_*: tools/arcgis/dashboard_views_oracle.sql) is made of, a view of a
view followed to its tables: a view read in an analysis has the 機密区分 of those tables (core/classification.py).
The SQL itself is not in the plugin; tests/test_classification.py compares this list with it.
"""
from __future__ import annotations

import re

_AREAS = ("TBL_AREA_CATEGORY", "TBL_NAMED_AREA", "TBL_OBSERVATION", "TBL_ORGANIZATION", "TBL_ORG_LINK", "TBL_TAXONOMY")
_HISTORY = ("TBL_REQUEST_GROUP", "TBL_REQUEST_HISTORY", "TBL_REQUEST_SHOT")
_QUOTA = ("TBL_IMAGING_QUOTA", "TBL_REQUEST_HISTORY", "TBL_REQUEST_SHOT")

VIEWS: dict[str, tuple[str, ...]] = {
    "VW_PLAN_HISTORY": _HISTORY,
    "VW_PLAN_REQUEST_DAY": _HISTORY,
    "VW_PLAN_SHOT": ("TBL_REQUEST_HISTORY", "TBL_REQUEST_SHOT"),
    "VW_PLAN_QUOTA_USAGE": _QUOTA,
    "VW_PLAN_QUOTA_MONTH": _QUOTA,
    "VW_PLAN_FIXED_POINT": ("TBL_IMAGING_REQUEST", *_HISTORY),
    "VW_OBS_RECORD": _AREAS,
    "VW_OBS_THING": _AREAS,
    "VW_OBS_IMAGE_WORK": (*_AREAS, "TBL_ASSIGNMENT", "TBL_OBSERVATION_AREA"),
    "VW_OBS_PART": (*_AREAS, "TBL_OBS_PART", "TBL_TAXONOMY_MEMBER"),
    "VW_OBS_CANDIDATE": _AREAS,
    "VW_ALERT_LOG": (*_AREAS, "TBL_ALERT_LOG"),
    "VW_NAMED_AREA_WEEK": _AREAS,
    "VW_NAMED_AREA_THING": _AREAS,
    "VW_NAMED_AREA_INOUT": _AREAS,
    "VW_NAMED_AREA_STATUS": (*_AREAS, "TBL_ALERT_LOG"),
}
_VIEW = re.compile(r"VW_[A-Z0-9_]+")


def view_of(name: str) -> str:
    """The view a table of the settings' `analysisTables` is ("MIKAGE.VW_OBS_RECORD", "VW_OBS_RECORD_2" too), "" for none of them."""
    m = _VIEW.search(name.upper())
    found = re.sub(r"_\d+$", "", m.group()) if m else ""
    return found if found in VIEWS else ""
