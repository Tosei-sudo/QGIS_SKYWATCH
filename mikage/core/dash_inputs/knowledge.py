"""
ナレッジ's addresses (`mikage/input/knowledge/…`: docs/features/knowledge.md 「窓口」), for 統合データ分析's tab 「ナレッジ」: each hands its
body or its query to core/knowledge's KnowledgeDesk as the person using MIKAGE. The pictures taken from 観測記録 are cut here:
the record found in 観測記録's book, its image as the 表示の窓口 cuts it (core/dash_views/obs_flow.py `chip`).
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from .. import classification
from ..esri import EsriError
from ..knowledge.api import KnowledgeDesk, KnowledgeError
from ..named_areas import areas_at, settings_for
from ..obs.api import RecordQuery, kind_of, path_of
from .common import Ask, InputError, field_of, image_of, number, sensor_kind_of, text

LABEL = "ナレッジ"
DAY = 86_400_000
#: The records offered to take a picture from, how far back they are looked for (days, until there are enough), and the most kept.
SPANS_DAYS, ENOUGH, RECORDS = (30, 120, 365, 3650), 40, 120
#: A picture cut from an image (px a side), and how wide it shows of a thing of a known length (times it) or of none (m).
CHIP_PX, AROUND, CHIP_M = 480, 2.2, 250


def desk_of(ask: Ask) -> KnowledgeDesk:
    files = getattr(ask.env, "files_of_rows", None)
    try:
        return KnowledgeDesk(ask.client(), ask.config(), ask.user(), ask.env.allows("knowledge.manage"), files() if files is not None else None,
                             ask.kept.setdefault("knowledge", {}), lambda: ask.now)
    except KnowledgeError as error:
        raise InputError(str(error)) from None


def _routed(work: Callable[[Ask, KnowledgeDesk, dict], Any], body: bool, told: bool = True) -> Callable[[Ask, Any], Any]:
    """`told`: QGIS reads ナレッジ again when it wrote (not for what one is writing still: a draft goes every few seconds)."""
    def route(ask: Ask, given: Any) -> Any:
        desk = desk_of(ask)
        # (A query's values come as lists: one each, but the 種別 of a record with 候補の種別 and the links whose 諸元 are asked.)
        value = (given if isinstance(given, dict) else {}) if body else {
            k: v if k in ("kind", "links") else v[0] if isinstance(v, (list, tuple)) and v else v for k, v in ask.query.items()}
        try:
            return work(ask, desk, value)
        except (KnowledgeError, EsriError) as error:
            raise InputError(str(error)) from None
        finally:
            if desk.written and told:
                ask.env.changed("knowledge", [])

    return route


def _asked(name: str) -> Callable[[Ask, KnowledgeDesk, dict], Any]:
    return lambda _ask, desk, value: getattr(desk, name)(value)


# ---- from 観測記録 -------------------------------------------------------------------------------------


def _seen(o: Any) -> bool:
    return o.present and not o.unseen and bool(o.image_id)


def records(ask: Ask, _desk: KnowledgeDesk, value: Mapping[str, Any]) -> dict[str, Any]:
    """{kind (one 種別), member?}: the records of a class to take a picture from, the newest first: [{id, name, kind, image, time, …}]."""
    kinds = value.get("kind")
    kind = text(kinds[0] if isinstance(kinds, (list, tuple)) and kinds else kinds)
    if not kind:
        raise InputError("分類を選択")
    member, found = text(value.get("member"), 64), []
    for days in SPANS_DAYS:
        query = RecordQuery(kinds=(kind_of(path_of(kind)),), start=ask.now - days * DAY, living=True)
        got = ask.env.run("実例にする記録の取得", lambda book, q=query: list(book.fetch(q)), read=True)
        found = [o for o in got if _seen(o) and (not member or o.member_id == member)]
        if len(found) >= ENOUGH:
            break
    found.sort(key=lambda o: -(o.image_time or o.created_at or 0))
    return {"records": [{"id": o.id, "name": o.object_name, "kind": o.kind, "image": o.image_id, "imageName": o.image_name, "time": o.image_time,
                         "satellite": o.satellite, "confidence": o.confidence, "lon": o.lon, "lat": o.lat, "span": _span(o), "file": o.image_file,
                         "px": o.pixel_x, "py": o.pixel_y, "level": o.level} for o in found[:RECORDS]], "cut": len(found) > RECORDS}


def _span(o: Any) -> int:
    return round(min(max((o.length or 0) * AROUND, 60), 3000)) if o.length else CHIP_M


def _of_record(ask: Ask, value: Mapping[str, Any]) -> dict[str, Any]:
    """The picture of a record ({obs, span?}) cut from its image, and what is told of it, as KnowledgeDesk.figure_add takes them."""
    i = text(value.get("obs"), 64)
    if not i:
        raise InputError("観測記録を選択")
    found = ask.env.run("観測記録の取得", lambda book: next(iter(book.fetch(RecordQuery(ids=(i,)))), None), read=True)
    if found is None:
        raise InputError("観測記録なし（削除済み）")
    views = ask.env.views()
    if views is None:
        raise InputError("画像の切り抜きは使用不可（写真を貼り付けて追加）")
    image = image_of(ask, {"id": found.image_id, "name": found.image_name, "time": found.image_time, "sensor": found.satellite})
    query = {"image": found.image_id, "name": found.image_name, "lon": found.lon, "lat": found.lat, "span": number(value.get("span")) or _span(found),
             "size": CHIP_PX, "file": found.image_file, "px": found.pixel_x, "py": found.pixel_y}
    status, answer = views.handle("GET", "/obs_flow/chip", {k: [str(v)] for k, v in query.items() if v not in (None, "")}, None)
    if status != 200:
        raise InputError(f"画像の切り抜きに失敗: {field_of(field_of(answer, 'error'), 'message') or status}")
    return {"bytes": answer.data, "name": f"{found.object_name or '記録'}.png", "obs": found.id, "image": found.image_id, "imageTime": image.time or found.image_time,
            "satellite": found.satellite or image.satellite, "sensorType": _sensor_type(ask, found.satellite or image.satellite), "place": _place(ask, found.lon, found.lat),
            "kind": found.kind, "level": classification.highest_value([found.level, image.level])}


def _sensor_type(ask: Ask, satellite: str) -> str:
    """光学・SAR… ('' not known, or it cannot be asked now)."""
    try:
        return sensor_kind_of(ask, satellite) if satellite else ""
    except EsriError:
        return ""


def _place(ask: Ask, lon: float, lat: float) -> str:
    """The smallest named area a record is in ('' none, or it cannot be asked now)."""
    settings = settings_for(ask.config())
    try:
        return next((a.name for a in areas_at(ask.client(), settings, lon, lat) if a.name), "") if settings is not None else ""
    except EsriError:
        return ""


def figure_from_obs(ask: Ask, desk: KnowledgeDesk, value: Mapping[str, Any]) -> dict[str, Any]:
    """{article, id?, obs, span?}: a picture cut from a record's image, kept with the article. {figure}."""
    return desk.figure_add({**_of_record(ask, value), "article": value.get("article"), "id": value.get("id")})


def example(ask: Ask, desk: KnowledgeDesk, value: Mapping[str, Any]) -> dict[str, Any]:
    """{article, id?, obs, span?, caption}: 実例に追加 (KnowledgeDesk.example) of a record."""
    return desk.example({**_of_record(ask, value), "article": value.get("article"), "id": value.get("id"), "caption": value.get("caption")})


READS = ("home", "list", "article", "specs", "revision", "figure", "uncovered", "notices")
WRITES = ("discard", "withdraw", "save", "decide", "checked", "archive")
QUIET = ("draft", "figure_add")
ROUTES = {
    **{("GET", f"/{n}"): _routed(_asked(n), False) for n in READS},
    ("GET", "/for"): _routed(_asked("fitting"), False),
    ("GET", "/records"): _routed(records, False),
    **{("POST", f"/{n}"): _routed(_asked(n), True) for n in WRITES},
    **{("POST", f"/{n}"): _routed(_asked(n), True, told=False) for n in QUIET},
    ("POST", "/manager"): _routed(_asked("set_manager"), True),
    ("POST", "/figure_from_obs"): _routed(figure_from_obs, True, told=False),
    ("POST", "/example"): _routed(example, True),
}

__all__ = ["LABEL", "ROUTES", "desk_of"]
