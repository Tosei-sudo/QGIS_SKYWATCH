"""
AI教師データの書き出し (tsudo 2026-12-26: 「WebからAI教師データ用ピクセル座標からGeoJSONエクスポートできないかしら」「画像毎のGeoJSONを
ZIPで保存できるといいな。観測記録ごとに選ぶのは大変だから、画像ごとの選択でいいんじゃないかな」): the records of the images
chosen on a dashboard's panel, each image's as the GeoJSON 「観測記録をピクセル座標で書き出す」 of QGIS writes (core/record_boxes.py:
the same features, in the same text), without opening the images in QGIS. The page puts them in a ZIP and saves it.

An image's file has every record of the image (those the tool leaves out aside: 消失・不可・数量 2 以上), whatever the panel
narrows to: a thing left out would be taught as background.

* POST `boxes` {images: [the records' image ids, at most MOST], kinds: [種別, with those below; none = every one], measuredOnly:
  whether the records without a measured length are left out (else drawn at the classification's 全長・全幅)} →
  {images: [{id, name, why, text, count, skipped: {reason: n}, moved, unplaced, unlooked, level, note}]}: `why` an image
  cannot be written ('' it is: `text` its GeoJSON), `level` the highest 機密区分 of the records and the image, `note` a file of
  it that could not be read. The images are found and placed as 対象物の流れ does (obs_flow.on_map), the records asked of
  観測記録's store.

Read only. Under a 表示の上限 the images and records over it are left out.
"""
from __future__ import annotations

from typing import Any, Sequence

from ..classification import highest_value
from ..dash_inputs.common import InputError
from .common import Ask, ViewError, field_of, texts
from .obs_flow import image_level, on_map
from .raster import Grid, gdal_module

LABEL = "AI教師データの書き出し"
#: The images and records over the 表示の上限 are left out (on_map, _records).
CAPPED = True
#: What the roles (担当) are asked for: as the tool's menu item.
FEATURE = "観測記録をピクセル座標で書き出す…"
#: The most images of one request (the page asks for a few at a time, its progress shown).
MOST = 20


def state(ask: Ask) -> dict[str, Any]:
    ask.need(FEATURE, LABEL)
    gdal_module()
    return {"store": _inputs(ask).book().store.label, "most": MOST}


def _inputs(ask: Ask) -> Any:
    """The request as the 入力の窓口 takes it (its book, the 結合画像 an image is of)."""
    inputs = ask.env.inputs()
    if inputs is None:
        raise ViewError("観測記録なし（MIKAGE の入力の窓口なし）")
    return inputs.ask(ask.query)


def _files(ask: Ask, asked: Any, image_id: str, name: str) -> tuple[list, str]:
    """The image's files as the map shows them (places.OnMap), each scene's of a 結合画像 (named 「scene/file」, as its records keep it)."""
    from ..dash_inputs.obs_image import files_of, target_of

    try:
        target = target_of(asked, {"id": image_id})
    except InputError:
        target = None
    if target is not None and len(target.files) > 1 and target.image.id == image_id:
        return files_of(asked, target)
    return on_map(ask, image_id, name)


def _written(ask: Ask, asked: Any, book: Any, image_id: str, records: Sequence[Any], taxonomy: list, kinds: Sequence[str], measured: bool) -> dict:
    from ..ai.api import collection, geojson_text
    from ..obs.api import carried_places
    from ..record_boxes import ImageFile, records_as_features, wanted_kinds

    name = next((o.image_name for o in records if o.image_name), "") or image_id
    found, note = _files(ask, asked, image_id, name)
    if not found:
        raise ViewError(note or f"{image_id} のファイルが見つからない")
    files = []
    for x in found:
        own = x.own or x.facts
        files.append(ImageFile(image_id, name, Grid(x.file, x.facts), Grid(x.file, own) if own.placed else None, x.own is not None))
    carried: set = set()
    if any(f.moved for f in files):
        # (Which of them another image's place was copied to: their things' other records say.)
        carried = carried_places(book.fetch_things(o.object_id for o in records))
    made = records_as_features(records, files, taxonomy, wanted_kinds(kinds, taxonomy), measured_only=measured, carried=carried)
    text = geojson_text(collection(made.features, [f.info() for f in files], name))
    return {"id": image_id, "name": name, "why": "", "text": text, "count": len(made.features), "skipped": made.skipped,
            "moved": any(f.moved for f in files), "unplaced": made.unplaced, "unlooked": made.unlooked,
            "level": highest_value([*(o.level for o in records), image_level(ask, image_id, name)]), "note": note}


def boxes(ask: Ask, body: Any) -> dict[str, Any]:
    """Each image's records as its GeoJSON text (see the module's text)."""
    from ..obs.api import RecordQuery

    ask.need(FEATURE, LABEL)
    images = texts(field_of(body, "images"), MOST, 500)
    if not images:
        raise ViewError("画像なし（書き出す画像を選ぶ）")
    kinds, measured = texts(field_of(body, "kinds")), field_of(body, "measuredOnly") is True
    try:
        asked = _inputs(ask)
        book = asked.book()
    except InputError as error:
        raise ViewError(str(error)) from None
    try:
        records = [o for o in book.fetch(RecordQuery(image_ids=tuple(images), living=True)) if ask.shows("TBL_OBSERVATION", o.level)]
    except Exception as error:  # noqa: BLE001 (the store's own reason, said on the page)
        raise ViewError(f"観測記録の取得に失敗: {error}") from None
    taxonomy = list(book.taxonomy())
    out = []
    for image_id in images:
        mine = [o for o in records if o.image_id == image_id]
        try:
            out.append(_written(ask, asked, book, image_id, mine, taxonomy, kinds, measured))
        except Exception as error:  # noqa: BLE001 (that image is not written, why told; the others are)
            out.append({"id": image_id, "name": next((o.image_name for o in mine if o.image_name), image_id), "why": str(error) or type(error).__name__})
    return {"images": out}


ROUTES = {
    ("POST", "/boxes"): boxes,
}

__all__ = ["CAPPED", "FEATURE", "LABEL", "MOST", "ROUTES", "boxes", "state"]
