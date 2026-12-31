"""
結合画像 (tsudo 2026-12-09: 「画像カタログ上で複数のレコードを、1つの画像として観測記録を作成したい。連続で取った
シーンが分割されてたりするので、これをがっちゃんこしたい」): the scenes of one take that the catalog lists as
several records (a strip cut into frames) recorded on as one image.

The joined image's id is its first scene's (the earliest taken): its records' IMAGE_ID, IMAGE_NAME and IMAGE_TIME are
those of a real image of the catalog, so whatever ties the records to the catalog by the image id (衛星名 filled in by
SQL, the dashboards' views, 画像 ID で開く) goes on working. Every scene's file is opened with that id on its layer (in
one group), so 観測記録 takes them as one image, as it takes the files of a record whose path is a folder; each layer
also keeps its scene's own id (the records' IMAGE_FILE = 「scene id/file」, their pixels of that scene's file).

The scenes joined by hand are kept in an Esri table (`imageJoins`, TBL_IMAGE_JOIN: one row per scene, its joined
image's id, its place) shared by everyone, else on this PC (qgis_io/image_joins_io.py). Any of a joined image's scenes,
opened from anywhere, opens the whole of it.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional, Sequence

from . import classification
from .esri import EsriClient, EsriError, fit_value, quote
from .listed_image import ListedImage
from .setting import setting
from .sources import EsriSource, esri_source_of
from .util import is_number, js_string, ms_of

__all__ = [
    "DEFAULT_JOIN_FIELDS", "ImageJoin", "JoinIndex", "MANUAL_WITHIN_MS", "MOST_SCENES", "NEIGHBOUR_MS", "check_join",
    "delete_join", "join_source_of", "joins_from_rows", "joined_listed", "load_joins", "moved_into", "neighbours", "new_join",
    "save_join", "scene_order",
]

#: The table's attributes by role: the joined image's id (its first scene's), a scene's image id, its place (1 = first).
DEFAULT_JOIN_FIELDS = {"joinId": "JOIN_ID", "imageId": "IMAGE_ID", "order": "SORT_ORDER"}
#: The attributes without which the table cannot be used.
NEEDED = ("joinId", "imageId")
#: Scenes joined by hand are of one take: taken by the same sensor, within this long of each other (ms).
MANUAL_WITHIN_MS = 10 * 60 * 1000
#: The most scenes one joined image holds.
MOST_SCENES = 50
#: 「結合して開く」 with one scene chosen: the scenes of its take found in the list are this close to the next (ms).
NEIGHBOUR_MS = 2 * 60 * 1000
#: Image ids asked for at a time.
CHUNK = 100
#: The most rows read at once (a joined image is a few rows).
LIMIT = 100_000


@dataclass(frozen=True)
class ImageJoin:
    """A joined image: its id (its first scene's) and its scenes' ids in their order (the first is `id`)."""
    id: str
    scenes: tuple[str, ...]
    #: The 結合ルール that joins them; '' for scenes joined by hand.
    rule: str = ""

    def has(self, image_id: str) -> bool:
        return (image_id or "").strip() in self.scenes

    def place_of(self, image_id: str) -> int:
        """Where a scene is in the joined image, from 1 (0 for one not in it)."""
        image_id = (image_id or "").strip()
        return self.scenes.index(image_id) + 1 if image_id in self.scenes else 0

    @property
    def manual(self) -> bool:
        return not self.rule

    def mark(self, image_id: str) -> str:
        """What the catalog's list says of a scene of it: 「結合 2/3」."""
        return f"結合 {self.place_of(image_id)}/{len(self.scenes)}"

    def text(self) -> str:
        """「結合画像 A（3 シーン）」."""
        return f"結合画像 {self.id}（{len(self.scenes)} シーン）"


class JoinIndex:
    """The joined images known, by each of their scenes' ids."""

    def __init__(self, joins: Iterable[ImageJoin] = ()):
        self._by_scene: dict[str, ImageJoin] = {}
        for j in joins:
            self.add(j)

    def add(self, join: ImageJoin) -> None:
        for s in join.scenes:
            self._by_scene[s] = join

    def remove(self, join_id: str) -> None:
        self._by_scene = {s: j for s, j in self._by_scene.items() if j.id != join_id}

    def of(self, image_id: str) -> Optional[ImageJoin]:
        """The joined image a scene is in, None when it is in none known."""
        return self._by_scene.get((image_id or "").strip())

    def joins(self) -> list[ImageJoin]:
        return list({j.id: j for j in self._by_scene.values()}.values())

    def __len__(self) -> int:
        return len(self.joins())


def join_source_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`imageJoins`: the URL of the editable table TBL_IMAGE_JOIN, or { url, fields, where }."""
    return esri_source_of(value, "imageJoins", DEFAULT_JOIN_FIELDS, problems, editable=True)


class ImageJoinKeys:
    #: `imageJoins`: the Esri table the 結合画像 (scenes joined by hand into one image) are shared in; None: kept on this PC.
    image_joins: Optional[EsriSource] = setting("imageJoins", join_source_of)


# ---- joining by hand -----------------------------------------------------------------------------------


def _time(record: Any) -> Optional[int]:
    return ms_of(getattr(record, "acquired", None))


def scene_order(records: Sequence[Any]) -> list[Any]:
    """Scenes in their order: by when they were taken (unknown last), then by id."""
    return sorted(records, key=lambda r: (_time(r) is None, _time(r) or 0, r.id))


def _clock(ms: int) -> str:
    """A scene's time on the screens with its seconds (the scenes of one take are seconds apart)."""
    from . import time_display

    return time_display.seconds(ms)


def check_join(records: Sequence[Any], joined: Callable[[str], Optional[ImageJoin]] = lambda _i: None) -> list[str]:
    """
    Why scenes (catalog records) cannot be joined by hand; [] when they can: two or more, each with an image id and a
    time, the same sensor, taken within MANUAL_WITHIN_MS of each other, none in a joined image already (`joined`).
    """
    out: list[str] = []
    ids = list(dict.fromkeys((r.id or "").strip() for r in records))
    if "" in ids:
        out.append("画像 ID のない画像は結合不可")
        ids = [i for i in ids if i]
    if len(ids) < 2:
        out.append("結合する画像を 2 件以上選択（Ctrl・Shift + クリック）")
        return out
    if len(ids) > MOST_SCENES:
        out.append(f"結合可能なのは {MOST_SCENES} 件まで（{len(ids)} 件を選択中）")
    sensors = list(dict.fromkeys((r.sensor or "").strip() for r in records if (r.sensor or "").strip()))
    if len(sensors) > 1:
        out.append(f"センサーが違う画像は結合不可（{'・'.join(sensors)}）")
    untimed = [r.id for r in records if _time(r) is None and r.id]
    if untimed:
        out.append(f"撮像日時の不明な画像は結合不可（{'・'.join(untimed[:3])}{' ほか' if len(untimed) > 3 else ''}）")
    times = [t for t in (_time(r) for r in records) if t is not None]
    if times and max(times) - min(times) > MANUAL_WITHIN_MS:
        minutes = (max(times) - min(times)) / 60000
        out.append(f"撮像日時が {MANUAL_WITHIN_MS // 60000} 分を超えて離れている画像は結合不可"
                   f"（{_clock(min(times))} 〜 {_clock(max(times))}、{minutes:.0f} 分）")
    for i in ids:
        j = joined(i)
        if j is not None:
            out.append(f"{i} はすでに{j.text()}に入っている（先に「結合を解除」）")
    return out


def _box(record: Any) -> Optional[list]:
    from .catalog.api import listed_image

    image = listed_image(record)
    return image.box if image is not None else None


def _touch(a: Optional[list], b: Optional[list]) -> bool:
    """Whether two footprints' boxes touch or overlap (a little apart counts: 1 % of the larger); unknown: yes."""
    if not a or not b:
        return True
    pad = 0.01 * max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1])
    return a[0] - pad <= b[2] and b[0] - pad <= a[2] and a[1] - pad <= b[3] and b[1] - pad <= a[3]


def neighbours(record: Any, records: Sequence[Any], joined: Callable[[str], Optional[ImageJoin]] = lambda _i: None) -> list[Any]:
    """
    The scenes of one take around a listed one (「結合して開く」 with one chosen): those of `records` with its sensor,
    each taken within NEIGHBOUR_MS of the one next to it and its footprint touching one of theirs, none in a joined
    image, all within MANUAL_WITHIN_MS; in their order, `record` among them (alone when none is found).
    """
    start = _time(record)
    rid = (record.id or "").strip()
    if start is None or not rid:
        return [record]
    sensor = (record.sensor or "").strip()
    seen = {rid}
    pool = [record]
    for r in records:
        i = (r.id or "").strip()
        if r is record or not i or i in seen or _time(r) is None or (r.sensor or "").strip() != sensor or joined(i) is not None:
            continue
        seen.add(i)
        pool.append(r)
    ordered = scene_order(pool)
    at = next(n for n, r in enumerate(ordered) if r is record)
    group = [record]
    boxes = {id(record): _box(record)}

    def walk(indices) -> None:
        last = start
        for n in indices:
            r = ordered[n]
            t = _time(r)
            if abs(t - last) > NEIGHBOUR_MS or len(group) >= MOST_SCENES:
                return
            times = [_time(g) for g in group] + [t]
            if max(times) - min(times) > MANUAL_WITHIN_MS:
                return
            box = boxes.setdefault(id(r), _box(r))
            if any(_touch(box, boxes[id(g)]) for g in group):
                group.append(r)
                last = t

    walk(range(at - 1, -1, -1))
    walk(range(at + 1, len(ordered)))
    return scene_order(group)


def new_join(records: Sequence[Any], rule: str = "") -> ImageJoin:
    """The joined image of scenes: its id the first's (the earliest taken)."""
    ordered = scene_order([r for r in records if (r.id or "").strip()])
    scenes = tuple(dict.fromkeys(r.id.strip() for r in ordered))
    return ImageJoin(scenes[0], scenes, rule)


def moved_into(join: ImageJoin, head_time: Optional[int], items: Sequence[Any], now: int, by: str = "") -> list[Any]:
    """
    Records of a joined image's scenes made before they were joined (観測記録・不可範囲, each recorded on its scene
    opened alone) made the joined image's: its id, name and time (its first scene's), a record's file named after its
    scene (「scene id/file」, as the joined image's layers have it, its pixels that file's). Those that change, changed
    (updated now, by `by`); deleted ones left as they are.
    """
    from dataclasses import fields, replace

    out = []
    for o in items:
        scene = (o.image_id or "").strip()
        if not join.has(scene) or getattr(o, "deleted_at", None) is not None:
            continue
        changes: dict[str, Any] = {}
        if o.image_id != join.id:
            changes["image_id"] = join.id
        if o.image_name != join.id:
            changes["image_name"] = join.id
        if head_time is not None and o.image_time != head_time:
            changes["image_time"] = head_time
        file = getattr(o, "image_file", "") or ""
        if file and file.split("/", 1)[0] not in join.scenes:
            changes["image_file"] = f"{scene}/{file}"
        if not changes:
            continue
        names = {f.name for f in fields(o)}
        if "updated_at" in names:
            changes["updated_at"] = now
        if by and "updated_by" in names:
            changes["updated_by"] = by
        out.append(replace(o, **changes))
    return out


def joined_listed(join: ImageJoin, records: Sequence[Any], union: Callable[[list], list]) -> Optional[ListedImage]:
    """
    A joined image for 「ファイルなしで記録」: its first scene's id, name, time and 衛星名, a box around every scene's
    footprint, and their union as its rings when every scene has its own (tsudo 2026-12-09 「重なっている部分はユニオンとして、
    1つの大きなポリゴンとすること」: the scenes' rings put side by side made where two scenes overlap a hole).
    `union`: the scenes' rings (a list of each scene's) → one area's rings (qgis_io/area_parts.joined). None without
    its scenes.
    """
    from .catalog.api import listed_image

    by_id = {(r.id or "").strip(): r for r in records}
    parts = [listed_image(by_id[s]) for s in join.scenes if s in by_id]
    parts = [p for p in parts if p is not None]
    if not parts:
        return None
    head = parts[0]
    boxes = [p.box for p in parts if p.box]
    box = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None
    rings = union([p.rings for p in parts]) if all(p.rings for p in parts) else None
    return ListedImage(join.id, join.id, head.time, box, rings or None, satellite=next((p.satellite for p in parts if p.satellite), ""),
                       scenes=list(join.scenes), level=classification.highest_value(p.level for p in parts))


# ---- the table ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Row:
    join_id: str
    image_id: str
    order: Optional[float]
    oid: Optional[int]


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


def _oid(a: dict, oid_field: str) -> Optional[int]:
    v = a.get(oid_field)
    if not is_number(v):
        v = next((x for k, x in a.items() if str(k).upper() in ("OBJECTID", "FID", "OID") and is_number(x)), None)
    return int(v) if is_number(v) else None


def joins_from_rows(rows: Iterable[_Row]) -> list[ImageJoin]:
    """The joined images of the table's rows: by joined image, its scenes in their order (the first its own id's)."""
    by_join: dict[str, list[_Row]] = {}
    for r in rows:
        if r.join_id and r.image_id:
            by_join.setdefault(r.join_id, []).append(r)
    out = []
    for join_id, mine in by_join.items():
        mine.sort(key=lambda r: (r.image_id != join_id, r.order is None, r.order if r.order is not None and math.isfinite(r.order) else 0,
                                 r.oid if r.oid is not None else 1 << 62))
        scenes = tuple(dict.fromkeys(r.image_id for r in mine))
        if join_id not in scenes:
            scenes = (join_id, *scenes)
        if len(scenes) >= 2:
            out.append(ImageJoin(join_id, scenes))
    return out


def _need(types: dict[str, str], source: EsriSource) -> None:
    missing = [source.fields[r] for r in NEEDED if source.fields[r] not in types]
    if missing:
        raise EsriError(f"結合画像の表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")


def _rows(client: EsriClient, source: EsriSource, role: str, values: Sequence[str], token: Optional[str],
          cancelled: Optional[Callable[[], bool]] = None) -> list[_Row]:
    """The rows whose `role` attribute is one of `values`."""
    info = client.layer(source.url, token, refresh=True)
    _need(info.field_types, source)
    f = source.fields
    out: list[_Row] = []
    wanted = list(dict.fromkeys(v.strip() for v in values if v and v.strip()))
    for start in range(0, len(wanted), CHUNK):
        if cancelled and cancelled():
            break
        where = f"{f[role]} IN ({', '.join(quote(v) for v in wanted[start:start + CHUNK])})"
        if source.where:
            where = f"({source.where}) AND {where}"
        for row in client.query_all(source.url, where, token, geometry=False, limit=LIMIT, cancelled=cancelled):
            a = row.get("attributes") or {}
            order = a.get(f.get("order", ""))
            out.append(_Row(_text(a.get(f["joinId"])), _text(a.get(f["imageId"])), float(order) if is_number(order) else None,
                            _oid(a, info.object_id_field)))
    return out


def load_joins(client: EsriClient, source: EsriSource, image_ids: Sequence[str], token: Optional[str] = None,
               cancelled: Optional[Callable[[], bool]] = None) -> list[ImageJoin]:
    """The joined images that any of `image_ids` is a scene of, whole (their other scenes too)."""
    found = _rows(client, source, "imageId", image_ids, token, cancelled)
    join_ids = list(dict.fromkeys(r.join_id for r in found if r.join_id))
    if not join_ids:
        return []
    return joins_from_rows(_rows(client, source, "joinId", join_ids, token, cancelled))


def save_join(client: EsriClient, source: EsriSource, join: ImageJoin, token: Optional[str] = None) -> ImageJoin:
    """
    Keeps a joined image (one row per scene). Refused (E301) when one of its scenes was joined meanwhile into another
    (read again first: another PC may have joined it).
    """
    there = load_joins(client, source, join.scenes, token)
    taken = [j for j in there if j.id != join.id or set(j.scenes) != set(join.scenes)]
    if taken:
        j = taken[0]
        shared = next((s for s in join.scenes if j.has(s)), j.id)
        raise EsriError(f"{shared} はほかの人がすでに{j.text()}に入れた。一覧を検索し直して確認", code="E301")
    if there:
        return join  # saved already (an answer lost on the way)
    info = client.layer(source.url, token, refresh=True)
    _need(info.field_types, source)
    f, types, lengths = source.fields, info.field_types, info.field_lengths
    has_order = "order" in f and f["order"] in types

    def values(image_id: str, n: int) -> dict:
        out = {f["joinId"]: join.id[:lengths.get(f["joinId"]) or None], f["imageId"]: image_id[:lengths.get(f["imageId"]) or None]}
        if has_order:
            out[f["order"]] = fit_value(n, types[f["order"]])
        return out

    result = client.apply_edits(source.url, adds=[{"attributes": values(s, n)} for n, s in enumerate(join.scenes, start=1)], token=token,
                                key=(f["joinId"], f["imageId"]))
    failures = result.failures()
    if failures:
        raise EsriError(code="E305", detail="結合画像の保存: " + "／".join(failures[:3]))
    return join


def delete_join(client: EsriClient, source: EsriSource, join_id: str, token: Optional[str] = None) -> int:
    """「結合を解除」: a joined image's rows deleted; how many there were (0: someone else had taken it apart)."""
    oids = [r.oid for r in _rows(client, source, "joinId", [join_id], token) if r.oid is not None]
    if not oids:
        return 0
    result = client.apply_edits(source.url, deletes=oids, token=token)
    failures = result.failures()
    if failures:
        raise EsriError(code="E305", detail="結合を解除: " + "／".join(failures[:3]))
    return len(oids)
