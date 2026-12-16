"""
AI 検出の精度評価's report: one HTML file (no script, nothing outside it) with
the conditions, the numbers of all and of each class, and the PR curve drawn
as SVG (all, and the classes with the most right answers, up to eight; the
step where F1 is highest marked), with the curve's values as a table below.
Processing's 結果ビューア opens it.
"""
from __future__ import annotations

from html import escape
from typing import Sequence

from .accuracy import ALL, Counts, Evaluation, FN, FP, number_text, PrPoint, TP

#: The plot's size (px) and margins.
WIDTH, HEIGHT = 640, 420
LEFT, RIGHT, TOP, BOTTOM = 56, 20, 16, 48
#: The classes drawn beside all (categorical slots in fixed order, the reference palette's light and dark steps).
SERIES = (("#257de0", "#338ced"), ("#f47230", "#e76624"), ("#00b894", "#00a888"), ("#f2a600", "#d28e05"),
          ("#ee7fac", "#e24d8b"), ("#008a17", "#0aac23"), ("#6a4ce2", "#9887ef"), ("#ec4647", "#eb6263"))
#: Rows of the curve's table at most (more: evenly picked, the first and the last kept).
TABLE_ROWS = 400

STYLE = """
.viz-root{color-scheme:light;--surface-1:#ffffff;--surface-2:#f6f6f6;--text-primary:#191919;--text-secondary:#666666;--grid:#e5e5e5;--axis:#9c9c9c;%(light)s}
@media (prefers-color-scheme: dark){.viz-root{color-scheme:dark;--surface-1:#191919;--surface-2:#232323;--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#333333;--axis:#666666;%(dark)s}}
body{margin:0;background:var(--surface-1);color:var(--text-primary);font-family:"Yu Gothic UI","Meiryo",sans-serif;font-size:14px}
main{max-width:920px;margin:0 auto;padding:20px 24px 40px}
h1{font-size:20px;margin:0 0 4px}
h2{font-size:16px;margin:28px 0 8px}
.sub{color:var(--text-secondary);margin:0 0 16px}
.tiles{display:flex;gap:12px;flex-wrap:wrap;margin:12px 0 4px}
.tile{background:var(--surface-2);border-radius:8px;padding:10px 16px;min-width:120px}
.tile .label{color:var(--text-secondary);font-size:12px}
.tile .value{font-size:26px;font-variant-numeric:tabular-nums}
.counts{color:var(--text-secondary);margin:6px 0 0}
table{border-collapse:collapse;font-variant-numeric:tabular-nums;width:100%%}
th,td{padding:4px 8px;border-bottom:1px solid var(--grid);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left;white-space:normal}
th{color:var(--text-secondary);font-weight:normal}
tr.all td{font-weight:bold}
dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 16px;margin:0}
dt{color:var(--text-secondary)}
dd{margin:0}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;margin:0 0 6px;font-size:13px}
.legend span{display:inline-flex;align-items:center;gap:6px}
.legend i{display:inline-block;width:16px;height:0;border-top:2px solid}
.legend i.all{border-top-width:3px}
svg text{fill:var(--text-secondary);font-size:12px}
svg .note{fill:var(--text-primary);paint-order:stroke;stroke:var(--surface-1);stroke-width:4px;stroke-linejoin:round}
details{margin-top:12px}
summary{cursor:pointer;color:var(--text-secondary)}
.notes{color:var(--text-secondary);font-size:13px}
"""


def _x(recall: float) -> float:
    return LEFT + recall * (WIDTH - LEFT - RIGHT)


def _y(precision: float) -> float:
    return TOP + (1 - precision) * (HEIGHT - TOP - BOTTOM)


def _points(curve: Sequence[PrPoint]) -> list[tuple[float, float, PrPoint]]:
    return [(p.recall, p.precision, p) for p in curve if p.recall is not None and p.precision is not None]


def _path(curve: Sequence[PrPoint]) -> str:
    pts = _points(curve)
    return " ".join(f"{'M' if k == 0 else 'L'}{_x(r):.1f},{_y(p):.1f}" for k, (r, p, _s) in enumerate(pts))


def _tip(name: str, p: PrPoint) -> str:
    return (f"{name}: 確信度 {p.score:.3f} 以上 / 検出 {p.detections:,}・{TP} {p.tp:,}・{FP} {p.fp:,}・{FN} {p.fn:,} / "
            f"適合率 {number_text(p.precision)}・再現率 {number_text(p.recall)}・F1 {number_text(p.f1)}")


def drawn_classes(evaluation: Evaluation) -> list[str]:
    """The classes drawn: those with right answers and a curve, the most right answers first, up to eight."""
    return [label for label, c in evaluation.by_class.items() if c.truths and _points(evaluation.curves.get(label, []))][:len(SERIES)]


def chart_svg(evaluation: Evaluation) -> str:
    """The PR curve as SVG ('' without a curve)."""
    if not _points(evaluation.curve):
        return ""
    parts = [f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" width="100%" role="img" aria-label="PR カーブ（横: 再現率、縦: 適合率）">']
    for k in range(6):
        v = k / 5
        parts.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{_y(v):.1f}" y2="{_y(v):.1f}" stroke="var(--grid)" stroke-width="1"/>')
        parts.append(f'<line y1="{TOP}" y2="{HEIGHT - BOTTOM}" x1="{_x(v):.1f}" x2="{_x(v):.1f}" stroke="var(--grid)" stroke-width="1"/>')
        parts.append(f'<text x="{LEFT - 8}" y="{_y(v) + 4:.1f}" text-anchor="end">{v:.1f}</text>')
        parts.append(f'<text x="{_x(v):.1f}" y="{HEIGHT - BOTTOM + 18}" text-anchor="middle">{v:.1f}</text>')
    parts.append(f'<line x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{HEIGHT - BOTTOM}" y2="{HEIGHT - BOTTOM}" stroke="var(--axis)" stroke-width="1"/>')
    parts.append(f'<line x1="{LEFT}" x2="{LEFT}" y1="{TOP}" y2="{HEIGHT - BOTTOM}" stroke="var(--axis)" stroke-width="1"/>')
    parts.append(f'<text x="{(LEFT + WIDTH - RIGHT) / 2:.0f}" y="{HEIGHT - 10}" text-anchor="middle">再現率</text>')
    parts.append(f'<text transform="translate(16 {(TOP + HEIGHT - BOTTOM) / 2:.0f}) rotate(-90)" text-anchor="middle">適合率</text>')
    for n, label in enumerate(drawn_classes(evaluation)):
        c = evaluation.by_class[label]
        tip = f"<title>{escape(label)}: AP {number_text(c.ap)}</title>"
        points = _points(evaluation.curves[label])
        if len(points) == 1:
            # One step (one detection, or one score): a dot, a line of one point not drawn.
            r, p, _step = points[0]
            parts.append(f'<circle cx="{_x(r):.1f}" cy="{_y(p):.1f}" r="4" fill="var(--series-{n + 1})" stroke="var(--surface-1)" '
                         f'stroke-width="2">{tip}</circle>')
            continue
        parts.append(f'<path d="{_path(evaluation.curves[label])}" fill="none" stroke="var(--series-{n + 1})" stroke-width="2" '
                     f'stroke-linejoin="round">{tip}</path>')
    parts.append(f'<path d="{_path(evaluation.curve)}" fill="none" stroke="var(--text-primary)" stroke-width="3" stroke-linejoin="round">'
                 f'<title>全体: AP {number_text(evaluation.total.ap)}</title></path>')
    # Hover: each step of all (evenly picked when many), a target larger than the line.
    for r, p, step in _sampled(_points(evaluation.curve), 300):
        parts.append(f'<circle cx="{_x(r):.1f}" cy="{_y(p):.1f}" r="6" fill="transparent"><title>{escape(_tip("全体", step))}</title></circle>')
    best = evaluation.best()
    if best is not None and best.recall is not None and best.precision is not None:
        x, y = _x(best.recall), _y(best.precision)
        parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="var(--text-primary)" stroke="var(--surface-1)" stroke-width="2">'
                     f'<title>{escape(_tip("F1 最大", best))}</title></circle>')
        anchor, dx = ("end", -10) if best.recall > 0.6 else ("start", 10)
        dy = 22 if best.precision > 0.3 else -12
        parts.append(f'<text class="note" x="{x + dx:.1f}" y="{y + dy:.1f}" text-anchor="{anchor}">'
                     f'F1 最大 {number_text(best.f1)}（確信度 {best.score:.3f} 以上）</text>')
    parts.append("</svg>")
    return "".join(parts)


def _sampled(rows: list, most: int) -> list:
    if len(rows) <= most:
        return rows
    step = (len(rows) - 1) / (most - 1)
    return [rows[round(k * step)] for k in range(most)]


def _row(label: str, c: Counts, css: str = "") -> str:
    cells = [escape(label), f"{c.truths:,}", f"{c.detections:,}", f"{c.tp:,}", f"{c.fp:,}", f"{c.fn:,}",
             number_text(c.precision), number_text(c.recall), number_text(c.f1), number_text(c.mean_iou), number_text(c.ap)]
    cls = f' class="{css}"' if css else ""
    return f"<tr{cls}>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>"


def _legend(evaluation: Evaluation) -> str:
    items = [f'<span><i class="all" style="border-color:var(--text-primary)"></i>全体（AP {number_text(evaluation.total.ap)}）</span>']
    for n, label in enumerate(drawn_classes(evaluation)):
        items.append(f'<span><i style="border-color:var(--series-{n + 1})"></i>{escape(label)}（AP {number_text(evaluation.by_class[label].ap)}）</span>')
    return '<div class="legend">' + "".join(items) + "</div>"


def report_html(evaluation: Evaluation, conditions: Sequence[tuple[str, str]], notes: Sequence[str] = (),
                title: str = "AI 検出の精度評価") -> str:
    """The report: `conditions` (name, value) as given, `notes` the log's lines worth keeping."""
    t = evaluation.total
    light = "".join(f"--series-{n + 1}:{a};" for n, (a, _b) in enumerate(SERIES))
    dark = "".join(f"--series-{n + 1}:{b};" for n, (_a, b) in enumerate(SERIES))
    out = ["<!DOCTYPE html>", '<html lang="ja"><head><meta charset="utf-8">', f"<title>{escape(title)}</title>",
           "<style>" + STYLE % {"light": light, "dark": dark} + "</style></head>", '<body class="viz-root"><main>',
           f"<h1>{escape(title)}</h1>"]
    out.append('<div class="tiles">' + "".join(
        f'<div class="tile"><div class="label">{name}</div><div class="value">{number_text(value)}</div></div>'
        for name, value in (("適合率", t.precision), ("再現率", t.recall), ("F1", t.f1), ("AP", t.ap))) + "</div>")
    out.append(f'<p class="counts">正解 {t.truths:,}・検出 {t.detections:,} → {TP} {t.tp:,}・{FP} {t.fp:,}・{FN} {t.fn:,}'
               + (f"・平均 IoU {number_text(t.mean_iou)}" if t.mean_iou is not None else "")
               + (f"・mAP {number_text(evaluation.mean_ap)}" if evaluation.mean_ap is not None else "") + "</p>")
    out.append("<h2>条件</h2><dl>" + "".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in conditions) + "</dl>")
    out.append("<h2>クラスごと</h2>")
    head = ["クラス", "正解", "検出", TP, FP, FN, "適合率", "再現率", "F1", "平均 IoU", "AP"]
    out.append("<table><thead><tr>" + "".join(f"<th>{h}</th>" for h in head) + "</tr></thead><tbody>")
    out.append(_row(ALL, t, "all"))
    out += [_row(label, c) for label, c in evaluation.by_class.items()]
    out.append("</tbody></table>")
    out.append("<h2>PR カーブ</h2>")
    svg = chart_svg(evaluation)
    if svg:
        best = evaluation.best()
        if best is not None:
            out.append(f'<p class="sub">F1 が最大になるのは確信度 {best.score:.3f} 以上（適合率 {number_text(best.precision)}・'
                       f"再現率 {number_text(best.recall)}・F1 {number_text(best.f1)}）</p>")
        out.append(_legend(evaluation))
        out.append(svg)
        rows = _sampled(list(evaluation.curve), TABLE_ROWS)
        out.append(f"<details><summary>PR カーブの値（全体、{len(evaluation.curve):,} 段"
                   + (f"から {len(rows):,} 段を表示" if len(rows) < len(evaluation.curve) else "") + "）</summary><table><thead><tr>"
                   + "".join(f"<th>{h}</th>" for h in ("確信度（以上）", "検出", TP, FP, FN, "適合率", "再現率", "F1")) + "</tr></thead><tbody>")
        out += ["<tr>" + "".join(f"<td>{v}</td>" for v in (f"{p.score:.3f}", f"{p.detections:,}", f"{p.tp:,}", f"{p.fp:,}", f"{p.fn:,}",
                                                          number_text(p.precision), number_text(p.recall), number_text(p.f1))) + "</tr>"
                for p in rows]
        out.append("</tbody></table></details>")
    else:
        out.append('<p class="sub">確信度のない検出のため PR カーブなし（確信度の列を指定）</p>')
    if notes:
        out.append('<h2>メモ</h2><ul class="notes">' + "".join(f"<li>{escape(n)}</li>" for n in notes) + "</ul>")
    out.append("</main></body></html>")
    return "\n".join(out) + "\n"
