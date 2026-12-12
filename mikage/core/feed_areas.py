"""
新着画像（ブラウザ）の範囲 (core/feed.py; tsudo 2026-12-12 「全てほしいな」): the areas the
screen 「新着画像」 can search over besides the page's map and an area drawn there,
as the image catalog dock offers them:

* 保存した範囲 — the areas saved under a name (core/catalog/saved_areas.py; this
  PC's, the dock's and the page's alike). An area drawn on the page can be
  saved there too.
* 共有の関心地域 — one of the shared areas of interest (用途 関心地域・両方).
* 個人の関心地域・地点 — one of the person's own (core/interests.py): an area, or a
  point (the images over it).
* 管理番号リスト — every area of a list at once (core/area_lists.py); the 管理番号
  that cannot be searched over are named in the notes.
* レイヤー — a vector layer of QGIS (its chosen features only, when asked):
  polygons, lines or points as they are (QGIS only).

The page names the one chosen (kind and id, and the name to show when it is
gone); MIKAGE reads its shape at each search, so an area changed or a
selection made in QGIS is followed at the next update. What is offered
(`choices`) and the shapes are the env's (qgis_io/feed_web.py in QGIS,
core/feed.PlainEnv without); this module has what both share.

Pure Python (no QGIS).
"""
from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

from .area_lists import problems_text, resolve
from .catalog.api import areas_of
from .named_areas import areas_by_id
from .shapes import as_rings, polygons_of

#: The kinds of area chosen by an id (the page's map, an area drawn and none have none).
CHOSEN = ("saved", "region", "interest", "list", "layer")
#: The kinds' names on the page and in messages (個人の関心地域・地点 and 共有の関心地域 use the settings file's labels when it has them).
NAMES = {"saved": "保存した範囲", "region": "共有の関心地域", "interest": "個人の関心地域・地点", "list": "管理番号リスト",
         "layer": "レイヤー"}
#: The most points of a shape drawn on the page's map (a larger one is drawn as its box; the search is over the shape still).
MAX_SHOWN_POINTS = 20_000
#: Layer geometry kinds the page is told (the layer box shows them).
LAYER_KINDS = ("polygon", "line", "point")


def area_choice(kind: str, value: dict[str, Any]) -> Optional[dict[str, Any]]:
    """
    A chosen area of the page as MIKAGE keeps it: {kind, id, name} (the name
    shown when it is gone); a layer also `selectedOnly`. None when it names none.
    """
    if kind not in CHOSEN:
        return None
    item_id = value.get("id")
    item_id = item_id.strip()[:300] if isinstance(item_id, str) else ""
    if not item_id:
        return None
    name = value.get("name")
    out: dict[str, Any] = {"kind": kind, "id": item_id, "name": name.strip()[:300] if isinstance(name, str) else ""}
    if kind == "layer":
        out["selectedOnly"] = value.get("selectedOnly") is True
    return out


def gone(area: dict[str, Any], label: str = "") -> str:
    """Why a chosen area cannot be searched over: it is not there any more (choose again)."""
    what = label or NAMES.get(area.get("kind", ""), "範囲")
    return f"{what}「{area.get('name') or area.get('id')}」がない（範囲を選び直す）"


def polygon(rings: Sequence) -> Optional[dict[str, Any]]:
    """Rings (an area of one or several parts, holes too; WGS 84) as the Esri polygon searched over, None without a ring."""
    found = areas_of([], polygons_of(as_rings(list(rings or []))))
    return {"rings": found[0]["rings"]} if found else None


def points_shape(points: Sequence[Sequence[float]]) -> Optional[dict[str, Any]]:
    pts = [[float(p[0]), float(p[1])] for p in points]
    return {"points": pts} if pts else None


def _count(shape: dict[str, Any]) -> int:
    if shape.get("points"):
        return len(shape["points"])
    return sum(len(part) for key in ("rings", "paths") for part in shape.get(key) or [])


def _all_points(shape: dict[str, Any]) -> list:
    if shape.get("points"):
        return list(shape["points"])
    return [p for key in ("rings", "paths") for part in shape.get(key) or [] for p in part]


def shown(shape: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The shape to draw on the page's map: as it is ({rings}, {paths} or {points}), or its box when it is too large."""
    if not shape:
        return None
    if _count(shape) <= MAX_SHOWN_POINTS:
        return {k: shape[k] for k in ("rings", "paths", "points") if shape.get(k)}
    pts = _all_points(shape)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    w, s, e, n = min(xs), min(ys), max(xs), max(ys)
    return {"rings": [[[w, s], [e, s], [e, n], [w, n], [w, s]]], "box": True}


# ---- what is offered ----------------------------------------------------------------------------------


def saved_choices(areas: Sequence[Any]) -> list[dict[str, Any]]:
    """The saved areas (core/catalog/saved_areas.SavedArea, newest first) as the page lists them."""
    return [{"id": a.id, "name": a.name, "parts": len(a.rings), "saved": a.saved} for a in areas]


def interest_choices(items: Sequence[Any]) -> list[dict[str, Any]]:
    """The person's points and areas (core/interests.Interest) with a shape, by name."""
    from .interests import POINT

    return [{"id": i.id, "name": i.name, "point": i.kind == POINT, "color": i.color} for i in items if i.has_shape]


def list_choices(lists: Sequence[Any]) -> list[dict[str, Any]]:
    """The 管理番号リスト the person sees (core/area_lists.AreaIdList), by name."""
    return [{"id": x.id, "name": x.name, "count": len(x.ids), "share": x.share_text()} for x in lists]


def choices(**kinds: Any) -> dict[str, Any]:
    """
    What the page's 範囲 box offers: each kind's items (None: the kind is not
    set up here, so not offered; [] none yet), `pending` (kinds still being
    read: ask again in a moment), `failures` (kind → why it could not be read)
    and `labels` (kind → its name on the page).
    """
    out: dict[str, Any] = {k: kinds.get(k) for k in CHOSEN}
    out["pending"] = list(kinds.get("pending") or [])
    out["failures"] = dict(kinds.get("failures") or {})
    out["labels"] = {**NAMES, **{k: v for k, v in (kinds.get("labels") or {}).items() if v}}
    return out


# ---- shapes -------------------------------------------------------------------------------------------


def interest_shape(item: Any) -> Optional[dict[str, Any]]:
    """A person's point ({points}) or area ({rings}) to search over; None without a shape."""
    from .interests import POINT

    if not item.has_shape:
        return None
    if item.kind == POINT:
        return points_shape([[item.x, item.y]])
    return polygon(item.rings or [])


def list_shape(client: Any, named: Any, lst: Any, union: Callable[[list], Optional[dict[str, Any]]],
               cancelled: Optional[Callable[[], bool]] = None) -> tuple[Optional[dict[str, Any]], str, str]:
    """
    A 管理番号リスト's areas as one polygon (`union`: each area's rings in a
    list → the polygon of all of them), a note naming the 管理番号 not searched
    over, and why there is nothing to search over ("" when there is).
    """
    ids = list(lst.ids)
    if not ids:
        return None, "", f"管理番号リスト「{lst.name}」に管理番号なし（QGIS の「管理番号リスト」で追加）"
    listed = resolve(ids, areas_by_id(client, named, ids, None, cancelled))
    usable = [a for a in listed if a.usable]
    problems = problems_text(listed)
    if not usable:
        return None, "", f"管理番号リスト「{lst.name}」に検索できる地域なし（{problems}）"
    shape = union([a.area.rings for a in usable])
    if shape is None:
        return None, "", f"管理番号リスト「{lst.name}」に検索できる地域なし（形なし）"
    return shape, (f"管理番号リスト「{lst.name}」で範囲に入れていない管理番号（{problems}）" if problems else ""), ""


def side_by_side(shapes: list) -> Optional[dict[str, Any]]:
    """
    Several areas as one polygon of their polygons side by side (what MIKAGE
    without QGIS does: an area inside another is no hole of it, but overlapping
    ones are not merged; QGIS merges them, qgis_io/area_lists_io.union_rings).
    """
    found = areas_of([], [p for rings in shapes for p in polygons_of(as_rings(rings))])
    return {"rings": found[0]["rings"]} if found else None


__all__ = ["CHOSEN", "LAYER_KINDS", "MAX_SHOWN_POINTS", "NAMES", "area_choice", "choices", "gone", "interest_choices",
           "interest_shape", "list_choices", "list_shape", "points_shape", "polygon", "saved_choices",
           "shown", "side_by_side"]
