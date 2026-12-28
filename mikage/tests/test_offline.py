"""
一時的なオフライン作業 without the screen (core/offline.py and the stores):
reads answered from the cache while a server is down, changes kept to be
sent (records, checked areas, imaging requests, imaging plans), then sent
or thrown away once it answers again, without saving over others' changes.
"""
from dataclasses import replace

import pytest

from mikage.core.config import parse_config
from mikage.core.esri import BusyError, EsriClient, EsriError, UnreachableError
from mikage.core.gpkg import open_local
from mikage.core.obs.book import ObservationBook, ObservedImage, Prefs
from mikage.core.obs.drafts import Draft, OutboxDrafts
from mikage.core.obs.model import ObservationVocabulary, observation_store_of
from mikage.core.obs.offline_stores import OfflineObservationStore
from mikage.core.obs.setup import store_sets
from mikage.core.obs.stores import EsriObservationStore
from mikage.core.offline import STRIKE_MS, OfflineWork, cache_key, host_of, is_edit, probe_url
from mikage.core.offline_upload import upload_all
from mikage.core.request.approval import ApprovalRecord, add_records, load_records
from mikage.core.request.store import (
    DEFAULT_APPROVAL_FIELDS, delete_request, load_requests, request_store_of, save_request, save_requests, waiting_ids,
)
from mikage.tests.fake_esri import NO_CRITERIA, FakeEsri, FakeLayer
from mikage.tests.test_obs import ALL, DATES, URL, day, obs
from mikage.tests.test_request import LEDGER, request, server

APPROVALS = "https://gis.example/rest/services/R/FeatureServer/52"


class Switch:
    """A transport that is cut off (UnreachableError) while `down`."""

    def __init__(self, fake):
        self.fake = fake
        self.down = False
        self.asked = 0

    def __call__(self, url, form):
        if self.down:
            raise UnreachableError(f"接続不可（{url}）")
        self.asked += 1
        return self.fake(url, form)


def client_of(work, switch):
    client = EsriClient(work.transport(switch))
    client.offline = work
    return client


def obs_layer():
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: DATES.get(n, "esriFieldTypeString") for n in ALL + ["CONFIDENCE"]}))
    return fake


def test_reads_come_from_the_cache_while_the_server_is_down(tmp_path):
    fake = obs_layer()
    switch = Switch(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    client = client_of(work, switch)
    assert client.query_all(URL, "1=1") == []
    switch.down = True
    # The same read, answered from the cache (the server marked down on the first failure).
    assert client.query_all(URL, "1=1") == []
    assert work.down(URL) and work.offline and host_of(URL) in work.down_hosts
    asked = switch.asked
    try:
        client.query_all(URL, "OBS_ID = 'x'")
        raise AssertionError("no cache for this read")
    except UnreachableError as error:
        assert "控えなし" in str(error)
    assert switch.asked == asked  # not asked again while down
    # The token is not part of what is kept.
    assert cache_key(URL, {"where": "1=1", "token": "a"}) == cache_key(URL, {"where": "1=1", "token": "b"})
    assert work.probe(switch) == [] and work.offline
    switch.down = False
    assert work.probe(switch) == [host_of(URL)] and not work.offline


def test_a_server_down_is_asked_for_its_layer_not_a_query_without_criteria(tmp_path):
    """
    The check whether a server answers again asks the layer's information: the failed query (or edit) asked again
    without its form was one without criteria, refused by the server and written in its log every 30 s (2026-12-25).
    """
    fake = obs_layer()
    switch = Switch(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    client = client_of(work, switch)
    for fail in (lambda: client.query_all(URL, "OBS_ID = 'x'"), lambda: client.apply_edits(URL, adds=[{"attributes": {"OBS_ID": "x"}}])):
        client.layer(URL)
        switch.down = True
        try:
            fail()
            raise AssertionError("the server is down")
        except UnreachableError:
            pass
        switch.down = False
        fake.asked.clear()
        assert work.offline and work.probe(switch) == [host_of(URL)] and not work.offline
        assert fake.asked == [(URL, {"f": "json"})]
    base = "https://gis.example.jp/arcgis/rest/services"
    for asked, probed in ((f"{base}/M/FeatureServer/7/query", f"{base}/M/FeatureServer/7"), (f"{base}/M/FeatureServer/7/deleteFeatures/", f"{base}/M/FeatureServer/7"),
                          (f"{base}/M/MapServer/3/query?token=a", f"{base}/M/MapServer/3"), (f"{base}/M/FeatureServer", f"{base}/M/FeatureServer"),
                          (f"{base}/Dem/ImageServer/exportImage", f"{base}/Dem/ImageServer"), (f"{base}/Day/GPServer/DailyPlan/submitJob", f"{base}/Day/GPServer"),
                          ("https://gis.example.jp/portal/sharing/rest/portals/self", "https://gis.example.jp/portal/sharing/rest/portals/self")):
        assert probe_url(asked) == probed


def test_a_request_the_server_refuses_is_not_an_outage(tmp_path):
    """The server's answer 「クエリ条件のない操作は許可されていません」 (as any refusal) does not put MIKAGE offline."""
    fake = obs_layer()
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    client = client_of(work, Switch(fake))
    for _ in range(3):
        try:
            client.ask(f"{URL}/query", {"outFields": "*"})
            raise AssertionError("a query without criteria is refused")
        except EsriError as error:
            assert not isinstance(error, UnreachableError) and error.code == "E104" and NO_CRITERIA in error.detail
    assert not work.offline


def test_one_slow_read_is_not_enough_to_work_offline(tmp_path):
    """
    A read that times out or meets a 5xx (the server may only be busy, 200 people starting their day) is answered
    from the cache without marking the server down; a second one within STRIKE_MS does; any answer forgets them.
    A change that meets one keeps the old rule (down at once, the change kept to send later).
    """
    fake = obs_layer()
    now = [1_000_000]
    work = OfflineWork(str(tmp_path / "offline.sqlite"), clock=lambda: now[0])
    busy = []

    def send(url, form):
        if busy:
            raise BusyError(f"応答なし（タイムアウト）（{url}）")
        return fake(url, form)

    client = client_of(work, send)
    assert client.query_all(URL, "1=1") == []
    busy.append(1)
    assert client.query_all(URL, "1=1") == []  # from the cache
    assert not work.offline
    now[0] += STRIKE_MS + 1
    assert client.query_all(URL, "1=1") == [] and not work.offline  # the first was long ago
    now[0] += 1000
    assert client.query_all(URL, "1=1") == [] and work.offline  # two within STRIKE_MS
    work.mark_up(host_of(URL))
    busy.clear()
    assert client.query_all(URL, "1=1") == []  # answered: strikes forgotten
    busy.append(1)
    assert client.query_all(URL, "1=1") == [] and not work.offline
    try:
        client.apply_edits(URL, adds=[{"attributes": {"OBS_ID": "x"}}])
        raise AssertionError("a change can not be answered from the cache")
    except UnreachableError:
        pass
    assert work.offline


def test_back_online_one_slow_read_is_not_enough_again(tmp_path):
    """Two slow reads made it offline; once back (the probe), the first slow read after is one again, not a third."""
    fake = obs_layer()
    now = [1_000_000]
    work = OfflineWork(str(tmp_path / "offline.sqlite"), clock=lambda: now[0])
    busy = []

    def send(url, form):
        if busy:
            raise BusyError(f"応答なし（タイムアウト）（{url}）")
        return fake(url, form)

    client = client_of(work, send)
    client.query_all(URL, "1=1")  # (kept in the cache)
    busy.append(1)
    client.query_all(URL, "1=1")
    now[0] += 1000
    client.query_all(URL, "1=1")
    assert work.offline
    now[0] += 30_000
    work.mark_up(host_of(URL))  # (the probe: the server answers again; no read of it answered yet)
    # Everyone reads again at once, the server is slow for one of them: still online.
    now[0] += 1000
    client.query_all(URL, "1=1")
    assert not work.offline


def test_a_background_send_does_not_take_the_server_offline(tmp_path, monkeypatch):
    """
    機能の使われ方 is sent behind the user's work: its failures (a busy count table) do not mark the server
    down, and its time is not 「応答が遅い」; a server already down is not asked by it either.
    """
    from mikage.core import offline as offline_module
    monkeypatch.setattr(offline_module, "SLOW_MS", 0)
    fake = obs_layer()
    work = OfflineWork(str(tmp_path / "offline.sqlite"))

    def busy(url, form):
        if url.endswith("/applyEdits"):
            raise BusyError(f"応答なし（タイムアウト）（{url}）")
        return fake(url, form)

    behind = EsriClient(work.transport(busy, background=True))
    for _ in range(3):
        try:
            behind.apply_edits(URL, adds=[{"attributes": {"OBS_ID": "x"}}])
            raise AssertionError("busy")
        except UnreachableError:
            pass
    assert behind.query_all(URL, "1=1") == []
    assert not work.offline and work.slowness() is None
    # The same failure in the user's own work: down at once (the change kept to send later).
    try:
        client_of(work, busy).apply_edits(URL, adds=[{"attributes": {"OBS_ID": "x"}}])
    except UnreachableError:
        pass
    assert work.offline
    switch = Switch(fake)
    try:
        EsriClient(work.transport(switch, background=True)).apply_edits(URL, adds=[{"attributes": {"OBS_ID": "y"}}])
        raise AssertionError("down")
    except UnreachableError:
        pass
    assert switch.asked == 0


def test_records_made_offline_wait_and_are_sent_without_overwriting_others(tmp_path):
    fake = obs_layer()
    switch = Switch(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    config = observation_store_of({"label": "共有", "url": URL}, [], 0)
    theirs = EsriObservationStore(config, EsriClient(fake))
    theirs.save([obs(id="a", note=""), obs(id="b", note="")])
    store = OfflineObservationStore(EsriObservationStore(config, client_of(work, switch)), work)
    db = open_local(str(tmp_path / "local.gpkg"))
    from mikage.core.obs.stores import LocalAreaStore, LocalTaxonomyStore
    prefs = Prefs()
    book = ObservationBook(store, LocalAreaStore(db, "共有"), LocalTaxonomyStore(db, "共有"), ObservationVocabulary(),
                           observer=lambda: "田中", prefs=prefs)
    book.set_open_images([ObservedImage("img", "img.tif", day(1), None, "L1")], "L1")
    book.reload()
    assert len(book.living()) == 2

    switch.down = True
    out = book.update_many(["a", "b"], confidence="確定")
    assert len(out.saved) == 2 and not out.failed
    store.save([obs(id="c", object_id="C", object_name="船舶-3")])
    assert store.pending_ids() == {"a", "b", "c"}
    assert work.counts() == {"observation": 3}
    # Read again while down: the cache with what waits over it.
    book.reload()
    here = {o.id: o for o in book.records}
    assert set(here) == {"a", "b", "c"} and here["a"].confidence == "確定"
    # Someone else changes b on the server meanwhile.
    b = next(o for o in theirs.load() if o.id == "b")
    theirs.save([replace(b, note="ほかの人", updated_at=day(25))])

    switch.down = False
    assert work.probe(switch)
    cfg, _ = parse_config({"observationStores": [{"label": "共有", "url": URL}], "localObservations": False})
    report = upload_all(cfg, lambda: client_of(work, switch), lambda: db, now=lambda: day(26))
    server = {o.id: o for o in theirs.load()}
    assert (server["a"].confidence, server["c"].object_name) == ("確定", "船舶-3")
    assert (server["b"].confidence, server["b"].note) == ("", "ほかの人")
    assert server["a"].updated_at == day(26)  # sent now: others' refresh sees it
    # b waits in the same outbox, to be looked at (要確認): not sent again by itself.
    assert report.sent == {"observation": 2} and report.drafts == 1 and work.counts() == {"draft": 1}
    drafts = OutboxDrafts(work).all("共有")
    assert [d.id for d in drafts] == ["b"] and drafts[0].editing and "ほかの人が先に更新" in drafts[0].reason
    assert drafts[0].needs_check and work.sendable() == 0 and work.pending("draft")[0].op == "check"
    assert "送信待ちに保管" in report.text()
    again = upload_all(cfg, lambda: client_of(work, switch), lambda: db, now=lambda: day(27))
    assert again.sent == {} and work.counts() == {"draft": 1}
    # Chosen in the list: tried, and still not saved over the other's change.
    chosen = {("draft", "共有", "b")}
    again = upload_all(cfg, lambda: client_of(work, switch), lambda: db, now=lambda: day(28),
                       only=chosen)
    assert again.sent == {} and again.drafts == 1 and work.counts() == {"draft": 1}
    assert next(o for o in theirs.load() if o.id == "b").note == "ほかの人"
    db.close()
    work.close()


def test_deletes_made_offline_are_sent_and_new_ones_just_forgotten(tmp_path):
    fake = obs_layer()
    switch = Switch(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    config = observation_store_of({"label": "共有", "url": URL, "softDelete": False}, [], 0)
    EsriObservationStore(config, EsriClient(fake)).save([obs(id="a")])
    store = OfflineObservationStore(EsriObservationStore(config, client_of(work, switch)), work)
    assert [o.id for o in store.load()] == ["a"]
    switch.down = True
    new = obs(id="n")
    store.save([new])
    assert store.remove([new]) == [] and work.total() == 0
    assert store.removes_for_good()
    store.remove([o for o in store.load() if o.id == "a"])
    assert store.load() == [] and work.counts() == {"observation": 1}
    switch.down = False
    work.probe(switch)
    cfg, _ = parse_config({"observationStores": [{"label": "共有", "url": URL, "softDelete": False}]})
    db = open_local(str(tmp_path / "local.gpkg"))
    report = upload_all(cfg, lambda: client_of(work, switch), lambda: db)
    assert fake.layers[URL].rows == [] and report.sent == {"observation": 1} and work.total() == 0
    db.close()


def test_offline_work_is_not_the_local_store_and_is_allowed_without_it(tmp_path):
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    db = open_local(str(tmp_path / "local.gpkg"))
    cfg, _ = parse_config({"observationStores": [{"label": "共有", "url": URL}], "localObservations": False})
    sets = store_sets(cfg.observation_stores, cfg.observation_vocabulary, lambda: db,
                      lambda: client_of(work, Switch(obs_layer())), local=cfg.local_observations)
    assert [s.label for s in sets] == ["共有"]
    assert isinstance(sets[0].records, OfflineObservationStore)
    # Without the offline work (tests, scripts), the plain store as before.
    plain = store_sets(cfg.observation_stores, cfg.observation_vocabulary, lambda: db, lambda: EsriClient(obs_layer()), local=False)
    assert isinstance(plain[0].records, EsriObservationStore)
    db.close()


def test_requests_saved_and_deleted_offline_are_sent(tmp_path):
    fake = server()
    switch = Switch(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    store = request_store_of({"label": "依頼", "url": LEDGER}, [], 0)
    client = client_of(work, switch)
    kept = save_request(client, store, None, request("R1", name="東京"), 1000)
    save_request(client, store, None, request("R2", name="大阪"), 1000)
    loaded = {r.id: r for r in load_requests(client, store, None)}
    switch.down = True
    changed = replace(loaded["R1"], priority=100)
    save_request(client, store, None, changed, 2000)
    new = save_request(client, store, None, request("R3", name="名古屋"), 2000)
    assert new.object_id is None
    delete_request(client, store, None, loaded["R2"])
    assert waiting_ids(client, store) == {"R1", "R2", "R3"}
    shown = {r.id: r for r in load_requests(client, store, None)}
    assert set(shown) == {"R1", "R3"} and shown["R1"].priority == 100
    switch.down = False
    work.probe(switch)
    cfg, _ = parse_config({"requestStores": [{"label": "依頼", "url": LEDGER}]})
    report = upload_all(cfg, lambda: client_of(work, switch), lambda: None)
    assert report.sent == {"request": 3} and work.total() == 0
    online = {r.id: r for r in load_requests(EsriClient(fake), store, None)}
    assert set(online) == {"R1", "R3"} and online["R1"].priority == 100
    assert kept.object_id is not None


def test_a_request_changed_by_someone_else_meanwhile_stays_waiting(tmp_path):
    fake = server()
    switch = Switch(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    store = request_store_of({"label": "依頼", "url": LEDGER}, [], 0)
    client = client_of(work, switch)
    save_request(client, store, None, request("R1", name="東京"), 1000)
    mine = load_requests(client, store, None)[0]
    switch.down = True
    save_request(client, store, None, replace(mine, priority=100), 2000)
    theirs = load_requests(EsriClient(fake), store, None)[0]
    save_request(EsriClient(fake), store, None, replace(theirs, priority=900), 3000)
    switch.down = False
    work.probe(switch)
    cfg, _ = parse_config({"requestStores": [{"label": "依頼", "url": LEDGER}]})
    report = upload_all(cfg, lambda: client_of(work, switch), lambda: None)
    assert report.sent == {} and len(report.kept) == 1 and "ほかの人" in report.kept[0]
    assert load_requests(EsriClient(fake), store, None)[0].priority == 900
    assert work.pending("request")[0].note
    assert work.discard() == 1 and work.total() == 0


def test_the_settings_key(tmp_path):
    cfg, problems = parse_config({"offlineWork": {"enabled": False, "cacheMB": 50, "probeSeconds": 1}})
    assert (cfg.offline_work.enabled, cfg.offline_work.cache_mb) == (False, 50)
    assert problems == ["offlineWork.probeSeconds は 5 以上の数で指定"]
    assert parse_config({"offlineWork": True})[0].offline_work.enabled
    # Off: nothing is kept, and a server down fails as before.
    work = OfflineWork(str(tmp_path / "offline.sqlite"), enabled=False)
    switch = Switch(obs_layer())
    client = client_of(work, switch)
    client.query_all(URL, "1=1")
    switch.down = True
    try:
        client.query_all(URL, "1=1")
        raise AssertionError("no cache when off")
    except UnreachableError:
        pass
    assert not work.offline


# ---- Security / bug re-check 2026-11-09 -------------------------------------------------------------

class Lossy(Switch):
    """Edits reach the server but their answer is lost (a timeout) while `losing`: the server holds them."""

    def __init__(self, fake):
        super().__init__(fake)
        self.losing = False

    def __call__(self, url, form):
        body = super().__call__(url, form)
        if self.losing and is_edit(url):
            raise UnreachableError(f"応答なし（タイムアウト）（{url}）")
        return body


def _upload(work, transport, **stores):
    cfg, _ = parse_config({**stores, "localObservations": False})
    db = open_local(str(work.path) + ".gpkg")
    try:
        return upload_all(cfg, lambda: client_of(work, transport), lambda: db, now=lambda: day(30))
    finally:
        db.close()


def test_a_save_whose_answer_was_lost_is_no_conflict_when_sent(tmp_path):
    # The timeout that starts offline work: the server may have saved the change. Sent later, it is not
    # taken for someone else's change (it was left to be looked at as one before).
    fake = obs_layer()
    lossy = Lossy(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    config = observation_store_of({"label": "共有", "url": URL}, [], 0)
    EsriObservationStore(config, EsriClient(fake)).save([obs(id="a", note="")])
    store = OfflineObservationStore(EsriObservationStore(config, client_of(work, lossy)), work)
    a = store.load()[0]
    lossy.losing = True
    store.save([replace(a, note="私の変更", updated_at=day(25))])
    assert work.offline and store.pending_ids() == {"a"}
    assert work.pending("observation")[0].data["tried"] == [day(25)]
    lossy.losing = False
    work.probe(lossy)
    report = _upload(work, lossy, observationStores=[{"label": "共有", "url": URL}])
    assert report.sent == {"observation": 1} and report.drafts == 0 and work.total() == 0
    assert OutboxDrafts(work).all("共有") == []
    server = EsriObservationStore(config, EsriClient(fake)).load()
    assert [(o.note, o.updated_at) for o in server] == [("私の変更", day(30))]


def test_a_record_saved_on_the_server_after_its_offline_change_is_not_overwritten_later(tmp_path):
    fake = obs_layer()
    switch = Switch(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    config = observation_store_of({"label": "共有", "url": URL}, [], 0)
    theirs = EsriObservationStore(config, EsriClient(fake))
    theirs.save([obs(id="a", note="")])
    store = OfflineObservationStore(EsriObservationStore(config, client_of(work, switch)), work)
    a = store.load()[0]
    switch.down = True
    store.save([obs(id="n", object_id="N", object_name="船舶-2", note="オフライン", updated_at=day(21))])
    store.save([replace(a, note="オフライン", updated_at=day(21))])
    assert store.pending_ids() == {"n", "a"}
    switch.down = False
    work.probe(switch)
    # 「あとで」: not sent yet, and both records changed again with the server answering.
    shown = {o.id: o for o in store.load()}
    store.save([replace(shown["n"], note="あとで直した", updated_at=day(22)), replace(shown["a"], note="あとで直した", updated_at=day(22))])
    assert store.last_saved == {"n", "a"} and store.last_conflicts == set()
    # What waited is superseded: never sent later over the newer save (it was, for the new record).
    assert work.total() == 0
    report = _upload(work, switch, observationStores=[{"label": "共有", "url": URL}])
    assert report.sent == {} and report.drafts == 0
    assert {o.id: o.note for o in theirs.load()} == {"a": "あとで直した", "n": "あとで直した"}


def test_requests_lost_answers_and_saves_after_coming_back(tmp_path):
    fake = server()
    lossy = Lossy(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    store = request_store_of({"label": "依頼", "url": LEDGER}, [], 0)
    client = client_of(work, lossy)
    save_request(client, store, None, request("R1", name="東京"), 1000)
    save_request(client, store, None, request("R2", name="大阪"), 1000)
    loaded = {r.id: r for r in load_requests(client, store, None)}
    lossy.losing = True
    save_request(client, store, None, replace(loaded["R1"], priority=100), 2000)
    assert work.offline and work.pending("request")[0].data["tried"] == [2000]
    lossy.losing = False
    work.probe(lossy)
    report = _upload(work, lossy, requestStores=[{"label": "依頼", "url": LEDGER}])
    assert report.sent == {"request": 1} and report.kept == [] and work.total() == 0
    assert {r.id: r.priority for r in load_requests(EsriClient(fake), store, None)}["R1"] == 100

    # Changed offline, then again once the ledger answers (before sending): no false conflict, nothing sent later over it.
    switch = Switch(fake)
    client = client_of(work, switch)
    loaded = {r.id: r for r in load_requests(client, store, None)}
    switch.down = True
    save_request(client, store, None, replace(loaded["R2"], priority=300), 3000)
    save_request(client, store, None, request("R3", name="名古屋"), 3000)
    switch.down = False
    work.probe(switch)
    shown = {r.id: r for r in load_requests(client, store, None)}
    save_request(client, store, None, replace(shown["R2"], priority=400), 4000)
    save_request(client, store, None, replace(shown["R3"], priority=700), 4000)
    assert work.total() == 0
    online = {r.id: r.priority for r in load_requests(EsriClient(fake), store, None)}
    assert (online["R2"], online["R3"]) == (400, 700)


def test_the_reason_of_a_decision_goes_with_its_request(tmp_path):
    """
    差し戻し whose answer is lost, or made offline: its 承認の記録 (the reason) waits with the request and is sent with it.
    2026-12-28: the request went 差し戻し in the end, and its reason was nowhere.
    """
    fake = server()
    fake.add_layer(APPROVALS, FakeLayer({n: "esriFieldTypeString" for n in DEFAULT_APPROVAL_FIELDS.values()} | {
        "ACTED_AT": "esriFieldTypeDate"}, "esriGeometryNone"))
    stores = [{"label": "依頼", "url": LEDGER, "approvals": APPROVALS}]
    lossy = Lossy(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    store = request_store_of(stores[0], [], 0)
    client = client_of(work, lossy)
    logged = lambda: [(r.request_id, r.action, r.note) for r in reversed(load_records(EsriClient(fake), store, None))]  # noqa: E731
    online = lambda: {r.id: r for r in load_requests(EsriClient(fake), store, None)}  # noqa: E731

    def decide(rid, action, note, now):
        """As the dock: saved together, then logged."""
        req = next(r for r in load_requests(client, store, None) if r.id == rid)
        out = save_requests(client, store, None, [replace(req, status=action)], now)
        assert [r.id for r in out.saved] == [rid]
        assert add_records(client, store, None, [ApprovalRecord(rid, action, name=req.name, actor="kacho", at=now, note=note, record_id=f"{rid}-{now}")]) == 1

    for rid in ("R1", "R2", "R3"):
        save_request(client, store, None, request(rid, name=rid, status="申請中"), 1000)
    load_records(client, store, None)
    lossy.losing = True
    decide("R1", "差し戻し", "期間を短く", 5000)
    lossy.losing = False
    assert work.offline and online()["R1"].status == "差し戻し" and logged() == []
    # Decided again before it is sent: both kept, in their order.
    decide("R2", "差し戻し", "範囲が広い", 6000)
    decide("R2", "却下", "重複", 9000)
    decide("R3", "差し戻し", "優先度が高い", 9000)
    work.probe(lossy)
    # Saved again once the ledger answers, before the rest is sent: what waited goes with that save.
    decide("R3", "申請中", "", 12000)
    assert logged() == [("R3", "差し戻し", "優先度が高い"), ("R3", "申請中", "")]
    report = _upload(work, lossy, requestStores=stores)
    assert report.sent == {"request": 2} and report.kept == [] and work.total() == 0
    assert sorted(logged()) == [("R1", "差し戻し", "期間を短く"), ("R2", "却下", "重複"), ("R2", "差し戻し", "範囲が広い"),
                                ("R3", "差し戻し", "優先度が高い"), ("R3", "申請中", "")]
    assert {k: r.status for k, r in online().items()} == {"R1": "差し戻し", "R2": "却下", "R3": "申請中"}

    # The log cannot be written as the request is sent: both wait, sent again together (one row).
    load_requests(client, store, None)
    lossy.down = True
    decide("R3", "差し戻し", "雲が多い", 15000)
    lossy.down = False
    work.probe(lossy)
    log = fake.layers.pop(APPROVALS)
    report = _upload(work, lossy, requestStores=stores)
    assert online()["R3"].status == "差し戻し" and work.total() == 1 and "承認の記録" in report.kept[0], report.kept
    fake.layers[APPROVALS] = log
    report = _upload(work, lossy, requestStores=stores)
    assert report.kept == [] and work.total() == 0 and logged().count(("R3", "差し戻し", "雲が多い")) == 1


def test_a_new_request_whose_save_lost_its_answer_is_deleted_from_the_server_too(tmp_path):
    fake = server()
    lossy = Lossy(fake)
    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    store = request_store_of({"label": "依頼", "url": LEDGER}, [], 0)
    client = client_of(work, lossy)
    online = lambda: {r.id for r in load_requests(EsriClient(fake), store, None)}  # noqa: E731

    def lost(rid):
        """A new request whose save reaches the ledger but not its answer (then offline): no object id here."""
        lossy.losing = True
        kept = save_request(client, store, None, request(rid, name=rid), 1000)
        lossy.losing = False
        assert kept.object_id is None and rid in online() and work.item("request", "依頼", rid).data["tried"]
        return kept

    # Deleted while the ledger is down: kept as a deletion (not forgotten as if made offline), sent later.
    r1 = lost("R1")
    made_offline = save_request(client, store, None, request("R2", name="R2"), 1000)
    delete_request(client, store, None, r1)
    delete_request(client, store, None, made_offline)
    assert [(p.item_id, p.op) for p in work.pending("request")] == [("R1", "remove")]
    work.probe(lossy)
    report = _upload(work, lossy, requestStores=[{"label": "依頼", "url": LEDGER}])
    assert report.kept == [] and work.total() == 0 and online() == set()
    # Deleted once it answers again (before sending): from the server at once.
    r3 = lost("R3")
    work.probe(lossy)
    assert delete_request(client, store, None, r3) == 1
    assert online() == set() and work.total() == 0


def test_a_file_let_go_is_not_opened_again_until_another_is_used(tmp_path):
    """練習データを初期化: the practice's file let go is thrown away; what asks meanwhile does not open it again."""
    import os

    path = tmp_path / "offline.sqlite"
    work = OfflineWork(str(path))
    work.keep("request", "依頼", "R1", "save", {"request": {}}, None, False, "R1")
    work.remember(URL + "/query", {"where": "1=1"}, b'{"features": []}')
    assert work.total() == 1
    work.release()
    # The status bar asks what waits, a read on another thread keeps its answer: the file stays closed.
    assert work.total() == 0
    work.remember(URL + "/query", {"where": "1=1"}, b'{"features": []}')
    assert work.cached(URL + "/query", {"where": "1=1"}) is not None
    os.remove(path)  # (Windows refuses a file still open)
    work.use_file(str(tmp_path / "again.sqlite"))
    assert work.total() == 0 and work.cached(URL + "/query", {"where": "1=1"}) is None
    work.keep("request", "依頼", "R2", "save", {"request": {}}, None, False, "R2")
    assert work.total() == 1 and (tmp_path / "again.sqlite").exists()
    work.close()


def test_what_was_under_way_when_practice_ended_stays_with_the_practice(tmp_path):
    """
    2026-12-28: a request on its way as 練習モード ended (its server stopped) put the production offline, and a record of
    the practice not saved then waited in the production's 送信待ち, to be sent to it.
    """
    production, practice = str(tmp_path / "production.sqlite"), str(tmp_path / "practice.sqlite")
    fake = obs_layer()
    work = OfflineWork(practice)
    switch = Switch(fake)

    def ends(url, form):
        if url.endswith("/applyEdits"):
            work.use_file(production)  # 「練習モードを終了」 while it is asked
            switch.down = True
        return switch(url, form)

    client = client_of(work, ends)
    store = OfflineObservationStore(EsriObservationStore(observation_store_of({"label": "共有", "url": URL}, [], 0), client), work)
    shelf = OutboxDrafts(work)
    store.save([obs(id="practice-1")])
    assert not work.offline and work.total() == 0 and work.path == production
    assert [p.item_id for p in work.of(practice).pending()] == ["practice-1"]
    # A record not saved, told after it (a draft): the same.
    shelf.keep("共有", Draft(obs(id="practice-2"), kept_at=1))
    assert work.total() == 0 and [d.id for d in shelf.all("共有")] == ["practice-2"]
    # Back in the practice: there they are.
    work.use_file(practice)
    assert [p.item_id for p in work.pending()] == ["practice-1", "practice-2"] and work.of(practice) is work
    work.close()


def test_a_server_mikage_stopped_itself_is_not_offline(tmp_path):
    """
    2026-12-28: a dock's next read of the practice's server (asked with a client made after 練習モード ended, or between the
    server's stop and the file's switch) put the production offline until the settings were read again.
    """
    work = OfflineWork(str(tmp_path / "work.sqlite"))
    fake = obs_layer()
    down = Switch(fake)
    client = client_of(work, down)
    down.down = True
    work.set_stopped(URL, True)
    with pytest.raises(UnreachableError):
        client.query_all(URL, "1=1")
    assert not work.offline
    work.set_stopped(URL, False)  # started again, on the same port
    with pytest.raises(UnreachableError):
        client.query_all(URL, "1=1")
    assert work.offline
    work.close()


def test_a_record_being_sent_as_practice_begins_is_let_go_where_it_was_held(tmp_path):
    """Else it was left over in the production's file, and kept as 「保存できなかった記録」 at the next start though it was saved."""
    production = str(tmp_path / "production.sqlite")
    work = OfflineWork(production)
    shelf = OutboxDrafts(work)
    shelf.hold("共有", Draft(obs(id="a"), kept_at=1))
    work.use_file(str(tmp_path / "practice.sqlite"))
    shelf.let_go("共有", ["a"])
    work.close()
    later = OfflineWork(production)
    assert later.sending_left() == [] and later.total() == 0
    later.close()


def test_screens_do_not_wait_for_the_cache_being_written(tmp_path):
    """
    2026-11-18: an answer was written to the cache (and the cache trimmed) under the lock the screens take to ask
    whether a server is down or what waits to be sent: a large answer, or a slow disk, held the main thread.
    The cache writes on a connection and a lock of their own; the outbox reads beside them (WAL).
    """
    import threading
    import time

    work = OfflineWork(str(tmp_path / "offline.sqlite"))
    work.remember(URL + "/query", {"where": "1=1"}, b'{"features": []}')
    work.keep("observation", "観測", "a", "add", {"x": 1})
    writing, release = threading.Event(), threading.Event()

    def hold():
        with work._cache_lock:  # a write (or trim) in progress
            db = work.cache_db()
            db.execute("INSERT OR REPLACE INTO responses (key, host, url, body, at, size) VALUES ('k', 'h', 'u', x'00', 0, 1)")
            writing.set()
            release.wait(5)
            db.commit()

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert writing.wait(5)
        begun = time.monotonic()
        assert not work.down(URL) and not work.offline
        assert work.total() == 1 and [p.item_id for p in work.pending()] == ["a"]
        n, _size, _at = work.cache_info()
        assert n == 1  # the write not committed yet is not counted
        assert time.monotonic() - begun < 1
    finally:
        release.set()
        thread.join()
    assert work.cached(URL + "/query", {"where": "1=1"})[0] == b'{"features": []}'
    assert work.cache_info()[0] == 2
    work.close()
