"""
「外形の入力」 (tsudo 2027-01-01: 「観測記録が、1または2点の時、3点に加工するツールが欲しいな」「作業リストがあって、もう無心に画像を囲っていく
Webツールみたいな」; 「とりあえずSAMは組み込まなくていいや」): a screen of the 統合データ分析 page where the records without a width are
measured on their images one after another: 後端 → 前端 → 側面 on one of one point, 側面 on one of two.

* The list (`list`): core/obs/unmeasured.py, by conditions, with each record's shape on another image (`before`: 前回の外形).
* The picture: the chip of 「対象物の流れ」 (core/dash_views/obs_flow.py), its middle the record. What is pressed comes as metres from that
  middle (east, north), so a picture of an image moved since (位置ずらし) is measured as it is seen.
* Saved (`save`) by 観測記録's book in the dock's queue: length, width, heading, and of one measured from the start its place and
  pixel. The rest of the record stays, its 確認の状態 too; the image's 担当 is not taken (nothing is read again, only measured).
  A record changed since it was listed is left as it is.
* Taken back (`back`): as it was before it was first measured here (kept while MIKAGE runs).
* Kept on this PC (outline_kept.py): the records put off, how many were measured today, the conditions last used.
"""
from __future__ import annotations

import math
import threading
from collections import OrderedDict
from typing import Any, Mapping, Optional, Sequence

from .. import errors
from ..esri import EsriError
from ..named_areas import area_of, area_sort_key, read_shapes, settings_for
from ..obs.api import (
    EsriObservationStore, NamedArea, Observation, RecordQuery, Unmeasured, bearing, find_unmeasured, get_distance, inside, measured_before, outline_points, rings_box, side_points, unmeasured_by,
)
from ..together import read_together
from .common import Ask, InputError, field_of, number, text, texts, whole, wrote
from .obs_edit import kinds_of
from .obs_image import FEATURE, files_of, full_value, target_of
from .outline_kept import Kept

LABEL = "外形の入力"
#: The records listed at once (the page asks for the next ones before they run out).
MOST = 200
#: The images left out at most (not readable on this PC), the classes and the 衛星 of a condition.
MOST_IMAGES, MOST_KINDS, MOST_NAMES = 2000, 50, 200
#: The longest and the shortest a thing may be (m), as 「観測記録の作成」; how far from the record's place a point may be.
LONGEST_M, SHORTEST_M, FAR_M = 5000.0, 0.1, 20000.0
#: Two 更新日時 within this (ms) are of the same save (a service that keeps whole seconds).
SLACK_MS = 1000
#: How many records are kept as they were (`back`).
MOST_KEPT = 2000
#: What a measure changes of a record.
SHAPE = ("lon", "lat", "length", "width", "heading", "image_file", "pixel_x", "pixel_y")

_lock = threading.Lock()


class _Here:
    """What the screen keeps between requests."""

    def __init__(self, folder: str):
        self.kept = Kept(folder)
        #: {record id: its SHAPE before it was first measured here}.
        self.was: OrderedDict[str, dict[str, Any]] = OrderedDict()


def _here(ask: Ask) -> _Here:
    with _lock:
        here = ask.kept.get("outline")
        if here is None:
            here = ask.kept["outline"] = _Here(ask.env.folder())
        return here


def _store_key(book: Any) -> str:
    config = getattr(book.store, "config", None)
    return getattr(config, "url", None) or book.store.label


def _source(ask: Ask, book: Any) -> Any:
    """Where the list is read from: the 保存先's layer, or the records of a store on this computer."""
    config = getattr(book.store, "config", None)
    if getattr(config, "url", None):
        return EsriObservationStore(config, ask.client())
    if not book.loaded:
        ask.env.run("観測記録の取得", lambda b: b.reload(), read=True)
    with book.lock:
        return list(book.records)


def _said(error: EsriError) -> InputError:
    return InputError(f"観測記録の取得に失敗: {errors.detailed(error)}")


# ---- what can be chosen ------------------------------------------------------------------------------------------------


def state(ask: Ask, _body: Any = None) -> dict:
    """What the screen needs first: the 保存先, the conditions last used, how many were measured today."""
    ask.need(FEATURE, LABEL)
    book, here = ask.book(), _here(ask)
    key = _store_key(book)
    return {"store": book.store.label, "where": here.kept.conditions(key), "today": here.kept.count(key)}


def _named(ask: Ask) -> list[dict[str, str]]:
    """The 地域 to choose from ([] without a layer of them)."""
    settings = settings_for(ask.config())
    if settings is None:
        return []
    client, source = ask.client(), settings.areas
    oid = client.layer(source.url).object_id_field
    areas = [area_of(r.get("attributes") or {}, source.fields, oid) for r in client.query_all(source.url, source.where or "1=1", geometry=False)]
    return [{"id": str(a.oid), "name": a.name or a.id, "kind": a.kind} for a in sorted(areas, key=area_sort_key) if a.active and a.oid is not None and (a.name or a.id)]


def choices(ask: Ask, _body: Any) -> dict:
    """What the conditions offer, with how many records without a width each has: classes, 衛星, 記録者 and 地域."""
    ask.need(FEATURE, LABEL)
    book = ask.book()
    store, every = _source(ask, book), Unmeasured()

    def counted(role: str) -> list[dict[str, Any]]:
        found = unmeasured_by(store, every, role)
        return [{"name": name, "rows": n} for name, n in sorted(found.items(), key=lambda x: (not x[0], -x[1], x[0]))]

    def classes() -> list[dict[str, Any]]:
        out: dict[str, int] = {}
        for name, n in unmeasured_by(store, every, "kind").items():
            kind = book.kind_now(name) or name
            out[kind] = out.get(kind, 0) + n
        return [{"name": k, "rows": out.pop(k, 0)} for k in offered] + [{"name": k, "rows": n} for k, n in sorted(out.items())]

    offered = ask.env.run("分類の取得", lambda b: (b.know_classes(), kinds_of(b))[1], read=True)
    try:
        kinds, satellites, observers, areas = read_together(classes, lambda: counted("satellite"), lambda: counted("recordedBy"), lambda: _named(ask))
    except EsriError as error:
        raise _said(error) from None
    return {"kinds": kinds, "satellites": satellites, "observers": observers, "areas": areas}


# ---- the list ----------------------------------------------------------------------------------------------------------------


def _conditions(where: Any) -> dict[str, Any]:
    """The conditions as they are kept and given back: only those the page knows, as they can be read."""
    points = [n for n in (1, 2) if n in (field_of(where, "points") or ())] or [1, 2]
    return {"points": points, "kinds": texts(field_of(where, "kinds"), MOST_KINDS, 500), "from": whole(field_of(where, "from")), "to": whole(field_of(where, "to")),
            "satellites": texts(field_of(where, "satellites"), MOST_NAMES, 200), "observers": texts(field_of(where, "observers"), MOST_NAMES, 200),
            "area": text(field_of(where, "area"), 40)}


def _area(ask: Ask, oid: str) -> Optional[NamedArea]:
    if not oid:
        return None
    settings = settings_for(ask.config())
    if settings is None or not oid.isdigit():
        raise InputError("条件の地域は使用不可（設定ファイルに地名のレイヤーなし）")
    client = ask.client()
    shapes = read_shapes(client, settings.areas, [int(oid)], oid_field=client.layer(settings.areas.url).object_id_field)
    if not shapes:
        raise InputError("条件の地域なし（地域を選択し直し）")
    rings = next(iter(shapes.values()))
    return NamedArea("", rings, box=rings_box(rings))


def listed(ask: Ask, body: Any) -> dict:
    """
    The next records without a width ({where: `_conditions`, without: the images not readable here}): {records: as `_value`, total: how many
    there are, off: how many more are put off, today}. The conditions are kept for the next time.
    """
    ask.need(FEATURE, LABEL)
    book, here = ask.book(), _here(ask)
    key, said = _store_key(book), _conditions(field_of(body, "where"))
    here.kept.keep_conditions(key, said)
    try:
        area = _area(ask, said["area"])
        query = RecordQuery(kinds=tuple(said["kinds"]), start=said["from"], end=said["to"], observers=tuple(said["observers"]), living=True)
        if query.kinds:
            query = ask.env.run("分類の取得", lambda b: (b.know_classes(), b.with_class_ids(query))[1], read=True)
        asked = Unmeasured(query, 1 in said["points"], 2 in said["points"], tuple(said["satellites"]), here.kept.off(key),
                           tuple(texts(field_of(body, "without"), MOST_IMAGES, 500)))
        store = _source(ask, book)
        if isinstance(store, list) and area is not None:
            store = [o for o in store if area.contains(o.lon, o.lat)]
        found, total, off = find_unmeasured(store, asked, MOST, inside(area.rings, area.box) if area is not None else None)
        found = [o for o in found if area is None or area.contains(o.lon, o.lat)]
        found = _without_measured(book, found)
        before = measured_before(store if area is None or not isinstance(store, list) else _source(ask, book), found)
    except EsriError as error:
        raise _said(error) from None
    names = ask.env.names()
    return {"records": [_value(book, o, names, before.get(o.id)) for o in found], "total": total, "off": off, "today": here.kept.count(key)}


def _without_measured(book: Any, found: list[Observation]) -> list[Observation]:
    """Without those MIKAGE knows to be measured since (their save still waits to be sent, as in 通信断の作業)."""
    ids = {o.id for o in found}
    with book.lock:
        known = {o.id: o for o in book.records if o.id in ids and o.width is not None}
    return [o for o in found if o.id not in known or (known[o.id].updated_at or 0) <= (o.updated_at or 0)]


def _value(book: Any, o: Observation, names: Sequence[str], before: Optional[Observation] = None) -> dict:
    out = {**full_value(o, names), "kind": book.kind_now(o.kind) or o.kind, "imageName": o.image_name, "satellite": o.satellite, "points": outline_points(o)}
    if before is not None:
        out["before"] = {k: v for k, v in {**full_value(before, names), "imageName": before.image_name}.items()
                         if k in ("id", "imageId", "imageName", "imageTime", "lon", "lat", "length", "width", "heading", "file", "px", "py")}
    return out


# ---- a record measured -------------------------------------------------------------------------------------------------------


def _offsets(body: Any) -> list[tuple[float, float]]:
    """The points pressed, as metres from the middle of the picture (east, north)."""
    given, out = field_of(body, "points"), []
    for p in given if isinstance(given, list) else []:
        e, n = (number(p[0]), number(p[1])) if isinstance(p, (list, tuple)) and len(p) == 2 else (None, None)
        if e is None or n is None or max(abs(e), abs(n)) > FAR_M:
            raise InputError("指定した点の場所が不正")
        out.append((e, n))
    return out


def _off_from(lon: float, lat: float, offsets: Sequence[tuple[float, float]]) -> list[list[float]]:
    """The places (lon, lat) so many metres from one, as its picture was cut (obs_flow.chip: Web Mercator, its metres at that latitude)."""
    from ..dash_views.raster import lon_lat, mercator

    metre = 1 / max(0.01, math.cos(math.radians(lat)))
    x, y = mercator(lon, lat)
    return [list(lon_lat(x + e * metre, y + n * metre)) for e, n in offsets]


def _tenth(value: float) -> float:
    return round(value, 1)


def _width(across: float) -> float:
    width = _tenth(2 * abs(across))
    if not SHORTEST_M <= width <= LONGEST_M:
        raise InputError("幅が 0 m（側面は、前後を結ぶ線から離れた点を指定）" if width < SHORTEST_M else f"幅 {width:,.0f} m は 1 つの対象物として記録不可（点を指定し直し）")
    return width


def _beside(o: Observation, side: tuple[float, float]) -> dict[str, Any]:
    """One of two points with its side: its width, the rest as it was."""
    place, h = _off_from(o.lon, o.lat, [side])[0], math.radians(o.heading)
    d, b = get_distance((o.lon, o.lat), place), math.radians(bearing((o.lon, o.lat), place))
    return {"width": _width(d * math.sin(b - h))}


def _cut_at(o: Observation, at: Any) -> tuple:
    """Where the picture was cut (the page's {lon, lat, file, px, py}: a record measured twice has moved since its picture), or where the record is."""
    lon, lat = number(field_of(at, "lon")), number(field_of(at, "lat"))
    if lon is None or lat is None:
        return o.image_file or "", o.lon, o.lat, o.pixel_x, o.pixel_y
    if get_distance((o.lon, o.lat), (lon, lat)) > FAR_M:
        raise InputError("指定した点の場所が不正")
    return text(field_of(at, "file"), 1000), lon, lat, number(field_of(at, "px")), number(field_of(at, "py"))


def _from_start(ask: Ask, o: Observation, points: list[tuple[float, float]], at: Any) -> dict[str, Any]:
    """Rear, front and side on the picture cut at `at`: length, heading, width, its middle and the pixel of it."""
    from ..dash_views.common import ViewError
    from ..dash_views.obs_flow import centre_of

    views = ask.env.views()
    if views is None:
        raise InputError("画像の読み込みは不可（MIKAGE の表示の窓口なし）")
    try:
        _f, _rule, lon, lat = centre_of(views.ask(ask.query), o.image_id, o.image_name, *_cut_at(o, at))
    except ViewError as error:
        raise InputError(str(error)) from None
    rear, front, side = _off_from(lon, lat, points)
    m = side_points(front, rear, [side])
    if not SHORTEST_M <= m.length <= LONGEST_M:
        raise InputError("長さが 0 m（後端と前端は離れた点を指定）" if m.length < SHORTEST_M else f"長さ {m.length:,.0f} m は 1 つの対象物として記録不可（点を指定し直し）")
    return {"lon": m.lon, "lat": m.lat, "length": _tenth(m.length), "heading": _tenth(m.heading) % 360, "width": _width((m.width or 0) / 2), **_pixel(ask, o, m.lon, m.lat)}


def _pixel(ask: Ask, o: Observation, lon: float, lat: float) -> dict[str, Any]:
    """Where a place is in the image's file, the record's own first ({}: an image open in QGIS, where the book finds it; or not found)."""
    from ..dash_views.places import pixel_at

    try:
        target = target_of(ask, {"id": o.image_id, "name": o.image_name, "time": o.image_time})
        if target.image.file:
            return {}
        found = pixel_at(sorted(files_of(ask, target)[0], key=lambda x: x.file != o.image_file), lon, lat)
    except InputError:
        return {}
    return dict(zip(("image_file", "pixel_x", "pixel_y"), found)) if found is not None else {}


def _as_before(o: Observation, before: Observation) -> dict[str, Any]:
    """The shape of the same 対象物 on another image (前回の外形): of a record of two points its width only."""
    if outline_points(before) != 3:
        raise InputError("前回の外形なし（3 点の記録ではなくなった）")
    return {"width": before.width} if outline_points(o) != 1 else {"length": before.length, "width": before.width, "heading": before.heading}


def _record(ask: Ask, body: Any, more: Sequence[str] = ()) -> tuple[Optional[Observation], dict[str, Observation], str]:
    """(The record of a write ({id, updatedAt}) read again, it with those of `more` by id, why it is left as it is)."""
    record_id = text(field_of(body, "id"), 100)
    if not record_id:
        raise InputError("記録の ID なし")
    rows = ask.env.run("記録の確認", lambda b: b.fetch(RecordQuery(ids=(record_id, *more))), read=True)
    found = {o.id: o for o in rows}
    o, at = found.get(record_id), number(field_of(body, "updatedAt"))
    if o is None or o.deleted_at is not None:
        return None, found, "記録は削除済み"
    if at is None or abs((o.updated_at or 0) - at) > SLACK_MS:
        return o, found, f"{o.object_name} は一覧の取得後に変更されたため、上書きせず"
    if not o.present or o.unseen:
        return o, found, f"{o.object_name} は消失・不可の記録"
    return o, found, ""


def shape_text(o: Observation) -> str:
    return f"長さ {o.length:g} m・幅 {o.width:g} m・向き {o.heading:03.0f}°"


def _write(ask: Ask, o: Observation, shape: Mapping[str, Any], done: str, name: str) -> tuple[Observation, str]:
    def work(book: Any) -> tuple:
        saved = book.outline_elsewhere(o, shape, done)
        if saved is None:
            raise InputError(book.status or "保存できず")
        return saved, book.status

    out = ask.env.run(name, work)
    ask.env.changed("outline", [o.image_id])
    return out


def save(ask: Ask, body: Any) -> dict:
    """
    A record measured ({id, updatedAt, points: rear, front and side, or the side alone of one with its length and heading, at: where the
    picture was cut (`_cut_at`)}, or {…, before: the record whose shape it has}): {ok: True, said, record, today}, or {ok: False, why}:
    left as it is (changed or deleted since it was listed).
    """
    ask.need(FEATURE, LABEL)
    ask.user()
    before_id = text(field_of(body, "before"), 100)
    points = [] if before_id else _offsets(body)
    if not before_id and len(points) not in (1, 3):
        raise InputError("後端・前端・側面の 3 点を指定")
    o, found, why = _record(ask, body, (before_id,) if before_id else ())
    if o is None or why:
        return {"ok": False, "why": why}
    if before_id:
        if before_id not in found:
            raise InputError("前回の外形の記録なし（削除済み）")
        shape = _as_before(o, found[before_id])
    elif len(points) == 3:
        shape = _from_start(ask, o, points, field_of(body, "at"))
    elif outline_points(o) == 1:
        raise InputError("長さと向きのない記録（後端・前端・側面の 3 点を指定）")
    else:
        shape = _beside(o, points[0])
    here, book = _here(ask), ask.book()
    saved, said = _write(ask, o, shape, f"{o.object_name} の外形を記録", "外形の入力")
    with _lock:
        here.was.setdefault(o.id, {k: getattr(o, k) for k in SHAPE})
        while len(here.was) > MOST_KEPT:
            here.was.popitem(last=False)
    key = _store_key(book)
    here.kept.put_off(key, [o.id], on=False)
    return {"ok": True, "said": f"{said}（{shape_text(saved)}）", "record": _value(book, saved, ask.env.names()), "today": here.kept.measured(key, o.id),
            "wrote": wrote(getattr(getattr(book.store, "config", None), "url", None))}


def back(ask: Ask, body: Any) -> dict:
    """A record measured here put back as it was before ({id, updatedAt}): as `save`."""
    ask.need(FEATURE, LABEL)
    ask.user()
    here, book = _here(ask), ask.book()
    o, _found, why = _record(ask, body)
    if o is None or why:
        return {"ok": False, "why": why}
    was = here.was.get(o.id)
    if was is None:
        raise InputError("元の外形が不明（MIKAGE の再起動前に入力した記録は、観測記録のドックで直す）")
    saved, said = _write(ask, o, was, f"{o.object_name} の外形を元に戻した", "外形の入力の取り消し")
    with _lock:
        here.was.pop(o.id, None)
    return {"ok": True, "said": said, "record": _value(book, saved, ask.env.names()), "today": here.kept.measured(_store_key(book), o.id, on=False),
            "wrote": wrote(getattr(getattr(book.store, "config", None), "url", None))}


def put_off(ask: Ask, body: Any) -> dict:
    """Records put off ({ids}: not listed on this PC until they are called back), or all of them called back ({back: true})."""
    ask.need(FEATURE, LABEL)
    kept, key = _here(ask).kept, _store_key(ask.book())
    if field_of(body, "back") is True:
        kept.all_back(key)
    else:
        kept.put_off(key, texts(field_of(body, "ids"), MOST, 100), field_of(body, "on") is not False)
    return {"ok": True}


ROUTES = {
    ("GET", "/state"): state,
    ("POST", "/choices"): choices,
    ("POST", "/list"): listed,
    ("POST", "/save"): save,
    ("POST", "/back"): back,
    ("POST", "/off"): put_off,
}
