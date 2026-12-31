"""
The observation store 観測記録の取り込み（外部判読）writes to (core/observation_import_job.py: the command
import_observations.py and the function import_observations): its classification and the building ledger read once a
run, and one file's records imported (core/obs/external_import.py: what each becomes) and the result written.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Optional, Sequence

from .. import audit
from ..buildings import buildings_holding
from ..catalog.api import image_levels
from ..esri import EsriClient, EsriError
from ..job_tools import UsageError
from .class_ids import MemberIds
from .data_changes import DataChanges, former_or_none
from .external_import import (
    NEW, RESULT_SUFFIX, UPDATE, Classes, ImportFile, ImportResult, apply, parse_text, parse_value, plan, image_ids, points_of, read_file, record_query,
    thing_query,
)
from .flows import now_ms
from .model import ObservationStoreConfig
from .scope import merged
from .setup import managed_table, store_vocabulary
from .stores import EsriObservationStore, EsriTaxonomyStore
from .taxonomy import known_fields, with_ids


def store_config(config: Any, label: str = "") -> ObservationStoreConfig:
    """The `observationStores` entry written to: the one of `label`, else the first."""
    stores = config.observation_stores
    if not stores:
        raise UsageError("observationStores（観測記録の保存先）なし")
    if not label:
        return stores[0]
    found = next((c for c in stores if c.label == label), None)
    if found is None:
        raise UsageError(f"observationStores にない保存先: {label}（{'・'.join(c.label for c in stores)}）")
    return found


class ImportTarget:
    """The store a run writes to, with its classification (read once a run) and the building ledger."""

    def __init__(self, config: Any, store: ObservationStoreConfig, client: EsriClient):
        #: The settings (PluginConfig).
        self.config = config
        self.store_config = store
        self.client = client
        self.store = EsriObservationStore(store, client, None)
        self.vocabulary = store_vocabulary(store, config.observation_vocabulary)
        self._classes: Optional[Classes] = None

    @property
    def label(self) -> str:
        return self.store_config.label

    def classes(self) -> Classes:
        """The store's classification (its table, else the settings'), as the plugin saves records by it."""
        if self._classes is None:
            levels = [c.label for c in self.vocabulary.confidences]
            table = self.store_config.taxonomy_table
            if table is None:
                # The settings' classification: no ids kept for a shared store (the plugin's class_ids_kept).
                taxa = with_ids(self.vocabulary.taxonomy)
                self._classes = Classes(taxa, None, False, levels)
            else:
                settings = getattr(self.config, "data_changes", None)
                managed = settings is not None and table.url == managed_table(self.config.observation_stores)
                t = EsriTaxonomyStore(table, self.client, f"{self.label}の分類の表", None, DataChanges(self.client, settings) if managed else None)
                loaded = t.load()
                fields = t.load_fields()
                taxa = with_ids(loaded if loaded is not None else self.vocabulary.taxonomy)
                fields = fields if fields is not None else list(self.vocabulary.spec_fields)
                kept = (set(t.member_oids) if t.keeps_members
                        else {x.member(n).id for x in taxa for n in (x.members or []) if x.member(n).id})
                self._classes = Classes(taxa, MemberIds(taxa, known_fields(fields, taxa), kept), t.keeps_class_ids, levels,
                                        former_or_none(t))
        return self._classes

    def buildings(self, points: Sequence[tuple[float, float]]) -> tuple[Optional[dict], str]:
        """The building each point is in (建物台帳, not demolished; '' none), when the store keeps BUILDING_ID; and what to say."""
        s = self.config.buildings
        if s is None or not points or not self.store.keeps_building():
            return None, ""
        try:
            found = buildings_holding(self.client, s, list(points))
        except EsriError as error:
            return None, f"建物台帳は読み込み不可（{error}）。建物 ID は取り込まない（既存の記録の建物 ID はそのまま）"
        return {p: (b.id if b is not None else "") for p, b in zip(points, found)}, ""

    def levels(self, data: ImportFile) -> dict[str, str]:
        """機密区分 of the images the file's records are of, as their catalogs say (empty: the store does not keep it)."""
        if not self.store.keeps_level():
            return {}
        return image_levels(self.client, self.config.image_catalogs, image_ids(data))

    def missing_origin(self) -> list[str]:
        """The origin columns the layer lacks (SOURCE, AI_LAYER, AI_RESULT_ID): written without them."""
        f = self.store_config.fields
        wanted = {f.get(r) for r in ("aiSource", "aiLayer", "aiResultId")}
        return [n for n in self.store.missing_ai() if n in wanted]


def _now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def import_file(data: ImportFile, target: ImportTarget, save: bool = True, now: Optional[int] = None) -> ImportResult:
    """One file's records imported to the target (or only planned: `save` False). Never raises for the server: told."""
    result = ImportResult(file=data.name, system=data.system, store=target.label, dry_run=not save, time=_now_text())
    if data.problems:
        result.problems = list(data.problems)
        return result
    now = now_ms() if now is None else now
    try:
        classes = target.classes()
        query = record_query(data)
        records = target.store.find(query) if query.ids else []
        things = thing_query(data, classes.taxa, classes.former)
        if things is not None:
            records = merged(records, target.store.find(things))
    except EsriError as error:
        result.problems.append(f"保存先「{target.label}」は読み込み不可（{error}）")
        result.stopped = True
        return result
    buildings, note = target.buildings(points_of(data))
    if note:
        result.notes.append(note)
    missing = target.missing_origin()
    if missing:
        result.notes.append(f"保存先に出どころの列（{'・'.join(missing)}）なし。出どころ「外部判読」は保存不可（管理者に連絡）")
    result.outcomes = plan(data, records, classes, now, buildings, lambda o: target.store.as_kept([o])[0], target.levels(data))
    if not save:
        return result
    saved = apply(target.store, result.outcomes)
    result.stopped = saved.stopped
    written = [o for o in result.outcomes if o.action in (NEW, UPDATE)]
    if written:
        audit.record("edit", "observation-import", target.label, count=len(written),
                     detail={"system": data.system, "file": data.name, "new": sum(1 for o in written if o.action == NEW),
                             "updated": sum(1 for o in written if o.action == UPDATE)})
    return result


def write_result(path: str, result: ImportResult) -> None:
    """The result as 〈name〉.result.json (UTF-8, readable)."""
    text = json.dumps(result.as_json(), ensure_ascii=False, indent=1)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    os.replace(temp, path)


def read_data(data: Any, name: str = "") -> ImportFile:
    """A file as given to import_observations: its value (a dict), its JSON text (or bytes), or a path to it."""
    if isinstance(data, ImportFile):
        return data
    if isinstance(data, (bytes, bytearray)):
        try:
            data = bytes(data).decode("utf-8-sig")
        except UnicodeDecodeError:
            return ImportFile(name=name, problems=["UTF-8 で読み込み不可（文字コードを UTF-8 にして保存）"])
    if isinstance(data, os.PathLike):
        data = os.fspath(data)
    if isinstance(data, str):
        if data.lstrip().startswith("{"):
            return parse_text(data, name)
        if not os.path.isfile(data):
            return ImportFile(name=name or os.path.basename(data), problems=[f"ファイルなし（{data}）"])
        found = read_file(data)
        if name:
            found.name = name
        return found
    return parse_value(data, name)


def result_path(path: str) -> str:
    """Where a file's result is written: beside it, 〈name〉.result.json."""
    stem, ext = os.path.splitext(path)
    return (stem if ext.lower() == ".json" else path) + RESULT_SUFFIX
