"""共有の関心地域の一括編集 (tsudo 2026-12-07): the ticked items set on the areas chosen, only those written, and undone."""
from mikage.core.area_bulk import BulkChange, apply_bulk, describe, plan_bulk, undo_lines
from mikage.core.named_areas import load_areas
from mikage.tests.test_named_areas import setup


def test_plan_sets_the_items_and_keeps_parents_sane():
    client, settings, _areas, _c = setup()
    every = load_areas(client, settings).areas
    by = {a.name: a for a in every}
    chosen = [by["東京湾"], by["横須賀港"], by["長浦港"]]
    change = BulkChange(values={"category": "PORT", "parent": "NA-000101", "priority": None}, note="点検済み", note_append=True,
                        aliases=("湾", "Yokosuka"))
    lines = {line.before.name: line for line in plan_bulk(chosen, change, every)}
    # 東京湾 is 横須賀港's parent: not put under it; 横須賀港 not its own parent; 長浦港 has no 管理番号.
    assert lines["東京湾"].after.parent == "" and "下位の地域になる" in lines["東京湾"].notes[0]
    assert lines["横須賀港"].after.parent == "NA-000001" and lines["横須賀港"].roles == ["priority", "note", "alias"]
    assert lines["横須賀港"].after.aliases == ("Yokosuka", "横須賀", "湾") and lines["横須賀港"].after.note == "点検済み"
    assert lines["長浦港"].after.parent == "" and "管理番号がない" in lines["長浦港"].notes[0]
    assert lines["長浦港"].roles == ["category", "note", "alias"]
    assert describe(change, lambda role, v: str(v)) == ["カテゴリー: PORT", "上位の地域: NA-000101", "重要度: None",
                                                       "メモ: 末尾に追加「点検済み」", "別名: 追加「湾、Yokosuka」"]
    # 国 from the shape (kept where none is found); メモ replaced.
    lines = plan_bulk(chosen, BulkChange(country_from_shape=True, note="新"), every,
                      country_of=lambda a: "JP" if a.name != "長浦港" else "")
    assert [(line.after.country, line.after.note) for line in lines] == [("JP", "新"), ("JP", "新"), ("", "新")]


def test_only_the_changed_items_are_written_and_undone():
    client, settings, areas, _c = setup(kinds=[{"name": "港", "en": "Port"}, "海域"])
    every = load_areas(client, settings).areas
    chosen = [a for a in every if a.name in ("横須賀港", "長浦港")]
    # Someone else changes 横須賀港's よみがな meanwhile: kept.
    areas.rows[1]["attributes"]["NAME_KANA"] = "よこすか"
    lines = plan_bulk(chosen, BulkChange(values={"kind": "港", "active": False, "ownerGroup": "第2班"}), every)
    result = apply_bulk(client, settings, lines)
    assert not result.failed and result.text() == "2 件を一括編集"
    rows = {r["attributes"]["NAME"]: r["attributes"] for r in areas.rows}
    assert rows["横須賀港"]["NAME_KANA"] == "よこすか" and rows["横須賀港"]["ACTIVE"] == 0 and rows["横須賀港"]["OWNER_GROUP"] == "第2班"
    assert rows["長浦港"]["KIND"] == "港" and rows["長浦港"]["KIND_EN"] == "Port"
    undone = apply_bulk(client, settings, undo_lines(result), undo=True)
    assert undone.text(undo=True) == "2 件を元に戻した"
    rows = {r["attributes"]["NAME"]: r["attributes"] for r in areas.rows}
    assert rows["横須賀港"]["ACTIVE"] == 1 and rows["横須賀港"]["OWNER_GROUP"] is None and rows["横須賀港"]["NAME_KANA"] == "よこすか"
    assert rows["長浦港"]["KIND"] is None and rows["長浦港"]["KIND_EN"] is None


def test_a_deleted_area_fails_alone():
    client, settings, areas, _c = setup()
    every = load_areas(client, settings).areas
    lines = plan_bulk(every[:2], BulkChange(values={"color": "#dc2626"}), every)
    gone = lines[0].before.oid
    areas.rows = [r for r in areas.rows if r["attributes"]["OBJECTID"] != gone]
    result = apply_bulk(client, settings, lines)
    assert len(result.saved) == 1 and result.failed[0][0] == lines[0].before.name


def test_a_text_too_long_fails_its_line_alone():
    """2026-12-28: one area's 別名 past its column stopped the whole change, after some of it was written."""
    client, settings, areas, _c = setup()
    areas.lengths = {"NAME_ALIAS": 8}
    every = load_areas(client, settings).areas
    chosen = [a for a in every if a.name in ("横須賀港", "長浦港")]
    result = apply_bulk(client, settings, plan_bulk(chosen, BulkChange(aliases=("Port",)), every))
    assert [name for name, _why in result.failed] == ["横須賀港"] and "8 文字以内で入力" in result.failed[0][1]
    assert [r["attributes"]["NAME_ALIAS"] for r in areas.rows if r["attributes"]["NAME"] == "長浦港"] == ["Port"]
