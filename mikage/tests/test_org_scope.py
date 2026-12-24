"""
組織で絞る (tsudo 2026-12-02: 「観測記録ドックのモノの選択が、分類が増えると
大変になってくるので、所属組織でフィルターする方法があってもいいかも」):
what an organisation (and those under it) has of the classification at a time —
its individuals, its things' classes and the classes linked to it — and the
organisations the form's 「組織」 offers.
"""
from mikage.core.obs.org_scope import org_scope, orgs_with_classes
from mikage.core.obs.taxonomy import Member, Taxon
from mikage.core.organizations import CLASS, DAY_MS, ITEM_LABELS, ITEM_TYPES, KINDS_FOR, MEMBER, THING, OrgBook, OrgLink, Organization

NOW = 1_764_000_000_000

NAVY, FLEET, GROUP1, GROUP2, AIR, YARD = "ORG-N", "ORG-F", "ORG-G1", "ORG-G2", "ORG-A", "ORG-Y"
ORGS = [Organization(NAVY, "海軍"), Organization(FLEET, "艦隊", parent=NAVY), Organization(GROUP1, "第1群", parent=FLEET),
        Organization(GROUP2, "第2群", parent=FLEET), Organization(AIR, "航空隊", parent=NAVY), Organization(YARD, "造船所")]


def member(name, i):
    return Member(name, id=f"m-{i}")


TAXA = [
    Taxon(["船舶"], id="c-ship"),
    Taxon(["船舶", "護衛艦"], id="c-dd"),
    Taxon(["船舶", "護衛艦", "あ級"], id="c-a", members=["あ1", "あ2", "あ3"],
          member_info={"あ1": member("あ1", 1), "あ2": member("あ2", 2), "あ3": member("あ3", 3)}),
    Taxon(["船舶", "護衛艦", "い級"], id="c-i", members=["い1"], member_info={"い1": member("い1", 4)}),
    Taxon(["船舶", "補給艦"], id="c-ao", members=["う1"], member_info={"う1": member("う1", 5)}),
    Taxon(["航空機"], id="c-air"),
    Taxon(["航空機", "哨戒機"], id="c-mpa"),
    Taxon(["航空機", "哨戒機", "P-1"], id="c-p1"),
    Taxon(["航空機", "哨戒機", "P-3C"], id="c-p3", members=["5001"], member_info={"5001": member("5001", 6)}),
    Taxon(["車両"], id="c-car"),
]


def link(org, kind, item, start=None, end=None):
    return OrgLink(org=org, type=kind, item=item, start=start, end=end)


def book(*links):
    return OrgBook(orgs=list(ORGS), links=list(links))


def test_a_class_is_an_item_an_organisation_uses():
    assert CLASS in ITEM_TYPES and ITEM_LABELS[CLASS] == "分類" and KINDS_FOR[CLASS][0] == "使用"


def test_the_individuals_of_an_organisation_and_those_under_it_and_their_classes():
    b = book(link(GROUP1, MEMBER, "m-1"), link(GROUP2, MEMBER, "m-2"), link(GROUP2, MEMBER, "m-5"))
    one = org_scope(b, GROUP1, TAXA, at=NOW)
    assert one.keeps_member(["船舶", "護衛艦", "あ級"], "あ1") and not one.keeps_member(["船舶", "護衛艦", "あ級"], "あ2")
    # Its class and those above it are kept (the levels lead down to it); another class is not.
    assert one.keeps_class(["船舶"]) and one.keeps_class(["船舶", "護衛艦"]) and one.keeps_class(["船舶", "護衛艦", "あ級"])
    assert not one.keeps_class(["船舶", "護衛艦", "い級"]) and not one.keeps_class(["船舶", "補給艦"]) and not one.keeps_class(["航空機"])
    assert one.members_under(TAXA, ["船舶"]) == [(["船舶", "護衛艦", "あ級"], "あ1")]
    # The fleet has both groups' individuals, in the classification's order.
    fleet = org_scope(b, FLEET, TAXA, at=NOW)
    assert fleet.members_under(TAXA, []) == [(["船舶", "護衛艦", "あ級"], "あ1"), (["船舶", "護衛艦", "あ級"], "あ2"),
                                             (["船舶", "補給艦"], "う1")]
    assert fleet.keeps(["船舶", "補給艦"]) and fleet.keeps(["船舶", "補給艦"], "う1") and not fleet.keeps(["航空機"])
    # Nothing linked: nothing kept (the form says so).
    assert org_scope(b, YARD, TAXA, at=NOW).is_empty() and not org_scope(b, YARD, TAXA, at=NOW).keeps_class(["船舶"])


def test_links_count_at_the_images_time():
    moved = NOW - 30 * DAY_MS
    b = book(link(GROUP1, MEMBER, "m-1", end=moved), link(GROUP2, MEMBER, "m-1", start=moved + DAY_MS))
    before, after = NOW - 100 * DAY_MS, NOW
    assert org_scope(b, GROUP1, TAXA, at=before).keeps_member(["船舶", "護衛艦", "あ級"], "あ1")
    assert not org_scope(b, GROUP1, TAXA, at=after).keeps_member(["船舶", "護衛艦", "あ級"], "あ1")
    assert org_scope(b, GROUP2, TAXA, at=after).keeps_member(["船舶", "護衛艦", "あ級"], "あ1")


def test_a_class_linked_keeps_the_classes_below_and_its_individuals_not_linked_elsewhere():
    # 哨戒機 used by the air wing: P-1 (no individuals known) and P-3C are its; 5001 is of another unit now.
    b = book(link(AIR, CLASS, "c-mpa"), link(GROUP1, MEMBER, "m-6"))
    air = org_scope(b, AIR, TAXA, at=NOW)
    assert air.keeps_class(["航空機"]) and air.keeps_class(["航空機", "哨戒機"]) and air.keeps_class(["航空機", "哨戒機", "P-1"])
    assert not air.keeps_class(["船舶"])
    assert not air.keeps_member(["航空機", "哨戒機", "P-3C"], "5001")
    # Not linked anywhere: an individual of a class the organisation uses is its.
    b = book(link(AIR, CLASS, "c-mpa"))
    assert org_scope(b, AIR, TAXA, at=NOW).members_under(TAXA, ["航空機"]) == [(["航空機", "哨戒機", "P-3C"], "5001")]
    # Its own link elsewhere ended: the class's holds again.
    b = book(link(AIR, CLASS, "c-mpa"), link(GROUP1, MEMBER, "m-6", end=NOW - 10 * DAY_MS))
    assert org_scope(b, AIR, TAXA, at=NOW).keeps_member(["航空機", "哨戒機", "P-3C"], "5001")
    # The navy above the air wing has it too.
    assert org_scope(b, NAVY, TAXA, at=NOW).keeps_class(["航空機", "哨戒機", "P-1"])


def test_a_class_below_a_linked_one_that_is_linked_to_another_organisation_is_not_kept():
    # tsudo 2026-12-25: 「リストボックスに組織のフィルターが反映されない」: 護衛艦 is the air wing's, い級 under it the yard's.
    # A record of い級 is the yard's (the nearest class's: core/organizations.resolve), so the wing's list has あ級 only.
    dd, a, i = ["船舶", "護衛艦"], ["船舶", "護衛艦", "あ級"], ["船舶", "護衛艦", "い級"]
    b = book(link(AIR, CLASS, "c-dd"), link(YARD, CLASS, "c-i"))
    air, yard = org_scope(b, AIR, TAXA, at=NOW), org_scope(b, YARD, TAXA, at=NOW)
    assert air.keeps_class(["船舶"]) and air.keeps_class(dd) and air.keeps_class(a) and not air.keeps_class(i)
    assert air.members_under(TAXA, ["船舶"]) == [(a, "あ1"), (a, "あ2"), (a, "あ3")]
    assert yard.keeps_class(dd) and yard.keeps_class(i) and not yard.keeps_class(a)
    assert yard.members_under(TAXA, ["船舶"]) == [(i, "い1")]
    # Linked to both, to a unit under it, or one of the wing's individuals in it: kept.
    assert org_scope(book(*b.links, link(AIR, CLASS, "c-i")), AIR, TAXA, at=NOW).keeps_class(i)
    under = book(link(NAVY, CLASS, "c-dd"), link(GROUP1, CLASS, "c-i"))
    assert org_scope(under, NAVY, TAXA, at=NOW).keeps_class(i) and org_scope(under, NAVY, TAXA, at=NOW).keeps_member(i, "い1")
    assert org_scope(book(*b.links, link(AIR, MEMBER, "m-4")), AIR, TAXA, at=NOW).keeps_class(i)
    # The other's link ended before the image: the class above's holds again.
    ended = book(link(AIR, CLASS, "c-dd"), link(YARD, CLASS, "c-i", end=NOW - 10 * DAY_MS))
    assert org_scope(ended, AIR, TAXA, at=NOW).keeps_class(i)
    # The classes below the other's go with it, down to one linked to the organisation again.
    b = book(link(AIR, CLASS, "c-ship"), link(YARD, CLASS, "c-dd"), link(AIR, CLASS, "c-a"))
    air = org_scope(b, AIR, TAXA, at=NOW)
    assert air.keeps_class(dd) and air.keeps_class(a) and not air.keeps_class(i) and air.keeps_class(["船舶", "補給艦"])


def test_a_things_class_is_kept():
    b = book(link(GROUP2, THING, "obj-1"))
    things = [("obj-1", "船舶 > 補給艦"), ("obj-2", "航空機 > 哨戒機")]
    scope = org_scope(b, GROUP2, TAXA, things, at=NOW)
    assert scope.keeps_class(["船舶", "補給艦"]) and scope.keeps_class(["船舶"]) and not scope.keeps_class(["航空機"])
    # A thing does not make its class's individuals the organisation's.
    assert not scope.keeps_member(["船舶", "補給艦"], "う1")


def test_the_organisations_offered_are_those_with_individuals_things_or_classes_and_above():
    b = book(link(GROUP1, MEMBER, "m-1"), link(AIR, CLASS, "c-p1"), link(YARD, "namedArea", "NA-1"), link(GROUP2, MEMBER, "gone"))
    assert orgs_with_classes(b, TAXA) == {GROUP1.casefold(), FLEET.casefold(), NAVY.casefold(), AIR.casefold()}
    # A thing linked: offered (the things known, when given, are looked at).
    b = book(link(YARD, THING, "obj-1"))
    assert orgs_with_classes(b, TAXA) == {YARD.casefold()}
    assert orgs_with_classes(b, TAXA, [("obj-1", "船舶")]) == {YARD.casefold()}
    assert orgs_with_classes(b, TAXA, [("obj-9", "船舶")]) == set()
