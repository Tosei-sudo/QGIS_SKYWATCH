"""
判読と同定 in QGIS (tsudo 2026-12-05): 「このモノの詳細」's 同定 (根拠・確度,
「判読と矛盾」 said), the 判読の種別 shown in the list when it differs, AI
training on what was read.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.PyQt.QtWidgets import QPushButton  # noqa: E402
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core import audit  # noqa: E402
from mikage.core.obs.model import Observation, default_taxonomy  # noqa: E402
from mikage.qgis_io.train_io import labels_from_book  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import _flow_button, plugin  # noqa: E402,F401 (the fixture)


def test_identifying_a_thing_in_its_details(plugin, monkeypatch):
    p, iface, dock, layers, _ = plugin
    logged = []
    monkeypatch.setattr(audit, "record", lambda *a, **k: logged.append((a, k)))
    book = dock.book
    assert book.add_class(["船舶", "護衛艦"])
    book.add(139.7, 35.6, object="不明船", kind="船舶", activity="航行")
    dock.render()
    APP.processEvents()
    names = [dock.table.item(r, 0).text() for r in range(dock.table.rowCount())]
    _flow_button(dock.table, names.index("不明船")).click()
    dock.flow_more.set_open(True)
    APP.processEvents()
    assert dock.identify_basis.isVisible() and dock.identify_confidence.findData("確定") >= 0
    # Another branch than what was read: said, not stopped.
    dock.rekind_input.setText("航空機")
    assert dock.identify_warning.isVisibleTo(dock.flow_more) and "判読と矛盾: 記録 1 件" in dock.identify_warning.text()
    dock.rekind_input.setText("船舶 > 護衛艦")
    assert not dock.identify_warning.isVisibleTo(dock.flow_more)
    dock.identify_basis.setText("光学で艦番号を確認")
    dock.identify_confidence.setCurrentIndex(dock.identify_confidence.findData("確定"))
    [rename] = [b for b in dock.flow_more.findChildren(QPushButton) if b.text() == "名前・種別の変更"]
    rename.click()
    assert wait_for(lambda: {(o.kind, o.read_kind) for o in book.living()} == {("船舶 > 護衛艦", "船舶")})
    [(_args, kw)] = [x for x in logged if x[0][:2] == ("edit", "identify")]
    assert kw["detail"]["basis"] == "光学で艦番号を確認" and kw["detail"]["confidence"] == "確定"
    assert dock.identify_basis.text() == ""
    # The list: the kind found, and what was read.
    dock.render()
    kinds = [dock.table.item(r, 1).text() for r in range(dock.table.rowCount())]
    assert "船舶 > 護衛艦（判読: 船舶）" in kinds


def test_training_takes_what_was_read():
    identified = Observation("r1", "img", "img", None, "o1", "いずも", "船舶 > 護衛艦", "", True, "", 139.1, 35.1, 0, 0, length=20.0,
                             read_kind="船舶")
    gathered = labels_from_book([identified], [], default_taxonomy(), depth=2)
    assert [lb.cls for lb in gathered.labels] == ["船舶"]
