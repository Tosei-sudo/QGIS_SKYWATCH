"""
新着画像's search as the page makes it (mikage-analysis src/feed/search.ts, 2026-12-19: the page asks
the catalogs itself): MIKAGE's `plan`, each catalog asked page after page (here with MIKAGE's client,
where the page asks ArcGIS directly or through `mikage/esri`), a group's versions as one, the newest
first, `marks`, and the cards' heads oldest first. For the plugin's tests of `plan`, `marks` and what
the cards do; the page's own code is tested by its unit and browser tests.
"""
from __future__ import annotations

import math
from typing import Any

from mikage.core.catalog.api import CatalogConfig, CatalogRecord, cell_text, list_columns, merge_records, record_of, sort_records, versions_text
from mikage.core.catalog.cross import image_key as id_key
from mikage.core.feed import _rings_of
from mikage.core.util import time_of


def image_key(record: CatalogRecord, catalog: CatalogConfig) -> str:
    """A card's key as the page makes it (search.ts `imageKey`): its image id as a group's versions match it, else its object id."""
    if record.id and catalog.fields.get("id"):
        return "id:" + id_key(record.id)
    return f"oid:{catalog.url.rstrip('/').lower()}#{record.object_id}"


def _ms(value: Any):
    t = time_of(value)
    return None if math.isnan(t) else t


def _read(client, plan: dict, wanted: int) -> list[tuple[dict, str]]:
    """One catalog's features (newest first, `wanted` at most) and the object id field."""
    out: list[dict] = []
    oid = plan["objectIdField"]
    order = f"{plan['order']} DESC, {oid} DESC" if plan["order"] else f"{oid} DESC"
    while len(out) < wanted:
        count = min(plan["pageSize"], wanted - len(out))
        params = dict(plan["params"])
        if plan["paging"]:
            params.update(orderByFields=order, resultOffset=str(len(out)), resultRecordCount=str(count))
        answer = client.ask(plan["url"] + "/query", params, None)
        oid = answer.get("objectIdFieldName") or oid
        page = [f for f in answer.get("features") or [] if isinstance(f, dict)]
        out += page
        if not plan["paging"] or not page or not (answer.get("exceededTransferLimit") or len(page) >= count):
            break
    return [(f, oid) for f in out]


def page_search(feed, conditions: Any) -> dict:
    """The page's search of `conditions` with `feed` (core/feed.Feed): its answer as the page's cards begin."""
    plan = feed.plan(conditions)
    client = feed.env.client()
    by_label = {}
    for c in feed.env.catalogs():
        by_label.setdefault(c.label, c)
    records = []
    for p in plan["catalogs"]:
        c = by_label[p["label"]]
        for f, oid in _read(client, p, plan["max"] + 1):
            r = record_of(f, c.fields, oid)
            r.catalog = c
            records.append(r)
    records = merge_records(records, [by_label[p["label"]] for p in plan["catalogs"]])
    records = sort_records(records, "acquired", True)
    notes = list(plan["notes"])
    if len(records) > plan["max"]:
        notes.append(f"新しい {plan['max']} 件だけ（条件で絞ると古い画像も）")
    records = records[:plan["max"]]
    keys = [image_key(r, r.catalog) for r in records]
    marks = feed.marks({"images": [
        {"key": k, "id": r.id, "catalogs": versions_text(r) or r.catalog.label, "sensor": r.sensor, "acquired": _ms(r.acquired),
         "versions": [{"catalog": v.catalog.label, "oid": v.object_id} for v in (r, *r.other_versions)], "stamp": "1"}
        for k, r in zip(keys, records)]})
    notes += marks["notes"]
    images = []
    for k, r in zip(keys, records):
        c = r.catalog
        image_id = (r.id or "").strip()
        rows = [["カタログ", versions_text(r) or c.label]] + [[col.label, cell_text(r, col.key)] for col in list_columns(c) if col.key != "id"]
        done, reviews, counts = marks["done"], marks["reviews"], marks["records"]
        images.append({
            "key": k, "id": r.id or f"（画像 ID なし: {r.object_id}）", "catalog": c.label, "acquired": _ms(r.acquired),
            "registered": _ms(r.registered), "sensor": r.sensor, "rows": [x for x in rows if x[1]], "footprint": _rings_of(r.geometry),
            "files": c.image_files, "thumb": c.thumbnail is not None, "details": c.image_files or bool(c.footprint_layers) or plan["personal"],
            "markable": done is not None and bool(image_id),
            "done": (done[image_id] or 0) if done is not None and image_id in done else None,
            "review": reviews.get(image_id) if reviews is not None else None,
            "records": None if counts is None else counts.get(image_id, 0),
        })
    images.reverse()
    return {"images": images, "notes": notes, "area": plan["area"], "conditions": plan["conditions"], "catalog": plan["catalog"]}
