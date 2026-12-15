"""
対象物ごと削除 without the screen (core/obs/thing_removal.py, ObservationBook.remove_things; tsudo 2026-12-16:
「誤ってつけてたやつを、消失じゃなくて、そのまま消したい 過去の含めて」): every record of a thing, on every
image and by everyone, deleted in one go; what the question says; the records deleted together found again for
復元.
"""
from dataclasses import replace

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.model import observation_store_of
from mikage.core.obs.reviews import DONE, WORKING
from mikage.core.obs.stores import EsriObservationStore, LocalObservationStore
from mikage.core.obs.thing_removal import deleted_together, names_text, question, summarize, thing_names
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_bulk_edit import _book
from mikage.tests.test_obs import ALL, DATES, URL, day, obs


def _thing(object_id="A", name="さざなみ", **o):
    """A thing seen on three images (the first two by 田中, the last by 鈴木)."""
    return [obs(id=f"{object_id}{i}", object_id=object_id, object_name=name, image_id=f"img{i}", image_name=f"img{i}.tif",
                image_time=day(i), recorded_by=by, **o)
            for i, by in ((1, "田中"), (2, "田中"), (3, "鈴木"))]


def test_the_question_says_how_many_whose_and_whether_they_come_back():
    records = _thing()
    records[0] = replace(records[0], review_state=DONE)
    records[1] = replace(records[1], review_state=WORKING)
    s = summarize(records, ["田中"], reviewed=True, reported={"A3"}, order=["A"])
    assert (s.names, s.records, s.images, s.first, s.last) == (["さざなみ"], 3, 3, day(1), day(3))
    assert s.others == [("鈴木", 1)] and s.sure == 2 and s.reported == 1  # A3 has no state: kept before the reviews
    text = question(s, lambda t: f"D{int((t - day(1)) / 86_400_000) + 1}")
    lines = text.splitlines()
    assert lines[0] == "「さざなみ」の記録をすべて削除: 3 件・画像 3 枚（D1〜D3）"
    assert "いなかったことにする" in lines[1] and "「消失」" in lines[1]
    assert "ほかの人の記録を含む: 鈴木 1 件" in text
    assert "確認済み 2 件・通報済み 1 件（通報記録に「削除あり」と表示）" in text
    assert lines[-1].startswith("「管理 ▸ 削除済みも表示」") and "まとめて復元可能" in lines[-1]
    # Not reviewed here: no 確認済み counted (an old record's empty state is not one); one's own only: no others.
    s = summarize(records[:2], ["田中"], reported=(), for_good=True)
    assert s.sure == 0 and s.others == [] and s.images == 2
    text = question(s)
    assert "ほかの人" not in text and "確認済み" not in text and text.endswith("この保存先では完全に消え、復元不可")


def test_things_are_named_by_their_latest_record_and_many_cut_short():
    records = [obs(object_id="A", object_name="旧名", image_time=day(1)), obs(object_id="A", object_name="さざなみ", image_time=day(2)),
               obs(object_id="B", object_name="あさぎり", image_time=day(1))]
    assert thing_names(records, ["B"]) == ["あさぎり", "さざなみ"]
    assert names_text(["さざなみ"]) == "「さざなみ」"
    assert names_text(["A", "B", "C"]) == "対象物 3 件（A・B・C）"
    assert names_text([str(i) for i in range(7)]) == "対象物 7 件（0・1・2・3・4 ほか 2 件）"


def test_records_deleted_together_are_found_to_the_second():
    a, b, c = _thing()
    other = obs(id="X", object_id="B", deleted_at=day(30))
    gone = [replace(a, deleted_at=day(30) + 400), replace(b, deleted_at=day(30)), replace(c, deleted_at=day(29)), other]
    assert [o.id for o in deleted_together(gone[1], gone)] == ["A2", "A1"]  # A3 was deleted another day, X is another thing
    assert deleted_together(a, gone) == [a]  # not deleted


def test_a_thing_is_deleted_with_its_records_on_every_image_and_comes_back(tmp_path):
    said = []
    db = open_local(str(tmp_path / "local.gpkg"))
    store = LocalObservationStore(db)
    store.save([*_thing(), *_thing("B", "あさぎり"), obs(id="old", object_id="A", object_name="さざなみ", image_id="img0", deleted_at=day(10))])
    book, other = _book(store, tmp_path, said)
    assert [o.id for o in book.whole_things(["A"])] == ["A1", "A2", "A3"]
    out = book.remove_things(["A"])
    assert sorted(o.id for o in out.removed) == ["A1", "A2", "A3"] and out.failed == 0
    assert said[-1] == "「さざなみ」の記録 3 件（画像 3 枚）を削除"
    assert sorted(o.object_id for o in book.living()) == ["B", "B", "B"]
    rec = {o.id: o for o in store.load()}
    assert all(rec[i].deleted_at is not None for i in ("A1", "A2", "A3")) and rec["B1"].deleted_at is None
    # 復元 of one: those deleted with it (not the one deleted before), itself first.
    one = next(o for o in book.records if o.id == "A3")
    together = book.deleted_with(one)
    assert [o.id for o in together] == ["A3", "A1", "A2"]
    assert book.restore(together)
    assert sorted(o.id for o in book.living() if o.object_id == "A") == ["A1", "A2", "A3"]
    # Nothing left to delete: said, nothing written.
    book.remove_things(["Z"])
    assert said[-1] == "削除する記録なし（削除済み）"
    db.close()
    other.close()


def test_a_shared_store_reads_the_thing_whole_first(tmp_path):
    """The records on images far from the one open (not read with it) go too, as someone else last saved them."""
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: DATES.get(n, "esriFieldTypeString") for n in ALL + ["CONFIDENCE", "UPDATED_BY", "OBSERVER"]}))
    config = observation_store_of({"url": URL}, [], 0)
    mine, theirs = EsriObservationStore(config, EsriClient(fake)), EsriObservationStore(config, EsriClient(fake))
    # The book's image is 「img」: the thing's records on images far from it (in time and place) are not read with it.
    near = obs(id="N", object_id="A", object_name="さざなみ", image_id="img")
    far = [obs(id=f"F{i}", object_id="A", object_name="さざなみ", image_id=f"far{i}", image_time=day(26 + i), lon=150.0 + i, lat=10.0)
           for i in range(3)]
    mine.save([near, *far, obs(id="B", object_id="B", object_name="あさぎり", image_id="img")])
    said = []
    book, db = _book(mine, tmp_path, said)
    assert book.scoped and {o.id for o in book.records} == {"N", "B"}
    f2 = next(o for o in theirs.load() if o.id == "F2")
    theirs.save([replace(f2, note="ほかの人", updated_at=day(25))])
    out = book.remove_things(["A"])
    assert sorted(o.id for o in out.removed) == ["F0", "F1", "F2", "N"] and out.failed == 0
    assert said[-1] == "「さざなみ」の記録 4 件（画像 4 枚）を削除"
    server = {o.id: o for o in theirs.load()}
    assert all(server[i].deleted_at is not None for i in ("N", "F0", "F1", "F2")) and server["F2"].note == "ほかの人"
    assert server["B"].deleted_at is None
    # 復元 of one reads the thing again: those deleted with it come back together.
    one = next(o for o in book.records if o.id == "F0")
    together = book.deleted_with(one)
    assert sorted(o.id for o in together) == ["F0", "F1", "F2", "N"]
    assert book.restore(together)
    assert all(o.deleted_at is None for o in theirs.load())
    db.close()


def test_a_layer_without_soft_delete_loses_the_thing_for_good(tmp_path):
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: DATES.get(n, "esriFieldTypeString") for n in ALL if n != "DELETED_AT"}))
    config = observation_store_of({"url": URL}, [], 0)
    store = EsriObservationStore(config, EsriClient(fake))
    store.save([*_thing(), obs(id="B", object_id="B", image_id="img")])
    said = []
    book, db = _book(store, tmp_path, said)
    assert book.removes_for_good()
    out = book.remove_things(["A"])
    assert sorted(o.id for o in out.removed) == ["A1", "A2", "A3"]
    assert [r["attributes"]["OBS_ID"] for r in fake.layers[URL].rows] == ["B"]
    assert all(o.object_id != "A" for o in book.records)
    db.close()
