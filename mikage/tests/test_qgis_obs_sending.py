"""
サーバーが遅いとき (tsudo 2026-11-28), in the 観測記録 dock with a shared store:
a record confirmed is listed and drawn at once as 「送信中」 and sent behind the
screen; one not saved comes back in the form; what saves goes before the reads
waiting.
"""
import json
import threading

from qgis.core import QgsApplication

from mikage.tests.test_qgis_observations import FIELDS, TYPES, URL, _listed, bare  # noqa: F401 (the fixture)
from mikage.core.esri import EsriClient
from mikage.qgis_io import settings
from mikage.qgis_io.tasks import LOG_TAG
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.qgis_fakes import wait_for


class SlowEsri(FakeEsri):
    """A fake server whose edits wait until let go (a slow server)."""

    def __init__(self):
        super().__init__()
        self.hold = threading.Event()
        self.hold.set()

    def answer(self, url, form):
        if url.endswith("applyEdits"):
            self.hold.wait(10)
        return super().answer(url, form)


AREAS = "https://example.com/arcgis/rest/services/Obs/FeatureServer/1"
AREA_FIELDS = ("AREA_ID", "IMAGE_ID", "IMAGE_NAME", "IMAGE_TIME", "NOTE", "OBSERVER", "CREATED_AT", "UPDATED_AT", "DELETED_AT",
               "UNSEEN_REASON")


def _shared(p, dock, tmp_path, fake, areas=False, more=()):
    # 不可範囲 need 不可 records: UNSEEN_REASON in both layers.
    more = (*more, *(["UNSEEN_REASON"] if areas and "UNSEEN_REASON" not in more else []))
    layer = fake.add_layer(URL, FakeLayer({n: TYPES.get(n, "esriFieldTypeString") for n in [*FIELDS, *more]}))
    store = {"label": "共有", "url": URL}
    if areas:
        fake.add_layer(AREAS, FakeLayer({n: "esriFieldTypeDate" if n.endswith(("_AT", "_TIME")) else "esriFieldTypeString"
                                         for n in AREA_FIELDS}, "esriGeometryPolygon"))
        store["areas"] = AREAS
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"observationStores": [store]}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    dock.list_catalog_images([_listed("IMG1", 1)])
    assert wait_for(lambda: dock.book.loaded and not dock._running and not dock._queue)
    return layer


def test_a_record_confirmed_is_listed_at_once_and_sent_behind(bare):
    p, iface, dock, tmp_path = bare
    fake = SlowEsri()
    layer = _shared(p, dock, tmp_path, fake)
    fake.hold.clear()
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("車両")
    dock.submit()
    # Listed and drawn now, marked 送信中, while the server has not answered (車両: no individual's name to look up).
    assert not dock.form.isVisible() and not layer.rows
    [o] = dock.book.living()
    assert dock.sending_ids() == {o.id}
    assert dock.table.item(0, 0).text() == "あおば" and dock.table.item(0, 0).toolTip().startswith("送信中")
    assert any(m.label.endswith("（送信中）") for m in dock.scene().marks if m.key == o.id)
    assert dock.offline_note.isVisible() and "送信中の記録 1 件" in dock.offline_note.text()
    # Recording goes on meanwhile: the next one is held too, and goes with the next send.
    dock.map_clicked(139.71, 35.6, None)
    dock.object_input.setText("しらせ")
    dock.kind_input.setText("車両")
    dock.submit()
    assert len(dock.book.living()) == 2 and len(dock.sending_ids()) == 2
    fake.hold.set()
    assert wait_for(lambda: len(layer.rows) == 2 and not dock.sending_ids())
    assert wait_for(lambda: not dock._running and not dock._queue)
    assert not dock.table.item(0, 0).toolTip().startswith("送信中") and not dock.offline_note.isVisible()


def test_a_record_not_saved_comes_back_in_the_form(bare):
    p, iface, dock, tmp_path = bare
    fake = FakeEsri()
    layer = _shared(p, dock, tmp_path, fake)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("車両")
    dock.note_input.setText("入港直後")
    fake.fail_next = {"error": {"code": 500, "message": "busy"}}
    dock.submit()
    assert wait_for(lambda: dock.form.isVisible())
    assert dock.object_input.text() == "あおば" and dock.note_input.text() == "入港直後"
    assert any("送信待ちに保管" in w.text() for w in iface.bar.items())
    assert dock.book.living() == [] and [d.record.object_name for d in dock.book.drafts()] == ["あおば"]
    dock.submit()
    assert wait_for(lambda: len(layer.rows) == 1 and not dock.sending_ids())
    assert wait_for(lambda: dock.book.drafts() == [])


def test_a_record_open_in_the_form_changed_from_the_page_meanwhile_is_not_put_back(bare):
    """「記録の付け直し」 (データ管理) writes past the dock, which then reads all again: what is open is told, and not saved over."""
    p, iface, dock, tmp_path = bare
    layer = _shared(p, dock, tmp_path, FakeEsri())
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("車両")
    dock.submit()
    assert wait_for(lambda: len(layer.rows) == 1 and not dock.sending_ids() and not dock._running and not dock._queue)
    row = layer.rows[0]["attributes"]

    def written(note):
        row.update(NOTE=note, UPDATED_BY="鈴木", UPDATED_AT=row["UPDATED_AT"] + 60_000)
        dock.written_outside("data_manage", [])
        assert wait_for(lambda: dock.book.living()[0].note == note and not dock._running and not dock._queue)

    # Nothing typed yet: filled again. Typed over: told, and not saved.
    [o] = dock.book.living()
    dock.form_part.open_form(o.lon, o.lat, editing=o)
    written("一つ目")
    assert dock.form.isVisible() and dock.note_input.text() == "一つ目"
    dock.note_input.setText("書きかけ")
    written("二つ目")
    assert dock.note_input.text() == "書きかけ" and any("上書きしない" in w.text() for w in iface.bar.items())
    dock.submit()
    assert wait_for(lambda: not dock._running and not dock._queue)
    assert row["NOTE"] == "二つ目" and "鈴木 さんが更新したため保存せず" in dock.status.text()
    assert [d.record.note for d in dock.book.drafts()] == ["書きかけ"]


def test_why_the_server_refused_a_record_goes_to_the_log(bare, monkeypatch):
    """The bar says how many and the code; the server's own reason is in the log's 「MIKAGE」 tab (tsudo 2026-12-24)."""
    p, iface, dock, tmp_path = bare
    fake = SlowEsri()
    layer = _shared(p, dock, tmp_path, fake)
    said = "ORA-01438: この列に許容される指定精度より大きな値です"
    monkeypatch.setattr(fake, "_apply", lambda layer, form: {
        "addResults": [{"success": False, "error": {"code": 1000, "description": said}} for _ in json.loads(form["adds"])]})
    heard = []
    log = QgsApplication.messageLog()

    def got(message, tag, _level):
        if tag == LOG_TAG:
            heard.append(message)

    log.messageReceived.connect(got)
    try:
        dock.set_active(True)
        dock.map_clicked(139.7, 35.6, None)
        dock.object_input.setText("あおば")
        dock.kind_input.setText("車両")
        dock.submit()
        assert wait_for(lambda: dock.form.isVisible() and any(said in m for m in heard))
    finally:
        log.messageReceived.disconnect(got)
    assert not layer.rows
    [line] = [m for m in heard if said in m]
    assert line.startswith("共有: ") and "［E305］" in line


def test_a_record_not_saved_comes_back_in_the_form_on_the_image_it_was_recorded_on(bare):
    p, iface, dock, tmp_path = bare
    fake = FakeEsri()
    layer = _shared(p, dock, tmp_path, fake)
    dock.list_catalog_images([_listed("IMG1", 1), _listed("IMG2", 2)])
    assert wait_for(lambda: not dock._running and not dock._queue) and dock.book.current.id == "IMG1"
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("車両")
    fake.fail_next = {"error": {"code": 500, "message": "busy"}}
    dock.submit()
    # On to the next image (PageDown) before the server refuses it.
    dock.step(1)
    assert dock.book.current.id == "IMG2"
    assert wait_for(lambda: dock.form.isVisible())
    dock.submit()
    assert wait_for(lambda: len(layer.rows) == 1 and not dock.sending_ids())
    # Saved again on the image it was recorded on, not on the one shown now.
    assert layer.rows[0]["attributes"]["IMAGE_ID"] == "IMG1"


def test_a_send_cancelled_while_it_waited_is_asked_for_again(bare, monkeypatch):
    from mikage.ui import observation_dock

    p, iface, dock, tmp_path = bare
    layer = _shared(p, dock, tmp_path, FakeEsri())
    real, cancelled = observation_dock.run_task, []

    def run_task(description, work, done, failed):
        if description == "記録の送信" and not cancelled:
            cancelled.append(description)
            return failed("取消")  # (in QGIS's task list, before it ran)
        return real(description, work, done, failed)

    monkeypatch.setattr(observation_dock, "run_task", run_task)
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("あおば")
    dock.kind_input.setText("車両")
    dock.submit()
    # Not left 送信中 for good (a send asked for already, never run): sent again, and the next record too.
    assert wait_for(lambda: len(layer.rows) == 1 and not dock.sending_ids()) and cancelled
    dock.map_clicked(139.71, 35.6, None)
    dock.object_input.setText("しらせ")
    dock.kind_input.setText("車両")
    dock.submit()
    assert wait_for(lambda: len(layer.rows) == 2 and not dock.sending_ids())


def test_what_saves_goes_before_the_reads_waiting(bare):
    p, iface, dock, tmp_path = bare
    _shared(p, dock, tmp_path, FakeEsri())
    ran = []
    dock._running = True  # (one runs: the others wait in the queue)
    try:
        dock.do("読み 1", lambda b: ran.append("読み 1"), read=True)
        dock.do("読み 2", lambda b: ran.append("読み 2"), read=True)
        dock.do("保存 1", lambda b: ran.append("保存 1"))
        dock.do("保存 2", lambda b: ran.append("保存 2"))
        assert [x[0] for x in dock._queue] == ["保存 1", "保存 2", "読み 1", "読み 2"]
    finally:
        dock._running = False
    dock._next()
    assert wait_for(lambda: ran == ["保存 1", "保存 2", "読み 1", "読み 2"])


def _box_corners(dock):
    """A 不可範囲 drawn as a polygon over 139.69–139.72, 35.59–35.62 (not closed: Enter closes it)."""
    from qgis.core import QgsRectangle

    dock.canvas.setExtent(QgsRectangle(139.6, 35.5, 139.8, 35.7))
    for lon, lat in ((139.69, 35.59), (139.72, 35.59), (139.72, 35.62), (139.69, 35.62)):
        dock.map_clicked(lon, lat, None)


def _area(dock, note):
    dock.set_area_mode(True)
    _box_corners(dock)
    dock.area_note.setText(note)
    dock._submit_area()


def test_an_unseen_area_is_shown_at_once_and_sent_behind(bare):
    p, iface, dock, tmp_path = bare
    fake = SlowEsri()
    _shared(p, dock, tmp_path, fake, areas=True)
    areas = fake.layers[AREAS]
    dock.set_active(True)
    fake.hold.clear()
    fake.asked.clear()
    _area(dock, "港内")
    # Shown now (送信中) and the mode left, while the server has not answered.
    assert not dock.area_mode and not areas.rows
    [a] = dock.book.image_areas()
    assert dock.book.areas_sending() == {a.id} and a.note == "港内"
    assert any(label.endswith("（送信中）") for _ring, label in dock.scene().unseen_areas)
    fake.hold.set()
    assert wait_for(lambda: len(areas.rows) == 1 and not dock.book.areas_sending())
    assert wait_for(lambda: not dock._running and not dock._queue)
    assert not any(label.endswith("（送信中）") for _ring, label in dock.scene().unseen_areas)
    # Made just now: added without asking the layer about it first (one request, not two).
    assert not [u for u, _f in fake.asked if u.startswith(AREAS) and u.endswith("/query")]


def test_an_unseen_area_not_saved_comes_back_in_its_form(bare):
    p, iface, dock, tmp_path = bare
    fake = FakeEsri()
    _shared(p, dock, tmp_path, fake, areas=True)
    dock.set_active(True)
    fake.fail_next = {"error": {"code": 500, "message": "busy"}}
    _area(dock, "港内")
    assert wait_for(lambda: dock.area_mode)
    assert dock.book.image_areas() == [] and not dock.book.areas_sending()
    assert dock.area_note.text() == "港内" and dock.area_ring[0] == [139.69, 35.59]
    assert any("不可範囲の保存に失敗" in w.text() for w in iface.bar.items())
    dock._submit_area()
    assert wait_for(lambda: len(fake.layers[AREAS].rows) == 1 and not dock.area_mode)


def test_an_unseen_area_whose_send_never_ran_is_not_left_sending(bare, monkeypatch):
    from mikage.ui import observation_dock

    p, iface, dock, tmp_path = bare
    fake = FakeEsri()
    _shared(p, dock, tmp_path, fake, areas=True)
    real, cancelled = observation_dock.run_task, []

    def run_task(description, work, done, failed):
        if description == "不可範囲の記録" and not cancelled:
            cancelled.append(description)
            return failed("取消")  # (in QGIS's task list, before it ran)
        return real(description, work, done, failed)

    monkeypatch.setattr(observation_dock, "run_task", run_task)
    dock.set_active(True)
    _area(dock, "港内")
    # Back in its form, and not 送信中 any more (else saved again as a second one, the first shown for good).
    assert cancelled and dock.area_mode and dock.area_note.text() == "港内"
    assert dock.book.image_areas() == [] and not dock.book.areas_sending()
    dock._submit_area()
    assert wait_for(lambda: len(fake.layers[AREAS].rows) == 1 and not dock.area_mode and not dock.book.areas_sending())
    assert len(dock.book.image_areas()) == 1


def test_the_things_in_a_unseen_area_are_unseen_at_once(bare):
    # tsudo 2026-12-05: 不可を送信中のとき、観測記録の方は結果を待たず不可にしてほしい.
    p, iface, dock, tmp_path = bare
    fake = SlowEsri()
    layer = _shared(p, dock, tmp_path, fake, areas=True, more=("UNSEEN_REASON",))
    dock.set_active(True)
    for name, lon in (("あおば", 139.7), ("しらせ", 139.75)):
        dock.map_clicked(lon, 35.6, None)
        dock.object_input.setText(name)
        dock.kind_input.setText("車両")
        dock.submit()
    assert wait_for(lambda: len(layer.rows) == 2 and not dock.sending_ids() and not dock._running and not dock._queue)
    dock.list_catalog_images([_listed("IMG2", 2)])
    assert wait_for(lambda: dock.book.current.id == "IMG2" and not dock._running and not dock._queue)
    fake.hold.clear()
    dock.set_area_mode(True)
    _box_corners(dock)
    dock._submit_area()
    # The area and the thing inside it (あおば) 不可 now, 送信中, while the server has not answered; しらせ (outside) not.
    [o] = [o for o in dock.book.here() if o.unseen]
    assert o.object_name == "あおば" and o.id in dock.sending_ids() and dock.book.areas_sending()
    assert not dock.unseen_inside_button.isVisible()
    fake.hold.set()
    assert wait_for(lambda: len(layer.rows) == 3 and not dock.sending_ids() and not dock.book.areas_sending())
    assert wait_for(lambda: not dock._running and not dock._queue)
    assert [o.object_name for o in dock.book.here() if o.unseen] == ["あおば"]
    # 「不可範囲内 n 件を不可に」 the same: しらせ in a 不可範囲 recorded later (a carried thing listed after) is held too.
    fake.hold.clear()
    dock.book.hold_area([[139.74, 35.59], [139.76, 35.59], [139.76, 35.61], [139.74, 35.61]], unseen="雲")
    dock.render()
    assert dock.unseen_inside_button.isVisible()
    dock.unseen_inside_button.click()
    assert sorted(o.object_name for o in dock.book.here() if o.unseen) == ["あおば", "しらせ"]
    fake.hold.set()
    assert wait_for(lambda: len(layer.rows) == 4 and not dock.sending_ids())


def test_a_read_that_read_nothing_does_not_draw_the_dock_again(bare, monkeypatch):
    """
    2026-12-15, tsudo 「最近カクカクするのが増えた」: 「AI 結果」 asked for the records around the image
    観測記録 had just read; nothing was read, and the dock was drawn again all the same (60–70 ms with
    300 records). A read says whether it changed anything (`changed`); one that did not is not drawn.
    """
    p, iface, dock, tmp_path = bare
    _shared(p, dock, tmp_path, FakeEsri())
    image_id = dock.book.current.id
    renders, got = [], []
    render = dock.render
    monkeypatch.setattr(dock, "render", lambda *a, **k: (renders.append(1), render(*a, **k)))
    # Read already: book.read_around says nothing (None), and the dock stays as it is.
    dock.fetch("まわりの記録の取得", lambda b: b.read_around(image_id), got.append, changed=lambda said: said is not None)
    assert wait_for(lambda: got and not dock._running and not dock._queue)
    assert got == [None] and renders == []
    # Without `changed` (as every other read): drawn again, as before.
    dock.fetch("まわりの記録の取得", lambda b: b.read_around(image_id), got.append)
    assert wait_for(lambda: len(got) == 2 and not dock._running and not dock._queue)
    assert renders == [1]
