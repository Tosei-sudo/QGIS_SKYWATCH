"""長さからの候補 in the observation dock's form (ui/obs_dock/form.py _render_size_candidates): a new record measured is
offered the classes and known individuals of a like 全長, under the 大分類 chosen and the 所属組織 filter (org_keeps)."""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtWidgets import QToolButton  # noqa: E402

from mikage.core.obs.taxonomy import Member, Taxon  # noqa: E402
from mikage.tests.qgis_fakes import shown_tip  # noqa: E402
from mikage.tests.test_qgis_observations import plugin as obs_plugin  # noqa: E402,F401

TAXA = [
    Taxon(["船舶", "タンカー", "A型"], specs={"全長": "170", "全幅": "36"}, members=["あさひ丸", "ゆうひ丸"],
          member_info={"あさひ丸": Member("あさひ丸", {"全長": "167"})}),
    Taxon(["船舶", "貨物船", "B型"], specs={"全長": "160", "全幅": "25"}),
    Taxon(["船舶", "貨物船", "C型"], specs={"全長": "163"}),
    Taxon(["船舶", "客船", "D型"], specs={"全長": "200"}),
    Taxon(["航空機", "大型機", "E型"], specs={"全長": "166"}),
]


def chips(dock) -> list[str]:
    """The 長さからの候補 (not 「すべて候補に」 after them: 候補の種別, test_qgis_kind_candidates.py)."""
    return [b.text() for b in dock.size_box.findChildren(QToolButton)
            if b.objectName() != "obsSizeAllCandidates"] if dock.size_box.isVisible() else []


def chip(dock, text: str) -> QToolButton:
    return next(b for b in dock.size_box.findChildren(QToolButton) if b.text().startswith(text))


def measure(dock, west: float = 139.7) -> None:
    """A thing measured by two points (166.8 m, rear then front), its form opened on 船舶."""
    dock.set_two_point(True)
    dock.map_clicked(west, 35.5985, None)
    dock.map_clicked(west, 35.6, None)
    assert dock.form.isVisible() and float(dock.length_input.text()) == pytest.approx(166.8, abs=0.2)
    dock.kind_input.setText("船舶")
    dock._kind_changed()


def test_a_new_record_measured_is_offered_classes_and_individuals_by_length(obs_plugin):
    p, iface, dock, layers, _ = obs_plugin
    assert dock.book.set_taxonomy(TAXA)
    measure(dock)
    # At most three, nearest first, on 「基本」 under 「対象物」: あさひ丸's own 167 m, A型 170 m, C型 163 m (B型 160 m fourth).
    assert dock.size_box.isVisibleTo(dock.basic_page)
    assert chips(dock) == ["長さから:", "あさひ丸 167 m（±0%）", "A型 170 m（−2%）", "C型 163 m（+2%）"][1:]
    tip = shown_tip(chip(dock, "A型").toolTip())
    assert "船舶 > タンカー > A型" in tip and "全長 170 m・測った長さ 166.8 m" in tip and "全幅 36 m" in tip
    # A class: its kind, the button pressed; never put in by itself.
    assert dock.kind_input.text() == "船舶"
    chip(dock, "A型").click()
    assert dock.kind_input.text() == "船舶 > タンカー > A型" and dock.object_input.text() == ""
    assert chip(dock, "A型").isChecked() and not chip(dock, "あさひ丸").isChecked()
    # An individual: its name in 「対象物」 too.
    chip(dock, "あさひ丸").click()
    assert dock.object_input.text() == "あさひ丸" and dock.kind_input.text() == "船舶 > タンカー > A型"
    assert chip(dock, "あさひ丸").isChecked()
    # Another 大分類: only its classes.
    dock.object_input.clear()
    dock.choose_kind(["航空機"])
    assert chips(dock) == ["E型 166 m（±0%）"]
    dock.choose_kind(["船舶"])
    # The 所属組織 filter (the dock's org_keeps): what it does not keep is left out, the next comes up.
    dock.org_keeps = lambda path, member: path[-1] != "C型"
    dock._render_size_candidates()
    assert chips(dock) == ["あさひ丸 167 m（±0%）", "A型 170 m（−2%）", "B型 160 m（+4%）"]
    del dock.org_keeps
    dock._render_size_candidates()
    assert len(chips(dock)) == 3


def test_not_offered_for_a_thing_known_carried_over_or_changed_nor_without_a_length(obs_plugin):
    p, iface, dock, layers, _ = obs_plugin
    assert dock.book.set_taxonomy(TAXA)
    measure(dock)
    dock.object_input.setText("タンカーA")
    dock.kind_input.setText("船舶 > タンカー > A型")
    dock.submit()
    [a] = dock.book.living()
    assert not dock.size_box.isVisible()
    # The next image: the same thing offered (同一候補); its name typed, it is that thing: no 長さから.
    dock.step(1)
    measure(dock)
    assert [c.name for c in dock.offered] == ["タンカーA"] and chips(dock)
    dock.object_input.setText("タンカーA")
    dock._object_typed()
    assert not dock.size_box.isVisible() and dock.size_offered == []
    dock.close_form()
    # Carried over (継続) or a record changed: none.
    dock.open_form(a.lon, a.lat, source=a)
    assert dock.form.isVisible() and float(dock.length_input.text()) == pytest.approx(166.8, abs=0.2) and not dock.size_box.isVisible()
    dock.close_form()
    dock.step(-1)
    dock.open_form(a.lon, a.lat, editing=a)
    assert not dock.size_box.isVisible()
    dock.close_form()
    # One point: no length until one is typed on 「詳細」.
    dock.set_two_point(False)
    dock.map_clicked(139.75, 35.62, None)
    assert dock.form.isVisible() and dock.length_input.text() == "" and not dock.size_box.isVisible()
    dock.kind_input.setText("船舶")
    dock.length_input.setText("201 m")
    dock.length_input.textEdited.emit("201 m")
    assert chips(dock) == ["D型 200 m（±0%）"]
