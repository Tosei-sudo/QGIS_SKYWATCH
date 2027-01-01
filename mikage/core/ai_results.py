"""
External AI results (`aiResultSources`): Esri feature layers (points or
polygons) where another AI system writes what it found in the catalog's
images. For the image opened from the catalog, its results are read by the
image id, shown, and the chosen ones recorded as observations.

The viewer has no such feature (its AI only writes, `detectionOutputs`);
the settings follow `detectionOutputs`: the layer's URL and its attribute
names by role.

The `detectionOutputs` tables (「検出結果を DB へ転記」, the plugin's and the
viewer's detections) are read back the same way (`output_source`,
tsudo 2026-11-09: one person detects, others review), their attribute names
taken from the entry's roles; `"aiResults": false` leaves one out. A result
the person's own detection layer sent there is listed once (as the layer's,
which they may still be correcting).

A result recorded as an observation (or as wrong, a checked area) names it
in its AI columns (core/obs/ai_origin.py: SOURCE, AI_LAYER, AI_RESULT_ID…;
the note is the person's, 2026-11-27), so the same result is not recorded
twice: its key (`result_tag`, `[AI:<source>#<id>]`) is made from them. A
detection layer's result already sent to a table names the table's row; one
recorded from the layer before it was sent names the layer's feature and its
run (検出日時), and is known in the table by its run and its place, until the
sending points it at the row (book.repoint_ai).

A system may run the same model again on an image, leaving the results of
every run in the table. With `fields.jobId` (the attribute naming the run) only
those of each model's latest run on the image are read (`latest_where`; tsudo
2027-01-01 「JobIDがあって、モデルが一緒だったら、最新の実行結果だけ」).
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence

from .esri import EsriClient, EsriError, LayerInfo, quote
from .obs.api import AI_DETECTED, AI_EXTERNAL, AI_REJECTED, AiOrigin
from .obs.continuation import KIND_LEVELS, Rule, Rules, default_rules
from .setting import setting
from .util import is_name, is_number, is_record, is_url, layer_url, ms_of, text_of

#: What an attribute of a result can be, by role (imageId is needed).
RESULT_ROLES = {
    "imageId": "画像ID",
    "id": "結果ID",
    "class": "クラス",
    "score": "確信度",
    "model": "モデル",
    "jobId": "ジョブID",
    "detectedAt": "検出日時",
    "name": "対象物の名前",
    "kind": "種別",
    "activity": "活動",
    "length": "長さ（m）",
    "heading": "向き（°）",
    "width": "幅（m）",
    "note": "備考",
}

_LAYER = re.compile(r"/(FeatureServer|MapServer)/\d+/?$", re.IGNORECASE)


@dataclass
class AiResultSource:
    """One `aiResultSources` entry."""
    label: str
    #: The feature layer, `…/FeatureServer/0` (points or polygons).
    url: str
    #: Attribute names by role; `imageId` is always there.
    fields: dict[str, str]
    #: A condition added to the image's (`STATUS <> 'rejected'`).
    where: Optional[str] = None
    #: Results under this score are not listed at first (0 lists all).
    min_score: float = 0.0
    #: The 種別 recorded for each class (`{"ship": "船舶"}`); a class not listed is recorded as it is.
    kinds: dict[str, str] = field(default_factory=dict)
    #: The 活動 and 確度 recorded when the result has none.
    activity: str = ""
    confidence: str = ""
    max_results: int = 2000
    #: The plugin's own detection (物体検出（AI）) read from a layer of the project, not a feature service.
    local: bool = False
    #: A `detectionOutputs` table read back (detections sent there by the plugin or the viewer).
    detections: bool = False
    #: Its own matching (継続), the keys its `continuation` writes only (rules / candidate_radius / unique / on); the
    #: rest from `aiContinuation`.
    continuation: dict[str, Any] = field(default_factory=dict)


def _attributes(fields: Any, problems: list[str], at: str) -> Optional[dict[str, str]]:
    """The attribute names by role of an entry's `fields`; None (with the reason in `problems`) without the image id's."""
    if not is_record(fields):
        problems.append(f"{at} に fields（役割ごとの属性名）なし")
        return None
    mapped: dict[str, str] = {}
    for role, name in fields.items():
        if role not in RESULT_ROLES:
            problems.append(f"{at} の fields.{role} は使用不可の役割（{' / '.join(RESULT_ROLES)}）")
        elif is_name(name):
            mapped[role] = name
        elif name not in (None, ""):
            problems.append(f"{at} の fields.{role} は属性名（英数字と _）で指定")
    if "imageId" not in mapped:
        problems.append(f"{at} に fields.imageId（画像 ID の属性名）なし")
        return None
    if "jobId" in mapped and "model" not in mapped:
        problems.append(f"{at} の fields.jobId は fields.model（モデルの属性名）と一緒に指定")
        del mapped["jobId"]
    return mapped


def ai_result_source_of(value: Any, problems: list[str], index: int) -> Optional[AiResultSource]:
    """One `aiResultSources` entry; None (with the reason in `problems`) when it cannot be used."""
    at = f"aiResultSources[{index}]"
    if not is_record(value):
        problems.append(f"{at} はオブジェクトで指定")
        return None
    url = value.get("url")
    if not is_url(url) or not _LAYER.search(url.split("?", 1)[0]):
        problems.append(f"{at} の url は …/FeatureServer/0 のようなレイヤーの URL で指定")
        return None
    mapped = _attributes(value.get("fields"), problems, at)
    if mapped is None:
        return None
    kinds: dict[str, str] = {}
    if is_record(value.get("kinds")):
        for k, v in value["kinds"].items():
            if isinstance(v, str) and v.strip():
                kinds[str(k)] = v.strip()
            else:
                problems.append(f"{at} の kinds.{k} は種別（「船舶 > 支援船」など）で指定")
    elif "kinds" in value:
        problems.append(f"{at} の kinds はクラスと種別の対応（オブジェクト）で指定")
    least = value.get("minScore")
    if "minScore" in value and not (is_number(least) and 0 <= least <= 1):
        problems.append(f"{at} の minScore は 0〜1 で指定")
    own = continuation_parts(value["continuation"], problems, f"{at} の continuation") if "continuation" in value else {}
    most = value.get("maxResults")
    label, where = value.get("label"), value.get("where")
    activity, confidence = value.get("activity"), value.get("confidence")
    return AiResultSource(
        label=label if isinstance(label, str) and label else f"AI 結果 {index + 1}",
        url=layer_url(url),
        fields=mapped,
        where=where.strip() if isinstance(where, str) and where.strip() else None,
        min_score=float(least) if is_number(least) and 0 <= least <= 1 else 0.0,
        kinds=kinds,
        activity=activity.strip() if isinstance(activity, str) else "",
        confidence=confidence.strip() if isinstance(confidence, str) else "",
        max_results=min(most, 20000) if isinstance(most, int) and not isinstance(most, bool) and most > 0 else 2000,
        continuation=own,
    )


#: A rule's keys in the settings file (`aiContinuation.rules[]`) and what each is.
RULE_KEYS = {
    "label": "名前",
    "near": "記録の位置からの距離（m）",
    "centerInRecord": "AI の重心が記録の外形の中",
    "recordInAi": "記録の位置が AI のポリゴンの中",
    "overlap": "外形の重なり率（0〜1）",
    "kind": "種別の一致（same / related / sibling / any）",
    "lengthGap": "長さの差の上限（0〜1）",
    "headingGap": "向きの差の上限（°）",
    "minScore": "AI の確信度の下限（0〜1）",
}


def _rule_of(value: Any, problems: list[str], at: str) -> Optional[Rule]:
    if not is_record(value):
        problems.append(f"{at} は条件のオブジェクトで指定")
        return None
    for key in value:
        if key not in RULE_KEYS:
            problems.append(f"{at} の {key} は使用不可の条件（{' / '.join(RULE_KEYS)}）")
    rule = Rule()
    label = value.get("label")
    if isinstance(label, str):
        rule.label = label.strip().replace("]", "")
    elif "label" in value:
        problems.append(f"{at} の label は文字列で指定")
    for key, attr, most, what in (("near", "near", 100_000, "0〜100000（m）"), ("overlap", "overlap", 1, "0〜1 "),
                                  ("lengthGap", "length_gap", 1, "0〜1 "), ("headingGap", "heading_gap", 180, "0〜180（°）"),
                                  ("minScore", "min_score", 1, "0〜1 ")):
        if key not in value or value[key] is None:
            continue
        v = value[key]
        if is_number(v) and 0 <= v <= most:
            setattr(rule, attr, float(v))
        else:
            problems.append(f"{at} の {key} は {what}で指定")
    for key, attr in (("centerInRecord", "center_in_record"), ("recordInAi", "record_in_ai")):
        if key not in value:
            continue
        if isinstance(value[key], bool):
            setattr(rule, attr, value[key])
        else:
            problems.append(f"{at} の {key} は true か false で指定")
    kind = value.get("kind")
    if isinstance(kind, str) and kind in KIND_LEVELS:
        rule.kind = kind
    elif kind not in (None, ""):
        problems.append(f"{at} の kind は {' / '.join(KIND_LEVELS)} で指定")
    if not rule.placed:
        problems.append(f"{at} に位置の条件（near・centerInRecord・recordInAi・overlap のどれか）なし")
        return None
    return rule


def continuation_parts(value: Any, problems: list[str], at: str = "aiContinuation") -> dict[str, Any]:
    """
    The keys of a matching (継続) setting it writes (`aiContinuation`, or a
    source's `continuation`): `false` matches nothing; an object of `rules`,
    `candidateRadius`, `unique` and `checkScore`.
    """
    if value is False:
        return {"on": False}
    if value is True:
        return {"on": True}
    if not is_record(value):
        problems.append(f"{at} は false かオブジェクト（rules・candidateRadius・unique・checkScore）で指定")
        return {}
    out: dict[str, Any] = {"on": True}
    for key in value:
        if key not in ("rules", "candidateRadius", "unique", "checkScore"):
            problems.append(f"{at} の {key} は使用不可のキー（rules / candidateRadius / unique / checkScore）")
    if "rules" in value:
        rules = value["rules"]
        if isinstance(rules, list):
            out["rules"] = [r for r in (_rule_of(x, problems, f"{at} の rules[{i}]") for i, x in enumerate(rules)) if r is not None]
        else:
            problems.append(f"{at} の rules は条件のオブジェクトの配列で指定")
    if "candidateRadius" in value:
        v = value["candidateRadius"]
        if is_number(v) and 0 <= v <= 100_000:
            out["candidate_radius"] = float(v)
        else:
            problems.append(f"{at} の candidateRadius は 0〜100000（m）で指定")
    if "unique" in value:
        if isinstance(value["unique"], bool):
            out["unique"] = value["unique"]
        else:
            problems.append(f"{at} の unique は true か false で指定")
    if "checkScore" in value:
        v = value["checkScore"]
        if v is None or v is False:
            # (A source's own: none of its results, whatever aiContinuation says.)
            out["check_score"] = None
        elif is_number(v) and 0 < v <= 1:
            out["check_score"] = float(v)
        else:
            problems.append(f"{at} の checkScore は 0 より大きく 1 以下の数（確信度）か false で指定")
    return out


def ai_continuation_of(value: Any, problems: list[str]) -> dict[str, Any]:
    """`aiContinuation`: the matching (継続) of every source's results, the keys it writes."""
    return continuation_parts(value, problems)


class AiResultKeys:
    #: External AI results shown for the image opened from the catalog (「外部 AI 結果」).
    ai_result_sources: list[AiResultSource] = setting("aiResultSources", ai_result_source_of, make=list, listed=True)
    #: How AI results are matched with the things of the images before and after (継続): `aiContinuation`'s keys
    #: as written (ai_results.rules_for; a source's own `continuation` wins).
    ai_continuation: dict = setting("aiContinuation", ai_continuation_of, make=dict)


def rules_for(source: AiResultSource, config: Any = None) -> Rules:
    """
    How a source's results are matched (継続): the keys the source writes,
    else `aiContinuation`'s, else the default judgement (default_rules).
    """
    base = default_rules()
    parts = dict(getattr(config, "ai_continuation", None) or {})
    parts.update(source.continuation)
    return Rules(
        rules=list(parts.get("rules", base.rules)),
        candidate_radius=parts.get("candidate_radius", base.candidate_radius),
        unique=parts.get("unique", base.unique),
        on=parts.get("on", True),
        check_score=parts.get("check_score"),
    )


#: The roles of a `detectionOutputs` table read as results (its role → the result's).
OUTPUT_ROLES = {"imageId": "imageId", "class": "class", "score": "score", "model": "model", "detectedAt": "detectedAt",
                "length": "length", "width": "width", "note": "note"}


def output_source(output: Any) -> Optional[AiResultSource]:
    """
    A `detectionOutputs` entry (core/ai/transfer.DetectionOutput) as a source
    of results: its layer, its attribute names by role; None when it is left
    out (`aiResults: false`) or does not write the image id.
    """
    if not getattr(output, "ai_results", True) or "imageId" not in output.fields:
        return None
    fields = {mine: output.fields[role] for role, mine in OUTPUT_ROLES.items() if role in output.fields}
    return AiResultSource(label=output.label, url=output.url, fields=fields, detections=True)


def result_sources(config: Any) -> list[AiResultSource]:
    """
    Where the AI results of 観測記録 are read: `aiResultSources`, then the
    `detectionOutputs` tables not already among them (a label taken is given
    「（転記先）」).
    """
    out = list(getattr(config, "ai_result_sources", []) or [])
    urls = {s.url.lower() for s in out}
    labels = {s.label for s in out}
    for output in getattr(config, "detection_outputs", []) or []:
        source = output_source(output)
        if source is None or source.url.lower() in urls:
            continue
        if source.label in labels:
            source.label = f"{source.label}（転記先）"
        urls.add(source.url.lower())
        labels.add(source.label)
        out.append(source)
    return out


NUMERIC = ("esriFieldTypeInteger", "esriFieldTypeSmallInteger", "esriFieldTypeDouble", "esriFieldTypeSingle", "esriFieldTypeBigInteger",
           "esriFieldTypeOID")


def image_where(source: AiResultSource, image_id: str, field_type: Optional[str] = None) -> str:
    """The query of one image's results: its id (a number for a numeric field), and the source's own condition."""
    name = source.fields["imageId"]
    if field_type in NUMERIC and re.fullmatch(r"-?\d+(\.\d+)?", image_id.strip()):
        clause = f"{name} = {image_id.strip()}"
    else:
        clause = f"{name} = {quote(image_id)}"
    return f"{clause} AND ({source.where})" if source.where else clause


def _superseded(groups: Sequence[dict[str, Any]], model: str, job: str) -> list[dict[str, Any]]:
    """Those of the (model, job) groups of an image's results a later run of the same model took the place of; none without a job id."""
    runs = [(text_of(_get(a, model)), text_of(_get(a, job)), ms_of(_get(a, "LAST_TIME")) or 0, _number(_get(a, "LAST_ROW")) or 0, a) for a in groups]
    latest: dict[str, tuple] = {}
    for name, run, *last, _a in runs:
        if run:
            latest[name] = max(latest.get(name, ([],)), (last, run))
    return [a for name, run, *_last, a in runs if run and latest[name][1] != run]


def latest_where(client: EsriClient, source: AiResultSource, where: str, info: LayerInfo, token: Optional[str] = None) -> str:
    """
    The query of an image's results (`where`) without those of each model's earlier runs (`fields.jobId`; as it is when none
    is set, or no model ran twice). A model's latest run is the one with the latest 検出日時 (without one, the row added
    last); results without a job id are all kept. The server is asked for the runs first: read with the others, the earlier
    ones, first in the table, would use up `maxResults`.
    """
    model, job, when = (source.fields.get(role, "") for role in ("model", "jobId", "detectedAt"))
    if not model or not job:
        return where
    types = {name.upper(): kind for name, kind in info.field_types.items()}
    missing = [name for name in (model, job) if name.upper() not in types]
    if missing:
        raise EsriError(f"外部 AI の結果の表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    stats = [{"statisticType": "max", "onStatisticField": info.object_id_field, "outStatisticFieldName": "LAST_ROW"}]
    if types.get(when.upper()) in ("esriFieldTypeDate", *NUMERIC):
        stats.append({"statisticType": "max", "onStatisticField": when, "outStatisticFieldName": "LAST_TIME"})
    answer = client.ask(f"{source.url}/query", {"where": where, "outStatistics": json.dumps(stats), "returnGeometry": "false",
                                                "groupByFieldsForStatistics": f"{model},{job}"}, token)
    groups = [x.get("attributes") or {} for x in answer.get("features") or []]
    earlier = _superseded(groups, model, job)
    if not earlier:
        return where

    def says(name: str, value: Any) -> str:
        if value is None:
            return f"{name} IS NULL"
        return f"{name} = {value if types[name.upper()] in NUMERIC else quote(str(value))}"

    kept = [f"({says(model, _get(a, model))} AND {says(job, _get(a, job))})" for a in groups if a not in earlier]
    return f"({where}) AND ({' OR '.join(kept)})"


@dataclass
class AiResult:
    """One result as read."""
    source: str
    #: The layer's object id (the result's key).
    oid: Any
    #: Its own id when the source names one, else the object id.
    key: str
    image_id: str
    cls: str
    score: Optional[float]
    model: str
    detected_at: Optional[int]
    name: str
    kind: str
    activity: str
    length: Optional[float]
    heading: Optional[float]
    note: str
    #: The Esri geometry (WGS 84) as the service gave it.
    geometry: Optional[dict[str, Any]]
    attributes: dict[str, Any]
    width: Optional[float] = None
    #: 確度 the result says (「似たものを探す」: the 見本's), '' for the source's.
    confidence: str = ""

    @property
    def tag(self) -> str:
        return result_tag(self.source, self.key)


def _get(attributes: dict[str, Any], name: Optional[str]) -> Any:
    if not name:
        return None
    if name in attributes:
        return attributes[name]
    lower = name.lower()
    return next((v for k, v in attributes.items() if k.lower() == lower), None)


def _number(value: Any) -> Optional[float]:
    if is_number(value):
        return float(value)
    if isinstance(value, str):
        try:
            n = float(value)
        except ValueError:
            return None
        return n if math.isfinite(n) else None
    return None


def result_of(source: AiResultSource, feature: dict[str, Any], oid_field: str) -> AiResult:
    """A feature of the source's layer as a result."""
    a = feature.get("attributes") or {}
    f = source.fields
    oid = _get(a, oid_field)
    own = text_of(_get(a, f.get("id")))
    score = _number(_get(a, f.get("score")))
    if score is not None and score > 1 and score <= 100:
        # Percentages.
        score = score / 100
    length = _number(_get(a, f.get("length")))
    heading = _number(_get(a, f.get("heading")))
    width = _number(_get(a, f.get("width")))
    return AiResult(
        source=source.label, oid=oid, key=own or text_of(oid), image_id=text_of(_get(a, f["imageId"])),
        cls=text_of(_get(a, f.get("class"))), score=score, model=text_of(_get(a, f.get("model"))),
        detected_at=ms_of(_get(a, f.get("detectedAt"))), name=text_of(_get(a, f.get("name"))),
        kind=text_of(_get(a, f.get("kind"))), activity=text_of(_get(a, f.get("activity"))),
        length=length if length is not None and length > 0 else None,
        heading=None if heading is None else (heading % 360 + 360) % 360,
        note=text_of(_get(a, f.get("note"))), geometry=feature.get("geometry"), attributes=dict(a),
        width=width if width is not None and width > 0 else None,
    )


def fetch(client: EsriClient, source: AiResultSource, image_id: str, token: Optional[str] = None,
          cancelled: Optional[Callable[[], bool]] = None) -> list[AiResult]:
    """The results of one image in a source (it asks the server: not on the screen's thread)."""
    info = client.layer(source.url, token)
    where = latest_where(client, source, image_where(source, image_id, info.field_types.get(source.fields["imageId"])), info, token)
    features = client.query_all(source.url, where, token, limit=source.max_results, cancelled=cancelled, cut=True)
    return [result_of(source, f, info.object_id_field) for f in features]


def result_tag(source: str, key: str) -> str:
    """A result's key: where it is (a table's label, a detection layer's run) and its id there."""
    return f"[AI:{source.replace(']', '').replace('#', '')}#{str(key).replace(']', '')}]"


def recorded_tags(items: Iterable[Any]) -> set[str]:
    """The keys of the results records (or checked areas) were made from, by their AI columns (AI_LAYER, AI_RESULT_ID)."""
    out: set[str] = set()
    for x in items:
        ai = getattr(x, "ai", None)
        # A record of another reading system (外部判読) names its system and id there, no AI result.
        if ai is not None and ai.layer and ai.result_id and not getattr(ai, "from_reading", False):
            out.add(result_tag(ai.layer, ai.result_id))
    return out


def same_run(detected_at: Optional[int], run: Optional[int]) -> bool:
    """Whether a table's result may be of a run (its 検出日時; to the second: a database may keep no less)."""
    return detected_at is None or run is None or abs(detected_at - run) < 1000


def origin_for(result: "AiResult", source: "AiResultSource", sent: Optional[tuple[str, str]] = None,
               rejected: bool = False) -> AiOrigin:
    """
    The AI columns of a record made from a result (`rejected`: of the checked area recording it as wrong):
    its source and id there; `sent`: the table (its label) and the row a detection layer's feature was sent to.
    """
    layer, key = sent if sent else (source.label, result.key)
    kind = AI_REJECTED if rejected else AI_DETECTED if (source.local or source.detections) else AI_EXTERNAL
    return AiOrigin(source=kind, layer=layer, result_id=str(key), score=result.score, model=result.model,
                    detected_at=result.detected_at)


def kind_for(result: AiResult, source: AiResultSource) -> str:
    """The 種別 a result is recorded as: its own, the class's in `kinds`, else the class."""
    if result.kind:
        return result.kind
    if result.cls in source.kinds:
        return source.kinds[result.cls]
    lower = result.cls.lower()
    return next((v for k, v in source.kinds.items() if k.lower() == lower), result.cls)


@dataclass
class ImportEntry:
    """What one result is recorded as (where: the QGIS side finds the point inside a polygon)."""
    lon: float
    lat: float
    object: str
    kind: str
    activity: str
    confidence: str
    note: str
    length: Optional[float]
    heading: Optional[float]
    #: The record of the thing (of the image before or after) this one continues (継続); None for a new thing.
    carry: Optional[Any] = None
    width: Optional[float] = None
    #: Where it is in the image's file (file, pixel x, pixel y), when found before (None: found from the image as it lies now).
    pixel: Optional[tuple] = None
    #: The building of 建物台帳 its point is in (BUILDING_ID, the AI dock's column 「建物」); '' none known (a thing carried over
    #: keeps its last record's).
    building: str = ""
    #: The result it is made from (its AI columns: SOURCE, AI_LAYER, AI_RESULT_ID…).
    ai: Optional[AiOrigin] = None
    #: The result's tag (AiResult.tag), as the lists know it.
    tag: str = ""


def import_entry(result: AiResult, source: AiResultSource, lon: float, lat: float, length: Optional[float] = None,
                 width: Optional[float] = None, sent: Optional[tuple[str, str]] = None) -> ImportEntry:
    """
    A result as an observation: its point, 種別, 活動, 確度, the result in the
    AI columns (`sent`: the table and row a detection layer's feature was sent
    to), and as its note only what the result's own note says (the note is the person's).
    """
    return ImportEntry(
        lon=lon, lat=lat, object=result.name, kind=kind_for(result, source),
        activity=result.activity or source.activity, confidence=result.confidence or source.confidence, note=result.note,
        length=result.length if result.length is not None else length, heading=result.heading,
        width=result.width if result.width is not None else width, ai=origin_for(result, source, sent), tag=result.tag,
    )


def detected_kind(cls: str, kinds: dict[str, str], taxonomy: Sequence[Any] = ()) -> str:
    """
    The 種別 a class found by the plugin's own detection is recorded as: the
    model's `kinds` entry for it (any case), else the class of the
    classification it names (its path, own name, 別名 or 英名; a model
    trained here has the classification's kinds as its classes), else the
    class as it is.
    """
    from .obs.taxonomy import class_by_name, find, kind_of, path_of

    name = (cls or "").strip()
    if not name:
        return ""
    if name in kinds:
        return kinds[name]
    lower = name.lower()
    hit = next((v for k, v in kinds.items() if k.lower() == lower), None)
    if hit:
        return hit
    items = list(taxonomy)
    path = path_of(name)
    if items and path and find(items, path) is None and len(path) == 1:
        found = class_by_name(items, path[0])
        if found:
            return kind_of(list(found))
    return kind_of(path) if path else name
