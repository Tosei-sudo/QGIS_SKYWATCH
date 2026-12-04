"""
自動位置補正 (tsudo 2026-12-05: 「どうにかずらさずにすべて継続したときに正しい
位置にする方法はないかな……ある程度のAI検出の正解率であると仮定して、配置パターン
からずれ量の見込みを」): how far an image shows the things carried from the
images before (継続) off where they stood there, so the image (and its AI
results with it) is moved under them by 位置ずらし, the records staying where
they are (tsudo: 「ずらすのって、継続の位置じゃなくて、画像とAI結果側じゃない？」).

The clues, in this order (tsudo chose 「AI の並び＋画像の模様」):

- the arrangement of the AI results on the image against the things carried:
  every pair of a thing and a result of a like class and length (not of
  another top class, lengths within LENGTH_RATIO) votes for the offset between
  them, and the offset that lines up the most things with results, each thing
  and each result once, wins. AI results missed, wrong, and things that left
  or arrived only lose votes: the rest still agree. It is decided when at
  least MIN_MATCHED things agree and the next best offset (another one, not a
  nudge of it) lines up at most 1 / MARGIN as many: things in a row at even
  spacing line up nearly as well one place along, and that is not decided;
- else the image's texture against the image before (phase correlation,
  qgis_io/lineup_io): the AI's offset nearest it when one lines up enough
  things there, else the texture's own;
- last, the basemap (tsudo: 「ベースマップがOSMとかのとき、それと照合という最終
  手段できない？」): a photo's texture, a map's outlines (water, buildings,
  roads, runways) against the image's edges, chosen and standing alone as the
  texture. It puts the image where the map has the ground, so the things of
  an image before that was off stay off by as much.

The result is said as a label (tsudo: 「合わせたとか、話し言葉じゃなくて、補正基準:
背景地図みたいな、簡潔明瞭な表示がいいな」): 「西 18 m・北 6 m｜補正基準: AI 結果
（一致 23/30）」, 「補正なし: AI 結果の一致不足（2 件）」.

The things are not put on the AI results (their outline, length and heading
stay the person's): a teacher box drawn by the AI would teach the AI itself.

Everything here is on a plane in metres about the things (an image's things
lie a few kilometres apart at most).
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

import numpy as np

#: Metres per degree of latitude (and of longitude at the equator), for the plane about the things.
METRES_PER_DEGREE = 111_320.0
#: The largest offset looked for (m): images placed by their own georeferencing are off by tens of metres, rarely more.
MAX_OFFSET = 150.0
#: Things that must line up with AI results, and how many times as many as the next best offset.
MIN_MATCHED = 4
MARGIN = 2.0
#: Lengths of a thing and an AI result that may be the same thing: within this ratio (either way).
LENGTH_RATIO = 1.67
#: How near (m) a thing moved by the offset must come to its AI result: this share of its length, within these bounds.
NEAR_SHARE = 0.3
NEAR_MIN = 4.0
NEAR_MAX = 25.0
#: The length (m) taken for a thing that says none.
DEFAULT_LENGTH = 20.0
#: An offset smaller than this (m) is no offset: the image is left where it is.
NO_OFFSET = 1.0


@dataclass
class Spot:
    """A thing (where it stood in the image before) or an AI result (where this image shows it): place, kind, length (m)."""
    lon: float
    lat: float
    kind: str = ""
    length: Optional[float] = None


@dataclass
class Candidate:
    """An offset (m east, north: where this image shows the things less where they stood) and the pairs it lines up (thing, result)."""
    east: float
    north: float
    pairs: list = field(default_factory=list)

    @property
    def matched(self) -> int:
        return len(self.pairs)


@dataclass
class Lineup:
    """The offset decided: how far the image shows the things off where they stood (m), and by what."""
    east: float
    north: float
    #: "ai" (the arrangement of the AI results), "ai+texture" / "ai+basemap" (an AI offset the image before or the basemap
    #: chose), "texture" (the image before alone), "basemap" (the basemap alone).
    how: str
    #: Things carried, AI results, things lined up with a result at the offset (0 for the texture's own).
    things: int = 0
    found: int = 0
    matched: int = 0
    #: The texture's (or basemap's) peak over the next (phase correlation), when it was looked at.
    strength: Optional[float] = None

    @property
    def distance(self) -> float:
        return math.hypot(self.east, self.north)

    def move_text(self) -> str:
        """「西 18 m・北 6 m」: how far the image is moved to put the things back where they stood (against the offset)."""
        return offset_text(-self.east, -self.north)

    def basis(self) -> str:
        """「AI 結果（一致 23/30）」「前の画像」「背景地図」, and both when one chose among the other's."""
        ai = f"AI 結果（一致 {self.matched}/{self.things}）"
        base, _, clue = self.how.partition("+")
        if base == "ai":
            return ai + (f"＋{BASIS[clue]}" if clue else "")
        return BASIS[base]

    def text(self) -> str:
        """「西 18 m・北 6 m｜補正基準: AI 結果（一致 23/30）」; 「ずれなし」 under NO_OFFSET."""
        move = self.move_text() if self.distance >= NO_OFFSET else f"ずれなし（{NO_OFFSET:.0f} m 未満）"
        return f"{move}｜補正基準: {self.basis()}"


#: What the clues after the AI results compare the image with, as the result names them.
BASIS = {"texture": "前の画像", "basemap": "背景地図"}


def offset_text(east: float, north: float) -> str:
    """「東 18 m・南 6 m」 (west and south as such)."""
    def part(v: float, plus: str, minus: str) -> str:
        return f"{plus if v >= 0 else minus} {abs(v):.0f} m" if abs(v) >= 0.5 else f"{plus} 0 m"
    return f"{part(east, '東', '西')}・{part(north, '北', '南')}"


def plane(spots: Sequence[Spot], origin: tuple[float, float]) -> np.ndarray:
    """The spots in metres east and north of `origin` (lon, lat)."""
    k = math.cos(math.radians(origin[1]))
    return np.array([((s.lon - origin[0]) * METRES_PER_DEGREE * k, (s.lat - origin[1]) * METRES_PER_DEGREE) for s in spots],
                    dtype=np.float64).reshape(-1, 2)


def origin_of(spots: Sequence[Spot]) -> tuple[float, float]:
    return (float(np.mean([s.lon for s in spots])), float(np.mean([s.lat for s in spots]))) if spots else (0.0, 0.0)


def near_of(thing: Spot, result: Optional[Spot] = None) -> float:
    """How near (m) a result must come to the thing moved by the offset: a share of its length (else the result's)."""
    length = thing.length or (result.length if result is not None else None) or DEFAULT_LENGTH
    return min(NEAR_MAX, max(NEAR_MIN, NEAR_SHARE * length))


def like(thing: Spot, result: Spot, relation: Callable[[str, str], str]) -> bool:
    """Whether a result may be the thing: not of another top class, and of a like length when both say one."""
    if relation(thing.kind, result.kind) == "other":
        return False
    a, b = thing.length, result.length
    if a and b and a > 0 and b > 0:
        return max(a, b) / min(a, b) <= LENGTH_RATIO
    return True


def _match(things: np.ndarray, results: np.ndarray, ok: np.ndarray, near: np.ndarray, east: float, north: float) -> list:
    """The pairs (thing, result) lined up by the offset, each once, nearest first."""
    d = np.hypot(results[None, :, 0] - (things[:, None, 0] + east), results[None, :, 1] - (things[:, None, 1] + north))
    i, j = np.nonzero(ok & (d <= near[:, None]))
    order = np.argsort(d[i, j], kind="stable")
    used_i, used_j, pairs = set(), set(), []
    for k in order:
        a, b = int(i[k]), int(j[k])
        if a in used_i or b in used_j:
            continue
        used_i.add(a)
        used_j.add(b)
        pairs.append((a, b))
    return pairs


def _settled(things: np.ndarray, results: np.ndarray, ok: np.ndarray, near: np.ndarray, east: float, north: float) -> Candidate:
    """The offset moved to the middle (median) of the pairs it lines up, until they no longer change."""
    pairs = _match(things, results, ok, near, east, north)
    for _ in range(5):
        if not pairs:
            break
        d = np.array([results[b] - things[a] for a, b in pairs])
        e, n = float(np.median(d[:, 0])), float(np.median(d[:, 1]))
        again = _match(things, results, ok, near, e, n)
        if len(again) < len(pairs):
            break
        east, north = e, n
        if again == pairs:
            break
        pairs = again
    return Candidate(east, north, pairs)


def candidates(things: Sequence[Spot], found: Sequence[Spot], relation: Callable[[str, str], str],
               max_offset: float = MAX_OFFSET, keep: int = 12) -> list[Candidate]:
    """
    The offsets the arrangement offers, the most things lined up first, each
    one apart from the others (farther than a thing's nearness): every pair
    of a thing and a like result votes for the offset between them (each
    thing once per cell of the vote), the best cells are settled.
    """
    if not things or not found:
        return []
    origin = origin_of(things)
    a, b = plane(things, origin), plane(found, origin)
    known: dict[tuple, str] = {}

    def related(x: str, y: str) -> str:
        if (x, y) not in known:
            known[(x, y)] = relation(x, y)
        return known[(x, y)]

    ok = np.array([[like(t, r, related) for r in found] for t in things], dtype=bool)
    near = np.array([near_of(t) for t in things], dtype=np.float64)
    dx = b[None, :, 0] - a[:, None, 0]
    dy = b[None, :, 1] - a[:, None, 1]
    ok_near = ok & (np.hypot(dx, dy) <= max_offset)
    i, j = np.nonzero(ok_near)
    if not len(i):
        return []
    cell = max(2.0, float(np.median(near)))
    votes: dict[tuple, set] = defaultdict(set)
    for a_i, cx, cy in zip(i.tolist(), np.floor(dx[i, j] / cell).astype(int).tolist(), np.floor(dy[i, j] / cell).astype(int).tolist()):
        votes[(cx, cy)].add(a_i)
    # The cells with the most things, with their neighbours (an offset on a cell's edge votes in two).
    best = sorted(votes, key=lambda c: -len(votes[c]))[: keep * 3]
    scored = []
    for cx, cy in best:
        around = set()
        for ex in (-1, 0, 1):
            for ey in (-1, 0, 1):
                around |= votes.get((cx + ex, cy + ey), set())
        scored.append((len(around), cx, cy))
    scored.sort(key=lambda s: (-s[0], s[1], s[2]))
    out: list[Candidate] = []
    gap = 2 * cell
    for _n, cx, cy in scored[: keep * 2]:
        c = _settled(a, b, ok, near, (cx + 0.5) * cell, (cy + 0.5) * cell)
        if not c.pairs or math.hypot(c.east, c.north) > max_offset:
            continue
        if any(math.hypot(c.east - o.east, c.north - o.north) <= gap for o in out):
            continue
        out.append(c)
    out.sort(key=lambda c: (-c.matched, math.hypot(c.east, c.north)))
    return out[:keep]


def by_arrangement(cands: Sequence[Candidate]) -> Optional[Candidate]:
    """The offset the arrangement decides: enough things lined up, and well ahead of the next best offset; None when not."""
    if not cands or cands[0].matched < MIN_MATCHED:
        return None
    second = cands[1].matched if len(cands) > 1 else 0
    return cands[0] if cands[0].matched >= MARGIN * second else None


def decide(things: Sequence[Spot], found: Sequence[Spot], relation: Callable[[str, str], str],
           clues: Sequence[tuple[str, Callable[[], Optional[tuple[float, float, float]]]]] = (),
           max_offset: float = MAX_OFFSET) -> tuple[Optional[Lineup], str]:
    """
    The offset of an image from the things carried into it, and why when
    there is none (「補正なし: …」): the AI results' arrangement, else each of
    `clues` in turn ("texture": the image before, "basemap"; asked only then:
    (east, north, strength) of the image against it, or None) choosing among
    the arrangement's offsets or standing alone.
    """
    cands = candidates(things, found, relation, max_offset)
    chosen = by_arrangement(cands)
    if chosen is not None:
        return Lineup(chosen.east, chosen.north, "ai", len(things), len(found), chosen.matched), ""
    cell = max(2.0, float(np.median([near_of(t) for t in things]))) if things else NEAR_MIN
    failed = []
    for name, clue in clues:
        seen = clue()
        if seen is None or math.hypot(seen[0], seen[1]) > max_offset:
            failed.append(f"{BASIS[name]}と照合不可")
            continue
        east, north, strength = seen
        # An offset of the arrangement where the clue says (things in a row: the one the picture agrees with).
        near = [c for c in cands if c.matched >= MIN_MATCHED - 1 and math.hypot(c.east - east, c.north - north) <= 2 * cell]
        if near:
            c = max(near, key=lambda c: c.matched)
            return Lineup(c.east, c.north, f"ai+{name}", len(things), len(found), c.matched, strength), ""
        return Lineup(east, north, name, len(things), len(found), 0, strength), ""
    if not found:
        ai = "AI 結果なし"
    elif not cands or cands[0].matched < MIN_MATCHED:
        ai = f"AI 結果の一致不足（{cands[0].matched if cands else 0} 件）"
    else:
        ai = f"AI 結果の候補が複数（{cands[0].matched} 件・{cands[1].matched} 件）"
    return None, "補正なし: " + "・".join([ai, *failed])


# ---- the pictures: the image against the image before or the basemap ------------------------------------------------

#: A match of two pictures is kept when its peak stands this far above the rest (as 自動位置合わせ's) and at least two of
#: the four quarters agree with it within QUARTER_SLACK pixels (a single straight edge, a runway alone, says nothing along it).
MIN_STRENGTH = 1.3
QUARTER_SLACK = 2.0
#: A map (OSM, 地理院 標準): its MAP_COLOURS most used colours cover this share of it (a photo's spread over many).
MAP_COLOURS = 12
MAP_SHARE = 0.6


def brightness_of(rgba: np.ndarray) -> np.ndarray:
    """A picture's brightness (height × width), NaN where nothing is drawn."""
    rgb = rgba[..., :3].astype(np.float64)
    gray = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
    return np.where(rgba[..., 3] >= 128, gray, np.nan)


def _box3(v: np.ndarray) -> np.ndarray:
    """A 3 × 3 mean (edges kept as they are)."""
    out = v.copy()
    out[1:-1, 1:-1] = sum(v[1 + dy:v.shape[0] - 1 + dy, 1 + dx:v.shape[1] - 1 + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / 9
    return out


def edges_of(rgba: np.ndarray) -> np.ndarray:
    """
    Where a picture's colour changes (the outlines of buildings, roads,
    runways, the shore), softened a pixel either way and evened out (log),
    NaN where nothing is drawn: what a map and an image of the same ground
    have alike.
    """
    rgb = rgba[..., :3].astype(np.float64)
    drawn = rgba[..., 3] >= 128
    g = np.zeros(rgb.shape[:2])
    g[:, :-1] += np.abs(np.diff(rgb, axis=1)).sum(axis=-1)
    g[:-1, :] += np.abs(np.diff(rgb, axis=0)).sum(axis=-1)
    ok = drawn.copy()
    ok[:, :-1] &= drawn[:, 1:]
    ok[:-1, :] &= drawn[1:, :]
    g = _box3(np.log1p(np.where(ok, g, 0.0)))
    return np.where(ok, g, np.nan)


def is_map(rgba: np.ndarray) -> bool:
    """Whether a picture is a drawn map (few flat colours: OSM, 地理院 標準, a vector basemap), not a photo."""
    drawn = rgba[..., 3] >= 128
    if not drawn.any():
        return False
    q = (rgba[..., :3][drawn] >> 4).astype(np.int32)
    codes = (q[:, 0] << 8) | (q[:, 1] << 4) | q[:, 2]
    counts = np.sort(np.bincount(codes, minlength=4096))[::-1]
    return float(counts[:MAP_COLOURS].sum()) / float(len(codes)) >= MAP_SHARE


def picture_offset(a: np.ndarray, b: np.ndarray, pixel: float) -> Optional[tuple[float, float, float]]:
    """
    How far picture `b` shows the ground off where `a` does, m (east, north)
    and the match's strength: `a`, `b` n × n on one grid (north up, `pixel`
    m), n a power of 2. None when the match is weak or its quarters disagree.
    """
    from ..align import phase_correlate

    n = a.shape[0]
    whole = phase_correlate(a, b, n)
    if whole is None or whole.strength < MIN_STRENGTH:
        return None
    h = n // 2
    tried = agree = 0
    for y, x in ((0, 0), (0, h), (h, 0), (h, h)):
        q = phase_correlate(a[y:y + h, x:x + h], b[y:y + h, x:x + h], h)
        if q is None:
            continue
        tried += 1
        if q.strength >= MIN_STRENGTH and math.hypot(q.dx - whole.dx, q.dy - whole.dy) <= QUARTER_SLACK:
            agree += 1
    # Ground in one quarter alone (the rest sea): the whole's peak must stand out the more.
    if agree < 2 and not (tried < 2 and whole.strength >= 2 * MIN_STRENGTH):
        return None
    return whole.dx * pixel, -whole.dy * pixel, whole.strength
