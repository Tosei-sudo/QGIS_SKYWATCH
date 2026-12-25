"""
Images of the image catalogs by their id, for the 表示 parts (画像を見る): the record found in the
catalogs in the order 「画像 ID で開く」 looks (a group's version with files first), and what the
env found of its files (ViewEnv.image: QGIS's through `pathMappings` and folders, the plain env's
as the record writes them), each read where the map shows it (`placed_file`: a record put on it on a
dashboard is where 観測記録 would have put it).
"""
from __future__ import annotations

import os
from typing import Any, Callable, Optional, Sequence

from ..catalog.api import lookup_order, records_by_ids
from ..util import ms_of
from .common import Ask, FoundImage, Placed, ViewError
from .raster import file_label, gdal_path


def find_record(catalogs: Sequence[Any], client: Any, image_id: str) -> tuple[Any, Any]:
    """(record, catalog) of an image id: the first catalog that has it, in 「画像 ID で開く」's order. ViewError when none has."""
    image_id = (image_id or "").strip()
    if not image_id:
        raise ViewError("画像 ID なし")
    with_ids = [c for c in catalogs if c.fields.get("id")]
    if not with_ids:
        raise ViewError("画像 ID で検索可能な画像カタログなし（管理者に連絡: fields.id）")
    failed = ""
    for catalog in lookup_order(with_ids):
        try:
            found = records_by_ids(client, catalog, [image_id], None)
        except Exception as error:  # noqa: BLE001 (the next catalog may have it; told when none has)
            failed = f"{catalog.label}: {error}"
            continue
        if found:
            return found[0], catalog
    raise ViewError(f"{image_id} は画像カタログになし" + (f"（{failed}）" if failed else ""))


def found_image(record: Any, catalog: Any, files: Sequence[tuple[str, str]]) -> FoundImage:
    """What the part is told of an image found: its id, files, time and catalog."""
    return FoundImage(record.id, list(files), ms_of(record.acquired) if record.acquired not in (None, "") else None, catalog.label,
                      record.level)


def files_as_written(record: Any, exists: Callable[[str], bool] = os.path.isfile) -> list[tuple[str, str]]:
    """The record's file as the catalog writes it (no `pathMappings`, no folders looked into): the plain env's."""
    source = record.source
    if source is None:
        raise ViewError(f"{record.id or '画像'} の画像の場所が不明")
    if source.kind == "path" and not exists(source.value):
        raise ViewError(f"ファイルなし（{source.value}）")
    return [(source.value, file_label(source.value))]


def image_of(catalogs: Sequence[Any], client: Any, image_id: str,
             files: Optional[Callable[[Any, Any], list]] = None) -> FoundImage:
    """An image by its id with its files (`files(record, catalog)`: the env's way; as written without)."""
    record, catalog = find_record(catalogs, client, image_id)
    if not catalog.image_files:
        raise ViewError(f"{record.id} は画像ファイルのない画像カタログ（{catalog.label}）の画像")
    found = files(record, catalog) if files is not None else files_as_written(record)
    if not found:
        raise ViewError(f"{record.id} のファイルが見つからない")
    return found_image(record, catalog, found)


def open_layers(ask: Ask) -> list[dict]:
    """The images open in QGIS (LOOKS["image_layers"] of ui/dash_views_web.py), [] without QGIS."""
    try:
        return [x for x in ask.qgis("image_layers") or [] if isinstance(x, dict) and x.get("path")]
    except ViewError:
        return []


def layer_placed(layer: dict) -> Placed:
    """An image open in QGIS as its layer shows it (moved, corrected)."""
    return Placed(str(layer["path"]), str(layer.get("note") or ""), str(layer.get("model") or ""), tuple(layer.get("options") or ()),
                  str(layer.get("own") or ""), tuple(layer.get("shift") or ()))


def same_file(label: str, wanted: str) -> bool:
    """A file of the image is the record's (IMAGE_FILE: a catalog folder's file below it, else the file's name)."""
    a, b = label.replace("\\", "/").strip("/").lower(), wanted.replace("\\", "/").strip("/").lower()
    return bool(b) and (a == b or a.endswith("/" + b) or b.endswith("/" + a) or os.path.basename(a) == os.path.basename(b))


def placed_in(layers: Sequence[dict], found: FoundImage, index: int) -> Optional[Placed]:
    """A file of an image as its layer among `layers` (open_layers) shows it, None when it is not open."""
    if found.placed is not None:
        return found.placed
    path, label = found.files[index]
    label = label or file_label(path)
    for x in layers:
        # (`of`: the image and the file of it the layer shows, as クイック幾何補正 names them: a joined image's scene its own.)
        image, file = x.get("of") or ("", "")
        if image and image == found.id and same_file(str(file), label):
            return layer_placed(x)
    return None


def placed_shut(ask: Ask, found: FoundImage, index: int) -> Placed:
    """A file of an image as QGIS would place it when opened (ViewEnv.placed)."""
    path, label = found.files[index]
    return ask.env.placed(found.id, gdal_path(path), label or file_label(path))


def placed_file(ask: Ask, found: FoundImage, index: int) -> Placed:
    """
    A file of an image as the map shows it: as its layer does while it is open in QGIS (moved by 位置ずらし, corrected now),
    else as QGIS would place it when opened.
    """
    return placed_in(open_layers(ask), found, index) or placed_shut(ask, found, index)


__all__ = [
    "files_as_written", "find_record", "found_image", "image_of", "layer_placed", "open_layers", "placed_file", "placed_in",
    "placed_shut", "same_file",
]
