"""
判読と同定 (tsudo 2026-12-05, 観測記録の品質保証): each record keeps the kind
as read in its image (判読の種別, READ_KIND) while the thing's kind (同定)
is written back on all its records when found out later; the 点検's
「判読と矛盾」; exports and scripts.
"""
import json

from mikage.core import audit
from mikage.core.obs.api import record_out
from mikage.core.obs.book import FormValues
from mikage.core.obs.class_ids import ClassMark, plan_sync
from mikage.core.obs.export import ExportColumn, ExportContext, ExportFilter, ExportFormat, items_of, render, settings_for
from mikage.core.obs.model import read_kind_of
from mikage.core.obs.self_check import READ_CONFLICT, CheckSettings, check_image, conflicts_with
from mikage.core.obs.taxonomy import Taxon, with_ids
from mikage.tests.test_obs_class_id import IZUMO, SHIP, book, classes, day, id_of, obs  # noqa: F401


def test_a_new_record_keeps_what_it_was_read_as(book):
    r = book.submit(139.7, 35.6, FormValues(object="あおば", kind="船舶 > 支援船"))
    assert r.read_kind == "船舶 > 支援船"
    book.reload()
    assert book.record(r.id).read_kind == "船舶 > 支援船"
    # A record kept before the column: its kind is what it was read as.
    assert read_kind_of(obs(read_kind="")) == "船舶 > 支援船"


def test_identifying_the_thing_rewrites_its_kind_but_not_what_each_record_read(book, monkeypatch):
    logged = []
    monkeypatch.setattr(audit, "record", lambda *a, **k: logged.append((a, k)))
    sar = book.submit(139.7, 35.6, FormValues(object="不明船", kind="船舶"))
    later = book.submit(139.7, 35.6, FormValues(object="不明船", kind="船舶"), source=sar)
    assert later.object_id == sar.object_id
    assert book.rename(sar.object_id, "いずも", "船舶 > 護衛艦", basis="光学で艦番号 183 を確認", confidence="確定")
    rows = [o for o in book.records if o.object_id == sar.object_id]
    assert {(o.kind, o.read_kind) for o in rows} == {("船舶 > 護衛艦", "船舶")}
    assert "と同定" in book.said[-1]
    [(args, kw)] = [x for x in logged if x[0][:2] == ("edit", "identify")]
    assert kw["detail"]["from"] == "船舶" and kw["detail"]["to"] == "船舶 > 護衛艦" and kw["detail"]["basis"] == "光学で艦番号 183 を確認"
    assert kw["count"] == 2
    # Only a new name: no 同定.
    logged.clear()
    assert book.rename(sar.object_id, "DDH-183", None)
    assert not [x for x in logged if x[0][:2] == ("edit", "identify")]


def test_correcting_the_kind_in_the_form_or_together_is_a_new_reading(book):
    r = book.submit(139.7, 35.6, FormValues(object="あおば", kind="船舶"))
    book.rename(r.object_id, "あおば", "航空機")
    r = book.record(r.id)
    assert (r.kind, r.read_kind) == ("航空機", "船舶")
    # Saved again with its kind as it is: what it read stays.
    again = book.submit(r.lon, r.lat, FormValues(object="あおば", kind="航空機", activity="停泊"), editing=r)
    assert (again.kind, again.read_kind) == ("航空機", "船舶")
    # The kind changed in the form: read again (訂正).
    again = book.submit(r.lon, r.lat, FormValues(object="あおば", kind="船舶 > 支援船"), editing=again)
    assert (again.kind, again.read_kind) == ("船舶 > 支援船", "船舶 > 支援船")
    # 一括編集 too.
    book.update_many([again.id], kind="船舶 > 護衛艦")
    assert book.record(again.id).read_kind == "船舶 > 護衛艦"


def test_merging_keeps_what_each_record_read(book):
    a = book.submit(139.7, 35.6, FormValues(object="不明船", kind="船舶"))
    b = book.submit(139.71, 35.6, FormValues(object="いずも", kind="船舶 > 護衛艦"))
    assert book.merge(a.object_id, b.object_id)
    moved = book.record(a.id)
    assert (moved.kind, moved.read_kind) == ("船舶 > 護衛艦", "船舶")


def test_a_class_renamed_or_removed_takes_the_read_kinds_with_it(book):
    r = book.submit(139.7, 35.6, FormValues(object="補給艦", kind="船舶 > 支援船 > 補給艦"))
    other = book.submit(139.71, 35.6, FormValues(object="謎", kind="船舶 > 支援船"))
    book.rename(other.object_id, "謎", "航空機")
    assert book.update_class(SHIP, name="補助艦") == ["船舶", "補助艦"]
    assert (book.record(r.id).kind, book.record(r.id).read_kind) == ("船舶 > 補助艦 > 補給艦", "船舶 > 補助艦 > 補給艦")
    # Identified as another branch: its kind stays, what it read follows the class.
    assert (book.record(other.id).kind, book.record(other.id).read_kind) == ("航空機", "船舶 > 補助艦")
    assert book.remove_class(["船舶", "補助艦"])
    assert book.record(other.id).read_kind == "船舶"


def test_the_sync_renames_a_read_kind_that_was_the_kind():
    taxa = with_ids(classes(), fresh=True)
    ship = next(t.id for t in taxa if t.path == SHIP)
    # Kept with an old name of the class (renamed by someone else): what was read as it goes with it, not another reading.
    marks = [ClassMark("r1", "船舶 > 補助艦", ship, read_kind="船舶 > 補助艦"),
             ClassMark("r2", "船舶 > 補助艦", ship, read_kind="船舶"),
             ClassMark("r3", "船舶 > 補助艦", ship)]
    plan = plan_sync(marks, [], taxa)
    assert plan.records["r1"]["read_kind"] == "船舶 > 支援船"
    assert "read_kind" not in plan.records["r2"] and "read_kind" not in plan.records["r3"]


def test_read_and_identified_kinds_that_do_not_agree():
    taxa = [Taxon(["船舶"]), Taxon(["船舶", "護衛艦"]), Taxon(["船舶", "支援船"]), Taxon(["航空機"])]
    # Above or below: the same branch.
    assert not conflicts_with("船舶", "船舶 > 護衛艦", taxa) and not conflicts_with("船舶 > 護衛艦", "船舶", taxa)
    assert conflicts_with("船舶", "航空機", taxa) and conflicts_with("船舶 > 護衛艦", "船舶 > 支援船", taxa)
    # An old name not in the classification: nothing said.
    assert not conflicts_with("艦艇", "航空機", taxa) and not conflicts_with("", "航空機", taxa)
    mine = obs(id="m", kind="航空機", read_kind="船舶", recorded_by="田中")
    fine = obs(id="f", object_id="B", kind="船舶 > 護衛艦", read_kind="船舶", recorded_by="田中")
    r = check_image("d1", "d1.tif", [mine, fine], lambda n: n == "田中", carried=[], taxonomy=taxa,
                    settings=CheckSettings(off=("noArea",)))
    assert [f.check for f in r.findings] == [READ_CONFLICT] and r.findings[0].record_ids == ("m",)
    assert "判読「船舶」" in r.findings[0].text and r.summary() == "点検: 判読と矛盾 1 件"
    assert check_image("d1", "d1.tif", [mine], lambda n: n == "田中", carried=[], taxonomy=taxa,
                       settings=CheckSettings(off=("noArea", READ_CONFLICT))).clean


def test_exports_and_scripts_have_both():
    o = obs(kind="船舶 > 護衛艦", read_kind="船舶")
    data = json.loads(render(items_of([o]), ExportContext(settings_for(None).format("標準（JSON）"), ExportFilter(), 0)).text)
    assert data[0]["KIND"] == "船舶 > 護衛艦" and data[0]["READ_KIND"] == "船舶"
    own = ExportFormat("自分の", "csv", [ExportColumn("判読", "readKind"), ExportColumn("判読の大分類", "readKind", level=1)])
    assert render(items_of([o, obs(id="o2", read_kind="")]), ExportContext(own, ExportFilter(), 0)).text.splitlines()[1:] == \
        ["船舶,船舶", "船舶 > 支援船,船舶"]
    assert record_out(o)["readKind"] == "船舶" and record_out(obs(read_kind=""))["readKind"] == "船舶 > 支援船"
