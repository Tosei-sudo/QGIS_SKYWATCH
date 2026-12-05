"""
点検 (tsudo 2026-12-05, 観測記録の品質保証): what one looks over in one's own
work on an image before its 担当 goes 完了 — 分担の「点検…」 and the gate
asked before recording on another image (ui/obs_check_dialog.py).

The checks read only the records and checked areas already read (nothing is
sent); each finding names the records it is about, so the window can show
them. What is not one's own is left alone (協業: someone else's 大分類 is
theirs to look over), except to say that one's record lies on someone
else's (the same thing recorded twice by two people).

- 同じモノを 2 回: one thing (OBJECT_ID) recorded more than once in the image.
- ほかの人の記録と重なる: one's record and someone else's of the same kind
  (or one under the other) within `near_m` of each other, as different
  things (tsudo: one's own close records are left alone; a car park is full
  of alike things side by side).
- 前の画像のモノが未処理: a thing of an earlier image not recorded in this
  one (継続・消失・不可) where it could be (its footprint); in 協業 only
  those of a 大分類 one works on here, or nobody does.
- 確認範囲がない: no 確認範囲 of one's own on the image (where one looked is
  not kept).
- 分類にない種別: a record of a kind not in the classification.
- 判読と矛盾: a record whose thing's kind (同定, rewritten later) is not its
  判読の種別 nor one above or below it (another branch: what was read and
  what was found out do not agree). Not said when the 判読の種別 is no
  longer in the classification (an old name).

`assignments.checks.off` (the settings file) leaves some checks out.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional, Sequence

from .flows import CarryOver, living
from .geo import get_distance
from .model import Observation
from .taxonomy import find, path_of, within

#: The checks (`assignments.checks.off` names them).
TWICE, OVERLAP, UNHANDLED, NO_AREA, UNKNOWN_KIND, READ_CONFLICT = "twice", "overlap", "unhandled", "noArea", "unknownKind", "readConflict"
CHECKS = (TWICE, OVERLAP, UNHANDLED, NO_AREA, UNKNOWN_KIND, READ_CONFLICT)
CHECK_LABELS = {
    TWICE: "同じモノを 2 回", OVERLAP: "ほかの人の記録と重なる", UNHANDLED: "前の画像のモノが未処理",
    NO_AREA: "確認範囲がない", UNKNOWN_KIND: "分類にない種別", READ_CONFLICT: "判読と矛盾",
}
#: Two records of the same kind by two people this close (m) are taken for one thing recorded twice.
NEAR_M = 10.0


@dataclass(frozen=True)
class CheckSettings:
    """`assignments.checks`: { "nearMeters": 10, "off": ["noArea", …] }."""
    near_m: float = NEAR_M
    off: tuple[str, ...] = ()

    def on(self, check: str) -> bool:
        return check not in self.off


def check_settings_of(value: Any, problems: list[str]) -> CheckSettings:
    if value is None:
        return CheckSettings()
    if not isinstance(value, dict):
        problems.append("assignments.checks は { \"nearMeters\", \"off\" } で指定")
        return CheckSettings()
    near = value.get("nearMeters", NEAR_M)
    if isinstance(near, bool) or not isinstance(near, (int, float)) or near < 0:
        problems.append("assignments.checks.nearMeters は 0 以上の数（m）で指定")
        near = NEAR_M
    off = value.get("off", [])
    if not isinstance(off, list) or any(x not in CHECKS for x in off):
        problems.append("assignments.checks.off は " + "・".join(f"\"{c}\"（{CHECK_LABELS[c]}）" for c in CHECKS) + " の配列で指定")
        off = [x for x in off if x in CHECKS] if isinstance(off, list) else []
    return CheckSettings(float(near), tuple(off))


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


@dataclass
class CheckResult:
    """What the 点検 of one image found."""
    image_id: str
    image_name: str
    findings: list[Finding] = field(default_factory=list)
    #: One's records (living) in the image, counted.
    own_records: int = 0
    #: The checks that could not be done (and why), e.g. the image not open for 前の画像のモノ.
    skipped: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.findings

    def summary(self) -> str:
        """A line for the 担当's record of the 完了 (which checks found what)."""
        if not self.findings:
            return "点検: 注意なし"
        counts: dict[str, int] = {}
        for f in self.findings:
            counts[f.label] = counts.get(f.label, 0) + 1
        return "点検: " + "、".join(f"{k} {n} 件" for k, n in counts.items())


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


def check_image(image_id: str, image_name: str, records: Iterable[Observation], mine: Callable[[str], bool], *,
                areas: Sequence[Any] = (), carried: Optional[Sequence[CarryOver]] = None, taxonomy: Sequence[Any] = (),
                settings: CheckSettings = CheckSettings(), shared: bool = True) -> CheckResult:
    """
    The 点検 of one's work on an image. `records`: those read (any image; the
    image's are picked); `mine(name)`: whether a 記録者 is oneself;
    `carried`: what may still be there (book.carried_for), None when the
    image is not open (that check is skipped); `shared`: 協業 (others'
    大分類 left alone).
    """
    here = [o for o in living(records) if o.image_id == image_id]
    own = [o for o in here if mine(o.recorded_by)]
    others = [o for o in here if not mine(o.recorded_by)]
    result = CheckResult(image_id, image_name, own_records=len(own))
    out = result.findings

    if settings.on(TWICE):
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

    if settings.on(OVERLAP) and others:
        for o in own:
            if o.unseen or not o.present:
                continue
            for x in others:
                if x.object_id == o.object_id or x.unseen or not x.present or not _alike(o.kind, x.kind):
                    continue
                d = get_distance((o.lon, o.lat), (x.lon, x.lat))
                if d <= settings.near_m:
                    out.append(Finding(OVERLAP, f"{o.object_name or '（名前なし）'} が {x.recorded_by or '（名前なし）'} さんの "
                                                f"{x.object_name or '（名前なし）'} と {d:.0f} m（同じモノを 2 人で記録?）",
                                       (o.id, x.id), o.lon, o.lat))
                    break

    if settings.on(UNHANDLED):
        if carried is None:
            result.skipped.append("前の画像のモノ（画像が開いていない）")
        else:
            own_roots = {_root(o.kind) for o in own}
            their_roots = {_root(o.kind) for o in others} - own_roots
            for c in carried:
                if c.side != "before":
                    continue
                if shared and _root(c.source.kind) in their_roots:
                    continue
                s = c.source
                out.append(Finding(UNHANDLED, f"{s.object_name or '（名前なし）'}（{s.kind or '種別なし'}）が継続・消失・不可のどれでもない",
                                   (s.id,), s.lon, s.lat))

    if settings.on(NO_AREA):
        own_areas = [a for a in areas if a.image_id == image_id and a.deleted_at is None and not a.unseen
                     and mine(getattr(a, "recorded_by", ""))]
        if not own_areas:
            out.append(Finding(NO_AREA, "確認範囲がない（どこまで見たかが残らない）"))

    if settings.on(UNKNOWN_KIND) and taxonomy:
        items = list(taxonomy)
        for o in own:
            if o.kind and find(items, path_of(o.kind)) is None:
                out.append(Finding(UNKNOWN_KIND, f"{o.object_name or '（名前なし）'} の種別「{o.kind}」が分類にない",
                                   (o.id,), o.lon, o.lat))

    if settings.on(READ_CONFLICT):
        for o in own:
            if conflicts_with(o.read_kind, o.kind, taxonomy):
                out.append(Finding(READ_CONFLICT, f"{o.object_name or '（名前なし）'} の種別「{o.kind}」（同定）が判読「{o.read_kind}」と系統が違う",
                                   (o.id,), o.lon, o.lat))
    return result
