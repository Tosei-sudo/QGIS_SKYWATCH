"""
AI 検出の精度評価: the arithmetic (core/ai/accuracy.py) — detections matched
one to one with the right answers, the most sure first (COCO), クラス整合 by
the classification's levels, the judgements and their reasons, the numbers
of all and of each class, the PR curve and AP; and the report (HTML).
"""
import pytest

from mikage.core.ai.accuracy import (
    ALL, average_precision, by_top_class, classes_agree, DUPLICATE, f1_of, FN, FP, label_of, Labelled, match, NO_CLASS, OTHER_CLASS, Overlap,
    pr_curve, PrPoint, summary, TP,
)
from mikage.core.ai.accuracy_report import CHART_MOST, chart_svg, drawn_classes, print_fit, report_html, ROW_STEPS


def test_classes_agree_by_the_classification():
    assert classes_agree("船舶", "船舶")
    assert classes_agree("船舶", "船舶 > 貨物船") and classes_agree("船舶 > 貨物船", "船舶")
    assert classes_agree("Ship", "ship") and classes_agree("船舶 › 貨物船", "船舶 > 貨物船")
    assert not classes_agree("船舶 > タンカー", "船舶 > 貨物船")
    assert not classes_agree("船舶", "航空機")
    assert not classes_agree("", "船舶") and not classes_agree("", "")
    assert label_of("") == NO_CLASS and label_of("船舶 ›貨物船") == "船舶 > 貨物船"


def test_the_surest_detection_takes_the_right_answer_and_the_other_is_a_duplicate():
    dets = [Labelled("船舶", 0.6), Labelled("船舶", 0.9)]
    truths = [Labelled("船舶")]
    e = match(dets, truths, [Overlap(0, 0, 0.9), Overlap(1, 0, 0.6)])
    # The surer one (0.9) is matched though the other overlaps more.
    assert [d.judgement for d in e.detections] == [FP, TP]
    assert e.detections[0].why == DUPLICATE and e.detections[0].text == "誤検出（重複）"
    assert e.truths[0].judgement == TP and e.truths[0].other == 1 and e.truths[0].iou == 0.6
    t = e.total
    assert (t.truths, t.detections, t.tp, t.fp, t.fn) == (1, 2, 1, 1, 0)
    assert t.precision == 0.5 and t.recall == 1.0 and t.f1 == pytest.approx(2 / 3)


def test_each_detection_takes_the_best_right_answer_not_yet_taken():
    dets = [Labelled("a", 0.9), Labelled("a", 0.8)]
    truths = [Labelled("a"), Labelled("a")]
    # Detection 0 overlaps both, right answer 1 best; detection 1 only right answer 1.
    e = match(dets, truths, [Overlap(0, 0, 0.6), Overlap(0, 1, 0.8), Overlap(1, 1, 0.7)])
    assert [(d.judgement, d.other) for d in e.detections] == [(TP, 1), (FP, 1)]
    assert [t.judgement for t in e.truths] == [FN, TP]


def test_class_agreement_on_and_off():
    dets = [Labelled("航空機", 0.9)]
    truths = [Labelled("船舶")]
    on = match(dets, truths, [Overlap(0, 0, 0.8)], same_class=True)
    assert on.detections[0].text == "誤検出（クラス違い）" and on.truths[0].text == "見落とし（クラス違い）"
    assert on.detections[0].other == 0 and on.truths[0].other == 0
    off = match(dets, truths, [Overlap(0, 0, 0.8)], same_class=False)
    assert off.detections[0].judgement == TP and off.truths[0].judgement == TP
    # A detection of a class above the record's is a match (AI 「船舶」, record 「船舶 > 貨物船」).
    up = match([Labelled("船舶", 0.9)], [Labelled("船舶 > 貨物船")], [Overlap(0, 0, 0.8)])
    assert up.total.tp == 1


def test_points_pairs_come_after_iou_pairs_and_by_distance():
    dets = [Labelled("a", 0.9)]
    truths = [Labelled("a"), Labelled("a"), Labelled("a")]
    e = match(dets, truths, [Overlap(0, 0, None, 5.0), Overlap(0, 1, None, 1.0), Overlap(0, 2, 0.55, 9.0)])
    assert e.detections[0].other == 2
    e = match(dets, truths[:2], [Overlap(0, 0, None, 5.0), Overlap(0, 1, None, 1.0)])
    assert e.detections[0].other == 1 and e.detections[0].iou is None
    assert e.total.mean_iou is None


def test_detections_without_a_score_go_last():
    dets = [Labelled("a"), Labelled("a", 0.1)]
    e = match(dets, [Labelled("a")], [Overlap(0, 0, 0.9), Overlap(1, 0, 0.5)])
    assert [d.judgement for d in e.detections] == [FP, TP]
    assert e.unscored == 1
    # The curve has the scored one only.
    assert [(p.score, p.detections) for p in e.curve] == [(0.1, 1)]


def test_by_class_a_matched_detection_counts_under_its_right_answers_class():
    dets = [Labelled("船舶", 0.9), Labelled("船舶", 0.5), Labelled("航空機", 0.7)]
    truths = [Labelled("船舶 > 貨物船"), Labelled("航空機"), Labelled("車両")]
    e = match(dets, truths, [Overlap(0, 0, 0.7), Overlap(2, 1, 0.6)])
    rows = {k: (c.truths, c.detections, c.tp, c.fp, c.fn) for k, c in e.by_class.items()}
    assert rows == {"船舶 > 貨物船": (1, 1, 1, 0, 0), "航空機": (1, 1, 1, 0, 0), "車両": (1, 0, 0, 0, 1), "船舶": (0, 1, 0, 1, 0)}
    assert sum(c.tp for c in e.by_class.values()) == e.total.tp
    assert sum(c.detections for c in e.by_class.values()) == e.total.detections
    assert e.by_class["車両"].precision is None and e.by_class["車両"].recall == 0.0 and e.by_class["車両"].f1 is None
    assert e.by_class["車両"].ap == 0.0 and e.by_class["船舶"].ap is None


def test_pr_curve_steps_and_average_precision():
    # Scores 0.9 hit, 0.8 miss, 0.7 hit, 0.6 hit; 4 right answers.
    curve = pr_curve([(0.9, True), (0.8, False), (0.7, True), (0.6, True)], [0.9, 0.7, 0.6], 4)
    assert [(p.score, p.detections, p.tp, p.found) for p in curve] == [(0.9, 1, 1, 1), (0.8, 2, 1, 1), (0.7, 3, 2, 2), (0.6, 4, 3, 3)]
    assert [p.precision for p in curve] == [1.0, 0.5, pytest.approx(2 / 3), 0.75]
    assert [p.recall for p in curve] == [0.25, 0.25, 0.5, 0.75]
    # Envelope: 1.0 to recall 0.25, then 0.75 (the best at that recall or more) to 0.5 and 0.75.
    assert average_precision(curve) == pytest.approx(0.25 * 1.0 + 0.25 * 0.75 + 0.25 * 0.75)
    # Equal scores are one step.
    tied = pr_curve([(0.5, True), (0.5, False)], [0.5], 1)
    assert [(p.detections, p.tp) for p in tied] == [(2, 1)]
    assert average_precision([]) is None
    assert average_precision([PrPoint(0.5, 1, 0, 0, 0)]) is None


def test_evaluation_curve_best_f1_and_map():
    dets = [Labelled("a", 0.9), Labelled("a", 0.8), Labelled("b", 0.7), Labelled("a", 0.2)]
    truths = [Labelled("a"), Labelled("b"), Labelled("a")]
    e = match(dets, truths, [Overlap(0, 0, 0.8), Overlap(2, 1, 0.7), Overlap(3, 2, 0.6)])
    assert e.total.ap is not None and 0 < e.total.ap <= 1
    best = e.best()
    assert best.f1 == max(p.f1 for p in e.curve if p.f1 is not None)
    assert e.mean_ap == pytest.approx((e.by_class["a"].ap + e.by_class["b"].ap) / 2)
    text = summary(e)
    assert text.startswith("正解 3・検出 4 → 正検出 3・誤検出 1・見落とし 0 / 適合率 0.750・再現率 1.000")
    assert "AP" in text


def test_numbers_not_defined():
    e = match([], [Labelled("a")], [])
    assert e.total.precision is None and e.total.recall == 0.0 and e.total.f1 is None
    assert e.curve == [] and e.best() is None
    assert f1_of(0.0, 0.0) == 0.0


def test_the_report_has_the_numbers_the_conditions_and_the_curve():
    dets = [Labelled("船舶", 0.9), Labelled("航空機", 0.4), Labelled("船舶", 0.3)]
    truths = [Labelled("船舶"), Labelled("航空機"), Labelled("<b>危険</b>")]
    e = match(dets, truths, [Overlap(0, 0, 0.8), Overlap(1, 1, 0.6)])
    html = report_html(e, [("検出レイヤー", "物体検出 <テスト>"), ("IoU のしきい値", "0.5")], ["不可範囲の中の検出 2 件は対象外"])
    assert html.startswith("<!DOCTYPE html>") and "<script" not in html and "http" not in html.replace('xmlns="http://www.w3.org/2000/svg"', "")
    # Names escaped (a class `<b>危険</b>` reads as the path `<b` > `危険</b` > …).
    assert "物体検出 &lt;テスト&gt;" in html and "&lt;b" in html and "<b>" not in html and "危険</b" not in html
    assert f"<td>{ALL}</td>" in html and "<svg" in html and "F1 最大" in html
    assert "PR カーブの値（全体、" in html and "不可範囲の中の検出 2 件は対象外" in html
    assert drawn_classes(e) == ["船舶", "航空機"]
    # Without scores: no curve, said so.
    plain = match([Labelled("船舶")], [Labelled("船舶")], [Overlap(0, 0, 0.9)])
    assert chart_svg(plain) == ""
    assert "PR カーブなし" in report_html(plain, [])


def test_the_chart_draws_at_most_eight_classes():
    classes = [f"c{k}" for k in range(10)]
    dets = [Labelled(c, 0.5 + k / 100) for k, c in enumerate(classes)]
    truths = [Labelled(c) for c in classes]
    e = match(dets, truths, [Overlap(k, k, 0.9) for k in range(10)])
    assert len(drawn_classes(e)) == 8
    svg = chart_svg(e)
    # Each class one step: dots.
    assert svg.count('fill="var(--series-') == 8 and 'stroke="var(--series-' not in svg
    # Two steps: a line.
    dets = [Labelled("a", 0.9), Labelled("a", 0.5)]
    e = match(dets, [Labelled("a"), Labelled("a")], [Overlap(0, 0, 0.9), Overlap(1, 1, 0.9)])
    assert chart_svg(e).count('stroke="var(--series-1)"') == 1


def test_the_printed_report_is_one_a4_sheet_while_the_classes_go_on_it():
    conditions = [("検出レイヤー", "物体検出"), ("正解", "観測記録（共有）"), ("IoU のしきい値", "0.5"), ("クラス整合", "オン")]
    notes = ["不可範囲の中の検出 6 件は対象外", "検出のない画像の正解 14 件は対象外"]

    def fit(n, name="船舶 > 貨物船", notes=notes, chart=True):
        return print_fit([name] * n, conditions, notes, chart)

    # Few classes: the rows and the chart at their largest. More: both smaller, still one sheet, never below the least.
    assert fit(5) == fit(1) and (fit(5).row, fit(5).chart, fit(5).one_sheet) == (ROW_STEPS[0][0], CHART_MOST, True)
    fits = [fit(n) for n in range(1, 60)]
    assert fits[24].one_sheet and fits[24].row < ROW_STEPS[0][0]
    assert all(f.chart >= dict(ROW_STEPS)[f.row] for f in fits if f.one_sheet)
    assert [f.row for f in fits] == sorted((f.row for f in fits), reverse=True)
    # Too many for one sheet: the table runs on, the chart at its largest after it.
    assert not fits[-1].one_sheet and fits[-1].chart == CHART_MOST
    # Names of two lines, more notes take room; without a curve there is more.
    most = max(n for n in range(1, 60) if fit(n).one_sheet)
    assert not fit(most, "船舶 > 軍艦 > 駆逐艦 > アーレイ・バーク級フライト IIA（後期型）").one_sheet
    assert not fit(most, notes=notes * 4).one_sheet and fit(most + 10, chart=False).one_sheet


def test_the_report_says_its_printed_sizes():
    e = match([Labelled("船舶", 0.9)], [Labelled("船舶")], [Overlap(0, 0, 0.8)])
    html = report_html(e, [("IoU のしきい値", "0.5")])
    fit = print_fit(["船舶"], [("IoU のしきい値", "0.5")], [], True)
    assert "@page{size:A4 portrait;margin:10mm 15mm}" in html and "@media print{" in html
    assert f"--print-row:{fit.row}mm" in html and f"--print-chart:{fit.chart}mm" in html
    # Dark only on the screen: on paper the text stays black.
    assert "@media screen and (prefers-color-scheme: dark)" in html and "@media (prefers-color-scheme: dark)" not in html


def test_counted_by_the_top_class_without_judging_again():
    dets = [Labelled("船舶 > 貨物船", 0.9), Labelled("船舶 > タンカー", 0.8), Labelled("船舶", 0.7), Labelled("航空機 > 旅客機", 0.6),
            Labelled("", 0.5)]
    truths = [Labelled("船舶 > 貨物船"), Labelled("船舶 > 貨物船"), Labelled("船舶 > タンカー"), Labelled("航空機"), Labelled("車両 > バス")]
    # Detection 1 is on a 貨物船 (another class of the same 大分類), the rest on their own.
    e = match(dets, truths, [Overlap(0, 0, 0.9), Overlap(1, 1, 0.8), Overlap(2, 2, 0.7), Overlap(3, 3, 0.6)])
    top = by_top_class(e, dets, truths)
    assert list(top.by_class) == ["船舶", "航空機", "車両", NO_CLASS] and drawn_classes(top) == ["船舶", "航空機"]
    ships = top.by_class["船舶"]
    # Mistaken for another ship: still 誤検出 and 見落とし (the judgements are as they were).
    assert (ships.truths, ships.detections, ships.tp, ships.fp, ships.fn) == (3, 3, 2, 1, 1)
    assert ships.mean_iou == pytest.approx(0.8)
    # All of the counts are the detailed ones', the curve and AP too.
    assert top.detections == e.detections and top.truths == e.truths and top.total == e.total and top.curve == e.curve
    for name in ("truths", "detections", "tp", "found"):
        assert sum(getattr(c, name) for c in top.by_class.values()) == getattr(e.total, name)
    assert top.mean_ap == pytest.approx(sum(top.by_class[k].ap for k in ("船舶", "航空機", "車両")) / 3)
    # クラス整合 off: a ship found by an aircraft's detection is counted under 船舶.
    d, t = [Labelled("航空機 > 旅客機", 0.9)], [Labelled("船舶 > 貨物船")]
    off = by_top_class(match(d, t, [Overlap(0, 0, 0.8)], same_class=False), d, t)
    assert list(off.by_class) == ["船舶"] and off.by_class["船舶"].tp == 1


def test_the_report_by_the_top_class():
    dets, truths = [Labelled("船舶 > 貨物船", 0.9)], [Labelled("船舶 > 貨物船")]
    e = match(dets, truths, [Overlap(0, 0, 0.8)])
    html = report_html(by_top_class(e, dets, truths), [], level="大分類")
    assert "<h2>大分類ごと</h2>" in html and "<th>大分類</th>" in html and "<td>船舶</td>" in html and "貨物船" not in html
    assert "<h2>クラスごと</h2>" in report_html(e, []) and "<td>船舶 &gt; 貨物船</td>" in report_html(e, [])
