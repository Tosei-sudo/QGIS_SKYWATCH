"""
設定ファイルのポータル配布 in QGIS (qgis_io/config_item_io.py, features/config_item.py): which settings MIKAGE works by as it starts,
while it runs and with the portal away; who sees 「設定ファイル作成ツール…」; publishing through MIKAGE's own web server.
"""
import json
import os
import urllib.error
import urllib.request

import pytest

pytest.importorskip("qgis")

from qgis.core import QgsSettings  # noqa: E402
from qgis.PyQt.QtWidgets import QPushButton  # noqa: E402
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core import portal_groups  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.config_item import ENTRY  # noqa: E402
from mikage.qgis_io import browser_io, config_item_io, network, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.config_portal import GROUP, ITEM, SETTINGS, ConfigPortal  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_config_item import published  # noqa: E402
from mikage.ui.settings_dialog import SettingsDialog  # noqa: E402



def by(name, **more):
    """A settings file told apart by its base map."""
    return {**SETTINGS, "baseMaps": [{"id": name, "url": "https://gis.example.co.jp/{z}/{x}/{y}.png"}], "defaultBaseMap": name, **more}


LINKED = by("zip", configItem={"group": GROUP, "id": ITEM})


@pytest.fixture
def portal(monkeypatch, tmp_path):
    def forget():
        QgsSettings().remove("mikage")
        settings.set_config_source("")
        portal_groups.forget()
        config_item_io.copies().forget()

    forget()
    monkeypatch.setenv("USERNAME", "tsudo")
    p = ConfigPortal()
    p.path = tmp_path / "config.json"
    p.path.write_text(json.dumps(LINKED), encoding="utf-8")
    settings.set_config_source(str(p.path))
    monkeypatch.setattr(PluginContext, "esri", lambda self, background=False: EsriClient(p))
    monkeypatch.setattr(config_item_io, "get_bytes", lambda url, authcfg=None: p.get(url))
    monkeypatch.setattr(network, "get_bytes", lambda url, authcfg=None: p.get(url))
    monkeypatch.setattr(network, "post_file", lambda url, fields, field, name, data, authcfg=None: p.send(url, fields, name, data))
    yield p
    forget()


@pytest.fixture
def start():
    started = []

    def run():
        from mikage import classFactory

        plugin = classFactory(FakeIface())
        plugin.initGui()
        started.append(plugin)
        return plugin

    yield run
    for plugin in started:
        if plugin.context is not None:
            plugin.unload()


def now(plugin):
    return plugin.context.config.default_base_map


def said(plugin):
    return [i.text() for i in plugin.iface.bar.items() if i.title() == "設定ファイル"]


def asked(plugin):
    """The portal has answered (its asking is over)."""
    return wait_for(lambda: not plugin.context.item.asking and plugin.context.item.asked)


def test_the_portals_version_is_worked_by_as_mikage_starts(portal, start):
    portal.publish(published(1, by("one")))
    p = start()
    assert wait_for(lambda: now(p) == "one")
    # The base's place stays the settings file's: relative paths and 「設定…」 are as before.
    assert p.context.source == str(portal.path) and p.context.problems == []
    assert p.context.item.text().startswith("ポータルの第 1 版（2027-01-01 09:30）で動作中")
    assert len(said(p)) == 1 and "新しい版に更新（2027-01-01 09:30）" in said(p)[0]
    p.unload()

    # The next start works by the copy at once, before the portal is asked, and says nothing when nothing is new.
    q = start()
    assert now(q) == "one" and asked(q) and said(q) == []


def test_a_newer_version_found_while_working_waits(portal, start):
    portal.publish(published(1, by("one")))
    p = start()
    assert wait_for(lambda: now(p) == "one")
    portal.publish(published(2, by("two"), memo="衛星を <b>追加</b>"), published(1))
    assert p.context.item.check()
    assert wait_for(lambda: any("新しい版あり" in t for t in said(p)))
    assert now(p) == "one" and "新しい版あり（2027-01-02 09:30。次の起動か「読み込み」で反映）" in p.context.item.text()
    message = next(i for i in p.iface.bar.items() if "新しい版あり" in i.text())
    assert "衛星を" in message.text() and "<b>" not in message.text()
    next(b for b in message.findChildren(QPushButton) if b.text() == "今すぐ読み込み").click()
    assert wait_for(lambda: now(p) == "two")
    assert not any("新しい版あり" in t for t in said(p)) and any("新しい版に更新（2027-01-02 09:30" in t for t in said(p))


def test_with_the_portal_away_the_copy_goes_on(portal, start):
    portal.down = True
    p = start()
    assert wait_for(lambda: not p.context.item.asking)
    # No copy yet: the settings file itself.
    assert now(p) == "zip" and "ポータルの版は未取得" in p.context.item.text()
    portal.down = False
    portal.publish(published(1, by("one")))
    dialog = SettingsDialog(p.context, p.iface.window)
    dialog._load()  # 「読み込み」 asks the portal, then reads
    assert wait_for(lambda: now(p) == "one")
    assert "ポータルの第 1 版" in dialog.status.text() and "問題なし" in dialog.status.text()
    portal.down = True
    dialog._load()
    assert wait_for(lambda: p.context.item.problem and not p.context.item.asking)
    assert now(p) == "one" and "第 1 版（2027-01-01 09:30）で動作中" in dialog.status.text()
    dialog.reject()
    before = len(said(p))
    p.unload()
    q = start()
    assert now(q) == "one" and wait_for(lambda: q.context.item.problem and not q.context.item.asking)
    assert said(q) == [] and before and not q.context.problems  # no message: 「設定…」 says it


def test_a_version_this_mikage_cannot_use_is_told_and_left(portal, start):
    portal.publish(published(1, by("one")))
    p = start()
    assert wait_for(lambda: now(p) == "one")
    portal.publish(published(2, by("two"), needs="99.0"), published(1))
    p.context.item.check()
    assert wait_for(lambda: any("MIKAGE 99.0 以降が必要" in t for t in said(p)))
    told = len(said(p))
    assert now(p) == "one" and "MIKAGE 99.0 以降が必要" in p.context.item.text()
    p.context.item.check()
    assert asked(p) and len(said(p)) == told  # once for a version


def test_a_settings_file_on_a_shared_folder_that_is_away(portal, start):
    """The copy, not a MIKAGE without settings."""
    portal.publish(published(1, by("one")))
    p = start()
    assert wait_for(lambda: now(p) == "one")
    os.remove(portal.path)
    p.context.reload()
    assert now(p) == "one" and p.context.problems == []


def test_a_settings_file_without_the_key_is_as_before(portal, start):
    portal.path.write_text(json.dumps({k: v for k, v in by("plain").items() if k != "configItem"}), encoding="utf-8")
    portal.publish(published(1, by("one")))
    p = start()
    assert now(p) == "plain" and p.context.item.text() == "" and not p.context.item.check()
    assert portal.calls == [] and ENTRY in p.hidden_entries and not p._entries_in_menu_order()[ENTRY].isVisible()


def test_the_schema_beside_the_settings_comes_from_the_portal(portal, start, tmp_path):
    from mikage.qgis_io.request_io import load_schema

    (tmp_path / "order.json").write_text('{"title": "zip"}', encoding="utf-8")
    portal.publish(published(1, by("one"), files={"order.json": b'{"title": "portal"}'}))
    p = start()
    assert wait_for(lambda: now(p) == "one")
    assert load_schema("./order.json")["title"] == "portal"


# ---- publishing

def get(url, body=None, **headers):
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST",
                                     headers={"Sec-Fetch-Site": "same-origin", "Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return reply.status, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def in_thread(call):
    """A request to MIKAGE's own server, which asks the main thread meanwhile."""
    import threading

    out = []
    thread = threading.Thread(target=lambda: out.append(call()))
    thread.start()
    assert wait_for(lambda: not thread.is_alive())
    return out[0]


def test_the_groups_members_open_the_builder_and_publish(portal, start, monkeypatch):
    """The first time: no item yet, a settings file with the group only."""
    portal.path.write_text(json.dumps(by("zip")), encoding="utf-8")
    opened = []
    monkeypatch.setattr(browser_io, "open_url", opened.append)
    p = start()
    entry = p._entries_in_menu_order()[ENTRY]
    assert wait_for(lambda: entry.isVisible())
    assert p.allows("logs.read")  # ログ分析 too
    assert "未公開" in p.context.item.text()
    entry.trigger()
    assert len(opened) == 1 and opened[0].endswith("/config-builder")
    status, page = in_thread(lambda: get(opened[0], **{"Sec-Fetch-Site": "none"}))
    assert status == 200 and b'<html data-mikage="1" lang="ja">' in page
    root = opened[0][:-len("config-builder")] + "mikage/config-item/"
    assert get(root + "state", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
    status, state = in_thread(lambda: get(root + "state"))
    assert status == 200 and json.loads(state)["now"] is None and json.loads(state)["config"]["defaultBaseMap"] == "zip"
    status, answer = in_thread(lambda: get(root + "publish", {"config": by("first"), "memo": "最初", "base": 0}))
    assert status == 200, answer
    assert list(portal.items) == [ITEM]
    # This PC is told as the others are, and knows the item from now on.
    assert wait_for(lambda: any("新しい版あり" in t for t in said(p)))
    assert now(p) == "zip" and p.context.item.link.item == ITEM
    p.context.item.reload_now()
    assert now(p) == "first"
    p.unload()
    q = start()
    assert now(q) == "first"


def test_others_do_not_see_the_entry(portal, start):
    del portal.members[GROUP][portal.user]
    portal.publish(published(1, by("one")))
    p = start()
    assert wait_for(lambda: now(p) == "one") and asked(p)
    assert ENTRY in p.hidden_entries and not p._entries_in_menu_order()[ENTRY].isVisible()
    # ログ分析 neither, whatever the role (担当「管理者」 is joined by oneself).
    p.role_keeper.choose(["ADMIN"])
    assert p.allows("監査ログ…") and not p.allows("logs.read")


def test_the_audit_log_says_which_version(portal, start, monkeypatch):
    from mikage.core import audit

    lines = []
    monkeypatch.setattr(audit, "record", lambda *a, **k: lines.append((a, k)))
    portal.publish(published(1, by("one")))
    p = start()
    assert wait_for(lambda: now(p) == "one")
    reads = [k for a, k in lines if a[:2] == ("config", "read")]
    assert reads and reads[-1]["detail"]["portal"] == 1 and json.loads(reads[-1]["text"])["defaultBaseMap"] == "one" and reads[-1]["file"] is None
