"""参考情報の JSON 取り込み（core/reference_import.py）: a file, the infos and links there, the texts settled by hand, and what is saved."""
from __future__ import annotations

import copy
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from mikage.core import classification
from mikage.core import reference_import as ri
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, EsriError
from mikage.core.named_areas import OrgArea
from mikage.core.reference_info import DEFAULT_INFO_FIELDS, DEFAULT_LINK_FIELDS

from .areas import D, S, THERE, Server, layer_of, ring, there
from .classes import DAY, T0, classification_of
from .common import Draw, answer_of, tally

JST = timezone(timedelta(hours=9))
INFOS = "https://x/arcgis/rest/services/Events/FeatureServer/2"
LINKS = "https://x/arcgis/rest/services/Events/FeatureServer/3"
LENGTHS = {"INFO_ID": 64, "TITLE": 255, "SOURCE": 255, "SOURCE_REF": 1000, "RELIABILITY": 64, "SUMMARY": 4000, "KIND": 1000, "NAMED_AREA_ID": 255, "NOTE": 2000}
#: A layer made shorter than the plugin's own table.
SHORT = {"INFO_ID": 8, "TITLE": 8, "SOURCE": 5, "SUMMARY": 6, "NAMED_AREA_ID": 6, "NOTE": 30}
TITLES = ("射撃訓練", "航行警報 12", "入港", "射撃訓練", "工事")
TIMES = ("2026-12-01T09:00:00+09:00", "2026-12-01T09:00", "2026-12-01 09:00:30", "2026-12-02")
SOURCES = ("海上保安庁", "新聞", "", None)
LINK = ({"type": "event", "id": "EV-1", "label": "演習"}, {"type": "event", "id": "EV-1"}, {"type": "thing", "id": "OBJ-T1"}, {"type": "building", "id": " B1 "})
#: What a row's keys may hold: the sound values, and those the schema (or the plan) refuses.
VALUES: dict[str, tuple[tuple, tuple]] = {
    "id": (("NAV-1", "NAV-2", "NAV-3", "NAV-4", "NAV-2026-0123"), ("", " NAV-1", 5, "長" * 65)),
    "title": (TITLES, ("", " ", None, 5, "長" * 256)), "time": (TIMES, ("2026-02-30", "12/1", None, 5)),
    "published": ((*TIMES, None), ("2026-02-30", "きのう", 5)), "source": (SOURCES, (5,)),
    "sourceRef": (("第12号", "https://x/1", None), (5,)), "reliability": (("確定", "推定", " 確定 ", "たぶん", "ａ1", None), (5,)),
    "summary": (("あらまし", "長い要旨の文", None), ("長" * 4001,)), "kind": (("船舶 > 支援船", "船舶>支援船", "船舶", "ﾌﾈ", None), (5,)),
    "area": (("東京湾", "NA-000001", "na-000101", "江戸湾", "大島", "呉港", "呉", "長浦港", "横須賀新港", "横須賀", "NA-000006", "NA-999999", "なし、ある", "とうきょう", "tokyo  bay", None), (5,)),
    "note": (("覚え", "覚え\n地名（未紐付け）: 大島", "長" * 1998, "", None), (5, "長" * 2001)),
    "securityLevel": (("機密性2", "3", "秘密", None), (5,)), "securityCategory": ((["営業"], ["S", " T "], [], None), ("営業", [5])),
    "links": (([], [LINK[0]], [LINK[1], LINK[2]], [LINK[0], LINK[1], LINK[3]]), ([{"type": "x", "id": "1"}], [{"id": "1"}], [{"type": "event", "id": ""}], 5, [5], [{"type": "event", "id": "1", "x": 1}])),
}
POINTS = ((139.75, 35.3), (139.65, 35.25), (139.65, 35.26), (None, None))
WRONG_POINTS = ({"lon": 139.0}, {"lat": 35.0}, {"lon": None, "lat": 35.0}, {"lon": 200, "lat": 35}, {"lon": "139", "lat": 35}, {"lon": True, "lat": False})
OFTEN = {"title": 1.0, "time": 1.0, "id": 0.5, "area": 0.6}
#: What makes the file refused as a whole: other values of its keys, or no object at all (None).
REFUSED = ({"infos": []}, {"infos": {}}, {"version": 2}, {"format": "x"}, {"extra": 1}, {"defaults": {"title": "題"}}, {"defaults": {"source": 5}}, {"defaults": []}, None)


def _row(d: Draw, wild: float, share: float) -> Any:
    if d.chance(wild / 4):
        return d.one(("参考情報", 5, [], None, {}))
    out = {}
    for key, (sound, wrong) in VALUES.items():
        if d.chance(wild):
            out[key] = d.one(wrong)
        elif d.chance(OFTEN.get(key, share) - (wild / 2 if key in ("title", "time") else 0)):
            out[key] = d.one(sound)
    if d.chance(wild):
        out.update(d.one(WRONG_POINTS))
    elif d.chance(0.35):
        out["lon"], out["lat"] = d.one(POINTS)
    if d.chance(wild):
        out["知らない"] = 1
    return out


def _file(d: Draw) -> Any:
    wild, share = d.one((0.0, 0.0, 0.01, 0.05)), d.one((0.1, 0.3, 0.6))
    rows = [_row(d, wild, share) for _ in range(d.number(1, 12))]
    out: dict[str, Any] = {"infos": [r for row in rows for r in ([row, copy.deepcopy(row)] if d.chance(0.1) else [row])]}
    if d.chance(0.35):
        out["defaults"] = {k: d.one(VALUES[k][0]) for k in d.some(ri.DEFAULT_KEYS, 0.3)}
    if d.chance(0.08):
        change = d.one(REFUSED)
        if change is None:
            return d.one(([], "x"))
        out.update(change)
    return out


def _server(d: Draw, rows: Any) -> tuple[EsriClient, Any, Server, Any, Any]:
    """The info layer and the link table with some rows, and their settings (links set, or not); some of the file's `rows` made what is there."""
    server, f = Server(), DEFAULT_INFO_FIELDS
    server.refuses, server.silent = d.maybe(0.2, (2, 3), 0), d.chance(0.04)
    short = d.chance(0.12)
    columns = {v: D if k in ("time", "published") else S for k, v in f.items()}
    if d.chance(0.05):
        # A layer with the needed attributes only.
        columns = {k: v for k, v in columns.items() if k in ("INFO_ID", "TITLE", "INFO_TIME", "NOTE")}
    infos = layer_of(server, INFOS, columns, {**LENGTHS, **(SHORT if short else {})}, d.one(("esriGeometryPoint",) * 5 + ("",)))
    links = layer_of(server, LINKS, {v: S for v in DEFAULT_LINK_FIELDS.values()}, {}, "")
    for i in d.some(("NAV-1", "NAV-2", "NAV-3", "REF-1", "REF-2"), 0.6):
        at = d.one(POINTS)
        values = {"id": i, "title": d.one(TITLES), "time": d.one((T0 + DAY // 24 * 9, T0 + DAY // 24 * 9 + 30_500, T0 + DAY)), "published": d.maybe(0.3, (T0,), None),
                  "source": d.one(SOURCES), "sourceRef": d.maybe(0.3, ("第12号",), None), "reliability": d.maybe(0.4, ("確定", "推定"), None),
                  "summary": d.maybe(0.3, ("あらまし",), None), "kind": d.maybe(0.4, ("船舶 > 支援船", "前の分類"), None),
                  "areaId": d.maybe(0.5, ("NA-000001", "na-000101", "NA-000009"), None), "note": d.maybe(0.4, ("覚え", "地名（未紐付け）: 大島", "長" * 1998), None),
                  "securityLevel": d.maybe(0.3, ("2", "機密性3"), None), "securityCategory": d.maybe(0.2, ("S", "営業,技術"), None)}
        infos.add({f[k]: v for k, v in values.items() if f[k] in columns}, {"x": at[0], "y": at[1]} if at[0] else None)
        if isinstance(rows, list) and d.chance(0.3):
            # Read out of the layer and sent again: the same, but for a link or two.
            again = {"id": i, "title": values["title"], "time": datetime.fromtimestamp(values["time"] / 1000, JST).isoformat()}
            again.update({k: values[k] for k in ("source", "sourceRef", "reliability", "summary") if d.chance(0.3)})
            for key in ("links", "area"):
                if d.chance(0.35):
                    again[key] = d.one(VALUES[key][0])
            rows.append(again)
        for link in d.some(LINK[1:], 0.3):
            g = DEFAULT_LINK_FIELDS
            links.add({g["info"]: i, g["type"]: link["type"], g["item"]: link["id"].strip(), g["label"]: ""})
    config, problems = parse_config({"referenceInfo": {"layer": INFOS, **({"links": LINKS} if d.chance(0.8) else {})}})
    assert problems == []
    return EsriClient(server), config.reference_info, server, infos, links


def _choices(d: Draw, areas: list[OrgArea]) -> dict[str, Any]:
    """地名の対応: some of the texts settled by hand, each way."""
    out: dict[str, Any] = {}
    for text in VALUES["area"][0]:
        if text is None or not d.chance(0.3):
            continue
        new = OrgArea(name=d.one((text, "横須賀新港湾")), use="関心地域", aliases=d.maybe(0.3, (("新港",),), ()), rings=d.maybe(0.7, ([ring(139.66, 35.28, 0.01)],), None))
        if text in ("横須賀新港", "NA-999999", "とうきょう") and d.chance(0.5):
            # Found nowhere: a new area, or the text another name of one there.
            out[ri.area_key(text)] = d.one((ri.AreaChoice(ri.MAKE, new), ri.AreaChoice(ri.LINK, d.one(THERE))))
            continue
        out[ri.area_key(text)] = d.one((
            ri.AreaChoice(ri.NONE), ri.AreaChoice(ri.LINK, d.one(areas or list(THERE))), ri.AreaChoice(ri.LINK, d.one(THERE)),
            ri.AreaChoice(ri.LINK, d.one((OrgArea(id="na-000101"), OrgArea(name="江戸湾"), OrgArea(name="大島"), OrgArea(name="なし")))),
            ri.AreaChoice(ri.MAKE, new), ri.AreaChoice(ri.LINK), "なし"))
    return out


def case(seed: int) -> dict[str, Any]:
    d = Draw("reference", seed)
    value = _file(d)
    client, settings, server, infos, links = _server(d, value.get("infos") if isinstance(value, dict) else None)
    text = json.dumps(value, ensure_ascii=False)
    if d.chance(0.01):
        text = text[1:]
    areas = there(d) if d.chance(0.88) else None
    asked: list[list] = []
    made: list[OrgArea] = []
    aliases: list[tuple] = []
    makes, adds = d.one(("new", "new", "there", "no id", "refused", "none")), d.one(("yes", "yes", "no", "refused", "none"))

    def shapes(wanted: Any) -> dict:
        asked.append([a.oid for a in wanted])
        return {a.oid: a.rings or [ring(133.0, 34.0)] for a in THERE if a.oid in asked[-1] and a.oid != 5}

    def make_area(draft: OrgArea) -> tuple[OrgArea, bool]:
        if makes == "refused":
            raise EsriError("書き込み不可")
        made.append(draft)
        return replace(draft, oid=30 + len(made), id="" if makes == "no id" else f"NA-00003{len(made)}"), makes == "there"

    def add_alias(area: OrgArea, word: str) -> bool:
        if adds == "refused":
            raise ValueError("別名の列なし")
        aliases.append((area.name, word))
        return adds == "yes"

    known: Optional[ri.Known] = ri.Known(
        areas=areas, shapes=shapes if d.chance(0.8) else None, reliabilities=d.one((("確定", "推定", "不明", "A1"), ())), kinds=d.one((("船舶", "船舶 > 支援船"), ())),
        choices=_choices(d, areas or []) if d.chance(0.6) else {}, add_aliases=d.chance(0.8), can_alias=d.chance(0.8), id_prefix="NA-",
        make_area=None if makes == "none" else make_area, add_alias=None if adds == "none" else add_alias)
    given = (value, areas, known.choices)
    if d.chance(0.03):
        known = None
    marking = classification_of(d)

    def work() -> dict[str, Any]:
        data = ri.parse_text(text, "file.json")
        plan = ri.plan_import(client, settings, data, known, now=T0)
        found = {"file": data, "usable": data.usable, "rows": ri.plan_lines(plan), "plan": plan, "texts": [(p.label, p.text) for p in plan.rows],
                 "areas": ri.area_lines_of(plan), "said": [a.text_of_state for a in plan.areas], "unsettled": [a.key for a in plan.unsettled],
                 "summary": plan.summary()}
        found = copy.deepcopy(found)
        result = ri.apply_import(client, settings, data, known, now=T0)
        return {**found, "result": result, "done": result.summary(), "after": [a.text_of_state for a in result.plan.areas], "infos": infos.rows,
                "links": links.rows, "asked": asked, "made": made, "aliases": aliases, "sent": [url.rsplit("/", 1)[-1] for url, _form in server.asked]}

    classification.use(marking)
    try:
        return answer_of(work, given)
    finally:
        classification.use(None)


def summary(answer: dict[str, Any]) -> str:
    """What the case comes to, in a few words (beside its mark)."""
    return tally(r["action"] for r in answer["rows"]) if answer["usable"] else "refused"
