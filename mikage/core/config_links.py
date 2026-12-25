"""
Which tables of the settings file point at another table's rows by an ID
(core/name_links.py), and at which.
"""
from __future__ import annotations

from typing import Any, Iterator, Optional

from . import name_links
from .name_links import Directory, Link
from .named_areas import settings_for


def links_of(config: Any) -> list[Link]:
    """The links of the settings: what names a チーム (TBL_REQUEST_GROUP), a 年間撮像上限, a 結合ルール or a ジオフェンス."""
    out: list[Link] = []
    shared: Optional[Directory] = None
    for store in config.request_stores:
        out += _of_quotas(store)
        if not store.groups:
            continue
        teams = Directory(store.groups, store.group_fields["id"], (store.group_fields["name"],))
        shared = shared or teams
        out += _of_store(store, teams)
        if config.image_join_rules is not None:
            f, rules = store.group_fields, config.image_join_rules
            out.append(Link(store.groups, f["joinRuleIds"], (f["joinRules"],), Directory(rules.url, rules.fields["id"], (rules.fields["name"],)),
                            "チームの結合ルール", many=True))
    if shared is not None:
        out += _of_the_rest(config, shared)
    alerts = config.alert_reports
    if alerts is not None and alerts.rules is not None and alerts.geofences is not None:
        fences = Directory(alerts.geofences.url, alerts.geofences.fields["id"], (alerts.geofences.fields["name"],))
        out.append(Link(alerts.rules.url, alerts.rules.fields["areaId"], (alerts.rules.fields["area"],), fences, typed=True))
    return out


def _of_quotas(store: Any) -> Iterator[Link]:
    """The teams' shares of the yearly quotas and their log: which quota, by its sensor and mode."""
    if store.quotas:
        quota = Directory(store.quotas, store.quota_fields["id"], (store.quota_fields["sensor"], store.quota_fields["mode"]))
        for url, f, written in ((store.quota_shares, store.quota_share_fields, False), (store.quota_log, store.quota_log_fields, True)):
            if url:
                yield Link(url, f["quotaId"], (f["sensor"], f["mode"]), quota, "" if written else "年間撮像上限の配分", written)


def _of_store(store: Any, teams: Directory) -> Iterator[Link]:
    """A ledger's own tables."""
    f = store.group_fields
    yield Link(store.groups, f["parentId"], (f["parent"],), teams, "配下のチーム")
    f = store.fields
    yield Link(store.url, f["groupId"], (f["group"],), teams, "依頼")
    for url, f, name, written in (
        (store.history, store.history_fields, "group", True), (store.shots, store.shot_fields, "team", True),
        (store.approvals, store.approval_fields, "group", True), (store.quota_shares, store.quota_share_fields, "team", False),
        (store.quota_log, store.quota_log_fields, "fromTeam", True), (store.quota_log, store.quota_log_fields, "toTeam", True),
    ):
        if url:
            yield Link(url, f[name + "Id"], (f[name],), teams, "" if written else "年間撮像上限の配分", written)


def _of_the_rest(config: Any, teams: Directory) -> Iterator[Link]:
    """The tables of the other settings: their teams are those of the first ledger that has any."""
    areas = settings_for(config)
    if areas is not None:
        yield Link(areas.areas.url, areas.areas.fields["ownerGroupId"], (areas.areas.fields["ownerGroup"],), teams, "共有の関心地域")
        if areas.lists is not None:
            f = areas.lists.lists.fields
            yield Link(areas.lists.lists.url, f["teamId"], (f["team"],), teams, "管理番号リスト")
    if config.dashboards is not None:
        members = config.dashboards.fields["members"]
        yield Link(config.dashboards.url, members, (members,), teams, inside=True)
    if config.users is not None:
        yield Link(config.users.url, config.users.fields["teamId"], (config.users.fields["team"],), teams, "利用者")


def use(config: Any) -> None:
    """Has every request from now on follow the settings' links."""
    name_links.use(links_of(config))


__all__ = ["links_of", "use"]
