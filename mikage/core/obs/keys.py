"""The observation records' keys of the settings file (core/setting.py): their stores and words, 通報, 分担 and 引き継ぎ."""
from __future__ import annotations

from typing import Any, Optional

from ..setting import flag, setting
from ..sources import EsriSource
from .alerts import AlertSettings, alert_settings_of, level_key_problems, sensor_problems
from .assignments import assignment_source_of
from .data_changes import DataChangeSettings, data_changes_of
from .export import ExportSettings, export_settings_of
from .glossary import glossary_source_of
from .handover import HandoverSettings, handover_settings_of
from .model import (
    ObservationMap, ObservationStoreConfig, ObservationVocabulary, observation_map_of, observation_store_of, vocabulary_of,
)


class ObservationKeys:
    #: `observationStores`: the Esri layers and tables the records are kept in (core/obs/model.py).
    observation_stores: list[ObservationStoreConfig] = setting("observationStores", observation_store_of, make=list, listed=True)
    #: `localObservations`: whether the local GeoPackage is offered as a store of records (false: only `observationStores`).
    local_observations: bool = setting("localObservations", flag("localObservations", True), True)
    #: `observationVocabulary`: the words of the records (確度・活動…).
    observation_vocabulary: ObservationVocabulary = setting("observationVocabulary", vocabulary_of, make=ObservationVocabulary)
    #: `observationMap`: how the records are drawn on the map (the labels' size).
    observation_map: ObservationMap = setting("observationMap", observation_map_of, make=ObservationMap)
    #: `glossary`: the Esri table of the words the 備考 should use (備考の単語集, core/obs/glossary.py); None for none.
    glossary: Optional[EsriSource] = setting("glossary", glossary_source_of)


class DataChangeKeys:
    #: `dataChanges`: what 「データ管理」 changed of the classification (core/obs/data_changes.py); None: the tab is not there, and
    #: a class's former name is not read as what it became.
    data_changes: Optional[DataChangeSettings] = setting("dataChanges", data_changes_of)


class SharedWorkKeys:
    """通報, 観測記録の書き出し and 分担."""
    #: `alertReports`: notable records as delimited text (通報); None hides it.
    alert_reports: Optional[AlertSettings] = setting("alertReports", alert_settings_of)
    #: `observationExports`: the named formats (CSV / JSON) of 観測記録の書き出し, besides the built-in ones.
    observation_exports: Optional[ExportSettings] = setting("observationExports", export_settings_of)
    #: `assignments`: the Esri table of who holds which image (分担); None hides it.
    assignments: Optional[EsriSource] = setting("assignments", assignment_source_of)


class HandoverKeys:
    #: `handover`: how the shift handover memo (引き継ぎメモ) is written and kept.
    handover: HandoverSettings = setting("handover", handover_settings_of, make=HandoverSettings)


def review_problems(config: Any) -> list[str]:
    """
    確認の流れ without 分担: records are 作業中 until their 担当 is 完了
    (「点検して完了」), so a store with `reviews` needs `assignments` (else they
    would stay 作業中, unreported as sure and left out of 書き出し).
    """
    if config.assignments is not None:
        return []
    return [f"observationStores[{i}].reviews は assignments（分担）といっしょに指定（記録は担当の完了で確認待ちになる）"
            for i, st in enumerate(config.observation_stores) if st.reviews is not None]


def alert_problems(config: Any) -> list[str]:
    """`alertReports` pointing at a 確度 level or a satellite there is none of."""
    if config.alert_reports is None:
        return []
    # confidence.<key>: a key some 確度 level has (the vocabulary's or a store's own).
    levels = [*config.observation_vocabulary.confidences, *(c for st in config.observation_stores for c in st.confidences or [])]
    # sensorKind・satellite.<key>: read from the satellite catalogs (core/obs/alert_sensors.py).
    return [*level_key_problems(config.alert_reports, levels), *sensor_problems(config.alert_reports, config.satellite_catalogs)]
