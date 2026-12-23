"""
Image catalogs (`imageCatalogs`): the settings (config.py), the search
conditions (query.py), searching and listing (search.py), several catalogs
as one (cross.py), 「類似画像の検索」 (similar.py), local paths (paths.py) and the areas searched over
(areas.py). Free of Qt and QGIS.
"""
from .config import ANGLE_KINDS, ROLE_LABELS, CatalogConfig, catalog_of, level_word_problems

__all__ = ["ANGLE_KINDS", "ROLE_LABELS", "CatalogConfig", "catalog_of", "level_word_problems"]
