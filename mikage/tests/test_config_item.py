"""設定ファイルのポータル配布 (core/config_item.py, core/config_item_page.py): the item's zip, the copies of a PC, publishing from the builder."""
import base64
import io
import json
import os
import zipfile

import pytest

from mikage.core import config_item as ci
from mikage.core import health, portal_groups
from mikage.core.config import parse_config
from mikage.core.config_item_page import ConfigPage
from mikage.core.esri import EsriClient, EsriError, UnreachableError
from mikage.tests.config_portal import GROUP, ITEM, PORTAL, SETTINGS, SIGN_IN, ConfigPortal, Env
from mikage.tests.fake_esri import FakeEsri

LINK = ci.ConfigItem(PORTAL, ITEM, GROUP)
MIKAGE = "0.4.0.20261227200000"


@pytest.fixture(autouse=True)
def groups():
    portal_groups.forget()
    yield
    portal_groups.forget()


def published(number, config=None, needs="", files=None, memo="", by="boss@CORP"):
    return ci.Published(ci.Version(number, f"2027-01-{number:02d}T00:30:00Z", by, memo, needs), json.dumps(config if config is not None else SETTINGS), files or {})


# ---- the settings file's key

def test_the_settings_file_names_the_item_its_group_and_portal():
    config, problems = parse_config(SETTINGS)
    assert problems == [] and config.config_item == ci.ConfigItem("", "", GROUP)
    assert ci.portal_for(config.config_item, config.sign_in) == PORTAL
    config, problems = parse_config({"configItem": {"id": " item1 ", "portal": PORTAL + "/home/"}})
    assert problems == [] and config.config_item == ci.ConfigItem(PORTAL, "item1", "")
    for wrong in (5, [], {}, {"id": ""}, {"id": "a b"}, {"id": 5}, {"group": GROUP, "portal": "ftp://x"}, {"group": GROUP, "portal": 5}):
        config, problems = parse_config({**SETTINGS, "configItem": wrong})
        assert config.config_item is None and len(problems) == 1 and "configItem" in problems[0], wrong
    # No portal to ask: said, not silently never read.
    config, problems = parse_config({"configItem": {"group": GROUP}})
    assert len(problems) == 1 and "ポータル" in problems[0]
    assert parse_config({})[0].config_item is None


def test_a_servers_error_or_page_is_no_settings_file():
    """(An error answered with 200 was read as a settings file saying nothing, without a problem.)"""
    assert "Token Required" in ci.wrong_answer('{"error": {"code": 499, "message": "Token Required", "details": []}}')
    assert "Web ページ" in ci.wrong_answer("\n <!DOCTYPE html><html></html>")
    assert ci.wrong_answer("[]") and ci.wrong_answer("{") and ci.wrong_answer("")
    assert ci.wrong_answer("{}") == "" and ci.wrong_answer('{"error": "x"}') == "" and ci.wrong_answer('// メモ\n{"layers": [],}') == ""


def test_the_files_a_settings_file_names():
    value = {"requestExports": [{"systems": [{"schema": "./schemas/a.json"}, {"schema": "b\\c.json"}, {"schema": {"type": "object"}}, {"schema": "https://x/y.json"},
                                             {"schema": "../up.json"}, {"schema": "/abs.json"}, {"schema": "C:\\x.json"}, {"schema": "schemas/a.json"}]}], "aiModels": [{"url": "models/x.onnx"}]}
    assert ci.files_of(value) == ["schemas/a.json", "b/c.json"]


# ---- the item's zip

def test_the_zip_keeps_the_versions_before():
    many = [published(n, {**SETTINGS, "defaultBaseMap": str(n)}, files={"schemas/a.json": f"{n}".encode()}, memo=f"メモ {n}") for n in range(1, 15)]
    read = ci.unpack(ci.pack(many))
    assert [p.version.number for p in read] == list(range(14, 3, -1)) and len(read) == ci.KEEP + 1
    assert read[0] == many[-1] and read[-1].files == {"schemas/a.json": b"4"}
    names = zipfile.ZipFile(io.BytesIO(ci.pack(many))).namelist()
    assert "README.txt" in names and "v14/config.json" in names and "v14/files/schemas/a.json" in names
    assert ci.version_of({"number": 0}) is None and ci.version_of({"number": True}) is None and ci.version_of(5) is None


def zip_of(manifest, **files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        for name, text in files.items():
            z.writestr(name.replace("__", "/"), text)
    return out.getvalue()


def test_what_is_no_item_of_mikages_is_refused():
    with pytest.raises(EsriError, match="E104"):
        ci.unpack(b'{"error": {"code": 403, "message": "no"}}')
    for data in (b"", b"MZ", b"PK\x03\x04broken", zip_of({"format": 1, "versions": []}), zip_of({"format": 1, "versions": [{"number": 1}]}), zip_of([]),
                 # A file that would be written outside the copy's folder.
                 zip_of({"format": 1, "versions": [{"number": 1, "files": ["../x"]}]}, **{"v1__config.json": "{}", "v1__files__..__x": "x"})):
        with pytest.raises(ci.BrokenItem):
            ci.unpack(data)
    with pytest.raises(ci.NewerItem, match="新しい MIKAGE"):
        ci.unpack(zip_of({"format": 2, "versions": []}))


# ---- the copies of a PC

def ask_of(portal):
    return EsriClient(portal).ask


def test_a_newer_version_is_kept_and_used_from_the_next_time(tmp_path):
    portal, copies = ConfigPortal(), ci.Copies(str(tmp_path / "c"))
    portal.publish(published(1, {**SETTINGS, "defaultBaseMap": "a"}, files={"schemas/a.json": b"1"}))
    assert copies.remember("base", LINK) == LINK and copies.use() is None and copies.modified() is None

    taken = ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE)
    assert taken.copy.version.number == 1 and taken.why == ""
    assert copies.current() is None and copies.waiting().version.number == 1  # not worked by before it is asked for
    one = copies.use()
    assert json.loads(one.text)["defaultBaseMap"] == "a"
    with open(one.file("./schemas/a.json"), "rb") as f:
        assert f.read() == b"1"
    assert one.file("schemas/none.json") == one.file("../version.json") == ""
    # Nothing new: the item's file is not read again.
    portal.calls.clear()
    assert ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE) == ci.Taken()
    assert portal.calls == [f"/content/items/{ITEM}"]

    portal.publish(published(2, {**SETTINGS, "defaultBaseMap": "b"}), published(1))
    ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE)
    assert copies.current() == one and copies.use().version.number == 2
    portal.publish(published(3), published(2), published(1))
    ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE)
    assert copies.use().version.number == 3
    # The one before stays (another QGIS may read it), the older ones go.
    assert len([n for n in os.listdir(tmp_path / "c") if os.path.isdir(tmp_path / "c" / n)]) == 2 and not os.path.isdir(one.folder)


def test_a_version_of_no_use_here_leaves_the_copy(tmp_path):
    portal, copies = ConfigPortal(), ci.Copies(str(tmp_path / "c"))
    copies.remember("base", LINK)
    portal.publish(published(1))
    ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE)
    copies.use()
    changed = portal.publish(published(2, needs="0.5.0"), published(1))
    taken = ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE)
    assert taken.copy is None and taken.modified == changed and "MIKAGE 0.5.0 以降が必要" in taken.why and "第 2 版" in taken.why
    assert copies.use().version.number == 1
    # Known to be of no use: not read again until it changes.
    assert ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE, changed) == ci.Taken()
    assert ci.take(copies, ask_of(portal), portal.get, LINK, "0.5.0.1", 0).copy.version.number == 2
    portal.publish(ci.Published(ci.Version(3), "{broken"), published(1))
    assert "読み込み不可" in ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE).why
    portal.down = True
    with pytest.raises(UnreachableError):
        ci.take(copies, ask_of(portal), portal.get, LINK, MIKAGE)
    assert copies.current().version.number == 2 or copies.use().version.number == 2


def test_the_copies_follow_what_the_settings_file_names(tmp_path):
    copies = ci.Copies(str(tmp_path / "c"))
    bare = ci.ConfigItem(PORTAL, "", GROUP)
    assert copies.remember("base", bare) == bare
    # Published from here: the ID stays with this PC, until a settings file with the ID comes.
    copies.remember("base", LINK)
    copies.keep(published(1), 5)
    copies.use()
    assert copies.remember("base", bare) == LINK and copies.remember("other.json", LINK) == LINK
    assert copies.link("other.json") == LINK and copies.link("base") is None and copies.current().version.number == 1
    # Another item: the copies of the one before are not its.
    copies.remember("base", ci.ConfigItem(PORTAL, "item9", GROUP))
    assert copies.current() is None and copies.use() is None
    # The settings name none any more.
    assert copies.remember("base", None) is None and not os.path.exists(tmp_path / "c")


def test_a_copy_that_cannot_be_read_is_none(tmp_path):
    copies = ci.Copies(str(tmp_path))
    copies.remember("base", LINK)
    copies.keep(published(1, {"signIn": SIGN_IN, "layers": [{"url": "https://x/y?token=abc&a=1", "token": "t"}]}), 5)
    one = copies.use()
    assert "token" not in one.text and "a=1" in one.text  # never kept on a PC
    with open(os.path.join(one.folder, "config.json"), "w", encoding="utf-8") as f:
        f.write('{"error": {"code": 499}}')
    assert copies.current() is None
    with open(tmp_path / "state.json", "w", encoding="utf-8") as f:
        f.write("[")
    assert copies.current() is None and copies.link("base") is None


# ---- publishing from the builder

def ask(page, method, path, body=None):
    status, value = page.handle(method, "/" + path, {}, body)
    return status, value


def test_the_first_publishing_makes_the_item_and_shares_it():
    portal = ConfigPortal()
    env = Env(portal)
    page = ConfigPage(env)
    status, state = ask(page, "GET", "state")
    assert status == 200 and state["now"] is None and state["history"] == [] and state["config"] == SETTINGS and state["problem"] == ""

    status, answer = ask(page, "POST", "publish", {"config": {**SETTINGS, "defaultBaseMap": "std"}, "memo": " 最初 ", "base": 0})
    assert status == 200, answer
    assert answer["version"]["number"] == 1 and answer["version"]["memo"] == "最初" and answer["version"]["by"] == portal.user
    item = portal.items[ITEM]
    assert item["access"] == "org" and item["groups"] == [GROUP] and item["owner"] == portal.user
    # The settings say where they are kept, for the next zip.
    kept = json.loads(portal.versions()[0].text)
    assert kept["configItem"] == {"group": GROUP, "id": ITEM} and kept == answer["config"] and kept["defaultBaseMap"] == "std"
    assert env.item == LINK and env.told[0][0] == LINK and env.told[0][2] == item["modified"]
    assert answer["page"] == f"{PORTAL}/home/item.html?id={ITEM}"


def test_a_member_of_the_group_publishes_the_next_and_goes_back():
    portal = ConfigPortal()
    portal.publish(published(1, {**SETTINGS, "defaultBaseMap": "a"}, files={"schemas/a.json": b"1"}))
    env = Env(portal)  # the settings file handed out before the item was made: found by its group
    page = ConfigPage(env)
    _, state = ask(page, "GET", "state")
    assert env.item == LINK and state["now"]["number"] == 1 and state["config"]["defaultBaseMap"] == "a" and state["files"] == ["schemas/a.json"]
    new = {**state["config"], "defaultBaseMap": "b", "requestExports": [{"schema": "schemas/a.json"}]}
    status, answer = ask(page, "POST", "publish", {"config": new, "memo": "b に", "base": 1})
    assert status == 200, answer
    now, before = portal.versions()
    assert now.version.number == 2 and now.files == {"schemas/a.json": b"1"} and before.version.number == 1
    assert "/share" not in "".join(portal.calls)  # the owner's, not a member's to change

    _, state = ask(page, "GET", "state")
    assert [v["number"] for v in state["history"]] == [1]
    _, old = ask(page, "POST", "version", {"number": 1})
    assert old["config"]["defaultBaseMap"] == "a" and base64.b64decode(old["files"]["schemas/a.json"]) == b"1"
    assert ask(page, "POST", "version", {"number": 7})[0] == 404
    status, answer = ask(page, "POST", "publish", {"config": old["config"], "files": old["files"], "memo": "第 1 版に戻す", "base": 2})
    assert status == 200 and [p.version.number for p in portal.versions()] == [3, 2, 1]


def test_somebody_published_meanwhile():
    portal = ConfigPortal()
    portal.publish(published(1))
    page = ConfigPage(Env(portal))
    portal.publish(published(2, by="hana@CORP"), published(1))
    before = portal.items[ITEM]["data"]
    status, answer = ask(page, "POST", "publish", {"config": SETTINGS, "base": 1})
    assert status == 409 and "第 2 版" in answer["error"]["message"] and "hana@CORP" in answer["error"]["message"]
    assert portal.items[ITEM]["data"] == before


def test_what_is_not_published():
    portal = ConfigPortal()
    portal.publish(published(1, needs="0.4.0"))
    page = ConfigPage(Env(portal))
    for config, why in (({**SETTINGS, "layers": [{"token": "x"}]}, "token"), ({**SETTINGS, "requestExports": [{"schema": "schemas/none.json"}]}, "schemas/none.json"),
                        # Settings that would keep every PC from reading the next version.
                        ({"configItem": {"group": GROUP}}, "signIn"), ([], "config")):
        status, answer = ask(page, "POST", "publish", {"config": config, "base": 1})
        assert status == 400 and why in answer["error"]["message"], answer
    assert ask(page, "POST", "publish", {"config": SETTINGS, "base": 1, "needs": "9.9"})[0] == 400
    for files in ({"../x": "YQ=="}, {"a.json": "*"}, {"a.json": 5}):
        assert ask(page, "POST", "publish", {"config": SETTINGS, "base": 1, "files": files})[0] == 400
    assert [p.version.number for p in portal.versions()] == [1]
    # Put in the portal by hand: a good one goes over it.
    portal.items[ITEM]["data"] = b"PK broken"
    _, state = ask(page, "GET", "state")
    assert state["now"] is None and "zip" in state["problem"] and state["config"] == SETTINGS
    page.env.known = 4
    status, answer = ask(page, "POST", "publish", {"config": SETTINGS, "base": 0, "needs": MIKAGE})
    assert status == 200 and answer["version"]["number"] == 5 and answer["version"]["needs"] == MIKAGE
    # One a newer MIKAGE wrote is not written over.
    portal.items[ITEM]["data"] = zip_of({"format": 2, "versions": []})
    assert ask(page, "POST", "publish", {"config": SETTINGS, "base": 0})[0] == 409


def test_only_the_groups_members(monkeypatch):
    portal = ConfigPortal()
    portal.publish(published(1))
    del portal.members[GROUP][portal.user]
    env = Env(portal)
    status, answer = ask(ConfigPage(env), "GET", "state")
    assert status == 403 and "開発者グループ" in answer["error"]["message"]
    # Added to the group since: seen at once.
    portal.members[GROUP][portal.user] = "member"
    assert ask(ConfigPage(env), "GET", "state")[0] == 200
    env.item = None
    assert ask(ConfigPage(env), "GET", "state")[0] == 404
    env.item = ci.ConfigItem(PORTAL, ITEM, "")
    assert ask(ConfigPage(env), "GET", "state")[0] == 403
    env.item = LINK
    assert ask(ConfigPage(env), "GET", "nothing")[0] == 404


def test_a_group_that_is_not_given_the_item_is_said_and_the_item_is_not_made_twice():
    portal = ConfigPortal()
    portal.closed.add(GROUP)
    env = Env(portal)
    page = ConfigPage(env)
    with pytest.raises(EsriError) as error:
        ask(page, "POST", "publish", {"config": SETTINGS, "base": 0})
    assert "開発者グループ" in str(error.value) and list(portal.items) == [ITEM] and env.told == []
    portal.closed.clear()
    _, state = ask(page, "GET", "state")
    status, answer = ask(page, "POST", "publish", {"config": SETTINGS, "base": state["now"]["number"]})
    assert status == 200 and list(portal.items) == [ITEM] and portal.items[ITEM]["groups"] == [GROUP]


def test_the_page_is_told_mikages_problems_and_where_the_files_are():
    portal = ConfigPortal()
    portal.publish(published(1, files={"now.json": b"1"}))
    env = Env(portal)
    env.files["beside.json"] = b"2"
    config = {**SETTINGS, "imageCatalogs": 1, "requestExports": [{"schema": s} for s in ("now.json", "beside.json", "sent.json", "none.json")]}
    status, answer = ask(ConfigPage(env), "POST", "problems", {"config": config, "files": {"sent.json": "YQ=="}})
    assert status == 200 and {f["path"]: f["from"] for f in answer["files"]} == {"now.json": "now", "beside.json": "beside", "sent.json": "sent", "none.json": "missing"}
    assert any("imageCatalogs" in p for p in answer["problems"])
    # 接続と表の点検 with the settings on the page (its levels are the ones the page looks for).
    portal.other = FakeEsri()
    status, answer = ask(ConfigPage(env), "POST", "check", {"config": {**SETTINGS, "browser": "chrome", "users": "https://gis.example/arcgis/rest/services/M/FeatureServer/54"}})
    assert status == 200 and [r["level"] for r in answer["results"]] == ["問題"] and answer["results"][0]["findings"][0]["text"]
    assert (health.OK, health.NOTE, health.PROBLEM) == ("OK", "注意", "問題")


# ---- the tools without QGIS

def test_the_tools_without_qgis_work_by_the_portals_too(tmp_path, monkeypatch, caplog):
    """定期照合 and 観測記録の取り込み (core/job_settings.py): the portal's version, the copy when it is away, else the file."""
    import argparse
    import logging

    from mikage.core import job_settings

    portal = ConfigPortal()
    monkeypatch.setattr(job_settings, "signed_client", lambda config, signed, context, transport, log: EsriClient(portal))
    monkeypatch.setattr(job_settings, "signed_get", lambda signed, context, agent="": portal.get)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({**SETTINGS, "configItem": {"group": GROUP, "id": ITEM}, "browser": "default"}), encoding="utf-8")
    log = logging.getLogger("mikage.scheduled_follow")
    args = argparse.Namespace(config=str(path), folder=str(tmp_path / "work"), user="", credential="", editor="")

    def read():
        caplog.clear()
        with caplog.at_level(logging.INFO, "mikage.scheduled_follow"):
            return job_settings.read_settings(args, None, log).browser, caplog.text

    portal.down = True
    browser, text = read()
    assert browser == "default" and "手元の設定ファイルで実行" in text
    portal.down = False
    portal.publish(published(1, {**SETTINGS, "browser": "chrome"}))
    browser, text = read()
    assert browser == "chrome" and "ポータルの第 1 版" in text
    portal.down = True
    browser, text = read()
    assert browser == "chrome" and "確認不可" in text and "ポータルの第 1 版" in text
    path.write_text("{}", encoding="utf-8")
    assert read()[0] != "chrome" and not (tmp_path / "work" / "portal_config").exists()
