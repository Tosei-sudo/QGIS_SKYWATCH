"""
同時に編集したとき (tsudo 2026-12-23, card 「全部作る」): TBL_DASHBOARD_EDITING says who edits a dashboard now
(core/dashboard_editing.py), and the page is told of a version saved meanwhile (core/dashboards.py `/editing`).
"""
from __future__ import annotations

import pytest

from mikage.core import dashboard_editing as edit
from mikage.core import dashboards as dash
from mikage.core.analysis_server import error_value
from mikage.core.config import parse_config
from mikage.core.edit_stamp import now_ms
from mikage.core.esri import ConflictError, EsriClient, EsriError, UnreachableError
from mikage.core.sources import EsriSource
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_dashboard_talk import ROOT, TalkEnv, ok, save, tables, why
from mikage.tests.test_dashboards import FIELDS, LAYOUT, URL, Env

S, D = "esriFieldTypeString", "esriFieldTypeDate"
EDITING = {"EDITING_ID": S, "DASHBOARD_ID": S, "EDIT_USER": S, "STARTED_AT": D, "SEEN_AT": D}
SOURCE = EsriSource(ROOT + "3", dict(edit.DEFAULT_EDITING_FIELDS))
A, B, C = "DE-AAAAAAAA", "DE-BBBBBBBB", "DE-CCCCCCCC"
MINUTE = 60_000


class EditEnv(TalkEnv):
    def editing(self):
        return SOURCE


@pytest.fixture
def four():
    fake = FakeEsri()
    tables(fake, {**FIELDS, "UPDATED_USER": S})
    return fake, fake.add_layer(ROOT + "3", FakeLayer(dict(EDITING), "esriGeometryNull"))


def ask(d, item, window, on=True):
    return ok(d.handle("POST", "/editing", {}, {"dashboard": item["id"], "window": window, "on": on}))


def names(answer):
    return [(e["user"], e["mine"]) for e in answer["editors"]]


def test_the_settings_entry():
    config, problems = parse_config({"dashboards": URL, "dashboardEditing": ROOT + "3"})
    assert not problems and config.dashboard_editing == SOURCE
    assert parse_config({"dashboards": URL})[0].dashboard_editing is None


def test_who_else_edits_and_until_when(four):
    fake, rows = four
    suzuki, tanaka = (dash.Dashboards(EditEnv(fake, n)) for n in ("suzuki", "TANAKA"))
    item = save(suzuki)
    assert names(ask(suzuki, item, A)) == []
    assert names(ask(tanaka, item, B)) == [("suzuki", False)]
    # The person's own second window; one row a window, said again or not.
    assert names(ask(suzuki, item, C)) == [("suzuki", True), ("TANAKA", False)]
    assert names(ask(suzuki, item, A)) == [("TANAKA", False), ("suzuki", True)]
    assert len(rows.rows) == 3
    other = save(suzuki)
    assert names(ask(tanaka, other, B)) == []
    ask(tanaka, other, B, on=False)
    # Saved, stopped or closed: gone (once more does no harm).
    for _ in range(2):
        assert ask(suzuki, item, C, on=False) == {"editors": []}
    assert names(ask(tanaka, item, B)) == [("suzuki", False)]


def test_a_window_not_heard_of_is_of_nobody(four):
    fake, rows = four
    item = save(dash.Dashboards(EditEnv(fake, "suzuki")))
    client, start = EsriClient(fake), now_ms()
    suzuki, tanaka = (edit.Editing(client, SOURCE, item["id"], n) for n in ("suzuki", "tanaka"))
    suzuki.tell(A, start)
    assert [e["since"] for e in tanaka.tell(B, start + 2 * MINUTE)] == [start]
    assert tanaka.tell(B, start + 4 * MINUTE) == [] and len(rows.rows) == 2
    # Back (the PC woke up): as before.
    suzuki.tell(A, start + 5 * MINUTE)
    assert [e["since"] for e in tanaka.tell(B, start + 5 * MINUTE)] == [start]
    # A day later the row goes.
    tanaka.tell(B, start + 5 * MINUTE + edit.DROP_MS + 1)
    assert [r["attributes"]["EDITING_ID"] for r in rows.rows] == [B]


def test_a_row_dropped_by_another_at_the_same_time(four, monkeypatch):
    # The page may say twice at once that it stopped (2026-12-24, a 500 now and then in mikage-analysis's e2e tests).
    fake, rows = four
    item = save(dash.Dashboards(EditEnv(fake, "suzuki")))
    client = EsriClient(fake)
    suzuki, tanaka = (edit.Editing(client, SOURCE, item["id"], n) for n in ("suzuki", "tanaka"))
    suzuki.tell(A)
    read = suzuki._rows

    def then_dropped():
        found = read()
        monkeypatch.setattr(suzuki, "_rows", read)
        tanaka.stop(A)
        return found

    monkeypatch.setattr(suzuki, "_rows", then_dropped)
    suzuki.stop(A)
    assert not rows.rows
    # The deleted dashboard's: the rest goes all the same, also where the server takes all or none.
    suzuki.tell(A)
    tanaka.tell(B)
    sent, edit_rows = [], suzuki.table.edit

    def all_or_none(deletes):
        sent.append(deletes)
        if len(deletes) > 1:
            raise EsriError(code="E305")
        edit_rows(deletes=deletes)

    monkeypatch.setattr(suzuki.table, "edit", all_or_none)
    monkeypatch.setattr(suzuki, "_rows", then_dropped)
    suzuki.clear()
    assert [len(s) for s in sent] == [2, 1] and not rows.rows
    # Refused for another reason: said.
    tanaka.tell(B)
    monkeypatch.setattr(suzuki.table, "edit", lambda deletes: (_ for _ in ()).throw(EsriError(code="E305")))
    with pytest.raises(EsriError):
        suzuki.clear()


def test_a_version_saved_meanwhile_and_a_deleted_dashboard(four):
    fake, rows = four
    suzuki = dash.Dashboards(EditEnv(fake, "suzuki"))
    item = save(suzuki)
    assert ask(suzuki, item, A)["revision"] == 1
    # (Another window's.)
    fake.layers[URL].rows[0]["attributes"].update(UPDATED_USER="tanaka", REVISION=2, UPDATED_DATE=1_766_540_000_000)
    told = ask(suzuki, item, A)
    assert (told["revision"], told["updatedBy"], told["updated"]) == (2, "tanaka", 1_766_540_000_000)
    assert ok(suzuki.handle("GET", "/one", {"id": [item["id"]]}, None))["item"]["updatedBy"] == "tanaka"
    # The version alone (a page that only shows the dashboard asks so: it is not one who edits).
    version = lambda: ok(suzuki.handle("GET", "/version", {"id": [item["id"]]}, None))
    assert version() == {k: told[k] for k in ("revision", "updated", "updatedBy")} and len(rows.rows) == 1
    with pytest.raises(ConflictError):
        suzuki.handle("POST", "/save", {}, {"id": item["id"], "revision": 1, "title": "x", "layout": LAYOUT})
    # Put together by the page: on top of the newer version.
    assert save(suzuki, id=item["id"], revision=2)["revision"] == 3
    ok(suzuki.handle("POST", "/delete", {}, {"id": item["id"]}))
    assert not rows.rows
    assert ask(suzuki, item, A) == {"editors": [], "gone": True} and version() == {"gone": True} and not rows.rows


def test_without_the_table_the_version_is_told_all_the_same(four):
    fake, _rows = four
    plain = dash.Dashboards(Env(fake, "suzuki"))
    item = save(plain)
    assert ask(plain, item, A)["revision"] == 1 and ask(plain, item, A, on=False) == {"editors": []}

    class Broken(EditEnv):
        def editing(self):
            return EsriSource(ROOT + "3", {**edit.DEFAULT_EDITING_FIELDS, "seen": "NONE"})

    told = ask(dash.Dashboards(Broken(fake, "suzuki")), item, A)
    assert told["revision"] == 1 and told["editors"] == [] and "必要な項目なし" in told["note"]
    for body in ({"dashboard": item["id"], "window": "x"}, {"window": A}, None):
        assert "送信形式が不正" in why(plain.handle("POST", "/editing", {}, body))


def test_the_page_tells_a_conflict_from_other_errors():
    assert error_value(ConflictError())["error"]["id"] == "E301"
    assert error_value(EsriError(code="E302"))["error"]["id"] == "E302"
    assert error_value(UnreachableError())["error"]["code"] == 0
    assert "id" not in error_value(ValueError("x"))["error"]
