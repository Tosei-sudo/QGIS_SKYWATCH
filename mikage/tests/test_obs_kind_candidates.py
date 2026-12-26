"""
候補の種別 (tsudo 2026-12-10, 「A か B か分からない」; core/obs/candidates.py): a record read as one of a few classes or
known individuals keeps them (KIND_CANDIDATES), its kind their common class; 同定 settles them without taking them off;
継続 carries them while not settled; a class renamed, moved or removed takes them along; exports, alerts, scripts.
"""
import json

from mikage.core.esri import EsriClient
from mikage.core.obs.alerts import AlertField, AlertFormat, AlertItem, Moment, build_lines
from mikage.core.obs.api import record_out
from mikage.core.obs.book import FormValues
from mikage.core.obs.candidates import (
    OUTSIDE, SETTLED, UNSETTLED, KindCandidate, candidate_state, candidates_json, candidates_of, common_kind, kept_candidates,
    kind_label, moved, names_text, open_candidates, removed, resolved, same_root, settled_by, toggled,
)
from mikage.core.obs.class_ids import ClassMark, plan_sync
from mikage.core.obs.csv import observations_csv
from mikage.core.obs.export import ExportColumn, ExportContext, ExportFilter, ExportFormat, items_of, render, settings_for
from mikage.core.obs.flows import ImageRef, carried_into
from mikage.core.obs.model import observation_store_of
from mikage.core.obs.stores import EsriObservationStore, candidates_supported
from mikage.core.obs.taxonomy import with_ids
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_obs_class_id import IZUMO, OBS_URL, book, classes, day, id_of, obs  # noqa: F401 (the fixture)

ASAGIRI = KindCandidate("船舶 > 支援船 > 補給艦")
SHIP = KindCandidate("船舶 > 支援船")
IZUMO_C = KindCandidate("船舶 > 護衛艦", member="いずも")
KAGA_C = KindCandidate("船舶 > 護衛艦", member="かが")


# ---- the candidates themselves -------------------------------------------------------------------


def test_kept_as_a_record_keeps_them():
    a, b = KindCandidate("船舶 > 護衛艦 > あさぎり型"), KindCandidate("船舶 > 護衛艦 > むらさめ型")
    assert kept_candidates([a, b]) == (a, b) and common_kind([a, b]) == "船舶 > 護衛艦"
    # One under another is that other; one left is no choice; two 大分類 are not candidates.
    assert kept_candidates([a, KindCandidate("船舶 > 護衛艦"), KindCandidate("船舶 > 補給艦")]) == (KindCandidate("船舶 > 護衛艦"), KindCandidate("船舶 > 補給艦"))
    assert kept_candidates([a]) == () and kept_candidates([a, KindCandidate("航空機 > P-1")]) == ()
    # An individual is not covered by another individual of its class, but by its class.
    assert kept_candidates([IZUMO_C, KAGA_C]) == (IZUMO_C, KAGA_C)
    assert kept_candidates([IZUMO_C, KAGA_C, KindCandidate("船舶 > 護衛艦"), SHIP]) == (KindCandidate("船舶 > 護衛艦"), SHIP)
    # Kept and read back (asdict's keys too: drafts, the offline stores); what can't be read is nothing.
    text = candidates_json([KindCandidate("船舶 > 護衛艦", "c1", "いずも", "m1"), SHIP])
    assert json.loads(text) == [{"kind": "船舶 > 護衛艦", "classId": "c1", "member": "いずも", "memberId": "m1"}, {"kind": "船舶 > 支援船"}]
    assert candidates_of(text) == (KindCandidate("船舶 > 護衛艦", "c1", "いずも", "m1"), SHIP)
    assert candidates_of([{"kind": "船舶>護衛艦", "class_id": "c1", "member_id": "m"}, "船舶 > 支援船", "船舶 > 支援船"]) == \
        (KindCandidate("船舶 > 護衛艦", "c1", "", "m"), SHIP)
    assert candidates_of("not json") == () and candidates_of("") == () and candidates_json([]) == ""
    assert names_text([IZUMO_C, ASAGIRI]) == "いずも・補給艦"


def test_toggled_goes_down_the_levels_and_takes_one_off():
    a = toggled([], KindCandidate("船舶 > 護衛艦"))
    a = toggled(a, IZUMO_C)  # under 護衛艦: takes its place
    assert a == (IZUMO_C,)
    a = toggled(a, KAGA_C)
    assert a == (IZUMO_C, KAGA_C)
    assert toggled(a, IZUMO_C) == (KAGA_C,)
    assert same_root(a, SHIP) and not same_root(a, KindCandidate("航空機")) and same_root((), KindCandidate("航空機"))


def test_what_became_of_them_is_read_from_the_kind():
    r = obs(kind="船舶", candidates=(IZUMO_C, SHIP))
    assert candidate_state(r) == UNSETTLED and open_candidates(r) == (IZUMO_C, SHIP)
    assert kind_label(r) == "船舶（候補: いずも・支援船）"
    # Identified as one of them (or under it); an individual: named so (or its 個体 ID).
    assert candidate_state(obs(kind="船舶 > 支援船 > 補給艦", candidates=(IZUMO_C, SHIP))) == SETTLED
    assert settled_by(obs(kind="船舶 > 護衛艦", object_name="いずも", candidates=(IZUMO_C, SHIP))) == IZUMO_C
    by_id = KindCandidate("船舶 > 護衛艦", member="いずも", member_id="m-izumo")
    assert candidate_state(obs(kind="船舶 > 護衛艦", object_name="DDH-183", member_id="m-izumo", candidates=(by_id, SHIP))) == SETTLED
    # 護衛艦 but not いずも yet: still open (it may be いずも); another individual of it: 候補外.
    assert candidate_state(obs(kind="船舶 > 護衛艦", object_name="不明", candidates=(IZUMO_C, SHIP))) == UNSETTLED
    out = obs(kind="航空機", candidates=(IZUMO_C, SHIP))
    assert candidate_state(out) == OUTSIDE and open_candidates(out) == () and kind_label(out) == "航空機（候補外: いずも・支援船）"
    assert candidate_state(obs()) == "" and kind_label(obs()) == "船舶 > 支援船"


def test_a_class_renamed_moved_or_removed():
    c = (KindCandidate("船舶 > 支援船 > 補給艦"), KindCandidate("船舶 > 護衛艦"))
    assert moved(c, ["船舶", "支援船"], ["船舶", "補助艦"])[0].kind == "船舶 > 補助艦 > 補給艦"
    assert moved(c, ["航空機"], ["飛行機"]) == c
    # Removed: the class above (two left apart), or none when they meet.
    assert removed(c, ["船舶", "支援船", "補給艦"]) == (KindCandidate("船舶 > 支援船"), KindCandidate("船舶 > 護衛艦"))
    assert removed((KindCandidate("船舶 > 支援船 > 補給艦"), KindCandidate("船舶 > 支援船")), ["船舶", "支援船", "補給艦"]) == ()
    # Read by its 分類 ID: the class's path now.
    assert resolved((KindCandidate("船舶 > 旧名", "c1"),), lambda kind, cid: "船舶 > 新名" if cid == "c1" else kind)[0].kind == "船舶 > 新名"


# ---- the book ------------------------------------------------------------------------------------


def test_the_form_saves_them_with_their_common_class(book):
    said = candidates_json([IZUMO_C, KAGA_C])
    r = book.submit(139.7, 35.6, FormValues(object="", kind="船舶", candidates=said))
    assert r.kind == "船舶 > 護衛艦" and r.read_kind == "船舶 > 護衛艦"
    assert [(c.member, c.member_id, c.class_id) for c in r.candidates] == [
        ("いずも", "m-izumo", id_of(book, IZUMO)), ("かが", "m-kaga", id_of(book, IZUMO))]
    book.reload()
    assert book.record(r.id).candidates == r.candidates
    # Saved again without saying them: kept while the kind stays; another kind is one kind read.
    again = book.submit(r.lon, r.lat, FormValues(object=r.object_name, kind=r.kind, note="見直し"), editing=book.record(r.id))
    assert again.candidates == r.candidates
    again = book.submit(r.lon, r.lat, FormValues(object=r.object_name, kind="船舶 > 支援船"), editing=again)
    assert again.candidates == ()
    # "[]": taken off though the kind stays; one is no choice.
    r = book.submit(139.7, 35.6, FormValues(kind="船舶", candidates=said))
    assert book.submit(r.lon, r.lat, FormValues(object=r.object_name, kind=r.kind, candidates="[]"), editing=r).candidates == ()
    one = book.submit(139.7, 35.6, FormValues(kind="船舶", candidates=candidates_json([SHIP])))
    assert one.candidates == () and one.kind == "船舶"
    assert book.keeps_candidates()


def test_identifying_takes_them_off_and_carrying_over_takes_them_while_open(book, monkeypatch):
    # tsudo 2026-12-10: 「同定したら候補は消すよ」; what they were goes to the audit log.
    from mikage.core import audit

    logged = []
    monkeypatch.setattr(audit, "record", lambda *a, **k: logged.append((a, k)))
    r = book.add(139.7, 35.6, kind="船舶", candidates=[IZUMO_C, "船舶 > 支援船"])
    assert r.kind == "船舶" and candidate_state(r) == UNSETTLED
    later = carried_into(r, ImageRef("d2", "d2.tif", day(2)))
    assert later.candidates == r.candidates
    # Only renamed (the kind still above them): kept.
    assert book.rename(r.object_id, "不明艦", "船舶")
    assert book.record(r.id).candidates == r.candidates and not logged
    # Identified as one of them: they go, said in the log.
    assert book.rename(r.object_id, "いずも", "船舶 > 護衛艦", basis="艦番号")
    done = book.record(r.id)
    assert done.candidates == () and done.kind == "船舶 > 護衛艦" and done.read_kind == "船舶"
    [(args, kw)] = [x for x in logged if x[0][:2] == ("edit", "identify")]
    assert kw["detail"]["candidates"] == "いずも・支援船" and "候補の種別（いずも・支援船）を消去" in book.said[-1]
    assert carried_into(done, ImageRef("d2", "d2.tif", day(2))).candidates == ()
    # An individual of the candidates named, its class already the kind: that one found out (同定), they go.
    two = book.add(139.71, 35.6, kind="船舶", candidates=[IZUMO_C, KAGA_C])
    assert two.kind == "船舶 > 護衛艦"
    logged.clear()
    assert book.rename(two.object_id, "かが", "船舶 > 護衛艦")
    assert book.record(two.id).candidates == () and logged[0][1]["detail"]["candidates"] == "いずも・かが"
    # Found out to be another (候補外): they go too.
    three = book.add(139.72, 35.6, kind="船舶", candidates=[IZUMO_C, "船舶 > 支援船"])
    assert book.rename(three.object_id, "謎", "航空機")
    assert book.record(three.id).candidates == ()


def test_merging_into_a_thing_that_settles_them_takes_them_off(book):
    unknown = book.add(139.7, 35.6, kind="船舶", candidates=[IZUMO_C, KAGA_C])
    izumo = book.add(139.71, 35.6, object="いずも", kind="船舶 > 護衛艦")
    assert book.merge(unknown.object_id, izumo.object_id)
    assert book.record(unknown.id).candidates == ()
    # Into a thing still above them: kept.
    a = book.add(139.7, 35.6, kind="船舶", candidates=[IZUMO_C, "船舶 > 支援船"])
    b = book.add(139.71, 35.6, object="不明船", kind="船舶")
    assert book.merge(a.object_id, b.object_id)
    assert len(book.record(a.id).candidates) == 2


def test_a_kind_changed_together_drops_them(book):
    r = book.add(139.7, 35.6, kind="船舶", candidates=[IZUMO_C, "船舶 > 支援船"])
    book.update_many([r.id], activity="航行")
    assert book.record(r.id).candidates == r.candidates
    book.update_many([r.id], kind="船舶 > 支援船")
    assert book.record(r.id).candidates == ()


def test_a_class_renamed_or_removed_takes_them_along(book):
    r = book.add(139.7, 35.6, kind="船舶", candidates=["船舶 > 支援船 > 補給艦", IZUMO_C])
    assert book.update_class(["船舶", "支援船"], name="補助艦") == ["船舶", "補助艦"]
    assert [c.kind for c in book.record(r.id).candidates] == ["船舶 > 補助艦 > 補給艦", "船舶 > 護衛艦"]
    assert book.remove_class(["船舶", "補助艦", "補給艦"])
    assert [c.kind for c in book.record(r.id).candidates] == ["船舶 > 補助艦", "船舶 > 護衛艦"]


def test_the_sync_reads_them_by_their_class_ids():
    taxa = with_ids(classes(), fresh=True)
    ship = next(t.id for t in taxa if t.path == ["船舶", "支援船"])
    kept = candidates_json([KindCandidate("船舶 > 補助艦", ship), KindCandidate("船舶 > 護衛艦", member="いずも")])
    plan = plan_sync([ClassMark("r1", "船舶", "", candidates=kept)], taxa)
    fixed = candidates_of(plan.records["r1"]["candidates"])
    assert fixed[0].kind == "船舶 > 支援船" and fixed[1].class_id and fixed[1].member_id == "m-izumo"
    assert "候補の種別をそろえる 1 件" in plan.summary()


# ---- stores --------------------------------------------------------------------------------------


def test_a_layer_with_the_column_keeps_them_one_without_it_none():
    fake = FakeEsri()
    names = ["OBS_ID", "IMAGE_ID", "OBJECT_ID", "OBJECT_NAME", "KIND", "PRESENT", "CREATED_AT", "UPDATED_AT", "DELETED_AT", "KIND_CANDIDATES"]
    types = {n: "esriFieldTypeDate" if n.endswith("_AT") else "esriFieldTypeSmallInteger" if n == "PRESENT" else "esriFieldTypeString"
             for n in names}
    layer = fake.add_layer(OBS_URL, FakeLayer(types))
    store = EsriObservationStore(observation_store_of({"url": OBS_URL}, [], 0), EsriClient(fake))
    store.save([obs(id="r1", kind="船舶", candidates=(IZUMO_C, SHIP))])
    assert candidates_supported(store)
    assert json.loads(layer.rows[0]["attributes"]["KIND_CANDIDATES"])[0] == {"kind": "船舶 > 護衛艦", "member": "いずも"}
    [back] = EsriObservationStore(observation_store_of({"url": OBS_URL}, [], 0), EsriClient(fake)).load()
    assert back.candidates == (IZUMO_C, SHIP)
    marks = store.class_marks()
    assert candidates_of(marks[0].candidates) == (IZUMO_C, SHIP)
    fake = FakeEsri()
    types.pop("KIND_CANDIDATES")
    layer = fake.add_layer(OBS_URL, FakeLayer(types))
    store = EsriObservationStore(observation_store_of({"url": OBS_URL}, [], 0), EsriClient(fake))
    store.save([obs(id="r1", kind="船舶", candidates=(IZUMO_C, SHIP))])
    assert "KIND_CANDIDATES" not in layer.rows[0]["attributes"] and not candidates_supported(store)
    assert store.as_kept([obs(candidates=(IZUMO_C, SHIP))])[0].candidates == ()


# ---- outputs -------------------------------------------------------------------------------------


def test_exports_csv_alerts_and_scripts():
    r = obs(kind="船舶", candidates=(KindCandidate("船舶 > 護衛艦", "c1", "いずも", "m1"), KindCandidate("船舶 > 支援船", "c2")))
    data = json.loads(render(items_of([r]), ExportContext(settings_for(None).format("標準（JSON）"), ExportFilter(), 0)).text)
    assert data[0]["KIND_CANDIDATES"] == [{"kind": "船舶 > 護衛艦", "classId": "c1", "member": "いずも", "memberId": "m1"},
                                          {"kind": "船舶 > 支援船", "classId": "c2"}]
    assert data[0]["CANDIDATE_STATE"] == "未決着"
    own = ExportFormat("自分の", "csv", [ExportColumn("候補", "candidates"), ExportColumn("ID", "candidateIds"),
                                         ExportColumn("状態", "candidateState")])
    assert render(items_of([r, obs(id="o2")]), ExportContext(own, ExportFilter(), 0)).text.splitlines()[1:] == \
        ["いずも・支援船,m1・c2,未決着", ",,"]
    # The standard CSV: the columns only when a record has candidates.
    head = observations_csv([r]).splitlines()[0]
    assert "候補の種別" in head and "候補の状態" in head
    assert "候補の種別" not in observations_csv([obs()]).splitlines()[0]
    out = record_out(r)
    assert out["candidates"][0]["member"] == "いずも" and out["candidateState"] == "未決着"
    # Alerts: the candidates while open; the kind is what is reported.
    fmt = AlertFormat("独自", fields=[AlertField(source="kind"), AlertField(source="candidates"), AlertField(source="candidateState")])
    settled = obs(id="s", kind="船舶 > 支援船", candidates=r.candidates)
    assert build_lines([AlertItem(record=r), AlertItem(record=settled)], fmt, Moment(now=day(2))) == \
        ["船舶|いずも・支援船|未決着", "船舶 > 支援船||決着"]


def test_alert_rules_are_met_by_the_candidates_while_open():
    # tsudo 2026-12-10: 「通報も候補で当てる！」
    from mikage.core.obs.alerts import AlertRule, AlertSettings, candidates_meeting, rule_matches, select

    asagiri = KindCandidate("船舶 > 護衛艦 > あさぎり型")
    r = obs(id="r", kind="船舶 > 護衛艦", candidates=(asagiri, KindCandidate("船舶 > 護衛艦 > むらさめ型")), image_time=day(2))
    rule = AlertRule(kind=["船舶", "護衛艦", "あさぎり型"], note="あさぎり型")
    assert rule_matches(rule, r, [], []) and candidates_meeting(rule, r) == [asagiri]
    # Its kind meets it: not by the candidates.
    assert rule_matches(AlertRule(kind=["船舶"]), r, [], []) and candidates_meeting(AlertRule(kind=["船舶"]), r) == []
    assert not rule_matches(AlertRule(kind=["船舶", "補給艦"]), r, [], [])
    # Settled (identified as むらさめ型) or found out to be another: the kind alone.
    assert not rule_matches(rule, obs(kind="船舶 > 護衛艦 > むらさめ型", candidates=r.candidates), [], [])
    assert not rule_matches(rule, obs(kind="船舶 > 補給艦", candidates=r.candidates), [], [])
    # The items say which candidates met, and the default line shows the candidates after the thing (its class theirs in common).
    [item] = select([r, obs(id="plain", object_id="B", kind="船舶 > 支援船", image_time=day(2))], AlertSettings(), [rule])
    assert item.record.id == "r" and item.candidates_met == [asagiri]
    fmt = AlertFormat("独自", fields=[AlertField(source="candidatesMet")])
    assert build_lines([item], fmt, Moment(now=day(3))) == ["あさぎり型"]
    line = build_lines([item], AlertFormat("既定"), Moment(now=day(3)))[0].split("|")
    assert line[1:3] == ["護衛艦", "候補: あさぎり型・むらさめ型"]
    assert "候補" not in build_lines([AlertItem(record=obs())], AlertFormat("既定"), Moment(now=day(3)))[0]
