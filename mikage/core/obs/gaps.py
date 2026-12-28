"""
画像の欠け (tsudo 2026-12-05: 「画像がノーデータのところ、今都度画像の欠けで
不可にしているんだけど、そもそも出さないとかできないの？」 → 「出さない」).

A thing of the images before or after whose place lies in an image's gap
is not carried into that image: not listed, not drawn (白抜きの印), not in
「すべて継続」「すべて消失」, nor in 点検 or the AI results' continuation.
Nothing is recorded: it is as a thing outside the image. The next image
carries it from its last record that saw it, as always.

The gap is where QGIS draws the image transparent: the file's no-data
value, its alpha band or mask, a no-data value added in the layer's
properties. Black edges of a file with no no-data value are not a gap
(tsudo 「しない」: dark calm water would be taken for one). A thing is left
out only when all its surroundings are gap (half its length, at least
MIN_REACH_M): one on the edge is still shown.

The plugin reads the pixels (qgis_io/image_gaps.py), off the screen's
thread; until a place is read, its thing is shown. When an image cannot be
read, every thing is shown (tsudo 2026-12-24 「安全側に倒したいので、失敗時は
すべて出す」): a read that failed once was taken for no data, and every record
was left out until the image was read from another file (its COG made).

Nor when every thing asked about lies in the gap, those recorded in the
image itself too (book.note_gaps): then it is the reading that is amiss
rather than the image (tsudo 2026-12-28 「フェールセーフ的に、全て透明だった
ときだけ全部継続押せるように出す」: the image's CRS had gone, every place
was taken for one outside it).
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional, Sequence

from .model import Observation

#: How far around a thing (metres) must be gap for it to be left out, at the least (a thing of no length: a point).
MIN_REACH_M = 10.0

#: A place asked about: (longitude, latitude, how far around it in metres).
Place = tuple
#: Reads whether places lie wholly in an image's gap: (image id, places) → one answer each; None when the image
#: cannot say (not open as a file here); GapsUnread when its pixels could not be read.
GapReader = Callable[[str, Sequence[Place]], Optional[list]]


#: Why nothing is known of an image's gap when nothing asked about was seen in it (`GapMemory.failed`).
ALL_GAP = "対象物の位置がすべて透明"


class GapsUnread(RuntimeError):
    """An image's pixels could not be read (its file, its place on the map): nothing is known of its gap. Why, as text."""


def reach_of(o: Observation) -> float:
    """How far around a thing's place must be gap: half its length, at least MIN_REACH_M."""
    length = o.length if isinstance(o.length, (int, float)) else 0.0
    return max(MIN_REACH_M, float(length) / 2)


def place_of(o: Observation) -> Place:
    """The place asked about for a thing (its record's place and reach), rounded to about a centimetre."""
    return (round(float(o.lon), 7), round(float(o.lat), 7), round(reach_of(o), 1))


class GapMemory:
    """
    What is known of the images' gaps: per image id, each place read → in
    its gap; with the look of the image's layers they were read on (a layer
    moved or a no-data value changed reads them again).
    """

    def __init__(self) -> None:
        self._known: dict[str, dict[Place, bool]] = {}
        self._looks: dict[str, Any] = {}
        #: The images whose pixels could not be read when last asked: why.
        self._failed: dict[str, str] = {}
        self._lock = threading.Lock()

    def look(self, image_id: str, look: Any) -> bool:
        """The image's layers as they are now: what was read on another look is forgotten (True when it was)."""
        with self._lock:
            if image_id in self._looks and self._looks[image_id] == look:
                return False
            self._looks[image_id] = look
            self._failed.pop(image_id, None)
            return self._known.pop(image_id, None) is not None

    def keep_only(self, image_ids: Sequence[str]) -> None:
        """Forgets the images no longer open."""
        ids = set(image_ids)
        with self._lock:
            for key in [k for k in self._looks if k not in ids]:
                self._looks.pop(key, None)
                self._failed.pop(key, None)
                self._known.pop(key, None)

    def in_gap(self, image_id: str, o: Observation) -> bool:
        """Whether a thing is known to lie in the image's gap (False when not read yet)."""
        with self._lock:
            return bool(self._known.get(image_id, {}).get(place_of(o)))

    def sees(self, image_id: str) -> bool:
        """Whether a place read on the image was not in its gap."""
        with self._lock:
            return not all(self._known.get(image_id, {}).values())

    def unknown(self, image_id: str, things: Sequence[Observation]) -> list[Place]:
        """The places of these things not read yet on the image (each once)."""
        with self._lock:
            known = self._known.get(image_id, {})
            return list(dict.fromkeys(p for p in (place_of(o) for o in things) if p not in known))

    def note(self, image_id: str, places: Sequence[Place], found: Sequence[Any], look: Any = None) -> None:
        """What was read (one answer per place); dropped when the image's look changed meanwhile (`look` given)."""
        with self._lock:
            if look is not None and self._looks.get(image_id) != look:
                return
            self._failed.pop(image_id, None)
            known = self._known.setdefault(image_id, {})
            for p, f in zip(places, found):
                known[p] = bool(f)

    def fail(self, image_id: str, why: str, look: Any = None) -> None:
        """
        The image could not be read (`why`): what was known of its gap is forgotten, so every thing is shown until it is
        read; nothing when the image's look changed meanwhile (`look` given).
        """
        with self._lock:
            if look is not None and self._looks.get(image_id) != look:
                return
            self._known.pop(image_id, None)
            self._failed[image_id] = why

    def failed(self, image_id: str) -> str:
        """Why the image could not be read when last asked ('' when it was, or was not asked)."""
        with self._lock:
            return self._failed.get(image_id, "")

    def look_of(self, image_id: str) -> Any:
        with self._lock:
            return self._looks.get(image_id)
