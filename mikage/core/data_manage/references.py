"""
What else names a class, an individual, a 対象物 or a 活動, beside the records (observationStores): 通報の条件, 参考情報, ナレッジ and 組織 linked to
it, 練習の問題 and the 備考の単語集. A merge writes what it became there too. A table MIKAGE may not write (published to be read only) is counted and left:
the former name is read as the class (core/obs/former_names.py).

A row is what it says by role; `Reference.after` what it says after the merge.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from ..dashboard_text import SideTable, layout_text
from ..esri import EsriClient, quote
from ..obs.api import Shift, path_of
from ..sources import EsriSource

#: The ids asked at a time, and the rows read of a table at most.
IDS, ROWS = 100, 200_000
_BETWEEN = re.compile(r"\s*[;；,、]\s*")
#: Between the 活動 of a 通報の条件 (core/obs/alerts.py).
_LISTED = re.compile(r"\s*[,、，\n]\s*")

Said = Mapping[str, Any]


@dataclass(frozen=True)
class Reference:
    """A table that names classes: `where` the rows that may name one of the merge's, `after` what one says then (the roles that change)."""
    #: Its name in the tables of the changes, and as said on the page.
    key: str
    label: str
    source: EsriSource
    needed: tuple[str, ...]
    after: Callable[[Said, Shift], dict[str, Any]]
    where: Callable[[Mapping[str, str], Shift], Sequence[str]]
    roles: tuple[str, ...] = ()

    def open(self, client: EsriClient) -> SideTable:
        return SideTable(client, self.source, self.needed, self.label)

    @staticmethod
    def writable(table: SideTable) -> bool:
        caps = table.info.raw.get("capabilities")
        said = {c.strip().lower() for c in caps.split(",")} if isinstance(caps, str) else None
        return said is None or bool(said & {"editing", "update"})

    def rows(self, table: SideTable, wheres: Iterable[str]) -> dict[int, dict[str, Any]]:
        roles = [r for r in (*self.needed, *self.roles) if table.has(r)]
        return {oid: said for where in wheres if where for oid, said in table.rows(where, roles, ROWS)}

    def changes(self, table: SideTable, shift: Shift) -> dict[int, list[dict[str, Any]]]:
        """Its rows that change: {object id: [what it says of the roles that change, then]}; one the names no longer fit in is left."""
        out = {}
        for oid, said in self.rows(table, self.where({r: n for r, n in self.source.fields.items() if table.has(r)}, shift)).items():
            new = {r: v for r, v in self.after(said, shift).items() if table.has(r) and v != said.get(r)}
            if new and all(len(str(v)) <= table.room(r, len(str(v))) for r, v in new.items()):
                out[oid] = [{r: said.get(r) for r in new}, new]
        return out

    def now(self, table: SideTable, oids: Sequence[int]) -> dict[int, dict[str, Any]]:
        """What some of its rows say now."""
        name = table.info.object_id_field
        return self.rows(table, [f"{name} IN ({','.join(map(str, oids[n:n + IDS]))})" for n in range(0, len(oids), IDS)])


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


# ---- by its name --------------------------------------------------------------------------------------------

def _named(role: str) -> Callable[[Said, Shift], dict[str, Any]]:
    """A class by its path (船舶 > 貨物)."""
    def after(said: Said, shift: Shift) -> dict[str, Any]:
        text = _text(said.get(role))
        return {role: shift.kind(text)} if text and shift.about(text) else {}

    return after


def _listed(role: str, between: str, roots: bool = False) -> Callable[[Said, Shift], dict[str, Any]]:
    """Several classes in one text (`roots`: 大分類 alone), each once."""
    def after(said: Said, shift: Shift) -> dict[str, Any]:
        text = _text(said.get(role))
        kinds = [str(k) for k in json.loads(text)] if text.startswith("[") else [k for k in _BETWEEN.split(text) if k]
        if not any(shift.about(k) for k in kinds):
            return {}
        new = [shift.kind(k) if shift.about(k) else k for k in kinds]
        new = list(dict.fromkeys(path_of(k)[0] if roots else k for k in new if path_of(k)))
        return {role: json.dumps(new, ensure_ascii=False) if text.startswith("[") else between.join(new)}

    return after


def _words(role: str, kind: str) -> Callable[[Said, Shift], dict[str, Any]]:
    """The 活動 of a class's records ("*" any)."""
    def after(said: Said, shift: Shift) -> dict[str, Any]:
        words = [w for w in _LISTED.split(_text(said.get(role))) if w]
        new = shift.words(words, _text(said.get(kind)))
        return {role: ",".join(new)} if new != words and "*" not in words else {}

    return after


def _word(role: str, kind: str) -> Callable[[Said, Shift], dict[str, Any]]:
    """One 活動."""
    def after(said: Said, shift: Shift) -> dict[str, Any]:
        text = _text(said.get(role))
        new = shift.word(text, _text(said.get(kind)))
        return {role: new} if new != text else {}

    return after


def _all(*parts: Callable[[Said, Shift], dict[str, Any]]) -> Callable[[Said, Shift], dict[str, Any]]:
    return lambda said, shift: {k: v for part in parts for k, v in part(said, shift).items()}


def _every(*roles: str) -> Callable[[Mapping[str, str], Shift], Sequence[str]]:
    """(These tables are short, and a path may be written with other spaces: every row that says one is looked at here.)"""
    return lambda f, _shift: [" OR ".join(f"{f[r]} IS NOT NULL" for r in roles if r in f)]


# ---- by its id -----------------------------------------------------------------------------------------------

def _ids(role: str) -> Callable[[Mapping[str, str], Shift], Sequence[str]]:
    def where(f: Mapping[str, str], shift: Shift) -> Sequence[str]:
        ids = [*shift.ids, *shift.members, *shift.things]
        return [f"{f[role]} IN ({','.join(quote(i) for i in ids[n:n + IDS])})" for n in range(0, len(ids), IDS)]

    return where


def _linked(kind: str, item: str, label: str, class_: str = "", member: str = "", thing: str = "") -> Callable[[Said, Shift], dict[str, Any]]:
    """A class, an individual or a 対象物 by its id (`label`: the name it had)."""
    def after(said: Said, shift: Shift) -> dict[str, Any]:
        what, i = _text(said.get(kind)), _text(said.get(item))
        became = shift.ids if what == class_ else shift.members if what == member else shift.things if what == thing else {}
        if not what or i not in became:
            return {}
        return {item: became[i], label: (shift.named(became[i]) if what == class_ else shift.called()) or said.get(label)}

    return after


def _drafts(said: Said, shift: Shift) -> dict[str, Any]:
    """The links of an article not published yet (LINKS: [{kind, id, name}])."""
    try:
        links = json.loads(_text(said.get("links")) or "[]")
    except ValueError:
        return {}
    links = [x for x in links if isinstance(x, dict)] if isinstance(links, list) else []
    linked = _linked("kind", "id", "name", "CLASS", "MEMBER")
    new = [{**x, **linked(x, shift)} for x in links]
    new = list({(x.get("kind"), x.get("id")): x for x in reversed(new)}.values())[::-1]
    return {"links": layout_text(new)} if new != links else {}


def references(config: Any) -> list[Reference]:
    """The tables of the settings file that name classes."""
    def of(name: str, attr: str = "") -> Any:
        value = getattr(config, name, None)
        return getattr(value, attr, None) if attr and value is not None else value

    out: list[Reference] = []

    def add(key: str, label: str, source: Optional[EsriSource], needed: tuple[str, ...], after: Any, where: Any, roles: tuple[str, ...] = ()) -> None:
        if source is not None:
            out.append(Reference(key, label, source, needed, after, where, roles))

    add("alertRules", "通報の条件", of("alert_reports", "rules"), ("kind",), _all(_named("kind"), _words("activities", "kind")), _every("kind", "activities"),
        ("activities",))
    tables = of("knowledge", "tables") or {}
    link = ("targetKind", "target", "name", "CLASS", "MEMBER")
    add("knowledge", "ナレッジの記事", tables.get("links"), ("targetKind", "target"), _linked(*link), _ids("target"), ("name",))
    add("knowledgeDrafts", "ナレッジの書きかけ・承認待ち", tables.get("revisions"), ("links", "state"), _drafts,
        lambda f, _shift: [f"{f['state']} <> 'PUBLISHED' AND {f['links']} IS NOT NULL"])
    add("knowledgeFigures", "ナレッジの写真", tables.get("figures"), ("kind",), _named("kind"), _every("kind"))
    add("references", "参考情報", of("reference_info", "layer"), ("kind",), _named("kind"), _every("kind"))
    add("referenceLinks", "参考情報の紐付け", of("reference_info", "links"), ("type", "item"), _linked("type", "item", "label", thing="thing"), _ids("item"), ("label",))
    add("organizations", "組織の紐付け", of("organizations", "links"), ("type", "item"), _linked("type", "item", "label", "class", "member", "thing"), _ids("item"), ("label",))
    exercises = of("training", "exercises")
    if exercises is not None:
        add("exercises", "練習の問題", EsriSource(exercises.exercises, {"kinds": "TARGET_KINDS"}), ("kinds",), _listed("kinds", "; "), _every("kinds"))
        add("answers", "練習の正解", EsriSource(exercises.answers, {"kind": "KIND", "activity": "ACTIVITY"}), ("kind",),
            _all(_named("kind"), _word("activity", "kind")), _every("kind", "activity"), ("activity",))
    add("glossary", "備考の単語集", of("glossary"), ("kinds",), _listed("kinds", ",", roots=True), _every("kinds"))
    return out


__all__ = ["Reference", "references"]
