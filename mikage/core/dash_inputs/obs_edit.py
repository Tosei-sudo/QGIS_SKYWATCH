"""
手元用ダッシュボードの入力部品「観測記録の直し」 (tsudo 2026-12-19, 3 段目): the records chosen on
the page (表・地図・動静表…) put right without QGIS: their 種別, 活動, 確度 and 数量 as 「一括編集」
sets them (ObservationBook.update_many: a 消失 record keeps no activity, the store's checks hold,
someone else's change since is not overwritten), their 備考, and the 個体 of a thing (its name on
every record of it, as 観測記録's 「名前の変更」: book.rename, the 同定).

* For those who record (`観測記録`), through MIKAGE's 観測記録 dock (its book and its queue of
  saves): the dock shows what was saved.
* New records: 「観測記録の作成」 (obs_new.py). The shape (位置・向き・長さ・不可範囲) stays in QGIS (looked at on the image).
"""
from __future__ import annotations

import math
from typing import Any, Sequence

from ..obs.api import RecordQuery, kind_of, path_of
from .common import Ask, InputError, field_of, text, typed, wrote

LABEL = "観測記録の直し"
FEATURE = "observations.record"
#: Leaves out what is over the 表示の上限 (common.Capped).
CAPPED = True
#: Records changed at once at most (the dock's 一括編集 has no limit; a page's choice should be a handful).
MOST = 500
#: What may be set (the page sends only those it changes).
KEYS = ("kind", "activity", "confidence", "quantity", "note", "name")
#: Those typed (not chosen): what the page calls them, and the letters the records' table keeps.
TYPED = {"note": ("備考", 4000), "name": ("個体の名前", 255)}


class ObsEditError(InputError):
    """What the page sent cannot be done (told as it is)."""


def _ids(body: Any) -> list[str]:
    ids = body.get("ids") if isinstance(body, dict) else None
    out = list(dict.fromkeys(i.strip() for i in ids if isinstance(i, str) and i.strip())) if isinstance(ids, list) else []
    if not out:
        raise ObsEditError("編集する記録を表・地図などで選択")
    if len(out) > MOST:
        raise ObsEditError(f"一度に編集できるのは {MOST} 件まで（{len(out)} 件選択中）")
    return out


def record_value(o) -> dict:
    """A record as the part shows it."""
    return {
        "id": o.id, "objectId": o.object_id, "name": o.object_name, "kind": o.kind, "activity": o.activity,
        "confidence": o.confidence, "quantity": o.quantity, "note": o.note or "", "present": bool(o.present),
        "unseen": o.unseen or "", "imageId": o.image_id, "imageTime": o.image_time, "updatedAt": o.updated_at,
        "updatedBy": o.updated_by, "deleted": o.deleted_at is not None,
    }


def change_of(body: Any) -> dict:
    """The values to set (only those sent): kind, activity, confidence, quantity (whole number ≥ 1), note, name."""
    v = body.get("set") if isinstance(body, dict) else None
    if not isinstance(v, dict):
        raise ObsEditError("変更する項目なし")
    out: dict = {}
    for key in KEYS:
        if key not in v or v[key] is None:
            continue
        value = v[key]
        if key == "quantity":
            if isinstance(value, str) and value.strip():
                try:
                    value = float(value)
                except ValueError:
                    raise ObsEditError("数量は 1 以上の整数で") from None
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 1 \
                    or float(value) != int(value):
                raise ObsEditError("数量は 1 以上の整数で")
            out[key] = int(value)
        elif isinstance(value, str):
            out[key] = typed(value, *TYPED[key]) if key in TYPED else text(value)
        else:
            raise ObsEditError(f"{key} の値が文字でない")
    if "kind" in out and not out["kind"]:
        raise ObsEditError("種別を選択")
    if "name" in out and not out["name"]:
        raise ObsEditError("個体（対象物の名前）を入力")
    if not out:
        raise ObsEditError("変更する項目なし")
    return out


def kinds_of(book) -> list[str]:
    """The kinds offered (as the dock's form: the classification's)."""
    return list(dict.fromkeys(kind_of(t.path) for t in book.offered_taxonomy()))


def members_of(book, kinds: Sequence[str]) -> list[str]:
    """The known individuals of the classes of `kinds` and those below them (the 個体 offered)."""
    out: list[str] = []
    wanted = [path_of(k) for k in kinds if k]
    for t in book.taxonomy():
        if any(list(t.path[:len(w)]) == w for w in wanted):
            out.extend(m for m in (t.members or []) if m)
    return list(dict.fromkeys(out))


def _store_url(book) -> Any:
    return getattr(getattr(book.store, "config", None), "url", None)


def state(ask: Ask) -> dict:
    ask.need(FEATURE, "観測記録の直し")
    book = ask.book()
    return {
        "store": book.store.label, "kinds": kinds_of(book), "confidences": [c.label for c in book.confidences()],
        "quantity": book.keeps_quantity(),
    }


def _fetch(ask: Ask, book, ids: Sequence[str]) -> list:
    found = {o.id: o for o in book.fetch(RecordQuery(ids=tuple(ids))) if ask.shows("TBL_OBSERVATION", o.level)}
    return [found[i] for i in ids if i in found and found[i].deleted_at is None]


def _records(ask: Ask, body: Any) -> dict:
    """The chosen records as MIKAGE has them now, with the activities and individuals of their kinds."""
    ids = _ids(body)
    ask.book()

    def work(book) -> dict:
        records = _fetch(ask, book, ids)
        kinds = list(dict.fromkeys(o.kind for o in records if o.kind))
        asked = text(field_of(body, "kind"), 500)
        if asked and asked not in kinds:
            kinds.append(asked)
        return {
            "records": [record_value(o) for o in records], "missing": len(ids) - len(records),
            "activities": {k: book.activity_words(k) for k in kinds}, "members": members_of(book, kinds),
            "things": len({o.object_id for o in records}),
        }

    return ask.env.run("編集する記録の取得", work, read=True)


def _save(ask: Ask, body: Any) -> dict:
    """The change sent made on the chosen records (in MIKAGE's 観測記録 dock, after the saves waiting there)."""
    ask.need(FEATURE, "観測記録の直し")
    ask.user()
    ids = _ids(body)
    change = change_of(body)
    name = change.pop("name", None)
    book = ask.book()

    def work(book) -> dict:
        records = _fetch(ask, book, ids)
        if not records:
            raise ObsEditError("選択した記録が MIKAGE の観測記録にない（削除済みか、保存先が別）")
        said: list[str] = []
        saved = 0
        if name is not None:
            things = {o.object_id for o in records}
            if len(things) != 1:
                raise ObsEditError(f"個体は 1 つの対象物の記録を選択したときのみ変更可能（{len(things)} 個の対象物を選択中）")
            thing = next(iter(things))
            if not book.rename(thing, name):
                raise ObsEditError(book.status or "個体の変更の保存に失敗（観測記録のドックのメッセージを確認）")
            said.append(f"対象物の個体を「{name}」に（その対象物の記録すべて）")
        if change:
            outcome = book.update_many([o.id for o in records], **change)
            saved = len(outcome.saved)
            said.append(outcome.text())
            if outcome.failed and not outcome.saved:
                raise ObsEditError(outcome.text() + ("。MIKAGE の観測記録ドックの一括編集で変更" if outcome.across else ""))
        return {"said": "。".join(said), "saved": saved, "missing": len(ids) - len(records),
                "images": list(dict.fromkeys(o.image_id for o in records if o.image_id))}

    out = ask.env.run("観測記録の直し（ダッシュボード）", work)
    ask.env.changed("obs_edit", out.pop("images", []))
    out["wrote"] = wrote(_store_url(book))
    return out


ROUTES = {
    ("POST", "/records"): _records,
    ("POST", "/save"): _save,
}
