"""
Which articles to read for what is being recorded, and which classes have none: from the articles as KnowledgeDesk.index()
has them ({id, kind, title, links, …}), without asking the server. QGIS's form asks with each class chosen.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from ..obs.api import kind_of
from .classes import CLASS, MEMBER, Classes, key_of
from .words import CLASS_RULE, IDENTIFY, KINDS

#: Why an article is offered, the nearest first: it compares the 候補の種別, is about the individual, the class, one above it.
BOTH, ITS_MEMBER, ITS_CLASS, ABOVE = "BOTH", "MEMBER", "CLASS", "ABOVE"
_ORDER = {BOTH: 0, ITS_MEMBER: 1, ITS_CLASS: 2, ABOVE: 3}
_KINDS = {code: n for n, code in enumerate(KINDS)}


def fitting(articles: Iterable[Mapping[str, Any]], classes: Classes, kinds: Sequence[str], member: str = "") -> list[dict[str, Any]]:
    """
    The articles for a record of `kinds` (its 種別, or its 候補の種別 when it has several) and an individual's ID: [{article,
    why, name}], `name`: the class or individual it is about. Of one why the nearer class, then 見分け方 first, then the newest.
    """
    wanted = [above for above in (classes.above(classes.id_of(k)) for k in dict.fromkeys(kinds)) if above]
    whose = classes.member_now(member)
    out: list[tuple[tuple, dict[str, Any]]] = []
    for a in articles:
        if a.get("archived"):
            continue
        linked = {key_of(classes.class_of(x) or x["id"]): x for x in a["links"] if x["kind"] == CLASS}
        own = next((x for x in a["links"] if member and x["kind"] == MEMBER and classes.member_now(x["id"]) == whose), None)
        hit = _hit(linked, wanted, own)
        if hit is not None:
            why, far, link = hit
            order = (_ORDER[why], far, _KINDS.get(a["kind"], len(_KINDS)), -(a.get("at") or 0))
            out.append((order, {"article": a["id"], "why": why, "name": link["name"]}))
    return [x for _order, x in sorted(out, key=lambda o: o[0])]


def _hit(linked: Mapping[str, Any], wanted: Sequence[Sequence[str]], own: Any) -> Any:
    """(why, how far above, the link) of an article, None when it is about something else (`own`: its link to the individual asked about)."""
    near = [next(((n, linked[i]) for n, i in enumerate(above) if i in linked), None) for above in wanted]
    hits = [x for x in near if x is not None]
    if len(wanted) > 1 and len(hits) == len(wanted) and len({key_of(x[1]["id"]) for x in hits}) > 1:
        return BOTH, sum(n for n, _link in hits), hits[0][1]
    if own is not None:
        return ITS_MEMBER, 0, own
    if not hits:
        return None
    n, link = min(hits, key=lambda x: x[0])
    return (ABOVE if n else ITS_CLASS), n, link


def rules(articles: Iterable[Mapping[str, Any]], classes: Classes, kind: str = "") -> list[dict[str, Any]]:
    """
    分類のルール to read while the classification is edited, as `fitting` has them: of the class chosen and those above it, then
    those about no class (`why` "", for all of them). No class chosen: every one.
    """
    found = [a for a in articles if a["kind"] == CLASS_RULE and not a.get("archived")]
    out = fitting(found, classes, [kind] if kind else [])
    known = {x["article"] for x in out}
    rest = [a for a in found if a["id"] not in known and (not kind or not a["links"])]
    rest.sort(key=lambda a: (bool(a["links"]), -(a.get("at") or 0)))
    return out + [{"article": a["id"], "why": "", "name": "、".join(x["name"] for x in a["links"])} for a in rest]


def uncovered(articles: Iterable[Mapping[str, Any]], classes: Classes, counts: Mapping[str, int], most: int = 200) -> list[dict[str, Any]]:
    """
    記事のない分類: the classes recorded (`counts`: how many times, by 種別) that no 見分け方 is about, the most recorded first:
    [{id, path, count, above}], `above`: one is about a class above it. The 大分類 with classes below are left out (what is
    recorded as 「船舶」 alone could not be told).
    """
    covered = {key_of(classes.class_of(x)) for a in articles if a["kind"] == IDENTIFY and not a.get("archived") for x in a["links"]} - {""}
    parents = {tuple(t.path[:-1]) for t in classes.taxa}
    out = []
    for t in classes.taxa:
        n = counts.get(kind_of(t.path), 0)
        if n and t.id and key_of(t.id) not in covered and not (len(t.path) == 1 and tuple(t.path) in parents):
            out.append({"id": t.id, "path": list(t.path), "count": n, "above": any(i in covered for i in classes.above(t.id)[1:])})
    return sorted(out, key=lambda x: -x["count"])[:most]


__all__ = ["ABOVE", "BOTH", "ITS_CLASS", "ITS_MEMBER", "fitting", "rules", "uncovered"]
