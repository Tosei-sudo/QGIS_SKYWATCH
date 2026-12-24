"""
The records as layers (the viewer's 「レイヤーとして追加」): the living records as
points, the 不可範囲 as polygons, each thing's flow as a line, with a
field per level of the kinds (kind_1 the top class) to style and filter a
branch, and the records measured with a width as their outline (an
oriented rectangle). Times are ms (UTC); the QGIS side makes them dates.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

from .. import classification
from ..plan.api import LayerField
from .areas import ObsArea
from .flows import away_ids, flows, living, outline_of
from .geo import js_round
from .model import Observation, absent_word, quantity_of
from .taxonomy import path_of


@dataclass
class ObservationLayer:
    """Features for a layer: each a geometry (a point (lon, lat), a line of them, or a ring) and its attributes."""
    title: str
    #: `point`, `line` or `polygon`.
    geometry: str
    fields: list[LayerField]
    features: list[tuple]
    #: The field the temporal controller follows.
    time_field: Optional[str] = None
    #: Its end (a span from `time_field`), when it lasts.
    end_field: Optional[str] = None


def _levels(depth: int) -> list[LayerField]:
    return [LayerField(f"kind_{i + 1}", "string", f"分類{i + 1}") for i in range(depth)]


def _level(level: str, table: str) -> dict[str, str]:
    """機密区分 and its kinds of information, by their names."""
    return {"security_level": classification.own(table, level, part="level"), "security_category": classification.own(table, level, part="category")}


def _level_values(kind: str, depth: int) -> dict[str, str]:
    path = path_of(kind)
    return {f"kind_{i + 1}": path[i] if i < len(path) else "" for i in range(depth)}


def observation_layers(records: Iterable[Observation], areas: Iterable[ObsArea]) -> list[ObservationLayer]:
    """観測記録 (points), 不可範囲 (polygons, when any) and 観測の流れ (lines, of things seen twice or more); none without records."""
    rows = living(records)
    if not rows:
        return []
    depth = max(1, *(len(path_of(o.kind)) for o in rows))
    away = away_ids(rows)
    levels = _levels(depth)
    points = ObservationLayer("観測記録", "point", [
        LayerField("obs_id", "string", "観測ID"), LayerField("object_id", "string", "対象物ID"), LayerField("object", "string", "対象物"),
        LayerField("kind", "string", "種別"), *levels, LayerField("activity", "string", "活動"), LayerField("present", "string", "有無"),
        LayerField("quantity", "integer", "数量"), LayerField("unseen", "string", "不可の理由"), LayerField("confidence", "string", "確度"), LayerField("image_time", "date", "撮像日時"), LayerField("image_id", "string", "画像ID"),
        LayerField("image", "string", "画像"), LayerField("satellite", "string", "衛星名"), LayerField("length_m", "double", "長さ（m）"),
        LayerField("heading_deg", "double", "向き（度）"), LayerField("width_m", "double", "幅（m）"), LayerField("pixel_x", "double", "画素X"), LayerField("pixel_y", "double", "画素Y"),
        LayerField("image_file", "string", "画像ファイル"), LayerField("note", "string", "備考"), LayerField("recorded_by", "string", "記録者"), LayerField("created_at", "date", "登録日時"),
        LayerField("updated_at", "date", "更新日時"),
        # The AI result it was made from (2026-11-27).
        LayerField("source", "string", "出どころ"), LayerField("ai_layer", "string", "AI結果のレイヤー"), LayerField("ai_result_id", "string", "AI結果ID"),
        LayerField("ai_score", "double", "AI確信度"), LayerField("ai_model", "string", "AIモデル"), LayerField("ai_detected_at", "date", "AI検出日時"),
        LayerField("ai_continuation", "string", "継続の判定"),
        # 消失・不在 (2026-12-18): 「消失」 the first record not there after the thing was seen, 「不在」 any other (away_ids).
        LayerField("absence", "string", "消失・不在"), LayerField("security_level", "string", "機密区分"), LayerField("security_category", "string", "情報の種類"),
    ], [((o.lon, o.lat), {
        **_level_values(o.kind, depth), "obs_id": o.id, "object_id": o.object_id, "object": o.object_name, "kind": o.kind,
        "activity": o.activity, "present": "不可" if o.unseen else "あり" if o.present else "なし", "unseen": o.unseen,
        "quantity": quantity_of(o) or None, "confidence": o.confidence or "",
        "recorded_by": o.recorded_by or "", "image_time": o.image_time, "image_id": o.image_id, "image": o.image_name,
        "satellite": o.satellite or "", "length_m": o.length, "heading_deg": o.heading, "width_m": o.width, "pixel_x": o.pixel_x, "pixel_y": o.pixel_y,
        "image_file": o.image_file or "", "note": o.note, "created_at": o.created_at, "updated_at": o.updated_at,
        "source": o.ai.source if o.ai else "", "ai_layer": o.ai.layer if o.ai else "", "ai_result_id": o.ai.result_id if o.ai else "",
        "ai_score": o.ai.score if o.ai else None, "ai_model": o.ai.model if o.ai else "", "ai_detected_at": o.ai.detected_at if o.ai else None,
        "ai_continuation": o.ai.continuation if o.ai else "",
        "absence": "" if o.present or o.unseen else absent_word(o.id in away),
        **_level(o.level, "TBL_OBSERVATION"),
    }) for o in rows], time_field="image_time")
    out = [points]
    outlines = []
    for o in rows:
        ring = outline_of(o.lon, o.lat, o.length, o.width, o.heading) if o.present else None
        if ring:
            outlines.append(([tuple(p) for p in ring], {
                **_level_values(o.kind, depth), "obs_id": o.id, "object_id": o.object_id, "object": o.object_name, "kind": o.kind,
                "activity": o.activity, "confidence": o.confidence or "", "image_time": o.image_time, "image_id": o.image_id,
                "image": o.image_name, "length_m": o.length, "width_m": o.width, "heading_deg": o.heading,
                **_level(o.level, "TBL_OBSERVATION"),
            }))
    if outlines:
        out.append(ObservationLayer("観測の外形", "polygon", [
            LayerField("obs_id", "string", "観測ID"), LayerField("object_id", "string", "対象物ID"), LayerField("object", "string", "対象物"),
            LayerField("kind", "string", "種別"), *levels, LayerField("activity", "string", "活動"), LayerField("confidence", "string", "確度"),
            LayerField("image_time", "date", "撮像日時"), LayerField("image_id", "string", "画像ID"), LayerField("image", "string", "画像"),
            LayerField("length_m", "double", "長さ（m）"), LayerField("width_m", "double", "幅（m）"), LayerField("heading_deg", "double", "向き（度）"),
            LayerField("security_level", "string", "機密区分"), LayerField("security_category", "string", "情報の種類"),
        ], outlines, time_field="image_time"))
    hidden = [a for a in areas if a.deleted_at is None and a.unseen]
    if hidden:
        out.append(ObservationLayer("不可範囲", "polygon", [
            LayerField("area_id", "string", "不可範囲ID"), LayerField("unseen", "string", "不可の理由"), LayerField("note", "string", "備考"),
            LayerField("image_time", "date", "撮像日時"), LayerField("image_id", "string", "画像ID"), LayerField("image", "string", "画像"),
            LayerField("satellite", "string", "衛星名"), LayerField("recorded_by", "string", "記録者"), LayerField("created_at", "date", "登録日時"),
            LayerField("security_level", "string", "機密区分"), LayerField("security_category", "string", "情報の種類"),
        ], [([tuple(p[:2]) for p in a.ring], {
            "area_id": a.id, "unseen": a.unseen, "note": a.note, "image_time": a.image_time, "image_id": a.image_id,
            "image": a.image_name, "satellite": a.satellite or "", "recorded_by": a.recorded_by or "", "created_at": a.created_at,
            **_level(a.level, "TBL_OBSERVATION_AREA"),
        }) for a in hidden], time_field="image_time"))
    lines = []
    for flow in flows(rows):
        seen = [o for o in flow.observations if o.present]
        if len(seen) < 2:
            continue
        lines.append(([(o.lon, o.lat) for o in seen], {
            **_level_values(flow.kind, depth), "object_id": flow.object_id, "object": flow.name, "kind": flow.kind,
            "first": flow.first, "last": flow.last, "images": flow.seen, "distance_m": js_round(flow.distance), "activity": flow.activity,
        }))
    if lines:
        out.append(ObservationLayer("観測の流れ", "line", [
            LayerField("object_id", "string", "対象物ID"), LayerField("object", "string", "対象物"), LayerField("kind", "string", "種別"), *levels,
            LayerField("first", "date", "初出"), LayerField("last", "date", "最終"), LayerField("images", "integer", "画像数"),
            LayerField("distance_m", "double", "移動距離（m）"), LayerField("activity", "string", "最新の活動"),
        ], lines, time_field="first", end_field="last"))
    return out
