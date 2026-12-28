"""
画像を開く処理を裏で (案 C の後半, tsudo 2026-12-22: 「A・B・C をすべて作る」): images over the network found and opened in a
thread, so that the screen does not stop meanwhile.

QGIS opens a raster layer where it is made: the file's header, its bands and the 2–98 % of the values its colours are
stretched over. From a share that stopped the screen 0.5 s (a large image without a pyramid 0.6 s, on a slow link
1.9 s; the 2026-12-22 bench). Made in a thread and handed to the main thread, QGIS's layer is the same.

An `Ahead` holds what a thread found (`find`) and opened (`open`); the opening on the main thread (catalog_io.open_record,
open_located) uses it while `used()`, and does itself whatever it lacks: a folder still to be chosen, files a person
chooses among. Images on this PC are opened as before, at once (`far`).
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Iterator, Optional, Sequence

from qgis.core import QgsRasterLayer
from qgis.PyQt.QtCore import QCoreApplication

from ..core.catalog.api import CatalogConfig, CatalogRecord, PathError, find_images, possible_places
from . import catalog_io, cog_io, layer_crs, local_copy_io, overviews_io, raster_facts
from .prefs import images as image_prefs

#: Whether images are opened so (off in the tests of what comes after an opening).
ON = True


class _ToChoose(Exception):
    """The folder of the path's prefix is still to be chosen (a window: on the main thread)."""


def is_far(place: str) -> bool:
    """Whether a place is a URL or on another computer (told by its name: nothing is asked of it)."""
    return re.match(r"^(https?:)?//", place, re.IGNORECASE) is not None or local_copy_io.network_place(place)


def far(record: CatalogRecord, mappings: Sequence) -> bool:
    """Whether a record's image is looked for or opened over the network."""
    source = record.source
    if not ON or source is None:
        return False
    if source.kind == "url":
        return True
    return any(is_far(place) for place in possible_places(source.value, mappings, image_prefs.path_folder))


@dataclass
class Ask:
    """An image to open: a catalog's record, and where it is when that is known (開いた画像の履歴, a card's files)."""
    catalog: CatalogConfig
    record: CatalogRecord
    where: Optional["catalog_io.RecordImages"] = None
    files: Optional[Sequence[str]] = None


def far_ones(asks: Sequence[Ask], mappings: Sequence) -> list[Ask]:
    """Those of the images asked for that are over the network."""
    return [a for a in asks if a.catalog.image_files and (
        ON and is_far(a.where.place) if a.where is not None else far(a.record, mappings))]


class Ahead:
    """What a thread found and opened of some records, for the opening on the main thread that follows."""

    def __init__(self) -> None:
        self._places: dict[tuple, object] = {}
        self._choices: dict[tuple, list[str]] = {}
        self._layers: dict[str, QgsRasterLayer] = {}
        #: Their CRSs' definitions, told while this thread lives (layer_crs.own_crs).
        self._crs: dict[str, str] = {}

    @staticmethod
    def key(record: CatalogRecord) -> tuple:
        """The record, also when it is read from the catalog again meanwhile."""
        return record.id, record.source.value if record.source is not None else ""

    # ---- in the thread ----

    def read(self, asks: Sequence[Ask], mappings: Sequence, names=None, choosing: bool = True,
             cancelled: Callable[[], bool] = lambda: False, progress: Callable[[float], None] = lambda _percent: None) -> None:
        """The images found and opened; with `choosing`, those of a folder with several are only found (a person chooses first)."""
        for i, a in enumerate(asks):
            if cancelled():
                return
            where, files = a.where, a.files
            if where is None:
                where = self.find(a.record, a.catalog, mappings, names, cancelled)
            if where is not None and not (a.where is None and choosing and several(where)):
                self.open(a.record, where, where.files if files is None else files, cancelled)
            progress(100 * (i + 1) / len(asks))

    def find(self, record: CatalogRecord, catalog: CatalogConfig, mappings: Sequence, names=None,
             cancelled: Optional[Callable[[], bool]] = None) -> Optional["catalog_io.RecordImages"]:
        """Where the record's images are (kept, or why they are not found); None when they are not, or a folder is to be chosen."""
        def no_folder(_mapping):
            raise _ToChoose()

        try:
            where = catalog_io.locate_record(record, catalog, mappings, no_folder, names,
                                             scan=lambda folder, patterns: find_images(folder, patterns, cancelled=cancelled))
        except _ToChoose:
            return None
        except PathError as error:
            self._places[self.key(record)] = error
            return None
        self._places[self.key(record)] = where
        return where

    def open(self, record: CatalogRecord, where: "catalog_io.RecordImages", files: Sequence[str] = (),
             cancelled: Callable[[], bool] = lambda: False) -> None:
        """The image at `where`, or `files` of its folder, opened as layers of the main thread."""
        paths = [catalog_io.path_in(where, rel) for rel in files] if where.files else [where.place]
        for path in paths:
            if cancelled():
                return
            layer = catalog_io.layer_at(path, record.id, record, where.is_url)
            read = overviews_io.local_path(layer) if layer.isValid() else ""
            if read:
                # What the docks ask of each image added, read here too (kept by the layer's id: raster_facts; cog_io).
                raster_facts.complex_outputs(layer.id(), read)
                cog_io.look_at(read)
            if cancelled():
                return  # (the layer goes in the thread that made it)
            self._crs[path] = layer.crs().toWkt(layer_crs.PREFERRED)
            hand_over(layer)
            self._layers[path] = layer

    # ---- on the main thread ----

    def to_choose(self, record: CatalogRecord) -> Optional["catalog_io.RecordImages"]:
        """Where the record's images are when a person is to choose among them, and has not yet; else None."""
        where = self._places.get(self.key(record))
        if not isinstance(where, catalog_io.RecordImages) or self.key(record) in self._choices:
            return None
        return where if several(where) else None

    def choose(self, record: CatalogRecord, files: Sequence[str]) -> None:
        """The images of the record's folder the person chose (none: cancelled)."""
        self._choices[self.key(record)] = list(files)

    def place(self, record: CatalogRecord) -> Optional["catalog_io.RecordImages"]:
        """Where the record's images were found (None: to be looked for now); raises the PathError they were not found for."""
        where = self._places.get(self.key(record))
        if isinstance(where, PathError):
            raise where
        return where

    def choice(self, record: CatalogRecord) -> Optional[list[str]]:
        return self._choices.get(self.key(record))

    def take(self, path: str) -> Optional[QgsRasterLayer]:
        """The layer opened for a path (once), its CRS this thread's: that of the thread that opened it goes with it."""
        layer = self._layers.pop(path, None)
        layer_crs.own_crs(layer, self._crs.get(path, ""))
        return layer

    @contextmanager
    def used(self) -> Iterator[None]:
        """While the opening it was made for goes on (in this thread)."""
        before = getattr(catalog_io.prepared, "ahead", None)
        catalog_io.prepared.ahead = self
        try:
            yield
        finally:
            catalog_io.prepared.ahead = before


def several(where: "catalog_io.RecordImages") -> bool:
    """Whether a person is asked which of the images found to open."""
    return len(where.files) > 1 or where.more


def hand_over(layer: QgsRasterLayer) -> None:
    """A layer made in this thread given to the main thread, its provider with it."""
    main = QCoreApplication.instance().thread()
    if layer.thread() is not main:
        layer.moveToThread(main)
    provider = layer.dataProvider()
    if provider is not None and provider.thread() is not main and provider.parent() is None:
        provider.moveToThread(main)
