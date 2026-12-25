"""
ダッシュボードの入力部品「観測記録の作成」 (tsudo 2026-12-25 「Webダッシュボード側から、観測記録作れるといいな」, card 「画像で新規＋
継続の一覧」): records of 観測記録 made on the image shown on a dashboard (「画像を見る」, its files read by MIKAGE:
core/dash_views/image_view.py), without opening it in QGIS.

* A new record: 1 to 4 points put on the picture (後端 → 前端 → 側面, as 「クリック記録」) and the form's values; its pixel of
  the image's file as the page showed it (image_view `pixel`).
* The things of the images before and after (白抜きの印): still there, gone or 不可, one or several at once; not those in the
  image's gap (画像の欠け, read by GDAL as QGIS would place the file).
* 担当 as the dock takes it, closed by 「点検して完了」 (obs_work.py).

Written with 観測記録's book, in the dock's queue (core/obs/elsewhere.py): the same checks, 機密区分, 確認の流れ and
editTracking as the dock's form; QGIS's own image and form stay as they are. Not here (QGIS's dock has them): 不可範囲, 可動部,
候補の種別, several records at once by a sample, the AI's results.
"""
from __future__ import annotations

import math
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Any, Optional, Sequence

from ..obs.api import (
    SAID, SPLIT, UNSEEN, WHOLE, FormValues, ObservedImage, RecordQuery, alert_load_satellite_rows, alert_sensor_of, covering_areas, is_mine, large_class,
    name_label_of, path_of, read_quantity, side_points,
)
from ..util import read_number
from . import obs_work
from .common import IMAGE_S, Ask, InputError, field_of, image_of, number, text, texts, wrote
from .obs_edit import kinds_of, members_of, record_value

LABEL = "観測記録の作成"
FEATURE = "observations.record"
#: Leaves out what is over the 表示の上限 (common.Capped).
CAPPED = True
#: The most things of the images before and after sent to the page, and recorded at once.
MOST_THINGS = 1000
MOST_AT_ONCE = 300
#: How long the image's gap is read for one answer (s): the places left are read with the next one.
GAPS_S = 20
#: The most points a thing is measured by: rear, front and both sides.
POINTS = 4
#: The longest a thing may be (m): two points farther apart are not of one thing (a slip of the mouse).
LONGEST_M = 5000.0
#: An id a form was given (book.new_record_id).
RECORD_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{7,63}")
#: The numbers of the form, as said when they cannot be read.
NUMBERS = {"length": "長さ", "width": "幅", "heading": "向き"}


# ---- the image ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """The image the page records on, as 観測記録 knows it."""
    image: ObservedImage
    #: The ids its files are found by (a 結合画像: its scenes'), and the one the page shows.
    files: tuple
    shown: str


def _here(book: Any, image_id: str) -> Optional[ObservedImage]:
    return next((e for e in list(book.images) if e.id == image_id or image_id in e.scenes), None)


def _within(ask: Ask, target: Target) -> Target:
    if not ask.shows_image(target.image.level):
        raise InputError("表示の上限を超える画像")
    return target


def target_of(ask: Ask, item: Any) -> Target:
    """The image the page shows ({id, …}): the one open or listed in QGIS, else as the image catalog has it (the 結合画像 it is a scene of)."""
    image_id = text(field_of(item, "id"), 500)
    if not image_id:
        raise InputError("画像なし（「画像を見る」などで画像を選ぶ）")
    here = _here(ask.book(), image_id)
    if here is not None:
        return _within(ask, Target(here, tuple(here.scenes) or (here.id,), image_id))
    kept: OrderedDict = ask.kept.setdefault("obs_new_images", OrderedDict())
    old = kept.get(image_id)
    if old is None or time.monotonic() - old[0] >= IMAGE_S:
        found = image_of(ask, item)
        if not found.found:
            raise InputError(f"{image_id} は画像カタログになし（QGIS で開くと記録可能）")
        listed = ask.env.listed(found.record)
        if listed is None:
            raise InputError(f"{image_id} の画像カタログの情報が読めない")
        image = ObservedImage(listed.id, listed.name, listed.time, listed.box, None, "layer" if listed.time is not None else "",
                              satellite=listed.satellite, satellite_origin="layer" if listed.satellite else "", rings=listed.rings or None,
                              scenes=tuple(listed.scenes), level=listed.level)
        target = Target(image, tuple(image.scenes) or (image.id,), image_id)
        if not image.box:
            # (Without a footprint every thing read would be taken for one that may be there.)
            target = replace(target, image=replace(image, box=_box_of(_files(ask, target)[0])))
        old = kept[image_id] = (time.monotonic(), target)
        while len(kept) > 200:
            kept.popitem(last=False)
    return _within(ask, old[1])


def _files(ask: Ask, target: Target) -> tuple[list, str]:
    """The image's files as the map shows them (dash_views/places.OnMap; a 結合画像's named 「scene/file」), and why one is not read ('' all)."""
    from ..dash_views.common import ViewError
    from ..dash_views.obs_flow import on_map

    views = ask.env.views()
    if views is None:
        return [], "画像の読み込みは不可（MIKAGE の表示の窓口なし）"
    view, out, why = views.ask(ask.query), [], ""
    for scene in target.files:
        try:
            files, problem = on_map(view, scene, target.image.name)
        except ViewError as error:
            files, problem = [], str(error)
        why = why or problem
        out += [replace(x, file=f"{scene}/{x.file}") for x in files] if len(target.files) > 1 else files
    return out, why


def _box_of(files: Sequence[Any]) -> Optional[list[float]]:
    boxes = [x.facts.box for x in files]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None


def _image_value(target: Target) -> dict:
    i = target.image
    return {"id": i.id, "name": i.name or i.id, "time": i.time, "satellite": i.satellite, "scenes": len(i.scenes), "ids": list(dict.fromkeys((i.id, *i.scenes))), "qgis": i.file, "level": i.level}


# ---- what the page needs to know ----------------------------------------------------------------------


def _store_url(book: Any) -> Any:
    return getattr(getattr(book.store, "config", None), "url", None)


def state(ask: Ask) -> dict:
    ask.need(FEATURE, "観測記録の作成")
    book = ask.book()
    return {
        "store": book.store.label, "confidences": [c.label for c in book.confidences()],
        "unseen": list(book.vocabulary.unseen_reasons) or [UNSEEN], "work": obs_work.on(ask),
    }


def of_kind(ask: Ask, body: Any) -> dict:
    """What the form offers for a class ({kind}): its activities, its known individuals and what their names are called ('' no individuals)."""
    ask.book()
    kind = text(field_of(body, "kind"), 500)

    def work(book: Any) -> dict:
        book.know_classes()
        said = book.settled_kind(kind)
        return {"kind": said, "problem": book.kind_problem(said) if kind else "", "activities": book.activity_words(said),
                "members": members_of(book, [said])[:2000] if said else [], "nameLabel": name_label_of(book.kept_taxonomy(), path_of(said)) or ""}

    return ask.env.run("分類の取得", work, read=True)


def _first_confidence(ask: Ask, book: Any, satellite: str) -> Optional[str]:
    """確度の初期値 for the image, by the kind of its sensor when the settings say so (as ui/obs_dock/first_confidence.py); None: not said."""
    kind = ""
    if book.vocabulary.first_confidence.by_kind and satellite:
        from ..plan.api import load_satellite_names

        config, client = ask.config(), ask.client()
        rows, _problems = alert_load_satellite_rows(client, list(config.satellite_catalogs or []))
        had = ask.kept.get("obs_new_names")
        if had is None or time.monotonic() - had[0] >= IMAGE_S:
            had = ask.kept["obs_new_names"] = (time.monotonic(), load_satellite_names(client, list(config.satellite_aliases or []))[0])
        kind = alert_sensor_of(satellite, rows, had[1]).kind
    return book.first_confidence(kind)


def _full_value(o: Any, names: Sequence[str]) -> dict:
    """A record as the picture and the list show it."""
    return {**record_value(o), "lon": o.lon, "lat": o.lat, "length": o.length, "width": o.width, "heading": o.heading, "file": o.image_file or "",
            "px": o.pixel_x, "py": o.pixel_y, "building": o.building_id or "", "by": o.recorded_by or "", "mine": is_mine(o.recorded_by, names),
            "review": o.review_state or "", "createdAt": o.created_at}


def _read_gaps(ask: Ask, target: Target, image: ObservedImage) -> None:
    """The image's gap at the things that may be in it (画像の欠け), read outside the dock's queue; not read: every thing is shown."""
    from ..dash_views.common import ViewError
    from ..dash_views.places import in_gap

    if image.file:
        ask.env.run("画像の欠けの確認", lambda b: b.find_gaps(image.id), read=True)
        return
    book = ask.book()
    places = book.unknown_gaps(image.id)
    if not places:
        return
    files, why = _files(ask, target)
    if why or not files:
        book.gaps.fail(image.id, why or "ファイルなし")
        return
    started, found = time.monotonic(), []
    try:
        for place in places:
            if time.monotonic() - started > GAPS_S:
                break
            found.append(in_gap(files, place))
    except ViewError as error:
        book.gaps.fail(image.id, str(error))
        return
    book.gaps.note(image.id, places[:len(found)], found)


def _name_scenes(ask: Ask, target: Target, carried: list[dict]) -> None:
    """Of a 結合画像: the scene each thing's place is on (`scene`, its picture is cut from that one's file)."""
    if len(target.files) < 2 or not carried:
        return
    files = _files(ask, target)[0]
    for c in carried:
        c["scene"] = next((x.file.partition("/")[0] for x in files if x.facts.box[0] <= c["lon"] <= x.facts.box[2]
                           and x.facts.box[1] <= c["lat"] <= x.facts.box[3]), "")


def around(ask: Ask, body: Any) -> dict:
    """
    The image ({image}) with its records, its 不可範囲 and the things of the images before and after that may be there, as
    the store has them now (`again` false: as read before, after one's own change), its 担当 and the classes to choose from
    (here and not in `state`: that is asked before the store's classification is read).
    """
    ask.need(FEATURE, "観測記録の作成")
    target = target_of(ask, field_of(body, "image"))
    names = ask.env.names()
    again = field_of(body, "again") is not False
    image = ask.env.run("この画像とまわりの記録の取得", lambda b: b.read_elsewhere(target.image, again), read=True)
    _read_gaps(ask, target, image)

    def work(book: Any) -> dict:
        book.know_classes()
        with book.lock:
            records = [o for o in book.records if o.image_id == image.id and o.deleted_at is None and ask.shows("TBL_OBSERVATION", o.level)]
            areas = [a for a in book.areas if a.image_id == image.id and a.unseen and a.deleted_at is None
                     and ask.shows("TBL_OBSERVATION_AREA", a.level)]
        carried, gap = book.carried_split(image.id)
        carried = [c for c in carried if ask.shows("TBL_OBSERVATION", c.source.level)]
        carried.sort(key=lambda c: (-(c.source.image_time or 0), c.source.object_name))

        def hidden(o: Any) -> str:
            over = covering_areas(areas, image.id, o.lon, o.lat)
            return max(over, key=lambda a: a.created_at).unseen if over else ""

        return {
            "kinds": kinds_of(book),
            "records": [_full_value(o, names) for o in sorted(records, key=lambda o: -(o.created_at or 0))],
            "carried": [{**_full_value(c.source, names), "side": c.side, "imageName": c.source.image_name, "satellite": c.source.satellite,
                         "area": hidden(c.source), "unclassed": book.unclassed(c.source)} for c in carried[:MOST_THINGS]],
            "more": max(0, len(carried) - MOST_THINGS), "gap": len([c for c in gap if ask.shows("TBL_OBSERVATION", c.source.level)]),
            "gapWhy": book.gaps.failed(image.id),
            "areas": [{"id": a.id, "ring": a.ring, "unseen": a.unseen, "note": a.note or ""} for a in areas],
            "keeps": {"unseen": book.keeps_unseen(), "quantity": book.keeps_quantity(), "building": book.keeps_building()},
        }

    out = ask.env.run("この画像の記録の一覧", work, read=True)
    _name_scenes(ask, target, out["carried"])
    return {"image": _image_value(Target(image, target.files, target.shown)), "recordId": ask.book().new_record_id(),
            "confidence": _first_confidence(ask, ask.book(), image.satellite), "work": obs_work.work_value(ask, image.id), **out}


# ---- a new record --------------------------------------------------------------------------------------


def _points(body: Any) -> list[tuple[float, float]]:
    given = field_of(body, "points")
    out = []
    for p in given if isinstance(given, list) else []:
        lon, lat = (number(p[0]), number(p[1])) if isinstance(p, (list, tuple)) and len(p) == 2 else (None, None)
        if lon is None or lat is None or abs(lon) > 180 or abs(lat) > 90:
            raise InputError("場所（経度・緯度）が不正")
        out.append((lon, lat))
    if not 1 <= len(out) <= POINTS:
        raise InputError("画像の上を 1〜4 か所クリック（後端 → 前端 → 側面）")
    return out


def _building_at(ask: Ask, lon: float, lat: float) -> Optional[dict]:
    """The building of the ledger a new record is in (the smallest; not one 解体済み), as the dock puts it in by itself; None without."""
    from .. import buildings as bl

    s = getattr(ask.config(), "buildings", None)
    if s is None or not ask.book().keeps_building():
        return None
    try:
        found = bl.nearest(bl.load_in_box(ask.client(), s, bl.near_box(lon, lat)), lon, lat)
    except Exception:  # noqa: BLE001 (the record is made without it; the dock says so and goes on too)
        return None
    inside = next((b for b, d in found if d == 0 and not b.demolished), None)
    return {"id": inside.id, "label": inside.label} if inside is not None else None


def measure(ask: Ask, body: Any) -> dict:
    """
    What the points put on the picture ({image, points, kind?}) say: the centre, length, heading and width of the thing,
    the things of other images it may be (同一候補), the building it is in, the 不可範囲 over it.
    """
    ask.need(FEATURE, "観測記録の作成")
    target = target_of(ask, field_of(body, "image"))
    points = _points(body)
    if len(points) == 1:
        lon, lat, length, heading, width = *points[0], None, None, None
    else:
        m = side_points(points[1], points[0], points[2:])
        if not m.length > 0 or m.length > LONGEST_M:
            raise InputError(f"長さ {m.length:,.0f} m は 1 つの対象物として記録不可（点を置き直す）")
        lon, lat, length, heading, width = m.lon, m.lat, m.length, m.heading, m.width
    kind = text(field_of(body, "kind"), 500)
    names = ask.env.names()

    def work(book: Any) -> dict:
        image = book.read_elsewhere(target.image, again=False)
        found = [c for c in book.candidates(lon, lat, kind, length, heading, image=image.id) if ask.shows("TBL_OBSERVATION", c.source.level)]
        here = {o.object_id for o in list(book.records) if o.image_id == image.id and o.deleted_at is None}
        return {"candidates": [{**_full_value(c.source, names), "distance": c.distance, "reasons": list(c.reasons), "imageName": c.source.image_name,
                                "here": c.object_id in here} for c in found[:10]],
                "area": book.unseen_reason_at(lon, lat, image.id)}

    return {"lon": lon, "lat": lat, "length": length, "heading": heading, "width": width,
            **ask.env.run("同一候補の確認", work, read=True), "building": _building_at(ask, lon, lat)}


def _values(body: Any) -> FormValues:
    """The form's values as the page sends them ({values}); what cannot be read is said, as the dock's form stops on it."""
    v = field_of(body, "values")
    if not isinstance(v, dict):
        raise InputError("記録の内容なし")

    def said(key: str, limit: int = 500) -> str:
        value = v.get(key)
        return repr(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else text(value, limit)

    out = FormValues(object=said("object"), kind=said("kind"), activity=said("activity"), note=said("note", 2000), confidence=said("confidence"),
                     length=said("length", 40), heading=said("heading", 40), width=said("width", 40), quantity=said("quantity", 40),
                     building=said("building", 200))
    for key, label in NUMBERS.items():
        try:
            n = read_number(getattr(out, key))
        except ValueError:
            raise InputError(f"{label}は数値で入力") from None
        if n is not None and key != "heading" and not n > 0:
            raise InputError(f"{label}は 0 より大きい数値で入力")
    try:
        read_quantity(out.quantity)
    except ValueError:
        raise InputError("数量は 1 以上の整数で") from None
    return out


def _seen(body: Any, book: Any) -> tuple[bool, str]:
    """(present, 不可の理由) of {seen: "present" | "gone" | "unseen", reason}."""
    seen = text(field_of(body, "seen"), 20) or "present"
    if seen not in ("present", "gone", "unseen"):
        raise InputError("在・消失・不可の別が不明")
    if seen == "unseen" and not book.keeps_unseen():
        raise InputError("この保存先は「不可」を記録不可（管理者に連絡: UNSEEN_REASON の列なし）")
    return seen == "present", (text(field_of(body, "reason"), 200) or UNSEEN) if seen == "unseen" else ""


def _pixel(body: Any, target: Target) -> Optional[tuple]:
    """Where the page put the record in the image's file ({pixel: {file, x, y}}, image_view's `pixel`), None when it does not know."""
    p = field_of(body, "pixel")
    file, x, y = text(field_of(p, "file"), 1000), number(field_of(p, "x")), number(field_of(p, "y"))
    if not file or x is None or y is None or not (math.isfinite(x) and math.isfinite(y)):
        return None
    if len(target.files) > 1 and not any(file.startswith(f"{scene}/") for scene in target.files):
        file = f"{target.shown}/{file}"
    return file, x, y


def _pixel_at(ask: Ask, target: Target, lon: float, lat: float) -> Optional[tuple]:
    """Where a place is in the image's files (put on a map, or the place of the record it goes on from); None: not in one, or not read."""
    from ..dash_views.places import pixel_at

    return pixel_at(_files(ask, target)[0], lon, lat)


def save(ask: Ask, body: Any) -> dict:
    """
    A new record: {image, recordId (the form's: `around` and the last save gave it), lon, lat, values, seen, reason, source
    (the record of another image it goes on from), edit (instead: a record of this image set right) and updatedAt (of it, as the
    page has it), move (it goes to the place sent), pixel, across: "whole" | "split", twice: "over" | "second"}. {ok: True,
    said, record, recordId: the next form's}, or {ok: False, ask, …}: what has to be answered first ("across", "twice":
    core/obs/same_thing.py; "open": one's 担当 of another image not closed).
    """
    ask.need(FEATURE, "観測記録の作成")
    ask.user()
    target = target_of(ask, field_of(body, "image"))
    record_id = text(field_of(body, "recordId"), 100)
    if not RECORD_ID.fullmatch(record_id):
        raise InputError("記録の ID なし（フォームを開き直す）")
    lon, lat = _points({"points": [[field_of(body, "lon"), field_of(body, "lat")]]})[0]
    values = _values(body)
    across, twice = text(field_of(body, "across"), 20), text(field_of(body, "twice"), 20)
    values = replace(values, across=across if across in (WHOLE, SPLIT) else "", twice=SAID if twice in ("over", "second") else "")
    edit_id, names = text(field_of(body, "edit"), 100), ask.env.names()
    source_id = "" if edit_id else text(field_of(body, "source"), 100)
    present, unseen = _seen(body, ask.book())

    def look(book: Any) -> tuple:
        image = book.read_elsewhere(target.image, again=False)
        editing = book.record(edit_id) if edit_id else None
        if edit_id and (editing is None or editing.deleted_at is not None or editing.image_id != image.id):
            raise InputError("直す記録が見つからない（最新を取得）")
        if editing is not None and not ask.shows("TBL_OBSERVATION", editing.level):
            raise InputError("表示の上限を超える記録")
        if editing is not None and editing.updated_at != number(field_of(body, "updatedAt")):
            raise InputError(f"{editing.object_name} は開いた後に更新されたため保存せず（開き直してから変更）")
        problem = book.kind_problem(book.said_kind(values, editing))
        if problem:
            raise InputError(problem)
        source = book.record(source_id) if source_id else None
        if source_id and source is None:
            source = next(iter(book.fetch(RecordQuery(ids=(source_id,)))), None)
            if source is None:
                raise InputError("引き継ぐ対象物の記録が見つからない（最新を取得）")
        if source is not None and book.scoped and large_class(book.said_kind(values)) != large_class(source.kind):
            book.fetch_things([source.object_id])
        asked = book.asks_elsewhere(image, replace(values, twice=""), source, record_id, editing)
        return image, source, asked, editing

    image, source, asked, editing = ask.env.run("記録の確認", look, read=True)
    if asked is not None and not (asked.what == "twice" and twice in ("over", "second")):
        return {"ok": False, "ask": asked.what, "text": asked.text, "record": _full_value(asked.record, names) if asked.record is not None else None}
    first, warn = obs_work.take_first(ask, image)
    if first is not None:
        return {"ok": False, "ask": "open", "text": "ほかの画像の担当が未完了（先に点検して完了するか、手放す）", "work": first}

    over, moved = asked is not None and twice == "over", field_of(body, "move") is True
    pixel = None
    if not over and (editing is None or moved):
        # (An image open in QGIS: the book finds the pixel on its layers.)
        pixel = _pixel(body, target) or (None if image.file else _pixel_at(ask, target, lon, lat))

    def work(book: Any) -> tuple:
        if over:
            saved = book.change_elsewhere(asked.record, values, present, unseen)
        elif editing is not None:
            saved = book.revise_elsewhere(editing, values, present, unseen, (lon, lat, pixel) if moved else None)
        else:
            saved = book.record_elsewhere(image, lon, lat, values, record_id, source, present, unseen, pixel)
        if saved is None:
            raise InputError(book.status or "保存できず")
        return saved, book.status

    saved, said = ask.env.run("観測記録の作成（ダッシュボード）", work)
    ask.env.changed("obs_new", [image.id])
    return {"ok": True, "said": "。".join(x for x in (said, warn) if x), "record": _full_value(saved, names), "recordId": ask.book().new_record_id(),
            "wrote": wrote(_store_url(ask.book()), getattr(ask.config(), "assignments", None))}


# ---- the things of the images before and after ---------------------------------------------------------


def carry(ask: Ask, body: Any) -> dict:
    """Things of the images before and after ({image, things: their object ids, seen, reason}) recorded on the image at once: {ok, said, …}."""
    from ..dash_views.places import pixel_at

    ask.need(FEATURE, "観測記録の作成")
    ask.user()
    target = target_of(ask, field_of(body, "image"))
    things = texts(field_of(body, "things"), MOST_AT_ONCE, 100)
    if not things:
        raise InputError("対象物を選択")
    present, unseen = _seen(body, ask.book())
    names = ask.env.names()
    image = ask.env.run("記録の確認", lambda b: b.read_elsewhere(target.image, again=False), read=True)
    first, warn = obs_work.take_first(ask, image)
    if first is not None:
        return {"ok": False, "ask": "open", "text": "ほかの画像の担当が未完了（先に点検して完了するか、手放す）", "work": first}
    chosen = [c.source for c in ask.book().carried_for(image.id) if c.source.object_id in things]
    over = {o.object_id for o in chosen if not ask.shows("TBL_OBSERVATION", o.level)}
    things = [i for i in things if i not in over]
    # (An image open in QGIS: the book finds the pixels on its layers.)
    files = [] if image.file else _files(ask, target)[0]
    pixels = {o.object_id: pixel_at(files, o.lon, o.lat) for o in chosen} if files else {}

    def work(book: Any) -> tuple:
        saved, missing = book.carry_elsewhere(image, things, present, unseen, lambda o: pixels.get(o.object_id))
        if not saved:
            raise InputError(book.status or "保存できず")
        return saved, missing, book.status

    saved, missing, said = ask.env.run("継続・消失の記録（ダッシュボード）", work)
    ask.env.changed("obs_new", [image.id])
    lost = f"{missing} 件は記録済みか画像の欠け" if missing else ""
    return {"ok": True, "said": "。".join(x for x in (said, lost, warn) if x), "records": [_full_value(o, names) for o in saved],
            "wrote": wrote(_store_url(ask.book()), getattr(ask.config(), "assignments", None))}


# ---- 担当 -------------------------------------------------------------------------------------------------


def _own_image(ask: Ask, body: Any) -> tuple[Optional[ObservedImage], str]:
    """The image of a 担当 to close ({image}), None (its id alone) when the catalogs do not have it (any more)."""
    item = field_of(body, "image")
    image_id = text(field_of(item, "id"), 500)
    if not image_id:
        raise InputError("画像なし")
    try:
        target = target_of(ask, item)
    except InputError:
        return None, image_id
    _read_gaps_of(ask, target)
    return target.image, target.image.id


def _read_gaps_of(ask: Ask, target: Target) -> None:
    image = ask.env.run("この画像とまわりの記録の取得", lambda b: b.read_elsewhere(target.image), read=True)
    _read_gaps(ask, target, image)


def finish(ask: Ask, body: Any) -> dict:
    """「点検して完了」 ({image, sure?, why?}): {ok: True, said, work}, or {ok: False, check} with what the 点検 found."""
    ask.need(FEATURE, "分担")
    image, image_id = _own_image(ask, body)
    out = obs_work.finish(ask, image, image_id, text(field_of(body, "why"), 1000), field_of(body, "sure") is True)
    reviews = getattr(getattr(ask.book(), "reviews", None), "config", None)
    return {**out, "work": obs_work.work_value(ask, image_id),
            "wrote": wrote(getattr(ask.config(), "assignments", None), getattr(reviews, "url", None), _store_url(ask.book())) if out["ok"] else []}


def release(ask: Ask, body: Any) -> dict:
    """「手放す」 ({image}): one's 担当 given back, with nothing of one's own recorded there."""
    ask.need(FEATURE, "分担")
    image_id = text(field_of(field_of(body, "image"), "id"), 500)
    said = obs_work.release(ask, image_id)
    return {"ok": True, "said": said, "work": obs_work.work_value(ask, image_id), "wrote": wrote(getattr(ask.config(), "assignments", None))}


def open_in_qgis(ask: Ask, body: Any) -> dict:
    """「QGIS で開く」 ({image, record?}): 観測記録's dock goes to the image (opened when not open), on the record when given."""
    target = target_of(ask, field_of(body, "image"))
    return ask.env.command("review", {"imageId": target.image.id, "imageName": target.image.name, "recordId": text(field_of(body, "record"), 100)})


ROUTES = {
    ("POST", "/around"): around,
    ("POST", "/kind"): of_kind,
    ("POST", "/measure"): measure,
    ("POST", "/save"): save,
    ("POST", "/carry"): carry,
    ("POST", "/finish"): finish,
    ("POST", "/release"): release,
    ("POST", "/open"): open_in_qgis,
}
