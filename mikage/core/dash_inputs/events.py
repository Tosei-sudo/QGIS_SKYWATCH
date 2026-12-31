"""
手元用ダッシュボードの入力の部品「イベント」 (2026-12-19; 設計方針案の 6、2 段目):
イベント (core/events.py, `events`) を手元で作り・直し、ページのほかのパネルで選んだ
画像・観測記録・撮像依頼・建物を紐付ける。

* 新しく作る・直す: 名前・種別（events.kinds、なければ使われているものと既定の候補）・
  状態（対応中／終了）・期間・メモ・範囲（ページの地図のパネルで描いた多角形。
  レイヤーが多角形のときだけ）。保存は QGIS の「イベント」ドックと同じ save_event。
  直すときに範囲を送らなければ今の範囲のまま（save_event は範囲なしの更新で範囲を消すので、
  表から範囲ごと読んでから重ねる）。
* 終了・再開: set_status（終了で終わりの日時がなければ今）。
* 紐付け: 選んだ項目を開いているイベントに（add_links: 同じ項目は 1 行）。外すのも選んだ項目だけ。
  項目の出どころ（画像はカタログ、記録・依頼は保存先、建物は台帳の URL）は、ページが読んだ
  レイヤーが設定ファイルのその種類の表ならそれ、違えば設定ファイルの最初のもの。
* 削除は QGIS のドックだけ（作らない）。

書く人はページを開いた PC の MIKAGE の利用者。
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Optional

from ..events import (
    CLOSED, OPEN, STATUSES, TYPE_LABELS, TYPES, Event, EventSettings, LinkItem, add_links, event_of, load_events, load_links,
    new_event, remove_links, save_event, set_status,
)
from ..classification import highest_value
from ..esri import quote
from .common import Ask, InputError, typed, wrote
from ..util import is_number, js_string, ms_of

LABEL = "イベント"
#: 表示の上限を超える項目は数えない（1 件ごと。_links）。イベントそのものに 1 件ごとの区分はない。
CAPPED = True
MAX_TEXT, MAX_LONG = 255, 4000
MAX_ITEMS = 500
#: 開いているイベントをページに出す上限。
OPEN_MOST = 200
#: 範囲の頂点の上限（ページで描くもの。多すぎるのは描いたものでない）。
MAX_VERTICES = 20_000


def _text(v: Any, most: int = MAX_TEXT) -> str:
    return "" if v is None or isinstance(v, (dict, list, bool)) else js_string(v).strip()[:most]


def _body(body: Any) -> dict:
    return body if isinstance(body, dict) else {}


def _settings(ask: Ask) -> EventSettings:
    s = getattr(ask.config(), "events", None)
    if s is None:
        raise InputError("設定ファイルに events（イベントの表）なし。管理者に連絡")
    return s


def _links(ask: Ask, s: EventSettings, *ids: Any, **what: Any) -> list:
    """イベントの項目（load_links）のうち、ダッシュボードの表示の上限までのもの。"""
    return [x for x in load_links(ask.client(), s, *ids, **what) if ask.shows("TBL_EVENT_LINK", x.level)]


def event_value(e: Event, area: bool = False) -> dict[str, Any]:
    out = {"id": e.id, "name": e.name, "kind": e.kind, "status": e.status, "start": e.start, "end": e.end, "note": e.note,
           "createdBy": e.created_by, "updatedAt": e.updated_at}
    if area:
        out["rings"] = e.rings or None
    return out


def state(ask: Ask) -> dict[str, Any]:
    """種別の候補・状態・紐付けられる項目・範囲を持てるか・開いているイベント（対応中、新しい順）。"""
    s = _settings(ask)
    client = ask.client()
    events = load_events(client, s)
    info = client.layer(s.layer.url)
    return {
        "kinds": s.kind_choices(e.kind for e in events), "statuses": list(STATUSES),
        "types": [[t, TYPE_LABELS[t]] for t in TYPES], "area": info.geometry_type == "esriGeometryPolygon",
        "events": [event_value(e) for e in events if e.open][:OPEN_MOST], "closed": sum(1 for e in events if not e.open),
    }


def listed(ask: Ask, _body: Any) -> dict[str, Any]:
    """開いているイベント（対応中、新しい順）と、終了の数。"""
    events = load_events(ask.client(), _settings(ask))
    return {"events": [event_value(e) for e in events if e.open][:OPEN_MOST], "closed": sum(1 for e in events if not e.open)}


def _time(v: Any, what: str) -> Optional[int]:
    if v is None or v == "":
        return None
    t = ms_of(v)
    if t is None or not math.isfinite(t):
        raise InputError(f"{what}の日時は読み取り不可")
    return t


def rings_of(value: Any) -> Optional[list]:
    """ページの範囲（経度・緯度の輪の並び）→ 閉じた輪。None: 送られていない。[]: 範囲を外す。"""
    if value is None:
        return None
    if not isinstance(value, list):
        raise InputError("範囲は読み取り不可")
    out, n = [], 0
    for ring in value:
        pts = [[float(p[0]), float(p[1])] for p in ring if isinstance(p, list) and len(p) >= 2 and is_number(p[0]) and is_number(p[1])] \
            if isinstance(ring, list) else []
        if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in pts):
            raise InputError("範囲は経度・緯度（-180〜180・-90〜90）で指定")
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) >= 3:
            out.append([*pts, pts[0]])
            n += len(pts)
    if n > MAX_VERTICES:
        raise InputError(f"範囲の頂点が多すぎる（{MAX_VERTICES} まで）")
    return out


def one(client, s: EventSettings, event_id: str) -> Event:
    """表のイベント（範囲ごと）。"""
    info = client.layer(s.layer.url, refresh=True)
    where = f"{s.layer.fields['id']} = {quote(event_id)}"
    if s.layer.where:
        where = f"({s.layer.where}) AND ({where})"
    rows = client.query_all(s.layer.url, where, geometry=info.geometry_type == "esriGeometryPolygon", limit=10) if event_id else []
    for f in rows:
        e = event_of(f, s.layer.fields)
        if e is not None:
            a = f.get("attributes") or {}
            oid = a.get(info.object_id_field)
            return replace(e, oid=int(oid) if is_number(oid) else e.oid)
    raise InputError("このイベントは見つからない（他の人が削除済みの可能性）")


def save(ask: Ask, body: Any) -> dict[str, Any]:
    """
    新しく作る（id なし）・直す（id あり）。body = {event: {id?, name, kind, status, start, end, note, rings?}, items?: [...]}。
    直すときは送られた項目だけ（ページは直した項目だけを送る）。ほかは今の表のまま（開いている間にほかの人が直したものを戻さない）。
    """
    body = _body(body)
    s = _settings(ask)
    v = body.get("event") if isinstance(body.get("event"), dict) else {}
    ask.user()
    client = ask.client()
    event_id = _text(v.get("id"), 100)
    base = one(client, s, event_id) if event_id else None
    if base is not None:
        v = {**event_value(base), **v}
    name = typed(v.get("name"), "名前", MAX_TEXT)
    if not name:
        raise InputError("名前を入力")
    status = _text(v.get("status"), 20) or OPEN
    if status not in STATUSES:
        raise InputError(f"状態は {'・'.join(STATUSES)} のどちらか")
    start, end = _time(v.get("start"), "始まり"), _time(v.get("end"), "終了")
    if start is not None and end is not None and end < start:
        raise InputError("終了が開始より前")
    rings = rings_of(v.get("rings"))
    values = dict(name=name, kind=_text(v.get("kind")), status=status, start=start, end=end, note=typed(v.get("note"), "メモ", MAX_LONG))
    if base is not None:
        event = replace(base, **values, rings=base.rings if rings is None else (rings or None))
    else:
        new = new_event(name, **{k: x for k, x in values.items() if k != "name"}, rings=rings or None)
        event = replace(new, id=ask.made(lambda: new.id))
    if status == CLOSED and event.end is None:
        event.end = ask.now
    try:
        saved = save_event(client, s, event, original=base)
    except ValueError as error:  # a text longer than its column
        raise InputError(str(error)) from error
    items = items_of(ask, body.get("items"))
    linked = add_links(client, s, [saved.id], items) if items else (0, 0)
    ask.env.changed("events", [saved.id])
    return {"ok": True, "event": event_value(saved, area=True), "new": not event_id, "added": linked[0], "there": linked[1],
            "wrote": wrote(s.layer, s.links if items else None)}


def status(ask: Ask, body: Any) -> dict[str, Any]:
    """終了（終わりの日時がなければ今）・再開。"""
    body = _body(body)
    s = _settings(ask)
    want = _text(body.get("status"), 20)
    if want not in STATUSES:
        raise InputError(f"状態は {'・'.join(STATUSES)} のどちらか")
    ask.user()
    client = ask.client()
    saved = set_status(client, s, one(client, s, _text(body.get("id"), 100)), want, now=ask.now)
    ask.env.changed("events", [saved.id])
    return {"ok": True, "event": event_value(saved, area=True), "wrote": wrote(s.layer)}


def _same_url(a: str, b: str) -> bool:
    return a.strip().rstrip("/").casefold() == b.strip().rstrip("/").casefold()


def sources_of(config, type_: str) -> list[str]:
    """その種類の項目の出どころ（設定ファイルの表の URL。最初のものが既定）。"""
    if config is None:
        return []
    if type_ == "image":
        return [c.url for c in getattr(config, "image_catalogs", None) or [] if getattr(c, "url", "")]
    if type_ == "observation":
        return [st.url for st in getattr(config, "observation_stores", None) or [] if getattr(st, "url", "")] or ["local"]
    if type_ == "request":
        return [st.url for st in getattr(config, "request_stores", None) or [] if getattr(st, "url", "")]
    if type_ == "building":
        b = getattr(config, "buildings", None)
        ledger = getattr(b, "ledger", None) if b is not None else None
        return [ledger.url] if getattr(ledger, "url", "") else []
    return []


def _level_here(book: Any, type_: str, item_id: str) -> str:
    """MIKAGE が読んでいる記録・開いている画像の機密区分（なければ空）。"""
    if book is None or type_ not in ("observation", "image"):
        return ""
    rows = book.records if type_ == "observation" else book.images
    return next((x.level for x in rows if x.id == item_id), "")


def _level_said(config: Any, type_: str, layer: str, word: str) -> str:
    """ページが表から読んだ機密区分（classification.join。外部のカタログの対比表はページが読んだときに済み）。空の画像はカタログの既定。"""
    catalogs = getattr(config, "image_catalogs", None) or [] if type_ == "image" and layer else []
    return word or next((c.words.default for c in catalogs if _same_url(c.url, layer)), "")


def items_of(ask: Ask, value: Any) -> list[LinkItem]:
    """ページで選んだ項目 [{type, id, label, time, layer}] → イベントの項目（種類の違うもの・ID のないものは外す。同じものは 1 つ）。

    機密区分（level）はページの言うものと、MIKAGE が読んでいる記録・画像のもののうち高いほう。
    """
    config = ask.config()
    book = ask.env.book()
    out: dict[tuple[str, str], LinkItem] = {}
    for x in value if isinstance(value, list) else []:
        if not isinstance(x, dict):
            continue
        t, i = _text(x.get("type"), 40), _text(x.get("id"), 255)
        if t not in TYPES or not i:
            continue
        known = sources_of(config, t)
        layer = _text(x.get("layer"), 2000)
        source = next((u for u in known if layer and _same_url(u, layer)), known[0] if known else "")
        t_ms = ms_of(x.get("time")) if x.get("time") not in (None, "") else None
        out.setdefault((t, i), LinkItem(t, i, label=_text(x.get("label")) or i, time=t_ms, source=source,
                                         level=highest_value([_level_said(config, t, layer, _text(x.get("level"), 400)), _level_here(book, t, i)])))
    if len(out) > MAX_ITEMS:
        raise InputError(f"紐付けは 1 回に {MAX_ITEMS} 件まで")
    return list(out.values())


def link(ask: Ask, body: Any) -> dict[str, Any]:
    """選んだ項目（items）をイベント（events: ID の並び）に入れる・外す（unlink: true）。"""
    body = _body(body)
    s = _settings(ask)
    ids = [i for i in (_text(x, 100) for x in (body.get("events") or [] if isinstance(body.get("events"), list) else [])) if i][:50]
    items = items_of(ask, body.get("items"))
    if not ids or not items:
        raise InputError("イベントと追加する項目を選択")
    client = ask.client()
    if body.get("unlink") is True:
        keys = {(x.type, x.item_id) for x in items}
        gone = [x for x in _links(ask, s, ids) if (x.type, x.item_id) in keys]
        removed = remove_links(client, s, gone)
        ask.env.changed("events", ids)
        return {"ok": True, "removed": removed, "wrote": wrote(s.links)}
    added, there = add_links(client, s, ids, items, note=typed(body.get("note"), "メモ", MAX_LONG))
    ask.env.changed("events", ids)
    return {"ok": True, "added": added, "there": there, "wrote": wrote(s.links)}


def of_items(ask: Ask, body: Any) -> dict[str, Any]:
    """選んだ項目が入っているイベント（項目ごと）。"""
    body = _body(body)
    s = _settings(ask)
    items = items_of(ask, body.get("items"))
    found: dict[str, list[str]] = {}
    by_type: dict[str, list[str]] = {}
    for x in items:
        by_type.setdefault(x.type, []).append(x.item_id)
    for t, ids in by_type.items():
        for x in _links(ask, s, item_type=t, item_ids=ids):
            found.setdefault(f"{t}:{x.item_id}", []).append(x.event_id)
    return {"items": found}


def get(ask: Ask, body: Any) -> dict[str, Any]:
    """1 件（範囲ごと、直すとき）と、その項目の数。"""
    body = _body(body)
    s = _settings(ask)
    client = ask.client()
    e = one(client, s, _text(body.get("id"), 100))
    counts: dict[str, int] = {}
    for x in _links(ask, s, [e.id]):
        counts[x.type] = counts.get(x.type, 0) + 1
    return {"event": event_value(e, area=True), "counts": counts}


ROUTES = {
    ("POST", "/list"): listed,
    ("POST", "/get"): get,
    ("POST", "/save"): save,
    ("POST", "/status"): status,
    ("POST", "/link"): link,
    ("POST", "/of"): of_items,
}
