"""The Esri client against the fake server: paging, ids, edits, tokens."""
import pytest

from mikage.core.esri import EsriClient, EsriError, InvalidTokenError, LayerInfos, fit_value, point_geometry

from .fake_esri import FakeEsri, FakeLayer, sent_again

URL = "https://gis.example/arcgis/rest/services/Obs/FeatureServer/0"


def server(n=0, **kw):
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({"OBS_ID": "esriFieldTypeString", "T": "esriFieldTypeDate"}, **kw))
    for i in range(n):
        layer.add({"OBS_ID": f"o{i}", "T": 1000 * i}, point_geometry(139 + i / 1000, 35))
    return fake, layer


def test_reads_every_feature_page_by_page():
    fake, _ = server(2500, max_record_count=1000)
    features = EsriClient(fake).query_all(URL)
    assert [f["attributes"]["OBS_ID"] for f in features] == [f"o{i}" for i in range(2500)]
    pages = [form for url, form in fake.asked if url.endswith("/query")]
    # Each page after the last object id read (the database starts it from the id's index), not by its offset.
    assert [p["where"] for p in pages] == ["1=1", "OBJECTID > 1000", "OBJECTID > 2000"]
    assert all("resultOffset" not in p and p["orderByFields"] == "OBJECTID" for p in pages)
    assert all(p["outSR"] == "4326" and p["f"] == "json" for p in pages)


def test_pages_after_the_last_id_keep_the_condition_and_the_limit():
    fake, _ = server(2500, max_record_count=1000)
    client = EsriClient(fake)
    features = client.query_all(URL, where="T >= 500000 OR OBS_ID = 'o1'")
    assert [f["attributes"]["OBS_ID"] for f in features] == ["o1"] + [f"o{i}" for i in range(500, 2500)]
    pages = [form["where"] for url, form in fake.asked if url.endswith("/query")]
    # o1 is object id 2, o500 is 501: the first page ends at o1498 (1499), the second at o2498 (2499).
    assert pages[1:] == ["(T >= 500000 OR OBS_ID = 'o1') AND OBJECTID > 1499", "(T >= 500000 OR OBS_ID = 'o1') AND OBJECTID > 2499"]
    assert len(client.query_all(URL, limit=1200, cut=True)) == 1200
    assert len(client.query_all(URL, limit=2500)) == 2500
    with pytest.raises(EsriError, match="上限"):
        client.query_all(URL, limit=2499)


def test_pages_by_offset_when_sorted_or_without_the_object_id():
    fake, _ = server(2500, max_record_count=1000)
    client = EsriClient(fake)
    assert len(client.query_all(URL, extra={"orderByFields": "T DESC"})) == 2500
    assert len(client.query_all(URL, out_fields="OBS_ID")) == 2500
    offsets = [form.get("resultOffset") for url, form in fake.asked if url.endswith("/query")]
    assert offsets == ["0", "1000", "2000", "0", "1000", "2000"]


def test_reads_by_ids_when_the_layer_does_not_page():
    fake, _ = server(2500, max_record_count=1000, pagination=False)
    features = EsriClient(fake).query_all(URL, where="1=1")
    assert len(features) == 2500
    pages = [form for url, form in fake.asked if url.endswith("/query")]
    assert pages[0]["returnIdsOnly"] == "true"
    assert len(pages) == 4


def test_where_filters():
    fake, _ = server(10)
    assert [f["attributes"]["OBS_ID"] for f in EsriClient(fake).query_all(URL, where="OBS_ID = 'o3'")] == ["o3"]


def test_adds_updates_and_deletes():
    fake, layer = server()
    client = EsriClient(fake)
    result = client.apply_edits(URL, adds=[{"attributes": {"OBS_ID": "a"}, "geometry": point_geometry(1, 2)}, {"attributes": {"OBS_ID": "b"}}])
    ids = [r["objectId"] for r in result.add_results]
    assert ids == [1, 2]
    result = client.apply_edits(URL, updates=[{"attributes": {"OBJECTID": 1, "OBS_ID": "a2"}}, {"attributes": {"OBJECTID": 99}}], deletes=[2])
    assert result.failures() == ["見つからない地物"]
    assert [r["attributes"]["OBS_ID"] for r in layer.rows] == ["a2"]
    assert client.delete_features(URL, [1]) == [{"objectId": 1, "success": True}]
    assert layer.rows == []


def test_tokens_are_sent_renewed_once_and_never_in_messages():
    fake, layer = server(1, token="good")
    with pytest.raises(EsriError, match=r"サインインが必要［E203］"):
        EsriClient(fake).query_all(URL)
    with pytest.raises(InvalidTokenError) as caught:
        EsriClient(fake).ask(URL, {}, token="secret-old")
    # The screen's words and the code; the token neither there nor in the log's detail.
    assert str(caught.value) == "サインインの期限切れ［E201］" and caught.value.code == "E201"
    assert "secret-old" not in str(caught.value) and "secret-old" not in caught.value.detail
    renewed = []
    client = EsriClient(fake, renew=lambda url: renewed.append(url) or "good")
    assert client.ask(URL, {}, token="old")["objectIdField"] == "OBJECTID"
    assert renewed == [URL]
    assert fake.asked[-1][1]["token"] == "good"


def test_errors_and_answers_that_are_not_json():
    fake, _ = server()
    client = EsriClient(fake)
    fake.fail_next = {"error": {"code": 400, "message": "Invalid query", "details": ["'X' is not a field"]}}
    with pytest.raises(EsriError) as caught:
        client.ask(URL)
    # The server's own (English) words go to the log only, with the address.
    assert str(caught.value) == "サーバーが要求を受け付けない［E104］"
    assert caught.value.detail == f"{URL}：400 Invalid query 'X' is not a field"
    with pytest.raises(EsriError, match=r"サーバーの応答は読み込み不可［E105］"):
        EsriClient(lambda url, form: b"<html>").ask(URL)
    with pytest.raises(EsriError, match="接続不可"):
        client.ask("https://elsewhere/FeatureServer/0")


def test_layer_information():
    fake, _ = server()
    info = EsriClient(fake).layer(URL)
    assert info.object_id_field == "OBJECTID"
    assert info.field_types["T"] == "esriFieldTypeDate"
    assert info.supports_pagination
    assert info.has("OBS_ID") and not info.has("NOPE")


def test_values_fit_their_fields():
    assert fit_value(True, "esriFieldTypeSmallInteger") == 1
    assert fit_value(False, "esriFieldTypeString") == "なし"
    assert fit_value(1759281825000, "esriFieldTypeString") == "2025-10-01T01:23:45.000Z"
    assert fit_value(1759281825000, "esriFieldTypeDate") == 1759281825000
    assert fit_value(None, "esriFieldTypeString") is None


def test_layer_information_is_kept_across_clients():
    """2026-11-18: a client per task asked the layer's information before each read (two requests a read)."""
    fake, _ = server(3)
    now = [0.0]
    infos = LayerInfos(seconds=600, clock=lambda: now[0])

    def info_asks():
        return sum(1 for url, _form in fake.asked if url == URL)

    for _ in range(3):
        assert len(EsriClient(fake, layers=infos).query_all(URL)) == 3
    assert info_asks() == 1
    # Fields may have been added: asked again, unless asked in the last minute (2026-11-27).
    EsriClient(fake, layers=infos).layer(URL, refresh=True)
    assert info_asks() == 1
    now[0] += 61
    EsriClient(fake, layers=infos).layer(URL, refresh=True)
    assert info_asks() == 2
    # Now: whatever is kept.
    EsriClient(fake, layers=infos).layer(URL, now=True)
    assert info_asks() == 3
    now[0] += 601
    EsriClient(fake, layers=infos).query_all(URL)
    assert info_asks() == 4
    infos.clear()
    EsriClient(fake, layers=infos).query_all(URL)
    assert info_asks() == 5
    # Without: each client asks (as before).
    EsriClient(fake).query_all(URL)
    EsriClient(fake).query_all(URL)
    assert info_asks() == 7


def test_a_field_just_added_or_a_refused_request_asks_the_layer_again():
    fake, layer = server(1)
    infos = LayerInfos()

    def info_asks():
        return sum(1 for url, _form in fake.asked if url == URL)

    client = EsriClient(fake, layers=infos)
    client.layer(URL)
    # An administrator adds a field: a store needing it asks again at once (not after a minute).
    layer.types["MEMO"] = "esriFieldTypeString"
    assert "MEMO" in client.layer_with(URL, None, ("MEMO",)).field_types
    assert info_asks() == 2
    assert client.layer_with(URL, None, ("MEMO",)) and info_asks() == 2
    # A request the server refuses (a field gone): the layer is asked again next time.
    fake.fail_next = {"error": {"code": 400, "message": "Unable to complete operation.", "details": ["Invalid field: NO_SUCH_FIELD"]}}
    with pytest.raises(EsriError):
        client.query_all(URL, where="NO_SUCH_FIELD = 1")
    client.layer(URL)
    assert info_asks() == 3


def test_a_row_added_twice_by_one_save_is_one_when_read():
    """Qt sends a POST again whose connection ended before the answer (core/added_rows.py)."""
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({"ROW_ID": "esriFieldTypeString", "NAME": "esriFieldTypeString"}))
    layer.add({"ROW_ID": "old", "NAME": "ほかの人の行"})
    layer.add({"ROW_ID": "old", "NAME": "ほかの人の行"})
    infos = LayerInfos()
    sent_again(fake)
    EsriClient(fake, layers=infos).apply_edits(URL, adds=[{"attributes": {"ROW_ID": i, "NAME": i}} for i in ("a", "b")], key="ROW_ID")
    assert [r["attributes"]["ROW_ID"] for r in layer.rows] == ["old", "old", "a", "b", "a", "b"]
    # The next client of the same plugin: one of each added here, the others deleted; nobody else's row is touched.
    client = EsriClient(fake, layers=infos)
    assert [r["attributes"]["ROW_ID"] for r in client.query_all(URL)] == ["old", "old", "a", "b"]
    assert [r["attributes"]["OBJECTID"] for r in layer.rows] == [1, 2, 5, 6]
    before = len(fake.asked)
    client.query_all(URL)
    assert len(fake.asked) == before + 1
    # Deleted and added again under its ID (元に戻す): not a second one.
    client.delete_features(URL, [5])
    layer.add({"ROW_ID": "a", "NAME": "戻した"})
    assert [r["attributes"]["NAME"] for r in client.query_all(URL)] == ["ほかの人の行", "ほかの人の行", "b", "戻した"]


def test_rows_without_an_id_of_their_own_are_told_by_several_columns():
    """出力履歴: which row it is, its run, request and part say together (2026-12-28)."""
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({"RUN_ID": "esriFieldTypeString", "REQ_ID": "esriFieldTypeString", "PART_NO": "esriFieldTypeInteger"}))
    layer.add({"RUN_ID": "earlier", "REQ_ID": "q", "PART_NO": None})
    client = EsriClient(fake)
    rows = [("run", "q", 1), ("run", "q", 2), ("run", None, None), ("run", "same", None), ("run", "same", None), (None, "q", 1)]
    sent_again(fake)
    client.apply_edits(URL, adds=[{"attributes": {"RUN_ID": a, "REQ_ID": b, "PART_NO": c}} for a, b, c in rows], key=("RUN_ID", "REQ_ID", "PART_NO"))
    assert len(layer.rows) == 13
    read = [tuple(r["attributes"][k] for k in ("RUN_ID", "REQ_ID", "PART_NO")) for r in client.query_all(URL)]
    # One of each. Two of one save that agree, and those without a run, are left as they are.
    assert sorted(read, key=str) == sorted([("earlier", "q", None), *rows[:3], *rows[3:] * 2], key=str)


def test_a_second_row_the_server_does_not_let_go_is_left_out():
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({"ROW_ID": "esriFieldTypeString"}))
    client = EsriClient(fake)
    sent_again(fake)
    client.apply_edits(URL, adds=[{"attributes": {"ROW_ID": "a"}}], key="ROW_ID")
    real = fake.answer
    fake.answer = lambda url, form: {"error": {"code": 400, "message": "not supported"}} if url.endswith("deleteFeatures") else real(url, form)
    assert [r["attributes"]["OBJECTID"] for r in client.query_all(URL)] == [2] and len(layer.rows) == 2
