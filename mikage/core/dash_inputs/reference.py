"""
手元用ダッシュボードの入力の部品「参考情報」 (2026-12-19, tsudo: 「手元用のほうなんだけど、
今のアウトプットだけじゃなくてインプットコンテンツも欲しい」; 設計方針案の 5、2 段目):
出典つきの参考情報 (core/reference_info.py, `referenceInfo`) を手元で入れる。

* 新しく入れる・直す: 題名・出来事の日時・発表日時・出典・文書番号/URL・確度
  （観測記録の確度の段）・分類・地名（共有の関心地域の管理番号）・要旨・メモ、
  場所（ページの地図のパネルで置いた点、なければ場所なし）。保存は QGIS の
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
from ..util import is_number, js_string, ms_of

LABEL = "参考情報"
#: 文字の長さの上限（ページから来る値。表の長さはさらに save_info が切る）。
MAX_TEXT, MAX_LONG = 500, 4000
#: 1 回に紐付ける・調べる項目の上限。
MAX_ITEMS = 500
#: 発表日時が出来事の日時よりこれ以上前なら確かめてもらう（ドックと同じ 1 年）。
YEAR_MS = 366 * 86_400_000


class Refused(ValueError):
    """ページに理由をそのまま返す（保存しない）。"""


def _text(v: Any, most: int = MAX_TEXT) -> str:
    return "" if v is None else js_string(v).strip()[:most]


def _settings(ask) -> ReferenceSettings:
    config = ask.config()
    s = getattr(config, "reference_info", None) if config is not None else None
    if s is None:
        raise Refused("設定ファイルに referenceInfo（参考情報の表）なし。管理者に連絡")
    return s


def reliabilities(config) -> list[str]:
    """観測記録の確度の段（最初の観測記録の保存先のもの、なければ設定ファイルの）。"""
    from ..obs.setup import store_vocabulary

    if config is None:
        return []
    stores = list(getattr(config, "observation_stores", None) or [])
    vocabulary = store_vocabulary(stores[0] if stores else None, config.observation_vocabulary)
    return [c.label for c in vocabulary.confidences or []]


def state(ask) -> dict[str, Any]:
    """部品が最初に読む: 使えるか、確度の段、紐付けられる項目、消せるか。"""
    config = ask.config()
    s = getattr(config, "reference_info", None) if config is not None else None
    if s is None:
        return {"ready": False, "why": "設定ファイルに referenceInfo（参考情報の表）なし。管理者に連絡"}
    return {
        "ready": True, "user": ask.user(), "reliabilities": reliabilities(config),
        "links": s.links is not None, "linkTypes": [[t, ITEM_LABELS[t]] for t in ITEM_TYPES] if s.links is not None else [],
        "deleteAny": bool(ask.allows(DELETE_ANY)), "days": s.days,
    }


def info_value(x: ReferenceInfo, user: str = "", admin: bool = False) -> dict[str, Any]:
    """ページに渡す 1 件。"""
    return {
        "id": x.id, "title": x.title, "time": x.time, "published": x.published, "source": x.source, "sourceRef": x.source_ref,
        "sourceText": source_text(x), "reliability": x.reliability, "summary": x.summary, "kind": x.kind, "areaId": x.area_id,
        "note": x.note, "lon": x.lon, "lat": x.lat, "createdBy": x.created_by, "createdAt": x.created_at,
        "updatedBy": x.updated_by, "updatedAt": x.updated_at, "mayDelete": can_delete(x, user, admin),
    }


def _place(v: dict) -> tuple[Optional[float], Optional[float]]:
    lon, lat = v.get("lon"), v.get("lat")
    if lon is None and lat is None:
        return None, None
    if not (is_number(lon) and is_number(lat)) or not (-180 <= float(lon) <= 180 and -90 <= float(lat) <= 90):
        raise Refused("場所は経度・緯度（-180〜180・-90〜90）で指定")
    return float(lon), float(lat)


def _time(v: Any, what: str) -> Optional[int]:
    if v is None or v == "":
        return None
    t = ms_of(v)
    if t is None or not math.isfinite(t):
        raise Refused(f"{what}の日時が読めない")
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
        raise Refused(f"紐付けは 1 回に {MAX_ITEMS} 件まで")
    return list(out.values())


def _one(ask, s: ReferenceSettings, info_id: str) -> ReferenceInfo:
    found = load_infos(ask.client(), s, ids=[info_id]) if info_id else []
    if not found:
        raise Refused("この参考情報はもうない（ほかの人が削除済みか）")
    return found[0]


def save(ask, body: dict) -> dict[str, Any]:
    """
    新しく入れる（id なし）・直す（id あり: 表のものに今の値を重ねる）。
    body = {info: {...}, links?: [{type, id, label}]}。保存したもの・紐付けた数。
    """
    s = _settings(ask)
    v = body.get("info") if isinstance(body.get("info"), dict) else {}
    title = _text(v.get("title"))
    if not title:
        raise Refused("題名を入力")
    t, published = _time(v.get("time"), "出来事"), _time(v.get("published"), "発表")
    if t is None:
        raise Refused("出来事の日時を入力")
    if published is not None and published < t - YEAR_MS:
        raise Refused("発表日時が出来事の日時より 1 年以上前（日時を確認）")
    lon, lat = _place(v)
    values = dict(title=title, time=t, published=published, source=_text(v.get("source")), source_ref=_text(v.get("sourceRef")),
                  reliability=_text(v.get("reliability"), 100), summary=_text(v.get("summary"), MAX_LONG), kind=_text(v.get("kind")),
                  area_id=_text(v.get("areaId"), 255), note=_text(v.get("note"), MAX_LONG), lon=lon, lat=lat)
    info_id = _text(v.get("id"), 100)
    targets = targets_of(body.get("links"))
    if targets and s.links is None:
        raise Refused("参考情報の紐付けは使用不可（管理者に連絡: referenceInfo.links）")
    client = ask.client()
    base = _one(ask, s, info_id) if info_id else ReferenceInfo(id=new_id(), title=title)
    saved = save_info(client, s, replace(base, **values))
    # 表のとおり（作った人・日時は編集の記録が付ける）
    saved = next(iter(load_infos(client, s, ids=[saved.id])), saved)
    linked = add_links(client, s, [saved.id], targets) if targets else (0, 0)
    wrote = [s.layer.url, *([s.links.url] if targets and s.links else [])]
    return {"ok": True, "info": info_value(saved, ask.user(), bool(ask.allows(DELETE_ANY))), "added": linked[0], "there": linked[1],
            "new": not info_id, "wrote": wrote}


def delete(ask, body: dict) -> dict[str, Any]:
    """作った人か管理者が消す（紐付けも消え、項目は残る）。"""
    s = _settings(ask)
    x = _one(ask, s, _text(body.get("id"), 100))
    if not can_delete(x, ask.user(), bool(ask.allows(DELETE_ANY))):
        raise Refused(f"削除可能なのは作成者（{x.created_by}）か管理者だけ")
    removed = delete_info(ask.client(), s, x)
    return {"ok": True, "id": x.id, "title": x.title, "removed": removed, "wrote": [s.layer.url, *([s.links.url] if s.links else [])]}


def link(ask, body: dict) -> dict[str, Any]:
    """参考情報（ids）を選んだ項目（items）に紐付ける・外す（unlink: true）。"""
    s = _settings(ask)
    if s.links is None:
        raise Refused("参考情報の紐付けは使用不可（管理者に連絡: referenceInfo.links）")
    ids = [i for i in (_text(x, 100) for x in (body.get("ids") or [] if isinstance(body.get("ids"), list) else [])) if i][:MAX_ITEMS]
    targets = targets_of(body.get("items"))
    if not ids or not targets:
        raise Refused("参考情報と紐付ける項目を選択")
    client = ask.client()
    if body.get("unlink") is True:
        keys = {(t.type, t.item_id) for t in targets}
        gone = [x for x in load_links(client, s, ids) if (x.type, x.item_id) in keys]
        return {"ok": True, "removed": remove_links(client, s, gone), "wrote": [s.links.url]}
    added, there = add_links(client, s, ids, targets)
    return {"ok": True, "added": added, "there": there, "wrote": [s.links.url]}


def of_items(ask, body: dict) -> dict[str, Any]:
    """選んだ項目に紐付いた参考情報（新しい順）と、その紐付け。items なしは空。"""
    s = _settings(ask)
    targets = targets_of(body.get("items"))
    if not targets or s.links is None:
        return {"infos": [], "links": []}
    client = ask.client()
    links = load_links(client, s, items=[(t.type, t.item_id) for t in targets])
    infos = load_infos(client, s, ids=list(dict.fromkeys(x.info_id for x in links))) if links else []
    user, admin = ask.user(), bool(ask.allows(DELETE_ANY))
    return {
        "infos": [info_value(x, user, admin) for x in infos],
        "links": [{"info": x.info_id, "type": x.type, "id": x.item_id, "label": x.label} for x in links],
    }


ROUTES = {
    ("GET", "/state"): lambda ask, _body: state(ask),
    ("POST", "/save"): save,
    ("POST", "/delete"): delete,
    ("POST", "/link"): link,
    ("POST", "/of"): of_items,
}
