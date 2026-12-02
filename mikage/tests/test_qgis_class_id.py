"""
「記録の種別を統一…」 in QGIS (分類 ID, tsudo 2026-12-01): the button under 「分類体系の編集」 (その他 ▾),
the counts asked about first, and nothing changed when the person says no.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core.obs.model import Observation  # noqa: E402
from mikage.core.obs.taxonomy import default_member_id, find  # noqa: E402
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401 (the fixture)

SHIPS = [{"name": "船舶", "nameLabel": "艦名", "children": [{"name": "護衛艦", "members": ["いずも", "かが"]}]}]


def _old(rid: str, kind: str, name: str = "") -> Observation:
    return Observation(id=rid, image_id="d1", image_name="d1.tif", image_time=1, object_id=rid, object_name=name, kind=kind,
                       activity="", present=True, note="", lon=139.7, lat=35.6, created_at=5, updated_at=5, deleted_at=None)


def test_the_records_kept_before_are_given_their_ids_once_the_person_says_so(plugin):
    p, iface, dock, layers, _ = plugin
    editor = p.docks["SatObsTaxonomy"]
    book = dock.book
    assert book.set_taxonomy(SHIPS)
    # 「その他 ▾」 (tsudo 2026-12-01, 同時に出る UI を減らす): 展開・折りたたみ・最新を取得 too.
    assert [a.text() for a in editor.more.actions()] == ["展開", "折りたたみ", "最新を取得", "全体の諸元の項目…", "記録の種別を統一…"]
    # Written by an older plugin, behind this one's back.
    book.store.save([_old("r1", "船舶 > 護衛艦", "かが"), _old("r2", "自由な種別")])
    asked: list[str] = []
    dock.sync_record_classes(ask=lambda text: asked.append(text) and False)
    assert "・分類 ID を入れる: 1 件" in asked[0] and "・個体 ID を入れる: 1 件" in asked[0] and "分類体系にない種別の記録 1 件はそのまま: 自由な種別（1）" in asked[0]
    assert {m.id: m.class_id for m in book.store.class_marks()}["r1"] == ""
    dock.sync_record_classes(ask=lambda text: True)
    kept = {o.id: o for o in book.store.load()}
    escort = find(book.kept_taxonomy(), ["船舶", "護衛艦"])
    # かが kept by its name alone: the id its class and name make (kept when it is renamed).
    assert kept["r1"].class_id == escort.id and kept["r1"].member_id == default_member_id(escort.path, "かが")
    assert kept["r1"].updated_at == 5 and kept["r2"].class_id == ""
    dock.sync_record_classes(ask=lambda text: pytest.fail("nothing left to ask about"))
