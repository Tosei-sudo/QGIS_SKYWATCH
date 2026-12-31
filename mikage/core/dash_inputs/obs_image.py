"""
The image a dashboard's 「観測記録の作成」 records on (obs_new.py, obs_ai.py): as 観測記録 knows it, its files as the map
shows them, and its records as the page shows them.
"""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from typing import Any, Optional, Sequence

from ..obs.api import ObservedImage, is_mine
from .common import IMAGE_S, Ask, InputError, field_of, image_of, text, wrote
from .obs_edit import record_value

#: What the roles (担当) are asked for.
FEATURE = "observations.record"


@dataclass(frozen=True)
class Target:
    """The image the page records on, as 観測記録 knows it."""
    image: ObservedImage
    #: The ids its files are found by (a 結合画像: its scenes'), and the one the page shows.
    files: tuple
    shown: str


def _here(book: Any, image_id: str) -> Optional[ObservedImage]:
    return next((e for e in list(book.images) if e.id == image_id or image_id in e.scenes), None)


def _within(ask: Ask, target: Target) -> Target:
    if not ask.shows_image(target.image.level):
        raise InputError("表示の上限を超える画像")
    return target


def target_of(ask: Ask, item: Any) -> Target:
    """The image the page shows ({id, …}): the one open or listed in QGIS, else as the image catalog has it (the 結合画像 it is a scene of)."""
    image_id = text(field_of(item, "id"), 500)
    if not image_id:
        raise InputError("画像なし（「画像を見る」などで画像を選択）")
    here = _here(ask.book(), image_id)
    if here is not None:
        return _within(ask, Target(here, tuple(here.scenes) or (here.id,), image_id))
    kept: OrderedDict = ask.kept.setdefault("obs_new_images", OrderedDict())
    old = kept.get(image_id)
    if old is None or time.monotonic() - old[0] >= IMAGE_S:
        found = image_of(ask, item)
        if not found.found:
            raise InputError(f"{image_id} は画像カタログになし（QGIS で開くと記録可能）")
        listed = ask.env.listed(found.record)
        if listed is None:
            raise InputError(f"{image_id} の画像カタログの情報は読み込み不可")
        image = ObservedImage(listed.id, listed.name, listed.time, listed.box, None, "layer" if listed.time is not None else "",
                              satellite=listed.satellite, satellite_origin="layer" if listed.satellite else "", rings=listed.rings or None,
                              scenes=tuple(listed.scenes), level=listed.level)
        target = Target(image, tuple(image.scenes) or (image.id,), image_id)
        if not image.box:
            # (Without a footprint every thing read would be taken for one that may be there.)
            target = replace(target, image=replace(image, box=_box_of(files_of(ask, target)[0])))
        old = kept[image_id] = (time.monotonic(), target)
        while len(kept) > 200:
            kept.popitem(last=False)
    return _within(ask, old[1])


def files_of(ask: Ask, target: Target) -> tuple[list, str]:
    """The image's files as the map shows them (dash_views/places.OnMap; a 結合画像's named 「scene/file」), and why one is not read ('' all)."""
    from ..dash_views.common import ViewError
    from ..dash_views.obs_flow import on_map

    views = ask.env.views()
    if views is None:
        return [], "画像の読み込みは不可（MIKAGE の表示の窓口なし）"
    view, out, why = views.ask(ask.query), [], ""
    for scene in target.files:
        try:
            files, problem = on_map(view, scene, target.image.name)
        except ViewError as error:
            files, problem = [], str(error)
        why = why or problem
        out += [replace(x, file=f"{scene}/{x.file}") for x in files] if len(target.files) > 1 else files
    return out, why


def name_scenes(ask: Ask, target: Target, things: list[dict]) -> None:
    """Of a 結合画像: the scene the place of each thing (or AI result) is on (`scene`, its picture is cut from that one's file)."""
    if len(target.files) < 2 or not things:
        return
    files = files_of(ask, target)[0]
    for c in things:
        c["scene"] = next((x.file.partition("/")[0] for x in files if x.facts.box[0] <= c["lon"] <= x.facts.box[2]
                           and x.facts.box[1] <= c["lat"] <= x.facts.box[3]), "")


def _box_of(files: Sequence[Any]) -> Optional[list[float]]:
    boxes = [x.facts.box for x in files]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None


def full_value(o: Any, names: Sequence[str]) -> dict:
    """A record as the picture and the list show it."""
    return {**record_value(o), "lon": o.lon, "lat": o.lat, "length": o.length, "width": o.width, "heading": o.heading, "file": o.image_file or "",
            "px": o.pixel_x, "py": o.pixel_y, "building": o.building_id or "", "by": o.recorded_by or "", "mine": is_mine(o.recorded_by, names),
            "review": o.review_state or "", "createdAt": o.created_at}


def writing(ask: Ask, body: Any) -> tuple[Target, ObservedImage]:
    """The image of a write ({image}) and as the book knows it, with its records; an InputError when the person may not write."""
    ask.need(FEATURE, "観測記録の作成")
    ask.user()
    target = target_of(ask, field_of(body, "image"))
    return target, ask.env.run("記録の確認", lambda b: b.read_elsewhere(target.image, again=False), read=True)


def wrote_records(ask: Ask) -> list[str]:
    """The layers a record writes: the store's, the 担当 taken with it."""
    return wrote(getattr(getattr(ask.book().store, "config", None), "url", None), getattr(ask.config(), "assignments", None))


__all__ = ["FEATURE", "Target", "files_of", "full_value", "name_scenes", "target_of", "writing", "wrote_records"]
