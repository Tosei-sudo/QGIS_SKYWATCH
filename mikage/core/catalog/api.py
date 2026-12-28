"""
画像カタログ's door (窓口) for the rest of the plugin (docs/architecture.md R2): what the other
features, the screens and the plugin import of it. Its modules import each other directly;
everything outside imports through here, so its inside can be rearranged behind it.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..door import lazy

if TYPE_CHECKING:  # the door (core/door.py): each name is imported from its module when first taken
    from . import saved_areas
    from .areas import areas_of
    from .config import catalog_now, catalog_of, CatalogConfig, MODES
    from .cross import (
        ALL_LABEL, catalog_entries, CatalogEntry, entry_columns, follow_settings, has_file, image_key, lookup_order, merge_records,
        RecordMerger, unmet, versions_text,
    )
    from .images import find_images, FolderImages, patterns_for
    from .map_icons import common_sign, icon_places, IconPlace, IMAGE_SIGN, OPTICAL_SIGN, RADAR_SIGN, sign_of, THERMAL_SIGN
    from .opened import OpenedImage, OpenedImages
    from .paths import folder_key, path_mappings_of, PathError, PathMapping, PathRewrite, possible_places, resolve_path, rewrites_of
    from .query import CatalogSearch, time_text
    from .saved_areas import read_areas, write_areas
    from .sensors import (
        KINDS, kind_word, kinds_in, OPTICAL, pick_sensors, SAR, satellite_kind, satellites_of_sensor, SensorPick, sensor_kind,
        sensor_list, sensors_named, SEPARATOR as SENSOR_SEPARATOR, words_of as sensor_words_of,
    )
    from .search import (
        catalog_info, CatalogLayerInfo, CatalogRecord, cell_text, Column, image_levels, list_columns, listed_image, place_text,
        read_catalog_layer, record_of, records_by_ids, reread, search_catalog, search_query, sensor_view_of, sensors_of, sort_records,
    )
    from .similar import rank_similar, similar_search, SimilarTolerance
    from .thumbnail import (
        Contents, contents_lines, contents_of, DEFAULT_HEIGHT, DEFAULT_WIDTH, footprint_of, is_address, thumbnail_address,
    )

__getattr__, __dir__ = lazy(__name__)

__all__ = [
    "folder_key", "read_areas", "write_areas",
    "areas_of", "catalog_info", "catalog_now", "catalog_of", "CatalogConfig", "CatalogLayerInfo", "CatalogRecord",
    "CatalogSearch", "cell_text", "Column", "Contents",
    "contents_lines", "contents_of", "DEFAULT_HEIGHT", "DEFAULT_WIDTH", "find_images", "FolderImages", "footprint_of",
    "image_levels", "is_address", "list_columns", "listed_image", "MODES", "OpenedImage", "OpenedImages",
    "path_mappings_of", "PathError", "PathMapping", "PathRewrite", "patterns_for", "place_text", "possible_places", "rank_similar", "read_catalog_layer", "record_of",
    "records_by_ids", "reread", "resolve_path", "rewrites_of", "saved_areas", "search_catalog", "search_query", "sensor_view_of",
    "sensors_of", "similar_search", "SimilarTolerance", "sort_records", "thumbnail_address", "time_text",
    "KINDS", "kind_word", "kinds_in", "OPTICAL", "pick_sensors", "SAR", "satellite_kind", "satellites_of_sensor", "SensorPick",
    "sensor_kind", "sensor_list", "sensors_named", "SENSOR_SEPARATOR", "sensor_words_of",
    "ALL_LABEL", "catalog_entries", "CatalogEntry", "entry_columns", "follow_settings", "has_file", "image_key", "lookup_order", "merge_records", "RecordMerger",
    "unmet", "versions_text",
    "common_sign", "icon_places", "IconPlace", "IMAGE_SIGN", "OPTICAL_SIGN", "RADAR_SIGN", "sign_of", "THERMAL_SIGN",
]
