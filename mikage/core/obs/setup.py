"""
The observation stores the settings name, as the viewer wires them
(main.ts): the Esri stores of `observationStores` first, then the local
GeoPackage unless `localObservations` is false. Each store's kinds, activities, classification and
levels of 確度 are its own, else `observationVocabulary`'s (a class's own activities, from the
classification or its table, come before the store's); the
specification fields and the match radius are always the vocabulary's. Its
checked areas and classification go to its own layer and table when it
names them, else to the GeoPackage under its name.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Optional

from ..esri import EsriClient
from ..gpkg import GeoPackage
from ..offline import offline_of
from .data_changes import DataChanges, DataChangeSettings
from .offline_stores import OfflineAreaStore, OfflineObservationStore
from .model import ObservationStoreConfig, ObservationVocabulary, without_activities
from .stores import (
    LOCAL_LABEL, AreaStore, EsriAreaStore, EsriObservationStore, EsriTaxonomyStore, LocalAreaStore, LocalObservationStore,
    LocalTaxonomyStore, ObservationStore, TaxonomyStore,
)


@dataclass
class StoreSet:
    """A store of records with its areas, classification and vocabulary."""
    label: str
    records: ObservationStore
    areas: AreaStore
    taxonomy: TaxonomyStore
    vocabulary: ObservationVocabulary
    #: The settings' entry (None: the GeoPackage).
    config: Optional[ObservationStoreConfig] = None

    @property
    def remote(self) -> bool:
        """Whether it is asked over the network (so in a task)."""
        return self.config is not None


def store_vocabulary(config: Optional[ObservationStoreConfig], base: ObservationVocabulary) -> ObservationVocabulary:
    if config is None:
        return base
    return replace(
        base,
        kinds=list(config.kinds) if config.kinds else list(base.kinds),
        activities=list(config.activities) if config.activities else list(base.activities),
        confidences=list(config.confidences) if config.confidences else list(base.confidences),
        first_confidence=config.first_confidence if config.first_confidence is not None else base.first_confidence,
        # A store's own activities without its own classification are offered for every class.
        taxonomy=list(config.taxonomy) if config.taxonomy else without_activities(base.taxonomy) if config.activities else list(base.taxonomy),
    )


def managed_table(configs: list[ObservationStoreConfig]) -> str:
    """The URL of the classification 「データ管理」 changes: the first store's that keeps one in a table ("" none)."""
    return next((c.taxonomy_table.url for c in configs if c.taxonomy_table), "")


def store_sets(configs: list[ObservationStoreConfig], vocabulary: ObservationVocabulary, gpkg: Callable[[], GeoPackage],
               client: Callable[[], EsriClient], local: bool = True, changes: Optional[DataChangeSettings] = None) -> list[StoreSet]:
    """
    Every store, the Esri ones first, then the local one unless `local` is
    false (the sign-in is the requests' own: core/sign_in.py, QGIS's authentication configurations).
    `changes` (`dataChanges`): what was changed of the classification the first table keeps.
    """
    out: list[StoreSet] = []
    managed = managed_table(configs)
    for c in configs:
        esri = client()
        work = offline_of(esri)
        records: ObservationStore = EsriObservationStore(c, esri, None)
        if work is not None:
            # Through a server outage: the last reads, and changes kept to send (core/obs/offline_stores.py).
            records = OfflineObservationStore(records, work)
        if c.areas:
            areas: AreaStore = EsriAreaStore(f"{c.label}の不可範囲", c.areas, esri, None)
            if work is not None:
                areas = OfflineAreaStore(areas, work)
        else:
            areas = LocalAreaStore(gpkg(), c.label)
        if c.taxonomy_table:
            kept = DataChanges(esri, changes) if changes is not None and c.taxonomy_table.url == managed else None
            taxonomy: TaxonomyStore = EsriTaxonomyStore(c.taxonomy_table, esri, f"{c.label}の分類の表", None, kept)
        else:
            taxonomy = LocalTaxonomyStore(gpkg(), c.label)
        out.append(StoreSet(c.label, records, areas, taxonomy, store_vocabulary(c, vocabulary), c))
    if not local:
        return out
    db = gpkg()
    out.append(StoreSet(LOCAL_LABEL, LocalObservationStore(db), LocalAreaStore(db, LOCAL_LABEL), LocalTaxonomyStore(db, LOCAL_LABEL), vocabulary))
    return out
