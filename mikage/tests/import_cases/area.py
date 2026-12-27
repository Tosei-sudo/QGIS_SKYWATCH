"""共有の関心地域の取り込み（core/area_import.py）: features of a file, the areas there, what is saved and taken back."""
from __future__ import annotations

import copy
import itertools
from typing import Any, Optional

from mikage.core import area_import as ai
from mikage.core.esri import EsriError
from mikage.core.named_areas import AreaCategory, OrgArea

from .areas import area_server, ring, there
from .common import Draw, answer_of, tally

#: The columns by item: their names, and what a cell may hold.
COLUMNS: dict[str, tuple[tuple[str, ...], tuple]] = {
    "name": (("名前", "NAME", "名称"), ("東京湾", "横須賀港", "ﾖｺｽｶ港", "猿島", "猿島", "呉港", "大島", "浦賀水道", "とても長い名前の地域で二十文字を超えるもの", "", None, 12.0)),
    "kana": (("よみがな", "NAME_KANA"), ("さるしま", "よこすかこう", "", None)),
    "alias": (("別名",), ("横須賀", "江戸湾、Tokyo Bay", "A, a, B", "", None)),
    "id": (("管理番号", "NAMED_AREA_ID"), ("NA-000001", "na-000101", "NA-000004", "NA-000008", "NA-000900", "NA-000900", "X 1", "", None, "")),
    "use": (("用途",), ("地名", "関心地域", "AOI", "両方", "その他", "", None)), "kind": (("種類",), ("港", "海域", "島", "", None)),
    "category": (("カテゴリー", "分類"), ("PORT", "軍港", "空港", "naval", "なし", "", None)),
    "country": (("国", "COUNTRY_CODE"), ("JP", "日本", "アメリカ合衆国", "ｊｐ", "火星", "", None)),
    "parent": (("上位の地域",), ("東京湾", "NA-000001", "猿島", "呉港", "大島", "NA-000900", "長浦港", "どこか", "横須賀港", "", None)),
    "ownerGroup": (("担当チーム",), ("第1班", "第１班", "第9班", "", None)), "priority": (("重要度",), ("300", 300.0, "１０", "0", "1001", "2.5", "高", "", None)),
    "color": (("色",), ("#FF0000", "00ff00", "赤", "#ff00", "", None)), "active": (("有効",), ("1", 0.0, "停止", "はい", "多分", True, False, "", None)),
    "nameEn": (("英語名",), ("Yokosuka", "", None)), "note": (("メモ", "description"), ("覚え", "長いメモ" * 8, "", None)),
}
#: The values given to new areas.
DEFAULTS = {"use": ("関心地域", "地名", "両方"), "kind": ("港", "施設"), "category": ("PORT",), "country": ("JP", ai.FROM_SHAPE, ai.FROM_SHAPE), "ownerGroup": ("第2班",)}
OFTEN = {"name": 0.97, "id": 0.6}


def _shape(d: Draw) -> dict[str, Any]:
    """A feature's geometry: an area's own shape, another, points, a line, nothing."""
    word = d.one(("same", "same", "other", "other", "other", "two", "point", "points", "line", "none"))
    if word == "same":
        return {"rings": [d.one((ring(139.6, 35.2), ring(139.7, 35.2, 0.4), ring(139.60000001, 35.2)))]}
    if word == "other":
        return {"rings": [ring(d.one((139.8, 139.9)), d.one((35.28, 35.4)), 0.02)]}
    if word == "two":
        return {"rings": [ring(139.6, 35.2), ring(139.8, 35.4)]}
    if word == "line":
        return {"line": True}
    return {"points": {"point": [(139.75, 35.25)], "points": [(139.75, 35.25), (139.8, 35.3)], "none": []}[word]}


def _again(a: OrgArea) -> tuple[dict[str, Any], dict[str, Any]]:
    """An area there as a file written out of the layer has it: its items and its shape."""
    values = {"name": a.name, "kana": a.kana, "alias": ", ".join(a.aliases), "id": a.id, "use": a.use, "kind": a.kind, "category": a.category, "country": a.country,
              "parent": a.parent, "ownerGroup": a.owner_group, "priority": a.priority, "color": a.color, "active": a.active, "nameEn": a.name_en, "note": a.note}
    return values, {"rings": a.rings or []}


def _rows(d: Draw, chosen: dict[str, str], areas: list[OrgArea]) -> list[ai.SourceRow]:
    wild = d.one((0.3, 0.7, 1.0))
    out: list[ai.SourceRow] = []
    for number in range(1, 1 + d.number(1, 14)):
        values = {c: d.one(COLUMNS[r][1]) if d.chance(wild) else d.one(COLUMNS[r][1][:2]) for r, c in chosen.items()}
        if out and d.chance(0.25):
            # Another part of the area above.
            values = {**out[-1].values, **{c: v for c, v in values.items() if d.chance(0.1)}}
        shape = _shape(d)
        if areas and d.chance(0.2):
            # Sent again as it is there, but for an item now and then.
            there_now, shape = _again(d.one(areas))
            values = {c: values[c] if d.chance(0.03) else there_now[r] for r, c in chosen.items()}
        out.append(ai.SourceRow(number, values, **shape))
    return out


def case(seed: int) -> dict[str, Any]:
    d = Draw("area", seed)
    areas, kinds = there(d, 0.8), d.chance(0.75)
    client, settings, layer = area_server(areas, kinds, d.maybe(0.2, (2, 3), 0))
    share = d.one((0.15, 0.4, 0.7))
    chosen = {r: d.one(names) for r, (names, _cells) in COLUMNS.items() if d.chance(OFTEN.get(r, share))}
    rows = _rows(d, chosen, areas)
    names = d.mixed([*chosen.values(), *d.maybe(0.4, (["fid"], ["KIND_EN", "id"]), [])])
    roles: Optional[set[str]] = {r for r, _l in ai.ITEMS if d.chance(0.8)} | {"name"} if d.chance(0.2) else None
    guessed = ai.guess_uses(names, d.maybe(0.6, (settings.areas.fields,), None), roles)
    request = ai.ImportRequest(guessed if d.chance(0.4) else chosen, {r: d.one(v) for r, v in DEFAULTS.items() if d.chance(0.45)},
                               d.chance(0.75), d.maybe(0.4, (500.0, 1000.0), 0.0), d.chance(0.2))
    known = ai.Known(areas, [AreaCategory("PORT", "港湾"), AreaCategory("NAVAL", "軍港"), AreaCategory("AIR", "空港", active=False)],
                     d.one(((("JP", "日本"), ("US", "アメリカ合衆国")), ())), ("港", "海域", "施設") if kinds else (),
                     d.one((("第1班", "第2班"), None)), roles, d.one(({"name": 20, "note": 30, "alias": 12, "priority": 1}, {})))
    ticks = {f"r{r.number}": d.chance(0.6) for r in rows if d.chance(0.3)}
    looked, stops, gone = d.chance(0.8), d.maybe(0.1, (0, 1, 2), 99), d.chance(0.15)
    # An area someone else deleted, or gave the 管理番号 of a new one, since the areas were read.
    if d.chance(0.15) and layer.rows:
        layer.rows.pop(d.number(0, len(layer.rows) - 1))
    if d.chance(0.08) and layer.rows:
        layer.rows[-1]["attributes"]["NAMED_AREA_ID"] = "NA-000900"

    def work() -> dict[str, Any]:
        plan = ai.plan_import(rows, request, known)
        chosen_lines = plan.chosen(ticks)
        found = copy.deepcopy({"guessed": guessed, "plan": plan, "texts": [line.text() for line in plan.lines], "summary": plan.summary(),
                               "chosen": [line.key for line in chosen_lines]})
        asked = itertools.count()
        try:
            result = ai.apply_import(client, settings, chosen_lines, country_at=(lambda x, y: "JP" if x > 139.7 else "") if looked else None,
                                     cancelled=lambda: next(asked) >= stops, source="areas.csv")
        except EsriError as error:
            return {**found, "raised": str(error), "rows": copy.deepcopy(layer.rows)}
        saved = copy.deepcopy({"result": result, "text": result.text(), "rows": layer.rows, "lines": chosen_lines})
        if gone and layer.rows:
            # Someone deletes one before 取り消し.
            layer.rows.pop()
        return {**found, **saved, "undone": ai.undo_import(client, settings, result), "back": layer.rows}

    return answer_of(work, (rows, request, known, ticks))


def summary(answer: dict[str, Any]) -> str:
    """What the case comes to, in a few words (beside its mark)."""
    words = {ai.NEW: "new", ai.UPDATE: "update", ai.SAME: "same", ai.ERROR: "error"}
    return tally(words.get(line["action"], line["action"]) for line in answer["plan"]["lines"])
