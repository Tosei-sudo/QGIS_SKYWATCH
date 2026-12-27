"""The image catalog's keys of the settings file (core/setting.py)."""
from __future__ import annotations

from dataclasses import field
from typing import Any

from ..setting import setting
from .config import CatalogConfig, catalog_of, level_word_problems
from .paths import PathMapping, PathRewrite, path_mappings_of


class CatalogKeys:
    #: `imageCatalogs` shown in production (`mode` production or both; every one of a practice's settings file
    #: while practising, core/training/masters.with_practice_catalogs).
    image_catalogs: list[CatalogConfig] = setting("imageCatalogs", catalog_of, make=list, listed=True)
    #: `imageCatalogs` shown while practising only (`mode: "training"`): not in production, but to 判読練習の指導者 in
    #: the image catalog (their exercises' images; core/roles.PRACTICE_CATALOGS).
    practice_catalogs: list[CatalogConfig] = field(default_factory=list)
    #: `pathMappings`: prefixes and what they stand for, and rewrites (`pattern` / `to`) tried first.
    path_mappings: list[PathMapping | PathRewrite] = setting("pathMappings", path_mappings_of, make=list)


def level_problems(config: Any) -> list[str]:
    """機密区分: the catalogs' own words for the levels, by the levels' names."""
    return level_word_problems(config.image_catalogs, config.classification)


def practice_aside(config: Any) -> None:
    """The catalogs of 練習モード alone, out of `image_catalogs` (tsudo 2026-11-23)."""
    config.practice_catalogs = [c for c in config.image_catalogs if c.mode == "training"]
    config.image_catalogs = [c for c in config.image_catalogs if c.mode != "training"]
