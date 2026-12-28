"""
共有の関心地域の取り込み (tsudo 2026-12-07, design as recommended): columns guessed, values read, areas
matched by 管理番号 only, a new area whose name exists left out unless ticked, parts by 管理番号/name,
points as circles only when asked, the import (numbered, parents in the file) and its undo.
"""
import pytest

from mikage.core.area_import import (
    ERROR, FROM_SHAPE, NEW, SAME, UPDATE, ImportRequest, Known, SourceRow, apply_import, guess_uses, plan_import, undo_import,
)
from mikage.core.esri import UnreachableError
from mikage.core.named_areas import AreaCategory, load_areas
from mikage.tests.test_named_areas import box, setup


def ring(w, s, e, n):
    return box(w, s, e, n)["rings"]


def known_of(client, settings, **more):
    lst = load_areas(client, settings)
    return Known(areas=lst.areas, categories=lst.categories or [], countries=[("JP", "日本"), ("US", "アメリカ合衆国")],
                 kinds=["港", "海域", "施設"], teams=["第1班", "第2班"], roles=None, lengths={"name": 20}, **more)


def test_columns_are_guessed_from_their_names():
    assert guess_uses(["Name", "description", "fid"]) == {"name": "Name", "note": "description"}
    cols = ["NAME", "NAME_KANA", "NAMED_AREA_ID", "CATEGORY_ID", "COUNTRY_CODE", "PARENT_ID", "OWNER_GROUP", "KIND_EN", "id"]
    got = guess_uses(cols, {"name": "NAME", "kana": "NAME_KANA", "id": "NAMED_AREA_ID", "category": "CATEGORY_ID",
                            "country": "COUNTRY_CODE", "parent": "PARENT_ID", "ownerGroup": "OWNER_GROUP"})
    assert got == {"name": "NAME", "kana": "NAME_KANA", "id": "NAMED_AREA_ID", "country": "COUNTRY_CODE", "category": "CATEGORY_ID",
                   "parent": "PARENT_ID", "ownerGroup": "OWNER_GROUP"}
    # Japanese headers, width and case aside; a generic 「id」 is never the 管理番号.
    assert guess_uses(["名称", "ﾖﾐ", "管理番号", "カテゴリ", "国名", "重要度", "色", "備考"]) == {
        "name": "名称", "id": "管理番号", "category": "カテゴリ", "country": "国名", "priority": "重要度", "color": "色", "note": "備考"}
    assert guess_uses(["id", "code"]) == {}


def test_the_dry_run_says_what_each_feature_becomes():
    client, settings, _areas, _c = setup()
    rows = [
        # 管理番号 of 横須賀港: an update of the items with a value (the empty よみがな keeps it); its shape moved.
        SourceRow(1, {"名前": "横須賀港", "管理番号": "na-000101", "カテゴリー": "空港", "よみ": ""}, ring(139.7, 35.2, 139.9, 35.4)),
        # A new area: the values for new areas fill what has no column (用途・国 from the shape).
        SourceRow(2, {"名前": "猿島", "カテゴリー": "軍港", "種類": "島"}, ring(139.80, 35.28, 139.82, 35.30)),
        # Its name is an area's: not ticked at first.
        SourceRow(3, {"名前": "長浦港"}, ring(139.73, 35.30, 139.75, 35.31)),
        # Two features of one name: one area of two parts.
        SourceRow(4, {"名前": "浦賀水道"}, ring(139.70, 35.10, 139.75, 35.15)),
        SourceRow(5, {"名前": "浦賀水道"}, ring(139.76, 35.10, 139.80, 35.15)),
        # A point is left out (a new area without a polygon cannot be made), a line too.
        SourceRow(6, {"名前": "灯台"}, points=[(139.75, 35.25)]),
        SourceRow(7, {"名前": "航路"}, line=True),
        # 東京湾 as it is: nothing changes.
        SourceRow(8, {"名前": "東京湾", "管理番号": "NA-000001"}),
        # Too long a name.
        SourceRow(9, {"名前": "とても長い名前の地域で二十文字を超えるもの"}, ring(139.0, 35.0, 139.1, 35.1)),
    ]
    request = ImportRequest(uses={"name": "名前", "id": "管理番号", "category": "カテゴリー", "kind": "種類", "kana": "よみ"},
                            defaults={"use": "関心地域", "country": FROM_SHAPE, "ownerGroup": "第2班"})
    plan = plan_import(rows, request, known_of(client, settings))
    by = {line.rows[0]: line for line in plan.lines}
    assert by[1].action == UPDATE and by[1].changes == ["カテゴリー", "形"] and by[1].area.category == "AIRPORT"
    assert by[1].area.kana == "よこすかこう" and by[1].area.owner_group == "" and by[1].shape  # values for new areas only
    new = by[2]
    assert new.action == NEW and new.ticked and new.area.category == "PORT-NAVAL" and new.area.use == "関心地域"
    assert new.area.owner_group == "第2班" and new.country_from_shape and new.area.kind == ""
    assert "種類「島」は設定の一覧になし（空）" in new.text()
    assert by[3].action == NEW and not by[3].ticked and "同じ名前の地域「長浦港」がある" in by[3].text()
    assert by[4].rows == [4, 5] and len(by[4].area.rings) == 2 and "地物 2 件を 1 つに" in by[4].text()
    assert by[6].action == ERROR and "面の形なし" in by[6].text() and "点 1 件は取り込まない" in by[6].text()
    assert by[7].action == ERROR and "線 1 件は取り込まない" in by[7].text()
    assert by[8].action == SAME and not by[8].ticked
    assert by[9].action == ERROR and "名前が 20 文字を超える" in by[9].text()
    assert [line.rows[0] for line in plan.chosen()] == [1, 2, 4]
    assert [line.rows[0] for line in plan.chosen({"r3": True, "r1": False})] == [2, 3, 4]
    assert plan.summary() == "新規 3 件・更新 1 件・変更なし 1 件・取り込み不可 3 件・注意 2 件"
    # Points as circles of 500 m; without joining, two features are two areas.
    plan = plan_import(rows[3:6], ImportRequest(uses={"name": "名前"}, point_radius=500, join_parts=False), known_of(client, settings))
    assert [line.action for line in plan.lines] == [NEW, NEW, NEW] and len(plan.lines[2].area.rings) == 1
    # The shapes of existing areas kept: 横須賀港 changes its category only.
    plan = plan_import(rows[:1], ImportRequest(uses={"name": "名前", "id": "管理番号", "category": "カテゴリー"}, keep_shapes=True),
                       known_of(client, settings))
    assert plan.lines[0].changes == ["カテゴリー"] and not plan.lines[0].shape


def test_values_are_read_or_noted():
    client, settings, _areas, _c = setup()
    rows = [SourceRow(1, {"n": "A", "use": "両方", "c": "日本", "p": "1200", "col": "dc2626", "a": "停止", "t": "第1班", "al": "あ、い"},
                      ring(139, 35, 139.1, 35.1)),
            SourceRow(2, {"n": "B", "use": "海", "c": "XX", "p": "abc", "col": "red", "a": "?", "t": "班"}, ring(139, 35, 139.1, 35.1))]
    uses = {"name": "n", "use": "use", "country": "c", "priority": "p", "color": "col", "active": "a", "ownerGroup": "t", "alias": "al"}
    plan = plan_import(rows, ImportRequest(uses=uses), known_of(client, settings))
    a, b = (line.area for line in plan.lines)
    assert (a.use, a.country, a.priority, a.color, a.active, a.owner_group, a.aliases) == (
        "両方", "JP", None, "#dc2626", False, "第1班", ("あ", "い"))
    assert "重要度「1200」は 1〜1000 の整数以外（既定）" in plan.lines[0].text()
    assert (b.use, b.country, b.color, b.active, b.owner_group) == ("関心地域", "", "", True, "")
    text = plan.lines[1].text()
    for words in ("用途「海」は地名・関心地域・両方のどれにも該当なし（既定の値）", "国「XX」が国の一覧になし（空）", "色「red」は #rrggbb 以外（カテゴリーの色）",
                  "有効「?」は 1/0・有効/停止 以外（有効）", "担当チーム「班」なし（空）"):
        assert words in text
    # An update keeps the area's value where the cell cannot be read.
    rows = [SourceRow(1, {"id": "NA-000101", "cat": "ない", "pr": "x"})]
    plan = plan_import(rows, ImportRequest(uses={"id": "id", "category": "cat", "priority": "pr"}), known_of(client, settings))
    line = plan.lines[0]
    assert line.action == SAME and line.area.category == "PORT" and line.area.priority == 300 and "（今のまま）" in line.text()


def test_parents_by_number_or_name_in_the_file():
    client, settings, _areas, _c = setup()
    rows = [SourceRow(1, {"n": "三浦半島", "p": "東京湾"}, ring(139.6, 35.1, 139.7, 35.3)),
            SourceRow(2, {"n": "城ヶ島", "p": "三浦半島"}, ring(139.61, 35.13, 139.63, 35.14)),
            SourceRow(3, {"n": "観音崎", "p": "どこか"}, ring(139.74, 35.25, 139.76, 35.26))]
    plan = plan_import(rows, ImportRequest(uses={"name": "n", "parent": "p"}), known_of(client, settings))
    a, b, c = plan.lines
    assert a.area.parent == "NA-000001" and b.parent_line == "r1" and c.area.parent == "" and "上位の地域「どこか」が見つからない（空）" in c.text()
    result = apply_import(client, settings, plan.chosen(), source="test.geojson")
    assert not result.failed and [x.id for x in result.added] == ["NA-000102", "NA-000103", "NA-000104"]
    assert [x.parent for x in result.added] == ["NA-000001", "NA-000102", ""]


def test_import_numbers_updates_and_undoes():
    client, settings, areas, _c = setup(kinds=[{"name": "港", "en": "Port"}, "海域"])
    rows = [SourceRow(1, {"名前": "横須賀港", "管理番号": "NA-000101", "カテゴリー": "空港", "種類": "海域"}, ring(139.7, 35.2, 139.9, 35.4)),
            SourceRow(2, {"名前": "猿島", "種類": "港"}, ring(139.80, 35.28, 139.82, 35.30)),
            SourceRow(3, {"名前": "第二海堡", "管理番号": "NA-000500"}, ring(139.74, 35.30, 139.75, 35.31))]
    known = known_of(client, settings)
    plan = plan_import(rows, ImportRequest(uses={"name": "名前", "id": "管理番号", "category": "カテゴリー", "kind": "種類"},
                                           defaults={"use": "関心地域", "country": FROM_SHAPE}), known)
    before = {r["attributes"]["OBJECTID"]: dict(r["attributes"]) for r in areas.rows}
    shape_before = areas.rows[1]["geometry"]
    result = apply_import(client, settings, plan.chosen(), country_at=lambda lon, lat: "JP", source="t.shp")
    assert not result.failed and len(result.added) == 2 and len(result.updated) == 1 and result.moved == ["NA-000101"]
    rows_now = {r["attributes"]["NAME"]: r for r in areas.rows}
    saru = rows_now["猿島"]["attributes"]
    assert saru["NAMED_AREA_ID"] == "NA-000501" and saru["KIND"] == "港" and saru["KIND_EN"] == "Port" and saru["COUNTRY_CODE"] == "JP"
    assert saru["AREA_USE"] == "関心地域" and rows_now["第二海堡"]["attributes"]["NAMED_AREA_ID"] == "NA-000500"
    yoko = rows_now["横須賀港"]["attributes"]
    # Only the items changed are written: the よみがな and the 別名 stay.
    assert yoko["CATEGORY_ID"] == "AIRPORT" and yoko["KIND"] == "海域" and yoko["KIND_EN"] is None
    assert yoko["NAME_KANA"] == "よこすかこう" and yoko["NAME_ALIAS"] == "Yokosuka、横須賀"
    assert "取り込み: 新規 2 件・更新 1 件" == result.text()
    # Undone: the new areas deleted, 横須賀港 as it was (shape too).
    assert undo_import(client, settings, result) == []
    assert {r["attributes"]["OBJECTID"] for r in areas.rows} == set(before)
    yoko = next(r for r in areas.rows if r["attributes"]["NAME"] == "横須賀港")
    assert yoko["attributes"]["CATEGORY_ID"] == "PORT" and yoko["attributes"]["KIND"] == "港" and yoko["geometry"]["rings"] == shape_before["rings"]


def test_a_number_taken_meanwhile_fails_that_area_only():
    client, settings, areas, _c = setup()
    rows = [SourceRow(1, {"n": "A", "id": "NA-000900"}, ring(139, 35, 139.1, 35.1)), SourceRow(2, {"n": "B"}, ring(139, 35, 139.1, 35.1))]
    plan = plan_import(rows, ImportRequest(uses={"name": "n", "id": "id"}), known_of(client, settings))
    areas.add({"NAME": "別の PC", "NAMED_AREA_ID": "NA-000900"}, box(130, 30, 130.1, 30.1))
    result = apply_import(client, settings, plan.chosen())
    assert result.failed == [("A", "管理番号「NA-000900」はほかの地域が使用中")] and [a.name for a in result.added] == ["B"]
    assert result.added[0].id == "NA-000901"


@pytest.fixture
def broken_off(monkeypatch):
    """An import whose nth writing never reaches the server: (its result, the rows, the client and its settings)."""
    def run(nth: int):
        client, settings, areas, _c = setup()
        rows = [SourceRow(1, {"n": "三浦半島"}, ring(139.6, 35.1, 139.7, 35.3)), SourceRow(2, {"n": "城ヶ島", "p": "三浦半島"}, ring(139.61, 35.13, 139.63, 35.14)),
                SourceRow(3, {"n": "横須賀港", "id": "NA-000101", "k": "海域"})]
        plan = plan_import(rows, ImportRequest(uses={"name": "n", "id": "id", "parent": "p", "kind": "k"}), known_of(client, settings))
        assert [line.action for line in plan.chosen()] == [NEW, NEW, UPDATE]
        write, written = client.apply_edits, []

        def apply_edits(*args, **kw):
            written.append(kw)
            if len(written) == nth:
                raise UnreachableError(detail="gis.example")
            return write(*args, **kw)

        monkeypatch.setattr(client, "apply_edits", apply_edits)
        return apply_import(client, settings, plan.chosen()), areas, client, settings
    return run


def test_what_was_saved_stays_in_the_result_when_a_later_step_fails(broken_off):
    # The numbers (the 2nd writing): the areas added are told, with no number, and can be undone.
    result, areas, client, settings = broken_off(2)
    assert [(a.name, a.id) for a in result.added] == [("三浦半島", ""), ("城ヶ島", "")] and [a.name for a in result.updated] == ["横須賀港"]
    assert [name for name, _why in result.failed] == ["三浦半島", "城ヶ島", "城ヶ島"]
    assert result.failed[0][1].startswith("管理番号: ") and result.failed[2][1] == "上位の地域の設定不可（上位の地域に管理番号がない）"
    assert undo_import(client, settings, result) == [] and len(areas.rows) == 4
    # The updates (the 3rd), then the parents (the 4th).
    result, *_rest = broken_off(3)
    assert [a.id for a in result.added] == ["NA-000102", "NA-000103"] and not result.updated
    assert [name for name, _why in result.failed] == ["横須賀港"] and result.failed[0][1].startswith("更新: ")
    result, *_rest = broken_off(4)
    assert len(result.added) == 2 and len(result.updated) == 1
    assert [name for name, _why in result.failed] == ["城ヶ島"] and result.failed[0][1].startswith("上位の地域: ")


def test_an_import_that_saved_nothing_fails(broken_off):
    with pytest.raises(UnreachableError):
        broken_off(1)


def test_categories_by_name_or_id():
    client, settings, _a, _c = setup()
    known = known_of(client, settings)
    known.categories = [AreaCategory(id="PORT", name="港湾"), AreaCategory(id="X", name="PORT")]
    rows = [SourceRow(1, {"n": "A", "c": "port"}, ring(139, 35, 139.1, 35.1)), SourceRow(2, {"n": "B", "c": "ＰＯＲＴ"}, ring(139, 35, 139.1, 35.1)),
            SourceRow(3, {"n": "C", "c": "港湾"}, ring(139, 35, 139.1, 35.1))]
    plan = plan_import(rows, ImportRequest(uses={"name": "n", "category": "c"}), known)
    # An id first (a name that is another category's id is that id).
    assert [line.area.category for line in plan.lines] == ["PORT", "PORT", "PORT"]
