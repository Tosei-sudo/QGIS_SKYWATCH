"""The image corrections' key of the settings file (core/setting.py)."""
from __future__ import annotations

from ..setting import setting
from .rules import ImageRule, image_rules_of


class EnhanceKeys:
    #: The correction, bands and no data an image gets by its file name.
    image_rules: list[ImageRule] = setting("imageRules", image_rules_of, make=list)
