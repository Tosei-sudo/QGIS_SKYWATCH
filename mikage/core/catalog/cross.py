"""
Searching several image catalogs as one (tsudo 2026-12-02 「登録してある画像カタログを統合して横断検索できるように
したい。同じカタログを画像なし版とあり版で登録したりするので、そこはコンフィグで考慮できるように」).

- The entries 画像カタログ's catalog box offers (`catalog_entries`): 「すべてのカタログ」 first (the catalogs not
  `crossSearch: false`, when they make two entries or more), then each catalog, the versions of one `group` as one
  entry (its name).
- A search of an entry asks each of its catalogs (`unmet`: one that cannot apply a condition is left out, not
  asked without it), and `RecordMerger` puts their images together: the versions of one image in a group (the same
  `fields.id`, spaces around and letter case aside) are one record, the one with its file's place first (else the
  first version in the settings file), its empty roles filled from the others. Catalogs of different groups are
  never merged, whatever their ids.
- The settings file read again while images are listed: they are put to their catalogs as they are now
  (`follow_settings`), a group's versions put together again.
- The list's columns (`entry_columns`): the roles any of them maps, then their `columns` (those of the same heading
  as one).
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from .. import classification
from .config import ROLE_LABELS, CatalogConfig, catalog_now
from .query import CatalogSearch
from .search import LIST_ROLES, CatalogRecord, Column, list_columns, reread

#: The entry searching every catalog at once.
ALL_LABEL = "すべてのカタログ"
#: The roles a list has a column for, in order.
_ROLES = LIST_ROLES


@dataclass(eq=False)
class CatalogEntry:
    """One choice of the catalog box: a catalog (`kind` "one"), a group's versions ("group"), or every catalog ("all")."""
    label: str
    catalogs: list[CatalogConfig]
    kind: str = "one"

    @property
    def first(self) -> CatalogConfig:
        """The catalog that stands for the entry where one is needed (a group's watch: its first version)."""
        return self.catalogs[0]

    @property
    def several(self) -> bool:
        return len(self.catalogs) > 1

    def holds(self, catalog: CatalogConfig) -> bool:
        return any(c is catalog for c in self.catalogs)

    @property
    def image_files(self) -> bool:
        """Whether any of its catalogs has image files to open."""
        return any(c.image_files for c in self.catalogs)

    @property
    def without_files(self) -> bool:
        """Whether any of its catalogs lists images without their files (`imageFiles: false`)."""
        return any(not c.image_files for c in self.catalogs)

    @property
    def keyword_fields(self) -> bool:
        return any(c.keyword_fields for c in self.catalogs)

    def keyword_labels(self) -> list[str]:
        """The headings 「フリーワード」 looks in, of every catalog (each once)."""
        return list(dict.fromkeys(label for c in self.catalogs for label in c.keyword_labels()))


def catalog_entries(catalogs: Sequence[CatalogConfig], label_of: Callable[[str], str] = lambda text: text,
                    every: bool = True, every_last: bool = False) -> list[CatalogEntry]:
    """
    The entries of `catalogs` in their order (a group where its first version is), named by `label_of` (a catalog's
    label or a group's name → its name in the box); with `every`, 「すべてのカタログ」 first (`every_last`: last; while
    practising, the sample catalog stays the first, as the tutorial has it) when the catalogs it searches (all but
    `crossSearch: false`) make two entries or more.
    """
    entries: list[CatalogEntry] = []
    groups: dict[str, CatalogEntry] = {}
    for c in catalogs:
        if c.group is None:
            entries.append(CatalogEntry(label_of(c.label), [c]))
        elif c.group in groups:
            groups[c.group].catalogs.append(c)
        else:
            groups[c.group] = CatalogEntry(label_of(c.group), [c], "group")
            entries.append(groups[c.group])
    if every:
        across = [e for e in entries if any(c.cross_search for c in e.catalogs)]
        if len(across) >= 2:
            every_entry = CatalogEntry(ALL_LABEL, [c for e in across for c in e.catalogs if c.cross_search], "all")
            entries.insert(len(entries) if every_last else 0, every_entry)
    return entries


def entry_columns(entry: CatalogEntry) -> list[Column]:
    """
    The list's columns for an entry: a catalog's own (search.list_columns); for several, the roles any maps (the
    heading of the first that maps it), then the extra `columns` by heading (`heading:<見出し>`, each once).
    """
    if not entry.several:
        return list_columns(entry.first)
    roles = []
    for role in _ROLES:
        mapping = next((c for c in entry.catalogs if c.fields.get(role)), None)
        if mapping is not None:
            roles.append(Column(role, mapping.label_of(role)))
    headings = list(dict.fromkeys(col["label"] for c in entry.catalogs for col in c.columns))
    return roles + [Column(f"heading:{h}", h) for h in headings]


def unmet(catalog: CatalogConfig, search: CatalogSearch) -> list[str]:
    """
    The conditions of `search` that `catalog` has no attribute for (their names: センサー, 角度…): searching several
    catalogs, such a one is left out rather than asked without them (every image of it, whatever the condition).
    """
    f = catalog.fields
    out = []
    for role, used in (("acquired", search.acquired_from or search.acquired_to),
                       ("registered", search.registered_from or search.registered_to),
                       ("systemRegistered", search.system_registered_from or search.system_registered_to),
                       ("sensor", search.sensor),
                       ("angle", search.max_angle is not None),
                       ("azimuth", search.azimuth_from is not None or search.azimuth_to is not None)):
        if used and not f.get(role):
            out.append(ROLE_LABELS[role])
    if search.keyword and not catalog.keyword_fields:
        out.append("フリーワード")
    return out


def image_key(image_id: str) -> str:
    """An image id as the versions of a group are matched by: spaces around, width and letter case aside."""
    return unicodedata.normalize("NFKC", image_id or "").strip().casefold()


def has_file(record: CatalogRecord) -> bool:
    """Whether the record's file can be opened: its catalog has image files and it says where."""
    return (record.catalog is None or record.catalog.image_files) and record.source is not None


#: The roles a merged record takes from the first version that has them.
_FILLED = ("geometry", "acquired", "registered", "system_registered", "sensor", "angle", "azimuth")


def _empty(v: Any) -> bool:
    return v is None or v == ""


@dataclass
class _Image:
    """A record listed and every version of it read."""
    shown: CatalogRecord
    versions: list[CatalogRecord] = field(default_factory=list)


class RecordMerger:
    """
    The images read from the catalogs of a search, each once: those of a group's versions with the same image id as
    one record (`add`). A record read again (「続きを読む」 after new images came) is not listed twice either.
    """

    def __init__(self, catalogs: Sequence[CatalogConfig]):
        #: The order of the versions in the settings file (the first is kept when none has a file).
        self._rank = {id(c): i for i, c in enumerate(catalogs)}
        self._images: dict[tuple, _Image] = {}
        #: Every record read (each version once), for the counts.
        self.read = 0

    @staticmethod
    def key(record: CatalogRecord) -> tuple:
        """What tells an image from the others: its group and id in a group, else its catalog and object id."""
        c = record.catalog
        if c is not None and c.group and record.id:
            return ("group", c.group, image_key(record.id))
        where = c.url if c is not None else ""
        if record.object_id is not None:
            return ("oid", where, record.object_id)
        return ("id", where, record.id, record.acquired)

    def add(self, records: Sequence[CatalogRecord]) -> tuple[list[CatalogRecord], list[CatalogRecord]]:
        """
        Records read: (those to list, new; those listed already that another version of changed). A version of an
        image listed makes it one record (the listed one changed in place: its row and selection stay).
        """
        new: list[CatalogRecord] = []
        changed: list[CatalogRecord] = []
        for r in records:
            key = self.key(r)
            image = self._images.get(key)
            if image is None:
                grouped = key[0] == "group"
                # A group's record is listed as a copy, rewritten as its versions come.
                shown = _copy(r) if grouped else r
                self._images[key] = _Image(shown, [r])
                self.read += 1
                new.append(shown)
                continue
            if any(v.catalog is r.catalog for v in image.versions):
                continue  # read again
            self.read += 1
            image.versions.append(r)
            self._merge(image)
            if not any(x is image.shown for x in new) and not any(x is image.shown for x in changed):
                changed.append(image.shown)
        return new, changed

    @property
    def records(self) -> list[CatalogRecord]:
        """Every image listed, in the order first read."""
        return [i.shown for i in self._images.values()]

    def follow(self, entry: CatalogEntry, catalogs: Sequence[CatalogConfig]) -> bool:
        """
        The images read put to their catalogs as they are now (`follow_settings`; `entry`: the one searched, as it is
        now), so that those read on (「続きを読む」) go together with them. Whether any changed.
        """
        self._rank = {id(c): i for i, c in enumerate(entry.catalogs)}
        changed = False
        for image in self._images.values():
            if follow_settings(image.versions, catalogs):
                changed = True
                if not any(v is image.shown for v in image.versions):
                    self._merge(image)
        return changed

    def _merge(self, image: _Image) -> None:
        _put_together(image.shown, sorted(image.versions, key=lambda v: self._rank.get(id(v.catalog), len(self._rank))))


def _put_together(shown: CatalogRecord, versions: Sequence[CatalogRecord]) -> None:
    """The record listed for the versions of an image: the first with its file, its empty roles filled from the others."""
    versions = sorted(versions, key=lambda v: not has_file(v))
    first = versions[0]
    shown.attributes, shown.id, shown.source = first.attributes, first.id, first.source
    shown.object_id, shown.catalog = first.object_id, first.catalog
    for name in _FILLED:
        setattr(shown, name, next((getattr(v, name) for v in versions if not _empty(getattr(v, name))), getattr(first, name)))
    # What was done with the 方位角 shown; with none, why there is none.
    told = [v for v in versions if v.azimuth == shown.azimuth]
    shown.azimuth_note = next((v.azimuth_note for v in told if v.azimuth is not None or v.azimuth_note), "")
    shown.level = classification.highest_value(v.level for v in versions)
    shown.other_versions = versions[1:]


def follow_settings(records: Sequence[CatalogRecord], catalogs: Sequence[CatalogConfig]) -> bool:
    """
    Records found before the settings file was read again put to their catalogs as they are now (`catalogs`: those of
    the file; config.catalog_now), in place: opened by today's `imagePatterns`, their roles by today's `fields`. One
    whose catalog is no longer there stays as it was. Whether any changed.
    """
    changed = False
    for record in records:
        stale = False
        for r in (record, *record.other_versions):
            now = catalog_now(catalogs, r.catalog) if r.catalog is not None else None
            if now is not None and now is not r.catalog:
                reread(r, now)
                stale = True
        if stale and record.other_versions:
            _put_together(record, [_copy(record), *record.other_versions])
        changed = changed or stale
    return changed


def _copy(record: CatalogRecord) -> CatalogRecord:
    return CatalogRecord(record.attributes, record.geometry, record.id, record.acquired, record.registered,
                         record.system_registered, record.sensor, record.angle, record.azimuth, record.source,
                         record.object_id, record.catalog, level=record.level, azimuth_note=record.azimuth_note)


def merge_records(records: Sequence[CatalogRecord], catalogs: Sequence[CatalogConfig]) -> list[CatalogRecord]:
    """`records` (of `catalogs`, each one's `catalog` set) with a group's versions of an image as one (RecordMerger)."""
    merger = RecordMerger(catalogs)
    merger.add(records)
    return merger.records


def versions_text(record: CatalogRecord) -> str:
    """The catalogs an image was found in (the one opened first), for the 「カタログ」 column's tip."""
    labels = [r.catalog.label for r in (record, *record.other_versions) if r.catalog is not None]
    return "・".join(dict.fromkeys(labels))


def lookup_order(catalogs: Sequence[CatalogConfig], first: Optional[CatalogEntry] = None) -> list[CatalogConfig]:
    """
    The catalogs an image id is looked for in, in turn: those of the entry chosen first, and a group's versions with
    image files before those without (画像 ID で開く opens the file where there is one); else as listed.
    """
    index = {id(c): i for i, c in enumerate(catalogs)}
    return sorted(catalogs, key=lambda c: (first is not None and not first.holds(c),
                                           bool(c.group) and not c.image_files, index[id(c)]))
