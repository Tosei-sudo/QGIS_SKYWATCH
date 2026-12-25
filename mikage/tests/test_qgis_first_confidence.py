"""
確度の初期値 in the 観測記録 dock (settings file `defaultConfidence`, tsudo 2026-12-25): a new record's form starts with it, for
every image or by the kind of the image's sensor, before the last record's value; a thing carried over and a record changed say their own.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402

from mikage.core.config import parse_config  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.obs.alert_sensors import forget_satellite_rows  # noqa: E402
from mikage.core.plan.kinds import set_kinds  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.obs_images import SATELLITE, image_layer  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff, ms  # noqa: E402

SATS = "https://example.com/arcgis/rest/services/Sats/FeatureServer/0"
KINDS = {"光学": "確定", "SAR": "推定"}


def esri() -> FakeEsri:
    fake = FakeEsri()
    sats = fake.add_layer(SATS, FakeLayer({"SAT_NAME": "esriFieldTypeString", "SENSOR_TYPE": "esriFieldTypeString",
                                           "TLE": "esriFieldTypeString"}, geometry=""))
    sats.add({"SAT_NAME": "WorldView-3", "SENSOR_TYPE": "光学"})
    sats.add({"SAT_NAME": "ICEYE-X2", "SENSOR_TYPE": "SAR"})
    return fake


@pytest.fixture
def dock(tmp_path, request):
    """The dock with an optical, a SAR and an unknown satellite's image, one day after another."""
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    forget_satellite_rows()
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    iface = FakeIface()
    p = small_plugin(iface, Observations, request=request)
    p.initGui()
    layers = []
    for day, satellite in ((1, "WorldView-3"), (2, "ICEYE-X2"), (3, "")):
        layer = image_layer(geotiff(tmp_path / f"d{day}.tif"), f"d{day}", image_id=f"IMG-{day}", time=ms(day))
        if satellite:
            layer.setCustomProperty(SATELLITE, satellite)
        layers.append(layer)
    QgsProject.instance().addMapLayers(layers)
    iface.canvas.setDestinationCrs(layers[0].crs())
    iface.canvas.setLayers(layers)
    iface.canvas.setExtent(layers[0].extent())
    d = p.api.observation_dock
    d.show()
    yield d
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    forget_satellite_rows()
    set_kinds(None)


def configure(dock, first, fake=None) -> None:
    value = {"observationVocabulary": {"defaultConfidence": first}}
    if fake is not None:
        value["satelliteCatalogs"] = [{"label": "衛星", "url": SATS, "fields": {"name": "SAT_NAME", "kind": "SENSOR_TYPE", "tle": "TLE"}}]
        dock.context.esri = lambda *_a, **_k: EsriClient(fake)
    config, problems = parse_config(value)
    assert problems == []
    dock.context.config = config
    dock.reset_stores()
    offer(dock.book, "船舶 > 護衛艦")
    dock.set_active(True)


def shown(dock) -> str:
    return dock.confidence_select.currentData()


def opened(dock, image: str, at: float = 139.7) -> str:
    """A new record's form opened on an image, what its 確度 starts with (the form closed again)."""
    assert dock.book.go_to(image)
    dock.render()
    dock.map_clicked(at, 35.6, None)
    value = shown(dock)
    assert not dock._typed()  # nothing asked when closed or on another image
    dock.close_form()
    return value


def test_a_new_record_starts_with_it_and_the_others_say_their_own(dock):
    configure(dock, "推定")
    assert dock.book.go_to("IMG-1")
    dock.map_clicked(139.7, 35.6, None)
    assert shown(dock) == "推定" and not dock._typed()
    dock.kind_input.setText("船舶 > 護衛艦")
    dock.submit()
    [first] = dock.book.here()
    assert first.confidence == "推定"
    # Chosen otherwise in the form, 確度なし too: kept as chosen.
    dock.map_clicked(139.71, 35.61, None)
    dock.kind_input.setText("船舶 > 護衛艦")
    dock.confidence_select.setCurrentIndex(0)
    dock.submit()
    [none] = [o for o in dock.book.here() if o.id != first.id]
    assert none.confidence == ""
    # Opened again, and carried over to the next image: the record's own, none too.
    dock.open_form(none.lon, none.lat, editing=none)
    assert shown(dock) == ""
    dock.close_form()
    assert dock.book.go_to("IMG-2")
    dock.open_form(none.lon, none.lat, source=none)
    assert shown(dock) == ""
    dock.close_form()
    dock.open_form(first.lon, first.lat, source=first)
    assert shown(dock) == "推定"


def test_it_comes_before_the_last_records_value(dock):
    """tsudo 2026-12-25: 「観測記録の確度については、前のやつよりも既定値を優先してほしい」 (新規の記録は前回の値から始める)."""
    configure(dock, "推定")
    dock.carry_check.setChecked(True)
    dock.book.remember("船舶 > 護衛艦", "停泊", "確定")
    assert dock.book.go_to("IMG-1")
    dock.map_clicked(139.7, 35.6, None)
    # The last record's kind and activity all the same.
    assert (dock.kind_input.text(), dock.activity_input.text(), shown(dock)) == ("船舶 > 護衛艦", "停泊", "推定")
    dock.close_form()
    # 確度なし written: that too.
    configure(dock, "")
    dock.book.remember("船舶 > 護衛艦", "停泊", "確定")
    assert opened(dock, "IMG-1") == ""


def test_the_last_records_value_where_the_settings_say_nothing(dock):
    fake = esri()
    configure(dock, {"SAR": "推定"}, fake)
    dock.carry_check.setChecked(True)
    dock.book.remember("船舶 > 護衛艦", "停泊", "確定")
    assert dock.book.go_to("IMG-2")
    dock.render()
    assert wait_for(lambda: dock._sensor_rows_whole)
    assert [opened(dock, i) for i in ("IMG-1", "IMG-2", "IMG-3")] == ["確定", "推定", "確定"]
    # The last record's is the person's own: 「項目を抽出」 leaves it, the settings' it may change.
    assert dock.book.go_to("IMG-3")
    dock.render()
    dock.map_clicked(139.7, 35.6, None)
    assert dock.fields_values()["confidence"] == "確定"
    # The satellite typed: SAR now, the settings' level.
    dock.satellite_input.setEditText("ICEYE-X2")
    dock._set_image_satellite()
    assert shown(dock) == "推定" and not dock._typed() and dock.fields_values()["confidence"] == ""
    dock.close_form()
    dock.carry_check.setChecked(False)
    assert opened(dock, "IMG-1") == ""


def test_by_the_kind_of_the_images_sensor(dock):
    fake = esri()
    configure(dock, {**KINDS, "*": "不明"}, fake)
    # Read in the background once an image is there.
    assert wait_for(lambda: dock._sensor_rows_whole)
    assert [opened(dock, i) for i in ("IMG-1", "IMG-2", "IMG-3")] == ["確定", "推定", "不明"]
    # The satellite typed for the image that does not say: its kind from then on, in the form open too.
    assert dock.book.go_to("IMG-3")
    dock.render()
    dock.map_clicked(139.7, 35.6, None)
    assert shown(dock) == "不明"
    dock.satellite_input.setEditText("ICEYE-X2")
    dock._set_image_satellite()
    assert shown(dock) == "推定" and not dock._typed()


def test_a_form_opened_before_the_kinds_are_read_gets_its_level_unless_changed(dock):
    fake = esri()
    configure(dock, KINDS, fake)
    assert wait_for(lambda: dock._sensor_rows_whole)
    rows, names = dock._sensor_rows, dock._sensor_names

    def unread():
        dock._sensor_rows, dock._sensor_rows_of, dock._sensor_rows_whole = (), None, False

    def read():
        dock._sensor_rows, dock._sensor_names, dock._sensor_rows_of, dock._sensor_rows_whole = rows, names, dock.context.config, True
        dock._first_confidence_again()

    unread()
    assert dock.book.go_to("IMG-1")
    dock.map_clicked(139.7, 35.6, None)
    assert shown(dock) == ""
    read()
    assert shown(dock) == "確定" and not dock._typed()
    dock.close_form()
    # Chosen by the person meanwhile: left.
    unread()
    dock.map_clicked(139.7, 35.6, None)
    dock.confidence_select.setCurrentIndex(dock.confidence_select.findData("不明"))
    read()
    assert shown(dock) == "不明"


def test_the_satellites_are_not_read_for_one_level(dock):
    fake = esri()
    configure(dock, "推定", fake)
    assert opened(dock, "IMG-2") == "推定"
    assert dock._sensor_rows_asked == (None, "")


def test_the_note_may_say_another_than_the_one_put_in(dock):
    """「項目を抽出」 fills the empty fields: 確度の初期値, not chosen by the person, counts as empty."""
    configure(dock, "推定")
    assert dock.book.go_to("IMG-1")
    dock.map_clicked(139.7, 35.6, None)
    assert dock.fields_values()["confidence"] == ""
    dock.confidence_select.setCurrentIndex(dock.confidence_select.findData("確定"))
    assert dock.fields_values()["confidence"] == "確定"
