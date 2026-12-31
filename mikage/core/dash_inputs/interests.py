"""
手元用ダッシュボードの入力の部品「個人の関心地域・地点」 (2026-12-19; 設計方針案の 8、2 段目):
自分の関心地域・地点 (core/interests.py, `interests`) をページの地図のパネルで描いて保存し、
名前・色・メモを直し、消す。QGIS の「関心地域・地点」ドックと同じ save_interest・delete_interests
（自分の行だけ: OWNER_USER = 開いた PC の MIKAGE の利用者）。

* 一覧（`state`）: 自分の地点・地域（名前順）と、その形（地図のパネルに薄く出すため）。
* 保存: 新しく（id なし: 形が必要）・直す（id あり: 形を送らなければ今の形のまま）。
* 削除: 選んだものだけ。

QGIS の地図の「関心地点」「関心地域」と新着画像のカードは、MIKAGE が書いたあとに読み直す
（ページの窓口が書いた表を QGIS の側に知らせる）。
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Optional

from ..interests import AREA, KIND_LABELS, KINDS, POINT, Interest, InterestSettings, delete_interests, load_interests, new_interest, save_interest
from .common import Ask, InputError, typed, wrote
from ..util import is_color, is_number, js_string

LABEL = "個人の関心地域・地点"
#: None of its tables says 機密区分 one row at a time (one over the 表示の上限 as a whole: the page hides the part).
CAPPED = True
MAX_TEXT, MAX_LONG = 255, 4000
MAX_VERTICES = 20_000
MAX_DELETE = 500


def _text(v: Any, most: int = MAX_TEXT) -> str:
    return "" if v is None or isinstance(v, (dict, list, bool)) else js_string(v).strip()[:most]


def _body(body: Any) -> dict:
    return body if isinstance(body, dict) else {}


def _settings(ask: Ask) -> InterestSettings:
    s = getattr(ask.config(), "interests", None)
    if s is None:
        raise InputError("設定ファイルに interests（個人の関心地域・地点の表）なし。管理者に連絡")
    return s


def item_value(i: Interest) -> dict[str, Any]:
    """ページに渡す 1 件（形は経度・緯度。地域は Esri の輪のまま）。"""
    out: dict[str, Any] = {"id": i.id, "kind": i.kind, "name": i.name, "color": i.color, "note": i.note, "shape": i.shape_text(),
                           "updatedAt": i.updated_at}
    if i.kind == POINT and i.has_shape:
        out["point"] = [i.x, i.y]
    elif i.kind == AREA and i.has_shape:
        out["rings"] = i.rings
    return out


def state(ask: Ask) -> dict[str, Any]:
    """見出し・既定の色・使える種類（地点・地域）。一覧は `list`。"""
    s = _settings(ask)
    return {"label": s.label, "color": s.color, "kinds": [[k, KIND_LABELS[k]] for k in s.kinds]}


def listed(ask: Ask, _body: Any) -> dict[str, Any]:
    """自分の地点・地域（表の順）と、その形（地図のパネルに薄く出す）。"""
    return {"items": [item_value(i) for i in _mine(ask, _settings(ask))]}


def _point(v: Any) -> Optional[tuple[float, float]]:
    if v is None:
        return None
    if not (isinstance(v, list) and len(v) >= 2 and is_number(v[0]) and is_number(v[1])):
        raise InputError("地点は読み取り不可")
    x, y = float(v[0]), float(v[1])
    if not (-180 <= x <= 180 and -90 <= y <= 90):
        raise InputError("地点は経度・緯度（-180〜180・-90〜90）で指定")
    return x, y


def _rings(value: Any) -> Optional[list]:
    """ページの範囲（経度・緯度の輪の並び）→ 閉じた輪。None: 送られていない。"""
    if value is None:
        return None
    if not isinstance(value, list):
        raise InputError("地域の形状は読み取り不可")
    out, n = [], 0
    for ring in value:
        pts = [[float(p[0]), float(p[1])] for p in ring if isinstance(p, list) and len(p) >= 2 and is_number(p[0]) and is_number(p[1])] \
            if isinstance(ring, list) else []
        if any(not (-180 <= x <= 180 and -90 <= y <= 90) for x, y in pts):
            raise InputError("地域は経度・緯度（-180〜180・-90〜90）で指定")
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) >= 3:
            out.append([*pts, pts[0]])
            n += len(pts)
    if n > MAX_VERTICES:
        raise InputError(f"地域の頂点が多すぎる（{MAX_VERTICES} まで）")
    return out


def _mine(ask: Ask, s: InterestSettings) -> list[Interest]:
    return load_interests(ask.client(), s, ask.user())


def save(ask: Ask, body: Any) -> dict[str, Any]:
    """body = {item: {id?, kind, name, color, note, point? | rings?}}。保存したもの。"""
    body = _body(body)
    s = _settings(ask)
    v = body.get("item") if isinstance(body.get("item"), dict) else {}
    item_id = _text(v.get("id"), 100)
    user = ask.user()
    base = next((i for i in _mine(ask, s) if i.id == item_id), None) if item_id else None
    if base is not None:
        # 送られた項目だけ（ページは直した項目だけを送る）。ほかは今の表のまま（別の画面で直したものを戻さない）
        v = {"name": base.name, "note": base.note, **v}
    elif item_id:
        raise InputError("この関心地域・地点は見つからない（別の PC で削除済みの可能性）")
    name = typed(v.get("name"), "名前", MAX_TEXT)
    if not name:
        raise InputError("名前を入力")
    color = _text(v.get("color"), 40)
    if color and not is_color(color):
        raise InputError("色は #rrggbb で指定")
    point, rings = _point(v.get("point")), _rings(v.get("rings"))
    if base is not None:
        item = replace(base, name=name, color=color or base.color, note=typed(v.get("note"), "メモ", MAX_LONG))
        if base.kind == POINT and point is not None:
            item = replace(item, x=point[0], y=point[1])
        if base.kind == AREA and rings is not None:
            if not rings:
                raise InputError("地域の形が必要（地図のパネルで描く）")
            item = replace(item, rings=rings)
    else:
        kind = _text(v.get("kind"), 10) or (POINT if point is not None else AREA)
        if kind not in KINDS:
            raise InputError("種類は地点か地域")
        if kind not in s.kinds:
            raise InputError(f"関心{KIND_LABELS[kind]}の保存先が未設定（管理者に連絡: interests.{'points' if kind == POINT else 'areas'}）")
        if kind == POINT and point is None or kind == AREA and not rings:
            raise InputError(f"{'地点を地図のパネルで指定' if kind == POINT else '地域を地図のパネルで描く'}")
        new = new_interest(kind, s, name=name, note=typed(v.get("note"), "メモ", MAX_LONG),
                           **({"color": color} if color else {}),
                           **({"x": point[0], "y": point[1]} if kind == POINT else {"rings": rings}))
        item = replace(new, id=ask.made(lambda: new.id))
    try:
        saved = save_interest(ask.client(), s, item, user)
    except ValueError as error:
        raise InputError(str(error)) from None
    ask.env.changed("interests", [saved.id])
    return {"ok": True, "item": item_value(saved), "new": not item_id, "wrote": wrote(s.source(saved.kind))}


def delete(ask: Ask, body: Any) -> dict[str, Any]:
    """body = {ids: [...]}。自分のものだけ消す。"""
    body = _body(body)
    s = _settings(ask)
    ids = {i for i in (_text(x, 100) for x in (body.get("ids") or [] if isinstance(body.get("ids"), list) else [])) if i}
    if not ids:
        raise InputError("削除する関心地域・地点を選択")
    if len(ids) > MAX_DELETE:
        raise InputError(f"1 回に {MAX_DELETE} 件まで")
    items = [i for i in _mine(ask, s) if i.id in ids]
    if not items:
        raise InputError("選択したものは見つからない（別の PC で削除済みの可能性）")
    done, failed = delete_interests(ask.client(), s, items)
    ask.env.changed("interests", [i.id for i in items])
    return {"ok": not failed, "done": done, "failed": failed, "wrote": wrote(*(s.source(k) for k in sorted({i.kind for i in items})))}


ROUTES = {
    ("POST", "/list"): listed,
    ("POST", "/save"): save,
    ("POST", "/delete"): delete,
}
