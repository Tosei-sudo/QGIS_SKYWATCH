"""
AI 検出の精度評価 (tsudo 2026-12-16: 「AI結果と観測記録から precision・recall・F1
を計算したい。外部データの検証もしたいので IoU と正解レイヤー・検出レイヤー・
クラス整合フラグのパラメーターを持つツール」, then 「PR カーブも出せる？確信度
フィールドを選ぶパラメーターに」): the arithmetic, without QGIS.

The detections are matched one to one with the right answers (正解) as COCO
does: the most sure detection first, each to the right answer not yet taken
that overlaps it best (the QGIS side finds the pairs that overlap enough:
IoU at least the threshold, a point inside the other's polygon, two points
near). With クラス整合 only a pair whose classes agree (the same, or one
above the other in the classification: AI 「船舶」 and a record 「船舶 >
貨物船」) is a match.

A matched detection is 正検出 (TP), one not matched 誤検出 (FP), a right
answer not matched 見落とし (FN); 適合率 = TP / 検出, 再現率 = TP / 正解, F1
their harmonic mean. The PR curve: those at each score taken as the least
(every detection's score a step), and AP the area under its precision
envelope (all points, as VOC 2010 and later).
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional, Sequence

from ..obs.api import path_of

#: The judgements (判定) of a detection and of a right answer.
TP, FP, FN = "正検出", "誤検出", "見落とし"
#: Short codes of the three (the layers' `result`, their colours).
CODES = {TP: "TP", FP: "FP", FN: "FN"}
#: Why a detection was not a match when something did overlap it, why a right answer was missed though a detection overlapped it.
DUPLICATE = "重複"
OTHER_CLASS = "クラス違い"
#: The row of the table that is every class.
ALL = "（全体）"
#: A class not given.
NO_CLASS = "（クラスなし）"


@dataclass
class Labelled:
    """A detection or a right answer: its class ('' none) and score (None: not given)."""
    cls: str = ""
    score: Optional[float] = None


@dataclass
class Overlap:
    """A detection and a right answer that lie on each other enough to be a match."""
    det: int
    truth: int
    #: Their IoU (0–1); None when one is a point (inside the other's polygon, or two points near).
    iou: Optional[float] = None
    #: m between their places (to choose between pairs without an IoU).
    distance: float = 0.0

    def rank(self) -> tuple:
        """The better pair first: by IoU, then the pairs of a point by distance."""
        return (0, -self.iou, self.distance) if self.iou is not None else (1, 0.0, self.distance)


@dataclass
class Judged:
    """What one detection or right answer was judged."""
    #: TP / FP for a detection, TP / FN for a right answer.
    judgement: str
    #: Why not a match though something overlapped (DUPLICATE, OTHER_CLASS), '' otherwise.
    why: str = ""
    #: The index of the item of the other side it was matched with (or, with `why`, the one that overlapped it); None none.
    other: Optional[int] = None
    iou: Optional[float] = None

    @property
    def text(self) -> str:
        return f"{self.judgement}（{self.why}）" if self.why else self.judgement

    @property
    def code(self) -> str:
        return CODES[self.judgement]


def ratio(a: int, b: int) -> Optional[float]:
    return a / b if b else None


def f1_of(precision: Optional[float], recall: Optional[float]) -> Optional[float]:
    if precision is None or recall is None:
        return None
    return 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)


@dataclass
class Counts:
    """The numbers of a class (or of all)."""
    truths: int = 0
    detections: int = 0
    #: Detections matched.
    tp: int = 0
    #: Right answers found (the same as tp: a matched detection is counted under its right answer's class).
    found: int = 0
    ious: list = field(default_factory=list)
    #: Average precision (the PR curve's area), None without scores or right answers.
    ap: Optional[float] = None

    @property
    def fp(self) -> int:
        return self.detections - self.tp

    @property
    def fn(self) -> int:
        return self.truths - self.found

    @property
    def precision(self) -> Optional[float]:
        return ratio(self.tp, self.detections)

    @property
    def recall(self) -> Optional[float]:
        return ratio(self.found, self.truths)

    @property
    def f1(self) -> Optional[float]:
        return f1_of(self.precision, self.recall)

    @property
    def mean_iou(self) -> Optional[float]:
        return sum(self.ious) / len(self.ious) if self.ious else None


@dataclass
class PrPoint:
    """One step of the PR curve: the detections with a score of at least `score`."""
    score: float
    detections: int
    tp: int
    found: int
    truths: int

    @property
    def fp(self) -> int:
        return self.detections - self.tp

    @property
    def fn(self) -> int:
        return self.truths - self.found

    @property
    def precision(self) -> Optional[float]:
        return ratio(self.tp, self.detections)

    @property
    def recall(self) -> Optional[float]:
        return ratio(self.found, self.truths)

    @property
    def f1(self) -> Optional[float]:
        return f1_of(self.precision, self.recall)


@dataclass
class Evaluation:
    detections: list[Judged]
    truths: list[Judged]
    total: Counts
    #: By class (a matched detection under its right answer's class, det_label), in order of the most right answers.
    by_class: dict[str, Counts]
    #: The PR curve of all (most sure first), and of each class; empty without scores.
    curve: list[PrPoint] = field(default_factory=list)
    curves: dict[str, list[PrPoint]] = field(default_factory=dict)
    #: Detections without a score (left out of the curves).
    unscored: int = 0

    @property
    def mean_ap(self) -> Optional[float]:
        """mAP: the mean of the classes' AP (the classes with right answers)."""
        aps = [c.ap for c in self.by_class.values() if c.ap is not None and c.truths]
        return sum(aps) / len(aps) if aps else None

    def best(self) -> Optional[PrPoint]:
        """The step of the curve where F1 is highest (the least score, the most found, on a tie)."""
        steps = [p for p in self.curve if p.f1 is not None]
        return max(steps, key=lambda p: (p.f1, -p.score)) if steps else None


def class_key(cls: str) -> list[str]:
    """A class as its path, capitals aside (`Ship` and `ship` agree)."""
    return [s.casefold() for s in path_of(cls)]


def classes_agree(a: str, b: str) -> bool:
    """
    Whether two classes agree (クラス整合): the same, or one above the other
    (`船舶` and `船舶 > 貨物船`); a class not given agrees with none.
    """
    pa, pb = class_key(a), class_key(b)
    if not pa or not pb:
        return False
    n = min(len(pa), len(pb))
    return pa[:n] == pb[:n]


def label_of(cls: str) -> str:
    """The class as the table writes it."""
    path = path_of(cls)
    return " > ".join(path) if path else NO_CLASS


def det_label(i: int, detections: Sequence[Labelled], truths: Sequence[Labelled], chosen: dict) -> str:
    """The class a detection is counted under: a matched one its right answer's (AI 「船舶」 found 「船舶 > 貨物船」), else its own."""
    p = chosen.get(i)
    return label_of(truths[p.truth].cls if p is not None else detections[i].cls)


def match(detections: Sequence[Labelled], truths: Sequence[Labelled], pairs: Iterable[Overlap], same_class: bool = True,
          agree: Callable[[str, str], bool] = classes_agree) -> Evaluation:
    """
    The detections matched with the right answers (`pairs`: the ones that lie
    on each other enough), the most sure detection first (a detection without
    a score after those with), each with the best pair not yet taken (and,
    `same_class`, whose classes agree).
    """
    by_det: dict[int, list[Overlap]] = {}
    by_truth: dict[int, list[Overlap]] = {}
    for p in pairs:
        by_det.setdefault(p.det, []).append(p)
        by_truth.setdefault(p.truth, []).append(p)
    for found in (*by_det.values(), *by_truth.values()):
        found.sort(key=Overlap.rank)
    order = sorted(range(len(detections)), key=lambda i: (detections[i].score is None, -(detections[i].score or 0.0), i))
    taken: dict[int, Overlap] = {}
    chosen: dict[int, Overlap] = {}

    def fits(p: Overlap) -> bool:
        return not same_class or agree(detections[p.det].cls, truths[p.truth].cls)

    for i in order:
        for p in by_det.get(i, ()):
            if p.truth not in taken and fits(p):
                taken[p.truth] = chosen[i] = p
                break
    judged_dets: list[Judged] = []
    for i in range(len(detections)):
        p = chosen.get(i)
        if p is not None:
            judged_dets.append(Judged(TP, other=p.truth, iou=p.iou))
            continue
        near = by_det.get(i, [])
        twin = next((q for q in near if fits(q)), None)
        if twin is not None:
            # Its right answer went to a surer detection of it.
            judged_dets.append(Judged(FP, DUPLICATE, twin.truth, twin.iou))
        elif near:
            judged_dets.append(Judged(FP, OTHER_CLASS, near[0].truth, near[0].iou))
        else:
            judged_dets.append(Judged(FP))
    judged_truths: list[Judged] = []
    for j in range(len(truths)):
        p = taken.get(j)
        if p is not None:
            judged_truths.append(Judged(TP, other=p.det, iou=p.iou))
            continue
        near = by_truth.get(j, [])
        judged_truths.append(Judged(FN, OTHER_CLASS, near[0].det, near[0].iou) if near else Judged(FN))
    return counted(judged_dets, judged_truths, detections, truths)


def counted(judged_dets: list[Judged], judged_truths: list[Judged], detections: Sequence[Labelled], truths: Sequence[Labelled]) -> Evaluation:
    """The numbers and curves (all and by class) of what was judged."""
    chosen = {i: Overlap(i, j.other, j.iou) for i, j in enumerate(judged_dets) if j.judgement == TP}
    taken = {p.truth: p for p in chosen.values()}
    total = Counts(truths=len(truths), detections=len(detections), tp=len(chosen), found=len(taken),
                   ious=[p.iou for p in chosen.values() if p.iou is not None])
    by_class: dict[str, Counts] = {}
    for j, t in enumerate(truths):
        c = by_class.setdefault(label_of(t.cls), Counts())
        c.truths += 1
        p = taken.get(j)
        if p is not None:
            c.found += 1
            if p.iou is not None:
                c.ious.append(p.iou)
    for i, d in enumerate(detections):
        c = by_class.setdefault(det_label(i, detections, truths, chosen), Counts())
        c.detections += 1
        c.tp += i in chosen
    by_class = dict(sorted(by_class.items(), key=lambda kv: (-kv[1].truths, -kv[1].detections, kv[0])))
    evaluation = Evaluation(judged_dets, judged_truths, total, by_class)
    add_curves(evaluation, detections, truths)
    return evaluation


def top_class(cls: str) -> str:
    """A class's 大分類 (`船舶 > 貨物船` → `船舶`); '' for none."""
    return next(iter(path_of(cls)), "")


def by_top_class(evaluation: Evaluation, detections: Sequence[Labelled], truths: Sequence[Labelled]) -> Evaluation:
    """
    The same judgements counted by 大分類 (「報告は大分類のみ」): nothing is
    matched again, so the numbers of all stay; the classes' rows, curves, AP
    (and mAP) are the 大分類's.
    """
    return counted(evaluation.detections, evaluation.truths, [Labelled(top_class(d.cls), d.score) for d in detections],
                   [Labelled(top_class(t.cls), t.score) for t in truths])


def pr_curve(detections: Sequence[tuple[float, bool]], found: Sequence[float], truths: int) -> list[PrPoint]:
    """
    The PR curve: `detections` (score, matched), `found` the scores of the
    detections that found right answers, of `truths` right answers; a step at
    each score (most sure first) where there is a detection.
    """
    scores = sorted(s for s, _hit in detections)
    hits = sorted(s for s, hit in detections if hit)
    got = sorted(found)
    return [PrPoint(s, _at_least(scores, s), _at_least(hits, s), _at_least(got, s), truths) for s in sorted(set(scores), reverse=True)]


def _at_least(ascending: list[float], s: float) -> int:
    """How many of a sorted list are at least `s`."""
    return len(ascending) - bisect_left(ascending, s)


def average_precision(curve: Sequence[PrPoint]) -> Optional[float]:
    """
    AP: the area under the curve's precision envelope (the best precision at
    that recall or more), over recall from 0 (all points); None without right answers.
    """
    if not curve or not curve[0].truths:
        return None
    steps = [(p.recall, p.precision) for p in curve if p.recall is not None and p.precision is not None]
    if not steps:
        return 0.0
    area, previous = 0.0, 0.0
    best_after = [0.0] * len(steps)
    best = 0.0
    for k in range(len(steps) - 1, -1, -1):
        best = max(best, steps[k][1])
        best_after[k] = best
    for (recall, _precision), envelope in zip(steps, best_after):
        if recall > previous:
            area += (recall - previous) * envelope
            previous = recall
    return area


def add_curves(evaluation: Evaluation, detections: Sequence[Labelled], truths: Sequence[Labelled]) -> None:
    """The PR curves (all and each class) and AP of an evaluation; none when no detection has a score."""
    scored = [(i, d) for i, d in enumerate(detections) if d.score is not None]
    evaluation.unscored = len(detections) - len(scored)
    if not scored:
        return
    dets = evaluation.detections
    chosen = {i: Overlap(i, j.other) for i, j in enumerate(dets) if j.judgement == TP}

    def found_scores(js: Iterable[int]) -> list[float]:
        out = []
        for j in js:
            t = evaluation.truths[j]
            if t.judgement == TP and t.other is not None and detections[t.other].score is not None:
                out.append(detections[t.other].score)
        return out

    evaluation.curve = pr_curve([(d.score, dets[i].judgement == TP) for i, d in scored], found_scores(range(len(truths))), len(truths))
    evaluation.total.ap = average_precision(evaluation.curve)
    for label, counts in evaluation.by_class.items():
        mine = [(d.score, dets[i].judgement == TP) for i, d in scored if det_label(i, detections, truths, chosen) == label]
        js = [j for j, t in enumerate(truths) if label_of(t.cls) == label]
        curve = pr_curve(mine, found_scores(js), len(js))
        evaluation.curves[label] = curve
        counts.ap = average_precision(curve) if mine else (0.0 if js else None)


def number_text(value: Optional[float], digits: int = 3) -> str:
    """`0.842`, 「—」 for a number not defined (nothing to divide by)."""
    return "—" if value is None else f"{value:.{digits}f}"


def summary(evaluation: Evaluation) -> str:
    """One line: 正解 120・検出 134 → 正検出 101・誤検出 33・見落とし 19 / 適合率 0.754・再現率 0.842・F1 0.795."""
    t = evaluation.total
    text = (f"正解 {t.truths:,}・検出 {t.detections:,} → {TP} {t.tp:,}・{FP} {t.fp:,}・{FN} {t.fn:,} / "
            f"適合率 {number_text(t.precision)}・再現率 {number_text(t.recall)}・F1 {number_text(t.f1)}")
    if t.mean_iou is not None:
        text += f"・平均 IoU {number_text(t.mean_iou)}"
    if t.ap is not None:
        text += f"・AP {number_text(t.ap)}"
    return text
