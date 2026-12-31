"""
手元用ダッシュボードの入力の部品「参考情報」 (2026-12-19, tsudo: 「手元用のほうなんだけど、
今のアウトプットだけじゃなくてインプットコンテンツも欲しい」; 設計方針案の 5、2 段目):
出典つきの参考情報 (core/reference_info.py, `referenceInfo`) を手元で入れる。

* 新しく入れる・直す: 題名・出来事の日時・発表日時・出典・文書番号/URL・確度
  （観測記録の確度の段）・分類・地名（共有の関心地域の管理番号）・要旨・メモ、
  場所（ページの地図のパネルで置いた点、なければ場所なし）、機密区分（区分の設定と列があるとき。表の区分から上）。保存は QGIS の
  「参考情報」ドックと同じ save_info（題名なしは不可、同じ ID の再送は更新）。
* 紐付け: ページのほかのパネルで選んだ対象物・観測記録・イベント・建物
  （ITEM_TYPES）。同じ情報と項目は 1 行（add_links のまま）。外すのも選んだ項目だけ。
* 削除: 作った人か管理者（references.delete_any）だけ（can_delete）。紐付けも消え、項目そのものは残る。
* 選んだ項目の参考情報（`of`）: 部品が「この対象物の参考情報 n 件」を出し、押して直す。

書く人はページを開いた PC の MIKAGE の利用者（editTracking の名前）。
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, Optional

from ..reference_info import (
    DELETE_ANY, ITEM_LABELS, ITEM_TYPES, LinkTarget, ReferenceInfo, ReferenceSettings, add_links, can_delete, delete_info,
    load_infos, load_links, new_id, remove_links, save_info, source_text,
)
from .. import classification
from ..esri import EsriError
from .common import Ask, InputError, typed, wrote
from ..util import is_number, js_string, ms_of

LABEL = "参考情報"
#: 表示の上限を超える参考情報は出さない（1 件ごと。_load）。
CAPPED = True
#: 文字の長さの上限（ページから来る値。表の長さを超えたら save_info が断る）。
MAX_TEXT, MAX_LONG = 255, 4000
#: 「最近の参考情報」の件数の上限（ページに出すもの）と、読む上限。
RECENT, MOST = 200, 20_000
#: 1 回に紐付ける・調べる項目の上限。
MAX_ITEMS = 500
#: 発表日時が出来事の日時よりこれ以上前なら確かめてもらう（ドックと同じ 1 年）。
YEAR_MS = 366 * 86_400_000


def _text(v: Any, most: int = MAX_TEXT) -> str:
    return "" if v is None or isinstance(v, (dict, list, bool)) else js_string(v).strip()[:most]


def _body(body: Any) -> dict:
    return body if isinstance(body, dict) else {}


def _settings(ask: Ask) -> ReferenceSettings:
    s = getattr(ask.config(), "reference_info", None)
    if s is None:
        raise InputError("設定ファイルに referenceInfo（参考情報の表）なし。管理者に連絡")
    return s


def reliabilities(config) -> list[str]:
    """観測記録の確度の段（最初の観測記録の保存先のもの、なければ設定ファイルの）。"""
    from ..obs.api import store_vocabulary

    if config is None:
        return []
    stores = list(getattr(config, "observation_stores", None) or [])
    vocabulary = store_vocabulary(stores[0] if stores else None, config.observation_vocabulary)
    return [c.label for c in vocabulary.confidences or []]


def levels_of(ask: Ask, s: ReferenceSettings) -> dict[str, list[str]]:
    """選べる機密区分の名前（levels: 表の区分から上、低い順。区分の設定・表の列がなければ空: 欄を出さない）と、選べる情報の種類
    （categories。表の区分に付いたもの fixed は外せない）。"""
    levels, out = classification.current(), {"levels": [], "categories": [], "fixedCategories": []}
    if not levels:
        return out
    try:
        types = ask.client().layer(s.layer.url).field_types
    except EsriError:
        return out  # 表が読めなければ、保存するときに理由が出る
    if s.layer.fields["securityLevel"] not in types:
        return out
    lowest = levels.of_table("TBL_REFERENCE_INFO")
    # （ダッシュボードの表示の上限を超えるものは選べない: 保存したとたんに見えなくなる）
    out["levels"] = [x.name for x in levels.levels[lowest.rank if lowest is not None else 0:] if ask.shows("TBL_REFERENCE_INFO", x.name)]
    if s.layer.fields["securityCategory"] in types:
        out["fixedCategories"] = [c.name for c in lowest.categories] if lowest is not None else []
        out["categories"] = list(dict.fromkeys([*(c.name for c in levels.categories if ask.shows("TBL_REFERENCE_INFO", classification.join("", c.name))),
                                                *out["fixedCategories"]]))
    return out


def state(ask: Ask) -> dict[str, Any]:
    """部品が最初に読む: 確度の段、選べる機密区分、紐付けられる項目、ほかの人のものも消せるか、出来事の前後の日数。"""
    config = ask.config()
    s = _settings(ask)
    return {
        "reliabilities": reliabilities(config), **levels_of(ask, s),
        "links": s.links is not None, "linkTypes": [[t, ITEM_LABELS[t]] for t in ITEM_TYPES] if s.links is not None else [],
        "deleteAny": bool(ask.env.allows(DELETE_ANY)), "days": s.days,
    }


def info_value(x: ReferenceInfo, user: str = "", admin: bool = False) -> dict[str, Any]:
    """ページに渡す 1 件。"""
    return {
        "id": x.id, "title": x.title, "time": x.time, "published": x.published, "source": x.source, "sourceRef": x.source_ref,
        "sourceText": source_text(x), "reliability": x.reliability, "summary": x.summary, "kind": x.kind, "areaId": x.area_id,
        "note": x.note, "level": classification.label(x.level, "level"), "categories": [c.name for c in classification.current().categories_of(classification.split(x.level)[1])],
        "lon": x.lon, "lat": x.lat, "createdBy": x.created_by, "createdAt": x.created_at,
        "updatedBy": x.updated_by, "updatedAt": x.updated_at, "mayDelete": can_delete(x, user, admin),
    }


def _place(v: dict) -> tuple[Optional[float], Optional[float]]:
    lon, lat = v.get("lon"), v.get("lat")
    if lon is None and lat is None:
        return None, None
    if not (is_number(lon) and is_number(lat)) or not (-180 <= float(lon) <= 180 and -90 <= float(lat) <= 90):
        raise InputError("場所は経度・緯度（-180〜180・-90〜90）で指定")
    return float(lon), float(lat)


def _time(v: Any, what: str) -> Optional[int]:
    if v is None or v == "":
        return None
    t = ms_of(v)
    if t is None or not math.isfinite(t):
        raise InputError(f"{what}の日時は読み取り不可")
    return t


def targets_of(items: Any) -> list[LinkTarget]:
    """ページで選んだ項目 [{type, id, label}] → 紐付ける項目（種類の違うもの・ID のないものは外す。同じものは 1 つ）。"""
    out: dict[tuple[str, str], LinkTarget] = {}
    for x in items if isinstance(items, list) else []:
        if not isinstance(x, dict):
            continue
        t, i = _text(x.get("type"), 40), _text(x.get("id"), 255)
        if t in ITEM_TYPES and i:
            out.setdefault((t, i), LinkTarget(t, i, _text(x.get("label"), 255)))
    if len(out) > MAX_ITEMS:
        raise InputError(f"紐付けは 1 回に {MAX_ITEMS} 件まで")
    return list(out.values())


def _load(ask: Ask, s: ReferenceSettings, **what: Any) -> list[ReferenceInfo]:
    """参考情報（load_infos）のうち、ダッシュボードの表示の上限までのもの。"""
    return [x for x in load_infos(ask.client(), s, **what) if ask.shows("TBL_REFERENCE_INFO", x.level)]


def _one(ask: Ask, s: ReferenceSettings, info_id: str) -> ReferenceInfo:
    found = _load(ask, s, ids=[info_id]) if info_id else []
    if not found:
        raise InputError("この参考情報は見つからない（他の人が削除済みの可能性）")
    return found[0]


def save(ask: Ask, body: Any) -> dict[str, Any]:
    """
    新しく入れる（id なし）・直す（id あり: 表のものに今の値を重ねる）。
    body = {info: {...}, links?: [{type, id, label}]}。保存したもの・紐付けた数。
    """
    body = _body(body)
    s = _settings(ask)
    v = body.get("info") if isinstance(body.get("info"), dict) else {}
    info_id = _text(v.get("id"), 100)
    was = _one(ask, s, info_id) if info_id else None
    if was is not None:
        # 送られた項目だけ（ページは直した項目だけを送る）。ほかは今の表のまま（開いている間にほかの人が直したものを戻さない）
        v = {"title": was.title, "time": was.time, "published": was.published, "lon": was.lon, "lat": was.lat, **v}
    title = typed(v.get("title"), "題名", MAX_TEXT)
    if not title:
        raise InputError("題名を入力")
    t, published = _time(v.get("time"), "出来事"), _time(v.get("published"), "発表")
    if t is None:
        raise InputError("出来事の日時を入力")
    if published is not None and published < t - YEAR_MS:
        raise InputError("発表日時が出来事の日時より 1 年以上前（日時を確認）")
    lon, lat = _place(v)
    values: dict[str, Any] = dict(title=title, time=t, published=published, lon=lon, lat=lat)
    # 送られた項目だけ（直すとき、ページの出さない項目（地名など）は表のまま）
    for key, name, label, most in (("source", "source", "出典", MAX_TEXT), ("sourceRef", "source_ref", "文書番号・URL", 1000),
                                   ("reliability", "reliability", "確度", 64), ("summary", "summary", "要旨", MAX_LONG),
                                   ("kind", "kind", "分類", 1000), ("areaId", "area_id", "地域", 255), ("note", "note", "メモ", MAX_LONG)):
        if key in v:
            values[name] = typed(v.get(key), label, most)
    targets = targets_of(body.get("links"))
    if targets and s.links is None:
        raise InputError("参考情報の紐付けは使用不可（管理者に連絡: referenceInfo.links）")
    ask.user()
    client = ask.client()
    base = was if was is not None else ReferenceInfo(id=ask.made(new_id), title=title)
    level, categories = classification.split(base.level)
    level = _text(v.get("level"), 64) if "level" in v else level
    if isinstance(v.get("categories"), list):
        categories = ",".join(_text(c, 100) for c in v["categories"][:50])
    values["level"] = classification.join(level, categories)
    try:
        saved = save_info(client, s, replace(base, **values), original=was)
    except ValueError as error:  # a text longer than its column
        raise InputError(str(error)) from error
    # 表のとおり（作った人・日時は編集の記録が付ける）
    saved = next(iter(load_infos(client, s, ids=[saved.id])), saved)
    linked = add_links(client, s, [saved.id], targets) if targets else (0, 0)
    ask.env.changed("reference", [saved.id])
    return {"ok": True, "info": info_value(saved, ask.user(), bool(ask.env.allows(DELETE_ANY))), "added": linked[0], "there": linked[1],
            "new": not info_id, "wrote": wrote(s.layer, s.links if targets else None)}


def delete(ask: Ask, body: Any) -> dict[str, Any]:
    """作った人か管理者が消す（紐付けも消え、項目は残る）。"""
    body = _body(body)
    s = _settings(ask)
    x = _one(ask, s, _text(body.get("id"), 100))
    if not can_delete(x, ask.user(), bool(ask.env.allows(DELETE_ANY))):
        raise InputError(f"削除可能なのは作成者（{x.created_by}）か管理者のみ")
    removed = delete_info(ask.client(), s, x)
    ask.env.changed("reference", [x.id])
    return {"ok": True, "id": x.id, "title": x.title, "removed": removed, "wrote": wrote(s.layer, s.links)}


def link(ask: Ask, body: Any) -> dict[str, Any]:
    """参考情報（ids）を選んだ項目（items）に紐付ける・外す（unlink: true）。"""
    body = _body(body)
    s = _settings(ask)
    if s.links is None:
        raise InputError("参考情報の紐付けは使用不可（管理者に連絡: referenceInfo.links）")
    ids = [i for i in (_text(x, 100) for x in (body.get("ids") or [] if isinstance(body.get("ids"), list) else [])) if i][:MAX_ITEMS]
    targets = targets_of(body.get("items"))
    if not ids or not targets:
        raise InputError("参考情報と紐付ける項目を選択")
    client = ask.client()
    if ask.cap is not None:
        shown = {x.id for x in _load(ask, s, ids=ids)}
        ids = [i for i in ids if i in shown]
        if not ids:
            raise InputError("この参考情報は見つからない（他の人が削除済みの可能性）")
    if body.get("unlink") is True:
        keys = {(t.type, t.item_id) for t in targets}
        gone = [x for x in load_links(client, s, ids) if (x.type, x.item_id) in keys]
        removed = remove_links(client, s, gone)
        ask.env.changed("reference", ids)
        return {"ok": True, "removed": removed, "wrote": wrote(s.links)}
    added, there = add_links(client, s, ids, targets)
    ask.env.changed("reference", ids)
    return {"ok": True, "added": added, "there": there, "wrote": wrote(s.links)}


def of_items(ask: Ask, body: Any) -> dict[str, Any]:
    """選んだ項目に紐付いた参考情報（新しい順）と、その紐付け。items なしは空。"""
    body = _body(body)
    s = _settings(ask)
    targets = targets_of(body.get("items"))
    if not targets or s.links is None:
        return {"infos": [], "links": []}
    client = ask.client()
    links = load_links(client, s, items=[(t.type, t.item_id) for t in targets])
    infos = _load(ask, s, ids=list(dict.fromkeys(x.info_id for x in links))) if links else []
    shown = {x.id for x in infos}
    user, admin = ask.user(), bool(ask.env.allows(DELETE_ANY))
    return {
        "infos": [info_value(x, user, admin) for x in infos],
        "links": [{"info": x.info_id, "type": x.type, "id": x.item_id, "label": x.label} for x in links if x.info_id in shown],
    }


def recent(ask: Ask, body: Any) -> dict[str, Any]:
    """出来事の日時が近いもの（days 日前から、新しい順に RECENT 件まで）。"""
    body = _body(body)
    s = _settings(ask)
    days = body.get("days") if is_number(body.get("days")) else 30
    days = min(max(float(days), 1.0), 3660.0)
    infos = _load(ask, s, since=ask.now - days * 86_400_000, most=MOST)
    user, admin = ask.user(), bool(ask.env.allows(DELETE_ANY))
    return {"infos": [info_value(x, user, admin) for x in infos[:RECENT]], "more": len(infos) > RECENT}


ROUTES = {
    ("POST", "/save"): save,
    ("POST", "/delete"): delete,
    ("POST", "/link"): link,
    ("POST", "/of"): of_items,
    ("POST", "/recent"): recent,
}
