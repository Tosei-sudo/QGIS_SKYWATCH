"""
点検 (tsudo 2026-12-05, 観測記録の品質保証): what one looks over in one's own
work on an image before its 担当 goes 完了 — 分担の「点検して完了」 and the gate
asked before recording on another image (ui/obs_check_dialog.py).

The checks read only the records already read (nothing is
sent); each finding names the records it is about, so the window can show
them. What is not one's own is left alone (協業: someone else's 大分類 is
theirs to look over), except to say that one's record lies on someone
else's (the same thing recorded twice by two people).

- 同じ対象物を 2 回: one thing (OBJECT_ID) recorded more than once in the image.
- ほかの人の記録と重なる: one's record and someone else's of the same kind
  (or one under the other) within `near_m` of each other, as different
  things (tsudo: one's own close records are left alone; a car park is full
  of alike things side by side).
- 前の画像の対象物が未処理: a thing of an earlier image not recorded in this
  one (継続・消失・不可) where it could be (its footprint); in 協業 only
  those of a 大分類 one works on here, or nobody does.
- 分類なし: a record without a class, or of a kind not in the classification (kept before the class was required,
  分類の必須化 2026-12-24; 「分類なしの記録」 lists them over every image).
- 判読と矛盾: a record whose thing's kind (同定, rewritten later) is not its
  判読の種別 nor one above or below it (another branch: what was read and
  what was found out do not agree). Not said when the 判読の種別 is no
  longer in the classification (an old name).
- ありえない移動 (tsudo 2026-12-15): a known individual (個体) recorded too far
  from its record just before or after (core/obs/move_check.py: its top
  speed as its 諸元 say, the time between, a slack for where records are
  placed), or at two places at the same time.

Before them, what the AI's results settle (tsudo 2026-12-24, 「一覧を見てから継続」):
a thing of the images before and after matched without asking to a result as
sure as `aiContinuation.checkScore` says (`AiMatch`, found by the dock) is not
未処理 but listed to be 継続 with the 完了; one its person takes out of the list is
未処理 again (`CheckResult.settle`). Not one whose individual (個体) is known: who
it is, is for a person to say.

同じ対象物を 2 回 also takes one known individual recorded as two things (対象物)
in the image (its MEMBER_ID).

`assignments.checks.off` (the settings file) leaves some checks out.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Collection, Iterable, Optional, Sequence

from .flows import CarryOver, living
from .geo import get_distance
from .model import Observation
from .move_check import PLACE_METRES, SPEED_FIELDS, SPEED_MARGIN, compared, move_text, moves_of, top_speeds
from .taxonomy import SpecField, find, path_of, within

#: The checks (`assignments.checks.off` names them).
TWICE, OVERLAP, UNHANDLED, UNKNOWN_KIND, READ_CONFLICT = "twice", "overlap", "unhandled", "unknownKind", "readConflict"
IMPOSSIBLE_MOVE = "impossibleMove"
CHECKS = (TWICE, OVERLAP, UNHANDLED, UNKNOWN_KIND, READ_CONFLICT, IMPOSSIBLE_MOVE)
CHECK_LABELS = {
    TWICE: "同じ対象物を 2 回", OVERLAP: "ほかの人の記録と重なる", UNHANDLED: "前の画像の対象物が未処理",
    UNKNOWN_KIND: "分類なし", READ_CONFLICT: "判読と矛盾", IMPOSSIBLE_MOVE: "ありえない移動",
}
#: Two records of the same kind by two people this close (m) are taken for one thing recorded twice.
NEAR_M = 10.0


@dataclass(frozen=True)
class CheckSettings:
    """
    `assignments.checks`: { "nearMeters": 10, "off": ["overlap", …], "placeMeters": 300, "speedMargin": 10,
    "speedFields": ["最大速度", "最大速力"] } (the last three: ありえない移動, core/obs/move_check.py).
    """
    near_m: float = NEAR_M
    off: tuple[str, ...] = ()
    #: ありえない移動: how far (m) two records of one individual may be apart with no time between.
    place_m: float = PLACE_METRES
    #: ありえない移動: how much faster than its top speed (percent) it is still taken to have gone.
    speed_margin: float = SPEED_MARGIN
    #: ありえない移動: the specification fields read as a top speed.
    speed_fields: tuple[str, ...] = SPEED_FIELDS

    def on(self, check: str) -> bool:
        return check not in self.off


def check_settings_of(value: Any, problems: list[str]) -> CheckSettings:
    if value is None:
        return CheckSettings()
    if not isinstance(value, dict):
        problems.append("assignments.checks は { \"nearMeters\", \"off\", \"placeMeters\", \"speedMargin\", \"speedFields\" } で指定")
        return CheckSettings()

    def number(key: str, default: float, what: str) -> float:
        v = value.get(key, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            problems.append(f"assignments.checks.{key} は 0 以上の数（{what}）で指定")
            return default
        return float(v)

    near = number("nearMeters", NEAR_M, "m")
    place = number("placeMeters", PLACE_METRES, "m")
    margin = number("speedMargin", SPEED_MARGIN, "%")
    speed_fields = value.get("speedFields", list(SPEED_FIELDS))
    if not isinstance(speed_fields, list) or not all(isinstance(x, str) and x.strip() for x in speed_fields):
        problems.append("assignments.checks.speedFields は諸元の項目名（最大速度など）の配列で指定")
        speed_fields = list(SPEED_FIELDS)
    off = value.get("off", [])
    if not isinstance(off, list) or any(x not in CHECKS for x in off):
        problems.append("assignments.checks.off は " + "・".join(f"\"{c}\"（{CHECK_LABELS[c]}）" for c in CHECKS) + " の配列で指定")
        off = [x for x in off if x in CHECKS] if isinstance(off, list) else []
    return CheckSettings(near, tuple(off), place, margin, tuple(dict.fromkeys(x.strip() for x in speed_fields)))


@dataclass
class Finding:
    """One thing the 点検 found: what it is, in words, and the records (or the carried-over thing) it is about."""
    check: str
    text: str
    #: The records it is about (their ids), the first the one to show.
    record_ids: tuple[str, ...] = ()
    #: Where to look (the record's or the carried-over thing's place).
    lon: Optional[float] = None
    lat: Optional[float] = None

    @property
    def label(self) -> str:
        return CHECK_LABELS.get(self.check, self.check)


@dataclass(frozen=True)
class AiMatch:
    """A thing of the images before and after to be 継続 with the 完了, by the AI result matched to it."""
    #: The thing, its last record, and the result (its tag).
    object_id: str
    record_id: str
    result: str
    name: str
    kind: str
    #: The result's 確信度, and how far (m) from the record it is.
    score: float
    distance: float
    #: Where the AI found it.
    lon: float
    lat: float
    #: What is said of it when it is not continued (未処理); None when nothing is (a thing of an image after only).
    left: Optional[Finding] = None

    @property
    def text(self) -> str:
        return f"{self.name or '（名前なし）'}（{self.kind or '種別なし'}）  確信度 {self.score:.2f}・前の位置から {self.distance:.0f} m"

    @property
    def record_ids(self) -> tuple[str, ...]:
        """(As a Finding: what the window shows on the map.)"""
        return (self.record_id,)


@dataclass
class CheckResult:
    """What the 点検 of one image found."""
    image_id: str
    image_name: str
    findings: list[Finding] = field(default_factory=list)
    #: What goes 継続 with the 完了 by the AI's results, the least sure first.
    matches: list[AiMatch] = field(default_factory=list)
    #: One's records (living) in the image, counted.
    own_records: int = 0
    #: The checks that could not be done (and why), e.g. the image not open for 前の画像の対象物.
    skipped: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        """Nothing to look at before the 完了."""
        return not self.findings and not self.matches

    def settle(self, kept: Collection[str]) -> "CheckResult":
        """As the person left the list: only the things `kept` (their ids) are 継続, the others 未処理."""
        return replace(self, matches=[m for m in self.matches if m.object_id in kept],
                       findings=self.findings + [m.left for m in self.matches if m.object_id not in kept and m.left is not None])

    def summary(self) -> str:
        """A line for the 担当's record of the 完了 (which checks found what, how many went 継続 by the AI)."""
        counts: dict[str, int] = {}
        for f in self.findings:
            counts[f.label] = counts.get(f.label, 0) + 1
        said = [f"{k} {n} 件" for k, n in counts.items()] or ["注意なし"]
        if self.matches:
            said.append(f"AI の一致で継続 {len(self.matches)} 件")
        return "点検: " + "、".join(said)


def _root(kind: str) -> str:
    p = path_of(kind)
    return p[0] if p else ""


def _alike(a: str, b: str) -> bool:
    """The same kind, or one under the other (船舶 and 船舶/護衛艦)."""
    pa, pb = path_of(a), path_of(b)
    if not pa or not pb:
        return False
    return within(a, pb) or within(b, pa)


def conflicts_with(read: str, kind: str, taxonomy: Sequence[Any] = ()) -> bool:
    """
    判読と矛盾: a kind (同定) not the 判読の種別 `read` nor one above or below
    it. False when either is empty, or `read` is not in the classification
    given (an old name: nothing to say of it).
    """
    if not read or not kind or path_of(read) == path_of(kind):
        return False
    if taxonomy and find(list(taxonomy), path_of(read)) is None:
        return False
    return not _alike(read, kind)


def _twice(mine: Callable[[str], bool], here: list, out: list) -> None:
    """同じ対象物を 2 回: one thing with several records here, or one known individual as several things."""
    by_thing: dict[str, list[Observation]] = {}
    for o in here:
        if o.object_id:
            by_thing.setdefault(o.object_id, []).append(o)
    for rows in by_thing.values():
        if len(rows) > 1 and any(mine(o.recorded_by) for o in rows):
            rows = sorted(rows, key=lambda o: (not mine(o.recorded_by), o.created_at))
            first = rows[0]
            out.append(Finding(TWICE, f"{first.object_name or '（名前なし）'} をこの画像で {len(rows)} 回記録",
                               tuple(o.id for o in rows), first.lon, first.lat))
    # One known individual recorded as two things (対象物) or more: the same ship twice, whatever the things are called.
    by_member: dict[str, list[Observation]] = {}
    for o in here:
        if o.member_id:
            by_member.setdefault(o.member_id, []).append(o)
    for rows in by_member.values():
        if len({o.object_id for o in rows}) > 1 and any(mine(o.recorded_by) for o in rows):
            rows = sorted(rows, key=lambda o: (not mine(o.recorded_by), o.created_at))
            first = rows[0]
            names = "・".join(dict.fromkeys(o.object_name or "（名前なし）" for o in rows))
            out.append(Finding(TWICE, f"同じ個体を {len({o.object_id for o in rows})} つの対象物（{names}）としてこの画像で記録",
                               tuple(o.id for o in rows), first.lon, first.lat))


def _overlaps(settings: CheckSettings, own: list, others: list, out: list) -> None:
    """Things recorded where another's of the same class are (同じ対象物を 2 人で記録?)."""
    for o in own:
        if o.unseen or not o.present:
            continue
        for x in others:
            if x.object_id == o.object_id or x.unseen or not x.present or not _alike(o.kind, x.kind):
                continue
            d = get_distance((o.lon, o.lat), (x.lon, x.lat))
            if d <= settings.near_m:
                out.append(Finding(OVERLAP, f"{o.object_name or '（名前なし）'} が {x.recorded_by or '（名前なし）'} さんの "
                                            f"{x.object_name or '（名前なし）'} と {d:.0f} m（同じ対象物を 2 人で記録?）",
                                   (o.id, x.id), o.lon, o.lat))
                break


def _unhandled(carried: Optional[Sequence[CarryOver]], settings: CheckSettings, shared: bool, matches: Sequence[AiMatch],
               own: list, others: list, result: CheckResult, out: list) -> None:
    """The things of the images before that no record here says anything of; those the AI settles apart."""
    if carried is None:
        if settings.on(UNHANDLED):
            result.skipped.append("前の画像の対象物（画像が未表示）")
    else:
        own_roots = {_root(o.kind) for o in own}
        their_roots = {_root(o.kind) for o in others} - own_roots
        settled = {m.object_id: m for m in matches}
        for c in carried:
            s = c.source
            if shared and _root(s.kind) in their_roots:
                continue
            left = Finding(UNHANDLED, f"{s.object_name or '（名前なし）'}（{s.kind or '種別なし'}）が継続・消失・不可のどれにも該当なし",
                           (s.id,), s.lon, s.lat) if settings.on(UNHANDLED) and c.side == "before" else None
            if s.object_id in settled:
                result.matches.append(replace(settled[s.object_id], left=left))
            elif left is not None:
                out.append(left)
        result.matches.sort(key=lambda m: m.score)


def _impossible_moves(taxonomy: Sequence[Any], settings: CheckSettings, spec_fields: Sequence[SpecField], alive: list,
                      own: list, out: list) -> None:
    """Records too far from the last (or next) of the same individual for its top speed."""
    judged = [o for o in own if compared(o)]
    tops = top_speeds(list(taxonomy), {o.member_id for o in judged}, spec_fields, settings.speed_fields) if judged else {}
    said: set[frozenset] = set()
    for o in judged:
        # Two records of it in this image: 同じ対象物を 2 回 says so (unless it is off).
        for move in moves_of(o, alive, tops.get(o.member_id), settings.speed_margin, settings.place_m,
                             same_image=not settings.on(TWICE)):
            pair = frozenset((o.id, move.other.id))
            if pair in said:
                continue
            said.add(pair)
            out.append(Finding(IMPOSSIBLE_MOVE, move_text(move), (o.id, move.other.id), o.lon, o.lat))


def check_image(image_id: str, image_name: str, records: Iterable[Observation], mine: Callable[[str], bool], *,
                carried: Optional[Sequence[CarryOver]] = None, taxonomy: Sequence[Any] = (),
                settings: CheckSettings = CheckSettings(), shared: bool = True,
                spec_fields: Sequence[SpecField] = (), matches: Sequence[AiMatch] = ()) -> CheckResult:
    """
    The 点検 of one's work on an image. `records`: those read (any image; the
    image's are picked, and ありえない移動 looks at the others of the same
    individuals); `mine(name)`: whether a 記録者 is oneself; `carried`: what
    may still be there (book.carried_for), None when the image is not open
    (that check is skipped); `shared`: 協業 (others' 大分類 left alone);
    `spec_fields`: the whole classification's 諸元の項目 (the unit of a top
    speed, when its value says none); `matches`: the things of `carried` the
    AI's results settle.
    """
    alive = living(records)
    here = [o for o in alive if o.image_id == image_id]
    own = [o for o in here if mine(o.recorded_by)]
    others = [o for o in here if not mine(o.recorded_by)]
    result = CheckResult(image_id, image_name, own_records=len(own))
    out = result.findings

    if settings.on(TWICE):
        _twice(mine, here, out)

    if settings.on(OVERLAP) and others:
        _overlaps(settings, own, others, out)

    _unhandled(carried, settings, shared, matches, own, others, result, out)

    if settings.on(UNKNOWN_KIND) and taxonomy:
        items = list(taxonomy)
        for o in own:
            if not path_of(o.kind) or find(items, path_of(o.kind)) is None:
                out.append(Finding(UNKNOWN_KIND, f"{o.object_name or '（名前なし）'} の" + (
                    f"種別「{o.kind}」が分類体系になし" if path_of(o.kind) else "分類が未選択"), (o.id,), o.lon, o.lat))

    if settings.on(READ_CONFLICT):
        for o in own:
            if conflicts_with(o.read_kind, o.kind, taxonomy):
                out.append(Finding(READ_CONFLICT, f"{o.object_name or '（名前なし）'} の種別「{o.kind}」（同定）が判読「{o.read_kind}」と系統が違う",
                                   (o.id,), o.lon, o.lat))

    if settings.on(IMPOSSIBLE_MOVE):
        _impossible_moves(taxonomy, settings, spec_fields, alive, own, out)
    return result
