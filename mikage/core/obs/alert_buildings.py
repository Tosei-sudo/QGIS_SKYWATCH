"""
通報 of 建物台帳's state changes (tsudo 2026-11-30 「通報の方にも入れようやっぱり」,
after 「通報は、ジオフェンスと当たったら通知ドックをつかおう」): a building whose
outline meets an active geofence of 通報 and whose state became one told of
(`buildings.notice.states`, 建設中・解体済み) is a line of 通報 as a record is.
「抽出」 lists those written in the period (by when the change was written,
its 作成日時), with the records; 通知 ▸ 建物's 「通報に追加」 adds those chosen
by hand. Each goes out once: the log keeps it as a record (OBS_ID the
change's CHANGE_ID, ITEM_TYPE `buildingChange`).

The formats need nothing new: the change fills a record's sources —
`id` its CHANGE_ID, `kind` 建物 (> its 用途), `objectId` the BUILDING_ID,
`objectName` its name, `activity` the state it became, `present` false
for 解体済み, `note` 「使用中 → 解体済み（画像 B）」, `imageId` the change's
IMAGE_ID, `imageTime` its 確認日 (STATE_DATE) while the building is still in
that state (else when the change was written), `lon`/`lat` the outline's
centre, `recordedBy`/`created` who wrote it and when, `confidence` empty
— and its own (`buildingId`, `buildingName`, `stateBefore`, `stateAfter`,
`changeSource`, `item`) say it in other words.

Its importance score is its place only (the heaviest geofence it meets),
and the rule's when added by hand: the 確度, the rules table (classes of
records) and the rarity are not a building's.
"""
from __future__ import annotations

from typing import Iterable, Optional, Sequence

from .. import buildings as bl
from ..shapes import rings_overlap
from .alerts import MANUAL_RULE, AlertItem, AlertSettings, Geofence, ScoreSettings, _names_en
from .model import Observation
from .taxonomy import kind_of

#: The top of `kind` for a building (its 用途 below it).
BUILDING_KIND = "建物"


def change_note(c: bl.BuildingChange) -> str:
    """「使用中 → 解体済み（画像 B）」."""
    return f"{c.old or '（不明）'} → {c.new}" + (f"（{c.source}）" if c.source else "")


def change_record(n: bl.StateNotice, categories: Optional[dict] = None) -> Observation:
    """The change as a record, for the formats (the sources it fills: the module's docstring)."""
    c, b = n.change, n.building
    centre = b.centre if b is not None else None
    lon, lat = centre if centre is not None else (float("nan"), float("nan"))
    category = (categories or {}).get(b.category.casefold(), b.category) if b is not None and b.category else ""
    seen = b.state_date if b is not None and b.state == c.new and b.state_date else None
    at = int(c.at) if c.at is not None else 0
    return Observation(
        id=c.id or f"{bl.ID_PREFIX}CHANGE-{c.oid}", image_id=c.image, image_name="", image_time=seen if seen is not None else c.at,
        object_id=c.building, object_name=n.label, kind=kind_of([BUILDING_KIND, category] if category else [BUILDING_KIND]),
        activity=c.new, present=c.new != bl.DEMOLISHED, note=change_note(c), lon=lon, lat=lat, created_at=at, updated_at=at,
        recorded_by=c.by, updated_by=c.by, building_id=c.building,
    )


def _score(item: AlertItem, score: Optional[ScoreSettings]) -> None:
    """Its place (and, added by hand, the rule): the parts a building has."""
    if score is None:
        return
    parts = {k: v for k, v in (("area", item.area_weight), ("rule", item.rule_weight)) if v is not None}
    total = sum(score.weights.get(k, 0.0) for k in parts)
    item.parts = parts
    item.score = round(100 * sum(score.weights.get(k, 0.0) * v for k, v in parts.items()) / total, 1) if total > 0 else None


def change_items(notices: Iterable[bl.StateNotice], fences: Sequence[Geofence], settings: Optional[AlertSettings] = None,
                 categories: Optional[dict] = None, manual: bool = False) -> list[AlertItem]:
    """
    The changes as lines: the geofences each building's outline meets (those of `fences`; a building gone from the
    ledger, or without an outline, meets none), scored by `settings`. By the conditions (`manual` False), those
    meeting none are left out, and so are those below `score.minScore`; added by hand, all stay.
    """
    score = settings.score if settings is not None else None
    out = []
    for n in notices:
        b = n.building
        inside = [g for g in fences if b is not None and b.rings and rings_overlap(b.rings, g.rings)]
        if not manual and not inside:
            continue
        item = AlertItem(change_record(n, categories), list(dict.fromkeys(g.name for g in inside)) or list(n.fences),
                         [MANUAL_RULE] if manual else [], manual, area_weight=max((g.weight for g in inside), default=0.0) if fences else None,
                         rule_weight=1.0 if manual else None, areas_en=_names_en(inside), fences=inside, change=n)
        _score(item, score)
        if not manual and score is not None and item.score is not None and item.score < score.min_score:
            continue
        out.append(item)
    return out


def pick_changes(client, s: bl.BuildingSettings, settings: AlertSettings, fences: Sequence[Geofence], start: float, end: float,
                 reported: Iterable[str] = (), token: Optional[str] = None, categories: Optional[dict] = None) -> list[AlertItem]:
    """「抽出」's buildings: the state changes written in the period to a state told of (bl.alert_states), meeting a geofence, not reported yet."""
    if not fences or s.changes is None:
        return []
    done = set(reported)
    notices = bl.state_changes(client, s, int(start), bl.alert_states(s), token, fences=fences, end=end)
    return [i for i in change_items(notices, fences, settings, categories) if i.record.id not in done]
