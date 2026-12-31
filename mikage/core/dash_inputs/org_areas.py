"""
手元用ダッシュボードの入力部品「共有の関心地域」 (tsudo 2026-12-19: 入力の部品の案 8「関心地点の登録・見直し」に
「点じゃなくてポリゴンなら…」; 設計方針「この方針で作る」): 組織の関心地域 (core/named_areas.py: 地名の表
TBL_NAMED_AREA の用途 関心地域・両方の行) をページの地図のパネルで描いて登録し、一覧で見直して直す。QGIS の
「関心地域・地点 ▸ 共有」タブと同じ関数・同じ決まりで書く（全員が編集可: 担当の機能なし）。

* 一覧（`list`）: 行の項目（形は読まない: 形は `get` で）、依頼の数（共有の関心地域につながる撮像依頼: 管理番号）、
  見直しの目印（`marks_of`: 形なし・管理番号なし・カテゴリーなし…・1 年以上更新なし）、選べる値（カテゴリーの木・
  国・上位の地域・チーム・種類）、レイヤーにない項目（欄を出さない）。
* 1 つ（`get`）: その行の今の値と形、つながる撮像依頼。この地域の画像（`images`: 最後の画像と直近 30 日の枚数）は
  画像カタログを読むので別に。
* 保存（`save`）: 新しく（形が必要）・直す（送った項目だけ。形を送れば形も）。「共有」タブの保存と同じく、管理番号は
  空なら付番、依頼がつながる地域は管理番号を変えない。形を変えたら、つながる撮像依頼を地域の形に合わせ
  （core/request/area_follow.follow_area）、観測記録の属性ルールを動かす（core/area_rules: 多いときは動かさず、
  「共有」タブの「観測記録の属性ルールを実行…」に任せる。QGIS では聞いてから動かす件数）。
* 削除はしない（「有効」を外す: 「共有」タブと同じ）。

QGIS の「共有」タブ・地図の「共有の関心地域」・新着画像のカードは、書いたあとに読み直す（ui/dash_inputs_web.py の
REREAD）。撮像依頼のドックも、依頼を地域の形に合わせたときは読み直す。
"""
from __future__ import annotations

import re
import time
from dataclasses import replace
from datetime import date, timedelta
from typing import Any, Optional

from .. import area_rules
from ..esri import EsriError
from ..named_areas import (
    AREA_USES, PRIORITY_DEFAULT, PRIORITY_MAX, PRIORITY_MIN, USE_INTEREST, AreaList, NamedAreaSettings, OrgArea, aliases_of,
    area_color, area_of, category_tree, check_area, load_areas, priority_of, save_area, settings_for,
)
from ..request.api import area_links, follow_area, load_groups, load_requests, links_of
from ..util import is_color, is_number, js_string
from .common import Ask, InputError, field_of, typed, wrote

LABEL = "共有の関心地域"
#: 最後の画像・枚数は、表示の上限までの画像だけ（_shown_images）。
CAPPED = True
#: そのとき、1 つのカタログから読む新しい画像の数。
CAP_PAGE = 1000
#: 一覧を読み直さずに使う間（秒）: 一覧のあとの 1 つ・保存の点検が同じものを読む。
KEEP_S = 20
#: 上位の地域の候補の上限（地名は数千: 打って絞る）。
MOST_PARENTS = 20_000
#: 地域の頂点の上限・輪の上限（ページから来る形）。
MOST_VERTICES, MOST_RINGS = 20_000, 500
#: 「1 年以上更新なし」の日数。
STALE_DAYS = 365
#: この地域の画像: 直近の日数。
RECENT_DAYS = 30
#: 1 つの地域につながる撮像依頼を出す数。
MOST_REQUESTS = 30
MAX_TEXT, MAX_LONG = 255, 4000

#: 見直しの目印（一覧の言葉）。
NO_SHAPE, NO_ID, NO_CATEGORY, UNKNOWN_CATEGORY, NO_COUNTRY, UNKNOWN_PARENT, STALE = (
    "形なし", "管理番号なし", "カテゴリーなし", "カテゴリーが表になし", "国なし", "上位の地域が不明", "1 年以上更新なし")

#: ページの項目の名前 → 役割（設定ファイルの fields の名前）。
ROLES = {"id": "id", "name": "name", "kana": "kana", "aliases": "alias", "use": "use", "kind": "kind", "country": "country",
         "category": "category", "parent": "parent", "ownerGroup": "ownerGroup", "priority": "priority", "color": "color",
         "note": "note", "nameEn": "nameEn", "active": "active"}


def _text(v: Any, most: int = MAX_TEXT) -> str:
    return "" if v is None or isinstance(v, (dict, list, bool)) else js_string(v).strip()[:most]


def _body(body: Any) -> dict:
    return body if isinstance(body, dict) else {}


def _settings(ask: Ask) -> NamedAreaSettings:
    s = settings_for(ask.config())
    if s is None:
        raise InputError("設定ファイルに namedAreas（共有の関心地域の表）なし。管理者に連絡")
    return s


def _editable(s: NamedAreaSettings) -> bool:
    return bool(re.search(r"/FeatureServer/\d+/?$", s.areas.url, re.IGNORECASE))


def state(ask: Ask) -> dict[str, Any]:
    """見出し・種類の一覧・用途・重要度の範囲・管理番号の形・書けるか。一覧と選べる値は `list`。"""
    s = _settings(ask)
    return {"label": s.label, "own": s.own, "editable": _editable(s), "kinds": [[k.name, k.en] for k in s.kinds],
            "uses": list(AREA_USES), "priority": [PRIORITY_MIN, PRIORITY_MAX, PRIORITY_DEFAULT], "idExample": s.id_text(123),
            "countries": s.countries is not None, "categories": s.categories is not None}


# ---- 見直しの目印 ------------------------------------------------------------------------------------


def marks_of(a: OrgArea, now_ms: float, has: set, category_ids: Optional[set], area_ids: set) -> list[str]:
    """
    見直しの目印（一覧に出す。ないものは []）。`has`: レイヤーにある役割（ない項目は問わない）。`category_ids`:
    カテゴリーの表の ID（表がなければ None: カテゴリーが表にあるかは問わない）。`area_ids`: 全体の管理番号（大文字）。
    """
    out: list[str] = []
    if a.is_interest and a.rings is not None and not a.has_shape:
        out.append(NO_SHAPE)
    if "id" in has and not a.id:
        out.append(NO_ID)
    if "category" in has:
        if not a.category:
            out.append(NO_CATEGORY)
        elif category_ids is not None and a.category.casefold() not in category_ids:
            out.append(UNKNOWN_CATEGORY)
    if "country" in has and not a.country:
        out.append(NO_COUNTRY)
    if "parent" in has and a.parent and a.parent.strip().upper() not in area_ids:
        out.append(UNKNOWN_PARENT)
    if a.updated_at is not None and now_ms - a.updated_at > STALE_DAYS * 86_400_000:
        out.append(STALE)
    return out


# ---- 読む --------------------------------------------------------------------------------------------


def _loaded(ask: Ask, s: NamedAreaSettings, fresh: bool = False) -> AreaList:
    """地名のレイヤーの行（KEEP_S の間は読み直さない。fresh: 読み直す）。"""
    key = ("org_areas", s.areas.url)
    kept = ask.kept.get(key)
    if not fresh and kept is not None and time.monotonic() - kept[0] < KEEP_S:
        return kept[1]
    try:
        lst = load_areas(ask.client(), s)
    except EsriError as error:
        raise InputError(f"共有の関心地域の読み込みに失敗: {error}") from None
    ask.kept[key] = (time.monotonic(), lst)
    return lst


def _forget(ask: Ask, s: NamedAreaSettings) -> None:
    ask.kept.pop(("org_areas", s.areas.url), None)


def _has(s: NamedAreaSettings, lst: AreaList) -> set:
    """レイヤーにある役割（ページはない項目の欄を出さない）。"""
    return {role for role, name in s.areas.fields.items() if name in lst.fields}


def _requests(ask: Ask) -> tuple[list[tuple[Any, list]], list[str]]:
    """撮像依頼の保存先ごとの依頼（読めなかった保存先は理由に）。"""
    out, problems = [], []
    for store in getattr(ask.config(), "request_stores", None) or []:
        try:
            out.append((store, load_requests(ask.client(), store, None)))
        except EsriError as error:
            problems.append(f"{store.label}の撮像依頼は読み込み不可: {error}")
    return out, problems


def _teams(ask: Ask) -> list[str]:
    """チームの名前（担当チームの候補: 撮像依頼のチームの表。読めなければなし）。"""
    store = next((st for st in getattr(ask.config(), "request_stores", None) or [] if st.groups), None)
    if store is None:
        return []
    try:
        return [g.name for g in load_groups(ask.client(), store.groups, store.group_fields, None) if g.active]
    except EsriError:
        return []


def _links_value(links: Any) -> dict[str, int]:
    return {"total": links.total, "active": links.active, "following": links.following}


def area_value(a: OrgArea, lst: Optional[AreaList] = None, links: Any = None, marks: Optional[list] = None,
               rings: bool = False) -> dict[str, Any]:
    """ページに渡す 1 件（rings: 形も。経度・緯度の Esri の輪のまま）。"""
    out: dict[str, Any] = {
        "key": a.key, "oid": a.oid, "id": a.id, "name": a.name, "kana": a.kana, "aliases": ", ".join(a.aliases), "use": a.use,
        "kind": a.kind, "kindEn": a.kind_en, "country": a.country, "category": a.category, "parent": a.parent,
        "ownerGroup": a.owner_group, "priority": a.priority, "color": a.color, "note": a.note, "nameEn": a.name_en, "active": a.active,
        "updatedAt": a.updated_at, "updatedBy": a.updated_by, "interest": a.is_interest,
        "shape": a.shape_text(), "colorShown": area_color(a, (lst.categories if lst is not None else None) or None),
    }
    if links is not None:
        out["requests"] = _links_value(links)
    if marks is not None:
        out["marks"] = marks
    if rings:
        out["rings"] = a.rings if a.has_shape else []
    return out


def listed(ask: Ask, body: Any) -> dict[str, Any]:
    """
    一覧（body = {show: "interest"（既定: 関心地域・両方）| "all", fresh?}）: 行の項目・依頼の数・見直しの目印と、
    選べる値（カテゴリーの木・国・上位の地域・チーム）、レイヤーにある項目、書けるか。
    """
    body = _body(body)
    s = _settings(ask)
    lst = _loaded(ask, s, bool(body.get("fresh")))
    show_all = body.get("show") == "all"
    has = _has(s, lst)
    stores, problems = _requests(ask)
    links = area_links(r for _st, rs in stores for r in rs)
    category_ids = {c.id.casefold() for c in lst.categories} if lst.categories is not None else None
    area_ids = {a.id.strip().upper() for a in lst.areas if a.id}
    now = ask.now
    areas = [area_value(a, lst, links_of(links, a.id), marks_of(a, now, has, category_ids, area_ids))
             for a in lst.areas if show_all or a.is_interest]
    parents = [[a.id, a.name] for a in lst.areas if a.id][:MOST_PARENTS]
    if lst.category_failure:
        problems.append(f"カテゴリーは取得不可: {lst.category_failure}")
    return {
        "areas": areas, "all": len(lst.areas), "has": sorted(has), "editable": lst.editable and _editable(s),
        "categories": [{"id": c.id, "name": c.name, "depth": d, "color": c.color, "active": c.active}
                       for d, c in category_tree(lst.categories or [])],
        "countries": [[code, name] for code, name in lst.countries], "parents": parents, "teams": _teams(ask),
        "problems": problems,
    }


def _row(ask: Ask, s: NamedAreaSettings, oid: int) -> Optional[OrgArea]:
    """その行の今の値と形（なければ None）。"""
    client = ask.client()
    try:
        info = client.layer(s.areas.url, None)
        rows = client.query_all(s.areas.url, f"{info.object_id_field} = {int(oid)}", None, geometry=True, limit=5)
    except EsriError as error:
        raise InputError(f"共有の関心地域の読み込みに失敗: {error}") from None
    if not rows:
        return None
    r = rows[0]
    rings = (r.get("geometry") or {}).get("rings")
    return area_of(r.get("attributes") or {}, s.areas.fields, info.object_id_field, rings if isinstance(rings, list) else [])


def _oid(body: dict) -> int:
    oid = body.get("oid")
    if not is_number(oid) or isinstance(oid, bool) or int(oid) != oid:
        raise InputError("地域を一覧から選択")
    return int(oid)


def _linked(stores: list[tuple[Any, list]], area_id: str) -> list[dict[str, Any]]:
    """その地域（管理番号）につながる撮像依頼（新しい順に MOST_REQUESTS まで）。"""
    key = (area_id or "").strip().upper()
    if not key:
        return []
    out = []
    for st, rs in stores:
        for r in rs:
            if r.named_area_id.strip().upper() == key:
                out.append({"store": st.label, "id": r.id, "name": r.name or r.id, "status": r.status, "category": r.category,
                            "follow": bool(r.area_follow), "updatedAt": r.updated})
    out.sort(key=lambda x: -(x["updatedAt"] or 0))
    return out[:MOST_REQUESTS]


def get(ask: Ask, body: Any) -> dict[str, Any]:
    """1 つ（body = {oid}）: 今の値と形、つながる撮像依頼。"""
    body = _body(body)
    s = _settings(ask)
    a = _row(ask, s, _oid(body))
    if a is None:
        raise InputError("この地域は見つからない（別の PC で削除済みの可能性）")
    stores, problems = _requests(ask)
    linked = _linked(stores, a.id)
    links = links_of(area_links(r for _st, rs in stores for r in rs), a.id)
    return {"area": area_value(a, None, links, rings=True), "requests": linked, "problems": problems}


def _shown_images(ask: Ask, client, c, base: dict, order: str, object_id: str, since: int) -> tuple[Optional[dict], int, str]:
    """
    1 件ごとの区分のあるカタログの、表示の上限までの最後の画像・直近の枚数と、言うこと（新しい順に CAP_PAGE 枚まで読む）。
    """
    from ..catalog.api import listed_image, record_of

    answer = client.ask(f"{c.url}/query", {**base, "orderByFields": f"{order} DESC", "resultRecordCount": str(CAP_PAGE),
                                            "returnGeometry": "false"}, None)
    records = [record_of(f, c, object_id) for f in answer.get("features") or []]
    times = {id(r): shown.time for r in records if (shown := listed_image(r)) is not None and shown.time is not None}
    within = [r for r in records if id(r) in times and ask.shows_image(r.level)]
    oldest = min(times.values(), default=since)
    short = f"{c.label}: 新しい {CAP_PAGE} 枚までの集計" if len(records) >= CAP_PAGE and oldest >= since else ""
    last = max(within, key=lambda r: times[id(r)], default=None)
    return (None if last is None else {"id": last.id, "time": times[id(last)], "sensor": (last.sensor or "").strip(), "catalog": c.label},
            sum(1 for r in within if times[id(r)] >= since), short)


def images(ask: Ask, body: Any) -> dict[str, Any]:
    """
    この地域の画像（body = {oid} か {rings}）: 画像カタログごとに、形に重なる最後の画像と直近 RECENT_DAYS 日の枚数。
    読めないカタログは飛ばす（理由は problems）。
    """
    from ..catalog.api import CatalogSearch, listed_image, read_catalog_layer, record_of, search_query
    from ..shapes import esri_rings

    body = _body(body)
    rings = body.get("rings")
    if rings is None:
        s = _settings(ask)
        a = _row(ask, s, _oid(body))
        rings = a.rings if a is not None and a.has_shape else None
    else:
        rings = rings_of(rings)
    if not rings:
        return {"last": None, "recent": 0, "days": RECENT_DAYS, "problems": []}
    shape = {"rings": esri_rings(rings)}
    since = (date.fromtimestamp(ask.now / 1000) - timedelta(days=RECENT_DAYS)).isoformat()
    client = ask.client()
    last, recent, problems = None, 0, []
    for c in getattr(ask.config(), "image_catalogs", None) or []:
        try:
            if not c.says_level and not ask.shows_image(""):
                continue
            layer = read_catalog_layer(client, c, None)
            if ask.cap is not None and c.says_level:
                base, order = search_query(client, c, layer, CatalogSearch(), shape, None)
                if order:
                    newest, n, short = _shown_images(ask, client, c, base, order, layer.object_id_field, ask.now - RECENT_DAYS * 86_400_000)
                    recent += n
                    if newest is not None and (last is None or newest["time"] > (last["time"] or 0)):
                        last = newest
                    if short:
                        problems.append(short)
                continue
            base, order = search_query(client, c, layer, CatalogSearch(acquired_from=since), shape, None)
            spatial = {k: base[k] for k in ("geometry", "geometryType", "inSR", "spatialRel") if k in base}
            got = client.ask(f"{c.url}/query", {"where": base["where"], **spatial, "returnCountOnly": "true"}, None).get("count")
            recent += int(got) if is_number(got) and not isinstance(got, bool) else 0
            if order:
                base, _ = search_query(client, c, layer, CatalogSearch(), shape, None)
                answer = client.ask(f"{c.url}/query", {**base, "orderByFields": f"{order} DESC", "resultRecordCount": "1",
                                                        "returnGeometry": "false"}, None)
                features = answer.get("features") or []
                if features:
                    rec = record_of(features[0], c, layer.object_id_field)
                    shown = listed_image(rec)
                    when = shown.time if shown is not None else None
                    if when is not None and (last is None or when > (last["time"] or 0)):
                        last = {"id": rec.id, "time": when, "sensor": (rec.sensor or "").strip(), "catalog": c.label}
        except (EsriError, ValueError, TypeError, KeyError) as error:
            problems.append(f"{c.label}: {error}")
    return {"last": last, "recent": recent, "days": RECENT_DAYS, "problems": problems[:3]}


# ---- 保存 --------------------------------------------------------------------------------------------


def rings_of(value: Any) -> list:
    """ページの形（経度・緯度の輪の並び。穴も輪のまま: MIKAGE が入れ子で向きを決める）→ 閉じた輪。"""
    if not isinstance(value, list):
        raise InputError("地域の形状は読み取り不可")
    out, n = [], 0
    for ring in value[:MOST_RINGS + 1]:
        if not isinstance(ring, list):
            raise InputError("地域の形状は読み取り不可")
        pts = []
        for p in ring:
            if not (isinstance(p, list) and len(p) >= 2 and is_number(p[0]) and is_number(p[1])
                    and not isinstance(p[0], bool) and not isinstance(p[1], bool)):
                raise InputError("地域の頂点が経度・緯度でない")
            x, y = float(p[0]), float(p[1])
            if not (-180 <= x <= 180 and -90 <= y <= 90):
                raise InputError("地域は経度・緯度（-180〜180・-90〜90）で指定")
            pts.append([x, y])
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts.pop()
        if len(pts) >= 3:
            out.append([*pts, pts[0]])
            n += len(pts)
    if len(out) > MOST_RINGS:
        raise InputError(f"地域の部分が多すぎる（{MOST_RINGS} まで）")
    if n > MOST_VERTICES:
        raise InputError(f"地域の頂点が多すぎる（{MOST_VERTICES} まで）")
    return out


def _apply(base: OrgArea, v: dict, has: set) -> OrgArea:
    """ページの項目（送られたものだけ）を地域に。レイヤーにない項目は変えない。"""
    changes: dict[str, Any] = {}

    def given(key: str) -> bool:
        return key in v and ROLES[key] in has

    if "name" in v:
        changes["name"] = typed(v.get("name"), "名前", MAX_TEXT)
    if given("id"):
        changes["id"] = typed(v.get("id"), "管理番号", MAX_TEXT)
    if given("kana"):
        changes["kana"] = typed(v.get("kana"), "よみがな", MAX_TEXT)
    if given("aliases"):
        changes["aliases"] = aliases_of(typed(v.get("aliases"), "別名", MAX_LONG))
    if given("use"):
        use = _text(v.get("use"), 10)
        if use not in AREA_USES:
            raise InputError("用途は関心地域・地名・両方のどれか")
        changes["use"] = use
    for key, attr in (("kind", "kind"), ("country", "country"), ("category", "category"), ("parent", "parent"),
                      ("ownerGroup", "owner_group")):
        if given(key):
            changes[attr] = _text(v.get(key))
    if given("nameEn"):
        changes["name_en"] = typed(v.get("nameEn"), "英語の名前", MAX_TEXT)
    if given("note"):
        changes["note"] = typed(v.get("note"), "メモ", MAX_LONG)
    if given("priority"):
        p = v.get("priority")
        if p in (None, ""):
            changes["priority"] = None
        else:
            n = priority_of(p)
            if n is None:
                raise InputError(f"重要度は {PRIORITY_MIN}〜{PRIORITY_MAX}（空なら {PRIORITY_DEFAULT}）")
            changes["priority"] = n
    if given("color"):
        color = _text(v.get("color"), 40)
        if color and not is_color(color):
            raise InputError("色は #rrggbb で指定（空ならカテゴリーの色）")
        changes["color"] = color
    if given("active"):
        changes["active"] = bool(v.get("active"))
    return replace(base, **changes)


def _check_choices(area: OrgArea, before: Optional[OrgArea], s: NamedAreaSettings, lst: AreaList) -> list[str]:
    """選ぶ項目が一覧の値か（今の値のままは通す: 「共有」タブの「（設定になし）」と同じ）。"""
    problems = []
    was = before or OrgArea()
    if s.kinds and area.kind and area.kind != was.kind and area.kind not in s.kind_names():
        problems.append(f"種類「{area.kind}」は設定の一覧になし（namedAreas.kinds）")
    if lst.categories is not None and area.category and area.category.casefold() != was.category.casefold() \
            and area.category.casefold() not in {c.id.casefold() for c in lst.categories}:
        problems.append(f"カテゴリー「{area.category}」はカテゴリーの表になし")
    if lst.countries and area.country and area.country != was.country and area.country not in {c for c, _n in lst.countries}:
        problems.append(f"国「{area.country}」は国のレイヤーになし")
    return problems


def _written(ask: Ask, s: NamedAreaSettings, area: OrgArea, lst: AreaList) -> OrgArea:
    """
    新しい地域。答えが届かず同じ保存をもう一度押したときは、先に通った行（最初に押したあとに自分が足した同じ名前の行）に
    重ねる（管理番号は表が付けるので、ほかの部品のように先に決めた ID では探せない）。
    """
    known = ask.made(lambda: {a.oid for a in lst.areas})
    if not ask.again:
        return area
    user = ask.user().casefold()
    new = [a for a in _loaded(ask, s, True).areas if a.oid not in known and a.name == area.name and a.updated_by.strip().casefold() in ("", user)]
    return replace(area, oid=new[0].oid, id=area.id or new[0].id) if new else area


def _to_change(ask: Ask, s: NamedAreaSettings, oid: int, seen: Any) -> OrgArea:
    """変える前の今の行。読んだとき（seen）のあとにほかの人が変えていれば断る。"""
    before = _row(ask, s, oid)
    if before is None:
        raise InputError("この地域は見つからない（別の PC で削除済みの可能性）")
    ask.made(lambda: True)
    # （答えが届かず同じ変更をもう一度押したとき、先に通った自分の変更は「ほかの人」ではない）
    mine = ask.again and before.updated_by.strip().casefold() == ask.user().casefold()
    if is_number(seen) and before.updated_at is not None and before.updated_at > float(seen) + 1000 and not mine:
        raise InputError(f"他の人（{before.updated_by or '不明'}）が先にこの地域を変更（最新を取得してから編集）")
    return before


def _follow(ask: Ask, s: NamedAreaSettings, area_id: str, stores: list[tuple[Any, list]]) -> tuple[list[str], list[str], list[str]]:
    """
    地域の形に合わせる: つながる撮像依頼（有効・停止で形に合わせるもの）がすぐこの形になる（「共有」タブと同じ）。
    （変えた依頼の ID, 結果の言葉, 書いた表）。
    """
    followed: list[str] = []
    said: list[str] = []
    written: list[str] = []
    for st, rs in stores:
        if not any(r.named_area_id.strip().upper() == area_id.strip().upper() for r in rs):
            continue
        try:
            result = follow_area(ask.client(), st, None, s, area_id, float(ask.now))
        except EsriError as error:
            said.append(f"{st.label}: 依頼の範囲の更新に失敗: {error}")
            continue
        if result.text():
            said.append(result.text())
        said += result.problems[:2]
        if result.saved or result.changes:
            followed += [r.id for r in result.saved]
            written += [st.url, st.area_changes, st.approvals]
    return followed, said, written


def save(ask: Ask, body: Any) -> dict[str, Any]:
    """
    body = {area: {oid?, name, …（送った項目だけ変える）}, rings?（形を変えるとき・新しいとき）, seen?（読んだときの更新日時）}。
    保存したもの、付番したか、依頼を地域の形に合わせた結果・観測記録の属性ルールの結果（said）。
    """
    body = _body(body)
    s = _settings(ask)
    ask.user()  # (an InputError when who writes is not known)
    if not _editable(s):
        raise InputError("地名のレイヤーがマップサービスのため変更不可（管理者に連絡: namedAreas に …/FeatureServer/<n>）")
    v = field_of(body, "area")
    v = v if isinstance(v, dict) else {}
    lst = _loaded(ask, s)
    has = _has(s, lst)
    shape = rings_of(body["rings"]) if body.get("rings") is not None else None
    oid = v.get("oid")
    before: Optional[OrgArea] = None
    if oid is None:
        area = _apply(OrgArea(use=USE_INTEREST, active=True), v, has)
        if not shape:
            raise InputError("形が必要（地図のパネルで描く）")
    else:
        before = _to_change(ask, s, _oid(v), body.get("seen"))
        area = _apply(before, v, has)
        if shape is not None and not shape:
            raise InputError("形が必要（地図のパネルで描く）")
    if shape:
        area = replace(area, rings=shape)
    problems = check_area(area, [], s) + _check_choices(area, before, s, lst)
    stores, request_problems = _requests(ask)
    if before is not None and before.id and area.id.strip().casefold() != before.id.strip().casefold():
        n = links_of(area_links(r for _st, rs in stores for r in rs), before.id).total
        if n:
            problems.append(f"撮像依頼 {n} 件と紐付いているため管理番号は変更不可")
    if problems:
        raise InputError("、".join(problems))
    shape_changed = before is None or shape is not None
    if before is None:
        area = _written(ask, s, area, lst)
    try:
        saved = save_area(ask.client(), s, area, None, shape_changed, before)
    except ValueError as error:
        raise InputError(str(error)) from None
    except EsriError as error:
        raise InputError(f"保存に失敗: {error}") from None
    _forget(ask, s)
    said = [f"「{saved.name}」を{'保存' if before is None else '更新'}" + (f"（管理番号 {saved.id}）" if saved.id and not area.id else "")]
    written = [s.areas]
    followed = []
    if before is not None and shape is not None and saved.id:
        followed, more, tables = _follow(ask, s, saved.id, stores)
        said += more
        written += tables
    said += request_problems[:1]
    said += _rules(ask, s, before, saved, shape_changed, lst)
    ask.env.changed("org_areas", [saved.key])
    if followed:
        ask.env.changed("request", followed)
    return {"ok": True, "area": area_value(saved, rings=True), "new": before is None, "said": [x for x in said if x],
            "wrote": wrote(*written)}


def _rules(ask: Ask, s: NamedAreaSettings, before: Optional[OrgArea], saved: OrgArea, shape_changed: bool, lst: AreaList) -> list[str]:
    """観測記録の属性ルール（形・有効・用途が変わった・新しい地域）: ASK_OVER 件までは動かす。多ければ動かさずに言う。"""
    change = area_rules.changed(before, saved, shape_changed)
    stores = area_rules.rule_stores(getattr(ask.config(), "observation_stores", None) or [])
    if change is None or not stores:
        return []
    client = ask.client()

    def read(oids: list[int]) -> dict[int, list]:
        from ..named_areas import read_shapes

        return read_shapes(client, s.areas, oids, None, lst.oid_field)

    found, result = area_rules.find_all(client, stores, [change], read)
    n = sum(len(f.records) for f in found)
    if not n:
        return [result.text()] if result.text() else []
    if n > area_rules.ASK_OVER:
        return [f"観測記録 {n:,} 件の属性ルールは未実行（件数が多いため MIKAGE の「共有」タブ その他 ▸ 観測記録の属性ルールを実行… で実行）"]
    for f in found:
        area_rules.rerun(client, f, None, lambda: False, lambda _d, _a: None, result)
    return [result.text()]


ROUTES = {
    ("POST", "/list"): listed,
    ("POST", "/get"): get,
    ("POST", "/images"): images,
    ("POST", "/save"): save,
}

__all__ = ["LABEL", "ROUTES", "area_value", "marks_of", "rings_of", "state"]
