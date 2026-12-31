"""
入力「画像の評価」 (core/image_reviews.py; QGIS: 観測記録 ▸ 「評価…」,
ui/image_review_dialog.py): the image chosen on the dashboard, each named area
it shows a row (画像全体 first), rated 可・一部・不可 with its 可視率 and
reasons, saved as the window saves them (a row written over by image and
named area, a rating put back to empty deleted). The named areas are cut by
the footprint and drafted from the 不可範囲 as the window does when MIKAGE can
(QGIS); MIKAGE finds them again at the save (the page sends keys and values).
With 画像の評価に出す地域の基準 (`imageReviews.areas`, core/area_rule.py) the
named areas of the rule, the others too when the page asks (`outside`: 「基準外も
表示」), those marked `outside`.
"""
from __future__ import annotations

from typing import Any, Optional

from ..area_rule import areas_in, areas_outside
from ..image_reviews import COLORS, RATINGS, VISIBLE_STEPS, WHOLE, ImageReview, area_key, from_unseen, load_reviews, rating_of, \
    save_reviews, summary_text, visible_step
from ..named_areas import settings_for
from .common import Ask, InputError, field_of, image_of, number, text, texts, wrote

LABEL = "画像の評価"
#: The roles that rate images (観測記録's 「評価…」).
FEATURE = "observations.record"
#: Leaves out what is over the 表示の上限 (common.Capped).
CAPPED = True


def _source(ask: Ask):
    source = getattr(ask.config(), "image_reviews", None)
    if source is None:
        raise InputError("画像の評価の表が未設定（管理者に連絡: imageReviews）［E703］")
    return source


def _reasons(ask: Ask) -> list[str]:
    book = ask.env.book()
    vocabulary = getattr(book, "vocabulary", None) if book is not None else getattr(ask.config(), "observation_vocabulary", None)
    return list(getattr(vocabulary, "unseen_reasons", None) or [])


def state(ask: Ask) -> dict[str, Any]:
    _source(ask)
    return {"ratings": list(RATINGS), "steps": list(VISIBLE_STEPS), "colors": dict(COLORS), "whole": WHOLE, "reasons": _reasons(ask),
            "canSave": ask.env.allows(FEATURE)}


def _rows(ask: Ask, image, source, outside: bool = False) -> tuple[list[dict[str, Any]], list[str], str]:
    """
    The rows as the window lists them (画像全体, the named areas shown — those
    recorded in first, then the smaller —, then rows saved of named areas no
    longer shown or not of the rule, then with `outside` the other named areas
    not of the rule), each with its rings kept here (`_rings`), the notes, and
    the rule as shown ("" without one).
    """
    client = ask.client()
    rule = source.areas
    saved = load_reviews(client, source, [image.id], geometry=rule is not None).get(image.id, [])
    named = settings_for(ask.config())
    found, others, more, text, problem = [], [], False, "", ""
    if named is not None and image.footprint:
        text = rule.text() if rule is not None else ""
        try:
            listed = areas_in(client, named, image.footprint, rule)
            found, more, text = listed.found, listed.more, listed.text
            if outside and rule is not None:
                rest = areas_outside(client, named, image.footprint, rule)
                others, more = rest.found, more or rest.more
        except Exception as error:  # noqa: BLE001 (画像全体 still rated)
            problem = str(error)
    shows = ask.shows if ask.cap is not None else None
    parts, share, reasons = ask.env.cut(found, image.footprint, image.id, shows) if image.footprint else ([], 0.0, ())
    by_key = {r.key: r for r in saved}
    rows = [_row("", "", WHOLE, image.footprint or [], by_key.pop("", None), from_unseen(share, reasons))]
    for p in parts:
        key = area_key(p.area_id, p.name)
        rows.append(_row(key, p.area_id, p.name, p.rings, by_key.pop(key, None), from_unseen(p.unseen, p.reasons), p.records))
    # Rows saved of named areas no longer shown (moved, made inactive, not of the rule): listed, to be seen and cleared.
    for r in by_key.values():
        rows.append(_row(r.key, r.area_id, r.area_name, r.rings or [], r, ("", (), None)))
    count = len(rows) - 1
    for p in ask.env.cut(others, image.footprint, image.id, shows)[0] if others else ():
        key = area_key(p.area_id, p.name)
        if key not in by_key:
            rows.append(_row(key, p.area_id, p.name, p.rings, None, ("", (), None), p.records, outside=True))
    notes = [f"地名 {count} 件" + (f"（基準: {text}）" if text else "")]
    if named is None:
        notes = ["地名の表が未設定のため画像全体のみ（管理者に連絡: namedAreas）"]
    elif not image.footprint:
        notes = ["画像の範囲が不明のため画像全体のみ（画像カタログに画像 ID なし）" if not image.found else "画像の範囲が不明のため画像全体のみ"]
    if more:
        notes.append("地名が多いため一部のみ")
    if problem:
        notes.append(f"地名の取得に失敗: {problem}")
    drafts = sum(1 for r in rows if r["draft"])
    if drafts:
        notes.append(f"不可範囲から {drafts} 行に案を入力（保存するまで未確定）")
    return rows, notes, text


def _row(key: str, area_id: str, name: str, rings: list, saved: Optional[ImageReview], draft: tuple, records: int = 0,
         outside: bool = False) -> dict[str, Any]:
    rating, reasons, visible = (saved.rating, saved.reasons, saved.visible) if saved is not None else draft
    return {"key": key, "areaId": area_id, "name": name, "whole": key == "", "records": records, "rating": rating or "",
            "visible": visible_step(visible), "reasons": list(reasons or ()), "note": saved.note if saved is not None else "",
            "saved": saved is not None, "draft": saved is None and bool(rating), "outside": outside,
            "by": saved.reviewed_by if saved is not None else "", "at": saved.reviewed_at if saved is not None else None, "_rings": rings}


def _shown(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k != "_rings"} for r in rows]


def form(ask: Ask, body: Any) -> dict[str, Any]:
    """The image's rows to rate ({image, outside}: the row chosen's values, its id at least; 基準外も表示)."""
    source = _source(ask)
    image = image_of(ask, field_of(body, "image"))
    rows, notes, rule = _rows(ask, image, source, field_of(body, "outside") is True)
    return {"image": image.value(), "rows": _shown(rows), "notes": notes, "rule": rule, "canSave": ask.env.allows(FEATURE)}


def save(ask: Ask, body: Any) -> dict[str, Any]:
    """
    「保存」 ({image, rows: [{key, rating, visible, reasons, note}], outside}): the
    rows rated written, those put back to empty (saved before) deleted; the
    image's rows as they are now.
    """
    source = _source(ask)
    ask.need(FEATURE, "画像の評価の保存")
    user = ask.user()
    image = image_of(ask, field_of(body, "image"))
    given = field_of(body, "rows")
    if not isinstance(given, list):
        raise InputError("評価の行なし")
    outside = field_of(body, "outside") is True
    rows, _notes, _rule = _rows(ask, image, source, outside)
    known = {r["key"]: r for r in rows}
    wanted, cleared = [], []
    for item in given[:2000]:
        key = text(field_of(item, "key"), 500)
        row = known.get(key)
        if row is None:
            continue
        rating = rating_of(field_of(item, "rating"))
        if not rating:
            if row["saved"]:
                cleared.append(key)
            continue
        visible = visible_step(number(field_of(item, "visible")))
        wanted.append(ImageReview(
            image_id=image.id, rating=rating, area_id=row["areaId"], area_name="" if key == "" else row["name"],
            visible=float(visible) if visible is not None else None, reasons=tuple(texts(field_of(item, "reasons"), 20, 100)),
            note=text(field_of(item, "note"), 20_000), image_name=image.name, image_time=image.time, satellite=image.satellite,
            rings=row["_rings"] or None))
    if not wanted and not cleared:
        raise InputError("変更なし（評価を選択してから保存）")
    try:
        result = save_reviews(ask.client(), source, image.id, wanted, cleared, user=user)
    except ValueError as error:
        raise InputError(str(error)) from error
    ask.env.changed("review", [image.id])
    rows, notes, rule = _rows(ask, image, source, outside)
    return {"ok": not result.problems, "image": image.value(), "rows": _shown(rows), "notes": notes, "rule": rule, "summary": summary_text(result.rows),
            "problems": list(result.problems), "added": result.added, "updated": result.updated, "deleted": result.deleted,
            "canSave": True, "wrote": wrote(source)}


ROUTES = {("POST", "/form"): form, ("POST", "/save"): save}
