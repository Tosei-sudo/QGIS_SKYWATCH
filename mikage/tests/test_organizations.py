"""
組織台帳 (tsudo, 2026-11-30: 「組織を管理したい。モノがどこ所属とか、ネームド
エリアがどの組織と関係あるか、建物もそう」): the settings, the tree of
organisations, the links with their dates, a record's organisation at its
image's time (its own, else its thing's, else its known individual's), the
individuals' 所属 text matched to organisations, and the reads and writes.
"""
import pytest

from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, EsriError
from mikage.core.organizations import (
    BUILDING, DAY_MS, KINDS_FOR, MEMBER, NAMED_AREA, OBSERVATION, THING, OrgBook, OrgLink, Organization, aliases_of, check_org,
    delete_links, delete_org, delete_problems, link_text, load_book, match_texts, new_org_id, resolve, same_text, save_links,
    save_org,
)
from mikage.tests.fake_esri import FakeEsri, FakeLayer

ORGS = "https://x/arcgis/rest/services/Organizations/FeatureServer/0"
LINKS = "https://x/arcgis/rest/services/Organizations/FeatureServer/1"
S, T, I = "esriFieldTypeString", "esriFieldTypeDate", "esriFieldTypeSmallInteger"
NOW = 1_764_000_000_000
TRACK = {"CREATED_USER": S, "CREATED_DATE": T, "UPDATED_USER": S, "UPDATED_DATE": T}
ORG_TYPES = {"ORG_ID": S, "ORG_NAME": S, "ORG_NAME_EN": S, "NAME_KANA": S, "NAME_ALIAS": S, "PARENT_ID": S, "ORG_KIND": S,
             "COUNTRY_CODE": S, "ACTIVE": I, "SORT_ORDER": "esriFieldTypeInteger", "NOTE": S, **TRACK}
LINK_TYPES = {"LINK_ID": S, "ORG_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "ITEM_LABEL": S, "LINK_KIND": S, "START_AT": T, "END_AT": T,
              "SOURCE": S, "NOTE": S, **TRACK}


def book_of(links=()):
    orgs = [Organization("ORG-NAVY", "サンプル海軍", name_en="Sample Navy", order=1),
            Organization("ORG-G1", "第1支援群", aliases=("1SG",), parent="ORG-NAVY", order=1),
            Organization("ORG-G2", "第2支援群", parent="ORG-NAVY", order=2),
            Organization("ORG-D11", "第11隊", parent="ORG-G1"),
            Organization("ORG-YARD", "サンプル造船", kind="企業", order=2)]
    return OrgBook(orgs, list(links))


def setup(links=True):
    fake = FakeEsri()
    orgs = fake.add_layer(ORGS, FakeLayer(dict(ORG_TYPES), ""))
    table = fake.add_layer(LINKS, FakeLayer(dict(LINK_TYPES), ""))
    config, problems = parse_config({"organizations": {"url": ORGS, **({"links": LINKS} if links else {})}})
    assert problems == []
    return EsriClient(fake), config.organizations, orgs, table


def test_settings():
    c, problems = parse_config({"organizations": ORGS})
    assert problems == [] and c.organizations.table.url == ORGS and c.organizations.links is None
    assert c.organizations.table.fields["parent"] == "PARENT_ID"
    c, problems = parse_config({"organizations": {"url": ORGS, "fields": {"name": "NAME"}, "links": {"url": LINKS, "fields": {"kind": "REL"}}}})
    assert problems == [] and c.organizations.table.fields["name"] == "NAME" and c.organizations.links.fields["kind"] == "REL"
    assert c.organizations.links.fields["item"] == "ITEM_ID"
    c, problems = parse_config({"organizations": {"url": ORGS, "bogus": 1}})
    assert c.organizations is not None and any("bogus" in p for p in problems)
    c, problems = parse_config({"organizations": "https://x/arcgis/rest/services/Organizations/MapServer/0"})
    assert c.organizations is None and problems
    c, problems = parse_config({"organizations": 3})
    assert c.organizations is None and problems
    c, problems = parse_config({})
    assert c.organizations is None


def test_ids_names_and_search():
    assert new_org_id().startswith("ORG-") and len(new_org_id()) == len("ORG-1A2B3C4D") and new_org_id() != new_org_id()
    assert aliases_of("1SG、第一支援群, 1sg ;旧名") == ("1SG", "第一支援群", "旧名")
    assert same_text("ＪＭＳＤＦ  第1") == same_text("jmsdf 第1")
    book = book_of()
    assert [o.id for o in book.by_name("1sg")] == ["ORG-G1"] and [o.id for o in book.by_name("sample navy")] == ["ORG-NAVY"]
    assert book.by_name("支援群") == []
    assert [o.id for o in book.search("支援 1sg")] == ["ORG-G1"]
    assert "企業" in book.kinds_in_use() and book.kinds_in_use()[0] == "軍"


def test_the_tree():
    book = book_of()
    assert [(d, o.id) for d, o in book.tree()] == [(0, "ORG-NAVY"), (1, "ORG-G1"), (2, "ORG-D11"), (1, "ORG-G2"), (0, "ORG-YARD")]
    # Searching keeps those above what it finds.
    assert [(d, o.id) for d, o in book.tree(lambda o: o.id == "ORG-D11")] == [(0, "ORG-NAVY"), (1, "ORG-G1"), (2, "ORG-D11")]
    assert book.label("ORG-D11") == "第11隊（第1支援群 ▸ サンプル海軍）" and book.label("ORG-NAVY") == "サンプル海軍"
    assert book.label("ORG-GONE") == "ORG-GONE"
    assert {o.id for o in book.descendants("ORG-NAVY")} == {"ORG-G1", "ORG-G2", "ORG-D11"}
    # A loop (A under B under A) is shown, at the top, and stops the chain.
    loop = OrgBook([Organization("A", "甲", parent="B"), Organization("B", "乙", parent="A")])
    assert sorted(o.id for _d, o in loop.tree()) == ["A", "B"] and [o.id for o in loop.chain("A")] == ["A", "B"]


def test_checks_before_saving_and_deleting():
    book = book_of([OrgLink("ORG-YARD", MEMBER, "M1")])
    assert check_org(Organization("ORG-NEW", "新しい", parent="ORG-G1"), book) == []
    assert check_org(Organization("ORG-NEW", " "), book) == ["名前が必要"]
    assert check_org(Organization("org-g1", "重複"), book) == ["組織ID「org-g1」は使用中"]
    g1 = book.find("ORG-G1")
    assert check_org(Organization("ORG-G1", "第1支援群", parent="ORG-D11"), book, g1) == ["上位に自分の下の組織は選べない"]
    assert check_org(Organization("ORG-G1", "第1支援群", parent="ORG-G1"), book, g1) == ["上位に自分自身は選べない"]
    assert check_org(Organization("ORG-G1", "第1支援群", parent="ORG-NONE"), book, g1) == ["上位の組織「ORG-NONE」がない"]
    assert delete_problems(book.find("ORG-YARD"), book) == ["紐付けが 1 件ある"]
    assert delete_problems(book.find("ORG-G1"), book) == ["下に 1 組織ある"]
    assert delete_problems(book.find("ORG-G2"), book) == []


def test_links_hold_between_their_dates():
    start, end = NOW - 10 * DAY_MS, NOW
    x = OrgLink("ORG-G1", MEMBER, "M1", kind="所属", start=start, end=end)
    assert not x.covers(start - 1) and x.covers(start) and x.covers(end + DAY_MS - 1) and not x.covers(end + DAY_MS)
    assert x.is_past(end + DAY_MS) and not x.is_past(end)
    assert OrgLink("ORG-G1", MEMBER, "M1").covers(0)
    book = book_of([x])
    assert link_text(book, x).startswith("第1支援群（サンプル海軍）・所属（")
    assert link_text(book, x, with_dates=False) == "第1支援群（サンプル海軍）・所属"
    assert set(KINDS_FOR) >= {MEMBER, THING, OBSERVATION, NAMED_AREA, BUILDING}


def test_a_record_takes_its_own_else_its_things_else_its_individuals():
    """tsudo 2026-11-30: 「例外だけ記録に付けられる」・「個体には紐付けて、モノも紐付けられて」."""
    moved = NOW - 30 * DAY_MS
    book = book_of([
        OrgLink("ORG-G1", MEMBER, "M1", kind="所属", end=moved),
        OrgLink("ORG-G2", MEMBER, "M1", kind="所属", start=moved + DAY_MS),
        OrgLink("ORG-YARD", THING, "T2", kind="所属"),
        OrgLink("ORG-YARD", OBSERVATION, "R3", kind="関与"),
    ])
    levels = lambda obs, thing: [(OBSERVATION, obs, ""), (THING, thing, "モノ"), (MEMBER, "M1", "個体「△△」")]  # noqa: E731
    # The individual's group at each image's time.
    r = resolve(book, levels("R1", "T1"), NOW - 60 * DAY_MS)
    assert [x.org for x in r.links] == ["ORG-G1"] and r.source == "個体「△△」" and r.level == MEMBER
    assert [x.org for x in resolve(book, levels("R1", "T1"), NOW).links] == ["ORG-G2"]
    # The thing's link comes before the individual's; the record's own before both.
    r = resolve(book, levels("R1", "T2"), NOW)
    assert [x.org for x in r.links] == ["ORG-YARD"] and r.source == "モノ"
    r = resolve(book, levels("R3", "T1"), NOW)
    assert [x.org for x in r.links] == ["ORG-YARD"] and r.source == "" and r.level == OBSERVATION
    assert resolve(book, [(OBSERVATION, "R9", ""), (THING, "", "モノ")]).links == []


def test_the_individuals_texts_are_matched_to_organisations():
    book = book_of([OrgLink("ORG-G1", MEMBER, "M2", kind="所属")])
    found = match_texts(book, [("M1", "△△", "第1支援群"), ("M2", "□□", "１ＳＧ"), ("M3", "◇◇", "第9艦隊"), ("M4", "××", ""),
                               ("M5", "○○", "第1支援群 ")])
    assert [(m.text, m.found.id if m.found else None, [i for i, _ in m.members]) for m in found] == [
        ("第1支援群", "ORG-G1", ["M1", "M5"]), ("第9艦隊", None, ["M3"])]


def test_organisations_are_saved_read_and_deleted(monkeypatch):
    monkeypatch.setenv("USERNAME", "佐藤")
    client, s, orgs, _links = setup()
    navy = save_org(client, s, Organization("ORG-NAVY", "サンプル海軍", aliases=("SN", "海軍"), kind="軍", country="JP", order=1))
    assert navy.oid == 1 and orgs.rows[0]["attributes"]["NAME_ALIAS"] == "SN, 海軍" and orgs.rows[0]["attributes"]["ACTIVE"] == 1
    g1 = save_org(client, s, Organization("ORG-G1", "第1支援群", parent="ORG-NAVY", active=False))
    # Saved again without its object id (an answer lost on the way): updated, not added twice.
    again = save_org(client, s, Organization("ORG-G1", "第1支援群（改）", parent="ORG-NAVY"))
    assert again.oid == g1.oid and len(orgs.rows) == 2 and orgs.rows[1]["attributes"]["ORG_NAME"] == "第1支援群（改）"
    book = load_book(client, s)
    assert [o.id for o in book.orgs] == ["ORG-NAVY", "ORG-G1"] and book.find("org-navy").aliases == ("SN", "海軍")
    assert book.find("ORG-G1").active and book.has_links and book.links == []
    assert "start" in book.link_fields and "id" in book.link_fields
    with pytest.raises(ValueError):
        save_org(client, s, Organization("ORG-X", " "))
    delete_org(client, s, book.find("ORG-G1"))
    assert [r["attributes"]["ORG_ID"] for r in orgs.rows] == ["ORG-NAVY"]


def test_links_are_saved_updated_and_taken_away(monkeypatch):
    monkeypatch.setenv("USERNAME", "佐藤")
    client, s, _orgs, table = setup()
    saved = save_links(client, s, [OrgLink("ORG-G1", MEMBER, "M1", label="△△", kind="所属", start=NOW),
                                   OrgLink("ORG-G1", NAMED_AREA, "NA-000102", label="横須賀本港", kind="拠点")])
    assert [x.oid for x in saved] == [1, 2] and all(x.id for x in saved) and saved[0].created_by == "佐藤"
    row = table.rows[0]["attributes"]
    assert row["ITEM_TYPE"] == "member" and row["ITEM_ID"] == "M1" and row["START_AT"] == NOW and row["LINK_ID"] == saved[0].id
    # Ended: its END_AT set on the same row.
    ended = save_links(client, s, [OrgLink(**{**saved[0].__dict__, "end": NOW + DAY_MS})])
    assert ended[0].oid == 1 and table.rows[0]["attributes"]["END_AT"] == NOW + DAY_MS and len(table.rows) == 2
    book = load_book(client, s)
    assert [x.org for x in book.links_of(MEMBER, "M1")] == ["ORG-G1"] and book.link_count("ORG-G1") == 2
    assert delete_links(client, s, book.links_of(NAMED_AREA, "NA-000102")) == 1 and len(table.rows) == 1
    with pytest.raises(ValueError):
        save_links(client, s, [OrgLink("ORG-G1", "ship", "M1")])


def test_without_the_link_table():
    client, s, _orgs, _links = setup(links=False)
    book = load_book(client, s)
    assert not book.has_links and book.links_of(MEMBER, "M1") == []
    with pytest.raises(EsriError) as e:
        save_links(client, s, [OrgLink("ORG-G1", MEMBER, "M1")])
    assert e.value.code == "E703"


def test_a_table_without_its_needed_attributes():
    fake = FakeEsri()
    fake.add_layer(ORGS, FakeLayer({"ORG_NAME": S}, ""))
    config, _ = parse_config({"organizations": ORGS})
    with pytest.raises(EsriError) as e:
        load_book(EsriClient(fake), config.organizations)
    assert e.value.code == "E704" and "ORG_ID" in str(e.value)
