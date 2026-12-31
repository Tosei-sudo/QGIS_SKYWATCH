"""
共有の関心地域の一括編集 (tsudo 2026-12-07: 「一括編集機能がほしい」; design approved as recommended):
the items ticked in the window set on every area chosen in the 「共有」 tab (用途・種類・カテゴリー・国・
上位の地域・担当チーム・重要度・色・有効, メモ replaced or added to, 別名 added). Only the items changed
are written (someone else's edit of another item at the same time is kept), 100 to a request; an area
that fails is named, the others saved. 「元に戻す」 writes the items back as they were (`undo_lines`).

Names, よみがな, 管理番号, English names and shapes are one area's own: not edited here.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from . import audit
from .esri import EsriClient
from .named_areas import NamedAreaSettings, OrgArea, _layer, aliases_of, field_values

#: The items the window sets (role, label), in its order.
ITEMS = (("use", "用途"), ("kind", "種類"), ("category", "カテゴリー"), ("country", "国"), ("parent", "上位の地域"),
         ("ownerGroup", "担当チーム"), ("priority", "重要度"), ("color", "色"), ("active", "有効"), ("note", "メモ"), ("alias", "別名"))
LABELS = dict(ITEMS)
_FIELDS = {"use": "use", "kind": "kind", "category": "category", "country": "country", "parent": "parent", "ownerGroup": "owner_group",
           "priority": "priority", "color": "color", "active": "active", "note": "note", "alias": "aliases", "kindEn": "kind_en"}


@dataclass
class BulkChange:
    """What to set: `values` by role (priority None = 既定, color "" = カテゴリーの色, "" = （なし）)."""
    values: dict[str, Any] = field(default_factory=dict)
    #: 国 of each area from its shape (`plan_bulk`'s `country_of`).
    country_from_shape: bool = False
    #: メモ: replaced by it, or added at its end (`note_append`); None: not changed.
    note: Optional[str] = None
    note_append: bool = False
    #: 別名 added (those an area has already are not added twice).
    aliases: tuple[str, ...] = ()

    def roles(self) -> list[str]:
        out = list(self.values)
        if self.country_from_shape and "country" not in out:
            out.append("country")
        if self.note is not None:
            out.append("note")
        if self.aliases:
            out.append("alias")
        return [r for r, _l in ITEMS if r in out]


@dataclass
class BulkLine:
    """One area: as it is, as it will be, the items that change (and why an item was left as it is)."""
    before: OrgArea
    after: OrgArea
    roles: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _ancestors(area_id: str, parents: dict[str, str]) -> set[str]:
    out: set[str] = set()
    key = area_id.casefold()
    while key and key not in out:
        out.add(key)
        key = parents.get(key, "")
    return out


def plan_bulk(areas: Sequence[OrgArea], change: BulkChange, every: Sequence[OrgArea] = (),
              country_of: Optional[Callable[[OrgArea], str]] = None) -> list[BulkLine]:
    """
    Each area as it would be (only those something changes for). An area is
    not made its own parent nor the parent of an area above it (`every`: the
    areas read, for their parents); a country not found from the shape keeps
    the area's.
    """
    parents = {a.id.casefold(): a.parent.casefold() for a in every if a.id}
    out = []
    for area in areas:
        after, notes = replace(area), []
        for role, value in change.values.items():
            if role == "parent" and value:
                if not area.id:
                    notes.append("管理番号がないため上位の地域は設定不可")
                    continue
                if area.id.casefold() in _ancestors(value, parents):
                    notes.append("上位の地域が自分自身か下位の地域になる（変更なし）")
                    continue
            after = replace(after, **{_FIELDS[role]: value})
        if change.country_from_shape and country_of is not None:
            code = country_of(area)
            if code:
                after = replace(after, country=code)
            else:
                notes.append("形状から国の判定不可（変更なし）")
        if change.note is not None:
            note = change.note.strip()
            if change.note_append and area.note.strip():
                note = area.note.rstrip() + ("\n" + note if note else "")
            after = replace(after, note=note)
        if change.aliases:
            have = {a.casefold() for a in (area.name, *area.aliases)}
            after = replace(after, aliases=area.aliases + tuple(a for a in aliases_of(", ".join(change.aliases)) if a.casefold() not in have))
        roles = [r for r, _l in ITEMS if getattr(after, _FIELDS[r]) != getattr(area, _FIELDS[r])]
        if roles or notes:
            out.append(BulkLine(area, after, roles, notes))
    return out


@dataclass
class BulkResult:
    saved: list[BulkLine] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)

    def text(self, undo: bool = False) -> str:
        out = (f"{len(self.saved)} 件を元に戻した" if undo else f"{len(self.saved)} 件を一括編集")
        if self.failed:
            out += f"。失敗 {len(self.failed)} 件（" + "、".join(f"{n}: {m}" for n, m in self.failed[:3]) + (
                "…" if len(self.failed) > 3 else "") + "）"
        return out


def apply_bulk(client: EsriClient, settings: NamedAreaSettings, lines: Iterable[BulkLine], token: Optional[str] = None,
               undo: bool = False) -> BulkResult:
    """Writes each area's changed items (its 種類's English with its 種類); what was saved and what failed."""
    src = settings.areas
    info = _layer(client, src, token)
    types, lengths, oid_field = info.field_types, info.field_lengths, info.object_id_field
    todo, result = [], BulkResult()
    for line in lines:
        if not line.roles or line.after.oid is None:
            continue
        after, roles = line.after, list(line.roles)
        if "kind" in roles and settings.kinds:
            after = replace(after, kind_en=settings.kind_en(after.kind))
            roles.append("kindEn")
        try:
            attributes = field_values(after, roles, src, types, lengths)
        except ValueError as error:  # a note or an 別名 added to, too long now
            result.failed.append((line.after.name, str(error)))
            continue
        if not attributes:
            continue
        todo.append((BulkLine(line.before, after, line.roles, line.notes), {"attributes": {**attributes, oid_field: after.oid}}))
    if not todo:
        return result
    answer = client.apply_edits(src.url, updates=[f for _l, f in todo], token=token)
    for (line, _f), r in zip(todo, answer.update_results):
        if r.get("success"):
            result.saved.append(line)
        else:
            result.failed.append((line.after.name, (r.get("error") or {}).get("description") or "別の PC で削除済みか"))
    roles = sorted({r for line, _f in todo for r in line.roles})
    audit.record("edit", "area-bulk-undo" if undo else "area-bulk", "、".join(LABELS.get(r, r) for r in roles), count=len(result.saved),
                 ids=[line.after.id for line in result.saved if line.after.id][:200],
                 result="ok" if not result.failed else "partial")
    return result


def undo_lines(result: BulkResult) -> list[BulkLine]:
    """「元に戻す」: each area saved back as it was (its changed items only)."""
    return [BulkLine(line.after, line.before, list(line.roles)) for line in result.saved]


def describe(change: BulkChange, value_text: Callable[[str, Any], str]) -> list[str]:
    """The confirmation's lines: 「カテゴリー: 港湾」 for each item set."""
    out = []
    for role in change.roles():
        if role == "country" and change.country_from_shape:
            out.append("国: 形状から判定")
        elif role == "note":
            out.append("メモ: " + ("末尾に追加「" if change.note_append else "置き換え「") + (change.note or "").strip()[:40] + "」")
        elif role == "alias":
            out.append("別名: 追加「" + "、".join(change.aliases) + "」")
        else:
            out.append(f"{LABELS[role]}: {value_text(role, change.values.get(role))}")
    return out


__all__ = ["BulkChange", "BulkLine", "BulkResult", "ITEMS", "LABELS", "apply_bulk", "describe", "plan_bulk", "undo_lines"]
