"""
The classification as ナレッジ needs it: an article is about a class by its 分類 ID or an individual by its 個体 ID, and says the
name each has now (renamed: still linked; deleted: the name written then, `gone`).
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Sequence

from ..obs.api import ALIAS_FIELD, FormerNames, NO_NAMES, SpecField, Taxon, fields_at, kind_of, member_specs_at, path_of, spec_text, specs_at, split_list

CLASS, MEMBER = "CLASS", "MEMBER"


def key_of(value: Any) -> str:
    return str(value or "").strip().upper()


class Classes:
    def __init__(self, taxa: Iterable[Taxon] = (), fields: Optional[Sequence[SpecField]] = None, former: FormerNames = NO_NAMES):
        """`former`: a link to a class or individual merged into another since (a table that could not be written) is one to that."""
        self.taxa, self.former = list(taxa), former
        self.fields = list(fields or [])
        self.by_id = {key_of(t.id): t for t in self.taxa if t.id}
        self.by_kind = {kind_of(t.path): t for t in self.taxa}
        #: 個体 ID → (its class, its name).
        self.members = {key_of(m.id): (t, name) for t in self.taxa for name, m in (t.member_info or {}).items() if m.id}

    def _class(self, i: Any) -> Optional[Taxon]:
        found = self.by_id.get(key_of(i))
        return found if found is not None or not self.former else self.by_id.get(key_of(self.former.id_now(str(i or "").strip(), {t.id for t in self.taxa if t.id})))

    def member_now(self, i: Any) -> str:
        """The 個体 ID (as key_of) a link to an individual is of now."""
        key = key_of(i)
        return key if key in self.members or not self.former else key_of(self.former.member_now(str(i or "").strip()))

    def id_of(self, kind: str) -> str:
        """The 分類 ID of a kind (`船舶 > 護衛艦`), "" when it is no class."""
        t = self.by_kind.get(kind_of(path_of(kind)))
        return t.id or "" if t is not None else ""

    def name(self, kind: str, i: str) -> str:
        """What a link's target is called now ("": deleted)."""
        if kind == MEMBER:
            found = self.members.get(self.member_now(i))
            return found[1] if found is not None else ""
        t = self._class(i)
        return kind_of(t.path) if t is not None else ""

    def class_of(self, link: Mapping[str, Any]) -> str:
        """The 分類 ID a link's target is of: its own, or its individual's class's ("": deleted)."""
        if link["kind"] == MEMBER:
            found = self.members.get(self.member_now(link["id"]))
            return found[0].id or "" if found is not None else ""
        t = self._class(link["id"])
        return t.id or "" if t is not None else ""

    def link(self, link: Mapping[str, Any]) -> dict[str, Any]:
        """A link as shown: with today's name, and for an individual its class's (`of`)."""
        name = self.name(link["kind"], link["id"])
        out = {"kind": link["kind"], "id": link["id"], "name": name or link.get("name") or link["id"], **({} if name else {"gone": True})}
        if name and link["kind"] == MEMBER:
            out["of"] = kind_of(self.members[self.member_now(link["id"])][0].path)
        return out

    def above(self, i: str) -> list[str]:
        """The keys of a class's ID and of those above it, the nearest first ([]: no such class)."""
        t = self._class(i)
        path = t.path if t is not None else []
        found = (self.by_kind.get(kind_of(path[:n])) for n in range(len(path), 0, -1))
        return [key_of(c.id) for c in found if c is not None and c.id]

    def specs(self, link: Mapping[str, Any]) -> list[dict[str, str]]:
        """The 諸元 of a link's target as the classification has them, with their units, in the order of its 項目."""
        member = None
        if link["kind"] == MEMBER:
            found = self.members.get(self.member_now(link["id"]))
            if found is None:
                return []
            t, member = found
        else:
            t = self._class(link["id"])
            if t is None:
                return []
        values = {k: v[0] for k, v in (member_specs_at(self.taxa, t.path, member) if member else specs_at(self.taxa, t.path)).items()}
        fields = {f.field.name: f.field for f in fields_at(self.fields, self.taxa, t.path, member)}
        names = [*(n for n in fields if n in values), *(n for n in values if n not in fields)]
        return [{"name": n, "text": spec_text(fields.get(n), values[n])} for n in names]

    def compared(self, links: Iterable[Mapping[str, Any]], most: int = 6) -> dict[str, Any]:
        """
        The 諸元 of what an article is about side by side: {names, rows: [(項目, [its text for each name])]}, a row what two of
        them have at least (the only one's all), `most` of them.
        """
        found = [(x, {s["name"]: s["text"] for s in self.specs(x)}) for x in links]
        found = [(x, specs) for x, specs in found if specs]
        rows = [n for n in dict.fromkeys(n for _x, specs in found for n in specs) if sum(n in specs for _x, specs in found) >= min(len(found), 2)]
        return {"names": [x["name"].split(" > ")[-1] for x, _specs in found], "rows": [(n, [specs.get(n, "") for _x, specs in found]) for n in rows[:most]]}

    def value(self) -> list[dict[str, Any]]:
        """For the page: [{id, path, aliases, members: [{id, name, aliases}]}], in the classification's order."""
        out = []
        for t in self.taxa:
            if t.id:
                members = [{"id": m.id, "name": name, "aliases": m.aliases()} for name in t.members or [] if (m := t.member(name)).id]
                out.append({"id": t.id, "path": list(t.path), "aliases": split_list((t.specs or {}).get(ALIAS_FIELD, "")), "members": members})
        return out


__all__ = ["CLASS", "Classes", "MEMBER", "key_of"]
