"""
判読済み (tsudo 2026-12-18: 「既読の機能、あれ自分用の進捗管理にも使いたいから、DB管理して、
既読というより、履歴みたいに完了ボタン(担当とかぶるので文言は調整)にしたほうが良いかも」;
card 「「判読済み」で作る」): the images a person has gone through, kept on the
server (the settings file's `imageDone`, TBL_IMAGE_DONE) rather than as marks
of one PC, so that they follow the person to any PC and can be counted.

* One row per person and image: the image id, its catalog, sensor and
  acquisition time (for counting), who (DONE_USER, compared in capitals as
  Windows user names are) and when (DONE_AT). Marking an image done again
  adds nothing; taking the mark back deletes the person's rows of it.
* Each person sees their own marks only (自分用の進捗). The rows are plain data
  for 統合データ分析's SQL and dashboards (how many a day, a week…).
* The word is 判読済み: 「完了」 is 分担's (担当を完了) and 「確認済み」 the second
  look of 観測記録 (二重確認).

Plain Python: the 新着画像 screen (core/feed.py) uses it through its environment.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional, Sequence

from . import sql
from .esri import EsriClient, EsriError, fit_value, quote
from .setting import setting
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_IMAGE_DONE by role.
DEFAULT_DONE_FIELDS = {
    "imageId": "IMAGE_ID", "catalog": "CATALOG_NAME", "sensor": "SENSOR", "imageTime": "IMAGE_TIME", "user": "DONE_USER", "at": "DONE_AT",
}
#: The roles the table must have.
NEEDED = ("imageId", "user", "at")
#: Image ids in one question.
CHUNK = 200
#: The most rows the history shows.
HISTORY_LIMIT = 2000


def done_source_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`imageDone`: the table of the images marked 判読済み (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "imageDone", DEFAULT_DONE_FIELDS, problems, editable=True)


class ImageDoneKeys:
    #: `imageDone`: the Esri table of the images each person marked 判読済み (新着画像, core/image_done.py); None: no marks.
    image_done: Optional[EsriSource] = setting("imageDone", done_source_of)


@dataclass(frozen=True)
class Done:
    """An image marked 判読済み (or to be marked: `at` None)."""
    image_id: str
    at: Optional[int] = None
    catalog: str = ""
    sensor: str = ""
    image_time: Optional[int] = None
    user: str = ""

    def value(self) -> dict[str, Any]:
        """As the page reads it (判読の履歴)."""
        return {"imageId": self.image_id, "at": self.at, "catalog": self.catalog, "sensor": self.sensor, "imageTime": self.image_time}


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _ms(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _info(client: EsriClient, source: EsriSource, refresh: bool = False):
    info = client.layer(source.url, refresh=refresh)
    missing = [source.fields[r] for r in NEEDED if source.fields.get(r) not in info.field_types]
    if missing:
        raise EsriError(f"判読済みの表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return info


def _where(source: EsriSource, *more: str) -> str:
    parts = [p for p in (source.where, *more) if p]
    return " AND ".join(f"({p})" for p in parts) if parts else "1=1"


def _mine(source: EsriSource, user: str) -> str:
    if not user.strip():
        raise EsriError(code="E205")
    return f"UPPER({source.fields['user']}) = {quote(user.strip().upper())}"


def _get(a: dict, name: str) -> Any:
    return next((v for k, v in a.items() if str(k).upper() == name.upper()), None)


def _rows(client: EsriClient, source: EsriSource, info, where: str, extra: Optional[dict[str, str]] = None,
          limit: int = 1_000_000) -> list[tuple[Optional[int], Done]]:
    f = source.fields
    roles = [r for r in DEFAULT_DONE_FIELDS if f.get(r) in info.field_types]
    names = [info.object_id_field, *(f[r] for r in roles)]
    found = client.query_all(source.url, where, out_fields=",".join(names), geometry=False, extra=extra, limit=limit, cut=True)
    out = []
    for feature in found:
        a = feature.get("attributes") or {}

        def get(role: str) -> Any:
            return _get(a, f[role]) if role in roles else None

        image_id = _text(get("imageId"))
        if image_id:
            out.append((_ms(_get(a, info.object_id_field)), Done(
                image_id=image_id, at=_ms(get("at")), catalog=_text(get("catalog")), sensor=_text(get("sensor")),
                image_time=_ms(get("imageTime")), user=_text(get("user")))))
    return out


def _ids(image_ids: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(i.strip() for i in image_ids if i and i.strip()))


def done_of(client: EsriClient, source: EsriSource, user: str, image_ids: Iterable[str]) -> dict[str, Optional[int]]:
    """The person's marks of these images: image id → when (the first time, when marked twice)."""
    ids = _ids(image_ids)
    if not ids:
        return {}
    info = _info(client, source)
    f = source.fields
    mine = _mine(source, user)
    out: dict[str, Optional[int]] = {}
    for start in range(0, len(ids), CHUNK):
        part = ids[start:start + CHUNK]
        where = _where(source, mine, f"{f['imageId']} IN ({', '.join(quote(i) for i in part)})")
        for _oid, d in _rows(client, source, info, where):
            if d.image_id not in out or (d.at is not None and (out[d.image_id] is None or d.at < out[d.image_id])):
                out[d.image_id] = d.at
    return out


def mark(client: EsriClient, source: EsriSource, user: str, items: Sequence[Done], now: int) -> dict[str, Optional[int]]:
    """
    Marks images 判読済み for the person (those marked already left as they
    are): image id → when, for every image of `items`.
    """
    items = [d for d in items if d.image_id.strip()]
    if not items:
        return {}
    had = done_of(client, source, user, [d.image_id for d in items])
    info = _info(client, source, refresh=True)
    f, types, lengths = source.fields, info.field_types, info.field_lengths

    def fit(role: str, value: Any) -> Any:
        name = f[role]
        if isinstance(value, str) and lengths.get(name):
            value = value[:lengths[name]]
        return fit_value(value, types.get(name))

    adds, seen = [], set(had)
    for d in items:
        image_id = d.image_id.strip()
        if image_id in seen:
            continue
        seen.add(image_id)
        values = {"imageId": image_id, "user": user.strip(), "at": now, "catalog": d.catalog or None, "sensor": d.sensor or None,
                  "imageTime": d.image_time}
        adds.append({"attributes": {f[r]: fit(r, v) for r, v in values.items() if f.get(r) in types}})
    if adds:
        failures = client.apply_edits(source.url, adds=adds).failures()
        if failures:
            raise EsriError(code="E305", detail="判読済みの表: " + "、".join(failures[:3]))
    return {**{d.image_id.strip(): now for d in items}, **had}


def unmark(client: EsriClient, source: EsriSource, user: str, image_ids: Iterable[str]) -> int:
    """Takes the person's marks of these images back (every row of theirs): how many rows went."""
    ids = _ids(image_ids)
    if not ids:
        return 0
    info = _info(client, source)
    f = source.fields
    mine = _mine(source, user)
    oids: list[int] = []
    for start in range(0, len(ids), CHUNK):
        part = ids[start:start + CHUNK]
        where = _where(source, mine, f"{f['imageId']} IN ({', '.join(quote(i) for i in part)})")
        oids += [oid for oid, _d in _rows(client, source, info, where) if oid is not None]
    if oids:
        failures = client.apply_edits(source.url, deletes=oids).failures()
        if failures:
            raise EsriError(code="E305", detail="判読済みの表: " + "、".join(failures[:3]))
    return len(oids)


def history(client: EsriClient, source: EsriSource, user: str, since: Optional[int] = None,
            limit: int = HISTORY_LIMIT) -> tuple[list[Done], bool]:
    """The person's marks since `since` (ms, UTC; None: all), newest first, `limit` at most, and whether there were more."""
    info = _info(client, source)
    f = source.fields
    recent = f"{f['at']} >= {sql.timestamp(since)}" if since is not None else ""
    rows = _rows(client, source, info, _where(source, _mine(source, user), recent), extra={"orderByFields": f"{f['at']} DESC"},
                 limit=limit + 1)
    items = sorted((d for _oid, d in rows), key=lambda d: -(d.at or 0))
    return items[:limit], len(items) > limit


__all__ = ["CHUNK", "DEFAULT_DONE_FIELDS", "Done", "HISTORY_LIMIT", "NEEDED", "done_of", "done_source_of", "history", "mark", "unmark"]
