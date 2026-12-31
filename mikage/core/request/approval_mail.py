"""
The 承認 of 撮像依頼 by mail (core/notice_post.py; tsudo 2026-12-28), by チケットの定期処理: what 通知 ▸ 依頼 tells on the screen
(approval.notices), from the same log. A 申請者 of 調整・承認・差し戻し・却下 of their request; the まとめ役 of a team of 申請・
出し直し・取り下げ, an 申請 that was answered meanwhile left out.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..esri import EsriClient
from ..notice_mail import MailSettings, unique_addresses
from ..notice_post import AddressBook, Parcel, letter
from ..notice_table import GROUP, Target, targets_of
from .approval import APPLY, REAPPLY, STANDING, TO_APPLICANT, TO_COORDINATOR, ApprovalRecord, _applicant, latest, load_records
from .groups import approvers, find, load_groups, portal_users, same
from .store import RequestStoreConfig

REQUEST_ITEM, REQUEST_APPROVAL = "REQUEST", "REQUEST_APPROVAL"


class RequestMail:
    """The `Source` of 撮像依頼."""
    item_kind = REQUEST_ITEM

    def __init__(self, client: EsriClient, config: Any, mail: MailSettings, book: AddressBook):
        self.client, self.config, self.mail, self.book = client, config, mail, book
        self.stores: list[RequestStoreConfig] = [s for s in config.request_stores if s.approvals and s.groups]

    def found(self, since: int) -> list[tuple[Target, Mapping[str, Any]]]:
        return [told for store in self.stores for told in self._found(store, since)]

    def _found(self, store: RequestStoreConfig, since: int) -> list[tuple[Target, Mapping[str, Any]]]:
        records = load_records(self.client, store, None, since=since)
        wanted = [r for r in records if r.action in (*TO_APPLICANT, *TO_COORDINATOR) and r.record_id]
        if not wanted:
            return []
        # (Requests asked for before that time: their whole log, for who asked.)
        before = [r.request_id for r in wanted if r.action in TO_APPLICANT and _applicant(records, r.request_id, r.at) is None]
        known = list({r.record_id: r for r in (*(load_records(self.client, store, None, before) if before else []), *records)}.values())
        groups = load_groups(self.client, store.groups, store.group_fields, None)

        def targets(r: ApprovalRecord) -> list[Target]:
            if r.action in TO_APPLICANT:
                who = _applicant(known, r.request_id, r.at)
                return targets_of([who] if who else [], but=r.actor)
            last = latest(known, r.request_id, tuple(STANDING))
            if r.action in (APPLY, REAPPLY) and last is not None and last.record_id != r.record_id:
                return []
            leads = [find(groups, n) for n in approvers(groups, r.group)]
            return targets_of([u for g in leads if not g.coordinator_group.strip() for u in g.coordinators],
                              groups=[g.coordinator_group for g in leads if g.coordinator_group.strip()], but=r.actor)

        return [(t, {"event": f"{REQUEST_ITEM}:{r.record_id}", "kind": REQUEST_APPROVAL, "title": r.name,
                     "body": f"撮像依頼の{r.action}" + (f"（{r.group}）" if r.group else ""), "itemKind": REQUEST_ITEM, "item": r.request_id,
                     "by": r.actor, "at": int(r.at or since)}) for r in sorted(wanted, key=lambda r: r.at or 0) for t in targets(r)]

    def _people(self, group: str) -> Sequence[str]:
        """The まとめ役 of a portal group (none when the account may not read it)."""
        return next((users for s in self.stores for users in [portal_users(self.client, s.groups, group)] if users), ())

    def parcels(self, events: Sequence[list[dict[str, Any]]]) -> tuple[list[Parcel], list[str]]:
        level = self.config.classification.of_table("TBL_IMAGING_REQUEST")
        out, notes = [], []
        for rows in events:
            first, users, nobody = rows[0], [], False
            for r in rows:
                people = self._people(r["target"]) if r["targetKind"] == GROUP else [r["target"]]
                nobody = nobody or not people
                users += [u for u in people if not same(u, r["by"])]
            to, without = self.book.split(dict.fromkeys(users))
            without += ["まとめ役のポータルのグループ（名簿は読み込み不可）"] if nobody else []
            if without:
                notes.append(f"撮像依頼 {first['item']} の通知のメールの宛先なし: {'、'.join(without)}")
            out.append(Parcel(tuple(r["oid"] for r in rows), letter(
                self.mail, self.config, unique_addresses(to), first["body"], first["item"], "", ("名称", first["title"]), [], level,
                ["QGIS の「通知」ドックのタブ「依頼」から開けます"]) if to else None))
        return out, notes


__all__ = ["RequestMail"]
